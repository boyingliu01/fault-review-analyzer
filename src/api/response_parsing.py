"""内部平台响应解析：信封判定、业务失败分类、任务/提交 payload → 领域对象。

从 `src/api/client.py` 拆出（2026-12-17，Gate 4 `large-file`）：原文件把
"发请求（传输/重试/熔断）"与"把响应解成 `TaskInfo`/`CommitInfo`"两件事装在
一起，1398 行超过 1150 的门槛。本模块只放**纯解析**（无 I/O、无 self），
传输侧留在 `client.py`。

⚠️ `client.py` 回流 import 本模块的 11 个名字（含 `_NO_RETRY_ERRORS`，
`_raise_for_status` 仍要用），既有 `from src.api.client import _is_no_linked_code_branch`
这类私有导入（tests 两处）因此一行都不用改。
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import TYPE_CHECKING, Any

from loguru import logger

from src.api.exceptions import APIError, AuthenticationError, NotFoundError
from src.core.task_models import CodeChange, CommitInfo

if TYPE_CHECKING:
    from collections.abc import Iterator

#: 业务失败的**消息关键词 → 异常类型**分类表（#50）。
#:
#: 内部平台对业务失败返回 **HTTP 200 + 信封**，所以按状态码分类的 401/404 分支在取数主路径上
#: 永远不触发（实测：`code='ZCM-AGILE-TASK-00002'`、`msg='单号[1]不存在，请检查输入'`、
#: `data=None`、状态码 200）。这里按服务器已给出的 `code`/`msg` 原文分类，让调用方能决定
#: "改单号"还是"换令牌"。
#:
#: **有意不把 code 写死成前缀枚举**：`ZCM-AGILE-TASK-*` 之外的码没人实测过（令牌失效走
#: 200+信封这一形态在 #50 里也标注为"尚未实测"），写死一张码表只会让未登记的码掉回
#: "静默成功"。这里改判 code/msg 里的**语义关键词**，未命中的码一律抛通用 `APIError`——
#: 未知状态当红。
_BUSINESS_FAILURE_CLASSIFIERS: tuple[tuple[tuple[str, ...], str], ...] = (
    (
        (
            "不存在",
            "not found",
            "no such",
            "does not exist",
            "invalid task",
            "task-00001",
            "task-00002",
            "task-00003",
        ),
        "not_found",
    ),
    (
        (
            "登录",
            "令牌",
            "未授权",
            "鉴权",
            "认证",
            "失效",
            "过期",
            "unauthorized",
            "unauthenticated",
            "token expired",
            "token invalid",
            "invalid token",
            "token missing",
            "auth failed",
            "auth error",
            "authentication failed",
            "authorization failed",
            "expired",
            "credential",
            # 内部平台用户域错误码（令牌/登录态类）
            "user-000",
        ),
        "auth",
    ),
)


def _parse_json_object(raw: bytes) -> dict[str, Any] | None:
    """只接受 JSON 对象根：数组/标量/字面 `null`/非法 JSON 一律 None。

    信封与 payload 契约都以对象为根，非对象即"拿不到可用的 JSON 对象"。
    """
    try:
        body = json.loads(raw)
    except (ValueError, RecursionError):  # 含 JSONDecodeError / UnicodeDecodeError / 深嵌套
        return None
    if not isinstance(body, dict):
        return None
    return body


def _looks_like_envelope(payload: dict[str, Any]) -> bool:
    """响应体是否带**业务码**（信封形态的最小特征）。

    ⚠️ 判据**只看 `code`，不要求 `msg`/`message`**（Delphi 第二轮 architecture 实测）：
    原实现还要求 `msg`/`message` 是非空字符串，于是
    `{"code": "500", "data": {...}}`（非成功码但**没带 msg**）被判成"不是信封"，
    直接放行 —— 又回到"失败与成功外观一致"。服务端完全可能只回码不回文案，
    判形态时要求文案存在，等于把"服务端少给一个字段"变成"这次调用成功了"。

    `code` 必须是非空字符串：这排除了 `{"code": 0}`（数字码）与无 code 的裸响应；
    数字码形态本仓未实测（#50 已注明），故**有意不猜**，交由后续 `data` 形状处理。
    """
    code = payload.get("code")
    return isinstance(code, str) and bool(code.strip())


#: 业务失败信封里可用的文案字段，按优先级尝试。
_ENVELOPE_MESSAGE_KEYS = ("msg", "message", "finalMessage")


def _envelope_message(result: dict[str, Any], code: str) -> str:
    """取业务失败的人类可读文案：按 `_ENVELOPE_MESSAGE_KEYS` 顺序，取第一个非空字符串。

    都取不到时退回带 code 的通用措辞（code 是排查的抓手，不能丢）。
    """
    for key in _ENVELOPE_MESSAGE_KEYS:
        value = result.get(key)
        if isinstance(value, str) and value:
            return value
    return f"Business failure from API (code={code})"


def _keyword_hits(keyword: str, haystack: str) -> bool:
    """关键词是否命中。

    **ASCII 关键词走词边界，CJK 关键词走子串**（Delphi 评审 A2/F2 实测）：
    `str.lower()` 上的裸子串匹配会把无关失败判成 `AuthenticationError`
    —— `author name is invalid`（含 `auth`）、`token_count mismatch`、
    `tokenizer failed to init`（含 `token`）都会命中，进而触发**错误的**
    重试/换令牌逻辑。CJK 无词边界，只能按子串匹配，故两套规则分开。
    """
    if keyword.isascii():
        return bool(re.search(rf"(?<![a-z0-9]){re.escape(keyword)}(?![a-z0-9])", haystack))
    return keyword in haystack


def _classify_business_failure(code: str, message: str) -> type[APIError]:
    """按 code/msg 语义把业务失败归到既有异常类型上；未命中回落到 `APIError`。"""
    haystack = f"{code} {message}".lower()
    for keywords, kind in _BUSINESS_FAILURE_CLASSIFIERS:
        for keyword in keywords:
            if _keyword_hits(keyword, haystack):
                return NotFoundError if kind == "not_found" else AuthenticationError
    return APIError


#: "未关联代码分支"的业务码形态（实测：ZCM-AGILE-TASK-BRANCH-00004）。
#: 这是一个**数据状态**而不是错误——很多故障单本就没有独立代码分支。
#:
#: ⚠️ Delphi feasibility 第 1 轮 F1（High）：**不能用裸子串认前缀**。异常文本里可能带堆栈、
#: URL 或别的上下文，只要碰巧含 "ZCM-AGILE-TASK-BRANCH" 就会被误判成"没有代码分支"而静默降级
#: ——那是把真失败伪装成成功，比不修更糟。故锚定到**完整码形态**（前缀 + 数字后缀），
#: 并要求它出现在码应有的位置（前面不是标识符字符）。
_NO_LINKED_CODE_BRANCH_RE = re.compile(
    r"(?<![A-Z0-9_])ZCM-AGILE-TASK-BRANCH-\d+(?![A-Z0-9_-])",
)
#: 兜底文案（接口偶发只回 msg 不回 code 时用）。CJK 无词边界，只能子串；
#: 这是**已知的脆性**（Delphi F2）：文案改字即失效，但失效方向是**向上抛**（安全侧）。
_NO_LINKED_CODE_BRANCH_MSG = "还未关联代码分支"


def _is_no_linked_code_branch(exc: APIError) -> bool:
    """该 `APIError` 是否就是"单号未关联代码分支"这一业务态。

    ⚠️ 存在的理由：`APIError` 是本模块异常体系的**基类**，所以任何"顺手 `except APIError`
    就降级"的写法都会把令牌过期、限流也吞成"没有代码变更"。必须按**具体业务码**认，
    其余一律向上抛。（与 `_classify_business_failure` 同一套判据风格：ASCII 走词边界。）

    识别力收窄是有意的：宁可漏掉一次降级机会（表现为该单报错、可复现可排查），
    也不要误判成降级（表现为悄悄少一批代码变更、无人知晓）。
    """
    text = str(exc)
    if _NO_LINKED_CODE_BRANCH_RE.search(text.upper()):
        return True
    return _NO_LINKED_CODE_BRANCH_MSG in text


#: operType → 内部 change_type 的映射（服务端口径 → 本仓口径）。
_CHANGE_TYPE_MAP = {"added": "add", "modified": "modify", "removed": "delete"}


def _unreliable_reason(
    *, with_content: bool, change_type: str, latest_content: str, diff_content: str, file_path: str
) -> str:
    """该文件的 diff 是否"不可信"；是则返回原因文案，否则空串。

    #52 AC2：operType=modify 而 latestContent 为空 ⇒ diffContent 已是"整文件删除"
    （实测 900002：真实修复 3 插入 1 删除，链路拿到 -1573/+0）。服务端没给
    修改后内容，是**证据缺失**，不是"这个文件被删光了"。不得静默入库。
    """
    if not (with_content and change_type == "modify" and not latest_content and diff_content):
        return ""
    return (
        f"operType=modify 但 latestContent 为空（{file_path}）："
        "服务端未返回修改后内容，diffContent 呈现为'整文件删除'，"
        "该文件 diff 不可信"
    )


def _text_field(container: dict[str, Any], key: str, default: str = "") -> str:
    """取字符串字段（None/缺失 → default）。"""
    value = container.get(key)
    return default if value is None else str(value)


def _content_field(container: dict[str, Any], key: str, *, wanted: bool) -> str:
    """取文件内容字段；`wanted=False` 时一律返回空串（轻量模式不搬运内容）。"""
    return _text_field(container, key) if wanted else ""


def _build_code_change(fd: dict[str, Any], *, with_content: bool) -> tuple[CodeChange, str]:
    """单个 `changeFileDetailList` 项 → (CodeChange, 该文件的 diff 原文或空串)。

    `with_content=False` 时不取新旧内容（响应更轻量，见 `get_commits` 文档）。
    返回的 diff 原文只在 `with_content` 且非空时才有值，由调用方拼接成合并 diff。
    """
    file_path = _text_field(fd, "filePath")
    diff_content = _text_field(fd, "diffContent")
    latest_content = _content_field(fd, "latestContent", wanted=with_content)
    # ⚠️ operType 的语义是 `get(...) or "modified"` —— **空串也落回 "modified"**，
    # 与 `_text_field(default=...)` 的"仅缺失才兜底"不同，故这里单独处理。
    change_type = _CHANGE_TYPE_MAP.get(_text_field(fd, "operType") or "modified", "modify")
    reason = _unreliable_reason(
        with_content=with_content,
        change_type=change_type,
        latest_content=latest_content,
        diff_content=diff_content,
        file_path=file_path,
    )
    change = CodeChange(
        file_path=file_path,
        old_content=_content_field(fd, "headContent", wanted=with_content),
        new_content=latest_content,
        change_type=change_type,
        head_commit_id=_text_field(fd, "headCommitId"),
        latest_commit_id=_text_field(fd, "latestCommitId"),
        diff_unreliable=bool(reason),
        diff_unreliable_reason=reason,
    )
    # #84：不可信文件的 diff **不进** 合并 diff。只在展示层标注等于让假删除继续
    # 驱动 diff_stats / 违规初筛 / LLM 根因；CodeChange 本身保留以说明"为什么被排除"。
    if reason:
        return change, ""
    return change, _collect_diff(diff_content, wanted=with_content)


def _collect_diff(diff_content: str, *, wanted: bool) -> str:
    """该文件的 diff 是否计入合并 diff：仅在轻量模式关闭且原文非空时计入。"""
    if wanted and diff_content:
        return diff_content
    return ""


def _iter_code_changes(
    file_details: list[Any], *, with_content: bool
) -> Iterator[tuple[CodeChange, str]]:
    """逐个产出 (CodeChange, diff 原文)；非 dict 项跳过（形状容错，见 #50）。"""
    for fd in file_details:
        if isinstance(fd, dict):
            yield _build_code_change(fd, with_content=with_content)


def _commit_message(branch_name: str, head_commit_id: str, last_commit_id: str) -> str:
    """提交信息：有 lastCommitId 时写成 `[分支] head8..last8`，否则只写分支名。"""
    if not last_commit_id:
        return branch_name
    return f"[{branch_name}] {head_commit_id[:8]}..{last_commit_id[:8]}"


def _diff_scope(head_commit_id: str, last_commit_id: str) -> str:
    """#52 AC3：口径是**常态标注**，不是只在出错时才出现——产物必须能区分
    "分支聚合 diff" 与 "单提交 diff"，拿不到 commit id 时显式写 unknown
    也不留空（空串会让人默认当成单提交口径）。
    """
    head = (head_commit_id or "unknown")[:8]
    last = (last_commit_id or "unknown")[:8]
    return f"branch-aggregate {head}..{last}"


def _flatten_code_changes(commits: list[CommitInfo]) -> list[CodeChange]:
    """把多个 commit 的 `code_changes` 按顺序摊平成一个列表。"""
    flattened: list[CodeChange] = []
    for commit in commits:
        flattened.extend(commit.code_changes)
    return flattened


def _commit_id(head_commit_id: str, last_commit_id: str) -> str:
    """提交号：优先分支最新点，其次创建点，两者都无则显式写 unknown。"""
    for candidate in (last_commit_id, head_commit_id):
        if candidate:
            return candidate
    return "unknown"


def _join_diffs(pairs: list[tuple[CodeChange, str]]) -> str:
    """把各文件的 diff 原文按出现顺序用换行拼接（空串不参与）。"""
    return "\n".join(d for _, d in pairs if d)


def _commit_info_from_parts(
    branch_info: dict[str, Any],
    pairs: list[tuple[CodeChange, str]],
    unreliable_files: list[str],
) -> CommitInfo:
    """把分支级信息 + 已解析的文件级变更装配成单条 `CommitInfo`（分支聚合口径）。"""
    head_commit_id = branch_info.get("headCommitId", "")
    last_commit_id = branch_info.get("lastCommitId", "")
    branch_name = branch_info.get("branchName", "")
    code_changes = [c for c, _ in pairs]
    return CommitInfo(
        commit_id=_commit_id(head_commit_id, last_commit_id),
        message=_commit_message(branch_name, head_commit_id, last_commit_id),
        author="",
        time=datetime.now(),
        changes=[c.file_path for c in code_changes],
        diff=_join_diffs(pairs),
        branch=branch_name,
        repository=branch_info.get("repoName", ""),
        repo_url=branch_info.get("repoUrl", ""),
        base_branch=branch_info.get("baseBranchName", ""),
        head_commit_id=head_commit_id,
        code_changes=code_changes,
        diff_scope=_diff_scope(head_commit_id, last_commit_id),
        diff_unreliable=bool(unreliable_files),
    )


def _warn_unreliable(task_id: int, unreliable_files: list[str]) -> None:
    """有不可信 diff 时打一条警告（上限 5 个文件名，避免刷屏）。"""
    if not unreliable_files:
        return
    logger.warning(
        "diff 证据不可信（{} 个文件，operType=modify 但 latestContent 为空，"
        "diff 呈现为整文件删除）: task={} files={}",
        len(unreliable_files),
        task_id,
        ", ".join(unreliable_files[:5]),
    )


def _branch_meta(data: Any) -> tuple[dict[str, Any], list[Any]]:
    """从信封 `data` 取出 (branchInfo, changeFileDetailList)；两者缺失时给空值。

    ⚠️ 这里**保留**了原实现"`data` 为真值即假定是 dict"的语义（非 dict 会抛
    `AttributeError`）——那是个既有缺陷，但不属于本轮重构范围，不在等价改造里顺手改掉。
    """
    if not data:
        return {}, []
    return data.get("branchInfo") or {}, data.get("changeFileDetailList") or []


def _build_branch_commit(response: Any, *, task_id: int, with_content: bool) -> list[CommitInfo]:
    """`changes/content` 响应 → 单元素 `CommitInfo` 列表（无数据时为空列表）。

    ⚠️ 口径（#52 AC3）：该接口返回的是**特性分支创建点 → 分支最新点的聚合 diff**，
    不是修复提交的单次 diff；口径由 `CommitInfo.diff_scope` 显式标注。

    "没有可用数据"有两个判据：信封 `data` 为空；或既无文件明细、`branchInfo` 里
    也没有 `branchName`（实测部分单号接口返回 `data` 但两样都缺）。
    """
    branch_info, file_details = _branch_meta(_envelope_data(response))
    if not file_details and not branch_info.get("branchName"):
        return []

    pairs = list(_iter_code_changes(file_details, with_content=with_content))
    unreliable_files = [c.file_path for c, _ in pairs if c.diff_unreliable]
    _warn_unreliable(task_id, unreliable_files)
    return [_commit_info_from_parts(branch_info, pairs, unreliable_files)]


#: 无需记账、无需重试、直接抛的状态码 → 异常类型（纯读，无任何副作用）。
#: 类型标注收窄到"带默认 message 的两个子类"，这样 `plain()` 无需传参也满足 mypy。
_NO_RETRY_ERRORS: dict[int, type[AuthenticationError] | type[NotFoundError]] = {
    401: AuthenticationError,
    404: NotFoundError,
}


def _envelope_data(response: Any) -> Any:
    """取响应信封的 `data` 字段；非 dict 响应一律得到 None。

    这个形状在本文件出现 5 次以上，统一到一处，避免各处写法漂移。
    """
    if isinstance(response, dict):
        return response.get("data")
    return None


def _data_list(response: Any) -> list[Any]:
    """取信封 `data` 并保证是 list；为空/None/非 list 一律给空列表。"""
    data = _envelope_data(response)
    if not isinstance(data, list):
        return []
    return data


def _change_file_entry(repo_info: dict[str, Any], file_dto: dict[str, Any]) -> dict[str, str]:
    """单个变动文件 → 扁平字典（含所属仓库名）。"""
    return {
        "filePath": file_dto.get("filePath", ""),
        "operType": file_dto.get("operType", "modified"),
        "repoName": repo_info.get("repoName", ""),
    }
