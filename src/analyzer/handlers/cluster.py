"""ClusterHandler — responsible for clustering text building and labeling.

Issue: #13 — Pipeline 拆分重构（Stage B）
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np
from loguru import logger

if TYPE_CHECKING:
    from collections.abc import Callable

    from src.analyzer.labeling import LabelGenerator
    from src.api.models import TaskInfo
    from src.preprocessor.models import ProcessedTask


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
            base_text = processed_tasks[i].combined_text if i < len(processed_tasks) else ""

            # 如果有代码变更数据，生成代码分析文本并合并
            code_analysis_text = ""
            if task.development and task.development.commits:
                commits_data = []
                for commit in task.development.commits:
                    commits_data.append(
                        {
                            "commit_id": commit.commit_id,
                            "author": commit.author,
                            "message": commit.message,
                            "diff": commit.diff,
                            "files_changed": commit.changes,
                            "branch": commit.branch,
                            "repository": commit.repository,
                            "timestamp": commit.time.isoformat() if commit.time else "",
                        }
                    )

                # 只有当有diff数据时才生成代码分析文本
                if any(c.get("diff", "") for c in commits_data):
                    code_analysis_text = code_analyzer.generate_analysis_text(commits_data)
                    has_code_data = True

            if code_analysis_text:
                # 代码变更分析权重更高，放在前面
                combined = f"[代码变更分析] {code_analysis_text} [故障描述] {base_text}"
            else:
                combined = base_text

            texts.append(combined)

        return texts, has_code_data

    def assign_clusters(self, embeddings: list[list[float]]) -> Any:
        """对向量做簇分配，返回 labels（可能来自 numpy 或 hdbscan）。"""
        cluster_analyzer = self._build(self._cluster_analyzer_factory, "ClusterAnalyzer")
        return cluster_analyzer.fit_predict(np.array(embeddings)).labels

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
        if self._label_generator is None:
            self._label_generator = self._build(self._label_generator_factory, "LabelGenerator")

        if not self._label_generator.is_available:
            return {}

        # 按簇分组任务
        cluster_members: dict[int, list[dict[str, Any]]] = {}
        for i, label in enumerate(labels_list):
            if label == -1:
                continue  # 噪声点不生成簇标签
            if i >= len(tasks_data):
                continue
            title = (
                processed_tasks[i].metadata.get("title", "")
                if i < len(processed_tasks)
                else tasks_data[i].title or ""
            )
            cluster_members.setdefault(int(label), []).append(
                {
                    "cluster_id": int(label),
                    "title": title,
                    "description": tasks_data[i].description or "",
                }
            )

        cluster_labels: dict[int, str] = {}
        for cluster_id, members in cluster_members.items():
            try:
                result = await self._label_generator.generate_for_cluster(members)
                if result.summary:
                    cluster_labels[cluster_id] = result.summary
                elif result.labels:
                    cluster_labels[cluster_id] = result.labels[0].name
            except Exception as e:
                logger.warning(f"簇 {cluster_id} 标签生成失败: {e}")

        return cluster_labels

    @staticmethod
    def has_code_analysis(tasks_data: list[TaskInfo], index: int) -> bool:
        """Check if a task has code analysis data."""
        if index >= len(tasks_data):
            return False
        dev = tasks_data[index].development
        if dev is None or not dev.commits:
            return False
        return any(c.diff for c in dev.commits)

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
        noise_tasks = [
            {
                "task_id": tasks_data[i].task_id,
                "title": processed_tasks[i].metadata.get("title", "")
                if i < len(processed_tasks)
                else tasks_data[i].title or "",
                "reason": "噪声点：不归属于任何聚类簇，建议单独进行根因分析",
            }
            for i, label in enumerate(labels_list)
            if label == -1 and i < len(tasks_data)
        ]

        return {
            "tasks": [
                {
                    "task_id": t.task_id,
                    "cluster_id": int(labels_list[i]),
                    "title": processed_tasks[i].metadata.get("title", "")
                    if i < len(processed_tasks)
                    else "",
                    "text": texts[i][:200],
                    "has_code_analysis": self.has_code_analysis(tasks_data, i),
                }
                for i, t in enumerate(processed_tasks)
            ],
            "cluster_count": len(set(labels_list)) - (1 if -1 in labels_list else 0),
            "noise_count": sum(1 for label in labels_list if label == -1),
            "noise_tasks": noise_tasks,
            "cluster_labels": cluster_labels,
            "total_requested": len(task_ids),
            "total_found": len(tasks_data),
            "clustering_mode": "code_change_enhanced" if has_code_data else "text_only",
        }
