"""`fault-review publish` 的结果类型与固定枚举。

枚举与 AC-10/R6 逐一对应；`PublishResult` 同时供 stdout 与审计使用，
避免两处各自拼措辞造成漂移。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Action(str, Enum):
    DRY_RUN = "dry_run"
    WRITE = "write"
    SKIP = "skip"
    FAIL = "fail"


class Reason(str, Enum):  # 21 项，与 AC-10 审计枚举逐一对应
    NONE = "none"
    EXISTING_CONCLUSION = "existing_conclusion"
    CONFIRMED = "confirmed"
    LOCK_HELD = "lock_held"
    INTER_UNAVAILABLE = "inter_unavailable"
    TOKEN_INVALID = "token_invalid"
    PERMISSION_DENIED = "permission_denied"
    ARTIFACT_MISSING = "artifact_missing"
    WRITE_REJECTED = "write_rejected"
    WRITE_TIMEOUT = "write_timeout"
    WRITE_AUTH_FAILED = "write_auth_failed"
    HTTP_ERROR = "http_error"
    READ_FAILED = "read_failed"
    WRITE_DISABLED = "write_disabled"
    WRITE_UNCERTAIN = "write_uncertain"
    USAGE_ERROR = "usage_error"
    EMPTY_CONCLUSION = "empty_conclusion"
    TASK_NOT_FOUND = "task_not_found"
    READ_SHAPE_INVALID = "read_shape_invalid"
    LOCK_ERROR = "lock_error"
    ARTIFACT_INVALID = "artifact_invalid"


class PublishError(Exception):
    """publish 链路的可预期失败基类（不携带密钥/正文）。"""


class ArtifactMissingError(PublishError):
    pass


class ArtifactInvalidError(PublishError):
    pass


class EmptyConclusionError(PublishError):
    pass


@dataclass(frozen=True)
class RenderedConclusion:
    # 正文不得进 repr：与 PublishResult.conclusion 同一条泄露面。
    text: str = field(repr=False)
    original_chars: int
    truncated: bool


@dataclass(frozen=True)
class ReadResult:
    ok: bool
    # payload 里是云端三份结论原文，repr/日志同样不得带出。
    payload: dict[str, Any] | None = field(repr=False)
    http_status: int | None
    business_code: str | None
    reason: str | None
    detail: str = field(default="", repr=False)
    source: str | None = None


@dataclass(frozen=True)
class WriteResult:
    ok: bool
    reason: str
    http_status: int | None = None
    business_code: str | None = None
    detail: str = field(default="", repr=False)
    create_marker: bool = False


@dataclass(frozen=True)
class PublishResult:
    action: Action
    reason: Reason
    exit_code: int
    step: str = "1"
    terminal_http_status: int | None = None
    terminal_business_code: str | None = None
    # 结论全文、脱敏前文案与含正文的 stdout 预览都不得进 repr：
    # dataclass 默认 repr 会绕过 audit 的单点脱敏（dry-run 预览本身含结论正文）。
    stdout_lines: list[str] = field(default_factory=list, repr=False)
    message: str = field(default="", repr=False)
    audit_message: str | None = field(default=None, repr=False)
    source: str | None = None
    task_id: int | None = None
    task_id_raw: str | None = None
    user_id: int | None = None
    artifact_path: str | None = None
    artifact_sha256: str | None = None
    conclusion_sha256: str | None = None
    conclusion_chars: int = 0
    original_chars: int = 0
    truncated: bool = False
    conclusion: str = field(default="", repr=False)
    is_confirm: str | None = None
    lock_path: str | None = None
    writeback_allow: bool = False
    stderr_lines: list[str] = field(default_factory=list, repr=False)
