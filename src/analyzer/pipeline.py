from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
from loguru import logger

from src.analysis.code_change_analyzer import CodeChangeAnalyzer
from src.analysis.improvement_recommender import ImprovementRecommender
from src.analysis.root_cause import ExistingFaultAnalysis
from src.analysis.root_cause import RootCauseAnalyzer as DeepRootCauseAnalyzer
from src.analysis.standards_matcher import StandardsMatcher
from src.analysis.violation_detector import ViolationDetector
from src.analyzer.duplicate.detector import DuplicateDetector, candidate_from_task
from src.analyzer.duplicate.reuser import apply_reused_conclusion
from src.analyzer.handlers import AnalyzeHandler, FetchHandler, ReportHandler
from src.analyzer.image_evidence import ImageEvidenceExtractor
from src.analyzer.labeling import LabelGenerator
from src.analyzer.llm_provider import create_llm_provider
from src.analyzer.review import (
    FAILURE_REASON_PREFIXES,
    ConclusionReviewer,
    DelphiViolationReviewer,
    apply_conclusion_review,
    apply_review,
    build_conclusion_fault_info,
    build_violation_fault_info,
)
from src.api.client import APIClient
from src.api.models import TaskInfo
from src.cache.manager import CacheManager
from src.clustering.analyzer import ClusterAnalyzer
from src.config.manager import ConfigManager
from src.embedding.generator import EmbeddingGenerator
from src.knowledge.manager import StandardsManager
from src.preprocessor.models import ProcessedTask, TextSegment
from src.preprocessor.processor import DataPreprocessor
from src.report.generator import ReportFormat, ReportGenerator
from src.rules.engine import RulesEngine
from src.utils.diff_utils import extract_added_lines

if TYPE_CHECKING:
    # 仅用于 __init__ 里的属性注解：函数体内 `self.x: T = ...` 的注解运行时不求值，
    # 而本类已不再在运行时构造 RootCauseAnalyzer（实现搬进 AnalyzeHandler）。
    from src.analyzer.reasoning import RootCauseAnalyzer


@dataclass
class PipelineConfig:
    """Configuration for analysis pipeline."""

    use_cache: bool = True
    use_llm: bool = False
    generate_labels: bool = True
    analyze_root_cause: bool = True
    analyze_root_cause_deep: bool = False  # Enhanced 5-layer root cause analysis
    check_rules: bool = True
    match_standards: bool = True  # 故障结论与研发规范语义匹配
    generate_report: bool = True
    report_format: ReportFormat = ReportFormat.MARKDOWN
    output_path: Path = field(default_factory=lambda: Path("./output"))
    max_concurrency: int = 10
    # 重复单结论复用（编程传参灰度，默认关闭，与结论域复审 INV-4 同策略）：
    # reuse_related_conclusion 开启后，复盘前先识别关联主单（issue no /
    # 显式关系 / 内容相似度三层），命中 strong 即直接取主单结论与复审状态
    reuse_related_conclusion: bool = False
    # progress 记录 getter：task_id -> 该单已有结论记录（无则 None），
    # 供识别引擎判定主单是否已复盘并提供复用来源
    related_conclusion_provider: Callable[[int], dict[str, Any] | None] | None = None
    # issue no 映射 getter：task_id -> 原始 issue no（泄漏缺陷映射表，无则 None）
    issue_no_provider: Callable[[int], str | None] | None = None

    def __post_init__(self) -> None:
        if self.max_concurrency < 1:
            raise ValueError("max_concurrency must be positive")


@dataclass
class PipelineResult:
    """Result of running the analysis pipeline."""

    task_id: int
    task_data: dict[str, Any] | None = None
    preprocessed: dict[str, Any] | None = None
    embedding: list[float] | None = None
    labels: list[dict] | None = None
    root_causes: list[dict] | None = None
    deep_root_causes: dict[str, Any] | None = None  # Enhanced root cause analysis result
    violations: list[dict] | None = None
    code_change_analysis: dict[str, Any] | None = None  # 代码变更分析结果
    standard_matches: list[dict] | None = None  # 规范匹配结果（violated/related）
    improvements: list[dict] | None = None  # 改进建议与行动项
    delphi_review: dict[str, Any] | None = None  # 违规 Delphi 复审记录（共识裁决审计）
    conclusion_review: dict[str, Any] | None = None  # 结论域 Delphi 复审记录（复盘结论裁决审计）
    cluster_id: int | None = None
    report: str = ""
    error: str = ""
    image_evidence: str = ""  # 图片证据文本（无则空串，供报告/UI展示）
    processing_time: float = 0.0  # 处理耗时（秒，不含 LLM 调用延迟）


class AnalysisPipeline:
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
        self._improvement_recommender: ImprovementRecommender | None = None
        self._delphi_reviewer: DelphiViolationReviewer | None = None
        self._conclusion_reviewer: ConclusionReviewer | None = None
        # #13 收口：步骤实现住在 handlers/*，本类只做编排与依赖装配。
        # 三个 handler 懒建（建 handler 不该触发任何 IO）。
        self._fetch_handler: FetchHandler | None = None
        self._analyze_handler: AnalyzeHandler | None = None
        self._report_handler: ReportHandler | None = None

    async def __aenter__(self) -> "AnalysisPipeline":
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: object,
    ) -> None:
        await self.close()

    async def close(self) -> None:
        """Close all owned resources."""
        api_client, self._api_client = self._api_client, None
        embedding_generator, self._embedding_generator = self._embedding_generator, None
        llm_providers, self._llm_providers = self._llm_providers, []
        cache_manager, self._cache_manager = self._cache_manager, None
        first_error: BaseException | None = None

        if api_client is not None:
            try:
                await api_client.close()
            except BaseException as error:
                first_error = error
        if embedding_generator is not None:
            try:
                await embedding_generator.close()
            except BaseException as error:
                if first_error is None:
                    first_error = error
        for provider in llm_providers:
            try:
                await provider.close()
            except BaseException as error:
                if first_error is None:
                    first_error = error
        if cache_manager is not None:
            try:
                cache_manager.close()
            except BaseException as error:
                if first_error is None:
                    first_error = error

        if first_error is not None:
            raise first_error

    def _create_llm_provider(self, config: Any) -> Any:
        """Create and track an LLM provider owned by this pipeline."""
        provider = create_llm_provider(config)
        if provider is not None:
            self._llm_providers.append(provider)
        return provider

    # ------------------------------------------------------------------
    # Handler 装配（#13 收口）
    #
    # 每个分析步骤的**实现**住在 src/analyzer/handlers/*，本类只负责按配置装配
    # 依赖（懒建、生命周期归本类 close()）与编排顺序。handler 需要"用时才建"的
    # 依赖，因此注入的是工厂而不是实例：提前建 APIClient 会打开 httpx 连接，
    # 让"纯离线读缓存"也付网络初始化的代价。
    # ------------------------------------------------------------------

    def _get_fetch_handler(self) -> FetchHandler:
        """Get or create the fetch handler."""
        if self._fetch_handler is None:
            self._fetch_handler = FetchHandler(
                use_cache=self._pipeline_config.use_cache,
                max_concurrency=self._pipeline_config.max_concurrency,
                api_client_factory=self._get_api_client,
                cache_manager_factory=self._get_cache_manager,
            )
        return self._fetch_handler

    def _get_analyze_handler(self) -> AnalyzeHandler:
        """Get or create the analyze handler, synced with pipeline-held analyzers."""
        if self._analyze_handler is None:
            self._analyze_handler = AnalyzeHandler(
                llm_provider_factory=lambda: self._create_llm_provider(
                    self._config.get_config().llm
                ),
                api_client_factory=self._get_api_client,
            )
        handler = self._analyze_handler
        # 图片证据提取器必须与主分析链路共用同一实例（缓存/限流状态同源）；
        # 其余三个：调用方（含测试）会直接替换 pipeline 上的实例，每次委托前同步，
        # 让那条既有注入路径继续生效。None 表示尚未创建，交给 handler 懒建。
        handler.set_image_evidence_extractor(self._image_evidence_extractor)
        if self._label_generator is not None:
            handler.set_label_generator(self._label_generator)
        if self._root_cause_analyzer is not None:
            handler.set_root_cause_analyzer(self._root_cause_analyzer)
        if self._deep_root_cause_analyzer is not None:
            handler.set_deep_root_cause_analyzer(self._deep_root_cause_analyzer)
        return handler

    def _get_report_handler(self) -> ReportHandler:
        """Get or create the report handler, synced with pipeline-owned collaborators."""
        if self._report_handler is None:
            self._report_handler = ReportHandler(rules_engine=self._rules_engine)
        handler = self._report_handler
        handler.set_rules_engine(self._rules_engine)
        if self._report_generator is not None:
            handler.set_report_generator(self._report_generator)
        return handler

    async def run_single(
        self, task_id: int, *, incident_context: dict[str, Any] | None = None
    ) -> PipelineResult:
        """Run analysis pipeline for a single task.

        记录处理耗时（不含 LLM 调用延迟），满足非功能需求
        "单个故障单处理时间 < 30 秒"的可度量性要求。

        incident_context（S6, design.md §5）：复盘文件附带的关联 Incident
        信息（urId 单条元数据），双链路条件化注入；None 时分析行为不变。
        """
        import time

        result = PipelineResult(task_id=task_id)
        start_time = time.perf_counter()

        try:
            task_data = await self._fetch_task_data(task_id)
            if not task_data:
                result.error = f"Task {task_id} not found"
                return result

            preprocessed = await self._prepare_task_data(task_data, result)

            # 代码变更分析（新增）
            await self._analyze_code_changes(task_data, result)

            await self._analyze_with_llm(
                task_data, preprocessed, result, incident_context=incident_context
            )
            # 结论域 Delphi 复审：紧跟根因生成、先于规范匹配——被撤销的复盘
            # 结论不再传导至规范匹配与改进建议（两者读 result.root_causes）
            await self._review_conclusions_with_delphi(task_data, result)
            await self._match_standards(task_data, result)
            self._generate_improvements(result)
            self._apply_rule_checks(task_data, result)
            # Delphi 复审：对全部初筛候选（规则引擎+违规检测器）做多专家共识裁决，
            # 共识误报撤销、共识成立保留附依据、专家分歧保留并标记待人工
            await self._review_violations_with_delphi(task_data, result)
            self._generate_result_report(task_data, preprocessed, result)

        except Exception as error:
            logger.bind(
                task_id=task_id,
                exception_type=type(error).__name__,
            ).error("Analysis pipeline failed")
            # 安全掩蔽：意外异常消息可能含敏感内容（URL/密钥/SQL），
            # 不写入对外结果；排查通过日志中的 exception_type + task_id 关联。
            result.error = "Analysis failed due to an internal error"

        finally:
            result.processing_time = time.perf_counter() - start_time

        return result

    async def _fetch_task_data(self, task_id: int) -> TaskInfo | None:
        """Fetch task data from API or cache."""
        return await self._fetch_task(task_id)

    async def _prepare_task_data(
        self, task_data: TaskInfo, result: PipelineResult
    ) -> ProcessedTask:
        """Prepare task data by converting to dict and preprocessing."""
        result.task_data = task_data.model_dump()
        preprocessed = self._preprocessor.process(task_data)
        # 图片证据增强：若有占位符图片，下载 + 视觉读图，追加为 image_evidence segment
        result.image_evidence = await self._enrich_with_image_evidence(task_data, preprocessed)
        result.preprocessed = {
            "task_id": preprocessed.task_id,
            "combined_text": preprocessed.combined_text,
            "segments": [
                {"type": s.type, "content": s.content, "metadata": s.metadata}
                for s in preprocessed.segments
            ],
        }
        return preprocessed

    async def _enrich_with_image_evidence(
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
        except Exception as e:
            logger.warning(
                "urId={} 图片证据提取失败，降级为无图片证据: {}",
                task_data.task_id,
                str(e)[:100],
            )
            return ""

    async def _analyze_with_llm(
        self,
        task_data: TaskInfo,
        preprocessed: ProcessedTask,
        result: PipelineResult,
        incident_context: dict[str, Any] | None = None,
    ) -> None:
        """Perform LLM-based analysis if configured."""
        if self._pipeline_config.use_llm:
            task_dict = task_data.model_dump()
            # 引入单 diff 拉取一次，普通/深度两条根因链路共用
            # （无引入单号、API 不可用或拉取失败时为空串，不阻断主流程）
            introduce_diff = await self._fetch_introduce_task_diff(task_dict)

            if self._pipeline_config.generate_labels:
                result.labels = await self._generate_labels(task_dict, preprocessed)

            # 重复单结论复用：识别命中即跳过根因 LLM 链路（结论与复审状态
            # 整体取自主单，保证重复单复盘结论一致）
            if await self._try_reuse_related_conclusion(task_dict, result):
                return

            if self._pipeline_config.analyze_root_cause:
                result.root_causes = await self._analyze_root_cause(
                    task_dict,
                    preprocessed,
                    introduce_task_diff=introduce_diff,
                    incident_context=incident_context,
                )

            if self._pipeline_config.analyze_root_cause_deep:
                # 传入普通根因结论作为深度分析的事实锚点（基于代码 diff，
                # 防止深度链路仅凭描述文本脑补机制概念）
                result.deep_root_causes = await self._analyze_root_cause_deep(
                    task_dict,
                    prior_root_causes=result.root_causes,
                    introduce_task_diff=introduce_diff,
                    incident_context=incident_context,
                )

    def _get_cache_tasks(self) -> list[dict[str, Any]]:
        """读取缓存任务清单供重复单识别（无缓存或读取失败时空列表降级）。"""
        if self._cache_manager is None:
            return []
        try:
            return list(self._cache_manager.get_all_tasks() or [])
        except Exception as e:
            logger.warning("读取缓存任务清单失败，重复单识别跳过: {}", str(e)[:100])
            return []

    async def _try_reuse_related_conclusion(
        self, task_dict: dict[str, Any], result: PipelineResult
    ) -> bool:
        """重复单结论复用：识别关联主单，命中 strong 即直接取其复盘结论。

        三层识别优先级见 DuplicateDetector：issue no 相同（确定性，不比对
        内容）、显式 relationship、内容相似度。主单须已有复盘结论方可作为
        复用来源；borderline 仅记录不自动复用（由批量校正脚本出清单人工
        确认）。未命中返回 False，流程照常走根因 LLM。
        """
        if not self._pipeline_config.reuse_related_conclusion:
            return False
        concl_provider = self._pipeline_config.related_conclusion_provider
        issue_provider = self._pipeline_config.issue_no_provider

        def _record(tid: int) -> dict[str, Any] | None:
            if concl_provider is None:
                return None
            try:
                return concl_provider(tid)
            except Exception as e:
                logger.warning("urId={} 关联结论查询失败: {}", tid, str(e)[:100])
                return None

        def _issue_no(tid: int) -> str:
            if issue_provider is None:
                return ""
            try:
                return str(issue_provider(tid) or "")
            except Exception as e:
                logger.warning("urId={} issue no 查询失败: {}", tid, str(e)[:100])
                return ""

        task_id = int(task_dict.get("task_id", 0) or 0)
        target = candidate_from_task(task_dict, None, _issue_no(task_id))
        candidates = [
            candidate_from_task(t, _record(tid), _issue_no(tid))
            for t in self._get_cache_tasks()
            if (tid := int(t.get("task_id", 0) or 0)) != target.task_id
        ]
        pair = DuplicateDetector().find_related(target, candidates)
        if pair is None or pair.verdict != "strong":
            return False
        master_rec = _record(pair.master_id)
        if not master_rec or not master_rec.get("root_causes"):
            # 主单结论缺失（如缓存清理过）：宁可重盘不空转
            return False
        reused = apply_reused_conclusion({}, master_rec, pair)
        result.root_causes = reused["root_causes"]
        result.improvements = reused["improvements"]  # 随结论复用，防旧建议脱节
        result.conclusion_review = reused["conclusion_review"]
        if reused.get("deep_root_causes"):
            result.deep_root_causes = reused["deep_root_causes"]
        logger.info(
            "urId={} 复用关联单 {} 的复盘结论（source={}，跳过根因 LLM 与结论域复审）",
            task_id,
            pair.master_id,
            pair.source,
        )
        return True

    async def _analyze_code_changes(self, task_data: TaskInfo, result: PipelineResult) -> None:
        """分析代码变更（diff分析、模式检测、规范检查、LLM语义分析）。

        业务规则 1：只有标记为有代码变更（is_commit_code=Y）或存在 commits 的
        故障单才进行违规检测。is_commit_code 字段未填充时（默认 'N'），
        降级为检查 development.commits 是否存在，保证向后兼容。
        """
        has_commits = False
        if task_data.development is not None:
            has_commits = bool(task_data.development.commits)
        has_code_changes = task_data.is_commit_code == "Y" or has_commits
        if not has_code_changes:
            return

        development = task_data.development
        if development is None:
            return

        # 构建commit字典列表供CodeChangeAnalyzer使用
        commits_data = []
        for commit in development.commits:
            commit_dict = {
                "commit_id": commit.commit_id,
                "author": commit.author,
                "message": commit.message,
                "diff": commit.diff,
                "files_changed": commit.changes,
                "branch": commit.branch,
                "repository": commit.repository,
                "timestamp": commit.time.isoformat() if commit.time else "",
            }
            commits_data.append(commit_dict)
        # 只保留新增行：删除行/上下文行是历史或被移除代码，
        # 混入违规检测会把它们误判为本次引入（见 11964851 误报）
        all_diff_content = self._collect_diff_content(task_data)

        # 使用CodeChangeAnalyzer进行diff分析和模式检测
        analyzer = self._get_code_change_analyzer()
        analysis_result = analyzer.analyze_code_changes(commits_data)

        # 生成分析文本（不含LLM，后面单独处理LLM）
        analysis_text = analyzer.generate_analysis_text(commits_data)

        # 异步LLM代码分析（解决同步方法中无法await的问题）
        llm_analysis = ""
        if self._pipeline_config.use_llm and all_diff_content:
            llm_analysis = await self._llm_analyze_code_diff(commits_data)
            if llm_analysis:
                analysis_text = f"{analysis_text}; LLM分析: {llm_analysis}"

        result.code_change_analysis = {
            "summary": analysis_result["summary"],
            "diff_stats": analysis_result["diff_stats"],
            "detected_patterns": analysis_result["detected_patterns"],
            "analysis_text": analysis_text,
            "llm_analysis": llm_analysis,
        }

        # 使用ViolationDetector进行Java规范违规检测
        if all_diff_content:
            violation_violations = self._detect_violations(all_diff_content, task_data)
            if violation_violations:
                # 合并到result.violations
                existing = result.violations or []
                result.violations = existing + violation_violations

    def _check_and_generate_report(
        self, task_data: TaskInfo, _preprocessed: Any, result: PipelineResult
    ) -> None:
        """兼容入口：规则检查 + 报告生成（不经 Delphi 复审，供测试/独立调用）。"""
        self._apply_rule_checks(task_data, result)
        self._generate_result_report(task_data, _preprocessed, result)

    def _apply_rule_checks(self, task_data: TaskInfo, result: PipelineResult) -> None:
        """规则引擎检查（security-001 等），候选前置合并到 violations。"""
        if self._pipeline_config.check_rules:
            rule_violations = self._check_rules(task_data.model_dump())
            result.violations = rule_violations + (result.violations or [])

    def _generate_result_report(
        self, task_data: TaskInfo, _preprocessed: Any, result: PipelineResult
    ) -> None:
        """按配置生成报告。"""
        if self._pipeline_config.generate_report:
            result.report = self._generate_report(
                task_data.model_dump(mode="json"),
                result.preprocessed or {},
                result.labels,
                result.root_causes,
                violations=result.violations,
                code_change_analysis=result.code_change_analysis,
                standard_matches=result.standard_matches,
                conclusion_review=result.conclusion_review,
                delphi_review=result.delphi_review,
                improvements=result.improvements,
            )

    async def _review_violations_with_delphi(
        self, task_data: TaskInfo, result: PipelineResult
    ) -> None:
        """Delphi 复审：多专家共识裁决违规初筛候选。

        共识误报/证据不足 -> 撤销（记入复审审计）；共识成立 -> 保留附专家
        依据；轮次用尽仍分歧 -> 保留并标记 diverged 待人工裁决。复审失败时
        保守保留全部候选，不影响主分析流程。
        """
        violations = result.violations or []
        if not violations:
            return
        reviewer = self._get_delphi_reviewer()
        if reviewer is None:
            return

        # 证据材料统一入口（rank 5）：违规域 code_snippet 仅新增行，对齐初筛命中面
        fault_info = build_violation_fault_info(task_data.model_dump(mode="json"))
        review = await reviewer.review(fault_info, violations)
        kept, revoked = apply_review(violations, review)
        if revoked:
            logger.info(
                "urId={} Delphi 复审撤销 {} 条违规: {}",
                task_data.task_id,
                len(revoked),
                [v.get("rule_id") for v in revoked],
            )
        result.violations = kept
        review["revoked"] = revoked
        result.delphi_review = review

    def _get_delphi_reviewer(self) -> DelphiViolationReviewer | None:
        """懒创建 Delphi 复审器（未启用或无 LLM 凭据时返回 None）。"""
        if self._delphi_reviewer is None:
            app_config = self._config.get_config()
            review_config = app_config.review
            llm_config = app_config.llm
            if not review_config.enabled or not llm_config.api_key:
                return None
            reviewer = DelphiViolationReviewer(llm_config, review_config)
            self._llm_providers.extend(reviewer.providers)
            self._delphi_reviewer = reviewer
        return self._delphi_reviewer

    async def _review_conclusions_with_delphi(
        self, task_data: TaskInfo, result: PipelineResult
    ) -> None:
        """结论域 Delphi 复审：多专家共识裁决复盘结论。

        refuted/证据不足 -> 移出主列表（记入 revoked 审计，全撤时标记
        pending_rebuild 待人工重建）；diverged/复审失败 -> 保守保留附
        conclusion_verdict 待人工标记。存在撤销且已有深度结论时附
        deep_impact 标注；全专家连续失败时附 reviewer_error 可观测标注。
        """
        if (result.conclusion_review or {}).get("reused_from"):
            # 结论复用自主单（reused_from 审计在案），复审状态一并继承，
            # 不重复消耗复审配额
            return
        conclusions = result.root_causes or []
        if not conclusions:
            return
        reviewer = self._get_conclusion_reviewer()
        if reviewer is None:
            return

        # 证据材料统一入口（rank 5）：结论域 code_snippet 含新增+删除行，并透传
        # 截图 OCR（image_evidence）——INV-3 反证锚定面必须与脚本侧同源，否则
        # 锚定面偏小会把 refuted 降级为 insufficient_evidence 而误撤有效结论
        fault_info = build_conclusion_fault_info(
            task_data.model_dump(mode="json"), result.image_evidence
        )
        review = await reviewer.review(fault_info, conclusions)
        kept, revoked = apply_conclusion_review(conclusions, review)
        if revoked:
            logger.info(
                "urId={} 结论域 Delphi 复审撤销 {} 条复盘结论: {}",
                task_data.task_id,
                len(revoked),
                [c.get("cause_type") for c in revoked],
            )
        result.root_causes = kept
        review["revoked"] = revoked
        if not kept:
            # 全单撤销：结论待人工重建（不自动重算，见 sprint 决策记录）
            review["conclusion_status"] = "pending_rebuild"
        if revoked and result.deep_root_causes:
            review["deep_impact"] = f"本单 {len(revoked)} 条复盘结论被撤销，深度结论可能受影响"
        opinions = [op for item in review.get("items", []) for op in item.get("opinions", [])]
        if opinions and all(
            str(op.get("reason", "")).startswith(FAILURE_REASON_PREFIXES) for op in opinions
        ):
            # 全专家连续失败：结论未被真实复核（均为兜底 diverged），标注供人工甄别
            review["reviewer_error"] = True
        result.conclusion_review = review

    def _get_conclusion_reviewer(self) -> ConclusionReviewer | None:
        """懒创建结论域复审器（未启用或无 LLM 凭据时返回 None）。"""
        if self._conclusion_reviewer is None:
            app_config = self._config.get_config()
            conclusion_config = app_config.review.conclusion_review
            llm_config = app_config.llm
            if not conclusion_config.enabled or not llm_config.api_key:
                return None
            reviewer = ConclusionReviewer(llm_config, conclusion_config)
            self._llm_providers.extend(reviewer.providers)
            self._conclusion_reviewer = reviewer
        return self._conclusion_reviewer

    def _collect_diff_content(self, task_data: TaskInfo) -> str:
        """收集全部 commit 的新增行内容（与初筛违规检测输入一致）。"""
        development = task_data.development
        if development is None:
            return ""
        return "\n".join(
            extract_added_lines(commit.diff) for commit in development.commits if commit.diff
        )

    async def _match_standards(self, task_data: TaskInfo, result: PipelineResult) -> None:
        """将故障分析结论与研发规范库做语义匹配（embedding召回+LLM精排）。

        查询文本由分析结论构成：故障标题 + 标签 + 根因 + 代码变更分析，
        确保匹配由"结论"驱动而非仅由原始故障描述驱动。
        """
        if not self._pipeline_config.match_standards:
            return

        query_text = self._build_standards_query(task_data, result)
        if not query_text:
            return

        matcher = self._get_standards_matcher()
        match_result = await matcher.match(query_text)

        if match_result.matches:
            result.standard_matches = [m.to_dict() for m in match_result.matches]
            violated = [m.rule_id for m in match_result.violated]
            if violated:
                logger.info(f"规范匹配命中违规条款: {violated}")

    def _build_standards_query(self, task_data: TaskInfo, result: PipelineResult) -> str:
        """构造规范匹配查询文本（分析结论驱动）。"""
        parts: list[str] = [task_data.title or ""]

        for label in result.labels or []:
            parts.append(f"{label.get('name', '')} {label.get('description', '')}")

        for rc in result.root_causes or []:
            parts.append(f"{rc.get('cause_type', '')} {rc.get('description', '')}")

        if result.code_change_analysis:
            analysis_text = result.code_change_analysis.get("analysis_text", "")
            if analysis_text:
                parts.append(analysis_text[:1000])

        # 结论不足时补充故障描述，保证召回效果
        if sum(len(p) for p in parts) < 100 and task_data.description:
            parts.append(task_data.description[:1000])

        return "\n".join(p for p in parts if p).strip()

    def _generate_improvements(self, result: PipelineResult) -> None:
        """基于根因和违规项生成改进建议与行动项（GAP G4）。

        将高频根因映射到可落地的改进措施，作为流水线输出（PipelineResult.improvements）。
        """
        if result.improvements is not None:
            return

        # 收集根因文本
        root_causes: list[str] = []
        for rc in result.root_causes or []:
            cause = rc.get("cause_type") or rc.get("description")
            if cause:
                root_causes.append(str(cause))

        if not root_causes:
            result.improvements = []
            return

        # 收集违规根因（带 rule_id 的违规项）
        violation_causes: list[str] = []
        rule_ids_by_cause: dict[str, list[str]] = {}
        for v in result.violations or []:
            name = v.get("rule_name") or v.get("rule_id")
            if name:
                name_str = str(name)
                violation_causes.append(name_str)
                rule_id = v.get("rule_id")
                if rule_id:
                    rule_ids_by_cause.setdefault(name_str, []).append(str(rule_id))

        recommender = self._get_improvement_recommender()
        measures = recommender.recommend_measures(
            root_causes=root_causes,
            violation_causes=violation_causes or None,
            top_n=5,
            rule_ids_by_cause=rule_ids_by_cause or None,
        )

        result.improvements = [
            {
                "root_cause": m.root_cause,
                "measure": m.measure,
                "acceptance_criteria": m.acceptance_criteria,
                "expected_impact": m.expected_impact,
                "priority": m.priority,
                "category": m.category,
                "rule_ids": m.rule_ids,
            }
            for m in measures
        ]

    def _get_improvement_recommender(self) -> ImprovementRecommender:
        """Get or create ImprovementRecommender."""
        if self._improvement_recommender is None:
            self._improvement_recommender = ImprovementRecommender()
        return self._improvement_recommender

    def _get_standards_matcher(self) -> StandardsMatcher:
        """Get or create StandardsMatcher（复用embedding与LLM配置）。"""
        if self._standards_matcher is None:
            standards_manager = StandardsManager()

            embedding_generator = None
            llm_provider = None

            emb_config = self._config.get_config().embedding
            if emb_config.api_key:
                embedding_generator = self._get_embedding_generator()

            if self._pipeline_config.use_llm:
                llm_config = self._config.get_config().llm
                if llm_config.api_key:
                    llm_provider = self._create_llm_provider(llm_config)

            self._standards_matcher = StandardsMatcher(
                standards_manager=standards_manager,
                embedding_generator=embedding_generator,
                llm_provider=llm_provider,
            )
        return self._standards_matcher

    async def run_batch(
        self,
        task_ids: list[int],
    ) -> list[PipelineResult]:
        """Run analysis pipeline for multiple tasks concurrently."""
        import asyncio

        semaphore = asyncio.Semaphore(self._pipeline_config.max_concurrency)

        async def run_with_limit(task_id: int) -> PipelineResult:
            async with semaphore:
                return await self.run_single(task_id)

        results = await asyncio.gather(
            *[run_with_limit(task_id) for task_id in task_ids],
            return_exceptions=False,
        )
        return list(results)

    async def run_clustering(
        self,
        task_ids: list[int],
    ) -> dict[str, Any]:
        """Run clustering analysis on tasks.

        当有代码变更数据时，将代码变更分析结果与故障文本结合进行聚类。
        否则降级到纯文本聚类。
        """
        import asyncio

        semaphore = asyncio.Semaphore(self._pipeline_config.max_concurrency)

        async def fetch_with_limit(task_id: int) -> TaskInfo | None:
            async with semaphore:
                return await self._fetch_task(task_id)

        fetch_tasks = [fetch_with_limit(task_id) for task_id in task_ids]
        fetched = await asyncio.gather(*fetch_tasks)
        tasks_data: list[TaskInfo] = [t for t in fetched if t is not None]

        if not tasks_data:
            return {"error": "No tasks to cluster", "missing_tasks": task_ids}

        processed_tasks = self._preprocessor.process_batch(tasks_data)

        # 生成聚类文本：结合故障描述和代码变更分析
        code_analyzer = self._get_code_change_analyzer()
        texts = []
        has_code_data = False

        for i, task in enumerate(tasks_data):
            base_text = processed_tasks[i].combined_text if i < len(processed_tasks) else ""

            # 如果有代码变更数据，生成代码变更分析文本并合并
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

        embedding_gen = self._get_embedding_generator()
        embeddings = await embedding_gen.embed_batch(texts)

        cluster_analyzer = self._get_cluster_analyzer()
        embeddings_array = np.array(embeddings)
        cluster_result = cluster_analyzer.fit_predict(embeddings_array)
        labels_list = cluster_result.labels

        # G2: 为每个非噪声簇生成语义标签（需 LLM；无 LLM 时跳过）
        cluster_labels: dict[int, str] = {}
        if self._pipeline_config.use_llm and self._pipeline_config.generate_labels:
            cluster_labels = await self._generate_cluster_labels(
                tasks_data, processed_tasks, labels_list
            )

        # G18: 识别噪声点（cluster_id=-1），供独立下游分析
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
                    "has_code_analysis": self._has_code_analysis(tasks_data, i),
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

    async def _generate_cluster_labels(
        self,
        tasks_data: list[TaskInfo],
        processed_tasks: list[Any],
        labels_list: list[int],
    ) -> dict[int, str]:
        """为每个非噪声聚类簇生成语义标签（GAP G2）。

        复用 LabelGenerator.generate_for_cluster；无 LLM provider 时返回空字典。

        Returns:
            dict[cluster_id, cluster_label]
        """
        if self._label_generator is None:
            llm_config = self._config.get_config().llm
            provider = self._create_llm_provider(llm_config) if llm_config.api_key else None
            self._label_generator = LabelGenerator(llm_provider=provider)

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
    def _has_code_analysis(tasks_data: list[TaskInfo], index: int) -> bool:
        """Check if a task has code analysis data."""
        if index >= len(tasks_data):
            return False
        dev = tasks_data[index].development
        if dev is None or not dev.commits:
            return False
        return any(c.diff for c in dev.commits)

    async def _fetch_task(self, task_id: int) -> TaskInfo | None:
        """Fetch task from API or cache.

        实现住在 FetchHandler（使用 get_full_task 以同时获取代码变更 development
        与生产信息 production）。本方法只是既有调用面（含测试注入点）。
        """
        return await self._get_fetch_handler().fetch_task(task_id)

    def _get_code_change_analyzer(self) -> CodeChangeAnalyzer:
        """Get or create code change analyzer."""
        if self._code_change_analyzer is None:
            llm_provider = None
            if self._pipeline_config.use_llm:
                llm_config = self._config.get_config().llm
                if llm_config.api_key:
                    llm_provider = self._create_llm_provider(llm_config)
            self._code_change_analyzer = CodeChangeAnalyzer(llm_provider=llm_provider)
        return self._code_change_analyzer

    def _get_api_client(self) -> APIClient:
        """Get or create API client."""
        if self._api_client is None:
            api_config = self._config.get_config().api
            self._api_client = APIClient(
                base_url=api_config.base_url,
                api_key=api_config.api_key,
                timeout=api_config.timeout,
                retry=api_config.retry,
                rate_limit_qps=getattr(api_config, "rate_limit_qps", 0.0),
            )
            self._api_client.ensure_client()
        return self._api_client

    def _get_cache_manager(self) -> CacheManager:
        """Get or create cache manager."""
        if self._cache_manager is None:
            cache_config = self._config.get_config().cache
            self._cache_manager = CacheManager(
                db_path=cache_config.db_path,
                ttl=cache_config.ttl,
            )
        return self._cache_manager

    def _get_embedding_generator(self) -> EmbeddingGenerator:
        """Get or create embedding generator."""
        if self._embedding_generator is None:
            emb_config = self._config.get_config().embedding
            self._embedding_generator = EmbeddingGenerator(
                provider=emb_config.provider,
                model=emb_config.model,
                api_key=emb_config.api_key,
                base_url=emb_config.base_url,
                batch_size=emb_config.batch_size,
            )
        return self._embedding_generator

    def _get_cluster_analyzer(self) -> ClusterAnalyzer:
        """Get or create cluster analyzer."""
        if self._cluster_analyzer is None:
            cluster_config = self._config.get_config().clustering
            self._cluster_analyzer = ClusterAnalyzer(
                algorithm=cluster_config.algorithm,
                min_cluster_size=cluster_config.min_cluster_size,
                min_samples=cluster_config.min_samples,
                metric=cluster_config.metric,
            )
        return self._cluster_analyzer

    async def _generate_labels(
        self,
        task_data: dict[str, Any],
        preprocessed: ProcessedTask,
    ) -> list[dict]:
        """Generate labels for task (implementation: AnalyzeHandler.generate_labels)."""
        return await self._get_analyze_handler().generate_labels(task_data, preprocessed)

    async def _fetch_introduce_task_diff(self, task_data: dict[str, Any]) -> str:
        """拉取引入缺陷任务单的代码变更 diff（实现: AnalyzeHandler，失败降级为空串）。"""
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
    ) -> dict[str, Any]:
        """Perform enhanced 5-layer root cause analysis.

        实现住在 AnalyzeHandler.analyze_root_cause_deep（唯一一份）。委托后本链路
        才吃到该实现里的"需求-测试传导链证据采集"——该特性此前只存在于 handler 副本，
        pipeline 这份副本从未调用过 fetch_requirement_context（见 #13 收口说明）。
        """
        return await self._get_analyze_handler().analyze_root_cause_deep(
            task_data,
            prior_root_causes=prior_root_causes,
            introduce_task_diff=introduce_task_diff,
            incident_context=incident_context,
        )

    def _check_rules(self, task_data: dict[str, Any]) -> list[dict]:
        """Check rules for task (implementation: ReportHandler.check_rules)."""
        return self._get_report_handler().check_rules(task_data)

    def _get_violation_detector(self) -> ViolationDetector:
        """Get or create ViolationDetector with real standards."""
        if self._violation_detector is None:
            standards_manager = StandardsManager()
            self._violation_detector = ViolationDetector(standards_manager)
        return self._violation_detector

    def _detect_violations(self, diff_content: str, task_data: TaskInfo) -> list[dict]:
        """使用ViolationDetector检测Java代码规范违规。

        Args:
            diff_content: 所有commit的diff内容合并
            task_data: 任务信息

        Returns:
            违规列表，每项包含rule_id/rule_name/severity/message/evidence
        """
        detector = self._get_violation_detector()
        fault_info = {
            "task_id": task_data.task_id if hasattr(task_data, "task_id") else 0,
            "title": task_data.title if hasattr(task_data, "title") else "",
            "description": task_data.description if hasattr(task_data, "description") else "",
            "code_snippet": diff_content,
        }

        detection = detector.detect(fault_info)
        if not detection.is_violation:
            return []

        # 将ViolationDetection转换为统一的violation字典格式。
        # 优先用 rule_details（逐规则对齐）：旧实现所有规则共用
        # violation_types[0] 作为 message，多规则命中时 message 与
        # rule_id 错位（如 SEC-J00033 显示"非线程安全集合"）。
        violations = []
        if detection.rule_details:
            for detail in detection.rule_details:
                violations.append(
                    {
                        "rule_id": detail.get("rule_id", ""),
                        # 展示用可读名称（中文描述），对齐 RulesEngine 路径
                        "rule_name": detail.get("description", ""),
                        "severity": "warning",
                        "message": detail.get("description", ""),
                        "evidence": detail.get("evidence", []),
                    }
                )
            return violations

        for rule_label in detection.violated_rules:
            # rule_label 格式: "J000066:empty_catch" 或 "empty_catch"
            parts = rule_label.split(":", 1) if ":" in rule_label else ["", rule_label]
            rule_id = parts[0] if len(parts) > 1 else ""
            rule_name = parts[1] if len(parts) > 1 else parts[0]

            violations.append(
                {
                    "rule_id": rule_id,
                    "rule_name": rule_name,
                    "severity": "warning",
                    "message": detection.violation_type or "",
                    "evidence": [detection.evidence] if detection.evidence else [],
                }
            )

        return violations

    async def _llm_analyze_code_diff(self, commits: list[dict[str, Any]]) -> str:
        """异步调用LLM分析代码变更diff。

        解决了CodeChangeAnalyzer._llm_analyze_changes()在同步方法中
        无法await异步LLM调用的问题。

        Args:
            commits: commit信息列表（含diff）

        Returns:
            LLM分析结果摘要（最多500字符）
        """
        llm_config = self._config.get_config().llm
        if not llm_config.api_key:
            return ""

        provider = self._create_llm_provider(llm_config)
        if provider is None:
            return ""

        # 构建diff内容
        diffs_summary = []
        for c in commits:
            diff = c.get("diff", "")
            if diff:
                diff_preview = diff[:3000]
                diffs_summary.append(
                    f"Commit: {c.get('message', '')}\n"
                    f"Files: {', '.join(c.get('files_changed', []))}\n"
                    f"Diff preview:\n{diff_preview}"
                )

        if not diffs_summary:
            return ""

        combined = "\n---\n".join(diffs_summary[:5])

        system_prompt = (
            "你是一个资深代码审查专家。请**仅基于代码变更（diff）本身**进行分析。\n"
            "重要原则：\n"
            "- 代码变更是唯一可信的证据，不要根据故障描述做推测\n"
            "- 区分'删除代码'和'将代码移入条件分支'是完全不同的操作\n"
            "- 如果diff中删除的行和新增的行内容相似，通常是代码移动/重组，而非删除\n"
            "- 只描述代码实际做了什么，不要臆测业务背景\n"
            "请用简短的中文回答。"
        )
        user_prompt = (
            "请分析以下代码变更，仅基于diff内容：\n"
            "1. 代码实际做了什么改动（区分新增/删除/移动）\n"
            "2. 修改前后的行为差异\n"
            "3. 这个改动的核心目的\n"
            "4. 潜在风险（包括可能的副作用）\n\n"
            f"代码变更：\n{combined}\n\n"
            "请用3-5句话总结。"
        )

        try:
            result = await provider.generate(system=system_prompt, user=user_prompt)
            return str(result)[:500]
        except Exception as e:
            from loguru import logger

            logger.warning(f"LLM代码分析失败: {e}")
            return ""

    def _generate_report(
        self,
        task_data: dict[str, Any],
        preprocessed: dict[str, Any],
        labels: list[dict] | None,
        root_causes: list[dict] | None,
        violations: list[dict] | None = None,
        code_change_analysis: dict[str, Any] | None = None,
        standard_matches: list[dict] | None = None,
        conclusion_review: dict[str, Any] | None = None,
        delphi_review: dict[str, Any] | None = None,
        improvements: list[dict[str, Any]] | None = None,
    ) -> str:
        """Generate report for task.

        实现住在 ReportHandler.generate_report（唯一一份）：兜底填充句只在那一处
        生成，且仅当没有结构化 improvements 时才使用。
        """
        return self._get_report_handler().generate_report(
            task_data,
            preprocessed,
            labels,
            root_causes,
            violations=violations,
            code_change_analysis=code_change_analysis,
            standard_matches=standard_matches,
            conclusion_review=conclusion_review,
            delphi_review=delphi_review,
            improvements=improvements,
            format=self._pipeline_config.report_format,
        )
