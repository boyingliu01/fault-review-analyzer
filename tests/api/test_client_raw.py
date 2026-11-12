"""`request_raw` 的传输面：非 JSON/空体/超限、分级、重试与不跟随重定向（FC-04/06）。"""

from __future__ import annotations

import json

import httpx
import pytest

from src.api.client import MAX_RAW_BODY_BYTES, APIClient, RawResponse
from src.utils.circuit_breaker import CircuitBreaker


def _client(handler, *, retry: int = 3) -> APIClient:
    client = APIClient("https://devcloud.example", token="token-abc", retry=retry)
    client._client = httpx.AsyncClient(
        base_url="https://devcloud.example",
        transport=httpx.MockTransport(handler),
        trust_env=False,
    )
    return client


async def _no_sleep(*args, **kwargs) -> None:
    return None


@pytest.fixture(autouse=True)
def _patch_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(APIClient, "_sleep_before_retry", staticmethod(_no_sleep))


class TestBodyParsing:
    async def test_json_object(self) -> None:
        client = _client(lambda _request: httpx.Response(200, json={"code": "0", "data": {}}))
        try:
            response = await client.request_raw("POST", "/x", json_body={}, allow_retry=True)
        finally:
            await client.close()
        assert response == RawResponse(200, {"code": "0", "data": {}}, False, None)

    def test_body_json_is_not_in_repr(self) -> None:
        # 原始响应体含三份结论原文：调试日志打 repr 不得带出（同 ReadResult.payload）。
        response = RawResponse(200, {"apiDevTaskAnalysis": "机密结论正文"}, False, None)
        assert "机密结论正文" not in repr(response)

    @pytest.mark.parametrize(
        "content",
        [
            b"",
            b"<html>502</html>",
            b"not json",
            b"null",
            b'{"a": 1',
            b"\xff\xfe\x00",
            b"[]",
            b'"text"',
            b"1",
            b"true",
        ],
    )
    async def test_unusable_body_sets_parse_error(self, content: bytes) -> None:
        client = _client(lambda _request: httpx.Response(200, content=content))
        try:
            response = await client.request_raw("POST", "/x", allow_retry=False)
        finally:
            await client.close()
        assert response.status_code == 200
        assert response.body_json is None
        assert response.parse_error is True
        assert response.transport_error is None

    async def test_body_larger_than_limit_is_not_parsed(self) -> None:
        blob = json.dumps({"x": "a" * (MAX_RAW_BODY_BYTES + 1024)}).encode("utf-8")
        client = _client(lambda _request: httpx.Response(200, content=blob))
        try:
            response = await client.request_raw("POST", "/x", allow_retry=False)
        finally:
            await client.close()
        assert response.status_code == 200
        assert response.body_json is None
        assert response.parse_error is True

    async def test_deeply_nested_body_sets_parse_error(self) -> None:
        # json.loads 对深嵌套可抛 RecursionError（非 ValueError）——不得越过 parse_error 契约外抛。
        blob = b"[" * 40000 + b"]" * 40000
        client = _client(lambda _request: httpx.Response(200, content=blob))
        try:
            response = await client.request_raw("POST", "/x", allow_retry=False)
        finally:
            await client.close()
        assert response.parse_error is True
        assert response.body_json is None


class TestRetry:
    async def test_read_retries_timeout(self) -> None:
        calls: list[int] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(1)
            raise httpx.ReadTimeout("slow", request=request)

        client = _client(handler, retry=3)
        try:
            response = await client.request_raw("GET", "/x", allow_retry=True)
        finally:
            await client.close()
        assert len(calls) == 3
        assert response == RawResponse(None, None, True, "timeout")

    async def test_write_does_not_retry_timeout(self) -> None:
        calls: list[int] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(1)
            raise httpx.ReadTimeout("slow", request=request)

        client = _client(handler, retry=3)
        try:
            response = await client.request_raw("POST", "/x", json_body={}, allow_retry=False)
        finally:
            await client.close()
        assert len(calls) == 1
        assert response.transport_error == "timeout"

    async def test_write_never_retries_even_if_caller_allows(self) -> None:
        # AC-8：非幂等方法在方法内部强制单次，调用方误传 allow_retry=True 也不重发。
        calls: list[int] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(1)
            return httpx.Response(500, json={"code": "500"})

        client = _client(handler, retry=3)
        try:
            response = await client.request_raw("POST", "/x", json_body={}, allow_retry=True)
        finally:
            await client.close()
        assert len(calls) == 1
        assert response.status_code == 500

    async def test_zero_retry_still_sends_once(self) -> None:
        # retry=0 不能退化成"一次都没发却报 other"（那会被误判为结果未知）。
        calls: list[int] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(1)
            return httpx.Response(200, json={"code": "0"})

        client = _client(handler, retry=0)
        try:
            response = await client.request_raw("GET", "/x", allow_retry=True)
        finally:
            await client.close()
        assert len(calls) == 1
        assert response.status_code == 200

    async def test_read_retries_5xx_then_succeeds(self) -> None:
        statuses = [503, 502, 200]

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(statuses.pop(0), json={"code": "0"})

        client = _client(handler, retry=3)
        try:
            response = await client.request_raw("GET", "/x", allow_retry=True)
        finally:
            await client.close()
        assert response.status_code == 200
        assert response.transport_error is None

    async def test_4xx_is_not_retried(self) -> None:
        calls: list[int] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(1)
            return httpx.Response(429)

        client = _client(handler, retry=3)
        try:
            response = await client.request_raw("GET", "/x", allow_retry=True)
        finally:
            await client.close()
        assert len(calls) == 1
        assert response.status_code == 429


class TestTransportErrors:
    @pytest.mark.parametrize(
        ("exception", "expected"),
        [
            (httpx.ConnectError("no route"), "connect"),
            (httpx.ConnectTimeout("connect slow"), "connect"),
            (httpx.ReadTimeout("read slow"), "timeout"),
            (httpx.WriteTimeout("write slow"), "timeout"),
            (httpx.ReadError("reset"), "other"),
            (httpx.RemoteProtocolError("bad protocol"), "other"),
        ],
    )
    async def test_classification(self, exception: Exception, expected: str) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise exception

        client = _client(handler)
        try:
            response = await client.request_raw("POST", "/x", allow_retry=False)
        finally:
            await client.close()
        assert response.status_code is None
        assert response.transport_error == expected


class TestRedirects:
    @pytest.mark.parametrize("status", [301, 302, 307, 308])
    async def test_write_does_not_follow_redirect(self, status: int) -> None:
        calls: list[int] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(1)
            return httpx.Response(status, headers={"Location": "https://elsewhere.example/x"})

        client = _client(handler)
        try:
            response = await client.request_raw(
                "POST", "/x", json_body={}, allow_retry=False, follow_redirects=False
            )
        finally:
            await client.close()
        assert response.status_code == status
        assert len(calls) == 1


class TestPreparation:
    async def test_prepare_request_runs_before_sending(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        called: list[int] = []

        async def _record(_self: APIClient) -> None:
            called.append(1)

        monkeypatch.setattr(APIClient, "_prepare_request", _record)
        client = _client(lambda _request: httpx.Response(200, json={"code": "0"}))
        try:
            await client.request_raw("GET", "/x", allow_retry=True)
        finally:
            await client.close()
        assert called == [1]

    async def test_open_circuit_sends_nothing(self) -> None:
        calls: list[int] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(1)
            return httpx.Response(200, json={"code": "0"})

        client = APIClient(
            "https://devcloud.example",
            token="token-abc",
            retry=3,
            circuit_breaker=CircuitBreaker("test", failure_threshold=1),
        )
        client._client = httpx.AsyncClient(
            base_url="https://devcloud.example",
            transport=httpx.MockTransport(handler),
            trust_env=False,
        )
        client.circuit_breaker.record_failure(RuntimeError("boom"))
        try:
            response = await client.request_raw("POST", "/x", json_body={}, allow_retry=False)
        finally:
            await client.close()
        assert response == RawResponse(None, None, True, "connect")
        assert calls == []
