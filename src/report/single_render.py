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

from typing import Any

from src.report.generator import ReportFormat, ReportGenerator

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
    content = gen.generate_single(task_data=task_data, format=fmt, **analysis_kwargs(analysis))
    return content, analysis
