"""引入缺陷任务单代码变更拉取（辅助代码走查）。

引入单（introduceTaskNo，引入此缺陷的任务单）的代码变更是缺陷引入的
直接候选证据；故障单自身的代码变更通常只是修复动作。背景：故障单
900001 的复盘中修复动作曾被误判为设计缺陷。

取不到时**不静默**：返回值带 status 与 reason，由编排层登记 degradations
与 stage_status，读者才能区分"确认无引入侧变更"与"引入侧证据没采到"（#91）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from loguru import logger

# 引入单 diff 注入 prompt 的长度上限（避免超长 diff 挤占上下文）
MAX_INTRODUCE_DIFF_CHARS = 12000

INTRODUCE_STATUS_SUCCESS = "success"
INTRODUCE_STATUS_NO_MATERIAL = "no_material"
INTRODUCE_STATUS_DEGRADED = "degraded"


@dataclass(frozen=True)
class IntroduceDiffOutcome:
    """引入侧代码变更的取数结果（text 供 prompt，status/reason 供留痕）。"""

    text: str = ""
    status: str = INTRODUCE_STATUS_NO_MATERIAL
    reason: str = ""


def _raw_introduce_no(task_data: dict[str, Any]) -> Any:
    """取引入单号（兼容两种字段拼写）；没有则 None。"""
    return task_data.get("introduce_task_no") or task_data.get("introduceTaskNo")


def _digits_of(raw_no: Any) -> str:
    """抽出纯数字部分。

    task-branch/{taskNo}/changes/content 接口需要数字单号，所以非数字单号只能跳过。
    """
    return "".join(ch for ch in str(raw_no) if ch.isdigit())


def _resolve_task_no(raw_no: Any, api_client: Any) -> tuple[str, str]:
    """前置校验：返回 (可用的数字单号, 不可用原因)；可用时原因为空串。"""
    if not raw_no:
        return "", "未解析到引入单号（平台未回显 introduce_task_no）"
    if api_client is None:
        return "", "API 客户端不可用"
    digits = _digits_of(raw_no)
    if not digits:
        return "", f"引入单号 {raw_no} 非数字"
    return digits, ""


def _join_diffs(commits: Any) -> str:
    """把所有 commit 的 diff 段落拼起来（空 diff 跳过）。"""
    return "\n\n".join(c.diff for c in commits if c.diff)


def _commit_id_of(commit: Any) -> str:
    """兼容对象/dict 的 commit_id 读取（转小写用于比较）。"""
    if isinstance(commit, dict):
        value = commit.get("commit_id") or commit.get("commitId")
    else:
        value = getattr(commit, "commit_id", "")
    return str(value or "").strip().lower()


def _commit_matches(expected: str, actual: str) -> bool:
    """允许平台返回短 SHA 与本地完整 SHA 互为前缀匹配。"""
    if not expected or not actual:
        return False
    return actual == expected or actual.startswith(expected) or expected.startswith(actual)


def _inference_bound_to_platform(task_data: dict[str, Any], commits: list[Any]) -> bool:
    """AI 推断的引入单号必须能绑定到平台返回的该任务提交，否则拒绝使用。"""
    if task_data.get("introduce_task_no_source") != "ai_inferred":
        return True
    expected = str(task_data.get("introduce_task_no_commit_id") or "").strip().lower()
    if not expected:
        return False
    return any(_commit_matches(expected, _commit_id_of(commit)) for commit in commits)


async def _commits_or_none(api_client: Any, digits: str, raw_no: Any) -> Any:
    """调接口取提交列表；异常时返回 None（补充证据缺失不阻断主流程）。

    返回 None 与"返回空列表"**语义不同**：前者是接口失败（记 degraded），后者是
    接口成功但没有提交（记 no_material）。用 None 作哨兵才能区分两种留痕。
    """
    try:
        return await api_client.get_commits(int(digits))
    except Exception as e:  # noqa: BLE001 引入单 diff 是补充证据，接口异常时以无 diff 继续分析
        logger.warning("拉取引入单 {} 代码变更失败(降级忽略): {}", raw_no, str(e)[:80])
        return None


async def fetch_introduce_task_diff(
    api_client: Any,
    task_data: dict[str, Any],
) -> IntroduceDiffOutcome:
    """拉取引入缺陷任务单的代码变更 diff。

    Args:
        api_client: API 客户端（需提供 get_commits 方法），可为 None。
        task_data: 任务数据 dict（TaskInfo.model_dump() 结果）。

    Returns:
        - success：拿到非空 diff（截断至 MAX_INTRODUCE_DIFF_CHARS）；
        - no_material：接口成功但无提交/无 diff；
        - degraded：无引入单号、单号不可用或接口失败（reason 说明缺哪一环）。
    """
    raw_no = _raw_introduce_no(task_data)
    task_no = task_data.get("task_id")
    digits, reason = _resolve_task_no(raw_no, api_client)
    if not digits:
        logger.info("故障单 {} 引入侧代码变更不参与分析：{}", task_no, reason)
        return IntroduceDiffOutcome(status=INTRODUCE_STATUS_DEGRADED, reason=reason)

    commits = await _commits_or_none(api_client, digits, raw_no)
    if commits is None:
        return IntroduceDiffOutcome(
            status=INTRODUCE_STATUS_DEGRADED,
            reason=f"拉取引入单 {raw_no} 代码变更失败",
        )
    if not _inference_bound_to_platform(task_data, commits):
        task_data["introduce_task_no"] = ""
        task_data["introduce_task_no_source"] = "ai_inferred_rejected"
        logger.warning("AI 推断的引入单 {} 未绑定到平台任务提交，已拒绝使用", raw_no)
        return IntroduceDiffOutcome(
            status=INTRODUCE_STATUS_DEGRADED,
            reason="AI 推断的引入单号未绑定到平台任务提交",
        )
    diff_text = _join_diffs(commits)
    if not diff_text:
        logger.info("引入单 {} 无代码变更内容", raw_no)
        return IntroduceDiffOutcome(
            status=INTRODUCE_STATUS_NO_MATERIAL,
            reason=f"引入单 {raw_no} 无代码变更内容",
        )
    return IntroduceDiffOutcome(
        text=diff_text[:MAX_INTRODUCE_DIFF_CHARS],
        status=INTRODUCE_STATUS_SUCCESS,
    )
