"""get_task_sql 四态单测（REQ-1/AC-1，#51）。

传输层经 httpx.MockTransport 注入（仓库先例 tests/api/test_job_notifier.py:76，
不引 respx）：构造 APIClient 后直接替换 `client._client`——**不能**走
`async with client:`，那会用新建的 AsyncClient 覆盖注入的 transport。
"""

from collections.abc import Callable
from datetime import datetime
from typing import Any

import httpx
import pytest

from src.api.client import APIClient
from src.api.exceptions import APIConnectionError, NotFoundError

TASK_NO = "11844486"

SUCCESS_ENVELOPE: dict[str, Any] = {
    "code": "9999",
    "msg": "Operation success!",
    "data": [
        {
            "sqlContent": "ALTER TABLE t_user ADD COLUMN age INT;",
            "dbType": "MySQL",
            "scripTypeName": "DDL",
            "isRed": "Y",
            "isRollBack": "N",
            "comments": "加年龄字段",
            "updateDate": "2026-10-12 10:00:00",
        },
        # 第二条只给部分字段：缺省字段走默认值
        {
            "sqlContent": "DROP INDEX idx_tmp ON t_user;",
            "isRollBack": "Y",
        },
    ],
}


def _json_response(payload: Any, status_code: int = 200) -> httpx.Response:
    return httpx.Response(status_code, json=payload, request=httpx.Request("GET", "http://test/"))


def _make_client(
    handler: Callable[[httpx.Request], httpx.Response],
) -> tuple[APIClient, list[httpx.Request]]:
    """构造注入 MockTransport 的 APIClient，并记录全部请求。"""
    calls: list[httpx.Request] = []

    def recording(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return handler(request)

    client = APIClient(base_url="http://test", api_key="key", timeout=5, retry=1)
    client._client = httpx.AsyncClient(
        transport=httpx.MockTransport(recording), base_url="http://test"
    )  # noqa: SLF001 - 测试注入传输层的既有手段
    client._owns_client = True
    return client, calls


class TestGetTaskSql:
    # @test REQ-51-1 数据库模型变更证据（#51）
    # @covers AC-51-1-1
    async def test_success_maps_fields_and_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("DEVCLOUD_OPERATE_USER_CODE", raising=False)
        client, calls = _make_client(lambda _: _json_response(SUCCESS_ENVELOPE))
        try:
            scripts = await client.get_task_sql(TASK_NO)
        finally:
            await client.close()

        assert len(scripts) == 2
        first = scripts[0]
        assert first.sql_content == "ALTER TABLE t_user ADD COLUMN age INT;"
        assert first.db_type == "MySQL"
        assert first.script_type_name == "DDL"
        assert first.is_red == "Y"
        assert first.is_rollback == "N"
        assert first.comments == "加年龄字段"
        assert first.update_date == datetime(2026, 10, 12, 10, 0, 0)
        second = scripts[1]
        assert second.sql_content == "DROP INDEX idx_tmp ON t_user;"
        assert second.db_type == ""
        assert second.script_type_name == ""
        assert second.is_red == "N"
        assert second.is_rollback == "Y"
        assert second.comments == ""
        assert second.update_date is None

        # 端点 = code_api_prefix + /task/{taskNo}/sql，GET
        request = calls[0]
        assert request.method == "GET"
        assert request.url.path == ("/portal/ai-gateway/devspace/rpc/v3/task/11844486/sql")

    @pytest.mark.parametrize(
        "data", [None, [], "unexpected-shape"], ids=["null_data", "empty_list", "non_list"]
    )
    async def test_empty_data_returns_empty_list(
        self, data: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("DEVCLOUD_OPERATE_USER_CODE", raising=False)
        envelope = {"code": "9999", "msg": "Operation success!", "data": data}
        client, _ = _make_client(lambda _: _json_response(envelope))
        try:
            assert await client.get_task_sql(TASK_NO) == []
        finally:
            await client.close()

    async def test_timeout_raises_connection_error(self) -> None:
        def handler(_: httpx.Request) -> httpx.Response:
            raise httpx.ConnectTimeout("timed out", request=httpx.Request("GET", "http://test/"))

        client, _ = _make_client(handler)
        try:
            with pytest.raises(APIConnectionError):
                await client.get_task_sql(TASK_NO)
        finally:
            await client.close()

    async def test_404_raises_not_found(self) -> None:
        client, _ = _make_client(
            lambda _: httpx.Response(404, request=httpx.Request("GET", "http://test/"))
        )
        try:
            with pytest.raises(NotFoundError):
                await client.get_task_sql(TASK_NO)
        finally:
            await client.close()


class TestOperateUserCodeHeader:
    async def test_env_set_injects_header(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("DEVCLOUD_OPERATE_USER_CODE", "10086")
        client, calls = _make_client(lambda _: _json_response(SUCCESS_ENVELOPE))
        try:
            await client.get_task_sql(TASK_NO)
        finally:
            await client.close()

        assert calls[0].headers.get("X-Operate-User-Code") == "10086"

    async def test_env_unset_no_header(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("DEVCLOUD_OPERATE_USER_CODE", raising=False)
        client, calls = _make_client(lambda _: _json_response(SUCCESS_ENVELOPE))
        try:
            await client.get_task_sql(TASK_NO)
        finally:
            await client.close()

        assert calls[0].headers.get("X-Operate-User-Code") is None

    async def test_env_blank_no_header(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("DEVCLOUD_OPERATE_USER_CODE", "   ")
        client, calls = _make_client(lambda _: _json_response(SUCCESS_ENVELOPE))
        try:
            await client.get_task_sql(TASK_NO)
        finally:
            await client.close()

        assert calls[0].headers.get("X-Operate-User-Code") is None
