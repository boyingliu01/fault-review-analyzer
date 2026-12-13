"""R4 管线编排：参数 → 写闸 → 探测 → 产物 → 空判据 → 权限 → dry-run / apply。

所有分支都返回 `PublishResult`；stdout 与审计共用 `render_message()` 一份措辞源
（审计侧只多 ⑤ 单号后缀，skip 去掉 `跳过：` 前缀，dry_run/write 的 message 固定 null）。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import sys
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from src.config.manager import REPO_ROOT
from src.publish.artifact import load_artifact
from src.publish.audit import build_record, sanitize_message, write_audit
from src.publish.cloud import PublishCloud, TokenCheck
from src.publish.lock import LockState, TaskLock
from src.publish.models import (
    Action,
    ArtifactInvalidError,
    ArtifactMissingError,
    EmptyConclusionError,
    PublishResult,
    ReadResult,
    Reason,
    RenderedConclusion,
    WriteResult,
)
from src.publish.template import clean_text, render_conclusion

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

BJ = timezone(timedelta(hours=8))

TOKEN_MESSAGE = "令牌无效或已过期，请重新申请令牌后重跑"
NETWORK_MESSAGE = "无法连接内部平台，请检查网络后重跑"
MISSING_TOKEN_MESSAGE = "缺少 DEVCLOUD_ACCESS_TOKEN，请设置环境变量后重试"
PROBE_ERROR_MESSAGE = "令牌探测失败，请稍后重试"

CI_DISABLED_MESSAGE = "写入已被禁用（CI 环境）"
SWITCH_DISABLED_MESSAGE = "写入已被禁用（未设置 DEVCLOUD_WRITEBACK_ALLOW=1）"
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

_USAGE_MESSAGES = {
    "mutex": "--apply 与 --dry-run 不能同时使用",
    "task": "单号必须为正整数",
    "task_range": "单号超出 int64 范围",
    "user_missing": "缺少 --user-id",
    "user": "--user-id 必须为正整数",
    "user_range": "--user-id 超出 int32 范围",
}

_ROLES = ("dev", "test", "mgr")
_INT64_MAX = 2**63 - 1
_INT32_MAX = 2**31 - 1
_DIGITS = re.compile(r"[0-9]+")
# CPython 3.11+ 把十进制↔int 的转换限制在 4300 位，3.10 没有这道限制。审计清洗
# 显式采用同一上限，否则同一输入在 CI 支持的三个版本上会写出不同形状。
_MAX_AUDIT_DIGITS = 4300
_NEGATIVE_CONFIRM = frozenset({"n", "false", "0", "no"})


@dataclass
class _Context:
    task_id: int | None
    task_id_raw: str | None
    user_id: int | None
    meta: dict[str, Any] = field(default_factory=dict)
    stderr: list[str] = field(default_factory=list)
    step: str = "1"


def _clock_default() -> datetime:
    return datetime.now(BJ)


def _audit_int(raw: str | None) -> int | None:
    """AC-10 的独立清洗：非负十进制才记整数（0/超范围照记），其余 null。

    有效数字（去前导零后）超过 4300 位一律归 null（`_MAX_AUDIT_DIGITS`）：3.11+
    的 `int()` 会拒绝它，3.10 却能转过，不设上限会让审计形状随解释器版本漂移。
    先去掉前导零再判长度，全零串恒记 0——与 `int("0" * 5000)` 在 3.10 上的结果一致。
    """
    if raw is None:
        return None
    text = raw.strip()
    if not _DIGITS.fullmatch(text):
        return None
    significant = text.lstrip("0")
    if not significant:
        return 0
    if len(significant) > _MAX_AUDIT_DIGITS:
        return None
    return int(significant)


def _truthy(value: str | None) -> bool:
    if value is None:
        return False
    text = value.strip().lower()
    return text not in {"", "0", "false"}


def _drive_type_of(path: Path) -> int:
    anchor = os.path.splitdrive(str(path.resolve()))[0]
    if not anchor:
        return 0
    kernel32 = _kernel32()
    return int(kernel32.GetDriveTypeW(anchor + "\\"))


def _kernel32() -> Any:
    """`ctypes.windll.kernel32`——只在 Windows 上被调用（`_drive_kind` 已按 `os.name` 拦）。

    两侧 stub 都不给这条属性：Linux 的 `posix` stub 压根没有 `windll`，Windows 的 stub 里
    `windll` 又是个**函数**。从 `sys.modules` 取回 `Any` 是唯一同时过两侧的写法；不要"顺手"
    换成 `getattr(ctypes, ...)` —— ruff B009 会就地判红。
    """
    import ctypes

    return sys.modules[ctypes.__name__].windll.kernel32


def _classify_drive(kind: int) -> str | None:
    if kind == 4:
        return "network"
    return "unknown" if kind in (0, 1) else None


def _drive_kind(path: Path) -> str | None:
    """Windows 卷类型：`network` / `unknown` / None（不可判不在此判定）。"""
    if os.name != "nt":
        return None
    try:
        kind = _drive_type_of(path)
    except Exception:
        return "unknown"
    return _classify_drive(kind)


def _network_kind(path: Path) -> str | None:
    literal = str(path)
    candidates = [literal]
    try:
        candidates.append(os.path.realpath(literal))
    except (OSError, RuntimeError):
        # REQ-7：卷类型"查询异常 ⇒ fail-closed"。无法解析真身就当作不可判，
        # 与 `_drive_kind` 的 unknown 同一条出路，而不是放行写入。
        return "unknown"
    for candidate in candidates:
        if candidate.startswith("\\\\") or candidate.startswith("//"):
            return "network"
    return _drive_kind(path)


def _lstat_exists(path: Path) -> bool:
    try:
        os.lstat(path)
    except OSError:
        return False
    return True


def _display_path(path: Path) -> str:
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def _confirm_state(value: Any) -> str:
    """`confirmed` / `empty` / `invalid`（AC-13 唯一口径）。"""
    if value is None:
        return "empty"
    if not isinstance(value, str):
        return "invalid"
    text = value.strip().lower()
    # 空白串单独判空，不再塞进否定集合：集合只放字面否定词，空白的归类只在这里决定。
    return "empty" if not text or text in _NEGATIVE_CONFIRM else "confirmed"


def _has_conclusion(value: Any) -> bool:
    return isinstance(value, str) and value.strip() != ""


def _mask_payload_for_audit(ctx: _Context, payload: dict[str, Any]) -> None:
    ctx.meta.update(
        {
            "artifact_path": payload["path"],
            "artifact_sha256": payload["sha256"],
        }
    )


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


def _make(
    ctx: _Context,
    action: Action,
    reason: Reason,
    exit_code: int,
    *,
    message: str = "",
    audit_message: str | None = None,
    status: int | None = None,
    code: str | None = None,
    **extra: Any,
) -> PublishResult:
    return PublishResult(
        action=action,
        reason=reason,
        exit_code=exit_code,
        step=ctx.step,
        terminal_http_status=status,
        terminal_business_code=code,
        message=message,
        audit_message=audit_message,
        task_id=ctx.task_id,
        task_id_raw=ctx.task_id_raw,
        user_id=ctx.user_id,
        **{**ctx.meta, **extra},
    )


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


def _preview_line(result: PublishResult) -> tuple[str, str]:
    preview = (
        f"预览：task_id={result.task_id} role=dev user_id={result.user_id} "
        f"chars={result.conclusion_chars} sha256={result.conclusion_sha256}"
    )
    hint = f"提示：DEVCLOUD_WRITEBACK_ALLOW={'已开启' if result.writeback_allow else '未开启'}"
    return f"{preview}\n{hint}\n\n{result.conclusion}", ""


def render_message(result: PublishResult) -> tuple[str, str]:
    """stdout 与审计的唯一措辞源（审计差异：skip 去前缀、①②③④ 在 audit.py）。"""
    if result.action == Action.FAIL:
        return _fail_line(result)
    if result.action == Action.SKIP:
        return _skip_line(result)
    return _write_line(result) if result.action == Action.WRITE else _preview_line(result)


def _marker_payload(clock: Callable[[], datetime]) -> bytes:
    return json.dumps(
        {
            "pid": os.getpid(),
            "host": socket.gethostname(),
            "ts": clock().isoformat(timespec="seconds"),
            "lock_id": uuid.uuid4().hex,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _write_all(fd: int, payload: bytes) -> None:
    written = 0
    while written < len(payload):
        chunk = os.write(fd, payload[written:])
        if chunk <= 0:
            raise OSError("短写：标记内容未完整落盘")
        written += chunk


def _write_or_false(fd: int, payload: bytes) -> bool:
    try:
        _write_all(fd, payload)
    except OSError:
        return False
    return True


def _close_quiet(fd: int) -> bool:
    try:
        os.close(fd)
    except OSError:
        return False
    return True


def _write_marker_fd(fd: int, payload: bytes) -> bool:
    wrote = _write_or_false(fd, payload)
    closed = _close_quiet(fd)
    return wrote and closed


def _create_uncertain_marker(
    lock_root: Path, task_no: str, clock: Callable[[], datetime]
) -> tuple[bool, Path]:
    """`O_CREAT|O_EXCL` 写标记；已存在视为成功（阻断语义已成立）。"""
    path = Path(lock_root) / f"{task_no}.uncertain"
    payload = _marker_payload(clock)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(
            path,
            os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0),
            0o644,
        )
    except FileExistsError:
        return True, path
    except OSError:
        return False, path
    return _write_marker_fd(fd, payload), path


def _marker_hint(lock_root: Path, task_no: str) -> str | None:
    path = Path(lock_root) / f"{task_no}.uncertain"
    try:
        os.lstat(path)
    except OSError:
        return None
    hint = f"存在未确认写入标记：{path}"
    try:
        content = json.loads(path.read_bytes().decode("utf-8", errors="replace"))
    except (OSError, ValueError):
        return hint
    if isinstance(content, dict) and isinstance(content.get("ts"), str):
        return f"{hint}（ts={content['ts']}）"
    return hint


def _payload_value(result: ReadResult, key: str) -> Any:
    return result.payload.get(key) if result.payload else None


def _first_read_failure(ctx: _Context, results: dict[str, ReadResult]) -> PublishResult | None:
    for role in _ROLES:
        result = results[role]
        if not result.ok:
            return _make(
                ctx,
                Action.FAIL,
                _coerce_reason(result.reason),
                1,
                message=_read_failure_message(result, "task-analysis"),
                status=result.http_status,
                code=result.business_code,
            )
    return None


def _first_shape_invalid(ctx: _Context, results: dict[str, ReadResult]) -> PublishResult | None:
    for role in _ROLES:
        result = results[role]
        if _confirm_state(_payload_value(result, "isConfirm")) == "invalid":
            return _make(
                ctx,
                Action.FAIL,
                Reason.READ_SHAPE_INVALID,
                1,
                message="source=task-analysis；isConfirm 类型不符合预期",
                status=result.http_status,
                code=result.business_code,
            )
    return None


def _first_confirmed(ctx: _Context, results: dict[str, ReadResult]) -> PublishResult | None:
    # 先查全部角色的 invalid 再看 confirmed：否则同一输入组合的终态会随
    # `_ROLES` 顺序在 1/read_shape_invalid 与 3/confirmed 之间摆动（AC-13 取前者）。
    for role in _ROLES:
        result = results[role]
        value = _payload_value(result, "isConfirm")
        if _confirm_state(value) == "confirmed":
            source = f"adAnalysis.{role}"
            text = clean_text(value)
            return _make(
                ctx,
                Action.SKIP,
                Reason.CONFIRMED,
                3,
                message=f"已确认 source={source} isConfirm={text}",
                status=result.http_status,
                code=result.business_code,
                source=source,
                is_confirm=text,
            )
    return None


def _first_existing(ctx: _Context, results: dict[str, ReadResult]) -> PublishResult | None:
    for role in _ROLES:
        result = results[role]
        if _has_conclusion(_payload_value(result, "conclusion")):
            source = f"adAnalysis.{role}"
            return _make(
                ctx,
                Action.SKIP,
                Reason.EXISTING_CONCLUSION,
                3,
                message=f"已有结论 source={source}",
                status=result.http_status,
                code=result.business_code,
                source=source,
            )
    return None


async def _read_domestic_all(
    ctx: _Context,
    cloud: PublishCloud,
    *,
    task_id: int,
    task_no: str,
) -> PublishResult | None:
    """三份读完再判；a 读失败 > b 已确认 > c 已有结论。"""
    results = {role: await cloud.read_domestic(task_id, task_no, role) for role in _ROLES}
    hit = _first_read_failure(ctx, results) or _first_shape_invalid(ctx, results)
    return hit or _first_confirmed(ctx, results) or _first_existing(ctx, results)


async def _read_international(
    ctx: _Context, cloud: PublishCloud, *, task_no: str
) -> PublishResult | None:
    result = await cloud.read_international(task_no)
    if not result.ok:
        return _make(
            ctx,
            Action.SKIP,
            Reason.INTER_UNAVAILABLE,
            3,
            message="国际不可用 source=inter-analysis",
            status=result.http_status,
            code=result.business_code,
            source="inter-analysis",
        )
    for role in _ROLES:
        value = result.payload.get(role) if result.payload else None
        if _has_conclusion(value):
            source = f"inter-analysis.{role}"
            return _make(
                ctx,
                Action.SKIP,
                Reason.EXISTING_CONCLUSION,
                3,
                message=f"已有结论 source={source}",
                status=result.http_status,
                code=result.business_code,
                source=source,
            )
    return None


async def _check_permission(
    ctx: _Context, cloud: PublishCloud, *, task_id: int
) -> tuple[PublishResult | None, ReadResult]:
    """返回（拒绝时的终态, 权限读响应）；通过时终态为 None，响应供 dry-run 记 http_status。"""
    result = await cloud.check_permission(task_id)
    if result.ok:
        return None, result
    return (
        _make(
            ctx,
            Action.FAIL,
            _coerce_reason(result.reason),
            1,
            message=_read_failure_message(result, "task-analysis-priv"),
            status=result.http_status,
            code=result.business_code,
        ),
        result,
    )


def _create_marker_or_keep(
    ctx: _Context,
    lock: TaskLock,
    *,
    lock_root: Path,
    task_no: str,
    clock: Callable[[], datetime],
) -> None:
    ok, _path = _create_uncertain_marker(lock_root, task_no, clock)
    if not ok:
        lock.keep()
        ctx.stderr.append(MARKER_FAILED_WARNING)


def _bad_timeout_shape(state: str, conclusion: Any) -> bool:
    return state == "invalid" or not (conclusion is None or isinstance(conclusion, str))


def _write_landed(state: str, conclusion: Any) -> bool:
    return state == "confirmed" or _has_conclusion(conclusion)


def _marker_fail(
    ctx: _Context,
    lock: TaskLock,
    *,
    reason: Reason,
    message: str,
    reread: ReadResult,
    task_no: str,
    lock_root: Path,
    clock: Callable[[], datetime],
) -> PublishResult:
    _create_marker_or_keep(ctx, lock, lock_root=lock_root, task_no=task_no, clock=clock)
    return _make(
        ctx,
        Action.FAIL,
        reason,
        1,
        message=message,
        status=reread.http_status,
        code=reread.business_code,
    )


async def _handle_write_timeout(
    ctx: _Context,
    cloud: PublishCloud,
    lock: TaskLock,
    *,
    task_id: int,
    task_no: str,
    lock_root: Path,
    clock: Callable[[], datetime],
) -> PublishResult:
    reread = await cloud.read_domestic(task_id, task_no, "dev", allow_retry=False)
    if not reread.ok:
        return _marker_fail(
            ctx,
            lock,
            reason=Reason.READ_FAILED,
            message=AC17_READ_FAILED,
            reread=reread,
            task_no=task_no,
            lock_root=lock_root,
            clock=clock,
        )

    payload = reread.payload or {}
    state = _confirm_state(payload.get("isConfirm"))
    conclusion = payload.get("conclusion")
    if _bad_timeout_shape(state, conclusion):
        return _marker_fail(
            ctx,
            lock,
            reason=Reason.READ_FAILED,
            message=AC17_READ_FAILED,
            reread=reread,
            task_no=task_no,
            lock_root=lock_root,
            clock=clock,
        )

    if _write_landed(state, conclusion):
        return _make(
            ctx,
            Action.FAIL,
            Reason.WRITE_TIMEOUT,
            1,
            message=AC17_CONFIRMED,
            status=reread.http_status,
            code=reread.business_code,
        )
    return _marker_fail(
        ctx,
        lock,
        reason=Reason.WRITE_TIMEOUT,
        message=AC17_EMPTY,
        reread=reread,
        task_no=task_no,
        lock_root=lock_root,
        clock=clock,
    )


async def _handle_write(
    ctx: _Context,
    cloud: PublishCloud,
    lock: TaskLock,
    *,
    task_id: int,
    task_no: str,
    user_id: int,
    conclusion: str,
    lock_root: Path,
    clock: Callable[[], datetime],
) -> PublishResult:
    outcome = await cloud.write_conclusion(task_id=task_id, user_id=user_id, conclusion=conclusion)
    if outcome.ok:
        return _make(
            ctx,
            Action.WRITE,
            Reason.NONE,
            0,
            status=outcome.http_status,
            code=outcome.business_code,
        )
    if outcome.reason == Reason.WRITE_TIMEOUT.value:
        return await _handle_write_timeout(
            ctx,
            cloud,
            lock,
            task_id=task_id,
            task_no=task_no,
            lock_root=lock_root,
            clock=clock,
        )

    if outcome.create_marker:
        _create_marker_or_keep(ctx, lock, lock_root=lock_root, task_no=task_no, clock=clock)
    return _make(
        ctx,
        Action.FAIL,
        _coerce_reason(outcome.reason),
        1,
        message=_write_failure_message(outcome),
        status=outcome.http_status,
        code=outcome.business_code,
    )


def _holder_readable(state: LockState) -> bool:
    return bool(state.holder) and state.holder != "<unreadable>" and state.holder.count(",") == 2


def _readable_holders(state: LockState) -> tuple[str, str]:
    stdout_holder = f"holder={state.holder}"
    audit_holder = stdout_holder
    if state.stale:
        stdout_holder += " stale=true 确认后手动删除"
        audit_holder += " stale=true"
    return stdout_holder, audit_holder


def _raw_holders(ctx: _Context, state: LockState) -> tuple[str, str]:
    raw = sanitize_message(
        state.raw,
        task_id=ctx.task_id,
        task_id_raw=ctx.task_id_raw,
        action=Action.SKIP,
    )
    stdout_holder = "holder=<unreadable>"
    if raw:
        stdout_holder += f" 原文={raw}"
    return stdout_holder, "holder=<unreadable>"


def _lock_holders(ctx: _Context, state: LockState) -> tuple[str, str]:
    return _readable_holders(state) if _holder_readable(state) else _raw_holders(ctx, state)


def _lock_skip(ctx: _Context, state: LockState, lock_root: Path, task_no: str) -> PublishResult:
    path = state.path or (Path(lock_root) / f"{task_no}.lock")
    stdout_holder, audit_holder = _lock_holders(ctx, state)
    return _make(
        ctx,
        Action.SKIP,
        Reason.LOCK_HELD,
        3,
        message=stdout_holder,
        audit_message=audit_holder,
        lock_path=str(path),
    )


async def _apply_under_lock(
    ctx: _Context,
    cloud: PublishCloud,
    lock: TaskLock,
    *,
    task_id: int,
    task_no: str,
    user_id: int,
    conclusion: str,
    lock_root: Path,
    clock: Callable[[], datetime],
) -> PublishResult:
    hit = await _read_domestic_all(ctx, cloud, task_id=task_id, task_no=task_no)
    if hit is None:
        hit = await _read_international(ctx, cloud, task_no=task_no)
    if hit is not None:
        return hit
    denied, _perm = await _check_permission(ctx, cloud, task_id=task_id)
    if denied is not None:
        return denied
    return await _handle_write(
        ctx,
        cloud,
        lock,
        task_id=task_id,
        task_no=task_no,
        user_id=user_id,
        conclusion=conclusion,
        lock_root=lock_root,
        clock=clock,
    )


async def _run_apply(
    ctx: _Context,
    cloud: PublishCloud,
    *,
    task_id: int,
    task_no: str,
    user_id: int,
    conclusion: str,
    lock_root: Path,
    clock: Callable[[], datetime],
) -> PublishResult:
    ctx.step = "8"
    lock = TaskLock(lock_root, clock=clock)
    state = lock.acquire(task_no)
    if state.state == "held":
        return _lock_skip(ctx, state, lock_root, task_no)
    if state.state == "error":
        return _make(
            ctx,
            Action.FAIL,
            Reason.LOCK_ERROR,
            1,
            message=f"锁目录不可用：{state.error}",
        )

    try:
        return await _apply_under_lock(
            ctx,
            cloud,
            lock,
            task_id=task_id,
            task_no=task_no,
            user_id=user_id,
            conclusion=conclusion,
            lock_root=lock_root,
            clock=clock,
        )
    finally:
        if not lock.release():
            # 释放失败只追加告警，不改写终态：REQ-5 要求锁内复核"按该步终态退出"，
            # 写成功更不能被降级为 lock_error（上层会据此重试，导致重复写）。
            # 若此刻正有异常在飞，终态由 orchestrate 的"未捕获异常 ⇒ 1/http_error"决定。
            ctx.stderr.append(LOCK_RELEASE_FAILED_WARNING)


def _finalize(
    result: PublishResult,
    ctx: _Context,
    *,
    audit_root: Path,
    clock: Callable[[], datetime],
) -> PublishResult:
    try:
        stdout, audit = render_message(result)
        result = replace(result, stdout_lines=stdout.splitlines(), audit_message=audit)
    except Exception:
        pass
    ok = False
    try:
        ok = write_audit(audit_root, build_record(result, now=clock()))
    except Exception:
        ok = False
    stderr = [*result.stderr_lines, *ctx.stderr]
    if not ok:
        stderr.append(AUDIT_FAILED_WARNING)
    return replace(result, stderr_lines=stderr)


@dataclass(frozen=True)
class _Runtime:
    clock: Callable[[], datetime]
    environ: Mapping[str, str]
    lock_root: Path
    audit_root: Path


@dataclass(frozen=True)
class _Args:
    task_id: int
    user_id: int


class _Stop(Exception):
    """管线内部短路：携带终态，只在 `_pipeline` 边界内被捕获。"""

    def __init__(self, result: PublishResult) -> None:
        super().__init__(result.reason.value)
        self.result = result


def _runtime(
    *,
    output_root: Path,
    lock_root: Path | None,
    audit_root: Path | None,
    clock: Callable[[], datetime] | None,
    env: Mapping[str, str] | None,
) -> _Runtime:
    return _Runtime(
        clock=clock if clock is not None else _clock_default,
        environ=env if env is not None else os.environ,
        lock_root=Path(lock_root) if lock_root is not None else output_root / "publish-locks",
        audit_root=Path(audit_root) if audit_root is not None else output_root / "publish-audit",
    )


async def orchestrate(
    *,
    task_arg: str,
    user_id_arg: str | None,
    apply: bool,
    dry_run_flag: bool,
    output_root: Path,
    lock_root: Path | None = None,
    audit_root: Path | None = None,
    clock: Callable[[], datetime] | None = None,
    env: Mapping[str, str] | None = None,
    cloud: PublishCloud | None = None,
    cache: Any = None,
) -> PublishResult:
    """R4 管线入口；所有分支返回终态结果，审计恰在出口尝试落盘一次。"""
    # 锁/审计默认挂到 `--output-dir` 下（产物 review/、锁 publish-locks/、审计 publish-audit/ 同根）。
    # 曾经默认 `REPO_ROOT / "output/..."`：源码检出时等于 cwd 的 output/，看不出问题；
    # 但 wheel 安装态的 REPO_ROOT 是 site-packages ⇒ 锁与审计会写到不可写/共享的位置，
    # 而产物按 --output-dir 落在 cwd。改为随产物根走，两种安装形态语义一致。
    rt = _runtime(
        output_root=Path(output_root),
        lock_root=lock_root,
        audit_root=audit_root,
        clock=clock,
        env=env,
    )
    ctx = _Context(
        task_id=_audit_int(task_arg),
        task_id_raw=task_arg,
        user_id=_audit_int(user_id_arg),
    )

    try:
        result = await _pipeline(
            ctx=ctx,
            task_arg=task_arg,
            user_id_arg=user_id_arg,
            apply=apply,
            dry_run_flag=dry_run_flag,
            output_root=Path(output_root),
            lock_root=rt.lock_root,
            environ=rt.environ,
            cloud=cloud,
            cache=cache,
            clock=rt.clock,
        )
    except Exception as exc:
        ctx.step = ctx.step or "1"
        result = _make(ctx, Action.FAIL, Reason.HTTP_ERROR, 1, message=type(exc).__name__)
    return _finalize(result, ctx, audit_root=rt.audit_root, clock=rt.clock)


def _task_value(ctx: _Context, task_arg: str) -> int:
    value = _audit_int(task_arg)
    if value is None or value <= 0:
        raise _Stop(_usage(ctx, "task"))
    if value > _INT64_MAX:
        raise _Stop(_usage(ctx, "task_range"))
    return value


def _user_value(ctx: _Context, user_id_arg: str | None) -> int:
    if user_id_arg is None:
        raise _Stop(_usage(ctx, "user_missing"))
    value = _audit_int(user_id_arg)
    if value is None or value <= 0:
        raise _Stop(_usage(ctx, "user"))
    if value > _INT32_MAX:
        raise _Stop(_usage(ctx, "user_range"))
    return value


def _validate_args(
    ctx: _Context, task_arg: str, user_id_arg: str | None, apply: bool, dry_run_flag: bool
) -> _Args:
    if apply and dry_run_flag:
        raise _Stop(_usage(ctx, "mutex"))
    args = _Args(
        task_id=_task_value(ctx, task_arg),
        user_id=_user_value(ctx, user_id_arg),
    )
    ctx.task_id = args.task_id
    ctx.user_id = args.user_id
    return args


def _ensure_write_allowed(ctx: _Context, environ: Mapping[str, str]) -> None:
    if _truthy(environ.get("CI")) or _truthy(environ.get("GITHUB_ACTIONS")):
        raise _Stop(_disabled(ctx, CI_DISABLED_MESSAGE))
    if environ.get("DEVCLOUD_WRITEBACK_ALLOW") != "1":
        raise _Stop(_disabled(ctx, SWITCH_DISABLED_MESSAGE))


def _ensure_local_volume(ctx: _Context, lock_root: Path) -> None:
    kind = _network_kind(lock_root)
    if kind == "network":
        raise _Stop(_disabled(ctx, NETWORK_DISABLED_MESSAGE))
    if kind == "unknown":
        raise _Stop(_disabled(ctx, VOLUME_DISABLED_MESSAGE))


def _raise_if_marker(ctx: _Context, lock_root: Path) -> None:
    marker = lock_root / f"{ctx.task_id}.uncertain"
    if not _lstat_exists(marker):
        return
    raise _Stop(
        _make(
            ctx,
            Action.SKIP,
            Reason.WRITE_UNCERTAIN,
            3,
            message=_display_path(marker),
            audit_message=MARKER_AUDIT_MESSAGE,
        )
    )


def _dry_run_marker_hint(ctx: _Context, lock_root: Path) -> None:
    hint = _marker_hint(lock_root, str(ctx.task_id))
    if hint is not None:
        ctx.stderr.append(hint)


def _write_gate(ctx: _Context, *, apply: bool, lock_root: Path, environ: Mapping[str, str]) -> None:
    ctx.step = "1.5"
    if not apply:
        _dry_run_marker_hint(ctx, lock_root)
        return
    _ensure_write_allowed(ctx, environ)
    _ensure_local_volume(ctx, lock_root)
    _raise_if_marker(ctx, lock_root)


def _cloud_from_env(ctx: _Context, environ: Mapping[str, str]) -> PublishCloud:
    token = str(environ.get("DEVCLOUD_ACCESS_TOKEN") or "").strip()
    if not token:
        raise _Stop(_make(ctx, Action.FAIL, Reason.TOKEN_INVALID, 1, message=MISSING_TOKEN_MESSAGE))
    return _build_cloud()


def _token_failure_text(check: TokenCheck) -> str:
    if check.network:
        return NETWORK_MESSAGE
    return TOKEN_MESSAGE if check.reason == Reason.TOKEN_INVALID.value else PROBE_ERROR_MESSAGE


def _token_failure_result(ctx: _Context, check: TokenCheck) -> PublishResult:
    return _make(
        ctx,
        Action.FAIL,
        _coerce_reason(check.reason),
        1,
        message=_token_failure_text(check),
        status=check.http_status,
        code=check.business_code,
    )


async def _ensure_cloud(
    ctx: _Context, environ: Mapping[str, str], cloud: PublishCloud | None
) -> PublishCloud:
    ctx.step = "2"
    resolver = cloud if cloud is not None else _cloud_from_env(ctx, environ)
    check = await resolver.verify_token()
    if not check.ok:
        raise _Stop(_token_failure_result(ctx, check))
    return resolver


def _load_conclusion(ctx: _Context, *, output_root: Path, cache: Any) -> RenderedConclusion:
    task_no = str(ctx.task_id)
    ctx.step = "3"
    try:
        loaded = load_artifact(task_no, cache, output_root)
    except ArtifactMissingError as exc:
        ctx.meta["artifact_path"] = str(output_root / "review" / f"review_{task_no}.json")
        raise _Stop(_make(ctx, Action.FAIL, Reason.ARTIFACT_MISSING, 1, message=str(exc))) from exc
    except ArtifactInvalidError as exc:
        path = output_root / "review" / f"review_{task_no}.json"
        ctx.meta["artifact_path"] = str(path) if path.is_file() else f"cache:analysis/{task_no}"
        ctx.step = "3c"
        raise _Stop(_make(ctx, Action.FAIL, Reason.ARTIFACT_INVALID, 1, message=str(exc))) from exc

    _mask_payload_for_audit(ctx, {"path": loaded.path, "sha256": loaded.sha256})

    ctx.step = "3b"
    try:
        rendered = render_conclusion(loaded.payload)
    except EmptyConclusionError as exc:
        raise _Stop(_make(ctx, Action.FAIL, Reason.EMPTY_CONCLUSION, 1, message=str(exc))) from exc

    ctx.meta.update(
        {
            "conclusion": rendered.text,
            "conclusion_sha256": hashlib.sha256(rendered.text.encode("utf-8")).hexdigest(),
            "conclusion_chars": len(rendered.text),
            "original_chars": rendered.original_chars,
            "truncated": rendered.truncated,
        }
    )
    return rendered


async def _read_existing(ctx: _Context, cloud: PublishCloud, *, task_id: int) -> None:
    task_no = str(task_id)
    ctx.step = "4"
    hit = await _read_domestic_all(ctx, cloud, task_id=task_id, task_no=task_no)
    if hit is None:
        ctx.step = "5"
        hit = await _read_international(ctx, cloud, task_no=task_no)
    if hit is not None:
        raise _Stop(hit)


async def _permission_or_stop(ctx: _Context, cloud: PublishCloud, *, task_id: int) -> ReadResult:
    ctx.step = "6"
    denied, permission = await _check_permission(ctx, cloud, task_id=task_id)
    if denied is not None:
        raise _Stop(denied)
    return permission


def _dry_run_result(
    ctx: _Context, permission: ReadResult, environ: Mapping[str, str]
) -> PublishResult:
    ctx.step = "7"
    return _make(
        ctx,
        Action.DRY_RUN,
        Reason.NONE,
        0,
        status=permission.http_status,
        code=permission.business_code,
        writeback_allow=environ.get("DEVCLOUD_WRITEBACK_ALLOW") == "1",
    )


async def _pipeline(
    *,
    ctx: _Context,
    task_arg: str,
    user_id_arg: str | None,
    apply: bool,
    dry_run_flag: bool,
    output_root: Path,
    lock_root: Path,
    environ: Mapping[str, str],
    cloud: PublishCloud | None,
    cache: Any,
    clock: Callable[[], datetime],
) -> PublishResult:
    ctx.step = "1"
    try:
        args = _validate_args(ctx, task_arg, user_id_arg, apply, dry_run_flag)
        _write_gate(ctx, apply=apply, lock_root=lock_root, environ=environ)
        resolved = await _ensure_cloud(ctx, environ, cloud)
        rendered = _load_conclusion(ctx, output_root=output_root, cache=cache)
        await _read_existing(ctx, resolved, task_id=args.task_id)
        permission = await _permission_or_stop(ctx, resolved, task_id=args.task_id)
        if not apply:
            return _dry_run_result(ctx, permission, environ)
        return await _run_apply(
            ctx,
            resolved,
            task_id=args.task_id,
            task_no=str(args.task_id),
            user_id=args.user_id,
            conclusion=rendered.text,
            lock_root=lock_root,
            clock=clock,
        )
    except _Stop as stop:
        return stop.result


def _usage(ctx: _Context, key: str) -> PublishResult:
    ctx.step = "1"
    message = _USAGE_MESSAGES[key]
    return _make(ctx, Action.FAIL, Reason.USAGE_ERROR, 2, message=message)


def _disabled(ctx: _Context, message: str) -> PublishResult:
    ctx.step = "1.5"
    return _make(ctx, Action.FAIL, Reason.WRITE_DISABLED, 1, message=message)


def _build_cloud() -> PublishCloud:
    from src.api.client import APIClient
    from src.config.manager import ConfigManager

    manager = ConfigManager()
    manager.load(validate=False)
    config = manager.get_config()
    client = APIClient(
        base_url=config.api.base_url,
        token=config.api.api_key,
        retry=config.api.retry,
    )
    return PublishCloud(client)
