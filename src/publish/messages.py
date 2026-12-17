"""对外文案与 PublishResult 行措辞源（从 publish/runner.py 拆出，Gate 4 large-file，2026-12-17）。

runner 的模块 docstring 写着"stdout 与审计共用 `render_message()` 一份措辞源"——
这条链（读/写失败文案、未确认标记文案、五种结果行渲染）只回答"这个结果怎么说"，
不参与"参数 → 写闸 → 探测 → 产物 → 空判据 → 权限 → dry-run/apply"的编排顺序，
故整块搬出（对外文案常量 TOKEN_MESSAGE … LOCK_RELEASE_FAILED_WARNING；例外是 `SWITCH_DISABLED_MESSAGE`——它的正文含开关字面量，`test_only_runner_reads_the_switch` 把该字面量钉死在 runner.py，随代码留在原文件）
它们的读者横跨 messages 与 runner 两侧，随代码一起搬到本模块后由 runner 顶部
import 回去——`tests/publish/test_release_gate.py` 读 runner 文本断言
`"CI_DISABLED_MESSAGE" in text` 因 import 语句照旧成立）。

函数体原样搬运；`_preview_line` 与 `render_message` 因同一原因留在 runner，runner 反向 import 本模块的行渲染函数（依赖单向，不成环）。
"""

from __future__ import annotations

from src.publish.models import (
    PublishResult,
    ReadResult,
    Reason,
    WriteResult,
)
from src.publish.template import clean_text

TOKEN_MESSAGE = "令牌无效或已过期，请重新申请令牌后重跑"
NETWORK_MESSAGE = "无法连接内部平台，请检查网络后重跑"
MISSING_TOKEN_MESSAGE = "缺少 DEVCLOUD_ACCESS_TOKEN，请设置环境变量后重试"
PROBE_ERROR_MESSAGE = "令牌探测失败，请稍后重试"

CI_DISABLED_MESSAGE = "写入已被禁用（CI 环境）"
NETWORK_DISABLED_MESSAGE = "写入已被禁用（锁目录位于网络路径）"
VOLUME_DISABLED_MESSAGE = "写入已被禁用（无法确认锁目录卷类型）"

WRITE_UNKNOWN_NO_CODE = (
    "写入结果未知（未取得成功业务码），已阻断再次 --apply，请人工核对页面后删除未确认标记"
)
WRITE_UNKNOWN_STATUS = (
    "写入结果未知（HTTP {status}），已阻断再次 --apply，请人工核对页面后删除未确认标记"
)
WRITE_UNKNOWN_NO_STATUS = (
    "写入结果未知（未取得 HTTP 状态），已阻断再次 --apply，请人工核对页面后删除未确认标记"
)
AC17_CONFIRMED = "可能已写入，请人工核对"
AC17_EMPTY = (
    "写入结果未知（服务端可能已落库、页面可能延迟），已阻断再次 --apply，"
    "请人工核对页面后删除未确认标记"
)
AC17_READ_FAILED = "写入结果未知，且复核读失败，已阻断再次 --apply，请人工核对页面后删除未确认标记"
MARKER_AUDIT_MESSAGE = "存在未确认写入标记，请人工核对页面后删除标记再重跑"
MARKER_FAILED_WARNING = "未确认标记写入失败，请人工核对后勿直接重跑"
AUDIT_FAILED_WARNING = "审计落盘失败，请人工记录 task_id/ts"
LOCK_RELEASE_FAILED_WARNING = "锁释放失败，请人工删除锁文件"


def _read_failure_message(result: ReadResult, endpoint: str) -> str:
    if result.reason == Reason.TOKEN_INVALID.value:
        return TOKEN_MESSAGE
    detail = clean_text(result.detail) or _read_detail_by_reason(result)
    return f"source={endpoint}；{detail}"


_READ_DETAILS: dict[str, tuple[str, str]] = {
    Reason.PERMISSION_DENIED.value: ("无权限（HTTP {status}）", "无权限访问该故障单"),
    Reason.TASK_NOT_FOUND.value: ("故障单不存在（HTTP {status}）", "故障单不存在"),
    Reason.HTTP_ERROR.value: ("内部平台返回异常（HTTP {status}）", NETWORK_MESSAGE),
}


def _read_detail_by_reason(result: ReadResult) -> str:
    reason = result.reason
    if not reason:
        return "读取内部平台失败"
    pair = _READ_DETAILS.get(reason)
    if pair is not None:
        return _render_detail(pair, result.http_status)
    if reason == Reason.READ_SHAPE_INVALID.value:
        return "响应结构不符合预期"
    return reason


def _render_detail(pair: tuple[str, str], status: int | None) -> str:
    """带状态码的文案优先；没有状态码时用不带码的兜底句。"""
    return pair[0].format(status=status) if status is not None else pair[1]


def _coerce_reason(value: str | None) -> Reason:
    """适配层给出的 reason 缺失/未知时归 `http_error`，不让终态构造改变阻断路径。"""
    if value is None:
        return Reason.HTTP_ERROR
    try:
        return Reason(value)
    except ValueError:
        return Reason.HTTP_ERROR


def _write_failure_message(result: WriteResult) -> str:
    status = result.http_status
    reason = result.reason
    if reason == Reason.WRITE_AUTH_FAILED.value:
        return TOKEN_MESSAGE
    if reason == Reason.PERMISSION_DENIED.value:
        return f"无权限写入该故障单（HTTP {status}）"
    if reason == Reason.TASK_NOT_FOUND.value:
        return f"故障单不存在（HTTP {status}）"
    if reason == Reason.WRITE_REJECTED.value:
        return _rejected_message(result)
    return _unknown_write_message(result)


def _rejected_message(result: WriteResult) -> str:
    detail = clean_text(result.detail)
    if detail:
        return detail
    if result.business_code is not None:
        return f"写入被拒绝（业务码 {result.business_code}）"
    return f"写入被拒绝（HTTP {result.http_status}）"


def _marker_message(status: int | None) -> str:
    if status is None:
        return WRITE_UNKNOWN_NO_STATUS
    if status == 200:
        return WRITE_UNKNOWN_NO_CODE
    return WRITE_UNKNOWN_STATUS.format(status=status)


def _unknown_write_message(result: WriteResult) -> str:
    status = result.http_status
    if result.create_marker:
        # 已建 `.uncertain` 即已阻断重跑：文案必须先表达"结果未知"，不能引导用户重跑。
        return _marker_message(status)
    if status is None:
        return NETWORK_MESSAGE
    if status >= 500:
        return f"内部平台返回服务端错误（HTTP {status}）"
    if status >= 400:
        return f"内部平台返回异常（HTTP {status}）"
    return WRITE_UNKNOWN_STATUS.format(status=status)


def _fail_line(result: PublishResult) -> tuple[str, str]:
    head = f"失败：step={result.step} reason={result.reason.value}"
    if result.terminal_business_code is not None:
        head += f" code={result.terminal_business_code}"
    return f"{head} message={result.message}", result.message


def _confirmed_line(result: PublishResult) -> tuple[str, str]:
    value = result.is_confirm or ""
    stdout_core = f"已确认 source={result.source} isConfirm={value[:50]}"
    audit_core = f"已确认 source={result.source} isConfirm={value}"
    return f"跳过：{stdout_core}", audit_core


def _skip_line(result: PublishResult) -> tuple[str, str]:
    if result.reason == Reason.LOCK_HELD:
        audit = result.audit_message or result.message
        return f"跳过：锁已存在 lock={result.lock_path} {result.message}", audit
    if result.reason == Reason.WRITE_UNCERTAIN:
        return f"跳过：存在未确认写入标记 path={result.message}", MARKER_AUDIT_MESSAGE
    if result.reason == Reason.CONFIRMED:
        return _confirmed_line(result)
    return f"跳过：{result.message}", result.message


def _write_line(result: PublishResult) -> tuple[str, str]:
    line = (
        f"已写入：task_id={result.task_id} role=dev chars={result.conclusion_chars} "
        f"sha256={result.conclusion_sha256}"
    )
    return line, ""
