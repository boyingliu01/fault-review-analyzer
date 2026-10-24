"""需求-测试传导链例行检查的证据采集。

背景（案例 11757372）：gomo 号码段校验规则在整条需求链上均无定义，
研发只能按通用逻辑实现、测试无验收依据可覆盖该分支，线上才暴露。
"需求验收标准不明确 → 研发跑偏/遗漏 → 测试未覆盖"是典型故障传导链，
复盘中应例行核查需求源头是否定义了故障涉及的业务规则、测试是否覆盖。

采集策略：
1. 故障单 relationship 找父单/引入单（引入关系在研发云上常未录入，
   relationship 响应中的 parentTask 是最可靠的需求链锚点）；
2. 拉父单详情（title/comments）作为需求描述证据；
3. 拉故障单关联测试用例 ID 列表作为测试覆盖事实（用例内容在测试平台）；
4. 采集不到的部分写入 data_gaps 如实声明，禁止分析时脑补。

任何一步失败都降级为 gap 声明，不阻断主流程。
"""

from __future__ import annotations

from typing import Any

from loguru import logger

from src.analysis.root_cause.models import RequirementContext
from src.core.models import DegradationNote

# 需求描述注入 prompt 的长度上限（避免超长需求文档挤占上下文）
MAX_REQUIREMENT_DESC_CHARS = 6000


def degrade_requirement_gaps(
    ctx: RequirementContext,
    degradations: list[DegradationNote],
    step: str = "requirement_context.data_gaps",
) -> None:
    """把 `RequirementContext.data_gaps` 并入统一的降级登记（#32 AC②）。

    为什么需要这一步：`data_gaps` 此前只进 `FaultAnalysisInput` 给 LLM 看，**不在
    `PipelineResult` 的任何对外字段里**——于是"需求链证据没采到"这件事只存在于给模型的
    prompt 里，读产物的人（尤其是被转发出去的产物）完全看不到。这里把同一批 gap
    如实搬到对外产物面，`step` 用登记点标识前缀，便于按来源筛选。

    文案边界：gap 文本由本模块生成（如"单据关系（relationship）拉取失败"），**不含
    URL/SQL/异常消息本体**——`fetch_requirement_context` 的 except 分支只记类别不记
    `str(e)`，这里只做搬运，不新增任何可能带敏感原文的内容。
    """
    for gap in getattr(ctx, "data_gaps", None) or []:
        text = str(gap).strip()
        if text:
            degradations.append(
                DegradationNote(
                    step=step,
                    reason=text,
                    impact="需求-测试传导链证据缺失，该维度结论缺少输入依据",
                )
            )


def _as_int_id(value: object) -> int | None:
    """把内部 ID 转成 int；不是 int 也不是纯数字字符串时返回 None。

    ⚠️ 必须真的 `int(...)` 一次：`bool` 是 `int` 的子类，`isinstance(True, int)` 为真，
    改动前走的是 `int(internal_id)` 分支，于是 `True` 会变成 `1` 而不是 `True`。
    """
    if isinstance(value, int):
        return int(value)
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


async def _collect_test_case_ids(
    api_client: Any, ctx: RequirementContext, internal_id: object, task_no: str
) -> None:
    """步骤 1：拉故障单自身关联的测试用例 ID（测试覆盖事实）。"""
    task_id = _as_int_id(internal_id)
    if task_id is None:
        return
    try:
        ctx.test_case_ids = await api_client.get_related_test_case_ids(task_id)
    except Exception as e:  # noqa: BLE001 接口异常面不可控，且失败已如实登记进 data_gaps 供下游声明证据缺口
        logger.warning("拉取故障单 {} 关联测试用例失败(降级忽略): {}", task_no, str(e)[:80])
        ctx.data_gaps.append("关联测试用例列表拉取失败")


def _usable_parent(candidate: object) -> dict[str, Any] | None:
    """父单候选必须是非空 dict 且带 taskNo 才算数（研发云常返回空对象）。"""
    if not isinstance(candidate, dict):
        return None
    if not candidate.get("taskNo"):
        return None
    return candidate


async def _collect_parent_task(
    api_client: Any, ctx: RequirementContext, task_no: str
) -> dict[str, Any]:
    """步骤 2：拉父单/引入单（需求链锚点）。返回 parent dict，失败返回空 dict。"""
    try:
        rel = await api_client.get_task_relationship(task_no)
        candidate = (rel.get("data") or {}).get("parentTask") or {}
    except Exception as e:  # noqa: BLE001 relationship 字段在部分项目空间根本不存在；失败后仍会走引入单号回退并登记 gap
        logger.warning("拉取故障单 {} relationship 失败(降级忽略): {}", task_no, str(e)[:80])
        ctx.data_gaps.append("单据关系（relationship）拉取失败")
        return {}
    parent = _usable_parent(candidate)
    if parent is None:
        return {}
    ctx.source = "parent_task"
    return parent


def _apply_introduce_fallback(ctx: RequirementContext, task_data: dict[str, Any]) -> bool:
    """没有父单时按引入单号回退。返回 True 表示已锁定需求单，False 表示需要提前返回。"""
    raw_intro = task_data.get("introduce_task_no") or task_data.get("introduceTaskNo")
    if raw_intro:
        ctx.source = "introduce_task"
        ctx.requirement_no = str(raw_intro)
        ctx.data_gaps.append("故障单无父需求单，仅按引入单号溯源（引入关系未经验证）")
        return True
    ctx.source = "none"
    ctx.data_gaps.append(
        "研发云未录入引入单/父需求关联（list-introduce-bug 反向查询亦为空），"
        "无法程序化锁定引入需求单"
    )
    return False


async def _collect_requirement_detail(api_client: Any, ctx: RequirementContext) -> None:
    """步骤 3：拉需求/任务单详情作为需求描述证据（失败登记 gap，不阻断）。"""
    if not ctx.requirement_no:
        return
    try:
        req_task = await api_client.get_task(ctx.requirement_no)
        ctx.requirement_title = ctx.requirement_title or req_task.title
        ctx.requirement_desc = (req_task.description or "").strip()[:MAX_REQUIREMENT_DESC_CHARS]
    except Exception as e:  # noqa: BLE001 需求描述只是例行检查的辅助证据；失败登记 gap，不阻断故障单自身分析
        logger.warning("拉取需求单 {} 详情失败(降级忽略): {}", ctx.requirement_no, str(e)[:80])
        ctx.data_gaps.append("需求/任务单详情拉取失败，需求描述证据缺失")


async def _collect_requirement_chain(
    api_client: Any, ctx: RequirementContext, task_no: str, task_data: dict[str, Any]
) -> bool:
    """步骤 2：锁定需求单（父单优先，其次引入单回退）。返回 False 表示未锁定。"""
    parent = await _collect_parent_task(api_client, ctx, task_no)
    if not parent:
        # 引入单关联常未录入（探查案例 11757372 即如此），如实声明
        return _apply_introduce_fallback(ctx, task_data)
    ctx.requirement_no = str(parent.get("taskNo") or "")
    ctx.requirement_title = str(parent.get("taskTitle") or "")
    return True


def _note_missing_description(ctx: RequirementContext) -> None:
    """需求描述为空且未登记过"详情"类 gap 时，补一条"无描述内容"的声明。"""
    if ctx.requirement_desc:
        return
    if any("详情" in gap for gap in ctx.data_gaps):
        return
    ctx.data_gaps.append("关联需求/任务单无描述内容（需求源头规则缺失的直接证据）")


def _task_keys(task_data: dict[str, Any]) -> tuple[str, object]:
    """从 task_data 取 `(业务单号, 内部 ID)`，兼容三种字段名。"""
    task_no = str(
        task_data.get("task_no") or task_data.get("taskId") or task_data.get("task_id") or ""
    )
    internal_id = task_data.get("task_id") or task_data.get("taskId")
    return task_no, internal_id


async def fetch_requirement_context(
    api_client: Any,
    task_data: dict[str, Any],
) -> RequirementContext:
    """采集需求-测试传导链检查的证据上下文，失败时降级为 gap 声明。

    Args:
        api_client: API 客户端（需提供 get_task_relationship /
            get_related_test_case_ids 方法），可为 None。
        task_data: 任务数据 dict（TaskInfo.model_dump() 结果，
            task_id 为内部 ID，task_no/taskId 为业务单号）。

    Returns:
        RequirementContext；采集不到的部分记录在 data_gaps 中。
    """
    # ⚠️ 取值刻意留在 api_client 判空之前：与改动前一致，若 task_data 取值本身会抛
    # 异常，异常应在同样的位置冒泡。
    task_no, internal_id = _task_keys(task_data)
    ctx = RequirementContext()

    if api_client is None:
        ctx.data_gaps.append("API 客户端不可用，未采集需求单与测试用例关联证据")
        return ctx

    # --- 1. 关联测试用例（故障单自身，测试覆盖事实） ---
    await _collect_test_case_ids(api_client, ctx, internal_id, task_no)

    # --- 2. 父单/引入单（需求链锚点） ---
    if not await _collect_requirement_chain(api_client, ctx, task_no, task_data):
        return ctx

    # --- 3. 需求/任务单详情（需求描述证据） ---
    await _collect_requirement_detail(api_client, ctx)
    _note_missing_description(ctx)
    return ctx
