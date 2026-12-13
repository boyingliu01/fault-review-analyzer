"""审计落盘与脱敏（AC-10 / R7）。

规则全仓只在这里实现一份：结构化字段（`task_id=` / `user_id=` / `sha256=` / `lock=`）由
调用方在脱敏**之后**拼接，不经本模块的正则；本模块只处理**服务端文本**。执行序按设计
§3.5：⓪ 单行归一 → ② 单号保护 → ③ 令牌脱敏 → ① 正文剥离 → ④ 截 200 → ⑤ fail 后缀。
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from src.publish.models import Action, PublishResult, Reason

if TYPE_CHECKING:
    from collections.abc import Mapping

AUDIT_FIELDS: tuple[str, ...] = (
    "ts",
    "task_id",
    "role",
    "step",
    "action",
    "reason",
    "user_id",
    "artifact_path",
    "artifact_sha256",
    "conclusion_sha256",
    "conclusion_chars",
    "original_chars",
    "truncated",
    "http_status",
    "business_code",
    "message",
)

ROLE = "dev"
_MAX_MESSAGE_CHARS = 200
_STRIP_WINDOW_CHARS = 1000
_BODY_TOKEN_CHARS = 20
_PLACEHOLDER = "<server-msg-withheld>"
_REDACTED = "<redacted>"

_BEIJING = timezone(timedelta(hours=8))
# C1 控制符（U+0080-U+009F）除 NEL（U+0085，已是 \s 白空格）外同样不可见，且 \s 不覆盖，
# 会像 Cf 一样把 ≥20 的长令牌切成短片段，故删除（NEL 交给 ⓪ 折成空格）。
_C1 = re.compile(r"[\x80-\x84\x86-\x9f]")
_C0 = re.compile(r"[\x00-\x1f\x7f]")
_WHITESPACE = re.compile(r"\s+")
_BEARER = re.compile(r"(?i)bearer\s+\S+")
_TOKEN_CHARS = r"[A-Za-z0-9+/=_.\-]"
_LONG_TOKEN = re.compile(rf"{_TOKEN_CHARS}{{20,}}")
_EXEMPT_TOKENS = frozenset({"CI", "GITHUB_ACTIONS"})
# 固定措辞里的命中源（`已有结论 source=adAnalysis.test`）本身带 `=`/`.`，会被 ≥20 长串规则
# 整块打成 `<redacted>`，把 R6 的逐字断言面抹掉。**只豁免端点白名单**——前缀放行任意
# `source=...；` 会让 `source=<敏感令牌>；` 整段绕过脱敏，故前缀与整词共用同一白名单。
_SOURCE_ENDPOINT = (
    r"adAnalysis\.(?:dev|test|mgr)"
    r"|inter-analysis(?:\.(?:dev|test|mgr))?"
    r"|task-analysis(?:-priv)?"
)
_SOURCE_TOKEN = re.compile(rf"^source=(?:{_SOURCE_ENDPOINT})$")
_SOURCE_PREFIX = re.compile(rf"^source=(?:{_SOURCE_ENDPOINT})；")


def _drop_format_chars(text: str) -> str:
    """删除全部 Cf（Unicode 格式字符）与 Cs（孤立代理项）——按类别判，不用固定区间，
    否则新增格式字符或生僻区段（U+0600/U+110BD 等）会成为切断长令牌的绕过面。"""
    return "".join(ch for ch in text if unicodedata.category(ch) not in {"Cf", "Cs"})


def _single_line(text: str) -> str:
    return _WHITESPACE.sub(" ", _C0.sub(" ", _C1.sub("", _drop_format_chars(text)))).strip()


def _protect_task_id(text: str, task_id: int | None, task_id_raw: str | None) -> str:
    """②：只替换当前单号的两种形态，且必须是独立 token。

    边界必须与 ③ 的长令牌字符集**完全一致**（字母/数字/下划线 + `+ / = _ . -`）：
    `abc<单号>def...`、`sk-<单号>-abcdefghijklmn` 都是**长令牌的一部分**，在 ③ 之前
    把它切开会让 `_LONG_TOKEN` 再也匹配不到完整令牌，两段各自短于 20 码点而逃过脱敏。
    """
    forms = {str(task_id)} if task_id is not None else set()
    if task_id_raw:
        forms.add(task_id_raw.strip())
    for form in sorted(forms, key=len, reverse=True):
        if form.isdigit():
            text = re.sub(
                rf"(?<!{_TOKEN_CHARS}){re.escape(form)}(?!{_TOKEN_CHARS})", "<task_id>", text
            )
    return text


def _keep_token(match: re.Match[str]) -> str:
    token = match.group(0)
    if token in _EXEMPT_TOKENS or re.fullmatch(r"DEVCLOUD_[A-Z_]+", token):
        return token
    if _SOURCE_TOKEN.match(token):
        return token
    return _REDACTED


def _redact(text: str) -> str:
    return _LONG_TOKEN.sub(_keep_token, _BEARER.sub(_REDACTED, text))


def _split_source_prefix(text: str) -> tuple[str, str]:
    """`source=<端点>；` 是固定契约前缀，不参与 ②③①（否则会被长串规则打成 `<redacted>`）。"""
    match = _SOURCE_PREFIX.match(text)
    if match:
        return text[: match.end()], text[match.end() :]
    return "", text


def _find_window(text: str, conclusion: str, index: int, size: int) -> int:
    """`text[index:]` 处是否起一个结论窗口；尾部不足 size 码点返回 -1。"""
    window = text[index : index + size]
    if len(window) != size:
        return -1
    return conclusion.find(window)


def _swallow(text: str, index: int, conclusion: str, start: int) -> int:
    """窗口命中后继续吞掉结论的后续码点，返回新的 index。

    服务端整段回显时，结论长度不是 20 的整数倍，剩下的 <20 码点尾巴凑不出完整窗口，
    不在这里吞掉就会原样漏进 message。
    """
    while index < len(text) and start < len(conclusion) and text[index] == conclusion[start]:
        index += 1
        start += 1
    return index


def _strip_conclusion(text: str, conclusion: str) -> str:
    """①：逐起点匹配结论窗口并整体替换（只作用于正文）。

    `conclusion` 必须是**与 `text` 同口径**的形态（已 ⓪ 单行归一、②③ 处理）：正文里的
    换行已被折成空格，结论若仍带 `\\n`，跨行窗口永远匹配不到；结论内的 ≥20 长串已被替换成
    `<redacted>`，用原文匹配会在替换点附近残留片段。
    """
    size = min(_BODY_TOKEN_CHARS, len(conclusion))
    if size == 0:
        return text

    out: list[str] = []
    index = 0
    while index < len(text):
        start = _find_window(text, conclusion, index, size)
        if start < 0:
            out.append(text[index])
            index += 1
            continue
        out.append(_PLACEHOLDER)
        index = _swallow(text, index + size, conclusion, start + size)
    return "".join(out)


def _conclusion_needles(conclusion: str, task_id: int | None, task_id_raw: str | None) -> list[str]:
    """结论的匹配针：⓪ 单行后的原文 + ③ 之后的形态（两者不同才都要）。

    正文在 ③ 之后，结论里的 ≥20 长串已变成 `<redacted>`；只用原文匹配会在替换点前后
    留下窗口（结论片段残留），只用 `_redact(结论)` 又会让"结论本身只是一条长串"退化成
    一个通用占位符针——那会把正文里无关的 `<redacted>` 误判成结论回显，故跳过该退化形态。
    """
    text = _single_line(conclusion)
    if not text:
        return []
    raw = _protect_task_id(text, task_id, task_id_raw)
    redacted = _protect_task_id(_redact(text), task_id, task_id_raw)
    if redacted in (raw, _REDACTED):
        return [raw]
    return [raw, redacted]


def sanitize_message(
    message: str,
    *,
    task_id: int | None = None,
    task_id_raw: str | None = None,
    conclusion: str = "",
    action: str | Action = "",
) -> str:
    """⓪②③①④ 后的服务端文本（stdout 与审计同源）。"""
    prefix, body = _split_source_prefix(_single_line(message)[:_STRIP_WINDOW_CHARS])
    body = _protect_task_id(body, task_id, task_id_raw)
    body = _redact(body)
    if action == Action.FAIL and conclusion:
        for needle in _conclusion_needles(conclusion, task_id, task_id_raw):
            body = _strip_conclusion(body, needle)
    return (prefix + body)[:_MAX_MESSAGE_CHARS]


def sanitize_for_audit(
    message: str,
    *,
    task_id: int | None = None,
    task_id_raw: str | None = None,
    conclusion: str = "",
    action: str | Action = "",
    reason: str | Reason = "",
) -> str:
    """审计侧 message：在 stdout 同源文本后追加 ⑤ 单号后缀。"""
    text = sanitize_message(
        message,
        task_id=task_id,
        task_id_raw=task_id_raw,
        conclusion=conclusion,
        action=action,
    )
    if action == Action.FAIL and reason != Reason.USAGE_ERROR and task_id is not None:
        text += f" task_id={task_id}"
    return text


def build_record(result: PublishResult, *, now: datetime | None = None) -> dict[str, Any]:
    """按 16 键白名单组装一条审计记录（不落盘）。

    `dry_run`/`write` 的 message 固定为 `null`（结构化字段已单独入账：AC-10），
    `skip`/`fail` 才记脱敏后的文案。
    """
    moment = now if now is not None else datetime.now(_BEIJING)
    if result.action in (Action.DRY_RUN, Action.WRITE):
        message: str | None = None
    else:
        message = sanitize_for_audit(
            result.audit_message or "",
            task_id=result.task_id,
            task_id_raw=result.task_id_raw,
            conclusion=result.conclusion,
            action=result.action,
            reason=result.reason,
        )
    return {
        "ts": moment.isoformat(timespec="seconds"),
        "task_id": result.task_id,
        "role": ROLE,
        "step": result.step,
        "action": result.action.value,
        "reason": result.reason.value,
        "user_id": result.user_id,
        "artifact_path": result.artifact_path,
        "artifact_sha256": result.artifact_sha256,
        "conclusion_sha256": result.conclusion_sha256,
        "conclusion_chars": int(result.conclusion_chars),
        "original_chars": int(result.original_chars),
        "truncated": bool(result.truncated),
        "http_status": result.terminal_http_status,
        "business_code": result.terminal_business_code,
        "message": message,
    }


def _audit_line(record: Mapping[str, Any]) -> tuple[str, bytes] | None:
    """(月份分片名, JSONL 单行)；不可落盘时返回 None（不改终态与退出码）。"""
    try:
        line = json.dumps(dict(record), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        month = str(record["ts"])[:7]
        # 月分片名靠 ts 前 7 位拼出；非 YYYY-MM（外部构造的记录）一律不落盘，避免路径穿越。
        if re.fullmatch(r"\d{4}-\d{2}", month) is None:
            return None
        # 未配对代理项（服务端 JSON 里的 \ud800 之类）会让 encode 抛 UnicodeEncodeError
        # （ValueError 子类）：必须在同一处吞掉，否则审计异常会改变终态与退出码。
        return month, (line + "\n").encode("utf-8")
    except (KeyError, TypeError, ValueError):
        return None


def _append_all(fd: int, data: bytes) -> bool:
    written = 0
    while written < len(data):
        chunk = os.write(fd, data[written:])
        if chunk <= 0:
            break
        written += chunk
    return written == len(data)


def _append_file(path: Path, data: bytes) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(
            path,
            os.O_APPEND | os.O_CREAT | os.O_WRONLY | getattr(os, "O_BINARY", 0),
            0o644,
        )
        try:
            return _append_all(fd, data)
        finally:
            os.close(fd)
    except (OSError, ValueError):
        # ValueError：路径含 NUL 等非法字符（mkdir/open 抛），同样不得改变终态。
        return False


def write_audit(audit_root: Path, record: Mapping[str, Any]) -> bool:
    """追加一行 JSONL；任何异常都吞掉并返回 False（不改终态与退出码）。"""
    built = _audit_line(record)
    if built is None:
        return False
    month, data = built
    return _append_file(Path(audit_root) / f"{month}.jsonl", data)
