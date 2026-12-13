"""内部平台四种云端动作：读国内/读国际/查权限/写结论。

所有方法都返回结构化结果，不把异常抛给 CLI（AC-17 的"写结果未知"必须能被表达）。
信封判定在本模块：`HTTP 200` 只代表传输成功，成败看业务码；`data` 的有无不作成功判据。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, cast

import httpx

from src.api.client import _ENVELOPE_SUCCESS_CODES, APIClient, RawResponse
from src.api.exceptions import APIConnectionError, AuthenticationError, ServerError
from src.publish.models import ReadResult, Reason, WriteResult

#: 读与写分别设超时（FC-06）：写超时会被判为"结果未知"，宁可等久一点也不误伤。
READ_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
WRITE_TIMEOUT = httpx.Timeout(60.0, connect=10.0)

ROLE = "dev"
SOURCE_DOMESTIC = "task-analysis"
SOURCE_INTERNATIONAL = "inter-analysis"
SOURCE_PERMISSION = "task-analysis-priv"

#: 国际分析三段的 (字段名, 输出键)。
_INTERNATIONAL_KEYS = (
    ("apiDevTaskAnalysis", "dev"),
    ("apiTestTaskAnalysis", "test"),
    ("apiMgrTaskAnalysis", "mgr"),
)
#: 写结论时按状态码直接定性的情形（(状态码, 原因, 是否"结果未知")）。
_STATUS_RULES = (
    (401, Reason.WRITE_AUTH_FAILED, False),
    (403, Reason.PERMISSION_DENIED, False),
    (404, Reason.TASK_NOT_FOUND, False),
)
_MISSING = object()


@dataclass(frozen=True)
class TokenCheck:
    ok: bool
    reason: str
    network: bool = False
    http_status: int | None = None
    business_code: str | None = None


@dataclass(frozen=True)
class _Envelope:
    code: str | None
    data: Any
    message: str

    @property
    def ok(self) -> bool:
        return self.code is not None and self.code in _ENVELOPE_SUCCESS_CODES


def _code_text(raw: Any) -> str | None:
    """业务码只接受字符串或整数（`bool` 例外——它是 `int` 的子类）。"""
    if isinstance(raw, bool) or not isinstance(raw, (str, int)):
        return None
    return str(raw)


def _text(raw: Any) -> str:
    return raw.strip() if isinstance(raw, str) else ""


def _envelope(body: Any) -> _Envelope:
    if not isinstance(body, dict):
        return _Envelope(None, None, "")
    message = ""
    for key in ("msg", "message", "finalMessage"):
        message = _text(body.get(key))
        if message:
            break
    return _Envelope(_code_text(body.get("code")), body.get("data"), message)


def _optional_str(value: Any) -> bool:
    return value is None or isinstance(value, str)


def _conclusion_pair(analysis: Any) -> dict[str, str | None] | None:
    """任务分析段的 (conclusion, isConfirm)；形状不合格返回 None。"""
    if not isinstance(analysis, dict):
        return None
    conclusion = analysis.get("conclusion")
    is_confirm = analysis.get("isConfirm")
    if not (_optional_str(conclusion) and _optional_str(is_confirm)):
        return None
    return {"conclusion": conclusion, "isConfirm": is_confirm}


def _domestic_payload(data: Any) -> dict[str, str | None] | None:
    """国内分析读结果的 payload；None = 结构不合格（区别于"没有结论"）。"""
    if not isinstance(data, dict):
        return None
    analysis = data.get("taskAnalysis")
    if analysis is None:
        return {"conclusion": None, "isConfirm": None}
    return _conclusion_pair(analysis)


def _inter_value(analysis: Any) -> str | None | object:
    """单段国际分析结论；形状不合格返回 `_MISSING`（区别于"没有结论"的 None）。"""
    if analysis is None:
        return None
    if not isinstance(analysis, dict):
        return _MISSING
    conclusion = analysis.get("conclusion")
    return conclusion if _optional_str(conclusion) else _MISSING


def _inter_values(data: dict[str, Any]) -> dict[str, str | None] | None:
    """三段国际分析结论；任一段不合格返回 None。"""
    values: dict[str, str | None] = {}
    for key, label in _INTERNATIONAL_KEYS:
        value = _inter_value(data.get(key))
        if value is _MISSING:
            return None
        values[label] = cast("str | None", value)
    return values


def _permission_flags(data: Any) -> dict[str, bool] | None:
    """权限位；缺省当 False，非布尔值返回 None。"""
    if not isinstance(data, dict):
        return None
    flags: dict[str, bool] = {}
    for key in ("basicEdit", "admin"):
        value = data.get(key)
        if value is None:
            flags[key] = False
        elif isinstance(value, bool):
            flags[key] = value
        else:
            return None
    return flags


def _token_failure(e: Exception) -> TokenCheck:
    if isinstance(e, AuthenticationError):
        return TokenCheck(
            False, Reason.TOKEN_INVALID.value, http_status=getattr(e, "status_code", 401)
        )
    if isinstance(e, APIConnectionError):
        return TokenCheck(False, Reason.TOKEN_INVALID.value, network=True)
    if isinstance(e, ServerError):
        return TokenCheck(
            False, Reason.HTTP_ERROR.value, http_status=getattr(e, "status_code", 500)
        )
    return TokenCheck(False, Reason.HTTP_ERROR.value)


def _inter_failed(raw: RawResponse) -> bool:
    """国际分析的传输层判定：非「200 + 无传输错 + 可解析」一律视为不可用。"""
    return raw.transport_error is not None or raw.status_code != 200 or bool(raw.parse_error)


def _has_permission(flags: dict[str, bool]) -> bool:
    return flags["basicEdit"] or flags["admin"]


def _write_transport_result(raw: RawResponse, status: int | None) -> WriteResult | None:
    if raw.transport_error == "connect":
        # 含熔断打开（请求未发出）：不是"结果未知"，不得建 `.uncertain` 标记。
        return WriteResult(False, Reason.HTTP_ERROR.value, status, None, "", False)
    if raw.transport_error in {"timeout", "other"}:
        return WriteResult(False, Reason.WRITE_TIMEOUT.value, status, None, "", True)
    return None


def _write_envelope_result(status: int, body: Any, parse_error: bool) -> WriteResult:
    if parse_error:
        return WriteResult(False, Reason.HTTP_ERROR.value, status, None, "", True)
    envelope = _envelope(body)
    if envelope.code is None:
        return WriteResult(False, Reason.HTTP_ERROR.value, status, None, envelope.message, True)
    if envelope.ok:
        return WriteResult(True, Reason.NONE.value, status, envelope.code, "", False)
    return WriteResult(
        False, Reason.WRITE_REJECTED.value, status, envelope.code, envelope.message, False
    )


def _write_status_result(status: int) -> WriteResult:
    for code, reason, uncertain in _STATUS_RULES:
        if status == code:
            return WriteResult(False, reason.value, status, None, "", uncertain)
    if status >= 500:
        return WriteResult(False, Reason.HTTP_ERROR.value, status, None, "", False)
    if status >= 400:
        return WriteResult(False, Reason.WRITE_REJECTED.value, status, None, "", False)
    return WriteResult(False, Reason.HTTP_ERROR.value, status, None, "", True)


class PublishCloud:
    def __init__(self, client: APIClient) -> None:
        self._client = client

    async def verify_token(self) -> TokenCheck:
        try:
            ok = await self._client.verify_token()
        except Exception as e:  # noqa: BLE001 —— AC-17：任何异常都要变成结构化判定
            return _token_failure(e)
        if ok:
            return TokenCheck(True, Reason.NONE.value)
        return TokenCheck(False, Reason.TOKEN_INVALID.value, http_status=401)

    async def read_domestic(
        self,
        task_id: int,
        task_no: str,
        role: str = ROLE,
        *,
        allow_retry: bool = True,
    ) -> ReadResult:
        endpoint = f"{self._client.devspace_api_prefix}/adAnalysis/task-analysis"
        raw = await self._client.request_raw(
            "POST",
            endpoint,
            json_body={"taskId": task_id, "taskNo": task_no, "analysisRole": role},
            timeout=READ_TIMEOUT,
            allow_retry=allow_retry,
        )
        failure = self._read_failure(raw, SOURCE_DOMESTIC)
        if failure is not None:
            return failure
        envelope = _envelope(raw.body_json)
        if not envelope.ok:
            return self._http_error(raw, envelope, SOURCE_DOMESTIC)
        payload = _domestic_payload(envelope.data)
        if payload is None:
            return self._shape_invalid(raw, envelope, SOURCE_DOMESTIC)
        return self._ok(raw, envelope, payload, SOURCE_DOMESTIC)

    async def read_international(self, task_no: str) -> ReadResult:
        endpoint = f"{self._client.code_api_prefix}/{task_no}/inter-analysis"
        raw = await self._client.request_raw(
            "POST",
            endpoint,
            json_body={},
            timeout=READ_TIMEOUT,
            allow_retry=True,
        )
        if _inter_failed(raw):
            return self._inter_unavailable(raw, None, "")
        envelope = _envelope(raw.body_json)
        if not envelope.ok or not isinstance(envelope.data, dict):
            return self._inter_unavailable(raw, envelope)
        values = _inter_values(envelope.data)
        if values is None:
            return self._inter_unavailable(raw, envelope)
        return ReadResult(
            ok=True,
            payload=values,
            http_status=raw.status_code,
            business_code=envelope.code,
            reason=None,
            detail="",
            source=SOURCE_INTERNATIONAL,
        )

    async def check_permission(self, task_id: int) -> ReadResult:
        endpoint = f"{self._client.devspace_api_prefix}/task/{task_id}/task-analysis-priv"
        raw = await self._client.request_raw(
            "GET", endpoint, timeout=READ_TIMEOUT, allow_retry=True
        )
        failure = self._read_failure(raw, SOURCE_PERMISSION)
        if failure is not None:
            return failure
        envelope = _envelope(raw.body_json)
        if not envelope.ok:
            return self._http_error(raw, envelope, SOURCE_PERMISSION)
        flags = _permission_flags(envelope.data)
        if flags is None:
            return self._shape_invalid(raw, envelope, SOURCE_PERMISSION)
        if _has_permission(flags):
            return self._ok(raw, envelope, flags, SOURCE_PERMISSION)
        return ReadResult(
            ok=False,
            payload=flags,
            http_status=raw.status_code,
            business_code=envelope.code,
            reason=Reason.PERMISSION_DENIED.value,
            detail="",
            source=SOURCE_PERMISSION,
        )

    async def write_conclusion(self, *, task_id: int, user_id: int, conclusion: str) -> WriteResult:
        endpoint = f"{self._client.devspace_api_prefix}/adAnalysis/created/task-analysis"
        raw = await self._client.request_raw(
            "POST",
            endpoint,
            json_body={"taskId": task_id, "analysisRole": ROLE, "conclusion": conclusion},
            params={"userId": user_id},
            timeout=WRITE_TIMEOUT,
            allow_retry=False,
            follow_redirects=False,
        )
        return self._map_write(raw)

    @staticmethod
    def _map_write(raw: RawResponse) -> WriteResult:
        status = raw.status_code
        transport = _write_transport_result(raw, status)
        if transport is not None:
            return transport
        if status is None:
            return WriteResult(False, Reason.WRITE_TIMEOUT.value, None, None, "", True)
        if status == 200:
            return _write_envelope_result(status, raw.body_json, bool(raw.parse_error))
        return _write_status_result(status)

    @staticmethod
    def _read_failure(raw: RawResponse, source: str) -> ReadResult | None:
        """传输/状态/解析层的失败；返回 None 表示可以继续看信封。"""
        if raw.transport_error is not None:
            return ReadResult(False, None, None, None, Reason.HTTP_ERROR.value, "", source)
        status = raw.status_code
        if status is None:
            return ReadResult(False, None, None, None, Reason.HTTP_ERROR.value, "", source)
        if status != 200:
            reason = {
                401: Reason.TOKEN_INVALID,
                403: Reason.PERMISSION_DENIED,
                404: Reason.TASK_NOT_FOUND,
            }.get(status, Reason.HTTP_ERROR)
            return ReadResult(False, None, status, None, reason.value, "", source)
        if raw.parse_error:
            return ReadResult(False, None, 200, None, Reason.HTTP_ERROR.value, "", source)
        return None

    @staticmethod
    def _http_error(raw: RawResponse, envelope: _Envelope, source: str) -> ReadResult:
        return ReadResult(
            False,
            None,
            raw.status_code,
            envelope.code,
            Reason.HTTP_ERROR.value,
            envelope.message,
            source,
        )

    @staticmethod
    def _shape_invalid(raw: RawResponse, envelope: _Envelope, source: str) -> ReadResult:
        return ReadResult(
            False,
            None,
            raw.status_code,
            envelope.code,
            Reason.READ_SHAPE_INVALID.value,
            "",
            source,
        )

    @staticmethod
    def _ok(
        raw: RawResponse, envelope: _Envelope, payload: dict[str, Any], source: str
    ) -> ReadResult:
        return ReadResult(
            ok=True,
            payload=payload,
            http_status=raw.status_code,
            business_code=envelope.code,
            reason=None,
            detail="",
            source=source,
        )

    @staticmethod
    def _inter_unavailable(
        raw: RawResponse, envelope: _Envelope | None, message: str = ""
    ) -> ReadResult:
        return ReadResult(
            False,
            None,
            raw.status_code,
            envelope.code if envelope is not None else None,
            Reason.INTER_UNAVAILABLE.value,
            envelope.message if envelope is not None else message,
            SOURCE_INTERNATIONAL,
        )
