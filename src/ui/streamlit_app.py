"""Streamlit 复盘分析界面 - 展示 AI 自主分析结果，支持批次隔离、帕累托图、明细联动。

数据来源: output/progress_*.json（每起缺陷的分析结果）+ output/batches.json（批次索引）
功能:
- 左侧批次导览（批次列表 + 批注 + 统计）
- 右侧帕累托图（根因降序 + 累计占比线）
- 规范违规分布（含条款内容）
- 缺陷明细（缺陷详情链接 + 筛选 + 联动）
- 单起缺陷详情（随明细选中联动）
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pandas as pd
import streamlit as st
from loguru import logger
from plotly import graph_objects as go

from src.report import parse_report_format
from src.report.single_render import has_analysis
from src.ui.detail_panels import (
    _as_dict,
    _render_conclusion_review,
    _render_deep_root_causes,
    _render_delphi_review,
    _render_image_evidence,
    _render_improvements,
    _render_root_causes,
    _render_violation_review,
    _render_violations,
)
from src.ui.report_preview import (
    _load_report_content,
    _render_report_download,
    _render_report_preview,
)
from src.ui.review_data import (
    add_annotation,
    build_cluster_scatter_data,
    build_detail_df,
    build_detail_url,
    build_improvement_summary_df,
    build_summary_df,
    build_violation_df,
    get_detail_by_urid,
    load_annotations,
    load_batches,
    load_review_records,
)
from src.utils.optional_deps import OptionalDependencyError

# 配置页面
st.set_page_config(
    page_title="故障复盘分析系统",
    page_icon="🔍",
    layout="wide",
    initial_sidebar_state="expanded",
)


# 复发检测结果缓存（#17 评审：内容哈希为键，有界存储）
# - 键 = sha256(特征内容+阈值)：键稳定且不随批次体积膨胀（评审 CI-01/MC-03）
# - 模块级 dict 在同一 Streamlit 进程内跨 rerun 存活，联动筛选触发的
#   rerun 直接命中，不重跑检测；容量有界（最多保留最近 8 个批次）
_RECURRENCE_CACHE: dict[str, list] = {}
_RECURRENCE_CACHE_MAX = 8


def _detect_patterns_cached(
    task_items: tuple[tuple[int, str, str, str], ...], threshold: float
) -> list:
    """复发检测（带渲染级缓存）。

    task_items 形如 (urId, title, description, labels_json) 元组，labels 已
    json.dumps 序列化保证可哈希可比较。命中判定基于内容哈希，同一批数据
    重渲染（联动筛选触发的 rerun）直接命中。
    """
    import hashlib
    import json

    from src.feedback.recurrence_detector import RecurrenceDetector

    fingerprint = hashlib.sha256(
        "\x1e".join(
            f"{urid}\x00{title}\x00{desc}\x00{labels_json}"
            for urid, title, desc, labels_json in task_items
        ).encode("utf-8")
        + f"\x1e{threshold}".encode()
    ).hexdigest()
    if fingerprint in _RECURRENCE_CACHE:
        # 命中：挪到队尾（最简单 LRU 语义）
        patterns = _RECURRENCE_CACHE.pop(fingerprint)
        _RECURRENCE_CACHE[fingerprint] = patterns
        return patterns

    tasks = [
        {
            "task_id": urid,
            "title": title,
            "description": desc,
            "labels": json.loads(labels_json),
        }
        for urid, title, desc, labels_json in task_items
    ]
    patterns = RecurrenceDetector(similarity_threshold=threshold).detect(tasks)
    _RECURRENCE_CACHE[fingerprint] = patterns
    while len(_RECURRENCE_CACHE) > _RECURRENCE_CACHE_MAX:
        _RECURRENCE_CACHE.pop(next(iter(_RECURRENCE_CACHE)))
    return patterns


class FaultAnalysisUI:
    """复盘分析 UI 主类"""

    def run(self) -> None:
        """运行应用"""
        self._render_review()

    # ------------------------------------------------------------------
    # 左侧导览
    # ------------------------------------------------------------------
    def _render_sidebar(self, batches: list[dict], annotations: dict) -> str | None:
        """渲染左侧批次导览，返回选中的 batch_id（None 表示全部缺陷）。"""
        st.sidebar.header("📚 批次导览")

        if not batches:
            st.sidebar.info("暂无批次")
            return None

        real_total = _unique_urid_total(batches)
        selected_batch_id = _render_scope_selector(batches, real_total)
        _render_annotation_panel(annotations, selected_batch_id)
        _render_batch_stats(batches, selected_batch_id, real_total)
        return selected_batch_id

    @staticmethod
    def _batch_count(batches: list[dict], batch_id: str) -> int:
        """获取指定批次的缺陷数。"""
        for b in batches:
            if b["batch_id"] == batch_id:
                return int(b.get("count") or len(b.get("urids") or []))
        return 0

    # ------------------------------------------------------------------
    # 右侧明细
    # ------------------------------------------------------------------
    def _render_review(self) -> None:
        """渲染复盘结果页面（左侧批次导览 + 右侧明细）。"""
        st.title("📋 故障复盘结果")

        try:
            self._render_review_body()
        except Exception as e:  # noqa: BLE001 页面级兜底：渲染失败只提示，不能崩整页
            # #31 掩蔽不变量（Delphi B1 实测）：异常原文可能含 URL/密钥/内网地址，
            # 既不上屏也不进日志——只记类别。preprocess.py 的降级登记同一口径。
            st.error("加载复盘结果失败，请查看服务日志")
            logger.error("复盘结果加载失败: {}", type(e).__name__)

    def _render_review_body(self) -> None:
        """`_render_review` 的主体（异常由调用方统一兜底）。"""
        recs = load_review_records()
        if not recs:
            st.warning("⚠️ 暂无复盘分析结果，请先运行分析（output/progress_*.json）")
            return

        batches = load_batches()
        annotations = load_annotations()

        # 左侧批次导览
        selected_batch_id = self._render_sidebar(batches, annotations)

        # 当前批次的记录
        batch_recs = self._filter_records_by_batch(recs, batches, selected_batch_id)
        if not batch_recs:
            st.info("该批次暂无缺陷记录")
            return

        st.caption(_scope_label(batches, selected_batch_id, len(batch_recs)))

        # 顶层统计
        summary_df = build_summary_df(batch_recs)
        violation_df = build_violation_df(batch_recs)
        detail_df = build_detail_df(batch_recs)
        _render_metric_row(batch_recs, summary_df, violation_df)

        # 图表区：帕累托 / 散点 / 改进措施帕累托 / 违规分布 / 复发模式
        charts = self._render_charts(batch_recs, summary_df, violation_df)

        # 缺陷明细（可筛选 + 联动）
        st.markdown("---")
        st.subheader("📑 缺陷明细")
        filtered, selection = self._render_detail_table(
            detail_df,
            charts.pareto_event,
            charts.violation_event,
            violation_df,
            charts.imp_event,
            charts.imp_summary_df,
            charts.scatter_event,
        )

        # 单起详情（联动）
        st.markdown("---")
        st.subheader("🔍 单起缺陷详情")
        self._render_single_detail(batch_recs, filtered, selection)

    def _render_charts(
        self, batch_recs: dict[int, dict], summary_df: pd.DataFrame, violation_df: pd.DataFrame
    ) -> _ChartEvents:
        """渲染五块图表/统计区，返回各图的选择事件供明细联动。"""
        # 帕累托图
        st.markdown("---")
        st.subheader("📊 根因帕累托图")
        pareto_event = self._render_pareto_chart(summary_df)

        # 聚类散点图（#43 接线：组件齐全但长期无人调用，见 output/issue-43-acceptance.md）
        st.markdown("---")
        st.subheader("🧭 聚类散点图（UMAP 降维）")
        scatter_event = self._render_cluster_scatter(batch_recs)

        # 改进措施帕累托图
        st.markdown("---")
        st.subheader("🎯 改进措施帕累托")
        imp_summary_df = build_improvement_summary_df(batch_recs)
        imp_event = self._render_improvement_pareto_chart(imp_summary_df)

        # 规范违规分布
        st.markdown("---")
        st.subheader("🚨 规范违规分布")
        violation_event = self._render_violation_table(violation_df)

        # 复发模式统计（#17 AC4：哪些模式反复出现）
        st.markdown("---")
        st.subheader("🔁 复发模式统计")
        self._render_recurrence_panel(batch_recs)

        return _ChartEvents(
            pareto_event=pareto_event,
            scatter_event=scatter_event,
            imp_event=imp_event,
            imp_summary_df=imp_summary_df,
            violation_event=violation_event,
        )

    # ------------------------------------------------------------------
    # 批次过滤
    # ------------------------------------------------------------------
    @staticmethod
    def _batch_name(batches: list[dict], batch_id: str | None) -> str:
        """获取批次名称。"""
        if not batch_id:
            return "全部"
        found = _find_batch(batches, batch_id)
        if found is None:
            return batch_id
        return str(found.get("name") or batch_id)

    @staticmethod
    def _filter_records_by_batch(
        recs: dict[int, dict], batches: list[dict], batch_id: str | None
    ) -> dict[int, dict]:
        """按批次过滤记录。batch_id 为 None 时返回全部。"""
        if not batch_id:
            return recs
        urids = _batch_urids(batches, batch_id)
        if not urids:
            return recs
        return {u: r for u, r in recs.items() if u in urids}

    # ------------------------------------------------------------------
    # 帕累托图
    # ------------------------------------------------------------------
    @staticmethod
    def _render_pareto_chart(summary_df: pd.DataFrame) -> object:
        """渲染帕累托图（根因降序柱状 + 累计占比线），返回选择事件。"""
        if summary_df.empty:
            st.info("暂无根因数据")
            return None

        fig = go.Figure()
        # 柱状图（降序）
        fig.add_trace(
            go.Bar(
                x=summary_df["根因类型"],
                y=summary_df["缺陷数"],
                name="缺陷数",
                marker_color="#4C78A8",
            )
        )
        # 累计占比线（副 y 轴）
        fig.add_trace(
            go.Scatter(
                x=summary_df["根因类型"],
                y=summary_df["累计占比(%)"],
                name="累计占比(%)",
                yaxis="y2",
                mode="lines+markers",
                line={"color": "#E45756", "width": 2},
            )
        )
        fig.update_layout(
            yaxis={"title": "缺陷数"},
            yaxis2={"title": "累计占比(%)", "overlaying": "y", "side": "right", "range": [0, 100]},
            legend={"orientation": "h", "yanchor": "bottom", "y": 1.02},
            height=400,
        )
        return st.plotly_chart(
            fig,
            width="stretch",
            on_select="rerun",
            selection_mode=("points",),
            key="pareto_chart",
        )

    # ------------------------------------------------------------------
    # 聚类散点图（#43 接线）
    # ------------------------------------------------------------------
    def _render_cluster_scatter(self, batch_recs: dict[int, dict]) -> object:
        """渲染聚类散点图（UMAP 降维 + 簇着色），返回选择事件用于联动明细。

        #43 的事实是"组件完整、9 条自有单测全绿、`src/ui/` 零引用"——即
        `ClusterScatterVisualizer` 的全部分支从未在生产路径上被走过。这里把它接进
        真实视图，并让 `on_select` 与帕累托图同源（选择事件 → 明细表联动）。

        三种**明确不渲染**的情形，各自给出原因而不是画一张空图（空图等于用一张图
        冒充一次降维）：数据无 embedding/簇分配、样本不足、可选组 `[batch]` 未装。
        """
        scatter_data = build_cluster_scatter_data(batch_recs)
        if scatter_data is None:
            st.info(
                "本批次记录不含 embedding + cluster_label，无法绘制聚类散点图"
                "（散点图需要每单同时带向量与簇分配）"
            )
            return None

        fig = _build_scatter_figure(scatter_data)
        if fig is None:
            return None

        _register_scatter_groups(scatter_data)
        st.caption(
            f"{len(scatter_data['task_ids'])} 起缺陷 · "
            f"{len(set(scatter_data['labels']))} 个簇（含噪声 -1） · 点击点位可定位明细"
        )
        return st.plotly_chart(
            fig,
            width="stretch",
            on_select="rerun",
            selection_mode=("points",),
            key="cluster_scatter_chart",
        )

    @staticmethod
    def _scatter_selected_urid(scatter_event: Any) -> int | None:
        """从聚类散点图选择事件提取选中的 urId（联动明细表）。

        点位是 marker（每个簇一条 trace），`create_figure` 把 x 设为降维坐标而非 urId，
        故用 `curve_number`（第几条 trace）+ `point_index` 反查 `_render_cluster_scatter`
        记下的分组表；表对不上时回落到 hover 文本里的"任务单: <urId>"。

        任何一段对不上就返回 None（初始渲染未选中、取消选中、事件形状变了），
        **不抛异常**：联动是增强，不该让详情区变红。
        """
        point = _event_first_point(scatter_event)
        if point is None:
            return None

        urid = _scatter_urid_from_groups(point)
        if urid is not None:
            return urid
        return _scatter_urid_from_hover(point)

    @staticmethod
    def _render_improvement_pareto_chart(imp_summary_df: pd.DataFrame) -> object:
        """渲染改进措施帕累托图（措施降序柱状 + 累计占比线），返回选择事件。"""

        if imp_summary_df.empty:
            st.info("暂无改进措施数据")
            return None

        fig = go.Figure()
        # 柱状图（降序，覆盖缺陷数口径）
        fig.add_trace(
            go.Bar(
                x=imp_summary_df["改进措施"],
                y=imp_summary_df["覆盖缺陷数"],
                name="覆盖缺陷数",
                marker_color="#59A14F",
            )
        )
        # 累计占比线（副 y 轴）
        fig.add_trace(
            go.Scatter(
                x=imp_summary_df["改进措施"],
                y=imp_summary_df["累计占比(%)"],
                name="累计占比(%)",
                yaxis="y2",
                mode="lines+markers",
                line={"color": "#E45756", "width": 2},
            )
        )
        fig.update_layout(
            yaxis={"title": "覆盖缺陷数"},
            yaxis2={"title": "累计占比(%)", "overlaying": "y", "side": "right", "range": [0, 100]},
            legend={"orientation": "h", "yanchor": "bottom", "y": 1.02},
            height=400,
        )
        return st.plotly_chart(
            fig,
            width="stretch",
            on_select="rerun",
            selection_mode=("points",),
            key="improvement_pareto_chart",
        )

    # ------------------------------------------------------------------
    # 规范违规分布
    # ------------------------------------------------------------------
    @staticmethod
    def _render_violation_table(violation_df: pd.DataFrame) -> object:
        """渲染规范违规分布（含条款内容），返回选择事件（用于联动过滤明细）。"""
        if violation_df.empty:
            st.info("无规范违规记录")
            return None

        return st.dataframe(
            violation_df,
            width="stretch",
            hide_index=True,
            on_select="rerun",
            selection_mode="single-row",
            key="violation_table",
        )

    # ------------------------------------------------------------------
    # 复发模式统计（#17 AC4）
    # ------------------------------------------------------------------
    @staticmethod
    def _render_recurrence_panel(batch_recs: dict[int, dict]) -> None:
        """渲染复发模式统计面板（#17 AC4：哪些模式反复出现）。

        数据源是当前批次的复盘记录（title/description/labels 进特征文本），
        经 `_detect_patterns_cached` 做渲染级缓存（联动 rerun 不重算）；
        阈值取 detector 的公开常量 DEFAULT_SIMILARITY_THRESHOLD（单一来源，
        与 API /recurrences 的默认值同源，评审 F2）。
        embedding 相似度通道有 #38 记录的实现问题，修复前两边都走关键词。
        """
        import json

        from src.feedback.recurrence_detector import DEFAULT_SIMILARITY_THRESHOLD

        if len(batch_recs) < 2:
            st.info("当前批次不足 2 起，无法检测复发模式")
            return

        task_items = tuple(
            (
                urid,
                str(rec.get("title", "")),
                str(rec.get("description", "")),
                json.dumps(rec.get("labels", []), ensure_ascii=False, sort_keys=True, default=str),
            )
            for urid, rec in sorted(batch_recs.items())
        )
        try:
            patterns = _detect_patterns_cached(task_items, DEFAULT_SIMILARITY_THRESHOLD)
        except Exception as e:
            st.warning(f"复发检测失败：{e}")
            return

        if not patterns:
            st.info("未发现复发模式（无出现 ≥2 次的相似故障簇）")
            return

        st.caption(
            f"检测到 {len(patterns)} 个复发模式"
            f"（阈值 {DEFAULT_SIMILARITY_THRESHOLD}，关键词相似度）；"
            "命令行可用 fault-analyzer recurrence detect 推送告警"
        )
        st.dataframe(
            _recurrence_panel_df(patterns), width="stretch", hide_index=True, key="recurrence_panel"
        )

    # ------------------------------------------------------------------
    # 缺陷明细（联动 + 筛选）
    # ------------------------------------------------------------------
    def _render_detail_table(
        self,
        detail_df: pd.DataFrame,
        pareto_event: object,
        violation_event: object = None,
        violation_df: pd.DataFrame | None = None,
        imp_event: object = None,
        imp_summary_df: pd.DataFrame | None = None,
        scatter_event: object = None,
    ) -> tuple[pd.DataFrame, object]:
        """渲染缺陷明细表（含筛选 + 联动 + 缺陷详情链接），返回过滤后表和选择事件。

        联动来源：帕累托图选中根因 → 根因筛选；改进措施帕累托选中措施 →
        改进措施筛选；规范违规分布选中条款 → 规范条款筛选（再次点击取消
        选择即恢复"全部"）；聚类散点图选中点位 → 只留该 urId（#43）。
        """
        linked = _LinkedFilters(
            cause=self._pareto_selected_cause(pareto_event),
            measure=self._improvement_selected_measure(imp_event),
            rule=self._violation_selected_rule(violation_event, violation_df),
            urid=self._scatter_selected_urid(scatter_event),
        )
        _echo_link_captions(linked)
        picks = _render_filter_controls(detail_df, imp_summary_df, linked)
        search_query, search_mask = _render_search_box(detail_df)
        filtered = detail_df.loc[_build_mask(detail_df, picks, search_mask, linked.urid)]

        st.caption(f"筛选结果: {len(filtered)} 起")

        if filtered.empty:
            _echo_empty_result(search_query, search_mask)
            return filtered, None

        return filtered, _render_detail_dataframe(filtered)

    @staticmethod
    def _search_mask(detail_df: pd.DataFrame, query: str) -> pd.Series | None:
        """#18a 文本搜索判据：urId 或标题关键字 → 布尔掩码。

        纯数字 ⇒ urId 精确匹配（避免 118 命中 900001 的子串误伤）；
        其他 ⇒ 标题子串、不区分大小写、字面匹配（regex=False）。
        空查询返回 None 表示"未启用搜索"，调用方不应叠加任何条件。
        """
        q = (query or "").strip()
        if not q:
            return None
        if q.isdigit():
            return detail_df["urId"] == int(q)
        return detail_df["标题"].str.contains(q, case=False, na=False, regex=False)

    @staticmethod
    def _pareto_selected_cause(pareto_event: Any) -> str | None:
        """从帕累托图选择事件提取选中的根因类型（curve_number==0 过滤）。"""
        return _event_first_bar_x(pareto_event)

    @staticmethod
    def _improvement_selected_measure(imp_event: Any) -> str | None:
        """从改进措施帕累托选择事件提取选中的措施文本（curve_number==0 过滤）。"""
        return _event_first_bar_x(imp_event)

    @staticmethod
    def _violation_selected_rule(
        violation_event: Any, violation_df: pd.DataFrame | None
    ) -> str | None:
        """从规范违规分布表选择事件提取选中的条款 ID（规范条款列）。"""
        if violation_df is None:
            return None
        row = _event_first_row_index(violation_event)
        if row is None:
            return None
        try:
            return str(violation_df.iloc[row]["规范条款"])
        except (IndexError, KeyError, ValueError):
            return None

    # ------------------------------------------------------------------
    # 单起详情（联动）
    # ------------------------------------------------------------------
    def _render_single_detail(
        self, recs: dict[int, dict], filtered: pd.DataFrame, selection: object
    ) -> None:
        """渲染单起缺陷详情，随明细选中联动。"""
        selected_urid = self._get_selected_urid(filtered, selection)

        if selected_urid is None:
            st.info("请在上方缺陷明细表中选择一行查看详情")
            return

        if selected_urid not in recs:
            st.info("已选缺陷不在当前筛选结果中，请清除筛选查看")
            return

        detail = get_detail_by_urid(recs, selected_urid)
        st.markdown(f"### {detail.get('title', '')}")
        st.markdown(f"**urId**: [{selected_urid}]({build_detail_url(selected_urid)})")

        conclusion_review = _as_dict(detail.get("conclusion_review"))
        _render_root_causes(detail, conclusion_review)
        _render_violations(detail)
        _render_violation_review(detail)
        _render_delphi_review(detail)
        _render_conclusion_review(conclusion_review)
        _render_improvements(detail)
        _render_deep_root_causes(detail)
        _render_image_evidence(detail)

        # 分析报告预览/下载（#18b：与 CLI `report generate` 同一条渲染链）
        self._render_report_section(selected_urid)

    @staticmethod
    def _render_report_section(urid: int) -> None:
        """渲染单起缺陷的分析报告预览与下载（#18b）。

        判据（issue #18 原文）：下载到的字节与
        `fault-analyzer report --format <同一格式>` 落盘内容一致——
        靠 `src/report/single_render.render_single_report` 同源保证，
        UI 不写第二份渲染逻辑。无分析产物时按 CLI 同款语义提示基本信息版
        （文件名 task_<id>_basic_report.*），不静默冒充完整报告。
        """
        st.markdown("---")
        st.markdown("#### 📄 分析报告")
        fmt_label = st.selectbox("报告格式", ["markdown", "html", "json"], key="report_fmt")
        try:
            fmt = parse_report_format(fmt_label)
        except ValueError:  # pragma: no cover - selectbox 白名单内不会发生
            st.warning(f"未知报告格式: {fmt_label}")
            return

        rendered = _load_report_content(urid, fmt)
        if rendered is None:
            return
        content, analysis = rendered

        if not has_analysis(analysis):
            st.caption(
                "该任务无分析产物，以下为基本信息版报告（文件名含 basic_）；"
                "执行 `analyze single <id>` 后可生成完整分析报告"
            )
        _render_report_preview(content, fmt)
        _render_report_download(urid, content, fmt, analysis)

    @staticmethod
    def _get_selected_urid(filtered: pd.DataFrame, selection: Any) -> int | None:
        """从明细表选择事件提取选中的 urId。"""
        row = _event_first_row_index(selection)
        if row is None:
            return None
        try:
            return int(filtered.iloc[row]["urId"])
        except (IndexError, KeyError, ValueError):
            return None


@dataclass(frozen=True)
class _LinkedFilters:
    """四路图表联动解析出的"预选值"（None / 空串表示该路没有选中）。"""

    cause: str | None = None
    measure: str | None = None
    rule: str | None = None
    urid: int | None = None


@dataclass(frozen=True)
class _FilterPicks:
    """五个筛选控件本轮的取值。"""

    cause: str
    measure: str
    rule: str
    code: str
    only_violation: bool
    hide_no_cause: bool


_ALL = "全部"


def _echo_link_captions(linked: _LinkedFilters) -> None:
    """把"已联动某图选中 X"的两条提示打出来（只在该路真的选中时）。"""
    if linked.rule:
        st.caption(f"已联动规范违规分布选中条款: **{linked.rule}**（点击该行取消选择可恢复全部）")
    if linked.urid is not None:
        st.caption(
            f"已联动聚类散点图选中故障单: **{linked.urid}**"
            "（在散点图上点击空白处取消选择可恢复全部）"
        )


def _cause_options(detail_df: pd.DataFrame) -> list[str]:
    """根因筛选的候选值（"全部" + 去重降序）。"""
    return [_ALL] + sorted(detail_df["首要根因"].unique().tolist())


def _measure_options(imp_summary_df: pd.DataFrame | None) -> list[str]:
    """改进措施筛选的候选值（数据为空时只有"全部"）。"""
    if imp_summary_df is None or imp_summary_df.empty:
        return [_ALL]
    measures: list[str] = imp_summary_df["改进措施"].tolist()
    return [_ALL, *measures]


def _rule_options(detail_df: pd.DataFrame) -> list[str]:
    """规范条款筛选的候选值（"规范违规"列按 "; " 拆分去重）。"""
    if detail_df.empty:
        return [_ALL]
    return [_ALL] + sorted(detail_df["规范违规"].str.split("; ").explode().unique().tolist())


def _pick(options: list[str], selected: str | None) -> tuple[list[str], int]:
    """候选值 + 默认选中项下标；联动的值不在候选里时回落到"全部"。"""
    default = selected if selected in options else _ALL
    return options, options.index(default)


def _render_filter_controls(
    detail_df: pd.DataFrame, imp_summary_df: pd.DataFrame | None, linked: _LinkedFilters
) -> _FilterPicks:
    """渲染五列筛选控件，返回本轮取值。"""
    cols = st.columns(5)
    with cols[0]:
        opts, index = _pick(_cause_options(detail_df), linked.cause)
        cause = st.selectbox("按根因筛选", opts, index=index, key="cause_filter")
    with cols[1]:
        opts, index = _pick(_measure_options(imp_summary_df), linked.measure)
        measure = st.selectbox("按改进措施筛选", opts, index=index, key="measure_filter")
    with cols[2]:
        opts, index = _pick(_rule_options(detail_df), linked.rule)
        rule = st.selectbox("按规范条款筛选", opts, index=index, key="rule_filter")
    with cols[3]:
        code = st.selectbox("按代码变更筛选", [_ALL, "是", "否"], key="code_filter")
    with cols[4]:
        only_violation = st.checkbox("仅看有违规的", key="only_violation")
        hide_no_cause = st.checkbox("隐藏无根因", key="hide_no_cause")
    return _FilterPicks(cause, measure, rule, code, only_violation, hide_no_cause)


def _render_search_box(detail_df: pd.DataFrame) -> tuple[str, pd.Series | None]:
    """渲染搜索框，返回 `(原始输入, 搜索掩码)`；掩码 None 表示未启用搜索。"""
    search_query = st.text_input(
        "🔍 搜索（urId 或标题关键字）",
        value="",
        key="detail_search",
        placeholder="如 900001 或 数据库",
    )
    return search_query, FaultAnalysisUI._search_mask(detail_df, search_query)


def _dropdown_conditions(detail_df: pd.DataFrame, picks: _FilterPicks) -> list[pd.Series]:
    """四个下拉筛选产生的掩码（值为"全部"的那一路不产生任何条件）。"""
    pairs = [
        ("首要根因", picks.cause, lambda col, v: col == v),
        # 措施文本在摘要列以 [priority]measure 形式完整出现，regex=False 防误解释
        ("改进建议摘要", picks.measure, lambda col, v: col.str.contains(v, na=False, regex=False)),
        ("规范违规", picks.rule, lambda col, v: col.str.contains(v, na=False)),
        ("有代码变更", picks.code, lambda col, v: col == v),
    ]
    return [make(detail_df[col], value) for col, value, make in pairs if value != _ALL]


def _checkbox_conditions(detail_df: pd.DataFrame, picks: _FilterPicks) -> list[pd.Series]:
    """两个勾选项产生的掩码。"""
    out: list[pd.Series] = []
    if picks.only_violation:
        out.append(detail_df["违规数"] > 0)
    if picks.hide_no_cause:
        out.append(detail_df["首要根因"] != "无根因")
    return out


def _build_mask(
    detail_df: pd.DataFrame,
    picks: _FilterPicks,
    search_mask: pd.Series | None,
    selected_urid: int | None,
) -> pd.Series:
    """把搜索 / 五路筛选 / 散点联动逐层叠加成一个布尔掩码。"""
    conditions = _dropdown_conditions(detail_df, picks) + _checkbox_conditions(detail_df, picks)
    if search_mask is not None:
        conditions.insert(0, search_mask)
    if selected_urid is not None:
        # 散点图联动是"定位单点"，优先级最高：选中后只留这一起
        conditions.append(detail_df["urId"] == selected_urid)
    mask = pd.Series(True, index=detail_df.index)
    for condition in conditions:
        mask &= condition
    return mask


def _echo_empty_result(search_query: str, search_mask: pd.Series | None) -> None:
    """筛选结果为空时的提示（区分"搜不到"与"筛完是空"）。"""
    if search_mask is not None:
        st.info(
            f"没有匹配「{search_query.strip()}」的故障单——"
            "纯数字按 urId 精确匹配，请确认编号；或换个标题关键字"
        )
        return
    st.info("无匹配记录")


def _render_detail_dataframe(filtered: pd.DataFrame) -> object:
    """渲染明细表（缺陷详情链接用 LinkColumn，单行选择用于联动详情）。"""
    column_config = {
        "urId": st.column_config.NumberColumn("urId", width="small"),
        "缺陷详情链接": st.column_config.LinkColumn(
            "缺陷详情链接", display_text="查看", width="small"
        ),
    }
    return st.dataframe(
        filtered,
        width="stretch",
        height=400,
        hide_index=True,
        column_config=column_config,
        on_select="rerun",
        selection_mode="single-row",
        key="detail_table",
    )


@dataclass(frozen=True)
class _ChartEvents:
    """五块图表区的渲染产物：各图选择事件 + 改进措施汇总表（明细联动要用）。"""

    pareto_event: object
    scatter_event: object
    imp_event: object
    imp_summary_df: pd.DataFrame
    violation_event: object


def _scope_label(batches: list[dict], batch_id: str | None, count: int) -> str:
    """顶部"当前范围"提示文案。"""
    if batch_id is None:
        return f"⭐ 全部缺陷（{count} 起，跨批次聚合）"
    name = FaultAnalysisUI._batch_name(batches, batch_id)
    return f"当前批次: {name} · 共 {count} 起"


def _render_metric_row(
    batch_recs: dict[int, dict], summary_df: pd.DataFrame, violation_df: pd.DataFrame
) -> None:
    """渲染四列顶层统计卡片。"""
    violation_total = int(violation_df["违规次数"].sum()) if not violation_df.empty else 0
    with_code = sum(1 for r in batch_recs.values() if r.get("has_code_change"))
    cols = st.columns(4)
    for col, label, value in zip(
        cols,
        ("缺陷总数", "根因类型数", "规范违规总数", "有代码变更"),
        (len(batch_recs), len(summary_df), violation_total, with_code),
        strict=True,
    ):
        with col:
            st.metric(label, value)


def _build_scatter_figure(scatter_data: dict) -> object:
    """调 `ClusterScatterVisualizer` 出图；三种失败情形各自提示后返回 None。"""
    try:
        from src.visualization.cluster_scatter import ClusterScatterVisualizer

        viz = ClusterScatterVisualizer()
        prepared = viz.prepare_data(
            embeddings=scatter_data["embeddings"],
            labels=scatter_data["labels"],
            task_ids=scatter_data["task_ids"],
            metadata=scatter_data["metadata"],
        )
        fig = viz.create_figure(prepared, title="故障聚类散点图")
    except OptionalDependencyError as e:
        # 可选组缺件是可预期状态（核心安装不含 umap-learn），给安装指令而不是崩页面。
        # 这里**有意**透出 e 的原文：它是本仓 `optional_deps` 精心构造的安装指引，
        # 不含 URL/密钥/内网地址，与下面那个泛化兜底不同类。
        st.info(f"聚类散点图需要可选组 `[batch]`：{e}")
        return None
    except Exception as e:  # noqa: BLE001 图表是增强项，失败不应崩整页
        # #31 掩蔽不变量（Delphi B1 实测）：泛化异常的原文可能含 URL/密钥/内网地址，
        # 既不上屏也不进日志——只记类别。
        st.warning("聚类散点图渲染失败，详见服务日志")
        logger.error("聚类散点图渲染失败: {}", type(e).__name__)
        return None
    if fig is None:
        st.info("聚类散点图数据不足，未生成图表")
        return None
    return fig


def _groups_by_label(labels: list, task_ids: list, label: object) -> list:
    """取某个簇的全部 urId（顺序跟随 task_ids）。"""
    return [tid for tid, lb in zip(task_ids, labels, strict=True) if lb == label]


def _register_scatter_groups(scatter_data: dict) -> None:
    """记下"trace 顺序 → 该 trace 的 urId 列表"，供选择事件反查。

    联动索引：create_figure 把每个簇画成一条 trace，x 是降维坐标、真实 urId 只在
    hover 文本里。顺序必须与 create_figure 的遍历一致（sorted(set(labels))，
    噪声 -1 排最前）。
    """
    labels = scatter_data["labels"]
    task_ids = scatter_data["task_ids"]
    st.session_state["cluster_scatter_task_ids"] = task_ids
    st.session_state["cluster_scatter_groups"] = [
        _groups_by_label(labels, task_ids, label) for label in sorted(set(labels))
    ]


def _recurrence_panel_df(patterns: list) -> pd.DataFrame:
    """复发模式列表 → 面板表格。"""
    return pd.DataFrame(
        [
            {
                "模式": p.name,
                "次数": p.occurrence_count,
                "关联故障单": ", ".join(p.task_ids[:10]),
                "关键词": ", ".join(p.keywords[:8]),
                "首次发现": p.first_seen.strftime("%Y-%m-%d"),
                "最近发现": p.last_seen.strftime("%Y-%m-%d"),
            }
            for p in patterns
        ]
    )


def _event_selection(event: Any) -> Any:
    """取事件里的 selection；事件为空或 selection 为假值时返回 None。"""
    if event is None:
        return None
    return getattr(event, "selection", None) or None


def _event_points(event: Any) -> list:
    """事件里的 scatter/bar 点位列表（形状不对时返回空列表）。"""
    selection = _event_selection(event)
    if selection is None:
        return []
    points: list = selection.get("points", []) if hasattr(selection, "get") else []
    return points


def _event_first_bar_x(event: Any) -> str | None:
    """柱子图形（帕累托）首个 bar 点（curve_number==0）的 x 值。"""
    bar_point = next((p for p in _event_points(event) if p.get("curve_number", 0) == 0), None)
    if bar_point is None:
        return None
    return str(bar_point.get("x"))


def _event_first_row_index(event: Any) -> Any:
    """表格选择事件里首个被选中行的下标（原样返回，不做类型转换）。

    刻意不在这里 `int()`：旧实现把转换留给调用方，非整数行键会在调用方
    的 try 里按原语义处理（例如 `_get_selected_urid` 的 iloc 会抛 TypeError）。
    在这里"顺手变得更稳健"是行为改动，不属于重构范围。
    """
    selection = _event_selection(event)
    if selection is None:
        return None
    rows = selection.get("rows", []) if hasattr(selection, "get") else []
    if not rows:
        return None
    return rows[0]


def _event_first_point(event: Any) -> dict | None:
    """事件里首个被选中的 scatter 点位；没有选中点返回 None。"""
    points = _event_points(event)
    if not points:
        return None
    first: dict = points[0]
    return first


def _scatter_urid_from_groups(point: dict) -> int | None:
    """用 curve_number + point_index 反查 `_render_cluster_scatter` 记下的分组表。"""
    curve_number = point.get("curve_number")
    point_index = point.get("point_index")
    if curve_number is None or point_index is None:
        return None
    groups = st.session_state.get("cluster_scatter_groups") or []
    try:
        return int(groups[int(curve_number)][int(point_index)])
    except (IndexError, KeyError, TypeError, ValueError):
        return None


def _scatter_urid_from_hover(point: dict) -> int | None:
    """回落到 hover 文本里的"任务单: <urId>"。"""
    hover = point.get("text")
    if not (isinstance(hover, str) and "任务单: " in hover):
        return None
    head = hover.split("任务单: ", 1)[1].split("<br>", 1)[0]
    try:
        return int(head)
    except ValueError:
        return None


def _unique_urid_total(batches: list[dict]) -> int:
    """按 urid 去重后的真实总数（跨批次可能有重叠）。"""
    return len({u for b in batches for u in (b.get("urids") or [])})


def _scope_options(batches: list[dict], real_total: int) -> dict[str, str]:
    """范围选择框的 选项文案 → batch_id（空串代表全量聚合视图）。"""
    options = {f"⭐ 全部缺陷（{real_total}起）": ""}
    options.update({f"{b['name']}（{b['count']}起）": b["batch_id"] for b in batches})
    return options


def _render_scope_selector(batches: list[dict], real_total: int) -> str | None:
    """渲染顶部"选择范围"下拉，返回选中的 batch_id（None 表示全部缺陷）。"""
    options = _scope_options(batches, real_total)
    selected_label = st.sidebar.selectbox(
        "选择范围",
        options=list(options.keys()),
        index=0,
        key="batch_selector",
    )
    return str(options[selected_label]) or None


def _render_annotation_list(annotations: list) -> None:
    """渲染某个批次的批注列表。"""
    if not annotations:
        st.sidebar.caption("暂无批注")
        return
    for ann in annotations:
        st.sidebar.markdown(f"- {ann.get('text', '')}")
        st.sidebar.caption(ann.get("created_at", ""))


def _render_annotation_panel(annotations: dict, selected_batch_id: str | None) -> None:
    """渲染批注区（未选批次时只提示；选中时含"添加批注"表单）。"""
    st.sidebar.markdown("---")
    st.sidebar.subheader("✏️ 批注")
    if selected_batch_id is None:
        st.sidebar.caption("选择具体批次后可添加批注")
        return
    _render_annotation_list(annotations.get(selected_batch_id, []))
    new_ann = st.sidebar.text_input("添加批注", key="new_annotation")
    if st.sidebar.button("保存批注", key="save_annotation") and new_ann.strip():
        add_annotation(selected_batch_id, new_ann.strip())
        st.sidebar.success("批注已保存")
        st.rerun()


def _render_batch_stats(
    batches: list[dict], selected_batch_id: str | None, real_total: int
) -> None:
    """渲染批次统计区。"""
    st.sidebar.markdown("---")
    st.sidebar.subheader("📊 批次统计")
    if selected_batch_id is None:
        st.sidebar.metric("缺陷数", real_total)
        return
    st.sidebar.metric("缺陷数", FaultAnalysisUI._batch_count(batches, selected_batch_id))


def _batch_urids(batches: list[dict], batch_id: str) -> set:
    """某批次登记的 urid 集合；批次不存在或没登记时返回空集。"""
    found = _find_batch(batches, batch_id)
    if found is None:
        return set()
    return set(found.get("urids") or [])


def _find_batch(batches: list[dict], batch_id: str) -> dict | None:
    """按 batch_id 找批次条目；找不到返回 None。"""
    for b in batches:
        if b["batch_id"] == batch_id:
            return b
    return None


def main() -> None:
    """主入口"""
    ui = FaultAnalysisUI()
    ui.run()


if __name__ == "__main__":
    main()
