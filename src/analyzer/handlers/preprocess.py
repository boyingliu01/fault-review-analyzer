"""PreprocessHandler — responsible for text preprocessing and image evidence.

Handles single/batch task preprocessing, image evidence enrichment and the
`PipelineResult.preprocessed` dict shape.

Issue: #13 — Pipeline 拆分重构（Stage B）
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from loguru import logger

from src.analyzer.image_evidence import ImageEvidenceExtractor
from src.preprocessor.models import TextSegment
from src.preprocessor.processor import DataPreprocessor

if TYPE_CHECKING:
    from src.api.models import TaskInfo
    from src.preprocessor.models import ProcessedTask


class PreprocessHandler:
    """预处理阶段的**唯一实现**，`AnalysisPipeline` 通过委托使用它。

    这里只放"文本怎么加工"的步骤代码；**结果字段的写入顺序仍归 pipeline**
    （`result.task_data` → `preprocess` → 图片证据 → `result.preprocessed`），
    因为那个顺序是对外契约：`preprocessed.segments` 必须含图片证据段，而
    `PipelineResult.image_evidence` 必须是同一段文本。

    依赖支持实例注入：pipeline 每次委托前把自己当前的 `_preprocessor` /
    `_image_evidence_extractor` 推进来，保证"直接替换 pipeline 上的实例"这类
    既有注入点继续生效（`tests/test_pipeline.py` 与
    `tests/analyzer/test_incident_injection.py` 用的就是这种打法）。
    """

    def __init__(
        self,
        preprocessor: DataPreprocessor | None = None,
        image_evidence_extractor: ImageEvidenceExtractor | None = None,
    ) -> None:
        self._preprocessor = preprocessor or DataPreprocessor()
        self._image_evidence_extractor = image_evidence_extractor or ImageEvidenceExtractor()

    def set_preprocessor(self, preprocessor: DataPreprocessor) -> None:
        """Set or replace the DataPreprocessor instance."""
        self._preprocessor = preprocessor

    def set_image_evidence_extractor(self, extractor: ImageEvidenceExtractor) -> None:
        """Set or replace the ImageEvidenceExtractor instance."""
        self._image_evidence_extractor = extractor

    def process(self, task_data: TaskInfo) -> ProcessedTask:
        """Preprocess a single task into segments + combined text."""
        return self._preprocessor.process(task_data)

    def process_batch(self, tasks_data: list[TaskInfo]) -> list[ProcessedTask]:
        """Preprocess multiple tasks, preserving input order."""
        return self._preprocessor.process_batch(tasks_data)

    def to_result_dict(self, preprocessed: ProcessedTask) -> dict[str, Any]:
        """展平成 `PipelineResult.preprocessed` 的对外 dict 形态。

        键集合是序列化契约（JSON 报告与缓存都按它读），增删键须同步
        `templates/*` 与 JSON schema 测试。
        """
        return {
            "task_id": preprocessed.task_id,
            "combined_text": preprocessed.combined_text,
            "segments": [
                {"type": s.type, "content": s.content, "metadata": s.metadata}
                for s in preprocessed.segments
            ],
        }

    async def enrich_with_image_evidence(
        self, task_data: TaskInfo, preprocessed: ProcessedTask
    ) -> str:
        """下载并读取故障单中的占位符图片，把图片证据追加为 segment。

        图片证据使 LLM 能基于完整信息（描述 + 截图内容）做根因分析，
        避免因读不到图片而得出"信息不足/无法定位"的结论。

        无占位符图片或提取失败时返回空串，不影响主分析流程。
        """
        try:
            evidence = await self._image_evidence_extractor.get_image_evidence(
                task_data.model_dump()
            )
            if not evidence:
                return ""
            preprocessed.segments.append(
                TextSegment(
                    task_id=preprocessed.task_id,
                    type="image_evidence",
                    content=evidence,
                    metadata={"source": "cos_images"},
                )
            )
            # 同步更新合并文本（供规范匹配等下游使用）
            preprocessed.combined_text = f"{preprocessed.combined_text}\n\n[图片证据]\n{evidence}"
            logger.info(
                "urId={} 已注入图片证据（{} 字符）",
                task_data.task_id,
                len(evidence),
            )
            return evidence
        except Exception as e:  # noqa: BLE001 图片证据缺失只降低信息完整度，预处理产物本身已就绪
            logger.warning(
                "urId={} 图片证据提取失败，降级为无图片证据: {}",
                task_data.task_id,
                str(e)[:100],
            )
            return ""
