"""阶段状态判定与失败上报（从 pipeline.py 拆出，Gate 4 large-file，2026-12-17）。

`aggregate_stage_status`（子阶段状态聚合）、`_review_stage_outcome` /
`_log_review_failure`（结论域与违规域复审的状态映射与异常留痕）、
`_record_unexpected_failure` / `_exception_summary`（顶层兜底的脱敏异常摘要）
同属"阶段边界怎么判、失败怎么记"，与编排顺序无关，故整块搬出。

函数体原样搬运；`pipeline.py` 以别名保有这些方法（`self._exception_summary(...)`、
`AnalysisPipeline._exception_summary(...)` 等既有调用面与测试注入点不变），
`aggregate_stage_status` 仍从 `src.analyzer.pipeline` re-export。
"""

from pathlib import Path
from typing import Any

from loguru import logger

from src.analyzer.pipeline_models import (
    STAGE_DEGRADED,
    STAGE_DELPHI_REVIEW,
    STAGE_FAILED,
    STAGE_NO_MATERIAL,
    STAGE_SUCCESS,
    PipelineResult,
)


def _all_no_material(statuses: list[str]) -> bool:
    """非空且**每一项**都是 no_material。

    空列表**不算**"均 no_material"——没有子阶段时该报 success，不是 no_material。
    """
    return bool(statuses) and all(s == STAGE_NO_MATERIAL for s in statuses)


def aggregate_stage_status(statuses: list[str]) -> str:
    """聚合子阶段状态为 delphi_review 一键的取值（#26 REQ-3 定稿规则）。

    任一 failed → failed；均 no_material → no_material；任一 degraded → degraded；
    否则 success。

    ⚠️ 判定顺序即优先级，不可重排：`failed` 最高，`no_material` 次之
    （且要求**非空**列表），`degraded` 再次。
    """
    if STAGE_FAILED in statuses:
        return STAGE_FAILED
    if _all_no_material(statuses):
        return STAGE_NO_MATERIAL
    if STAGE_DEGRADED in statuses:
        return STAGE_DEGRADED
    return STAGE_SUCCESS


def _record_unexpected_failure(
    self: Any, result: PipelineResult, task_id: int, error: Exception
) -> None:
    """顶层兜底：记结构化摘要（不含任何变量值），并给对外的安全错误文案。

    #31（方案③ 摘要 + 关联 ID）：兜底此前只留 exception_type，代价是**对内也
    掩蔽**——线上某单失败后只能拿到"RuntimeError + task_id"，不知炸在哪一步，
    只能翻 traceback。这里补一份**结构化摘要**：异常**最内层**的
    文件名:行号 + 抛异常的函数名 + 异常类型 + 本单执行到哪一步(operation)。

    为什么这样不破坏既有不变式：摘要里**一个变量值都不带**——没有 str(error)、
    没有源码行文本、没有异常 args。被测试钉住的契约是"日志不含异常消息体"
    （tests/analyzer/test_pipeline_refactored.py::test_run_single_redacts_unexpected_exception
    用 sentinel 字符串同时锁 result 与 log 两侧），本摘要天然满足它：
    文件名/行号/函数名/异常类型都不是异常消息。

    安全掩蔽：意外异常消息可能含敏感内容（URL/密钥/SQL），不写入对外结果；
    排查通过日志中的 correlation_id + exception_type + task_id 关联。
    """
    summary = self._exception_summary(error)
    logger.bind(
        task_id=task_id,
        exception_type=type(error).__name__,
        exception_site=summary,
    ).error("Analysis pipeline failed | site={}", summary)
    result.error = "Analysis failed due to an internal error"


def _review_stage_outcome(
    *,
    has_material: bool,
    produced: Any,
    before: int,
    result: PipelineResult,
) -> str:
    """复审阶段跑完后的状态映射（结论域与违规域共用，两域口径必须对称）。

    - 没有素材（无结论 / 无初筛候选）⇒ no_material
    - 复审器未启用/无凭据（产物 None）⇒ degraded
    - 否则按 degradations 增量：新增即 degraded，否则 success
    """
    if not has_material:
        return STAGE_NO_MATERIAL
    if produced is None:
        return STAGE_DEGRADED
    return STAGE_DEGRADED if len(result.degradations) > before else STAGE_SUCCESS


def _log_review_failure(self: Any, result: PipelineResult, domain: str, error: Exception) -> str:
    """复审异常：只记类别（不透传消息）+ 返回 failed（局部捕获不冒泡）。"""
    stage = f"{STAGE_DELPHI_REVIEW}.{domain}"
    logger.bind(
        task_id=result.task_id,
        stage=stage,
        exception_type=type(error).__name__,
    ).warning("Aux stage failed | stage={}", stage)
    return STAGE_FAILED


def _exception_summary(error: BaseException) -> str:
    """异常的结构化**脱敏**摘要（#31 方案③）：`文件:行号 函数名（异常类型）`。

    只取 traceback **最内层**那一帧（真正抛出点，不是本兜底帧），且只取**位置与名字**
    ——不取 `str(error)`、不取异常 args、不取源码行文本。这样既能回答"炸在哪一步"
    （此前只能拿到 `RuntimeError` + task_id），又不违反"日志不含异常消息体"的既有契约
    （该契约由 `test_run_single_redacts_unexpected_exception` 用 sentinel 同时锁 result
    与 log 两侧）。

    任何一步取不到都退回降级形态（例如 `line=?` / `file=?`），**绝不**为了凑信息去
    `str(error)`——那正是要避免的泄露面。traceback 本身不可用时返回 "(site unknown)"。
    """
    tb = error.__traceback__
    if tb is None:
        return "(site unknown)"
    innermost = tb
    while innermost.tb_next is not None:
        innermost = innermost.tb_next
    frame = innermost.tb_frame
    filename = Path(frame.f_code.co_filename).name or "?"
    function = frame.f_code.co_name or "?"
    return f"{filename}:{innermost.tb_lineno} {function}() [{type(error).__name__}]"
