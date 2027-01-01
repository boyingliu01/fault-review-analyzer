import asyncio
from collections.abc import Callable
from inspect import isawaitable
from typing import TYPE_CHECKING, Any

from loguru import logger

from src.analysis.improvement_recommender import regenerate_improvements
from src.analysis.root_cause import ExistingFaultAnalysis
from src.analysis.root_cause import RootCauseAnalyzer as DeepRootCauseAnalyzer
from src.analysis.sql_change_analyzer import parse_sql_scripts
from src.analyzer.handlers import (
    AnalyzeHandler,
    ClusterHandler,
    CodeAnalysisHandler,
    FetchHandler,
    PreprocessHandler,
    ReportHandler,
    ReuseHandler,
    ReviewHandler,
    StandardsHandler,
)
from src.analyzer.image_evidence import ImageEvidenceExtractor
from src.analyzer.introduce_diff import (
    INTRODUCE_STATUS_DEGRADED,
    IntroduceDiffOutcome,
)
from src.analyzer.introduce_infer import (
    apply_inference,
    infer_introduce_task_no,
    infer_repo_path,
    task_commits_for_infer,
)
from src.analyzer.llm_provider import create_llm_provider
from src.analyzer.pipeline_assembly import (
    CloseLifecycleMixin,
    HandlerAssemblyMixin,
    ResourceFactoryMixin,
)
from src.analyzer.pipeline_cluster import ClusterMixin
from src.analyzer.pipeline_models import (
    STAGE_ANALYSIS,
    STAGE_CODE_CHANGE,
    STAGE_DEGRADED,
    STAGE_DELPHI_REVIEW,
    STAGE_FAILED,
    STAGE_FETCH,
    STAGE_INTRODUCE_DIFF,
    STAGE_NO_MATERIAL,
    STAGE_PREPROCESS,
    STAGE_RULES,
    STAGE_SQL_EVIDENCE,
    STAGE_STANDARDS_MATCH,
    STAGE_SUCCESS,
    PipelineConfig,
    PipelineResult,
    analysis_payload,
)
from src.analyzer.pipeline_models import (
    _deep_root_cause_dicts as _deep_root_cause_dicts,
)
from src.analyzer.pipeline_report import ReportMixin
from src.analyzer.pipeline_sql_evidence import (
    _collect_related_nos,
    _fetch_trunk_items,
    _inject_sql_evidence_segment,
    _is_new_no,
    _iter_related_nos,
    _probe_relationship_level,
    _record_relationship_error,
    _related_no_of,
    _related_task_list,
    _sql_evidence_text,
    _SqlProber,
    _warn_sql_ready_signal,
)
from src.analyzer.pipeline_stage_status import (
    _exception_summary,
    _log_review_failure,
    _record_unexpected_failure,
    _review_stage_outcome,
    aggregate_stage_status,
)
from src.analyzer.review import ConclusionReviewer, DelphiViolationReviewer
from src.config.manager import ConfigManager
from src.core.models import DegradationNote
from src.core.preprocess_models import ProcessedTask
from src.core.task_models import TaskInfo
from src.preprocessor.processor import DataPreprocessor
from src.rules.engine import RulesEngine
from src.utils.logger import use_correlation_id

if TYPE_CHECKING:
    # 仅用于 __init__ 里的属性注解：函数体内 `self.x: T = ...` 的注解运行时不求值，
    # 而本类已不再在运行时构造 RootCauseAnalyzer（实现搬进 AnalyzeHandler）。
    from src.analysis.code_change_analyzer import CodeChangeAnalyzer
    from src.analysis.standards_matcher import StandardsMatcher
    from src.analysis.violation_detector import ViolationDetector
    from src.analyzer.labeling import LabelGenerator
    from src.analyzer.reasoning import RootCauseAnalyzer
    from src.api.client import APIClient
    from src.cache.manager import CacheManager
    from src.clustering.analyzer import ClusterAnalyzer
    from src.embedding.generator import EmbeddingGenerator
    from src.report.generator import ReportGenerator


class AnalysisPipeline(
    ReportMixin,
    ClusterMixin,
    ResourceFactoryMixin,
    HandlerAssemblyMixin,
    CloseLifecycleMixin,
):
    """Orchestrates the complete fault analysis pipeline."""

    def __init__(
        self,
        config: ConfigManager,
        pipeline_config: PipelineConfig | None = None,
    ):
        self._config = config
        self._pipeline_config = pipeline_config or PipelineConfig()

        self._api_client: APIClient | None = None
        self._cache_manager: CacheManager | None = None
        self._embedding_generator: EmbeddingGenerator | None = None
        self._llm_providers: list[Any] = []
        self._cluster_analyzer: ClusterAnalyzer | None = None
        self._preprocessor = DataPreprocessor()
        self._image_evidence_extractor = ImageEvidenceExtractor()
        self._label_generator: LabelGenerator | None = None
        self._root_cause_analyzer: RootCauseAnalyzer | None = None
        self._deep_root_cause_analyzer: DeepRootCauseAnalyzer | None = None
        self._rules_engine = RulesEngine()
        self._code_change_analyzer: CodeChangeAnalyzer | None = None
        self._violation_detector: ViolationDetector | None = None
        self._standards_matcher: StandardsMatcher | None = None
        self._report_generator: ReportGenerator | None = None
        self._delphi_reviewer: DelphiViolationReviewer | None = None
        self._conclusion_reviewer: ConclusionReviewer | None = None
        # #13 收口：步骤实现住在 handlers/*，本类只做编排与依赖装配。
        # 各 handler 懒建（建 handler 不该触发任何 IO）。
        self._fetch_handler: FetchHandler | None = None
        self._preprocess_handler: PreprocessHandler | None = None
        self._cluster_handler: ClusterHandler | None = None
        self._code_analysis_handler: CodeAnalysisHandler | None = None
        self._reuse_handler: ReuseHandler | None = None
        self._review_handler: ReviewHandler | None = None
        self._standards_handler: StandardsHandler | None = None
        self._analyze_handler: AnalyzeHandler | None = None
        self._report_handler: ReportHandler | None = None

    # ------------------------------------------------------------------
    # 搬去 pipeline_stage_status / pipeline_sql_evidence 的既有方法（函数体住
    # 新模块）：这里只留别名，`self.xxx` / `cls.xxx` 调用面、
    # `AnalysisPipeline._exception_summary` 这类类级调用面与既有测试注入点
    # 全部不变。
    # ------------------------------------------------------------------
    _record_unexpected_failure = _record_unexpected_failure
    _review_stage_outcome = staticmethod(_review_stage_outcome)
    _log_review_failure = _log_review_failure
    _exception_summary = staticmethod(_exception_summary)
    _warn_sql_ready_signal = staticmethod(_warn_sql_ready_signal)
    _record_relationship_error = _record_relationship_error
    _related_task_list = staticmethod(_related_task_list)
    _related_no_of = staticmethod(_related_no_of)
    _iter_related_nos = classmethod(_iter_related_nos)
    _collect_related_nos = classmethod(_collect_related_nos)
    _is_new_no = staticmethod(_is_new_no)
    _fetch_trunk_items = _fetch_trunk_items
    _probe_relationship_level = _probe_relationship_level
    _sql_evidence_text = _sql_evidence_text
    _inject_sql_evidence_segment = _inject_sql_evidence_segment

    async def __aenter__(self) -> "AnalysisPipeline":
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: object,
    ) -> None:
        await self.close()

    def _create_llm_provider(self, config: Any) -> Any:
        """Create and track an LLM provider owned by this pipeline."""
        provider = create_llm_provider(config)
        if provider is not None:
            self._llm_providers.append(provider)
        return provider

    async def run_single(
        self,
        task_id: int,
        *,
        incident_context: dict[str, Any] | None = None,
        sql_task_no: str | None = None,
    ) -> PipelineResult:
        """Run analysis pipeline for a single task.

        记录处理耗时（不含 LLM 调用延迟），满足非功能需求
        "单个故障单处理时间 < 30 秒"的可度量性要求。

        incident_context（S6, design.md §5）：复盘文件附带的关联 Incident
        信息（urId 单条元数据），双链路条件化注入；None 时分析行为不变。
        sql_task_no（#51）：SQL 脚本取数的单号覆盖（CLI --sql-task-no），
        三级回退链全空时人工指定单号重查；None 时走默认回退链。
        """
        import time

        result = PipelineResult(task_id=task_id)
        start_time = time.perf_counter()

        # #12：一次执行一个 correlation_id，本次执行内所有模块的日志都带上它（机制见
        # src/utils/logger.py 的 contextvar + patcher）。外层已绑定时继承不重置——
        # run_batch / job worker 才是"一次执行"的所有者，内层自造 id 会把链路切碎。
        with use_correlation_id():
            try:
                # ---- fetch（必需阶段）：失败走既有 exit 1/2 路径，不落盘产物 ----
                task_data = await self._run_fetch_stage(result, task_id)
                if task_data is None:
                    return result

                # ---- preprocess（必需阶段）----
                preprocessed = await self._run_preprocess_stage(task_data, result)

                # ---- 辅助阶段：code_change → sql_evidence（顺序有意义，见各自docstring）----
                await self._run_code_change_stage(task_data, result)
                await self._run_sql_evidence_stage(task_data, result, sql_task_no)

                # ---- analysis（必需阶段）：失败冒泡走既有 exit 1 路径 ----
                await self._run_analysis_stage(task_data, preprocessed, result, incident_context)

                # ---- 结论域复审 → 规范匹配 → 改进建议 → 规则 → 违规域复审 ----
                await self._run_review_and_rules_stages(task_data, result)

                self._generate_result_report(task_data, preprocessed, result)
                # #67 写侧落库：run_single 是 single/batch/reuse 的共同收尾点，
                # 分析产物在这里进 cache.db 的 analysis 表，report generate 才有得读。
                self._persist_analysis(result)

            except Exception as error:  # noqa: BLE001 编排兜底：任一步失败都要产出 result（对外契约是"永不抛异常"）
                self._record_unexpected_failure(result, task_id, error)

            finally:
                result.processing_time = time.perf_counter() - start_time

        return result

    def _persist_analysis(self, result: PipelineResult) -> None:
        """把分析产物落 cache.db 的 analysis 表（#67 方案 A，design.md §3.2）。

        门：use_cache 为真（`--no-cache` = 完全不碰缓存，含写——语义在 CLI help
        与 ARCHITECTURE.md 声明）、结果无 error、payload 有实质内容。
        写失败**降级不中断**：分析已成功，落库失败只经 warning 显式登记
        （日志必含 task_id 与异常类型，供 correlation_id 串联排查），
        对齐 #32 的降级纪律：显式说明，不靠日志反推。
        """
        if not self._pipeline_config.use_cache or result.error:
            return
        payload = analysis_payload(result)
        if not payload:
            return
        try:
            self._get_cache_manager().save_analysis(result.task_id, payload)
        except Exception as exc:  # noqa: BLE001 落库降级必须兜住全部写故障面（序列化/存储层），不得吞掉已成功的分析
            logger.bind(task_id=result.task_id).warning(
                "分析产物落库失败（已降级，报告链路将读不到本单分析结果）| task_id={} | {}",
                result.task_id,
                type(exc).__name__,
            )

    async def _run_fetch_stage(self, result: PipelineResult, task_id: int) -> TaskInfo | None:
        """fetch（必需阶段）：取不到数据即标记 failed 并返回 None（**不落盘产物**）。

        ⚠️ 用入参 `task_id`，不用 `result.task_id`——两者此刻虽然相等，
        但取数口径必须锚在调用方给的单号上。
        """
        task_data = await self._fetch_task_data(task_id)
        if not task_data:
            result.error = f"Task {task_id} not found"
            result.stage_status[STAGE_FETCH] = STAGE_FAILED
            return None
        result.stage_status[STAGE_FETCH] = STAGE_SUCCESS
        return task_data

    async def _run_preprocess_stage(
        self, task_data: TaskInfo, result: PipelineResult
    ) -> ProcessedTask:
        """preprocess（必需阶段）：异常**不局部吞**（下游全依赖它）。

        降级（如图片读图失败）经 degradations 通道在这里映射为 degraded。
        """
        before = len(result.degradations)
        preprocessed = await self._prepare_task_data(task_data, result)
        result.stage_status[STAGE_PREPROCESS] = (
            STAGE_DEGRADED if len(result.degradations) > before else STAGE_SUCCESS
        )
        return preprocessed

    async def _run_analysis_stage(
        self,
        task_data: TaskInfo,
        preprocessed: ProcessedTask,
        result: PipelineResult,
        incident_context: dict[str, Any] | None,
    ) -> None:
        """analysis（必需阶段）：异常只标 failed 后**原样上抛**，由顶层兜底记录。"""
        before = len(result.degradations)
        try:
            await self._analyze_with_llm(
                task_data, preprocessed, result, incident_context=incident_context
            )
        except Exception:  # noqa: BLE001 必需阶段仅标记 failed 后原样上抛，掩蔽与定位仍由顶层兜底负责
            result.stage_status[STAGE_ANALYSIS] = STAGE_FAILED
            raise
        result.stage_status[STAGE_ANALYSIS] = (
            STAGE_DEGRADED if len(result.degradations) > before else STAGE_SUCCESS
        )

    async def _run_code_change_stage(self, task_data: TaskInfo, result: PipelineResult) -> None:
        """code_change（辅助阶段）：无异常但无产物 ⇒ no_material。"""
        await self._run_aux_stage(
            result, STAGE_CODE_CHANGE, lambda: self._analyze_code_changes(task_data, result)
        )
        if result.stage_status[STAGE_CODE_CHANGE] != STAGE_FAILED and (
            result.code_change_analysis is None
        ):
            result.stage_status[STAGE_CODE_CHANGE] = STAGE_NO_MATERIAL

    async def _run_sql_evidence_stage(
        self, task_data: TaskInfo, result: PipelineResult, sql_task_no: str | None
    ) -> None:
        """sql_evidence（辅助阶段，#51）：三级回退取数 + 确定性解析。

        编排在 code_change 之后、analysis 之前（设计 R-4）——analysis 的
        prompt 注入要吃 sql_change_summary / 脚本原文，必须先就绪。
        """
        await self._run_aux_stage(
            result,
            STAGE_SQL_EVIDENCE,
            lambda: self._collect_sql_evidence(task_data, result, sql_task_no),
        )
        if result.stage_status[STAGE_SQL_EVIDENCE] == STAGE_SUCCESS and (
            result.sql_change_summary is None
        ):
            # R-3：三级全空（无异常）→ 产物空 ⇒ no_material；异常路径已
            # 落 degraded（degradations + probe_chain 留痕），保持不动。
            result.stage_status[STAGE_SQL_EVIDENCE] = STAGE_NO_MATERIAL
        if result.sql_change_summary is None:
            self._warn_sql_ready_signal(result, result.task_id)

    async def _run_review_and_rules_stages(
        self, task_data: TaskInfo, result: PipelineResult
    ) -> None:
        """复审 + 规范匹配 + 规则 + 违规域复审 + 改进建议。

        顺序即依赖：结论域复审在**前**——被撤销的复盘结论不再传导至规范匹配与
        改进建议（两者读 result.root_causes）；违规域复审在**后**——它要吃规则
        初筛的候选，而改进建议必须读**复审后**的 result.violations（#92：旧顺序
        会把 Delphi 已撤销的误报写进改进建议的规则证据）。两域状态最后聚合到
        delphi_review 一键。
        """
        conclusion_stage = await self._run_conclusion_review_stage(task_data, result)
        await self._run_standards_stage(task_data, result)
        await self._run_rules_stage(task_data, result)
        violation_stage = await self._run_violation_review_stage(task_data, result)
        self._generate_improvements(result)
        result.stage_status[STAGE_DELPHI_REVIEW] = aggregate_stage_status(
            [conclusion_stage, violation_stage]
        )

    async def _run_standards_stage(self, task_data: TaskInfo, result: PipelineResult) -> None:
        """规范匹配（辅助阶段）：配置关闭时直接标 no_material，不发起任何调用。"""
        if not self._pipeline_config.match_standards:
            result.stage_status[STAGE_STANDARDS_MATCH] = STAGE_NO_MATERIAL
            return
        await self._run_aux_stage(
            result, STAGE_STANDARDS_MATCH, lambda: self._match_standards(task_data, result)
        )

    async def _run_rules_stage(self, task_data: TaskInfo, result: PipelineResult) -> None:
        """规则检查（辅助阶段）：配置关闭时直接标 no_material，不发起任何调用。"""
        if not self._pipeline_config.check_rules:
            result.stage_status[STAGE_RULES] = STAGE_NO_MATERIAL
            return
        await self._run_aux_stage(
            result, STAGE_RULES, lambda: self._apply_rule_checks(task_data, result)
        )

    async def _run_aux_stage(
        self, result: PipelineResult, name: str, step: Callable[[], Any]
    ) -> None:
        """辅助阶段（rules/code_change/standards_match）的边界采集（#26 REQ-3）。

        约束（技术评审 R2 major）：异常在边界**局部捕获**只记 `failed`，不得冒泡至
        run_single 顶层兜底——否则整个 run_single 变 error、产物不落盘，而辅助阶段
        缺席本应只是"产物照出 + 状态标注 + exit 0"。
        成功路径按"边界内是否新增 degradations"映射 degraded/success，与降级登记
        通道（#32）天然一致。
        """
        before = len(result.degradations)
        try:
            outcome = step()
            if isawaitable(outcome):
                await outcome
        except Exception as error:  # noqa: BLE001 与顶层兜底同纪律：只记类别不透传消息
            logger.bind(
                task_id=result.task_id,
                stage=name,
                exception_type=type(error).__name__,
            ).warning("Aux stage failed | stage={}", name)
            result.stage_status[name] = STAGE_FAILED
            return
        result.stage_status[name] = (
            STAGE_DEGRADED if len(result.degradations) > before else STAGE_SUCCESS
        )

    async def _collect_sql_evidence(
        self,
        task_data: TaskInfo,
        result: PipelineResult,
        sql_task_no_override: str | None,
    ) -> None:
        """sql_evidence 取数（#51）：三级回退链，全部异常在 step 内消化（设计 R-3）。

        机制约定：取数异常在此**捕获并登记** DegradationNote + probe_chain(error)
        后**正常返回**——借 `_run_aux_stage` 的 degradations 增量分支落 degraded，
        绝不让异常穿透成 failed（AC-3 三态映射依赖此约定）。 Unexpected 非取数
        异常（如解析器 bug）仍由 aux 边界兜成 failed，属编排缺陷信号。

        三级链（走查定稿，命中即止）：①故障单号（CLI --sql-task-no 覆盖）
        ②引入单号（introduce_task_no 可解析时）③主从单关系解析
        （main-trunk-list → 关联单号再查 /sql，上限 3 个）。命中后跳过的后续级
        补 `skipped` 留痕——probe_chain 恒保三级完整、顺序恒为探查顺序（审计可辨）。

        第③级方向语义说明（R-1 遗留）：relatedTaskList 为主从单列表（排除自身），
        契约未给可靠"引入向"字段——关联单逐一探查，脚本归属以 probe_chain 的
        request 单号为准；方向字段以真实响应核验后再收窄（契约文档 _note 已声明）。
        """
        prober = _SqlProber(self, result)
        fault_no = sql_task_no_override or str(result.task_id)
        hit = await self._run_sql_fallback_chain(prober, fault_no, task_data, result)
        prober.fill_skipped_levels(hit)
        self._finalize_sql_evidence(result)

    async def _run_sql_fallback_chain(
        self,
        prober: "_SqlProber",
        fault_no: str,
        task_data: TaskInfo,
        result: PipelineResult,
    ) -> bool:
        """三级回退链：①故障单号 → ②引入单号 → ③主从单关系（命中即止）。"""
        introduce_no = (task_data.introduce_task_no or "").strip()
        hit = await prober.probe("fault", fault_no)
        if hit:
            return True
        hit = await prober.try_introduce_level(introduce_no, fault_no)
        if hit:
            return True
        return await self._probe_relationship_level(fault_no, introduce_no, result, prober.probe)

    @staticmethod
    def _finalize_sql_evidence(result: PipelineResult) -> None:
        """有脚本才解析摘要；无脚本时 summary 保持 None（由阶段状态标 no_material）。"""
        if not result.sql_scripts:
            return
        result.sql_change_summary = parse_sql_scripts(result.sql_scripts)

    async def _run_conclusion_review_stage(
        self, task_data: TaskInfo, result: PipelineResult
    ) -> str:
        """结论域 Delphi 复审的阶段状态（#26 REQ-3）。取值映射：

        - 结论复用自主单（reused_from 在案）⇒ no_material（本次未消耗复审，
          复审状态已随复用继承）；
        - 无结论 ⇒ no_material；复审器未启用/无凭据（outcome None）⇒ degraded；
        - 正常跑完按 degradations 增量映射；异常 ⇒ failed（局部捕获不冒泡）。
        """
        if (result.conclusion_review or {}).get("reused_from"):
            return STAGE_NO_MATERIAL
        has_conclusions = bool(result.root_causes)
        before = len(result.degradations)
        try:
            await self._review_conclusions_with_delphi(task_data, result)
        except Exception as error:  # noqa: BLE001 可选降级：复审缺席只记 failed，产物照出由 stage_status 说话
            return self._log_review_failure(result, "conclusions", error)
        return self._review_stage_outcome(
            has_material=has_conclusions,
            produced=result.conclusion_review,
            before=before,
            result=result,
        )

    async def _run_violation_review_stage(self, task_data: TaskInfo, result: PipelineResult) -> str:
        """违规域 Delphi 复审的阶段状态（#26 REQ-3）。取值映射与结论域对称：

        无初筛候选 ⇒ no_material；复审器未启用/无凭据 ⇒ degraded；
        正常跑完按 degradations 增量映射；异常 ⇒ failed（局部捕获不冒泡）。
        """
        has_candidates = bool(result.violations)
        before = len(result.degradations)
        try:
            await self._review_violations_with_delphi(task_data, result)
        except Exception as error:  # noqa: BLE001 可选降级：复审缺席只记 failed，产物照出由 stage_status 说话
            return self._log_review_failure(result, "violations", error)
        return self._review_stage_outcome(
            has_material=has_candidates,
            produced=result.delphi_review,
            before=before,
            result=result,
        )

    async def _fetch_task_data(self, task_id: int) -> TaskInfo | None:
        """Fetch task data from API or cache."""
        return await self._fetch_task(task_id)

    async def _prepare_task_data(
        self, task_data: TaskInfo, result: PipelineResult
    ) -> ProcessedTask:
        """Prepare task data by converting to dict and preprocessing.

        编排顺序即契约：先落 `task_data`，再预处理，再注入图片证据，最后把
        含证据段的 preprocessed 展平落盘——顺序颠倒会让 `result.preprocessed`
        少掉 image_evidence 段而 `result.image_evidence` 却有内容。
        """
        handler = self._get_preprocess_handler()
        result.task_data = task_data.model_dump()
        preprocessed = handler.process(task_data)
        # 图片证据增强：若有占位符图片，下载 + 视觉读图，追加为 image_evidence segment
        # （降级登记通道随行：读图失败必须进 result.degradations，否则产物里
        # "没传截图"与"读图挂了"完全同形）
        result.image_evidence = await self._enrich_with_image_evidence(
            task_data, preprocessed, result.degradations
        )
        result.preprocessed = handler.to_result_dict(preprocessed)
        return preprocessed

    async def _enrich_with_image_evidence(
        self,
        task_data: TaskInfo,
        preprocessed: ProcessedTask,
        degradations: list[Any] | None = None,
    ) -> str:
        """下载并读取占位符图片，把图片证据追加为 segment（实现住在 PreprocessHandler）。

        无占位符图片或提取失败时返回空串，不影响主分析流程；后者会登记降级（#32）。
        """
        return await self._get_preprocess_handler().enrich_with_image_evidence(
            task_data, preprocessed, degradations
        )

    async def _run_labeling(
        self, task_dict: dict[str, Any], preprocessed: ProcessedTask, result: PipelineResult
    ) -> None:
        """标签生成（可配置开关）。

        **标签为空必须登记降级**（2026-10-27 实测缺陷）：`analysis` 阶段的
        degraded/success 判定通道是"该阶段边界内是否新增 degradations"，
        而这里原先只是 `result.labels = ...` —— LLM 偶发返回空标签/解析失败时
        （`LabelGenerator` 的 `_parse_failure` 会返回 `labels=[]` 且**不抛异常**），
        什么都没登记 ⇒ 阶段标 success、`degradations` 为空 ⇒ 产物看起来一切正常，
        实际标签是空的。同一单号连跑三次得到 6/3/0 个标签，而三次都报 success。

        产物静默残缺比报错更危险：复盘会前拿到的材料看起来完整，实际少了标签。
        所以空标签一律登记缺口，让 `analysis` 落到 degraded、让 `degradations`
        写明"本次没有标签"，与 sql_evidence / 代码变更等通道同一口径。
        """
        if not self._pipeline_config.generate_labels:
            return
        result.labels = await self._generate_labels(task_dict, preprocessed)
        if not result.labels:
            result.degradations.append(
                DegradationNote(
                    step="analysis.labeling",
                    reason="LLM 标签生成未产出任何标签（响应为空或格式无法解析）",
                    impact="智能标签缺失，故障归因需人工补充",
                )
            )

    async def _run_root_cause_chain(
        self,
        task_dict: dict[str, Any],
        preprocessed: ProcessedTask,
        result: PipelineResult,
        introduce_diff: str,
        incident_context: dict[str, Any] | None,
    ) -> None:
        """普通根因 → 深度根因（两条链各自可配开关，深度链依赖普通链的结论）。

        **根因为空必须登记降级**（与 `_run_labeling` 同一缺陷形态，2026-10-27
        端到端对比时实测到）：`RootCauseGenerator._analyze_with_retry` 重试 2 次后
        仍拿不到 root_causes 时**不抛异常**，静默返回空结果；这里原先只做
        `result.root_causes = ...`，什么都没登记 ⇒ `analysis` 标 success、
        degradations 为空 ⇒ 产物看起来正常，实际一条根因都没有。

        实测现场（3 模型 × 6 单号端到端）：`12034581`(deepseek) 与
        `12049314`(qwen3.8-flash) 都出现根因=0 而 stage_status.analysis=success。
        """
        if self._pipeline_config.analyze_root_cause:
            result.root_causes = await self._analyze_root_cause(
                task_dict,
                preprocessed,
                introduce_task_diff=introduce_diff,
                incident_context=incident_context,
            )
            if not result.root_causes:
                result.degradations.append(
                    DegradationNote(
                        step="analysis.root_cause",
                        reason="LLM 根因分析未产出任何根因（响应为空或格式无法解析，已重试仍失败）",
                        impact="根因结论缺失，复盘需人工补充",
                    )
                )
        await self._run_deep_root_cause(task_dict, result, introduce_diff, incident_context)

    async def _run_deep_root_cause(
        self,
        task_dict: dict[str, Any],
        result: PipelineResult,
        introduce_diff: str,
        incident_context: dict[str, Any] | None,
    ) -> None:
        """深度根因（可配开关）：传入普通根因结论作为事实锚点。

        锚点存在的理由：基于代码 diff，防止深度链路仅凭描述文本脑补机制概念。
        """
        if not self._pipeline_config.analyze_root_cause_deep:
            return
        result.deep_root_causes = await self._analyze_root_cause_deep(
            task_dict,
            prior_root_causes=result.root_causes,
            introduce_task_diff=introduce_diff,
            incident_context=incident_context,
            degradations=result.degradations,
        )

    async def _analyze_with_llm(
        self,
        task_data: TaskInfo,
        preprocessed: ProcessedTask,
        result: PipelineResult,
        incident_context: dict[str, Any] | None = None,
    ) -> None:
        """Perform LLM-based analysis if configured."""
        if not self._pipeline_config.use_llm:
            return
        task_dict = task_data.model_dump()
        # #51：脚本证据段注入 segments（R-8 注入点 = build_segment_details），
        # reasoning 与 labeling 两条 prompt 链路经同一份 segments 吃到；
        # sql_scripts 为空（含取数失败/全空）时为空串 → 不注入空段。
        self._inject_sql_evidence_segment(preprocessed, result)
        # 引入单号缺失时先用本地 git 仓库做 blame 推断（AI 辅助查找），
        # 推断成功才回填，平台已回显值永远优先。
        await asyncio.to_thread(self._try_infer_introduce_task_no, task_dict)
        # 引入单 diff 拉取一次，普通/深度两条根因链路共用（#91：结果带 status/reason，
        # 取不到时登记 degradations + stage_status，不再静默空串）
        introduce = await self._fetch_introduce_task_diff(task_dict)
        self._record_introduce_diff_outcome(result, introduce)

        await self._run_labeling(task_dict, preprocessed, result)

        # 重复单结论复用：识别命中即跳过根因 LLM 链路（结论与复审状态
        # 整体取自主单，保证重复单复盘结论一致）
        if await self._try_reuse_related_conclusion(task_dict, result):
            return
        await self._run_root_cause_chain(
            task_dict, preprocessed, result, introduce.text, incident_context
        )

    @staticmethod
    def _record_introduce_diff_outcome(
        result: PipelineResult, outcome: IntroduceDiffOutcome
    ) -> None:
        """引入侧证据的留痕：阶段状态恒记，degraded 时补一条降级登记（#91）。"""
        result.stage_status[STAGE_INTRODUCE_DIFF] = outcome.status
        if outcome.status != INTRODUCE_STATUS_DEGRADED:
            return
        result.degradations.append(
            DegradationNote(
                step="analysis.introduce_diff",
                reason=outcome.reason or "未取到引入侧代码变更",
                impact="缺陷引入侧代码证据缺失，根因结论仅基于修复动作",
            )
        )

    async def _try_reuse_related_conclusion(
        self, task_dict: dict[str, Any], result: PipelineResult
    ) -> bool:
        """重复单结论复用：命中即跳过根因 LLM（识别与裁决实现住在 ReuseHandler）。

        本方法只保留两处编排判断：灰度开关关掉就整步跳过、复用记录写回哪几个字段。
        """
        if not self._pipeline_config.reuse_related_conclusion:
            return False
        reused = await self._get_reuse_handler().try_reuse(
            task_dict,
            conclusion_provider=self._pipeline_config.related_conclusion_provider,
            issue_no_provider=self._pipeline_config.issue_no_provider,
        )
        if reused is None:
            return False
        result.root_causes = reused["root_causes"]
        result.improvements = reused["improvements"]  # 随结论复用，防旧建议脱节
        result.conclusion_review = reused["conclusion_review"]
        if reused.get("deep_root_causes"):
            result.deep_root_causes = reused["deep_root_causes"]
        return True

    async def _llm_diff_analysis(
        self, commits_data: Any, handler: Any, result: PipelineResult
    ) -> str:
        """LLM 语义分析（异步）：仅当启用 LLM 且**有原始 diff** 时执行。

        门槛**与初筛分开**（#29）：LLM 看的是原始 diff（含删除行），它要区分
        "删除代码"与"移入条件分支"；初筛看的是新增行（见 `_merge_violations`）。
        两者曾共用 `all_diff_content`，于是"删除引入的故障"从未被 LLM 看过一眼。
        """
        if not self._pipeline_config.use_llm:
            return ""
        if not handler.has_raw_diff(commits_data):
            return ""
        return await self._llm_analyze_code_diff(commits_data, result.degradations)

    def _merge_violations(
        self, all_diff_content: str, task_data: TaskInfo, result: PipelineResult
    ) -> None:
        """Java 规范违规检测结果并入 `result.violations`（仅在有新增行时才跑）。

        ⚠️ `result.violations = []` 之后又读 `existing = result.violations` 恒为 `[]`，
        这是**既有行为**（等价改造不顺手改语义）；保留原样并在测试变更时再评估。
        """
        if not all_diff_content:
            return
        violation_violations = self._detect_violations(all_diff_content, task_data)
        result.violations = []
        if violation_violations:
            existing = result.violations or []
            result.violations = existing + violation_violations

    async def _analyze_code_changes(self, task_data: TaskInfo, result: PipelineResult) -> None:
        """分析代码变更（diff分析、模式检测、规范检查、LLM语义分析）。

        本方法只保留**编排**：该不该做、按什么顺序做、结果怎么并入 `PipelineResult`；
        每步的算法住在 `CodeAnalysisHandler`（#13 收口③）。

        业务规则 1：只有标记为有代码变更（is_commit_code=Y）或存在 commits 的
        故障单才进行违规检测。is_commit_code 字段未填充时（默认 'N'），
        降级为检查 development.commits 是否存在，保证向后兼容。

        LLM 分析与违规初筛走 `self._llm_analyze_code_diff` / `self._detect_violations`
        而不是 handler 直调：这两个方法名是既有测试的注入点。
        """
        handler = self._get_code_analysis_handler()
        if not handler.has_code_changes(task_data):
            return

        commits_data = handler.build_commits_data(task_data)
        # 只保留新增行：删除行/上下文行是历史或被移除代码，
        # 混入违规检测会把它们误判为本次引入（见 900001 误报）
        all_diff_content = handler.collect_diff_content(task_data)

        llm_analysis = await self._llm_diff_analysis(commits_data, handler, result)
        result.code_change_analysis = handler.build_analysis(commits_data, llm_analysis)
        self._record_excluded_diff_degradation(result, commits_data)
        self._merge_violations(all_diff_content, task_data, result)

    @staticmethod
    def _record_excluded_diff_degradation(
        result: PipelineResult, commits_data: list[dict[str, Any]]
    ) -> None:
        """全部文件 diff 不可信时登记降级（#84）。

        client 已把不可信文件的 diff 置空（假删除不再进分析）；这里补上"产物侧
        说明"，否则读者只看到 diff_stats 为 0，会误以为本次没有代码变更。
        """
        handler = CodeAnalysisHandler
        excluded = handler.unreliable_diff_files(commits_data)
        if not excluded or handler.has_raw_diff(commits_data):
            return
        result.degradations.append(
            DegradationNote(
                step="code_analysis.diff_unreliable",
                reason=(
                    f"{len(excluded)} 个文件 diff 不可信"
                    "（operType=modify 但 latestContent 为空），已从代码分析中排除"
                ),
                impact="这些文件未进入 diff 统计、违规初筛与 LLM 代码语义分析，代码结论需人工核对",
            )
        )

    async def _review_violations_with_delphi(
        self, task_data: TaskInfo, result: PipelineResult
    ) -> None:
        """Delphi 复审违规初筛候选（裁决实现住在 ReviewHandler）。

        本方法只保留两处编排判断：没有候选就不必建复审器、复审结果写回哪两个字段。
        """
        violations = result.violations or []
        if not violations:
            return
        outcome = await self._get_review_handler().review_violations(
            task_data.model_dump(mode="json"), violations
        )
        if outcome is None:  # 复审器未启用/无凭据：保守保留全部候选
            return
        result.violations, result.delphi_review = outcome

    def _get_delphi_reviewer(self) -> DelphiViolationReviewer | None:
        """懒创建 Delphi 复审器（未启用、`--no-llm` 或无 LLM 凭据时返回 None）。

        `use_llm` 必须在**执行侧**也判（#76）：入口把"本次不跑复审"算成
        `delphi_was_skipped(config, use_llm=...)`，这里若只看 `review.enabled`
        与 key，`.env` 配了 key 时 `--no-llm` 照旧会真跑复审——产物里
        `delphi_review` 非 null，degradations 却说"未执行"，两处口径分叉。
        """
        if self._delphi_reviewer is None:
            app_config = self._config.get_config()
            review_config = app_config.review
            llm_config = app_config.llm
            if (
                not self._pipeline_config.use_llm
                or not review_config.enabled
                or not llm_config.api_key
            ):
                return None
            reviewer = DelphiViolationReviewer(llm_config, review_config)
            self._llm_providers.extend(reviewer.providers)
            self._delphi_reviewer = reviewer
        return self._delphi_reviewer

    def _conclusions_for_review(self, result: PipelineResult) -> list[Any]:
        """可以送去复审判的结论；返回空列表即"跳过复审"。

        两条例外都在这里判：
        - 结论复用自主单（reused_from 审计在案）⇒ 复审状态一并继承，不重复消耗配额；
        - 没有结论 ⇒ 无材料可审。
        """
        if (result.conclusion_review or {}).get("reused_from"):
            return []
        return result.root_causes or []

    async def _review_conclusions_with_delphi(
        self, task_data: TaskInfo, result: PipelineResult
    ) -> None:
        """结论域 Delphi 复审（裁决与标注实现住在 ReviewHandler）。

        本方法保留的是三条编排判断：复用自主单的结论其复审状态已一并继承、
        没有结论就不必建复审器、裁决结果写回哪两个字段。
        """
        conclusions = self._conclusions_for_review(result)
        if not conclusions:
            return
        outcome = await self._get_review_handler().review_conclusions(
            task_data.model_dump(mode="json"),
            conclusions,
            image_evidence=result.image_evidence,
            has_deep_conclusions=bool(result.deep_root_causes),
            # #51：数据库脚本证据段透传进复审材料（无脚本时为空串=不注入空段）
            sql_evidence=self._sql_evidence_text(result),
        )
        if outcome is None:  # 复审器未启用/无凭据：结论原样保留
            return
        result.root_causes, result.conclusion_review = outcome

    def _get_conclusion_reviewer(self) -> ConclusionReviewer | None:
        """懒创建结论域复审器（未启用、`--no-llm` 或无 LLM 凭据时返回 None）。

        同 `_get_delphi_reviewer`：`use_llm` 是执行侧判据（#76），不能只在入口文案里判。
        """
        if self._conclusion_reviewer is None:
            app_config = self._config.get_config()
            conclusion_config = app_config.review.conclusion_review
            llm_config = app_config.llm
            if (
                not self._pipeline_config.use_llm
                or not conclusion_config.enabled
                or not llm_config.api_key
            ):
                return None
            reviewer = ConclusionReviewer(llm_config, conclusion_config)
            self._llm_providers.extend(reviewer.providers)
            self._conclusion_reviewer = reviewer
        return self._conclusion_reviewer

    async def _match_standards(self, task_data: TaskInfo, result: PipelineResult) -> None:
        """将分析结论与研发规范库做语义匹配（实现住在 StandardsHandler）。

        本方法保留三处编排判断：开关关掉整步跳过、命中结果写回哪个字段
        （无命中时不覆写，保留复用/上游已有的匹配记录）、以及**成因写回**。
        最后一条是 #64 的关键：`match_standards` 关闭时 `standards_match_mode`
        必须留在 `None`（报告据此不渲染该节）；跑过就必须非 `None`，即使没命中。
        """
        if not self._pipeline_config.match_standards:
            return

        matches, mode = await self._get_standards_handler().match(
            task_data,
            labels=result.labels,
            root_causes=result.root_causes,
            code_change_analysis=result.code_change_analysis,
        )
        result.standards_match_mode = mode
        if matches:
            result.standard_matches = matches

    def _build_standards_query(self, task_data: TaskInfo, result: PipelineResult) -> str:
        """构造规范匹配查询文本（实现住在 StandardsHandler，本方法留在既有调用面上）。"""
        return self._get_standards_handler().build_query(
            task_data,
            labels=result.labels,
            root_causes=result.root_causes,
            code_change_analysis=result.code_change_analysis,
        )

    @staticmethod
    def _sql_summary_payload(result: PipelineResult) -> dict[str, Any] | None:
        """sql_change_summary 转 JSON 安全 dict（缺失时 None）。

        #73：把数据库脚本证据摘要喂给改进建议生成器——性能/数据库类
        根因据此落到具体索引/SQL 动作，而非"代码审查+静态分析"错配。

        ⚠️ 旧实现写的是 `if result.sql_change_summary`（真值判），这里用 `is None`：
        两者等价的前提是 `SqlChangeSummary`（pydantic BaseModel）未定义
        `__bool__`/`__len__`，任何实例恒为真值——**改那个模型时要回来看这一行**。
        """
        if result.sql_change_summary is None:
            return None
        return result.sql_change_summary.model_dump(mode="json")

    @staticmethod
    def _list_or_empty(value: Any) -> list[Any]:
        """None/假值 → 空列表，否则原值（`x or []` 的命名版，便于在一处统一口径）。"""
        return value or []

    def _improvement_inputs(self, result: PipelineResult) -> dict[str, Any]:
        """组装 `regenerate_improvements` 的入参（空值统一回落为空容器）。"""
        deep = result.deep_root_causes or {}
        return {
            "root_causes": self._list_or_empty(result.root_causes),
            "violations": self._list_or_empty(result.violations),
            # 证据驱动分类（修复核心）：标准匹配 / 标签环节 / 违规 决定类目，
            # 彻底替代对 root_causes[].cause_type 的关键词扫描。
            "standard_matches": self._list_or_empty(result.standard_matches),
            "labels": self._list_or_empty(result.labels),
            "sql_change_summary": self._sql_summary_payload(result),
            # LLM 主驱动措辞（缺省/离线走证据模板兜底）
            "actionable_improvements": self._list_or_empty(deep.get("actionable_improvements")),
        }

    def _generate_improvements(self, result: PipelineResult) -> None:
        """基于当前复盘结论与违规项生成改进建议（GAP G4）。

        组装口径的唯一实现是 `regenerate_improvements`（cause_type 优先、违规
        rule_name 关联 rule_id、top_n=5、"证据不足"类结论不参与映射）。本方法只
        保留两条编排判断：已被复用结论填充过就不覆盖、结果写回哪个字段。
        """
        if result.improvements is not None:
            return
        # 在线增强（DR-002/DR-003）：deep_root_causes 携带 LLM 证据化改进项，
        # 校验通过则作为措施措辞（LLM 主驱动），类目仍由下方标准/标签证据推导。
        result.improvements = regenerate_improvements(self._improvement_inputs(result))

    async def run_batch(
        self,
        task_ids: list[int],
    ) -> list[PipelineResult]:
        """Run analysis pipeline for multiple tasks concurrently."""
        import asyncio

        # #12：批量是**一次**执行——在这里绑定，N 个 run_single 继承同一个 id
        # （单条日志仍带 task_id，两个粒度都查得到）。
        with use_correlation_id():
            semaphore = asyncio.Semaphore(self._pipeline_config.max_concurrency)

            async def run_with_limit(task_id: int) -> PipelineResult:
                async with semaphore:
                    return await self.run_single(task_id)

            results = await asyncio.gather(
                *[run_with_limit(task_id) for task_id in task_ids],
                return_exceptions=False,
            )
            return list(results)

    async def _fetch_task(self, task_id: int) -> TaskInfo | None:
        """Fetch task from API or cache.

        实现住在 FetchHandler（使用 get_full_task 以同时获取代码变更 development
        与生产信息 production）。本方法只是既有调用面（含测试注入点）。
        """
        return await self._get_fetch_handler().fetch_task(task_id)

    async def _generate_labels(
        self,
        task_data: dict[str, Any],
        preprocessed: ProcessedTask,
    ) -> list[dict]:
        """Generate labels for task (implementation: AnalyzeHandler.generate_labels)."""
        return await self._get_analyze_handler().generate_labels(task_data, preprocessed)

    def _try_infer_introduce_task_no(self, task_dict: dict[str, Any]) -> bool:
        """平台未回显引入单号时，用本地 git 仓库做 blame 推断并回填（AI 辅助查找）。

        仓库根由环境变量 `INTRODUCE_REPO_ROOT` 指定，仓库目录按修复提交的
        `repo_url` 末段（去 `.git`）匹配。未配置/目录不存在/无修复提交时静默跳过。
        """
        try:
            repo_path = infer_repo_path(task_dict)
            if repo_path is None:
                logger.debug(
                    "引入单号推断跳过：未配置 INTRODUCE_REPO_ROOT / 仓库不存在 / 无修复提交"
                )
                return False
            inference = infer_introduce_task_no(
                repo_path=repo_path, fix_commits=task_commits_for_infer(task_dict)
            )
            if not inference.task_no:
                logger.info("引入单号未推断出：{}", inference.reason)
                return False
            if not apply_inference(task_dict, inference):
                return False
            logger.info(
                "引入单号由本地 git 推断回填：{}（{}）", inference.task_no, inference.source
            )
            return True
        except Exception as error:  # noqa: BLE001 引入单推断失败不能中断主分析
            logger.debug("引入单号推断异常，已跳过: {}", str(error)[:80])
            return False

    async def _fetch_introduce_task_diff(self, task_data: dict[str, Any]) -> IntroduceDiffOutcome:
        """拉取引入缺陷任务单的代码变更 diff（实现: AnalyzeHandler，带 status/reason）。"""
        return await self._get_analyze_handler().fetch_introduce_task_diff(task_data)

    async def _analyze_root_cause(
        self,
        task_data: dict[str, Any],
        preprocessed: ProcessedTask,
        introduce_task_diff: str = "",
        incident_context: dict[str, Any] | None = None,
    ) -> list[dict]:
        """Analyze root cause for task (implementation: AnalyzeHandler.analyze_root_cause)."""
        return await self._get_analyze_handler().analyze_root_cause(
            task_data,
            preprocessed,
            introduce_task_diff=introduce_task_diff,
            incident_context=incident_context,
        )

    def _convert_api_to_existing_analysis(self, api_data: dict[str, Any]) -> ExistingFaultAnalysis:
        """Convert API response to ExistingFaultAnalysis model.

        映射实现已收敛到 `ExistingFaultAnalysis.from_api_response()`（此前本方法与
        AnalyzeHandler 里那份逐字重复）。
        """
        return ExistingFaultAnalysis.from_api_response(api_data)

    async def _analyze_root_cause_deep(
        self,
        task_data: dict[str, Any],
        prior_root_causes: list[dict[str, Any]] | None = None,
        introduce_task_diff: str = "",
        incident_context: dict[str, Any] | None = None,
        degradations: list[Any] | None = None,
    ) -> dict[str, Any]:
        """Perform enhanced 5-layer root cause analysis.

        实现住在 AnalyzeHandler.analyze_root_cause_deep（唯一一份）。委托后本链路
        才吃到该实现里的"需求-测试传导链证据采集"——该特性此前只存在于 handler 副本，
        pipeline 这份副本从未调用过 fetch_requirement_context（见 #13 收口说明）。

        `degradations` 是 #32 的登记回写通道（证据采集三件套取不到时逐条登记）。
        """
        return await self._get_analyze_handler().analyze_root_cause_deep(
            task_data,
            prior_root_causes=prior_root_causes,
            introduce_task_diff=introduce_task_diff,
            incident_context=incident_context,
            degradations=degradations,
        )

    def _check_rules(self, task_data: dict[str, Any]) -> list[dict]:
        """Check rules for task (implementation: ReportHandler.check_rules)."""
        return self._get_report_handler().check_rules(task_data)

    def _detect_violations(self, diff_content: str, task_data: TaskInfo) -> list[dict]:
        """使用ViolationDetector检测Java代码规范违规。

        实现在 CodeAnalysisHandler.detect_violations（唯一一份）。

        Args:
            diff_content: 所有commit的diff内容合并
            task_data: 任务信息

        Returns:
            违规列表，每项包含rule_id/rule_name/severity/message/evidence
        """
        return self._get_code_analysis_handler().detect_violations(diff_content, task_data)

    async def _llm_analyze_code_diff(
        self, commits: list[dict[str, Any]], degradations: list[Any] | None = None
    ) -> str:
        """异步调用LLM分析代码变更diff。

        实现在 CodeAnalysisHandler.llm_analyze_code_diff（唯一一份）：那边是同步的
        `CodeChangeAnalyzer.generate_analysis_text`，无法 await 异步 LLM 调用，
        所以这一步独立成方法。

        Args:
            commits: commit信息列表（含diff）
            degradations: 降级登记回写通道（#32，LLM 调用异常时登记）

        Returns:
            LLM分析结果摘要（最多500字符）
        """
        return await self._get_code_analysis_handler().llm_analyze_code_diff(commits, degradations)
