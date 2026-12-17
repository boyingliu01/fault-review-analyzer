"""FetchHandler — responsible for fetching task data from API or cache.

Issue: #13 — Pipeline 拆分重构
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    from src.api.client import APIClient
    from src.cache.manager import CacheManager

from src.core.task_models import TaskInfo


class FetchHandler:
    """Handles fetching task data from API and cache.

    Encapsulates the data retrieval logic previously embedded in
    AnalysisPipeline, including cache lookup and API fallback.

    依赖既可以直接注入实例，也可以注入工厂（factory）。工厂形态是给
    AnalysisPipeline 用的：它按配置懒建 APIClient / CacheManager，且
    "缓存未命中才建 API 客户端" —— 若在构造期就把实例塞进来，会提前打开
    httpx 连接并让"纯离线读缓存"的用法付网络初始化的代价。
    """

    def __init__(
        self,
        api_client: APIClient | None = None,
        cache_manager: CacheManager | None = None,
        use_cache: bool = True,
        max_concurrency: int = 10,
        api_client_factory: Callable[[], APIClient] | None = None,
        cache_manager_factory: Callable[[], CacheManager] | None = None,
    ) -> None:
        if max_concurrency <= 0:
            raise ValueError("max_concurrency must be positive")

        self._api_client = api_client
        self._cache_manager = cache_manager
        self._api_client_factory = api_client_factory
        self._cache_manager_factory = cache_manager_factory
        self._use_cache = use_cache
        self._max_concurrency = max_concurrency

    def _resolve_api_client(self) -> APIClient | None:
        """返回可用的 API 客户端：注入实例优先，其次按工厂懒建。"""
        if self._api_client is not None:
            return self._api_client
        if self._api_client_factory is not None:
            return self._api_client_factory()
        return None

    def _resolve_cache_manager(self) -> CacheManager | None:
        """返回可用的缓存管理器：注入实例优先，其次按工厂懒建。"""
        if self._cache_manager is not None:
            return self._cache_manager
        if self._cache_manager_factory is not None:
            return self._cache_manager_factory()
        return None

    async def _load_cached(self, cache: CacheManager, task_id: int) -> TaskInfo | None:
        """缓存命中则返回 TaskInfo，否则 None。"""
        import asyncio

        cached = await asyncio.to_thread(cache.load_task, task_id)
        return TaskInfo(**cached) if cached else None

    async def _save_cached(self, cache: CacheManager, task_id: int, task: TaskInfo) -> None:
        import asyncio

        await asyncio.to_thread(cache.save_task, task_id, task.model_dump(mode="json"))

    async def _try_cache(self, cache: CacheManager | None, task_id: int) -> TaskInfo | None:
        """缓存可用且命中时返回 TaskInfo；否则 None。"""
        if cache is None:
            return None
        return await self._load_cached(cache, task_id)

    async def fetch_task(self, task_id: int) -> TaskInfo | None:
        """Fetch a single task from cache or API.

        Args:
            task_id: The task ID to fetch.

        Returns:
            TaskInfo if found, None otherwise.
        """
        # 只解析一次：读缓存与回写缓存必须是同一个管理器实例
        cache = self._resolve_cache_manager() if self._use_cache else None
        hit = await self._try_cache(cache, task_id)
        if hit is not None:
            return hit

        api = self._resolve_api_client()
        if api is None:
            return None

        task = await api.get_full_task(task_id)

        if cache is not None:
            await self._save_cached(cache, task_id, task)

        return task

    async def fetch_tasks(self, task_ids: list[int]) -> list[TaskInfo]:
        """Fetch multiple tasks concurrently.

        Args:
            task_ids: List of task IDs to fetch.

        Returns:
            List of successfully fetched TaskInfo objects.
        """
        import asyncio

        semaphore = asyncio.Semaphore(self._max_concurrency)

        async def fetch_with_limit(task_id: int) -> TaskInfo | None:
            async with semaphore:
                return await self.fetch_task(task_id)

        results = await asyncio.gather(
            *[fetch_with_limit(tid) for tid in task_ids],
            return_exceptions=True,
        )
        return [t for t in results if isinstance(t, TaskInfo)]

    def set_api_client(self, client: APIClient) -> None:
        """Set or replace the API client."""
        self._api_client = client

    def set_cache_manager(self, manager: CacheManager) -> None:
        """Set or replace the cache manager."""
        self._cache_manager = manager
