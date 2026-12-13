"""单故障报告渲染的唯一入口（#18b：CLI 与 UI 必须同源）。

历史病灶（issue #18 判据原文）：UI 曾被要求"下载到的字节与
`fault-analyzer report --format <同一格式>` 落盘内容一致，**不要在 UI 里
另写一份渲染逻辑**——那是 #13 刚刚铲掉的双实现形态。

因此 CLI 的 `report generate <id>` 与 Streamlit UI 的报告预览/下载都走
本模块的 `render_single_report`：同一份 task_data（cache.task 表）+
同一份分析产物（cache.analysis 表，#67 写侧）+ 同一个
`ReportGenerator.generate_single` 调用 ⇒ 字节级同源（唯一自由度是
`generated_at` 时间戳，属模板固有字段，测试里冻结后即可精确比对）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from src.report.generator import (
    ChartData,
    ReportData,
    ReportFormat,
    ReportGenerator,
    ReportType,
    TableData,
)

# 缓存记录里可能存在的分析产物字段名 == generate_single 的参数名
ANALYSIS_FIELDS = (
    "segments",
    "labels",
    "root_causes",
    "violations",
    "code_change_analysis",
    "standard_matches",
    # #64：缓存里存了成因才能渲染"为什么这一节是空的"；老缓存没这个键 ⇒ None ⇒ 整节不出现
    "standards_match_mode",
    "conclusion_review",
    "delphi_review",
    "improvements",
    # #26 REQ-3：六阶段执行状态元信息（机器可判）。老缓存没有这个键 ⇒ falsy ⇒ 不传，
    # 渲染层按空处理；与写侧 analysis_payload 的 truthy 过滤同语义。
    "stage_status",
    # #51：数据库脚本证据（解析事实 + 回退留痕）。老缓存缺键 falsy 跳过——
    # summary 为 None 时「数据库脚本证据」整节不出现；脱敏边界（R-6）：
    # 原始 sql_scripts 不在此列，也不该进任何渲染面。
    "sql_change_summary",
    "sql_probe_chain",
    # 深度根因（5 层追问）：并入「根因分析」段渲染。老缓存缺键 ⇒ 空 ⇒ 该块不出现，
    # 与写侧 truthy 过滤同语义。
    "deep_root_causes",
)

# 判"有没有分析产物"的实质键——必须是 ANALYSIS_FIELDS 的子集（子集关系由
# tests/report/test_output_surface.py::TestAnalysisFieldAlignment 锁住，防止
# 渲染面与判据面各自演化后错位）。
ANALYSIS_SUBSTANCE_FIELDS = (
    "labels",
    "root_causes",
    "violations",
    "improvements",
)


def analysis_kwargs(analysis: dict[str, Any]) -> dict[str, Any]:
    """把分析产物里已有的字段全部传给渲染层（缺的键自然跳过）。

    #67 起 `analysis` 来自 CacheManager.load_analysis（写侧：pipeline 收尾落库），
    不再是原始工单记录——键契约不变（ANALYSIS_FIELDS），值走 truthy 过滤与
    写侧 analysis_payload 保持一致。
    """
    return {key: analysis.get(key) for key in ANALYSIS_FIELDS if analysis.get(key)}


def has_analysis(analysis: dict[str, Any]) -> bool:
    """分析产物是否含实质内容（ANALYSIS_SUBSTANCE_FIELDS 任一非空）。"""
    return any(analysis.get(key) for key in ANALYSIS_SUBSTANCE_FIELDS)


def single_stem(analysis: dict[str, Any], task_id: int) -> str:
    """报告文件名主干（#67 止血语义，v0.5.1 行为原样保留）。

    有分析产物 ⇒ `task_<id>_report`；无 ⇒ `task_<id>_basic_report`——
    仍含 `report`，所以 `report list` 的 `*report*.md` 通配看得见它。
    """
    return f"task_{task_id}_report" if has_analysis(analysis) else f"task_{task_id}_basic_report"


def render_single_report(
    cache_manager: Any,
    task_id: int,
    fmt: ReportFormat,
    generator: ReportGenerator | None = None,
) -> tuple[str, dict[str, Any]]:
    """从缓存渲染单任务报告：CLI 与 UI 的共同路径（同源即字节一致的前提）。

    Returns:
        (报告内容字符串, 该任务的 analysis 记录——无则为 {})

    Raises:
        LookupError: 任务不在缓存（调用方决定对用户说什么；CLI 提示先 fetch，
            UI 显示空态提示——文案面属于调用方，渲染链不管说话）。
    """
    task_data = cache_manager.load_task(task_id)
    if not task_data:
        raise LookupError(f"任务 {task_id} 不在缓存中")
    analysis = cache_manager.load_analysis(task_id) or {}
    gen = generator if generator is not None else ReportGenerator()
    # 图表数据与 Excel 分支同源：都来自 `_excel_charts(analysis)` 这一处产出，
    # 所以同一任务的 JSON/HTML 与 Excel 里的计数**必然一致**，不靠两边手抄对齐。
    content = gen.generate_single(
        task_data=task_data,
        format=fmt,
        charts=_charts_for_html(_excel_charts(analysis), fmt),
        **analysis_kwargs(analysis),
    )
    return content, analysis


def build_excel_report_data(
    task_data: dict[str, Any], analysis: dict[str, Any], task_id: int
) -> ReportData:
    """把缓存的 task/analysis 映射成 `ReportData`（Excel 三 sheet 的入参）。

    **只放"确定存在且对人有意义"的东西**，不放原始 JSON 转储——Excel 是给人看的
    汇总面，塞满嵌套 dict 的单元格既读不了也撑不住列宽。

    表格口径：谁有数据才出现谁的 sheet 内容（空分析的单子仍出摘要 + 任务关键字段），
    不为了"看起来丰富"编造空表。
    """
    return ReportData(
        title=f"故障复盘分析报告 - {task_id}",
        type=ReportType.DETAILED,
        generated_at=_now(),
        summary=_excel_summary(task_data, task_id),
        charts=_excel_charts(analysis),
        tables=_excel_tables(analysis),
    )


def _now() -> Any:
    """当前时间（延迟导入：模块顶层不需要 datetime）。"""
    from datetime import datetime

    return datetime.now()


#: 摘要 sheet 的 (展示名, task_data 候选键)。顺序即 Excel 里的行序。
_SUMMARY_FIELDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("标题", ("taskName", "title")),
    ("处理人", ("handlerName",)),
    ("状态", ("statusName",)),
    ("创建时间", ("createTime",)),
)


def _excel_summary(task_data: dict[str, Any], task_id: int) -> dict[str, Any]:
    """摘要 sheet：任务关键字段，**空值不出现**（空串在 Excel 里是噪音）。"""
    summary: dict[str, Any] = {"故障单号": task_id}
    for label, keys in _SUMMARY_FIELDS:
        value = _first_present(task_data, keys)
        if value != "":
            summary[label] = value
    return summary


def _excel_tables(analysis: dict[str, Any]) -> list[TableData]:
    """有数据的段才出表——不为"看起来丰富"编造空表。"""
    tables: list[TableData] = []
    for title, key, headers in _EXCEL_TABLES:
        rows = _rows_for(analysis.get(key))
        if rows:
            tables.append(TableData(title=title, headers=list(headers), rows=rows))
    return tables


#: 图表规格：(标题, analysis 字段, 取值键, 图类型)。
#: **只统计已有事实**——不做加权、不做评分、不引入新指标；每张图就是"某一列的分组计数"。
_CHART_SPECS: tuple[tuple[str, str, str, str], ...] = (
    ("规范匹配分布", "standard_matches", "relation", "bar"),
    ("根因类别分布", "root_causes", "cause_type", "bar"),
    ("改进建议优先级", "improvements", "priority", "bar"),
)


def _excel_charts(analysis: dict[str, Any]) -> list[ChartData]:
    """按 `_CHART_SPECS` 生成图表数据；某字段没有可取的分组值时**不生成该图**。

    为什么不做"没有数据也给张空图"：Excel 里一张 0/0 的图比没有图更容易被误读成
    "统计结果是 0"。宁可少一张图，也不给一个看起来有内容的空壳。
    """
    charts: list[ChartData] = []
    for title, field, key, kind in _CHART_SPECS:
        counts = _count_by(analysis.get(field), key)
        if not counts:
            continue
        labels = sorted(counts)
        charts.append(
            ChartData(
                type=kind,
                title=title,
                labels=labels,
                datasets=[{"label": "数量", "data": [counts[label] for label in labels]}],
            )
        )
    return charts


def _count_by(items: Any, key: str) -> dict[str, int]:
    """按 `items[*][key]` 分组计数；形状不符或该键为空的条目跳过。

    与 `_rows_for` 同一容错口径：报告面不该因为一条记录缺字段就整体失败。
    """
    if not isinstance(items, list):
        return {}
    counts: dict[str, int] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        value = item.get(key)
        if value in (None, ""):
            continue
        label = str(value)
        counts[label] = counts.get(label, 0) + 1
    return counts


#: (sheet 内表格标题, analysis 字段, 表头)。顺序即 Excel 里的呈现顺序。
_EXCEL_TABLES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("根因分析", "root_causes", ("类别", "描述", "证据")),
    ("规范违规", "violations", ("规则 ID", "说明", "证据")),
    ("改进建议", "improvements", ("优先级", "措施", "验收标准")),
)


def _rows_for(items: Any) -> list[list[Any]]:
    """把一个 analysis 字段转成表格行；形状不符的条目跳过而不是猜。

    行形状按字段各自的字典键取，取不到的列留空——**不抛错**：报告面不该因为
    某条记录缺字段就整体失败（与 `_jsonify_value` 的容错口径一致）。
    """
    if not isinstance(items, list):
        return []
    return [_row_for(item) for item in items if isinstance(item, dict)]


#: 表格三列各自的候选键（按序取第一个非空）。三段的字段名不同，故各列一份候选表。
_COLUMN_KEYS: tuple[tuple[str, ...], ...] = (
    ("cause_type", "rule_id", "priority"),
    ("description", "message", "measure"),
    ("evidence", "acceptance_criteria"),
)


def _first_present(item: dict[str, Any], keys: tuple[str, ...]) -> Any:
    """按候选键顺序取第一个非空值。"""
    for key in keys:
        value = item.get(key)
        if value not in (None, ""):
            return value
    return ""


def _row_for(item: dict[str, Any]) -> list[Any]:
    """一条记录 → 一行三列（类别/说明/证据）。缺的列留空，不猜。"""
    first, second, third = _COLUMN_KEYS
    return [
        _first_present(item, first),
        _first_present(item, second),
        _evidence_cell(_first_present(item, third)),
    ]


def _evidence_cell(value: Any) -> str:
    """证据列归一：列表拼成分号串，其余转字符串。"""
    if isinstance(value, list):
        return "; ".join(str(v) for v in value)
    return str(value) if value not in (None, "") else ""


def _charts_for_html(charts: list[ChartData], fmt: ReportFormat) -> list[dict[str, Any]]:
    """图表数据 → 模板/JSON 吃的 dict；HTML 额外补一个 `percent` 列表。

    **只给 HTML 补**：条形宽度是渲染期派生值，不属于"事实"。
    把它写进 JSON 会让下游看到一份既非原始计数、又非稳定口径的冗余字段，
    而 `_excel_charts` 的计数才是唯一事实源（Excel 与 JSON 都读它）。

    `percent` 的口径：每张图**以自己的最大值为 100%**，不是占全库比例——
    不同图的量纲不可比，混成统一分母会让"1 条违规"看起来和"1 条改进建议"无关。
    """
    out: list[dict[str, Any]] = []
    for chart in charts:
        item = chart.to_dict()
        if fmt is ReportFormat.HTML:
            item["percent"] = _bar_percents(chart)
        out.append(item)
    return out


def _chart_values(chart: ChartData) -> list[int]:
    """取第一组数据系列的值（无系列时返回空列表）。"""
    if not chart.datasets:
        return []
    return [int(v) for v in (chart.datasets[0].get("data") or [])]


def _bar_percents(chart: ChartData) -> list[int]:
    """把每个数据点换算成条形宽度百分比（相对本图最大值）。

    全零时返回全 0 而不是抛除零——一条"没有可统计维度"的图不该让整份报告失败。
    """
    data = _chart_values(chart)
    peak = max(data, default=0)
    if peak <= 0:
        return [0 for _ in data]
    return [round(v * 100 / peak) for v in data]


def render_single_excel(
    cache_manager: Any,
    task_id: int,
    output: Path,
    generator: ReportGenerator | None = None,
) -> Path:
    """从缓存渲染单任务 **Excel** 报告，返回落盘路径。

    为什么单独一条函数、不复用 `render_single_report`：
    Excel 是**二进制 + 多 sheet**，走的是 `ReportGenerator.generate()` →
    `_export_excel()` 那条链（`ReportData` 是它的入参形状），而
    `render_single_report` 返回的是**文本**（markdown/html/json 共用一份 payload）。
    两者数据源仍相同——都从 `cache_manager.load_task/load_analysis` 取，
    所以"同一个任务在三种文本格式与 Excel 里说的是一回事"是结构性的，
    不靠两边手抄对齐。

    这也是 `ReportFormat.EXCEL` 此前"实现了却没人能调到"的补齐点：
    `parse_report_format("excel")` 一直能解析、`generate()` 一直有 EXCEL 分支，
    唯独 CLI 的 `_SINGLE_FORMATS` 把它排除了（文档却宣称可用）。

    Args:
        cache_manager: 提供 `load_task` / `load_analysis` 的缓存管理器。
        task_id: 故障单号。
        output: 输出目录（文件名为 `task_<id>_report.xlsx`）。
        generator: 可注入（测试用）；缺省新建。

    Returns:
        实际落盘的 `.xlsx` 路径。

    Raises:
        LookupError: 任务不在缓存。
    """
    task_data = cache_manager.load_task(task_id)
    if not task_data:
        raise LookupError(f"任务 {task_id} 不在缓存中")
    analysis = cache_manager.load_analysis(task_id) or {}
    gen = generator if generator is not None else ReportGenerator()
    # `generate()` 从 `self.output_dir` 拼路径，所以目录必须在这里给定——
    # 注入的 generator 可能没设过它，统一覆盖一次，保证 `--output` 不被忽略。
    output.mkdir(parents=True, exist_ok=True)
    gen.output_dir = output
    gen._output_dir = output
    data = build_excel_report_data(task_data, analysis, task_id)
    result = gen.generate(
        data, format=ReportFormat.EXCEL, filename=f"{single_stem(analysis, task_id)}.xlsx"
    )
    # EXCEL 分支恒返回 Path（`_export_excel_with_path` 的契约）；字符串分支不可能到达。
    assert isinstance(result, Path), f"Excel 导出应返回 Path，实得 {type(result).__name__}"
    return result
