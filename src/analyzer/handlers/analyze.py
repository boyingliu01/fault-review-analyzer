"""AnalyzeHandler — responsible for LLM-based analysis.

Handles label generation, root cause analysis, and deep root cause analysis.

Issue: #13 — Pipeline 拆分重构
"""

from __future__ import annotations

from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from loguru import logger

from src.analysis.root_cause import ExistingFaultAnalysis, FaultAnalysisInput, RequirementContext
from src.analysis.root_cause import RootCauseAnalyzer as DeepRootCauseAnalyzer
from src.analysis.root_cause.prompts import ROOT_CAUSE_SYSTEM_PROMPT, render_incident_context
from src.analyzer.introduce_diff import IntroduceDiffOutcome, fetch_introduce_task_diff
from src.analyzer.labeling import LabelGenerator
from src.analyzer.reasoning import RootCauseAnalyzer
from src.analyzer.requirement_context import degrade_requirement_gaps, fetch_requirement_context
from src.core.models import DegradationNote

if TYPE_CHECKING:
    from collections.abc import Callable

    from src.preprocessor.models import ProcessedTask


def _resolve_task_no(task_data: dict[str, Any]) -> str:
    """从 task_data 取单号。

    三个候选键按优先级尝试：`TaskInfo.model_dump()` 后字段名是 `task_id`，
    但历史数据与测试桩还会给 `task_no` / `taskId`。全空返回空串。
    """
    return str(
        task_data.get("task_no") or task_data.get("taskId") or task_data.get("task_id") or ""
    )


class _LLMClientAdapter:
    """Adapter that converts generate(system, user) to generate(prompt)."""

    def __init__(self, provider: Any) -> None:
        self._provider = provider

    async def generate(self, prompt: str) -> str:
        """Generate using the provider with combined system and user prompt."""
        return str(await self._provider.generate(system=ROOT_CAUSE_SYSTEM_PROMPT, user=prompt))


class AnalyzeHandler:
    """Handles LLM-based analysis tasks.

    这里是标签生成 / 根因分析 / 深度根因分析 / 引入单 diff 的**唯一实现**，
    AnalysisPipeline 通过委托使用它（#13 收口：此前 pipeline 与 handler 各有一份，
    已经双向腐烂 —— handler 缺 incident_context 注入、缺 API 不可用降级，
    pipeline 缺需求-测试传导链采集）。

    依赖支持两种注入形态：实例（脚本/测试直接喂）或工厂（pipeline 按配置懒建，
    并自己持有关闭权 —— provider 的生命周期属于 pipeline 的 close()）。
    """

    def __init__(
        self,
        llm_provider: Any | None = None,
        label_generator: LabelGenerator | None = None,
        root_cause_analyzer: RootCauseAnalyzer | None = None,
        api_client: Any | None = None,
        llm_provider_factory: Callable[[], Any] | None = None,
        api_client_factory: Callable[[], Any] | None = None,
        image_evidence_extractor: Any | None = None,
    ) -> None:
        self._llm_provider = llm_provider
        self._label_generator = label_generator
        self._root_cause_analyzer = root_cause_analyzer
        self._deep_root_cause_analyzer: DeepRootCauseAnalyzer | None = None
        self._api_client = api_client
        self._llm_provider_factory = llm_provider_factory
        self._api_client_factory = api_client_factory
        self._image_evidence_extractor = image_evidence_extractor

    def _resolve_llm_provider(self) -> Any | None:
        """返回 LLM provider（注入优先，其次工厂懒建并记忆）。"""
        if self._llm_provider is None and self._llm_provider_factory is not None:
            self._llm_provider = self._llm_provider_factory()
        return self._llm_provider

    def _resolve_api_client(self) -> Any | None:
        """返回 API 客户端（注入优先，其次工厂懒建）；不可用时返回 None 而非抛出。

        深度根因链路的每处 API 取证都是"有则更好、无则降级"，所以这里把构造失败
        也归一成 None + 一条 warning；调用方一律走 Optional 分支，不再有第二条路径。
        """
        if self._api_client is not None:
            return self._api_client
        if self._api_client_factory is not None:
            try:
                self._api_client = self._api_client_factory()
            except Exception as e:  # noqa: BLE001 工厂构造期异常类型不可枚举（配置/网络/依赖），归一成 None 走降级路径
                logger.warning("API 客户端不可用，相关证据采集降级: {}", str(e)[:80])
                return None
        return self._api_client

    def _get_image_evidence_extractor(self) -> Any:
        """返回图片证据提取器（未注入时自建一个）。"""
        if self._image_evidence_extractor is None:
            from src.analyzer.image_evidence import ImageEvidenceExtractor

            self._image_evidence_extractor = ImageEvidenceExtractor()
        return self._image_evidence_extractor

    async def generate_labels(
        self,
        task_data: dict[str, Any],
        preprocessed: ProcessedTask,
    ) -> list[dict]:
        """Generate labels for a task using LLM.

        Args:
            task_data: Task data as dict.
            preprocessed: Preprocessed task data.

        Returns:
            List of label dicts with name, category, description.
        """
        if self._label_generator is None:
            self._label_generator = LabelGenerator(llm_provider=self._resolve_llm_provider())

        if not self._label_generator.is_available:
            return []

        result = await self._label_generator.generate(
            task_data,
            [{"type": s.type, "content": s.content} for s in preprocessed.segments],
        )

        return [
            {
                "name": label.name,
                "category": label.category,
                "description": label.description,
            }
            for label in result.labels
        ]

    async def fetch_introduce_task_diff(self, task_data: dict[str, Any]) -> IntroduceDiffOutcome:
        """拉取引入缺陷任务单的代码变更 diff（辅助代码走查）。

        API 客户端拿不到（未配置 / 构造失败）时返回 degraded 结果而非抛异常 ——
        该守卫此前只存在于 pipeline 那份副本里，本副本没有，两边行为不一致。
        """
        return await fetch_introduce_task_diff(self._resolve_api_client(), task_data)

    @staticmethod
    def _build_root_cause_segments(
        preprocessed: ProcessedTask,
        introduce_task_diff: str,
        incident_context: dict[str, Any] | None,
    ) -> list[dict[str, Any]]:
        """组装根因分析的输入 segments（原文本 + 可选引入单 diff + 可选 Incident）。"""
        segments: list[dict[str, Any]] = [
            {"type": s.type, "content": s.content} for s in preprocessed.segments
        ]
        if introduce_task_diff:
            # 引入单 diff 作为独立 segment 注入（标签映射见 reasoning.generator）
            segments.append({"type": "introduce_task_diff", "content": introduce_task_diff})
        if incident_context:
            # 关联 Incident 信息作为独立 segment 注入（S6, design.md §5；
            # DR-007 人工结论列在 render_incident_context 内过滤）
            segments.append(
                {"type": "incident", "content": render_incident_context(incident_context)}
            )
        return segments

    async def analyze_root_cause(
        self,
        task_data: dict[str, Any],
        preprocessed: ProcessedTask,
        introduce_task_diff: str = "",
        incident_context: dict[str, Any] | None = None,
    ) -> list[dict]:
        """Analyze root cause for a task using LLM.

        Args:
            task_data: Task data as dict.
            preprocessed: Preprocessed task data.
            introduce_task_diff: 引入缺陷任务单的代码变更 diff
                （缺陷引入的直接候选证据；空串表示无引入单号）。
            incident_context: 复盘文件附带的关联 Incident 信息（S6, design.md §5；
                None 时分析行为与注入前逐字节一致）。

        Returns:
            List of root cause dicts with cause_type, description, evidence.
        """
        if self._root_cause_analyzer is None:
            provider = self._resolve_llm_provider()
            self._root_cause_analyzer = RootCauseAnalyzer(llm_provider=provider)

        if not self._root_cause_analyzer.is_available:
            return []

        segments = self._build_root_cause_segments(
            preprocessed, introduce_task_diff, incident_context
        )
        result = await self._root_cause_analyzer.analyze(task_data, segments)

        return [
            {
                "cause_type": rc.cause_type,
                "description": rc.description,
                "evidence": rc.evidence,
            }
            for rc in result.root_causes
        ]

    def set_llm_provider(self, provider: Any) -> None:
        """Set or replace the LLM provider."""
        self._llm_provider = provider
        # Reset generators so they pick up the new provider
        self._label_generator = None
        self._root_cause_analyzer = None
        self._deep_root_cause_analyzer = None

    def set_label_generator(self, generator: LabelGenerator) -> None:
        """Set or replace the label generator (调用方已持有实例时注入)。"""
        self._label_generator = generator

    def set_root_cause_analyzer(self, analyzer: RootCauseAnalyzer) -> None:
        """Set or replace the root cause analyzer."""
        self._root_cause_analyzer = analyzer

    def set_deep_root_cause_analyzer(self, analyzer: DeepRootCauseAnalyzer) -> None:
        """Set or replace the deep (5-layer) root cause analyzer."""
        self._deep_root_cause_analyzer = analyzer

    def set_image_evidence_extractor(self, extractor: Any) -> None:
        """Set or replace the image evidence extractor（与主链路共用实例）。"""
        self._image_evidence_extractor = extractor

    async def _collect_existing_analysis(
        self, api_client: Any, task_no: str, degradations: list[DegradationNote] | None
    ) -> ExistingFaultAnalysis:
        """取现有故障复盘结论；API 不可用/结构异常时降级为空结论并登记 gap。"""
        if api_client is None:
            return ExistingFaultAnalysis()
        try:
            existing_api_data = await api_client.get_fault_analysis(task_no)
            return self._convert_api_to_existing_analysis(existing_api_data)
        except Exception as e:  # noqa: BLE001 接口返回结构不可控，取不到既有结论时以空结论继续分析即可
            logger.warning(f"获取故障复盘结论失败，使用空结论: {e}")
            if degradations is not None:
                # 不写异常消息本体（#32 文案边界）：接口异常常带 URL 与响应原文。
                degradations.append(
                    DegradationNote(
                        step="analyze.existing_fault_analysis",
                        reason="既有故障复盘结论拉取失败，本次按无历史结论继续",
                        impact="深度根因分析缺少既有复盘结论作为对照输入",
                    )
                )
            return ExistingFaultAnalysis()

    async def _inject_image_evidence(
        self,
        task_data: dict[str, Any],
        description: str,
        degradations: list[DegradationNote] | None,
    ) -> str:
        """把故障单截图提取内容并入描述；提取失败退化为纯文本描述。"""
        from src.analyzer.image_evidence import ImageServiceNotConfigured

        try:
            # 与主分析链路共用同一实例（缓存与限流状态同源）
            evidence = await self._get_image_evidence_extractor().get_image_evidence(task_data)
        except ImageServiceNotConfigured as gap:
            # #83：与 preprocess 的登记同口径——配置缺失必须写进产物降级清单，
            # 而不是被下面的兜底改写成"注入失败"。
            if degradations is not None:
                degradations.append(
                    DegradationNote(
                        step="analyze.deep_image_evidence",
                        reason=gap.reason,
                        impact="深度结论缺少 COS 截图内容支撑",
                    )
                )
            if not gap.partial_text:
                return description
            return f"{description}\n\n## 故障单截图证据\n{gap.partial_text}"
        except Exception as e:  # noqa: BLE001 截图证据是增强项（提取器内部已逐图降级），失败退化为纯文本描述
            logger.warning(f"图片证据注入失败(忽略，降级为纯描述): {str(e)[:80]}")
            if degradations is not None:
                degradations.append(
                    DegradationNote(
                        step="analyze.deep_image_evidence",
                        reason="深度根因链路的截图证据注入失败，本次按纯文字描述分析",
                        impact="深度结论缺少截图内容支撑",
                    )
                )
            return description
        if not evidence:
            return description
        return f"{description}\n\n## 故障单截图证据\n{evidence}"

    async def _collect_requirement_context(
        self, api_client: Any, task_data: dict[str, Any], degradations: list[DegradationNote] | None
    ) -> RequirementContext:
        """采集需求-测试传导链证据；失败降级为 gap 声明并并入统一的降级结构。"""
        requirement_ctx = RequirementContext()
        try:
            requirement_ctx = await fetch_requirement_context(api_client, task_data)
        except Exception as e:  # noqa: BLE001 采集内部已逐字段降级，这里兜住未预期异常并显式记 gap，不让整单失败
            logger.warning(f"需求上下文采集失败(降级忽略): {str(e)[:80]}")
            requirement_ctx.data_gaps.append("需求上下文采集过程异常")
        # data_gaps 并入统一的降级结构（#32 AC②）：它此前只进 FaultAnalysisInput 给 LLM 看，
        # 不在 PipelineResult 对外字段里 —— 读产物的人看不到"需求链证据没采到"。
        if degradations is not None:
            degrade_requirement_gaps(requirement_ctx, degradations)
        return requirement_ctx

    @staticmethod
    def _build_fault_input(
        task_data: dict[str, Any],
        task_no: str,
        description: str,
        requirement_ctx: RequirementContext,
        prior_root_causes: list[dict[str, Any]] | None,
        introduce_task_diff: str,
        incident_context: dict[str, Any] | None,
    ) -> FaultAnalysisInput:
        """把 task_data + 三件套证据组装成 DeepRootCauseAnalyzer 的输入模型。"""
        return FaultAnalysisInput(
            task_no=task_no,
            title=task_data.get("title", ""),
            description=description,
            task_src=task_data.get("task_src", ""),
            created_date=task_data.get("created_date", task_data.get("createdDate", "")),
            finish_date=task_data.get("finish_date", task_data.get("finishDate", "")),
            product_module_id=task_data.get("product_module_id")
            or task_data.get("productModuleId"),
            product_version_id=task_data.get("product_version_id")
            or task_data.get("productVersionId"),
            prior_root_causes=prior_root_causes or [],
            introduce_task_diff=introduce_task_diff,
            requirement_context=requirement_ctx,
            incident_context=incident_context,
        )

    async def analyze_root_cause_deep(
        self,
        task_data: dict[str, Any],
        prior_root_causes: list[dict[str, Any]] | None = None,
        introduce_task_diff: str = "",
        incident_context: dict[str, Any] | None = None,
        degradations: list[DegradationNote] | None = None,
    ) -> dict[str, Any]:
        """Perform enhanced 5-layer deep root cause analysis.

        Fetches existing fault analysis from the API (复盘结论), builds a
        FaultAnalysisInput, and runs the DeepRootCauseAnalyzer.

        证据采集三件套（复盘结论 / 截图 / 需求-测试传导链）任一取不到都只降级，
        但 analyzer.analyze() 本身失败**照常抛出** —— 由调用方决定如何处理，
        不在这里静默换成空结果（沿用 AnalysisPipeline 既有语义）。

        降级登记（#32）：三件套取不到时除日志外**显式登记**进 `degradations`，
        否则读者无法区分"这单没有历史复盘结论"与"复盘结论接口挂了"。

        Args:
            task_data: Task data as dict.
            prior_root_causes: 普通根因链路（基于代码 diff）的结论，
                作为深度分析的事实锚点，防止从描述文本脑补机制概念。
            introduce_task_diff: 引入缺陷任务单的代码变更 diff
                （缺陷引入的直接候选证据；空串表示无引入单号）。
            incident_context: 复盘文件附带的关联 Incident 信息（S6, design.md §5；
                None 时 prompt 与注入前字节级一致）。
            degradations: 降级登记回写通道（`PipelineResult.degradations`）。

        Returns:
            Deep root cause analysis result dict, or empty dict if unavailable.
        """
        analyzer = self._get_deep_root_cause_analyzer()
        # TaskInfo.model_dump() 后的字段名是 task_id（不是 task_no/taskId）
        task_no = _resolve_task_no(task_data)
        if analyzer is None or analyzer.llm_client is None or not task_no:
            return {}

        api_client = self._resolve_api_client()
        existing_analysis = await self._collect_existing_analysis(api_client, task_no, degradations)
        description = await self._inject_image_evidence(
            task_data, task_data.get("description", ""), degradations
        )
        requirement_ctx = await self._collect_requirement_context(
            api_client, task_data, degradations
        )
        fault_input = self._build_fault_input(
            task_data,
            task_no,
            description,
            requirement_ctx,
            prior_root_causes,
            introduce_task_diff,
            incident_context,
        )
        return asdict(await analyzer.analyze(fault_input, existing_analysis))

    def _get_deep_root_cause_analyzer(self) -> DeepRootCauseAnalyzer | None:
        """Get or create DeepRootCauseAnalyzer."""
        if self._deep_root_cause_analyzer is not None:
            return self._deep_root_cause_analyzer

        provider = self._resolve_llm_provider()
        if provider is None:
            return None

        adapter = _LLMClientAdapter(provider)
        self._deep_root_cause_analyzer = DeepRootCauseAnalyzer(adapter)
        return self._deep_root_cause_analyzer

    def _convert_api_to_existing_analysis(self, api_data: dict[str, Any]) -> ExistingFaultAnalysis:
        """Convert API response to ExistingFaultAnalysis model.

        实现已收敛到 `ExistingFaultAnalysis.from_api_response()`，这里只是保留既有调用面。
        """
        return ExistingFaultAnalysis.from_api_response(api_data)
