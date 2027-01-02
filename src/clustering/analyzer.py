from typing import Any

import numpy as np

from src.core.exceptions import ClusteringError
from src.core.models import ClusterInfo, ClusterResult
from src.utils.optional_deps import import_optional


class ClusterAnalyzer:
    def __init__(
        self,
        algorithm: str = "hdbscan",
        min_cluster_size: int = 3,
        min_samples: int = 2,
        metric: str = "cosine",
    ):
        self.algorithm = algorithm
        self.min_cluster_size = min_cluster_size
        self.min_samples = min_samples
        self.metric = metric
        self._model: Any = None

    def _validated_input(self, embeddings: np.ndarray) -> np.ndarray:
        """校验并把一维输入补成二维（单样本 reshape 成 1×N）。"""
        # #30：抛出类型化异常而不是裸 ValueError——调用方/监控要能按类型聚合
        # "聚类阶段失败"，并与"输入校验失败"分开处置（error_code=CLUSTER_000）。
        if embeddings.size == 0:
            raise ClusteringError(
                "聚类输入为空：没有可聚类的向量",
                context={"algorithm": self.algorithm, "min_cluster_size": self.min_cluster_size},
            )
        if len(embeddings.shape) == 1:
            return embeddings.reshape(1, -1)
        return embeddings

    def _labels_for(self, embeddings: np.ndarray) -> np.ndarray:
        """按算法分派跑到标签；hdbscan 缺失时退回 sklearn 实现。"""
        if self.algorithm != "hdbscan":
            raise ClusteringError(
                f"未知的聚类算法: {self.algorithm}",
                error_code="CLUSTER_001",
                context={"algorithm": self.algorithm, "supported": ["hdbscan"]},
            )
        try:
            return self._fit_hdbscan(embeddings)
        except ImportError:
            return self._fit_sklearn(embeddings)

    def fit_predict(self, embeddings: np.ndarray) -> ClusterResult:
        embeddings = self._validated_input(embeddings)
        labels = self._labels_for(embeddings)

        clusters = self._build_clusters(labels, embeddings)
        n_noise = sum(1 for label in labels if label == -1)
        n_clusters = len(set(labels) - {-1})

        return ClusterResult(
            labels=labels.tolist(),
            n_clusters=n_clusters,
            n_noise=n_noise,
            clusters=clusters,
        )

    def _fit_hdbscan(self, embeddings: np.ndarray) -> np.ndarray:
        hdbscan = import_optional("hdbscan", feature="HDBSCAN 聚类")

        if len(embeddings) < self.min_cluster_size:
            return np.array([-1] * len(embeddings))

        embeddings_to_use = embeddings
        if self.metric == "cosine":
            # 归一化后用欧氏距离等价于余弦距离，且 HDBSCAN 对欧氏距离更高效
            embeddings_to_use = self._cosine_normalized(embeddings)
            metric_to_use = "euclidean"
        else:
            metric_to_use = self.metric

        self._model = hdbscan.HDBSCAN(
            min_cluster_size=self.min_cluster_size,
            min_samples=self.min_samples,
            metric=metric_to_use,
        )

        result = self._model.fit_predict(embeddings_to_use)
        return np.asarray(result)

    def _fit_sklearn(self, embeddings: np.ndarray) -> np.ndarray:
        AgglomerativeClustering = import_optional(
            "sklearn.cluster", feature="层次聚类"
        ).AgglomerativeClustering

        if len(embeddings) < self.min_cluster_size:
            return np.array([-1] * len(embeddings))

        embeddings_to_use = embeddings
        if self.metric == "cosine":
            # ward 连接要求欧氏距离；归一化后欧氏等价余弦，结果一致
            embeddings_to_use = self._cosine_normalized(embeddings)

        n_clusters = max(1, len(embeddings) // self.min_cluster_size)

        self._model = AgglomerativeClustering(
            n_clusters=n_clusters,
            metric="euclidean",  # ward 连接只支持欧氏距离
            linkage="ward",
        )

        labels = self._model.fit_predict(embeddings_to_use)
        return np.asarray(labels)

    @staticmethod
    def _cosine_normalized(embeddings: np.ndarray) -> np.ndarray:
        """把向量逐行归一化，让欧氏距离等价于余弦距离（零向量按 1 处理）。"""
        norms = np.linalg.norm(embeddings, axis=1, keepdims=True)
        norms = np.where(norms == 0, 1, norms)
        with np.errstate(divide="ignore", invalid="ignore"):
            return np.asarray(embeddings / norms)

    def _build_clusters(
        self,
        labels: np.ndarray,
        embeddings: np.ndarray,
    ) -> list[ClusterInfo]:
        unique_labels = set(labels) - {-1}
        clusters = []

        for label in unique_labels:
            indices = np.where(labels == label)[0]
            cluster_embeddings = embeddings[indices]

            centroid = np.mean(cluster_embeddings, axis=0)

            clusters.append(
                ClusterInfo(
                    cluster_id=int(label),
                    size=len(indices),
                    centroid=centroid.tolist(),
                    member_indices=indices.tolist(),
                )
            )

        return clusters
