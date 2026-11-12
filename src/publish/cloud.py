"""研发云四种云端动作：读国内/读国际/查权限/写结论。

所有方法都返回结构化结果，不把异常抛给 CLI（AC-17 的"写结果未知"必须能被表达）。
信封判定在本模块：`HTTP 200` 只代表传输成功，成败看业务码；`data` 的有无不作成功判据。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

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


class PublishCloud:
    def __init__(self, client: APIClient) -> None:
        self._client = client

    async def verify_token(self) -> TokenCheck:
        try:
            ok = await self._client.verify_token()
        except AuthenticationError as e:
            return TokenCheck(
                False, Reason.TOKEN_INVALID.value, http_status=getattr(e, "status_code", 401)
            )
        except APIConnectionError:
            return TokenCheck(False, Reason.TOKEN_INVALID.value, network=True)
        except ServerError as e:
            return TokenCheck(
                False, Reason.HTTP_ERROR.value, http_status=getattr(e, "status_code", 500)
            )
        except Exception:
            return TokenCheck(False, Reason.HTTP_ERROR.value)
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
        data = envelope.data
        if not isinstance(data, dict):
            return self._shape_invalid(raw, envelope, SOURCE_DOMESTIC)
        analysis = data.get("taskAnalysis")
        if analysis is None:
            return self._ok(raw, envelope, {"conclusion": None, "isConfirm": None}, SOURCE_DOMESTIC)
        if not isinstance(analysis, dict):
            return self._shape_invalid(raw, envelope, SOURCE_DOMESTIC)
        conclusion = analysis.get("conclusion")
        is_confirm = analysis.get("isConfirm")
        if conclusion is not None and not isinstance(conclusion, str):
            return self._shape_invalid(raw, envelope, SOURCE_DOMESTIC)
        if is_confirm is not None and not isinstance(is_confirm, str):
            return self._shape_invalid(raw, envelope, SOURCE_DOMESTIC)
        return self._ok(
            raw,
            envelope,
            {"conclusion": conclusion, "isConfirm": is_confirm},
            SOURCE_DOMESTIC,
        )

    async def read_international(self, task_no: str) -> ReadResult:
        endpoint = f"{self._client.code_api_prefix}/{task_no}/inter-analysis"
        raw = await self._client.request_raw(
            "POST",
            endpoint,
            json_body={},
            timeout=READ_TIMEOUT,
            allow_retry=True,
        )
        if raw.transport_error is not None or raw.status_code != 200 or raw.parse_error:
            return self._inter_unavailable(raw, None, "")
        envelope = _envelope(raw.body_json)
        if not envelope.ok:
            return self._inter_unavailable(raw, envelope)
        data = envelope.data
        if not isinstance(data, dict):
            return self._inter_unavailable(raw, envelope)
        values: dict[str, str | None] = {}
        for key, label in (
            ("apiDevTaskAnalysis", "dev"),
            ("apiTestTaskAnalysis", "test"),
            ("apiMgrTaskAnalysis", "mgr"),
        ):
            analysis = data.get(key)
            if analysis is None:
                values[label] = None
                continue
            if not isinstance(analysis, dict):
                return self._inter_unavailable(raw, envelope)
            conclusion = analysis.get("conclusion")
            if conclusion is not None and not isinstance(conclusion, str):
                return self._inter_unavailable(raw, envelope)
            values[label] = conclusion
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
        data = envelope.data
        if not isinstance(data, dict):
            return self._shape_invalid(raw, envelope, SOURCE_PERMISSION)

        flags: dict[str, bool] = {}
        for key in ("basicEdit", "admin"):
            value = data.get(key)
            if value is None:
                flags[key] = False
            elif isinstance(value, bool):
                flags[key] = value
            else:
                return self._shape_invalid(raw, envelope, SOURCE_PERMISSION)
        if flags["basicEdit"] or flags["admin"]:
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
        if raw.transport_error == "connect":
            # 含熔断打开（请求未发出）：不是"结果未知"，不得建 `.uncertain` 标记。
            return WriteResult(False, Reason.HTTP_ERROR.value, status, None, "", False)
        if raw.transport_error in {"timeout", "other"} or status is None:
            return WriteResult(False, Reason.WRITE_TIMEOUT.value, status, None, "", True)

        if status == 200:
            if raw.parse_error:
                return WriteResult(False, Reason.HTTP_ERROR.value, status, None, "", True)
            envelope = _envelope(raw.body_json)
            if envelope.code is None:
                return WriteResult(
                    False, Reason.HTTP_ERROR.value, status, None, envelope.message, True
                )
            if envelope.ok:
                return WriteResult(True, Reason.NONE.value, status, envelope.code, "", False)
            return WriteResult(
                False, Reason.WRITE_REJECTED.value, status, envelope.code, envelope.message, False
            )
        if 200 <= status < 300 or 300 <= status < 400:
            return WriteResult(False, Reason.HTTP_ERROR.value, status, None, "", True)
        if status == 401:
            return WriteResult(False, Reason.WRITE_AUTH_FAILED.value, status, None, "", False)
        if status == 403:
            return WriteResult(False, Reason.PERMISSION_DENIED.value, status, None, "", False)
        if status == 404:
            return WriteResult(False, Reason.TASK_NOT_FOUND.value, status, None, "", False)
        if status >= 500:
            return WriteResult(False, Reason.HTTP_ERROR.value, status, None, "", False)
        if 400 <= status < 500:
            return WriteResult(False, Reason.WRITE_REJECTED.value, status, None, "", False)
        return WriteResult(False, Reason.HTTP_ERROR.value, status, None, "", True)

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
