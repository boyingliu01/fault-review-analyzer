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

# 真实研发云 `work-item/{taskNo}/detail` 的成功信封（2026-10-03 实测，3 个真实单号复现）：
# code="9999" + msg="Operation success!" + data 有真实数据。
# 曾因成功码集合里没有 "9999" 而把**真实成功**误判成业务失败（e2e 必现）。
REAL_SUCCESS_ENVELOPE: dict[str, Any] = {
    "code": "9999",
    "msg": "Operation success!",
    "message": "Operation success!",
    "finalMessage": "Operation success!",
    "data": {"apiTask": {"taskNo": "11748712", "taskId": 11748712, "taskTitle": "真实标题"}},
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

    async def test_real_devcloud_success_code_9999_is_treated_as_success(
        self, client: APIClient
    ) -> None:
        """真实研发云成功码 `9999` 必须放行（2026-10-03 实测，非合成）。

        曾因成功码集合里只有 "0"/"200"/"0000"/"00000" 而把 code="9999" + msg="Operation success!"
        的**真实成功**误判成业务失败，e2e 真端点必现（2 failed / 50 passed）。
        """
        with patch("httpx.AsyncClient.request", return_value=_response(REAL_SUCCESS_ENVELOPE)):
            async with client:
                result = await client._request("POST", "/work-item/11748712/detail", json={})

        assert result["data"]["apiTask"]["taskNo"] == "11748712"
        assert result["data"]["apiTask"]["taskId"] == 11748712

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


class TestFailureCodeBeatsPresenceOfData:
    """非成功 code + **有 data** 不能算成功（Delphi code-walkthrough A1/F1/F2）。

    背景：原实现按"`data` 存在即放行"处理 code 非成功码的信封，于是
    `{"code": "ZCM-AGILE-TASK-00002", "msg": "单号不存在", "data": {"fallback": true}}`
    以及 `data=0` / `False` / `"error details"` / `[]` / `{}` **全部被当成成功透传**，
    下游自己撞 `AttributeError` —— 正是本 sprint 要消灭的"失败与成功外观一致"。
    本文件 `test_dateless_success_envelope_still_returns` 的注释早已写明
    **失败信号是 code**，这两条是同一条判据的两个方向。

    两位专家（g-deepseek-v4-pro 与 g-qwen3.7-plus）在**互不可见**的 Round 1 各自提出，
    故按"锁面缺陷"补齐：只测 `data=None` 那种诚实形态是**测不到**这个缺陷的。
    """

    #: 同一条失败 code，逐一配上"真值但非结构化"的 data —— 旧实现全部静默放行。
    TRUTHY_DATA_VARIANTS: list[tuple[str, Any]] = [
        ("non-empty-dict", {"fallback": True}),
        ("zero", 0),
        ("false", False),
        ("non-empty-string", "error details"),
        ("float-zero", 0.0),
        ("empty-list", []),
        ("empty-dict", {}),
        ("non-empty-list", ["x"]),
    ]

    @pytest.mark.parametrize(("label", "data"), TRUTHY_DATA_VARIANTS, ids=lambda v: str(v))
    async def test_non_success_code_raises_regardless_of_data(
        self, client: APIClient, label: str, data: Any
    ) -> None:
        envelope = {"code": "ZCM-AGILE-TASK-00002", "msg": "单号不存在", "data": data}
        with patch("httpx.AsyncClient.request", return_value=_response(envelope)):
            async with client:
                with pytest.raises(APIError) as exc:
                    await client._request("POST", "/work-item/1/detail", json={})

        assert str(exc.value) == "单号不存在", f"data 形态={label} 时原文未被透出"

    async def test_non_success_code_with_dict_payload_is_not_treated_as_success(
        self, client: APIClient
    ) -> None:
        """`data={"fallback": true}` 是专家 A1 举的原始反例，单独锁一条。"""
        envelope = {
            "code": "ZCM-AGILE-TASK-00002",
            "msg": "单号[1]不存在，请检查输入",
            "data": {"fallback": True},
        }
        with patch("httpx.AsyncClient.request", return_value=_response(envelope)):
            async with client:
                with pytest.raises(NotFoundError):
                    await client.get_task(1)

    async def test_success_code_with_empty_data_still_returns(self, client: APIClient) -> None:
        """反方向：成功 code 下 `data` 为空是**合法**结果，不得被误杀。"""
        envelope = {"code": "0", "msg": "ok", "data": []}
        with patch("httpx.AsyncClient.request", return_value=_response(envelope)):
            async with client:
                result = await client._request("GET", "/some/empty/list")

        assert result == envelope


class TestEnvelopeShapeDoesNotRequireMessage:
    """信封判形**只看 code，不要求 msg**（Delphi 第二轮 architecture 实测）。

    原 `_looks_like_envelope` 还要求 `msg`/`message` 是非空字符串，于是
    `{"code": "500", "data": {...}}`（非成功码但**没带文案**）被判成"不是信封"
    而直接放行 —— 第一轮修好的 A1/F1/F2 从**侧门**又回来了。
    服务端少给一个文案字段，不该等于"这次调用成功了"。
    """

    #: 非成功 code 且**完全没有** msg/message —— 修复前全部静默放行。
    @pytest.mark.parametrize(
        ("label", "payload"),
        [
            ("dict-data", {"code": "500", "data": {"x": 1}}),
            ("null-data", {"code": "500", "data": None}),
            ("zero-data", {"code": "500", "data": 0}),
            ("no-data-key", {"code": "500"}),
            ("empty-msg", {"code": "500", "msg": "", "data": {"x": 1}}),
            ("zcm-code", {"code": "ZCM-AGILE-TASK-00002", "data": {"a": 1}}),
        ],
    )
    def test_message_less_failure_envelope_still_raises(self, label: str, payload: Any) -> None:
        with pytest.raises(APIError):
            APIClient._unwrap_envelope(dict(payload))

    def test_message_less_failure_uses_code_in_the_raised_text(self) -> None:
        """没有可读文案时，异常里至少要带上 code，便于定位（不能是空消息）。"""
        with pytest.raises(APIError) as exc:
            APIClient._unwrap_envelope({"code": "500"})

        assert "500" in str(exc.value)

    @pytest.mark.parametrize(
        ("label", "payload"),
        [
            ("success-code", {"code": "0", "data": {"a": 1}}),
            ("success-code-no-data", {"code": "0"}),
            ("no-code-at-all", {"data": {"a": 1}}),
            ("numeric-code", {"code": 0, "data": {"a": 1}}),
            ("blank-code", {"code": "   ", "data": {"a": 1}}),
        ],
    )
    def test_non_envelope_shapes_are_still_passed_through(self, label: str, payload: Any) -> None:
        """反方向：没有可用字符串 code 的响应仍按"不是信封"放行，不得误杀。"""
        assert APIClient._unwrap_envelope(dict(payload)) == payload


class TestFailureClassificationPrecision:
    """业务失败的语义分类不得被裸子串误命中（Delphi A2/F2）。

    原实现用 `keyword in haystack` 匹配 `auth`/`token`，于是
    `author name is invalid`、`token_count mismatch`、`tokenizer failed to init`
    全部被判成 `AuthenticationError` ⇒ 调用方会去**换令牌/重试**，而真正原因是别的。
    """

    @pytest.mark.parametrize(
        ("label", "code", "message"),
        [
            ("author-name", "BIZ-0001", "author name is invalid"),
            ("token-count", "BIZ-0004", "token_count mismatch in table"),
            ("tokenizer", "BIZ-0005", "tokenizer failed to init"),
            ("mathtext", "BIZ-0003", "mathtext parse error"),
            ("path-invalid", "BIZ-0002", "the path /foo/bar is invalid"),
        ],
    )
    def test_unrelated_failures_are_not_auth_errors(
        self, label: str, code: str, message: str
    ) -> None:
        envelope = {"code": code, "msg": message, "data": None}
        with pytest.raises(APIError) as exc:
            APIClient._unwrap_envelope(envelope)

        assert not isinstance(exc.value, AuthenticationError), f"{label} 被误判成认证失败"

    @pytest.mark.parametrize(
        ("label", "message"),
        [
            ("cjk-token-expired", "登录令牌已过期"),
            ("ascii-auth-failed", "authentication failed"),
            ("ascii-token-expired", "token expired"),
            ("ascii-unauthorized", "unauthorized"),
            ("ascii-credential", "credential missing"),
        ],
    )
    def test_genuine_auth_failures_are_still_auth_errors(self, label: str, message: str) -> None:
        """反方向：真认证失败必须仍归到 `AuthenticationError`（收紧不得收紧成漏判）。"""
        envelope = {"code": "ZCM-AGILE-USER-00001", "msg": message, "data": None}
        with pytest.raises(AuthenticationError):
            APIClient._unwrap_envelope(envelope)
