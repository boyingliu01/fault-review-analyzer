"""Streamlit 复盘分析界面 - 展示 AI 自主分析结果，支持批次隔离、帕累托图、明细联动。

数据来源: output/progress_*.json（每起缺陷的分析结果）+ output/batches.json（批次索引）
功能:
- 左侧批次导览（批次列表 + 批注 + 统计）
- 右侧帕累托图（根因降序 + 累计占比线）
- 规范违规分布（含条款内容）
- 缺陷明细（研发云链接 + 筛选 + 联动）
- 单起缺陷详情（随明细选中联动）
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st
from loguru import logger
from plotly import graph_objects as go

from src.cache import CacheManager
from src.config import ConfigManager
from src.report import REPORT_FILE_EXTENSIONS, ReportFormat, parse_report_format
from src.report.single_render import has_analysis, render_single_report, single_stem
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

        # 顶部提供全量聚合视图
        # 按 urid 去重后的真实总数（跨批次可能有重叠）
        all_urids = {u for b in batches for u in (b.get("urids") or [])}
        real_total = len(all_urids)

        batch_options = {f"⭐ 全部缺陷（{real_total}起）": ""}
        batch_options.update({f"{b['name']}（{b['count']}起）": b["batch_id"] for b in batches})
        selected_label = st.sidebar.selectbox(
            "选择范围",
            options=list(batch_options.keys()),
            index=0,
            key="batch_selector",
        )
        selected_batch_id = str(batch_options[selected_label]) or None

        # 当前批次批注
        st.sidebar.markdown("---")
        st.sidebar.subheader("✏️ 批注")
        if selected_batch_id is None:
            st.sidebar.caption("选择具体批次后可添加批注")
        else:
            batch_anns = annotations.get(selected_batch_id, [])
            if batch_anns:
                for ann in batch_anns:
                    st.sidebar.markdown(f"- {ann.get('text', '')}")
                    st.sidebar.caption(ann.get("created_at", ""))
            else:
                st.sidebar.caption("暂无批注")

            new_ann = st.sidebar.text_input("添加批注", key="new_annotation")
            if st.sidebar.button("保存批注", key="save_annotation") and new_ann.strip():
                add_annotation(selected_batch_id, new_ann.strip())
                st.sidebar.success("批注已保存")
                st.rerun()

        # 批次统计
        st.sidebar.markdown("---")
        st.sidebar.subheader("📊 批次统计")
        if selected_batch_id is None:
            st.sidebar.metric("缺陷数", real_total)
        else:
            st.sidebar.metric("缺陷数", self._batch_count(batches, selected_batch_id))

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

            scope_label = (
                f"⭐ 全部缺陷（{len(batch_recs)} 起，跨批次聚合）"
                if selected_batch_id is None
                else f"当前批次: {self._batch_name(batches, selected_batch_id)} · 共 {len(batch_recs)} 起"
            )
            st.caption(scope_label)

            # 顶层统计
            summary_df = build_summary_df(batch_recs)
            violation_df = build_violation_df(batch_recs)
            detail_df = build_detail_df(batch_recs)

            col1, col2, col3, col4 = st.columns(4)
            with col1:
                st.metric("缺陷总数", len(batch_recs))
            with col2:
                st.metric("根因类型数", len(summary_df))
            with col3:
                st.metric(
                    "规范违规总数",
                    int(violation_df["违规次数"].sum()) if not violation_df.empty else 0,
                )
            with col4:
                with_code = sum(1 for r in batch_recs.values() if r.get("has_code_change"))
                st.metric("有代码变更", with_code)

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

            # 缺陷明细（可筛选 + 联动）
            st.markdown("---")
            st.subheader("📑 缺陷明细")
            filtered, selection = self._render_detail_table(
                detail_df,
                pareto_event,
                violation_event,
                violation_df,
                imp_event,
                imp_summary_df,
                scatter_event,
            )

            # 单起详情（联动）
            st.markdown("---")
            st.subheader("🔍 单起缺陷详情")
            self._render_single_detail(batch_recs, filtered, selection)

        except Exception as e:  # noqa: BLE001 页面级兜底：渲染失败只提示，不能崩整页
            # #31 掩蔽不变量（Delphi B1 实测）：异常原文可能含 URL/密钥/内网地址，
            # 既不上屏也不进日志——只记类别。preprocess.py 的降级登记同一口径。
            st.error("加载复盘结果失败，请查看服务日志")
            logger.error("复盘结果加载失败: {}", type(e).__name__)

    # ------------------------------------------------------------------
    # 批次过滤
    # ------------------------------------------------------------------
    @staticmethod
    def _batch_name(batches: list[dict], batch_id: str | None) -> str:
        """获取批次名称。"""
        if not batch_id:
            return "全部"
        for b in batches:
            if b["batch_id"] == batch_id:
                return str(b.get("name") or batch_id)
        return batch_id

    @staticmethod
    def _filter_records_by_batch(
        recs: dict[int, dict], batches: list[dict], batch_id: str | None
    ) -> dict[int, dict]:
        """按批次过滤记录。batch_id 为 None 时返回全部。"""
        if not batch_id:
            return recs
        batch_urids = set()
        for b in batches:
            if b["batch_id"] == batch_id:
                batch_urids = set(b.get("urids", []))
                break
        if not batch_urids:
            return recs
        return {u: r for u, r in recs.items() if u in batch_urids}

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
        冒充一次降维）：数据无 embedding/簇分配、样本不足、可选组 `[clustering]` 未装。
        """
        scatter_data = build_cluster_scatter_data(batch_recs)
        if scatter_data is None:
            st.info(
                "本批次记录不含 embedding + cluster_label，无法绘制聚类散点图"
                "（散点图需要每单同时带向量与簇分配）"
            )
            return None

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
            st.info(f"聚类散点图需要可选组 `[clustering]`：{e}")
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

        # 联动索引：create_figure 把每个簇画成一条 trace，x 是降维坐标、真实 urId 只在
        # hover 文本里。记下"trace 顺序 → 该 trace 的 urId 列表"供选择事件反查。
        # 顺序必须与 create_figure 的遍历一致（sorted(set(labels))，噪声 -1 排最前）。
        group_task_ids: list[list[str]] = []
        for label in sorted(set(scatter_data["labels"])):
            group_task_ids.append(
                [
                    tid
                    for tid, lb in zip(
                        scatter_data["task_ids"], scatter_data["labels"], strict=True
                    )
                    if lb == label
                ]
            )
        st.session_state["cluster_scatter_task_ids"] = scatter_data["task_ids"]
        st.session_state["cluster_scatter_groups"] = group_task_ids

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
        if scatter_event is None or not getattr(scatter_event, "selection", None):
            return None
        selection = scatter_event.selection
        points = selection.get("points", []) if hasattr(selection, "get") else []
        if not points:
            return None

        point = points[0]
        curve_number = point.get("curve_number")
        point_index = point.get("point_index")
        if curve_number is not None and point_index is not None:
            groups = st.session_state.get("cluster_scatter_groups") or []
            try:
                return int(groups[int(curve_number)][int(point_index)])
            except (IndexError, KeyError, TypeError, ValueError):
                pass

        hover = point.get("text")
        if isinstance(hover, str) and "任务单: " in hover:
            head = hover.split("任务单: ", 1)[1].split("<br>", 1)[0]
            try:
                return int(head)
            except ValueError:
                return None
        return None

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
        panel_df = pd.DataFrame(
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
        st.dataframe(panel_df, width="stretch", hide_index=True, key="recurrence_panel")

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
        """渲染缺陷明细表（含筛选 + 联动 + 研发云链接），返回过滤后表和选择事件。

        联动来源：帕累托图选中根因 → 根因筛选；改进措施帕累托选中措施 →
        改进措施筛选；规范违规分布选中条款 → 规范条款筛选（再次点击取消
        选择即恢复"全部"）；聚类散点图选中点位 → 只留该 urId（#43）。
        """
        # 从帕累托图联动获取选中根因
        selected_cause = self._pareto_selected_cause(pareto_event)
        # 从改进措施帕累托联动获取选中措施
        selected_measure = self._improvement_selected_measure(imp_event)
        # 从规范违规分布联动获取选中条款
        selected_rule = self._violation_selected_rule(violation_event, violation_df)
        # 从聚类散点图联动获取选中 urId（#43）
        selected_urid = self._scatter_selected_urid(scatter_event)
        if selected_rule:
            st.caption(
                f"已联动规范违规分布选中条款: **{selected_rule}**（点击该行取消选择可恢复全部）"
            )
        if selected_urid is not None:
            st.caption(
                f"已联动聚类散点图选中故障单: **{selected_urid}**"
                "（在散点图上点击空白处取消选择可恢复全部）"
            )

        # 筛选控件
        filter_col1, filter_col2, filter_col3, filter_col4, filter_col5 = st.columns(5)
        with filter_col1:
            cause_options = ["全部"] + sorted(detail_df["首要根因"].unique().tolist())
            default_cause = selected_cause if selected_cause in cause_options else "全部"
            cause_sel = st.selectbox(
                "按根因筛选",
                cause_options,
                index=cause_options.index(default_cause),
                key="cause_filter",
            )
        with filter_col2:
            measure_options = (
                ["全部"] + imp_summary_df["改进措施"].tolist()
                if imp_summary_df is not None and not imp_summary_df.empty
                else ["全部"]
            )
            default_measure = selected_measure if selected_measure in measure_options else "全部"
            measure_sel = st.selectbox(
                "按改进措施筛选",
                measure_options,
                index=measure_options.index(default_measure),
                key="measure_filter",
            )
        with filter_col3:
            rule_options = ["全部"] + sorted(
                detail_df["规范违规"].str.split("; ").explode().unique().tolist()
                if not detail_df.empty
                else []
            )
            default_rule = selected_rule if selected_rule in rule_options else "全部"
            rule_sel = st.selectbox(
                "按规范条款筛选",
                rule_options,
                index=rule_options.index(default_rule),
                key="rule_filter",
            )
        with filter_col4:
            code_options = ["全部", "是", "否"]
            code_sel = st.selectbox("按代码变更筛选", code_options, key="code_filter")
        with filter_col5:
            only_violation = st.checkbox("仅看有违规的", key="only_violation")
            hide_no_cause = st.checkbox("隐藏无根因", key="hide_no_cause")

        # 应用筛选（掩码先初始化，搜索/联动/筛选逐层叠加）
        mask = pd.Series(True, index=detail_df.index)
        # 文本搜索（#18a）：纯数字按 urId 精确匹配，否则按标题关键字子串（不区分大小写）
        search_query = st.text_input(
            "🔍 搜索（urId 或标题关键字）",
            value="",
            key="detail_search",
            placeholder="如 11844486 或 数据库",
        )
        search_mask = self._search_mask(detail_df, search_query)
        if search_mask is not None:
            mask &= search_mask

        if cause_sel != "全部":
            mask &= detail_df["首要根因"] == cause_sel
        if measure_sel != "全部":
            # 措施文本在摘要列以 [priority]measure 形式完整出现，regex=False 防误解释
            mask &= detail_df["改进建议摘要"].str.contains(measure_sel, na=False, regex=False)
        if rule_sel != "全部":
            mask &= detail_df["规范违规"].str.contains(rule_sel, na=False)
        if code_sel != "全部":
            mask &= detail_df["有代码变更"] == code_sel
        if only_violation:
            mask &= detail_df["违规数"] > 0
        if hide_no_cause:
            mask &= detail_df["首要根因"] != "无根因"
        if selected_urid is not None:
            # 散点图联动是"定位单点"，优先级最高：选中后只留这一起
            mask &= detail_df["urId"] == selected_urid
        filtered: pd.DataFrame = detail_df.loc[mask]

        st.caption(f"筛选结果: {len(filtered)} 起")

        if filtered.empty:
            if search_mask is not None:
                st.info(
                    f"没有匹配「{search_query.strip()}」的故障单——"
                    "纯数字按 urId 精确匹配，请确认编号；或换个标题关键字"
                )
            else:
                st.info("无匹配记录")
            return filtered, None

        # 明细表：研发云链接用 LinkColumn，单行选择用于联动详情
        column_config = {
            "urId": st.column_config.NumberColumn("urId", width="small"),
            "研发云链接": st.column_config.LinkColumn(
                "研发云链接", display_text="查看", width="small"
            ),
        }
        selection = st.dataframe(
            filtered,
            width="stretch",
            height=400,
            hide_index=True,
            column_config=column_config,
            on_select="rerun",
            selection_mode="single-row",
            key="detail_table",
        )
        return filtered, selection

    @staticmethod
    def _search_mask(detail_df: pd.DataFrame, query: str) -> pd.Series | None:
        """#18a 文本搜索判据：urId 或标题关键字 → 布尔掩码。

        纯数字 ⇒ urId 精确匹配（避免 118 命中 11844486 的子串误伤）；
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
        selection = getattr(pareto_event, "selection", None) if pareto_event else None
        if not selection:
            return None
        points = selection.get("points", []) if hasattr(selection, "get") else []
        bar_points = [p for p in points if p.get("curve_number", 0) == 0]
        if bar_points:
            return str(bar_points[0].get("x"))
        return None

    @staticmethod
    def _improvement_selected_measure(imp_event: Any) -> str | None:
        """从改进措施帕累托选择事件提取选中的措施文本（curve_number==0 过滤）。"""
        selection = getattr(imp_event, "selection", None) if imp_event else None
        if not selection:
            return None
        points = selection.get("points", []) if hasattr(selection, "get") else []
        bar_points = [p for p in points if p.get("curve_number", 0) == 0]
        if bar_points:
            return str(bar_points[0].get("x"))
        return None

    @staticmethod
    def _violation_selected_rule(
        violation_event: Any, violation_df: pd.DataFrame | None
    ) -> str | None:
        """从规范违规分布表选择事件提取选中的条款 ID（规范条款列）。"""
        if violation_event is None or violation_df is None:
            return None
        if not getattr(violation_event, "selection", None):
            return None
        sel = violation_event.selection
        rows = sel.get("rows", []) if hasattr(sel, "get") else []
        if not rows:
            return None
        try:
            return str(violation_df.iloc[rows[0]]["规范条款"])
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

        # 根因（含结论域复审状态：pending_rebuild 顶部提示 + 未复审标记 + 条目裁决标注）
        st.markdown("#### 根因分析")
        conclusion_review = detail.get("conclusion_review") or {}
        if not isinstance(conclusion_review, dict):
            conclusion_review = {}
        if conclusion_review.get("conclusion_status") == "pending_rebuild":
            st.warning("⚠️ 本单复盘结论已全部被结论域复审撤销，标记待人工重建（不自动重算）")
        elif not conclusion_review:
            st.caption("结论未经结论域 Delphi 复审（未启用或复审前数据）")
        for rc in detail.get("root_causes", []):
            verdict = rc.get("conclusion_verdict", "")
            if verdict == "diverged" and conclusion_review.get("reviewer_error"):
                suffix = " — 复审失败待人工"
            else:
                suffix = {
                    "confirmed": " — 复审确认",
                    "diverged": " — 专家分歧，待人工裁决",
                    "refuted": " — 复审撤销",
                    "insufficient_evidence": " — 复审撤销（证据不足）",
                }.get(verdict, "")
            st.markdown(f"- **[{rc.get('cause_type', '')}]** {rc.get('description', '')}{suffix}")
            if rc.get("evidence"):
                st.caption("证据: " + "; ".join(str(e)[:100] for e in rc["evidence"][:3]))

        # 规范违规
        st.markdown("#### 规范违规")
        if detail.get("violations"):
            for v in detail["violations"]:
                st.markdown(
                    f"- **{v.get('rule_id', '')}**: {v.get('rule_name', '')} "
                    f"(严重度: {v.get('severity', '')})"
                )
                if v.get("justification"):
                    st.caption(f"认定说明: {v['justification']}")
        else:
            st.info("无规范违规")

        # 违规认定复核记录（人工/程序复核的审计线索，有记录时展示）
        review = detail.get("violation_review") or {}
        if isinstance(review, dict) and review:
            with st.expander("🧾 违规认定复核记录", expanded=False):
                st.caption(
                    f"复核时间: {review.get('reviewed_at', '')} ｜ 复核方: {review.get('reviewer', '')}"
                )
                if review.get("scope"):
                    st.caption(f"核查范围: {review['scope']}")
                if review.get("method"):
                    st.caption(f"复核方法: {review['method']}")
                if review.get("conclusion"):
                    st.markdown(f"**结论**: {review['conclusion']}")
                for item in review.get("items", []) or []:
                    st.markdown(
                        f"- **[{item.get('rule_id', '')}] {item.get('rule_name', '')}**"
                        f" — 处置: {item.get('disposition', '')}"
                    )
                    orig_ev = item.get("original_evidence") or []
                    if orig_ev:
                        st.caption("原证据: " + " ｜ ".join(str(e)[:120] for e in orig_ev[:3]))
                    if item.get("reason"):
                        st.caption(f"认定说明: {item['reason']}")

        # Delphi 复审记录（多专家匿名共识裁决，固化于复盘引擎）
        delphi = detail.get("delphi_review") or {}
        if isinstance(delphi, dict) and delphi.get("items"):
            with st.expander("⚖️ 违规 Delphi 复审（多专家共识）", expanded=False):
                st.caption(
                    f"复审时间: {delphi.get('reviewed_at', '')} ｜ 方法: "
                    f"{delphi.get('method', '')} ｜ 专家: "
                    f"{', '.join(delphi.get('reviewers', []))}（独立匿名会话）"
                )
                VERDICT_CN = {
                    "violation": "违规成立",
                    "false_positive": "误报（撤销）",
                    "insufficient_evidence": "证据不足（撤销）",
                    "diverged": "专家分歧（待人工裁决）",
                }
                for item in delphi.get("items", []) or []:
                    verdict = item.get("final_verdict", "")
                    st.markdown(
                        f"- **[{item.get('rule_id', '')}]** → "
                        f"**{VERDICT_CN.get(verdict, verdict)}**"
                        f"（共识: {'是' if item.get('consensus') else '否'}，"
                        f"{item.get('rounds', '')}轮）"
                    )
                    if item.get("reason"):
                        st.caption(f"裁决理由: {item['reason']}")
                    for op in item.get("opinions", []) or []:
                        st.caption(
                            f"　· 专家[{op.get('reviewer', '')}] R{op.get('round', '')}: "
                            f"{VERDICT_CN.get(op.get('verdict', ''), op.get('verdict', ''))}"
                            f" — {str(op.get('reason', ''))[:120]}"
                        )
                manual = delphi.get("manual_review") or {}
                if manual:
                    st.caption(f"人工核查: {manual.get('reviewer', '')}")
                    for m in manual.get("items", []) or []:
                        st.caption(f"　· [{m.get('rule_id', '')}] {m.get('reason', '')}")

        # 结论域复审记录（多专家匿名共识裁决复盘结论）
        if conclusion_review.get("items") or conclusion_review.get("revoked"):
            with st.expander("🧠 结论域 Delphi 复审（多专家共识）", expanded=False):
                st.caption(
                    f"复审时间: {conclusion_review.get('reviewed_at', '')} ｜ 方法: "
                    f"{conclusion_review.get('method', '')}"
                )
                if conclusion_review.get("reviewer_error"):
                    st.warning("复审专家全部调用失败，结论未经真实复核（保守保留），待人工甄别")
                if conclusion_review.get("conclusion_status") == "pending_rebuild":
                    st.warning("本单复盘结论已全部撤销，标记待人工重建（不自动重算）")
                RC_VERDICT_CN = {
                    "confirmed": "复审确认",
                    "refuted": "复审撤销（反证成立）",
                    "insufficient_evidence": "复审撤销（证据不足）",
                    "diverged": "专家分歧（待人工裁决）",
                }
                for item in conclusion_review.get("items", []) or []:
                    verdict = item.get("final_verdict", "")
                    st.markdown(
                        f"- **[{item.get('cause_type', '')}]** → "
                        f"**{RC_VERDICT_CN.get(verdict, verdict)}**"
                        f"（共识: {'是' if item.get('consensus') else '否'}，"
                        f"{item.get('rounds', '')}轮）"
                    )
                    if item.get("reason"):
                        st.caption(f"裁决理由: {item['reason']}")
                for item in conclusion_review.get("revoked", []) or []:
                    st.markdown(
                        f"- ~~**[{item.get('cause_type', '')}]** "
                        f"{str(item.get('description', ''))[:80]}~~ 已撤销"
                    )
                    if item.get("conclusion_reason"):
                        st.caption(f"撤销理由: {item['conclusion_reason']}")

        # 改进建议
        st.markdown("#### 改进建议")
        for imp in detail.get("improvements", []):
            st.markdown(
                f"- **[{'🔴高' if imp.get('priority') == 'high' else '🟡中' if imp.get('priority') == 'medium' else '🟢低'}] "
                f"{imp.get('measure', '')}**"
            )
            if imp.get("acceptance_criteria"):
                st.caption(f"验收标准: {imp['acceptance_criteria']}")
            if imp.get("rule_ids"):
                st.caption(f"关联规范: {', '.join(imp['rule_ids'])}")

        # 深度根因分析（5 层追问）
        deep = detail.get("deep_root_causes") or {}
        if deep:
            st.markdown("#### 深度根因分析（5层追问）")
            meta_bits = []
            if deep.get("problem_category"):
                meta_bits.append(f"问题分类: **{deep['problem_category']}**")
            if deep.get("initial_cause"):
                meta_bits.append(f"初步归因: {deep['initial_cause']}")
            if meta_bits:
                st.markdown(" · ".join(meta_bits))
            for rc in deep.get("deep_root_causes", []):
                title_head = str(rc.get("root_cause", ""))[:60]
                with st.expander(f"[{rc.get('layer', '')}] {title_head}"):
                    st.markdown(f"**为什么**: {rc.get('why_reason', '')}")
                    st.caption(f"证据: {rc.get('evidence', '')}")
            acts = deep.get("actionable_improvements") or []
            if acts:
                st.markdown("**可落地改进行动:**")
                for a in acts:
                    st.markdown(
                        f"- [{a.get('priority', '')}] ({a.get('type', '')} → 责任方: {a.get('owner', '')}) "
                        f"{a.get('action', '')}"
                    )
            checks = deep.get("checklist_recommendations") or []
            if checks:
                st.caption("Checklist 建议: " + " ｜ ".join(str(c) for c in checks[:6]))

            # 需求-测试传导链例行检查结论（旧数据无此字段时隐藏）
            req_check = deep.get("requirement_check") or {}
            if isinstance(req_check, dict) and req_check:
                st.markdown("**需求-测试传导链例行检查:**")
                st.markdown(
                    f"- 需求源头规则定义: **{req_check.get('rule_defined_in_requirement', '证据不足')}**"
                    f" ｜ 测试覆盖: **{req_check.get('test_covered', '证据不足')}**"
                )
                conclusion = str(req_check.get("conclusion", "")).strip()
                if conclusion:
                    st.caption(conclusion)

        # 图片证据（截图提取内容）
        img_ev = detail.get("image_evidence")
        if img_ev:
            with st.expander("📷 图片证据（截图提取内容）", expanded=False):
                st.text(str(img_ev)[:4000])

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

        try:
            config = ConfigManager(None).load(validate=False)
            cache_path = Path(config.cache.db_path)
        except Exception as e:
            st.warning(f"报告生成需要读取配置（cache.db_path），当前环境不可用：{e}")
            return

        try:
            with CacheManager(db_path=cache_path) as cache_manager:
                content, analysis = render_single_report(cache_manager, urid, fmt)
        except LookupError:
            st.warning(
                f"工单 {urid} 不在缓存（cache.task 表）——请先执行 "
                f"`fault-analyzer fetch`/`analyze`，再回来生成报告"
            )
            return
        except Exception as e:
            st.warning(f"报告生成失败：{e}")
            return

        stem = single_stem(analysis, urid)
        ext = REPORT_FILE_EXTENSIONS[fmt]
        if not has_analysis(analysis):
            st.caption(
                "该任务无分析产物，以下为基本信息版报告（文件名含 basic_）；"
                "执行 `analyze single <id>` 后可生成完整分析报告"
            )
        with st.expander("👁 报告预览", expanded=False):
            if fmt == ReportFormat.MARKDOWN:
                st.markdown(content)
            elif fmt == ReportFormat.JSON:
                import json

                try:
                    st.json(json.loads(content))
                except json.JSONDecodeError:  # pragma: no cover - generate_single 恒产合法 JSON
                    st.code(content, language="json")
            else:
                st.code(content, language="html")
        mime = {
            ReportFormat.MARKDOWN: "text/markdown",
            ReportFormat.HTML: "text/html",
            ReportFormat.JSON: "application/json",
        }[fmt]
        st.download_button(
            "⬇️ 下载报告",
            data=content.encode("utf-8"),
            file_name=f"{stem}.{ext}",
            mime=mime,
            key=f"report_download_{urid}",
        )

    @staticmethod
    def _get_selected_urid(filtered: pd.DataFrame, selection: Any) -> int | None:
        """从明细表选择事件提取选中的 urId。"""
        if selection is None or not getattr(selection, "selection", None):
            return None
        sel = selection.selection
        rows = sel.get("rows", []) if hasattr(sel, "get") else []
        if not rows:
            return None
        try:
            return int(filtered.iloc[rows[0]]["urId"])
        except (IndexError, KeyError, ValueError):
            return None


def main() -> None:
    """主入口"""
    ui = FaultAnalysisUI()
    ui.run()


if __name__ == "__main__":
    main()
