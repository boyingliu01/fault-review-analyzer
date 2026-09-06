"""JobNotifier 单元测试（S3: 回调 SSRF 校验 + 持久化重试 + 状态机）。

SSRF 校验经 monkeypatch socket.getaddrinfo 隔离 DNS，不依赖真实网络。
HTTP 重试经 httpx.MockTransport 模拟，退避延迟注入为 0 避免慢测试。
"""

import socket
from pathlib import Path
from typing import Any

import httpx
import pytest

from src.api import job_notifier
from src.api.job_notifier import CallbackNotifier, validate_callback_url
from src.api.job_store import JobStore


@pytest.fixture
def store(tmp_path: Path) -> JobStore:
    return JobStore(db_path=tmp_path / "jobs.db")


def _patch_dns(monkeypatch: pytest.MonkeyPatch, ip: str) -> None:
    def fake_getaddrinfo(host: object, port: object, *args: Any) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0))]

    monkeypatch.setattr(job_notifier.socket, "getaddrinfo", fake_getaddrinfo)


class TestValidateCallbackUrl:
    def test_rejects_non_http_scheme(self, monkeypatch: pytest.MonkeyPatch) -> None:
        with pytest.raises(ValueError, match="scheme"):
            validate_callback_url("ftp://example.com/cb")

    def test_rejects_missing_host(self) -> None:
        with pytest.raises(ValueError, match="host"):
            validate_callback_url("http:///cb")

    def test_rejects_loopback_address(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _patch_dns(monkeypatch, "127.0.0.1")
        with pytest.raises(ValueError, match="private"):
            validate_callback_url("http://evil.example.com/cb")

    def test_rejects_private_address(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _patch_dns(monkeypatch, "10.1.2.3")
        with pytest.raises(ValueError, match="private"):
            validate_callback_url("http://internal.example.com/cb")

    def test_rejects_link_local_address(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _patch_dns(monkeypatch, "169.254.1.1")
        with pytest.raises(ValueError, match="private"):
            validate_callback_url("http://metadata.example.com/cb")

    def test_rejects_unresolvable_host(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def failing_getaddrinfo(host: object, port: object, *args: Any) -> list[Any]:
            raise socket.gaierror("resolution failed")

        monkeypatch.setattr(job_notifier.socket, "getaddrinfo", failing_getaddrinfo)
        with pytest.raises(ValueError, match="resolve"):
            validate_callback_url("http://nonexistent.example.com/cb")

    def test_accepts_public_address(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _patch_dns(monkeypatch, "93.184.216.34")
        validate_callback_url("https://example.com/callback")  # 不抛即通过

    def test_whitelist_overrides_private_address(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _patch_dns(monkeypatch, "127.0.0.1")
        validate_callback_url("http://127.0.0.1:9000/cb", whitelist=frozenset({"127.0.0.1:9000"}))

    def test_whitelist_host_without_port(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _patch_dns(monkeypatch, "192.168.1.5")
        validate_callback_url("http://192.168.1.5/cb", whitelist=frozenset({"192.168.1.5"}))


def _transport(status_sequence: list[int], calls: list[httpx.Request]) -> httpx.MockTransport:
    """按序列返回状态码的 mock transport。"""

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        code = status_sequence[min(len(calls) - 1, len(status_sequence) - 1)]
        return httpx.Response(code)

    return httpx.MockTransport(handler)


class TestNotify:
    async def test_retries_then_delivered(
        self, store: JobStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_dns(monkeypatch, "93.184.216.34")
        job, _ = store.create_or_get([1], "force", {}, "d", "https://cb.example/cb", None)
        calls: list[httpx.Request] = []
        client = httpx.AsyncClient(transport=_transport([500, 500, 200], calls))
        notifier = CallbackNotifier(store=store, client=client, retry_delays=[0.0, 0.0, 0.0])
        try:
            delivered = await notifier.notify(job.job_id, {"job_id": job.job_id})
            assert delivered is True
            assert len(calls) == 3
            loaded = store.get_job(job.job_id)
            assert loaded is not None
            assert loaded.callback_state == "delivered"
        finally:
            await client.aclose()

    async def test_all_failures_marks_failed(
        self, store: JobStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_dns(monkeypatch, "93.184.216.34")
        job, _ = store.create_or_get([1], "force", {}, "d", "https://cb.example/cb", None)
        calls: list[httpx.Request] = []
        client = httpx.AsyncClient(transport=_transport([500], calls))
        notifier = CallbackNotifier(store=store, client=client, retry_delays=[0.0, 0.0, 0.0])
        try:
            delivered = await notifier.notify(job.job_id, {"job_id": job.job_id})
            assert delivered is False
            assert len(calls) == 3
            loaded = store.get_job(job.job_id)
            assert loaded is not None
            assert loaded.callback_state == "failed"
        finally:
            await client.aclose()

    async def test_payload_contains_no_task_details(
        self, store: JobStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """回调仅携带汇总（design.md §4.4 防信息外发）。"""
        import json

        _patch_dns(monkeypatch, "93.184.216.34")
        job, _ = store.create_or_get([1, 2], "force", {}, "d", "https://cb.example/cb", None)
        calls: list[httpx.Request] = []
        client = httpx.AsyncClient(transport=_transport([200], calls))
        notifier = CallbackNotifier(store=store, client=client, retry_delays=[0.0])
        try:
            await notifier.notify(
                job.job_id,
                {
                    "job_id": job.job_id,
                    "status": "completed",
                    "total": 2,
                    "done": 2,
                    "result_url": f"/api/v1/reviews/jobs/{job.job_id}/result",
                },
            )
            body = json.loads(calls[0].content.decode("utf-8"))
            assert set(body.keys()) == {"job_id", "status", "total", "done", "result_url"}
        finally:
            await client.aclose()

    async def test_dispatch_is_fire_and_forget(
        self, store: JobStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_dns(monkeypatch, "93.184.216.34")
        job, _ = store.create_or_get([1], "force", {}, "d", "https://cb.example/cb", None)
        client = httpx.AsyncClient(transport=_transport([200], []))
        notifier = CallbackNotifier(store=store, client=client, retry_delays=[0.0])
        try:
            task = notifier.dispatch(job.job_id, {"job_id": job.job_id})
            assert task is not None
            await task
            loaded = store.get_job(job.job_id)
            assert loaded is not None
            assert loaded.callback_state == "delivered"
        finally:
            await client.aclose()

    async def test_no_callback_url_no_task(self, store: JobStore) -> None:
        job, _ = store.create_or_get([1], "force", {}, "d", None, None)
        client = httpx.AsyncClient(transport=_transport([200], []))
        notifier = CallbackNotifier(store=store, client=client)
        try:
            assert notifier.dispatch(job.job_id, {"job_id": job.job_id}) is None
        finally:
            await client.aclose()


class TestGiveUp:
    """delphi R1-C1：重复投递失败达 max_attempts 置 give_up（恢复扫描不再重发）。"""

    async def test_repeated_failures_reach_give_up(
        self, store: JobStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_dns(monkeypatch, "93.184.216.34")
        job, _ = store.create_or_get([1], "force", {}, "d", "https://cb.example/cb", None)
        client = httpx.AsyncClient(transport=_transport([500], []))
        notifier = CallbackNotifier(store=store, client=client, retry_delays=[0.0])
        try:
            for _ in range(5):
                await notifier.notify(job.job_id, {"job_id": job.job_id})
            loaded = store.get_job(job.job_id)
            assert loaded is not None
            assert loaded.callback_state == "give_up"
        finally:
            await client.aclose()
