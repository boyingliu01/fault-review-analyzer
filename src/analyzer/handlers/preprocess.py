"""PreprocessHandler — responsible for text preprocessing and image evidence.

Handles single/batch task preprocessing, image evidence enrichment and the
`PipelineResult.preprocessed` dict shape.

Issue: #13 — Pipeline 拆分重构（Stage B）
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from loguru import logger

from src.analyzer.image_evidence import ImageEvidenceExtractor, ImageServiceNotConfigured
from src.core.models import DegradationNote
from src.core.preprocess_models import TextSegment
from src.preprocessor.processor import DataPreprocessor

#: markdown 图片语法 `![alt](url)` —— 真实故障单里图片就是这个形状（括号内是文件名，
#: 不是空串），故不能用 `![](` 判。`[^\]]*` 允许 alt 文本任意（含 `image.png`）。
_MARKDOWN_IMAGE_RE = re.compile(r"!\[[^\]]*\]\(")

if TYPE_CHECKING:
    from src.core.preprocess_models import ProcessedTask
    from src.core.task_models import TaskInfo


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

    @staticmethod
    def _note_evidence_gap(
        degradations: list[DegradationNote] | None,
        *,
        reason: str,
    ) -> None:
        """把"截图存在但没读到证据"登记进降级清单（None 表示调用方不收集）。"""
        if degradations is None:
            return
        degradations.append(
            DegradationNote(
                step="preprocess.image_evidence",
                reason=reason,
                impact="截图内容未进入根因分析输入，结论仅基于文字描述",
            )
        )

    @staticmethod
    def _inject_evidence(preprocessed: ProcessedTask, evidence: str) -> None:
        """把图片证据追加为 segment，并同步更新合并文本（供规范匹配等下游使用）。"""
        preprocessed.segments.append(
            TextSegment(
                task_id=preprocessed.task_id,
                type="image_evidence",
                content=evidence,
                metadata={"source": "cos_images"},
            )
        )
        preprocessed.combined_text = f"{preprocessed.combined_text}\n\n[图片证据]\n{evidence}"

    async def enrich_with_image_evidence(
        self,
        task_data: TaskInfo,
        preprocessed: ProcessedTask,
        degradations: list[DegradationNote] | None = None,
    ) -> str:
        """下载并读取故障单中的占位符图片，把图片证据追加为 segment。

        图片证据使 LLM 能基于完整信息（描述 + 截图内容）做根因分析，
        避免因读不到图片而得出"信息不足/无法定位"的结论。

        无占位符图片或提取失败时返回空串，不影响主分析流程。**但两者语义不同**：
        "这单没传截图"是输入事实，"有截图但读图通道失败"是证据缺口——后者登记进
        `degradations`（#32），否则产物里两段长得一模一样。

        Args:
            degradations: 降级登记回写通道（`PipelineResult.degradations`）。None 表示
                调用方不收集——既有直接调用本方法的路径行为不变。
        """
        try:
            evidence = await self._image_evidence_extractor.get_image_evidence(
                task_data.model_dump()
            )
            if not evidence:
                # 提取器无异常返回空：要么本单没有占位符图片（输入事实，不登记），
                # 要么图在但逐图读取失败被内部吞掉（证据缺口，登记）。
                # 判据取"单上到底有没有图片",避免把"没传截图"误报成降级。
                self._note_empty_evidence(task_data, degradations)
                return ""
            self._inject_evidence(preprocessed, evidence)
            logger.info(
                "urId={} 已注入图片证据（{} 字符）",
                task_data.task_id,
                len(evidence),
            )
            return evidence
        except ImageServiceNotConfigured as gap:
            # #83：COS 端点未配置是**配置缺失**，不是网络失败——产物里必须写清楚，
            # 否则读产物的人会去查 DNS/代理。同时读到的其他来源证据（如钉钉图床）照常注入。
            if gap.partial_text:
                self._inject_evidence(preprocessed, gap.partial_text)
            self._note_evidence_gap(
                degradations,
                reason=gap.reason,
            )
            return gap.partial_text
        except Exception as e:  # noqa: BLE001 图片证据缺失只降低信息完整度，预处理产物本身已就绪
            logger.warning(
                "urId={} 图片证据提取失败，降级为无图片证据: {}",
                task_data.task_id,
                str(e)[:100],
            )
            # reason 只写类别，不写异常消息本体（#32 文案边界：异常消息可能带
            # URL/密钥/内网地址，与 run_single 兜底同一掩蔽判据）。
            self._note_evidence_gap(
                degradations,
                reason="故障单截图证据提取过程异常，本次未使用任何截图内容",
            )
            return ""

    @staticmethod
    def _note_empty_evidence(
        task_data: TaskInfo, degradations: list[DegradationNote] | None
    ) -> None:
        """无异常但没拿到证据：只有"单上确有图片"时才登记缺口。"""
        if PreprocessHandler._has_image_placeholders(task_data):
            PreprocessHandler._note_evidence_gap(
                degradations,
                reason="故障单截图存在，但读图通道未返回任何证据（逐图提取失败）",
            )

    @staticmethod
    def _has_image_placeholders(task_data: TaskInfo) -> bool:
        """故障单里是否存在图片（判"没传截图"与"读图失败"的分界）。

        取不到字段时保守返回 False（不登记）：宁可漏报一条降级，也不要把"这单本来
        就没有截图"报成证据缺口——后者会让整份降级清单失去可信度。

        **只认结构化标记，不认裸扩展名**（Delphi B3/F2 实测）：原先还比 `.png`/`.jpg`
        子串，但散文里提到"参见 wiki 上的 screenshot.png"会被误判成"有截图却没读出证据"，
        从而**多报**一条降级 —— 与本函数"宁可漏报"的口径相反。

        ⚠️ 但**markdown 图片语法必须保留**：真实故障单里图片就是
        `![image.png](https://.../image.png)`（见 `tests/analyzer/test_image_evidence.py`
        的实测 fixture），其括号内是文件名而非空串，所以判据是正则 `!\\[[^\\]]*\\]\\(`
        而**不是** `![](` —— 后者在真实数据上恒不命中，会把"确实有截图"漏报成"没有截图"，
        使降级清单少一条。这一条是收紧时**自己撞出来**的回归（首版改成 `![](` 后
        真实 fixture 返回 False），已由本函数的两向测试钉住。

        走 `getattr` 而不是 `task_data.model_dump()`：这里只要 `description` 与
        `images`/`attachments` 三个字段，而 `model_dump` 会序列化**整张单**
        （于是要为"结构不可序列化"再加一个 blind except —— 那是 #32 立论的反面：
        为了不藏起缺证据，反而加一个静默吞异常的分支）。
        `getattr` 对非 pydantic 的替身对象（测试里的 `MagicMock`、老缓存记录）
        同样成立，且天然没有可抛点。
        """
        description = str(getattr(task_data, "description", "") or "")
        return any(
            (
                any(marker in description for marker in ("[图片]", "<img")),
                bool(_MARKDOWN_IMAGE_RE.search(description)),
                bool(getattr(task_data, "images", None)),
                bool(getattr(task_data, "attachments", None)),
            )
        )
