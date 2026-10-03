"""#50 业务失败信封（HTTP 200 + data:null）必须被识别，而不是掩蔽成内部错误。

实测信封（2026-09-20，真实研发云）：

    envelope keys: ['code', 'data', 'finalMessage', 'message', 'msg']
    code = 'ZCM-AGILE-TASK-00002'
    msg  = '单号[1]不存在，请检查输入'
    data is None: True                          # HTTP 状态码是 200

三处判据，缺一不可：

1. `_request` 在返回前做信封判定 —— 业务失败走 200，所以按 HTTP 状态码分类的
   `AuthenticationError` / `NotFoundError` 在这条主路径上永远不会触发；
2. 异常消息用服务器 `msg` 原文（可外泄的用户可读信息，不属 #9 要掩蔽的"意外异常细节"）；
3. `_parse_task` 补形状容错 —— 只把 `data.get("data", {}).get("apiTask", data)` 改成
   None 安全，会把 AttributeError 换成一份 `task_id=0 / title=""` 的空 TaskInfo
   继续流进缓存与产物，**比崩溃更坏**。所以那种"顺手一行修好"必须被判红。
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import httpx
import pytest

from src.api.client import APIClient
from src.api.exceptions import APIError, AuthenticationError, NotFoundError
from src.api.models import TaskInfo

# 实测原文（#50 取证段），不要在测试里改写措辞——判据就是"服务器说了什么就透出什么"
TASK_NOT_FOUND_ENVELOPE: dict[str, Any] = {
    "code": "ZCM-AGILE-TASK-00002",
    "data": None,
    "finalMessage": None,
    "message": None,
    "msg": "单号[1]不存在，请检查输入",
}

# 令牌失效走的是同一形态（HTTP 200 + 业务码），仅 code/msg 不同：#50 明确要求
# 至少区分"单号不存在"与"认证失效"两类。
TOKEN_INVALID_ENVELOPE: dict[str, Any] = {
    "code": "ZCM-AGILE-USER-00001",
    "data": None,
    "msg": "登录信息已失效，请重新登录",
}

SUCCESS_ENVELOPE: dict[str, Any] = {
    "code": "0",
    "data": {"apiTask": {"taskId": 900001, "taskTitle": "合成标题"}},
}


def _response(payload: Any, status_code: int = 200) -> MagicMock:
    return MagicMock(status_code=status_code, json=lambda: payload)


@pytest.fixture
def client() -> APIClient:
    return APIClient(base_url="http://test", api_key="key", timeout=5, retry=1)


class TestEnvelopeIsRejectedAtRequestBoundary:
    """AC①：`_request` 返回前判定信封（HTTP 200 分支）。"""

    async def test_task_not_found_raises_not_found_error(self, client: APIClient) -> None:
        with patch("httpx.AsyncClient.request", return_value=_response(TASK_NOT_FOUND_ENVELOPE)):
            async with client:
                with pytest.raises(NotFoundError) as exc:
                    await client._request("POST", "/work-item/1/detail", json={})

        assert str(exc.value) == "单号[1]不存在，请检查输入", "异常消息须用服务器 msg 原文"

    async def test_token_invalid_raises_authentication_error(self, client: APIClient) -> None:
        """与"单号不存在"必须分得开：否则调用方无法决定"改单号"还是"换令牌"。"""
        with patch("httpx.AsyncClient.request", return_value=_response(TOKEN_INVALID_ENVELOPE)):
            async with client:
                with pytest.raises(AuthenticationError) as exc:
                    await client._request("POST", "/work-item/1/detail", json={})

        assert str(exc.value) == "登录信息已失效，请重新登录"

    async def test_unclassified_business_failure_is_not_silently_successful(
        self, client: APIClient
    ) -> None:
        """未登记的失败码也得抛（这条是"别只认两个已知码"的兜底）。"""
        envelope = {"code": "ZCM-AGILE-TASK-00099", "data": None, "msg": "服务端拒绝"}
        with patch("httpx.AsyncClient.request", return_value=_response(envelope)):
            async with client:
                with pytest.raises(APIError) as exc:
                    await client._request("POST", "/work-item/1/detail", json={})

        assert not isinstance(exc.value, (NotFoundError, AuthenticationError))
        assert "服务端拒绝" in str(exc.value)

    async def test_dateless_success_envelope_still_returns(self, client: APIClient) -> None:
        """`data` 缺失/null 本身不是失败信号（空列表接口就长这样），失败信号是 code。"""
        envelope = {"code": "0", "msg": "success"}
        with patch("httpx.AsyncClient.request", return_value=_response(envelope)):
            async with client:
                result = await client._request("GET", "/some/empty/list")

        assert result == envelope

    async def test_success_envelope_with_data_is_untouched(self, client: APIClient) -> None:
        with patch("httpx.AsyncClient.request", return_value=_response(SUCCESS_ENVELOPE)):
            async with client:
                result = await client._request("POST", "/work-item/900001/detail", json={})

        assert result["data"]["apiTask"]["taskId"] == 900001

    async def test_non_dict_json_is_not_flattened_into_empty_dict(self, client: APIClient) -> None:
        """`return result if isinstance(result, dict) else {}` 会静默产出空 TaskInfo。

        数组/标量 JSON 是不认识的信封形态，必须报错而不是折成 `{}` —— 后者不报错、
        产出一份 `task_id=0 / title=""` 的空产物，比崩溃更难发现。
        """
        with patch("httpx.AsyncClient.request", return_value=_response([1, 2, 3])):
            async with client:
                with pytest.raises(APIError):
                    await client._request("POST", "/work-item/1/detail", json={})


class TestEnvelopeIsRejectedViaPublicApi:
    """失败必须走到调用方手上（`get_task` / `get_full_task`）。"""

    async def test_get_task_raises_instead_of_empty_taskinfo(self, client: APIClient) -> None:
        with patch("httpx.AsyncClient.request", return_value=_response(TASK_NOT_FOUND_ENVELOPE)):
            async with client:
                with pytest.raises(NotFoundError):
                    await client.get_task(1)

    async def test_get_full_task_raises_instead_of_empty_taskinfo(self, client: APIClient) -> None:
        with patch("httpx.AsyncClient.request", return_value=_response(TASK_NOT_FOUND_ENVELOPE)):
            async with client:
                with pytest.raises(NotFoundError):
                    await client.get_full_task(1)


class TestHttp401BranchStillWorks:
    """AC④ 分支一：401 状态码（无信封可读）。"""

    async def test_401_raises_authentication_error(self, client: APIClient) -> None:
        with patch(
            "httpx.AsyncClient.request",
            return_value=_response({"msg": "unauthorized"}, status_code=401),
        ):
            async with client:
                with pytest.raises(AuthenticationError):
                    await client._request("POST", "/work-item/1/detail", json={})

    async def test_401_does_not_trip_circuit_breaker(self, client: APIClient) -> None:
        with patch("httpx.AsyncClient.request", return_value=_response({}, status_code=401)):
            async with client:
                with pytest.raises(AuthenticationError):
                    await client._request("POST", "/work-item/1/detail", json={})

        assert client.circuit_breaker._failure_count == 0

    async def test_connection_error_classification_unchanged(self, client: APIClient) -> None:
        with patch("httpx.AsyncClient.request", side_effect=httpx.ConnectError("boom")):
            async with client:
                with pytest.raises(APIError):
                    await client._request("POST", "/work-item/1/detail", json={})


class TestParseTaskShapeTolerance:
    """AC②：`_parse_task` 形状容错（信封判定之外的最后一层）。"""

    @staticmethod
    def _client() -> APIClient:
        return APIClient(base_url="http://test", api_key="key")

    def test_data_null_does_not_explode(self) -> None:
        """`{"data": None}` 下 `.get("data", {})` 返回 None、默认值不生效。"""
        task = self._client()._parse_task({"code": "X", "data": None, "msg": "m"})
        assert isinstance(task, TaskInfo)

    def test_none_payload_does_not_explode(self) -> None:
        task = self._client()._parse_task(None)  # type: ignore[arg-type]
        assert isinstance(task, TaskInfo)

    def test_api_task_null_falls_back_to_data_layer(self) -> None:
        """`apiTask` 为 null 时回落到 `data` 层（逐层归一，不是"整份信封当任务"）。

        HEAD 语义实测（`git show 5d6a919:src/api/client.py` 独立加载后逐形态跑）：
        `{"data": {"taskId": 999}}` → `taskId=999`；顶层扁平 `{"taskId": 777}` → `777`；
        而 `{"data": {"apiTask": None, "taskId": 12345}}` 在 HEAD 上是 **AttributeError**。
        修复后按 `apiTask` → `data` 逐层回落，与"`data` 里有就取 `data`"的既有行为一致；
        信封顶层的 `taskId`（例中的 12345）**有意不取**——它是单号回显，
        取它会把"响应没带任务体"伪装成"任务解析成功"。
        """
        task = self._client()._parse_task({"data": {"apiTask": None, "taskId": 999}})
        assert task.task_id == 999

    def test_api_task_null_without_sibling_fields_yields_no_task_id(self) -> None:
        """`data` 层也没有任务字段时 `task_id` 保持 0（空形状，不得伪造）。"""
        task = self._client()._parse_task({"code": "0", "data": {"apiTask": None}})
        assert task.task_id == 0

    def test_top_level_flat_payload_still_parses(self) -> None:
        """`data` 为 null 而顶层就是任务体（HEAD 上 `{"data": null}` 只能靠顶层）的形态。"""
        task = self._client()._parse_task({"data": None, "taskId": 888, "taskTitle": "T"})
        assert task.task_id == 888

    def test_non_dict_payload_does_not_explode(self) -> None:
        task = self._client()._parse_task("not a dict")  # type: ignore[arg-type]
        assert isinstance(task, TaskInfo)
