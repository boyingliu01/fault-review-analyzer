"""ClusterHandler — responsible for clustering text building and labeling.

Issue: #13 — Pipeline 拆分重构（Stage B）
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np
from loguru import logger

from src.analyzer.handlers.code_analysis import to_analysis_commits

if TYPE_CHECKING:
    from collections.abc import Callable

    from src.analyzer.labeling import LabelGenerator
    from src.core.preprocess_models import ProcessedTask
    from src.core.task_models import TaskInfo


class ClusterHandler:
    """聚类阶段的**唯一实现**（向量化除外，见下）。

    `AnalysisPipeline` 负责"取数 → 预处理 → 构造文本 → 向量化 → 分簇 → 簇标签
    → 组装结果"的编排与开关判断（`use_llm`/`generate_labels`）；本类负责每一步
    里"具体怎么算"的代码。

    向量化（`EmbeddingGenerator.embed_batch`）**故意不在这里**：它的实现本来就在
    `src/embedding/generator.py`，pipeline 侧只有 1 行调用，再包一层 handler 只是
    给读者多一个跳转。#13 的验收是"pipeline 只留编排"，不是"每步都要有 handler"。

    依赖一律用工厂注入：pipeline 上那些 `_get_*` 方法是既有测试注入点
    （`patch.object(pipeline, "_get_embedding_generator", ...)`），工厂写成
    `lambda: self._get_xxx()` 才能在 patch 之后仍解析到最新实现；而实例注入会被
    handler 持有旧引用，所以实例只能靠 pipeline 每次委托前重新推进。
    """

    def __init__(
        self,
        cluster_analyzer_factory: Callable[[], Any] | None = None,
        code_change_analyzer_factory: Callable[[], Any] | None = None,
        label_generator_factory: Callable[[], Any] | None = None,
        label_generator: LabelGenerator | None = None,
    ) -> None:
        self._cluster_analyzer_factory = cluster_analyzer_factory
        self._code_change_analyzer_factory = code_change_analyzer_factory
        self._label_generator_factory = label_generator_factory
        self._label_generator = label_generator

    def set_label_generator(self, generator: LabelGenerator) -> None:
        """Set or replace the LabelGenerator instance."""
        self._label_generator = generator

    def _build(self, factory: Callable[[], Any] | None, name: str) -> Any:
        """按工厂取依赖；未装配立即报错，不静默走出第二条路径。"""
        if factory is None:
            msg = f"ClusterHandler 缺少 {name} 依赖装配"
            raise RuntimeError(msg)
        return factory()

    @staticmethod
    def _task_base_text(processed_tasks: list[ProcessedTask], index: int) -> str:
        """该任务预处理后的合并文本；下标越界时为空串。"""
        return processed_tasks[index].combined_text if index < len(processed_tasks) else ""

    def _code_analysis_text(self, task: TaskInfo, code_analyzer: Any) -> str:
        """该任务的代码变更分析文本；无 commit / 无 diff 时为空串。"""
        if not (task.development and task.development.commits):
            return ""
        # 与代码变更分析共用同一提交视图（to_analysis_commits 是唯一映射）
        commits_data = to_analysis_commits(task.development.commits)
        # 只有当有diff数据时才生成代码分析文本
        if not any(c.get("diff", "") for c in commits_data):
            return ""
        return str(code_analyzer.generate_analysis_text(commits_data))

    def build_cluster_texts(
        self,
        tasks_data: list[TaskInfo],
        processed_tasks: list[ProcessedTask],
    ) -> tuple[list[str], bool]:
        """生成聚类输入文本，返回 (texts, has_code_data)。

        当有代码变更数据时，将代码变更分析结果与故障文本结合进行聚类；
        否则降级到纯文本聚类。`has_code_data` 决定对外的 `clustering_mode`，
        所以下面 analyzer 的解析保持无条件：它被调用与否不能依赖数据形态。
        """
        code_analyzer = self._build(self._code_change_analyzer_factory, "CodeChangeAnalyzer")
        texts: list[str] = []
        has_code_data = False
        for i, task in enumerate(tasks_data):
            code_analysis_text = self._code_analysis_text(task, code_analyzer)
            has_code_data = has_code_data or bool(code_analysis_text)
            texts.append(
                self._merge_texts(code_analysis_text, self._task_base_text(processed_tasks, i))
            )
        return texts, has_code_data

    @staticmethod
    def _merge_texts(code_analysis_text: str, base_text: str) -> str:
        """有代码分析时把权重更高的它放前面，否则用纯故障文本。"""
        if not code_analysis_text:
            return base_text
        return f"[代码变更分析] {code_analysis_text} [故障描述] {base_text}"

    @staticmethod
    def _member_title(
        processed_tasks: list[ProcessedTask], tasks_data: list[TaskInfo], index: int
    ) -> str:
        """簇成员的标题：优先取预处理产物里的，缺则回落任务本身的。"""
        if index < len(processed_tasks):
            return str(processed_tasks[index].metadata.get("title", ""))
        return tasks_data[index].title or ""

    def _task_members(
        self,
        tasks_data: list[TaskInfo],
        processed_tasks: list[ProcessedTask],
        labels_list: list[int],
    ) -> dict[int, list[dict[str, Any]]]:
        """按簇分组任务；噪声点（label == -1）与越界的下标都不进组。"""
        cluster_members: dict[int, list[dict[str, Any]]] = {}
        for i, label in enumerate(labels_list):
            if label == -1 or i >= len(tasks_data):
                continue
            cluster_members.setdefault(int(label), []).append(
                {
                    "cluster_id": int(label),
                    "title": self._member_title(processed_tasks, tasks_data, i),
                    "description": tasks_data[i].description or "",
                }
            )
        return cluster_members

    @staticmethod
    def _label_of(result: Any) -> str:
        """从 LabelGenerator 结果里取簇名：优先 summary，其次首个标签名。"""
        if result.summary:
            return str(result.summary)
        if result.labels:
            return str(result.labels[0].name)
        return ""

    def _usable_label_generator(self) -> Any | None:
        """返回可用的 LabelGenerator；未装配/不可用时返回 None。"""
        if self._label_generator is None:
            self._label_generator = self._build(self._label_generator_factory, "LabelGenerator")
        return self._label_generator if self._label_generator.is_available else None

    async def _label_one_cluster(
        self, label_generator: Any, cluster_id: int, members: list[dict[str, Any]]
    ) -> str:
        """单簇命名；LLM 失败时记 warning 并返回空串（只丢该簇命名）。"""
        try:
            return self._label_of(await label_generator.generate_for_cluster(members))
        except Exception as e:  # noqa: BLE001 单簇标签失败只丢该簇命名，其余簇与聚类结果本身仍可用
            logger.warning(f"簇 {cluster_id} 标签生成失败: {e}")
            return ""

    async def generate_cluster_labels(
        self,
        tasks_data: list[TaskInfo],
        processed_tasks: list[ProcessedTask],
        labels_list: list[int],
    ) -> dict[int, str]:
        """为每个非噪声聚类簇生成语义标签（GAP G2）。

        复用 LabelGenerator.generate_for_cluster；无 LLM provider 时返回空字典。

        Returns:
            dict[cluster_id, cluster_label]
        """
        label_generator = self._usable_label_generator()
        if label_generator is None:
            return {}
        cluster_labels: dict[int, str] = {}
        for cluster_id, members in self._task_members(
            tasks_data, processed_tasks, labels_list
        ).items():
            label = await self._label_one_cluster(label_generator, cluster_id, members)
            if label:
                cluster_labels[cluster_id] = label
        return cluster_labels

    def assign_clusters(self, embeddings: list[list[float]]) -> Any:
        """对向量做簇分配，返回 labels（可能来自 numpy 或 hdbscan）。"""
        cluster_analyzer = self._build(self._cluster_analyzer_factory, "ClusterAnalyzer")
        return cluster_analyzer.fit_predict(np.array(embeddings)).labels

    @staticmethod
    def has_code_analysis(tasks_data: list[TaskInfo], index: int) -> bool:
        """Check if a task has code analysis data."""
        if index >= len(tasks_data):
            return False
        dev = tasks_data[index].development
        if dev is None or not dev.commits:
            return False
        return any(c.diff for c in dev.commits)

    @staticmethod
    def _processed_title(processed_tasks: list[ProcessedTask], index: int) -> str:
        """预处理产物里的标题；下标越界时为空串。

        ⚠️ `build_result` 的 `tasks` 与 `noise_tasks` 两条路径对越界**口径不同**
        （`tasks` 给空串，`noise_tasks` 回落任务本身的标题）——这里只固化
        `tasks` 那一路，`noise_tasks` 走 `_noise_title`。
        """
        if index < len(processed_tasks):
            return str(processed_tasks[index].metadata.get("title", ""))
        return ""

    @staticmethod
    def _noise_title(
        tasks_data: list[TaskInfo], processed_tasks: list[ProcessedTask], index: int
    ) -> str:
        """噪声点标题：优先预处理产物，越界时回落任务本身的标题。"""
        if index < len(processed_tasks):
            return str(processed_tasks[index].metadata.get("title", ""))
        return tasks_data[index].title or ""

    def _noise_tasks(
        self,
        tasks_data: list[TaskInfo],
        processed_tasks: list[ProcessedTask],
        labels_list: list[int],
    ) -> list[dict[str, Any]]:
        """G18 噪声点清单：cluster_id=-1 且下标未越界的任务。"""
        return [
            {
                "task_id": tasks_data[i].task_id,
                "title": self._noise_title(tasks_data, processed_tasks, i),
                "reason": "噪声点：不归属于任何聚类簇，建议单独进行根因分析",
            }
            for i, label in enumerate(labels_list)
            if label == -1 and i < len(tasks_data)
        ]

    def _result_tasks(
        self,
        tasks_data: list[TaskInfo],
        processed_tasks: list[ProcessedTask],
        texts: list[str],
        labels_list: list[int],
    ) -> list[dict[str, Any]]:
        """逐单结果行（task_id / cluster_id / title / text 前 200 字 / 有无代码分析）。"""
        return [
            {
                "task_id": t.task_id,
                "cluster_id": int(labels_list[i]),
                "title": self._processed_title(processed_tasks, i),
                "text": texts[i][:200],
                "has_code_analysis": self.has_code_analysis(tasks_data, i),
            }
            for i, t in enumerate(processed_tasks)
        ]

    def build_result(
        self,
        *,
        task_ids: list[int],
        tasks_data: list[TaskInfo],
        processed_tasks: list[ProcessedTask],
        texts: list[str],
        labels_list: list[int],
        cluster_labels: dict[int, str],
        has_code_data: bool,
    ) -> dict[str, Any]:
        """组装 run_clustering 的对外结果 dict。

        G18: 噪声点（cluster_id=-1）单独列出，供下游逐单根因分析。
        """
        return {
            "tasks": self._result_tasks(tasks_data, processed_tasks, texts, labels_list),
            "cluster_count": len(set(labels_list)) - (1 if -1 in labels_list else 0),
            "noise_count": sum(1 for label in labels_list if label == -1),
            "noise_tasks": self._noise_tasks(tasks_data, processed_tasks, labels_list),
            "cluster_labels": cluster_labels,
            "total_requested": len(task_ids),
            "total_found": len(tasks_data),
            "clustering_mode": "code_change_enhanced" if has_code_data else "text_only",
        }
