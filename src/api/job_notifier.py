"""任务完成回调通知器（S3）。

design.md §4.4：
- SSRF 校验：http(s) + 解析 hostname 后校验全部解析地址拒绝私网/环回/链路本地
- config 白名单可覆盖私网限制
- 指数退避重试（3 次尝试，间隔 2s/4s）；成功置 delivered，耗尽经 record_callback_failure
  累计计数（delphi R1-B Critical：give_up 补写入点，达上限置 give_up 终止恢复重发）
- 回调仅携带汇总（job_id/status/total/done/result_url），防任务明细外发
- dispatch 独立 asyncio task，不阻塞 job runner 收尾
"""

import asyncio
import ipaddress
import socket
from collections.abc import Sequence
from typing import Any
from urllib.parse import urlparse

import httpx
from loguru import logger

from src.api import job_store
from src.api.job_store import JobStore

# 3 次尝试仅 2 个间隔（post-then-sleep：首 POST 立即，失败后 sleep delays[0]/[1]
# 再重试）；delphi R2 minor：原 (2.0, 4.0, 8.0) 的 8.0 档位不可达
DEFAULT_RETRY_DELAYS: tuple[float, ...] = (2.0, 4.0)

_ALLOWED_SCHEMES: frozenset[str] = frozenset({"http", "https"})


_BLOCKED_ADDRESS_KINDS: tuple[str, ...] = (
    "is_private",
    "is_loopback",
    "is_link_local",
    "is_reserved",
    "is_multicast",
    "is_unspecified",
)


def _is_whitelisted(parsed: Any, hostname: str, whitelist: frozenset[str] | None) -> bool:
    """白名单条目为 host 或 host:port，命中后跳过私网地址校验（内网集成场景）。"""
    if not whitelist:
        return False
    return hostname.lower() in whitelist or parsed.netloc.lower() in whitelist


def _is_blocked_address(address: str) -> bool:
    """该地址是否落在私网/环回/链路本地/保留/组播/未指定范围内。

    无法解析成 IP 的地址（罕见）不算拦截——与原实现 `continue` 一致。
    """
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return any(getattr(ip, kind) for kind in _BLOCKED_ADDRESS_KINDS)


def _resolve_addresses(hostname: str) -> list[Any]:
    """解析 hostname 的全部地址；解析失败转换成 ValueError 抛出。"""
    try:
        return socket.getaddrinfo(hostname, None)
    except OSError as error:
        raise ValueError(f"callback_url host cannot be resolved: {hostname}") from error


def _require_scheme_and_host(url: str) -> tuple[Any, str]:
    """校验 scheme 与 hostname 存在，返回 (parsed, hostname)。"""
    parsed = urlparse(url)
    if parsed.scheme.lower() not in _ALLOWED_SCHEMES:
        raise ValueError(f"callback_url scheme must be http(s), got: {parsed.scheme!r}")
    hostname = parsed.hostname
    if not hostname:
        raise ValueError("callback_url host is required")
    return parsed, hostname


def validate_callback_url(url: str, whitelist: frozenset[str] | None = None) -> None:
    """校验回调 URL。非法时抛 ValueError。

    白名单条目为 host 或 host:port，命中后跳过私网地址校验（内网集成场景）。
    """
    parsed, hostname = _require_scheme_and_host(url)
    if _is_whitelisted(parsed, hostname, whitelist):
        return

    for info in _resolve_addresses(hostname):
        address = info[4][0]
        if _is_blocked_address(address):
            raise ValueError(f"callback_url resolves to private/loopback address: {address}")


class CallbackNotifier:
    """终态回调派发器（含重试与 callback_state 持久化）。"""

    def __init__(
        self,
        store: JobStore,
        client: httpx.AsyncClient,
        retry_delays: Sequence[float] = DEFAULT_RETRY_DELAYS,
        whitelist: frozenset[str] | None = None,
    ) -> None:
        self._store = store
        self._client = client
        self._retry_delays = tuple(retry_delays)
        self._whitelist = whitelist or frozenset()
        # fire-and-forget task 强引用集（事件循环对挂起 task 仅持弱引用，
        # 不持有可能在 I/O 等待中被 GC 回收——blind-review M4）
        self._tasks: set[asyncio.Task[bool]] = set()

    def dispatch(self, job_id: str, payload: dict[str, Any]) -> asyncio.Task[bool] | None:
        """fire-and-forget 派发：无回调 URL 时返回 None。"""
        job = self._store.get_job(job_id)
        if job is None or job.callback_url is None:
            return None
        task = asyncio.create_task(self._notify_internal(job.callback_url, job_id, payload))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def notify(self, job_id: str, payload: dict[str, Any]) -> bool:
        """同步派发（恢复重发场景使用）。"""
        job = self._store.get_job(job_id)
        if job is None or job.callback_url is None:
            return False
        return await self._notify_internal(job.callback_url, job_id, payload)

    async def drain(self) -> None:
        """等待全部未完成回调 task 结束（lifespan 关闭先于此，防关库竞态）。"""
        pending = [task for task in list(self._tasks) if not task.done()]
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    async def aclose(self) -> None:
        """drain 回调 task 后关闭底层 HTTP 客户端（lifespan 关闭调用）。"""
        await self.drain()
        await self._client.aclose()

    async def _validate_or_record(self, url: str, job_id: str) -> bool:
        """校验 URL；失败时记一次失败计数并返回 False（恢复重发会收敛到 give_up）。"""
        try:
            # DNS 解析为阻塞调用，放线程池防卡事件循环（blind-review M6）
            await asyncio.to_thread(validate_callback_url, url, self._whitelist)
        except ValueError as error:
            logger.bind(job_id=job_id).warning(f"callback url rejected: {error}")
            # delphi R2 minor：校验失败同样计入 attempts——DNS 漂移/白名单移除
            # 场景恢复重发若干轮后 give_up 收敛（原实现永不 give_up）
            self._store.record_callback_failure(job_id)
            return False
        return True

    async def _attempt_once(
        self, url: str, job_id: str, payload: dict[str, Any], attempt: int
    ) -> tuple[bool, Exception | None]:
        """单次投递：返回 (是否 2xx 成功, 失败原因)。

        ⚠️ 每次尝试**先 post 再 sleep**（post-then-sleep）：首 POST 立即发出，
        重试前的等待由调用方在下一次循环开头执行。
        """
        try:
            response = await self._client.post(url, json=payload)
        except httpx.HTTPError as error:
            logger.bind(job_id=job_id, attempt=attempt).warning("callback attempt failed")
            return False, error
        # 2xx 才算 delivered（3xx 重定向在 follow_redirects=False 下语义可疑）
        if 200 <= response.status_code < 300:
            return True, None
        logger.bind(job_id=job_id, attempt=attempt).warning("callback attempt rejected")
        return False, httpx.HTTPStatusError(
            f"callback returned {response.status_code}",
            request=response.request,
            response=response,
        )

    async def _sleep_before_retry(self, attempt: int) -> None:
        """第 2 次起、每次尝试前等待对应的退避间隔（post-then-sleep 的另一半）。"""
        if attempt > 1:
            await asyncio.sleep(self._retry_delays[attempt - 2])

    async def _notify_internal(self, url: str, job_id: str, payload: dict[str, Any]) -> bool:
        if not await self._validate_or_record(url, job_id):
            return False

        last_error: Exception | None = None
        # post-then-sleep：首次立即派发（delphi R1-A minor：原 sleep-then-post 强制首延 2s）
        for attempt in range(1, len(self._retry_delays) + 1):
            await self._sleep_before_retry(attempt)
            delivered, last_error = await self._attempt_once(url, job_id, payload, attempt)
            if delivered:
                self._store.update_callback_state(job_id, job_store.CALLBACK_DELIVERED)
                return True

        final_state = self._store.record_callback_failure(job_id)
        logger.bind(
            job_id=job_id, error_type=type(last_error).__name__ if last_error else "unknown"
        ).error(f"callback delivery failed after retries (state={final_state})")
        return False
