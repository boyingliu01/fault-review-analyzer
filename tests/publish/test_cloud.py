"""云端四动作：端点/报文、状态码与业务码分级、写不重试（AC-1/3/6/7/13/19）。"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import httpx
import pytest

from src.api.client import APIClient
from src.publish.cloud import PublishCloud
from src.publish.models import Reason
from src.utils.circuit_breaker import CircuitBreaker

if TYPE_CHECKING:
    from collections.abc import Callable

DEVSPACE = "/portal/ai-gateway/devspace"
CODE = "/portal/ai-gateway/devspace/rpc/v3"


def _cloud(
    handler: Callable[[httpx.Request], httpx.Response],
) -> tuple[PublishCloud, list[httpx.Request]]:
    calls: list[httpx.Request] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return handler(request)

    client = APIClient("https://devcloud.example", token="token-abc", retry=1)
    client._client = httpx.AsyncClient(
        base_url="https://devcloud.example",
        transport=httpx.MockTransport(_handler),
        trust_env=False,
    )
    return PublishCloud(client), calls


async def _no_sleep(*args, **kwargs) -> None:
    return None


@pytest.fixture(autouse=True)
def _patch_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(APIClient, "_sleep_before_retry", staticmethod(_no_sleep))


def _ok(data: Any = None, code: Any = "0") -> httpx.Response:
    return httpx.Response(200, json={"code": code, "data": data})


def _biz(code: str, msg: str = "boom") -> httpx.Response:
    return httpx.Response(200, json={"code": code, "msg": msg, "data": None})


# @test REQ-3
class TestDomestic:
    async def test_request_shape_and_success(self) -> None:
        cloud, calls = _cloud(
            lambda _r: _ok({"taskAnalysis": {"conclusion": "", "isConfirm": None}})
        )
        result = await cloud.read_domestic(456, "456", "dev")
        assert result.ok is True
        assert result.payload == {"conclusion": "", "isConfirm": None}
        assert len(calls) == 1
        assert calls[0].method == "POST"
        assert calls[0].url.path == f"{DEVSPACE}/adAnalysis/task-analysis"
        assert json.loads(calls[0].content) == {
            "taskId": 456,
            "taskNo": "456",
            "analysisRole": "dev",
        }

    async def test_null_task_analysis_means_empty(self) -> None:
        cloud, _ = _cloud(lambda _r: _ok({"taskAnalysis": None}))
        result = await cloud.read_domestic(456, "456", "dev")
        assert result.ok is True
        assert result.payload == {"conclusion": None, "isConfirm": None}

    @pytest.mark.parametrize(
        ("status", "reason"),
        [
            (401, Reason.TOKEN_INVALID),
            (403, Reason.PERMISSION_DENIED),
            (404, Reason.TASK_NOT_FOUND),
            (302, Reason.HTTP_ERROR),
            (429, Reason.HTTP_ERROR),
            (500, Reason.HTTP_ERROR),
            (204, Reason.HTTP_ERROR),
        ],
    )
    async def test_status_mapping(self, status: int, reason: Reason) -> None:
        cloud, calls = _cloud(lambda _r: httpx.Response(status))
        result = await cloud.read_domestic(456, "456", "dev")
        assert result.ok is False
        assert result.reason == reason.value
        assert result.http_status == status
        assert len(calls) == 1

    async def test_timeout_is_http_error(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("slow", request=request)

        cloud, _ = _cloud(handler)
        result = await cloud.read_domestic(456, "456", "dev")
        assert result.ok is False
        assert result.reason == Reason.HTTP_ERROR.value
        assert result.http_status is None

    @pytest.mark.parametrize(
        "response",
        [
            httpx.Response(200, content=b"<html>502</html>"),
            httpx.Response(200, json={"data": {"taskAnalysis": None}}),
            httpx.Response(200, json={"code": None, "data": {}}),
            httpx.Response(200, json={"code": True, "data": {}}),
            httpx.Response(200, json={"code": 12.5, "data": {}}),
        ],
    )
    async def test_unusable_envelope_is_http_error(self, response: httpx.Response) -> None:
        cloud, _ = _cloud(lambda _r: response)
        result = await cloud.read_domestic(456, "456", "dev")
        assert result.ok is False
        assert result.reason == Reason.HTTP_ERROR.value
        assert result.http_status == 200

    async def test_explicit_failure_code_keeps_message(self) -> None:
        cloud, _ = _cloud(lambda _r: _biz("ZCM-AGILE-TASK-00002", "单号不存在"))
        result = await cloud.read_domestic(456, "456", "dev")
        assert result.ok is False
        assert result.reason == Reason.HTTP_ERROR.value
        assert result.business_code == "ZCM-AGILE-TASK-00002"
        assert result.detail == "单号不存在"

    @pytest.mark.parametrize(
        "data",
        [
            None,
            [],
            "x",
            {"taskAnalysis": []},
            {"taskAnalysis": {"conclusion": 123}},
            {"taskAnalysis": {"isConfirm": True}},
        ],
    )
    async def test_shape_invalid(self, data: Any) -> None:
        cloud, _ = _cloud(lambda _r: _ok(data))
        result = await cloud.read_domestic(456, "456", "dev")
        assert result.ok is False
        assert result.reason == Reason.READ_SHAPE_INVALID.value

    @pytest.mark.parametrize("code", ["0", "200", "0000", "00000", "9999", 0, 200])
    async def test_success_code_variants(self, code: Any) -> None:
        cloud, _ = _cloud(lambda _r: _ok({"taskAnalysis": {"conclusion": "x"}}, code=code))
        result = await cloud.read_domestic(456, "456", "dev")
        assert result.ok is True


class TestInternational:
    async def test_request_shape_and_all_null(self) -> None:
        cloud, calls = _cloud(lambda _r: _ok({"taskNo": "456"}))
        result = await cloud.read_international("456")
        assert result.ok is True
        assert result.payload == {"dev": None, "test": None, "mgr": None}
        assert calls[0].method == "POST"
        assert calls[0].url.path == f"{CODE}/456/inter-analysis"

    async def test_collects_conclusions(self) -> None:
        cloud, _ = _cloud(
            lambda _r: _ok(
                {
                    "apiDevTaskAnalysis": {"conclusion": "a"},
                    "apiTestTaskAnalysis": {"conclusion": ""},
                    "apiMgrTaskAnalysis": None,
                }
            )
        )
        result = await cloud.read_international("456")
        assert result.payload == {"dev": "a", "test": "", "mgr": None}

    @pytest.mark.parametrize(
        "response",
        [
            httpx.Response(401),
            httpx.Response(500),
            httpx.Response(302),
            httpx.Response(200, content=b"not json"),
            httpx.Response(200, json={"code": "X", "msg": "boom"}),
            httpx.Response(200, json={"code": "0", "data": []}),
            httpx.Response(200, json={"code": "0", "data": {"apiDevTaskAnalysis": []}}),
            httpx.Response(
                200, json={"code": "0", "data": {"apiDevTaskAnalysis": {"conclusion": 1}}}
            ),
        ],
    )
    async def test_any_failure_is_inter_unavailable(self, response: httpx.Response) -> None:
        cloud, _ = _cloud(lambda _r: response)
        result = await cloud.read_international("456")
        assert result.ok is False
        assert result.reason == Reason.INTER_UNAVAILABLE.value
        assert result.source == "inter-analysis"

    async def test_timeout_is_inter_unavailable(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("no route", request=request)

        cloud, _ = _cloud(handler)
        result = await cloud.read_international("456")
        assert result.ok is False
        assert result.reason == Reason.INTER_UNAVAILABLE.value


class TestPermission:
    async def test_request_shape(self) -> None:
        cloud, calls = _cloud(lambda _r: _ok({"basicEdit": True, "admin": False}))
        result = await cloud.check_permission(456)
        assert result.ok is True
        assert result.payload == {"basicEdit": True, "admin": False}
        assert calls[0].method == "GET"
        assert calls[0].url.path == f"{DEVSPACE}/task/456/task-analysis-priv"

    @pytest.mark.parametrize(
        "data", [{"basicEdit": True, "admin": True}, {"basicEdit": False, "admin": True}]
    )
    async def test_any_true_allows(self, data: dict[str, Any]) -> None:
        cloud, _ = _cloud(lambda _r: _ok(data))
        assert (await cloud.check_permission(456)).ok is True

    async def test_all_false_is_permission_denied(self) -> None:
        cloud, _ = _cloud(lambda _r: _ok({"basicEdit": False, "admin": False}))
        result = await cloud.check_permission(456)
        assert result.ok is False
        assert result.reason == Reason.PERMISSION_DENIED.value

    async def test_null_fields_count_as_false(self) -> None:
        cloud, _ = _cloud(lambda _r: _ok({"basicEdit": None}))
        result = await cloud.check_permission(456)
        assert result.ok is False
        assert result.reason == Reason.PERMISSION_DENIED.value

    @pytest.mark.parametrize(
        "data",
        [None, [], {"basicEdit": "true"}, {"admin": 1}],
    )
    async def test_shape_invalid(self, data: Any) -> None:
        cloud, _ = _cloud(lambda _r: _ok(data))
        result = await cloud.check_permission(456)
        assert result.ok is False
        assert result.reason == Reason.READ_SHAPE_INVALID.value

    async def test_business_failure_is_http_error(self) -> None:
        cloud, _ = _cloud(lambda _r: _biz("SOME-CODE"))
        result = await cloud.check_permission(456)
        assert result.reason == Reason.HTTP_ERROR.value
        assert result.business_code == "SOME-CODE"


class TestWrite:
    async def test_write_shape_and_success(self) -> None:
        cloud, calls = _cloud(lambda _r: _ok(None))
        result = await cloud.write_conclusion(task_id=456, user_id=7, conclusion="正文")
        assert result.ok is True
        assert result.reason == Reason.NONE.value
        request = calls[0]
        assert request.method == "POST"
        assert request.url.path == f"{DEVSPACE}/adAnalysis/created/task-analysis"
        assert request.url.params["userId"] == "7"
        assert json.loads(request.content) == {
            "taskId": 456,
            "analysisRole": "dev",
            "conclusion": "正文",
        }

    async def test_redirect_is_observed_and_blocked(self) -> None:
        cloud, calls = _cloud(
            lambda _r: httpx.Response(302, headers={"Location": "https://elsewhere.example/"})
        )
        result = await cloud.write_conclusion(task_id=456, user_id=7, conclusion="正文")
        assert result.ok is False
        assert result.reason == Reason.HTTP_ERROR.value
        assert result.http_status == 302
        assert result.create_marker is True
        assert len(calls) == 1

    @pytest.mark.parametrize("status", [201, 204])
    async def test_other_2xx_is_unknown_result(self, status: int) -> None:
        cloud, _ = _cloud(lambda _r: httpx.Response(status))
        result = await cloud.write_conclusion(task_id=456, user_id=7, conclusion="正文")
        assert result.reason == Reason.HTTP_ERROR.value
        assert result.create_marker is True

    async def test_timeout_is_write_timeout_with_marker(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("slow", request=request)

        cloud, calls = _cloud(handler)
        result = await cloud.write_conclusion(task_id=456, user_id=7, conclusion="正文")
        assert result.reason == Reason.WRITE_TIMEOUT.value
        assert result.create_marker is True
        assert len(calls) == 1

    async def test_other_transport_error_is_write_timeout(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadError("reset", request=request)

        cloud, _ = _cloud(handler)
        result = await cloud.write_conclusion(task_id=456, user_id=7, conclusion="正文")
        assert result.reason == Reason.WRITE_TIMEOUT.value
        assert result.create_marker is True

    async def test_connect_error_is_http_error_without_marker(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("no route", request=request)

        cloud, _ = _cloud(handler)
        result = await cloud.write_conclusion(task_id=456, user_id=7, conclusion="正文")
        assert result.reason == Reason.HTTP_ERROR.value
        assert result.create_marker is False

    async def test_open_circuit_is_not_unknown_result(self) -> None:
        calls: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            return _ok()

        client = APIClient(
            "https://devcloud.example",
            token="token-abc",
            retry=1,
            circuit_breaker=CircuitBreaker("test", failure_threshold=1),
        )
        client._client = httpx.AsyncClient(
            base_url="https://devcloud.example",
            transport=httpx.MockTransport(handler),
            trust_env=False,
        )
        client.circuit_breaker.record_failure(RuntimeError("boom"))
        result = await PublishCloud(client).write_conclusion(
            task_id=456, user_id=7, conclusion="正文"
        )
        assert result.reason == Reason.HTTP_ERROR.value
        assert result.create_marker is False
        assert calls == []

    @pytest.mark.parametrize(
        ("status", "reason", "marker"),
        [
            (401, Reason.WRITE_AUTH_FAILED, False),
            (403, Reason.PERMISSION_DENIED, False),
            (404, Reason.TASK_NOT_FOUND, False),
            (500, Reason.HTTP_ERROR, False),
            (400, Reason.WRITE_REJECTED, False),
            (429, Reason.WRITE_REJECTED, False),
        ],
    )
    async def test_status_mapping(self, status: int, reason: Reason, marker: bool) -> None:
        cloud, calls = _cloud(lambda _r: httpx.Response(status))
        result = await cloud.write_conclusion(task_id=456, user_id=7, conclusion="正文")
        assert result.reason == reason.value
        assert result.create_marker is marker
        assert len(calls) == 1

    @pytest.mark.parametrize(
        "response",
        [
            httpx.Response(200, content=b""),
            httpx.Response(200, content=b"not json"),
            httpx.Response(200, json={"data": None}),
            httpx.Response(200, json={"code": None}),
            httpx.Response(200, json={"code": 1.5}),
        ],
    )
    async def test_200_without_success_code_is_unknown(self, response: httpx.Response) -> None:
        cloud, _ = _cloud(lambda _r: response)
        result = await cloud.write_conclusion(task_id=456, user_id=7, conclusion="正文")
        assert result.reason == Reason.HTTP_ERROR.value
        assert result.create_marker is True
        assert result.business_code is None
        assert result.http_status == 200

    async def test_200_explicit_failure_is_rejected(self) -> None:
        cloud, _ = _cloud(lambda _r: _biz("ZCM-AGILE-TASK-00002", "不允许"))
        result = await cloud.write_conclusion(task_id=456, user_id=7, conclusion="正文")
        assert result.ok is False
        assert result.reason == Reason.WRITE_REJECTED.value
        assert result.business_code == "ZCM-AGILE-TASK-00002"
        assert result.detail == "不允许"
        assert result.create_marker is False


class TestVerifyToken:
    async def test_usable(self) -> None:
        cloud, _ = _cloud(lambda _r: httpx.Response(200, json={}))
        check = await cloud.verify_token()
        assert check.ok is True
        assert check.reason == Reason.NONE.value

    @pytest.mark.parametrize("status", [403, 404, 302])
    async def test_non_401_http_is_usable(self, status: int) -> None:
        cloud, _ = _cloud(lambda _r: httpx.Response(status))
        assert (await cloud.verify_token()).ok is True

    async def test_401_is_token_invalid(self) -> None:
        cloud, _ = _cloud(lambda _r: httpx.Response(401))
        check = await cloud.verify_token()
        assert check.ok is False
        assert check.reason == Reason.TOKEN_INVALID.value
        assert check.network is False

    async def test_500_is_http_error(self) -> None:
        cloud, _ = _cloud(lambda _r: httpx.Response(500))
        check = await cloud.verify_token()
        assert check.reason == Reason.HTTP_ERROR.value

    @pytest.mark.parametrize("exception", [httpx.ConnectError("x"), httpx.ReadTimeout("x")])
    async def test_connection_uses_network_wording(self, exception: Exception) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise exception

        cloud, _ = _cloud(handler)
        check = await cloud.verify_token()
        assert check.ok is False
        assert check.reason == Reason.TOKEN_INVALID.value
        assert check.network is True
