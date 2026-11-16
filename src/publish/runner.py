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
    WriteResult,
)
from src.publish.template import clean_text, render_conclusion

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

BJ = timezone(timedelta(hours=8))

TOKEN_MESSAGE = "令牌无效或已过期，请重新申请令牌后重跑"
NETWORK_MESSAGE = "无法连接研发云，请检查网络后重跑"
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


def _drive_kind(path: Path) -> str | None:
    """Windows 卷类型：`network` / `unknown` / None（不可判不在此判定）。"""
    if os.name != "nt":
        return None
    try:
        import ctypes

        anchor = os.path.splitdrive(str(path.resolve()))[0]
        if not anchor:
            return "unknown"
        kind = ctypes.windll.kernel32.GetDriveTypeW(anchor + "\\")
    except Exception:
        return "unknown"
    if kind == 4:
        return "network"
    if kind in (0, 1):
        return "unknown"
    return None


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
    detail = clean_text(result.detail)
    if not detail:
        status = result.http_status
        if result.reason == Reason.PERMISSION_DENIED.value:
            detail = f"无权限（HTTP {status}）" if status is not None else "无权限访问该故障单"
        elif result.reason == Reason.TASK_NOT_FOUND.value:
            detail = f"故障单不存在（HTTP {status}）" if status is not None else "故障单不存在"
        elif result.reason == Reason.READ_SHAPE_INVALID.value:
            detail = "响应结构不符合预期"
        elif result.reason == Reason.HTTP_ERROR.value:
            detail = f"研发云返回异常（HTTP {status}）" if status is not None else NETWORK_MESSAGE
        else:
            detail = result.reason or "读取研发云失败"
    return f"source={endpoint}；{detail}"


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
        detail = clean_text(result.detail)
        if detail:
            return detail
        if result.business_code is not None:
            return f"写入被拒绝（业务码 {result.business_code}）"
        return f"写入被拒绝（HTTP {status}）"
    if result.create_marker:
        # 已建 `.uncertain` 即已阻断重跑：文案必须先表达"结果未知"，不能引导用户重跑。
        if status is None:
            return WRITE_UNKNOWN_NO_STATUS
        if status == 200:
            return WRITE_UNKNOWN_NO_CODE
        return WRITE_UNKNOWN_STATUS.format(status=status)
    if status is None:
        return NETWORK_MESSAGE
    if status >= 500:
        return f"研发云返回服务端错误（HTTP {status}）"
    if status >= 400:
        return f"研发云返回异常（HTTP {status}）"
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


def render_message(result: PublishResult) -> tuple[str, str]:
    """stdout 与审计的唯一措辞源（审计差异：skip 去前缀、①②③④ 在 audit.py）。"""
    if result.action == Action.FAIL:
        head = f"失败：step={result.step} reason={result.reason.value}"
        if result.terminal_business_code is not None:
            head += f" code={result.terminal_business_code}"
        return f"{head} message={result.message}", result.message

    if result.action == Action.SKIP:
        if result.reason == Reason.LOCK_HELD:
            audit = result.audit_message or result.message
            return f"跳过：锁已存在 lock={result.lock_path} {result.message}", audit
        if result.reason == Reason.WRITE_UNCERTAIN:
            return f"跳过：存在未确认写入标记 path={result.message}", MARKER_AUDIT_MESSAGE
        if result.reason == Reason.CONFIRMED:
            value = result.is_confirm or ""
            stdout_core = f"已确认 source={result.source} isConfirm={value[:50]}"
            audit_core = f"已确认 source={result.source} isConfirm={value}"
            return f"跳过：{stdout_core}", audit_core
        return f"跳过：{result.message}", result.message

    if result.action == Action.WRITE:
        line = (
            f"已写入：task_id={result.task_id} role=dev chars={result.conclusion_chars} "
            f"sha256={result.conclusion_sha256}"
        )
        return line, ""

    preview = (
        f"预览：task_id={result.task_id} role=dev user_id={result.user_id} "
        f"chars={result.conclusion_chars} sha256={result.conclusion_sha256}"
    )
    hint = f"提示：DEVCLOUD_WRITEBACK_ALLOW={'已开启' if result.writeback_allow else '未开启'}"
    return f"{preview}\n{hint}\n\n{result.conclusion}", ""


def _create_uncertain_marker(
    lock_root: Path, task_no: str, clock: Callable[[], datetime]
) -> tuple[bool, Path]:
    """`O_CREAT|O_EXCL` 写标记；已存在视为成功（阻断语义已成立）。"""
    path = Path(lock_root) / f"{task_no}.uncertain"
    payload = json.dumps(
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
    ok = True
    try:
        written = 0
        while written < len(payload):
            chunk = os.write(fd, payload[written:])
            if chunk <= 0:
                raise OSError("短写：标记内容未完整落盘")
            written += chunk
    except OSError:
        ok = False
    finally:
        try:
            os.close(fd)
        except OSError:
            ok = False
    return ok, path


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


async def _read_domestic_all(
    ctx: _Context,
    cloud: PublishCloud,
    *,
    task_id: int,
    task_no: str,
) -> PublishResult | None:
    """三份读完再判；a 读失败 > b 已确认 > c 已有结论。"""
    results: dict[str, ReadResult] = {}
    for role in _ROLES:
        results[role] = await cloud.read_domestic(task_id, task_no, role)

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

    for role in _ROLES:
        result = results[role]
        value = result.payload.get("isConfirm") if result.payload else None
        if _confirm_state(value) == "invalid":
            return _make(
                ctx,
                Action.FAIL,
                Reason.READ_SHAPE_INVALID,
                1,
                message="source=task-analysis；isConfirm 类型不符合预期",
                status=result.http_status,
                code=result.business_code,
            )

    # 先查全部角色的 invalid 再看 confirmed：否则同一输入组合的终态会随
    # `_ROLES` 顺序在 1/read_shape_invalid 与 3/confirmed 之间摆动（AC-13 取前者）。
    for role in _ROLES:
        result = results[role]
        value = result.payload.get("isConfirm") if result.payload else None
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

    for role in _ROLES:
        result = results[role]
        value = result.payload.get("conclusion") if result.payload else None
        if _has_conclusion(value):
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
        _create_marker_or_keep(ctx, lock, lock_root=lock_root, task_no=task_no, clock=clock)
        return _make(
            ctx,
            Action.FAIL,
            Reason.READ_FAILED,
            1,
            message=AC17_READ_FAILED,
            status=reread.http_status,
            code=reread.business_code,
        )

    payload = reread.payload or {}
    state = _confirm_state(payload.get("isConfirm"))
    conclusion = payload.get("conclusion")
    if state == "invalid" or not (conclusion is None or isinstance(conclusion, str)):
        _create_marker_or_keep(ctx, lock, lock_root=lock_root, task_no=task_no, clock=clock)
        return _make(
            ctx,
            Action.FAIL,
            Reason.READ_FAILED,
            1,
            message=AC17_READ_FAILED,
            status=reread.http_status,
            code=reread.business_code,
        )

    if state == "confirmed" or _has_conclusion(conclusion):
        return _make(
            ctx,
            Action.FAIL,
            Reason.WRITE_TIMEOUT,
            1,
            message=AC17_CONFIRMED,
            status=reread.http_status,
            code=reread.business_code,
        )

    _create_marker_or_keep(ctx, lock, lock_root=lock_root, task_no=task_no, clock=clock)
    return _make(
        ctx,
        Action.FAIL,
        Reason.WRITE_TIMEOUT,
        1,
        message=AC17_EMPTY,
        status=reread.http_status,
        code=reread.business_code,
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


def _lock_skip(ctx: _Context, state: LockState, lock_root: Path, task_no: str) -> PublishResult:
    path = state.path or (Path(lock_root) / f"{task_no}.lock")
    if state.holder and state.holder != "<unreadable>" and state.holder.count(",") == 2:
        stdout_holder = f"holder={state.holder}"
        audit_holder = stdout_holder
        if state.stale:
            stdout_holder += " stale=true 确认后手动删除"
            audit_holder += " stale=true"
    else:
        raw = sanitize_message(
            state.raw,
            task_id=ctx.task_id,
            task_id_raw=ctx.task_id_raw,
            action=Action.SKIP,
        )
        stdout_holder = "holder=<unreadable>"
        if raw:
            stdout_holder += f" 原文={raw}"
        audit_holder = "holder=<unreadable>"
    return _make(
        ctx,
        Action.SKIP,
        Reason.LOCK_HELD,
        3,
        message=stdout_holder,
        audit_message=audit_holder,
        lock_path=str(path),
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

    result: PublishResult | None = None
    try:
        hit = await _read_domestic_all(ctx, cloud, task_id=task_id, task_no=task_no)
        if hit is None:
            hit = await _read_international(ctx, cloud, task_no=task_no)
        if hit is not None:
            result = hit
        else:
            denied, _perm = await _check_permission(ctx, cloud, task_id=task_id)
            if denied is not None:
                result = denied
            else:
                result = await _handle_write(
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
    assert result is not None  # nosec B101 - 管线每个分支都固定终态
    return result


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
    moment = clock if clock is not None else _clock_default
    environ = env if env is not None else os.environ
    # 默认挂到 `--output-dir` 下（产物 review/、锁 publish-locks/、审计 publish-audit/ 同根）。
    # 曾经默认 `REPO_ROOT / "output/..."`：源码检出时等于 cwd 的 output/，看不出问题；
    # 但 wheel 安装态的 REPO_ROOT 是 site-packages ⇒ 锁与审计会写到不可写/共享的位置，
    # 而产物按 --output-dir 落在 cwd。改为随产物根走，两种安装形态语义一致。
    lock_root = Path(lock_root) if lock_root is not None else output_root / "publish-locks"
    audit_root = Path(audit_root) if audit_root is not None else output_root / "publish-audit"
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
            lock_root=lock_root,
            environ=environ,
            cloud=cloud,
            cache=cache,
            clock=moment,
        )
    except Exception as exc:
        ctx.step = ctx.step if ctx.step else "1"
        result = _make(ctx, Action.FAIL, Reason.HTTP_ERROR, 1, message=type(exc).__name__)
    return _finalize(result, ctx, audit_root=audit_root, clock=moment)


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
    if apply and dry_run_flag:
        return _usage(ctx, "mutex")

    task_value = _audit_int(task_arg)
    if task_value is None or task_value <= 0:
        return _usage(ctx, "task")
    if task_value > _INT64_MAX:
        return _usage(ctx, "task_range")
    ctx.task_id = task_value

    if user_id_arg is None:
        return _usage(ctx, "user_missing")
    user_value = _audit_int(user_id_arg)
    if user_value is None or user_value <= 0:
        return _usage(ctx, "user")
    if user_value > _INT32_MAX:
        return _usage(ctx, "user_range")
    ctx.user_id = user_value

    ctx.step = "1.5"
    if apply:
        if _truthy(environ.get("CI")) or _truthy(environ.get("GITHUB_ACTIONS")):
            return _disabled(ctx, CI_DISABLED_MESSAGE)
        if environ.get("DEVCLOUD_WRITEBACK_ALLOW") != "1":
            return _disabled(ctx, SWITCH_DISABLED_MESSAGE)
        kind = _network_kind(lock_root)
        if kind == "network":
            return _disabled(ctx, NETWORK_DISABLED_MESSAGE)
        if kind == "unknown":
            return _disabled(ctx, VOLUME_DISABLED_MESSAGE)
        marker = lock_root / f"{task_value}.uncertain"
        if _lstat_exists(marker):
            return _make(
                ctx,
                Action.SKIP,
                Reason.WRITE_UNCERTAIN,
                3,
                message=_display_path(marker),
                audit_message=MARKER_AUDIT_MESSAGE,
            )
    else:
        hint = _marker_hint(lock_root, str(task_value))
        if hint is not None:
            ctx.stderr.append(hint)

    ctx.step = "2"
    token_check: TokenCheck | None = None
    if cloud is None:
        token = str(environ.get("DEVCLOUD_ACCESS_TOKEN") or "").strip()
        if not token:
            return _make(
                ctx,
                Action.FAIL,
                Reason.TOKEN_INVALID,
                1,
                message=MISSING_TOKEN_MESSAGE,
            )
        cloud = _build_cloud()
    token_check = await cloud.verify_token()
    if not token_check.ok:
        message = (
            NETWORK_MESSAGE
            if token_check.network
            else (
                TOKEN_MESSAGE
                if token_check.reason == Reason.TOKEN_INVALID.value
                else PROBE_ERROR_MESSAGE
            )
        )
        return _make(
            ctx,
            Action.FAIL,
            _coerce_reason(token_check.reason),
            1,
            message=message,
            status=token_check.http_status,
            code=token_check.business_code,
        )

    ctx.step = "3"
    task_no = str(task_value)
    try:
        loaded = load_artifact(task_no, cache, output_root)
    except ArtifactMissingError as exc:
        path = output_root / "review" / f"review_{task_no}.json"
        ctx.meta["artifact_path"] = str(path)
        return _make(ctx, Action.FAIL, Reason.ARTIFACT_MISSING, 1, message=str(exc))
    except ArtifactInvalidError as exc:
        path = output_root / "review" / f"review_{task_no}.json"
        ctx.meta["artifact_path"] = str(path) if path.is_file() else f"cache:analysis/{task_no}"
        ctx.step = "3c"
        return _make(ctx, Action.FAIL, Reason.ARTIFACT_INVALID, 1, message=str(exc))

    _mask_payload_for_audit(ctx, {"path": loaded.path, "sha256": loaded.sha256})

    ctx.step = "3b"
    try:
        rendered = render_conclusion(loaded.payload)
    except EmptyConclusionError as exc:
        return _make(ctx, Action.FAIL, Reason.EMPTY_CONCLUSION, 1, message=str(exc))

    ctx.meta.update(
        {
            "conclusion": rendered.text,
            "conclusion_sha256": hashlib.sha256(rendered.text.encode("utf-8")).hexdigest(),
            "conclusion_chars": len(rendered.text),
            "original_chars": rendered.original_chars,
            "truncated": rendered.truncated,
        }
    )

    ctx.step = "4"
    hit = await _read_domestic_all(ctx, cloud, task_id=task_value, task_no=task_no)
    if hit is None:
        ctx.step = "5"
        hit = await _read_international(ctx, cloud, task_no=task_no)
    if hit is not None:
        return hit

    ctx.step = "6"
    denied, permission = await _check_permission(ctx, cloud, task_id=task_value)
    if denied is not None:
        return denied

    if not apply:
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

    return await _run_apply(
        ctx,
        cloud,
        task_id=task_value,
        task_no=task_no,
        user_id=user_value,
        conclusion=rendered.text,
        lock_root=lock_root,
        clock=clock,
    )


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
