"""聚类编排（ClusterMixin，从 pipeline.py 拆出，Gate 4 large-file，2026-12-17）。

`run_clustering`（纯编排：限流取数 → 切段 → 向量化 → 分簇 → 簇标签 → 组结果）
及其三个辅助（限流取数、非噪声簇标签开关、标签生成转发）整块搬出——实现分别住在
ClusterHandler / PreprocessHandler，本 mixin 只留编排，调用面
`pipeline.run_clustering(...)` 与 `inspect.getsource(AnalysisPipeline.run_clustering)`
（tests/analyzer/test_pipeline_delegation.py 锁"不留副本"的那条）都照旧生效。
"""

from typing import Any

from src.analyzer.pipeline_assembly import _PipelineDeps
from src.core.task_models import TaskInfo
from src.utils.logger import use_correlation_id


class ClusterMixin(_PipelineDeps):
    """聚类编排：限流取数、按配置开关、把各步交给 handler（纯编排）。"""

    async def run_clustering(
        self,
        task_ids: list[int],
    ) -> dict[str, Any]:
        """Run clustering analysis on tasks（纯编排）。

        本方法只做三件事：限流取数、按配置开关决定是否要簇标签、把各步交给
        handler。"怎么构造聚类文本 / 怎么分簇 / 结果长什么样"的实现住在
        ClusterHandler，"怎么切段"住在 PreprocessHandler。

        向量化留在本方法：实现已在 `src/embedding/generator.py`，这里只有 1 行调用。
        """
        # #12：与 run_single 同一规则——外层已绑定就继承，否则本次聚类执行新建一个 id，
        # 取数/向量化/分簇/标签各步的日志（含 handler 与 embedding 模块内部）都归到它下面。
        with use_correlation_id():
            tasks_data = await self._fetch_with_limit(task_ids)
            if not tasks_data:
                return {"error": "No tasks to cluster", "missing_tasks": task_ids}

            processed_tasks = self._get_preprocess_handler().process_batch(tasks_data)

            # 生成聚类文本：结合故障描述和代码变更分析
            texts, has_code_data = self._get_cluster_handler().build_cluster_texts(
                tasks_data, processed_tasks
            )

            embedding_gen = self._get_embedding_generator()
            embeddings = await embedding_gen.embed_batch(texts)

            labels_list = self._get_cluster_handler().assign_clusters(embeddings)
            cluster_labels = await self._maybe_generate_cluster_labels(
                tasks_data, processed_tasks, labels_list
            )

            # G18: 噪声点（cluster_id=-1）在结果里单独列出，供下游逐单根因分析
            return self._get_cluster_handler().build_result(
                task_ids=task_ids,
                tasks_data=tasks_data,
                processed_tasks=processed_tasks,
                texts=texts,
                labels_list=labels_list,
                cluster_labels=cluster_labels,
                has_code_data=has_code_data,
            )

    async def _fetch_with_limit(self, task_ids: list[int]) -> list[TaskInfo]:
        """按 `max_concurrency` 限并发取数，丢弃取不到的（None）条目。"""
        import asyncio

        semaphore = asyncio.Semaphore(self._pipeline_config.max_concurrency)

        async def fetch_with_limit(task_id: int) -> TaskInfo | None:
            async with semaphore:
                return await self._fetch_task(task_id)

        fetched = await asyncio.gather(*(fetch_with_limit(tid) for tid in task_ids))
        return [task for task in fetched if task is not None]

    async def _maybe_generate_cluster_labels(
        self,
        tasks_data: list[TaskInfo],
        processed_tasks: list[Any],
        labels_list: list[int],
    ) -> dict[int, str]:
        """G2: 为每个非噪声簇生成语义标签（需 LLM；无 LLM 或配置关闭时跳过）。"""
        if not self._pipeline_config.use_llm:
            return {}
        if not self._pipeline_config.generate_labels:
            return {}
        return await self._generate_cluster_labels(tasks_data, processed_tasks, labels_list)

    async def _generate_cluster_labels(
        self,
        tasks_data: list[TaskInfo],
        processed_tasks: list[Any],
        labels_list: list[int],
    ) -> dict[int, str]:
        """为每个非噪声聚类簇生成语义标签（GAP G2，实现住在 ClusterHandler）。

        Returns:
            dict[cluster_id, cluster_label]；无可用 LLM 时为空字典。
        """
        return await self._get_cluster_handler().generate_cluster_labels(
            tasks_data, processed_tasks, labels_list
        )
