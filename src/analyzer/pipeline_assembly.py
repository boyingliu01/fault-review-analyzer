"""依赖装配、资源懒建与生命周期（三个 mixin，从 pipeline.py 拆出，Gate 4 large-file，2026-12-17）。

`src/analyzer/pipeline.py` 曾 2078 行：`AnalysisPipeline` 既做六阶段编排，又背着
"依赖从哪来（懒建 getter + handler 装配）"与"资源怎么关（close 生命周期）"两坨
与顺序无关的代码。按内聚整块搬进三个 mixin，**调用面完全不变**——
`pipeline._get_fetch_handler()`、`await pipeline.close()`、
`async with AnalysisPipeline(...)` 照旧，`patch.object(pipeline, "_get_cache_manager")`
这类既有注入点也照旧生效（属性解析走继承）。

⚠️ mixin 方法体在 mixin 类上做类型检查，而属性实际由 `AnalysisPipeline.__init__`
赋值——`_PipelineDeps` 只登记名字与形状（Any），不产生任何运行时属性。
`create_llm_provider` / 复审器的构造留在 pipeline.py：既有测试按
`src.analyzer.pipeline.create_llm_provider` 模块属性 patch，搬走会让 patch 静默失效。
"""

from collections.abc import Awaitable, Callable
from inspect import isawaitable
from typing import Any

from src.analysis.code_change_analyzer import CodeChangeAnalyzer
from src.analysis.standards_matcher import StandardsMatcher
from src.analysis.violation_detector import ViolationDetector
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
from src.analyzer.labeling import LabelGenerator
from src.analyzer.pipeline_models import PipelineConfig, PipelineResult
from src.api.client import APIClient
from src.cache.manager import CacheManager
from src.clustering.analyzer import ClusterAnalyzer
from src.config.manager import ConfigManager
from src.core.task_models import TaskInfo
from src.embedding.generator import EmbeddingGenerator
from src.knowledge.manager import StandardsManager


class _PipelineDeps:
    """AnalysisPipeline.__init__ 建立的依赖与编排面契约（供各 mixin 做类型检查）。

    mixin 的方法体按本类做类型检查，属性与跨 mixin 的 getter 实际由
    `AnalysisPipeline`（含各 mixin 自己）实现；这里只登记名字与形状，
    **不产生任何运行时属性**（纯注解）。`warn_return_any` 开着，所以会被
    `return` 出去的 getter 一律给精确类型，不一律 Any。
    """

    # 懒建资源（__init__ 里初始化为 None）
    _api_client: APIClient | None
    _cache_manager: CacheManager | None
    _embedding_generator: EmbeddingGenerator | None
    _cluster_analyzer: ClusterAnalyzer | None
    _code_change_analyzer: CodeChangeAnalyzer | None
    _violation_detector: ViolationDetector | None
    _standards_matcher: StandardsMatcher | None
    _label_generator: LabelGenerator | None
    _root_cause_analyzer: Any
    _deep_root_cause_analyzer: Any
    _report_generator: Any
    # handler 装配（#13 收口后实现住在 handlers/*）
    _fetch_handler: FetchHandler | None
    _preprocess_handler: PreprocessHandler | None
    _cluster_handler: ClusterHandler | None
    _code_analysis_handler: CodeAnalysisHandler | None
    _reuse_handler: ReuseHandler | None
    _review_handler: ReviewHandler | None
    _standards_handler: StandardsHandler | None
    _analyze_handler: AnalyzeHandler | None
    _report_handler: ReportHandler | None
    # 共享协作者
    _config: ConfigManager
    _pipeline_config: PipelineConfig
    _llm_providers: list[Any]
    _preprocessor: Any
    _image_evidence_extractor: Any
    _rules_engine: Any
    # 留在 AnalysisPipeline 的方法（mixin 会调用）
    _create_llm_provider: Any
    _get_delphi_reviewer: Any
    _get_conclusion_reviewer: Any
    _check_rules: Any
    run_single: Callable[[int], Awaitable[PipelineResult]]
    _fetch_task: Callable[[int], Awaitable[TaskInfo | None]]
    # 跨 mixin 引用的 getter（实现住在另一个 mixin；MRO 里 mixin 先于本契约解析到真身）
    _get_api_client: Callable[[], APIClient]
    _get_cache_manager: Callable[[], CacheManager]
    _get_embedding_generator: Callable[[], EmbeddingGenerator]
    _get_cluster_analyzer: Callable[[], ClusterAnalyzer]
    _get_code_change_analyzer: Callable[[], CodeChangeAnalyzer]
    _get_violation_detector: Callable[[], ViolationDetector]
    _get_standards_matcher: Callable[[], StandardsMatcher]
    _get_preprocess_handler: Callable[[], PreprocessHandler]
    _get_cluster_handler: Callable[[], ClusterHandler]
    _get_report_handler: Callable[[], ReportHandler]


class CloseLifecycleMixin(_PipelineDeps):
    """资源关闭与异步上下文管理器：close() 按固定顺序关完全部资源再抛首个错误。"""

    async def _close_quietly(self, closer: Any) -> BaseException | None:
        """关一个资源；返回**首个**错误（后续错误不覆盖，与旧实现一致）。

        非阻塞、不抛：任何 `BaseException` 都暂存下来交回调用方，
        让 `close()` 能把每一类资源都关完再抛首个错误（见 `close` 的 docstring）。

        ⚠️ **按调用的返回形态决定是否 await**：`APIClient.close` / `EmbeddingGenerator.close` /
        `LLMProvider.close` 是 async，而 `CacheManager.close` 是**同步**方法。
        旧实现正是逐段写才对上的——统一 `await` 会在 sync 资源上炸
        `TypeError: object NoneType can't be used in 'await' expression`。
        """
        try:
            outcome = closer()
            if isawaitable(outcome):
                await outcome
        except BaseException as error:  # noqa: BLE001 暂存关闭失败，继续关其余资源
            return error
        return None

    @staticmethod
    def _closers_of(
        api_client: Any, embedding_generator: Any, llm_providers: list[Any], cache_manager: Any
    ) -> list[Any]:
        """按**关闭顺序**收集所有非空资源的 close 可调用（None 的跳过）。

        顺序固定为：API 客户端 → embedding → 各 LLM provider → 缓存。
        ⚠️ 最后一个是**同步** close，前面几个是 async——由 `_close_quietly` 自行判别。
        """
        closers = [
            resource.close for resource in (api_client, embedding_generator) if resource is not None
        ]
        closers.extend(provider.close for provider in llm_providers)
        if cache_manager is not None:
            closers.append(cache_manager.close)
        return closers

    async def _close_all(self, closers: list[Any]) -> BaseException | None:
        """依次关闭，返回**首个**错误（后续不覆盖；关完才返回，不中途抛）。"""
        first_error: BaseException | None = None
        for closer in closers:
            error = await self._close_quietly(closer)
            if first_error is None:
                first_error = error
        return first_error

    async def close(self) -> None:
        """Close all owned resources.

        四段 `except BaseException` 不是吞异常：必须先让每一类资源都有机会关闭
        （漏关会泄漏 httpx 连接与 SQLite 句柄），再把首个错误在末尾原样上抛。
        用 BaseException 而非 Exception 是为了让 `asyncio.CancelledError`（3.8+
        继承 BaseException）也走"关完再抛"，否则取消信号会让后面的资源永远关不上。
        """
        # 先摘下来再关：即使关闭过程中抛错，字段也已置空，重复 close 不会二次关闭。
        api_client, self._api_client = self._api_client, None
        embedding_generator, self._embedding_generator = self._embedding_generator, None
        llm_providers, self._llm_providers = self._llm_providers, []
        cache_manager, self._cache_manager = self._cache_manager, None

        closers = self._closers_of(api_client, embedding_generator, llm_providers, cache_manager)
        first_error = await self._close_all(closers)
        if first_error is not None:
            raise first_error


class HandlerAssemblyMixin(_PipelineDeps):
    """handler 装配（#13 收口）：实现住在 src/analyzer/handlers/*，这里只按配置懒建。

    每个分析步骤的**实现**住在 handlers/*，本 mixin 只负责按配置装配依赖
    （懒建、生命周期归 AnalysisPipeline.close()）与编排顺序。handler 需要
    "用时才建"的依赖，因此注入的是工厂而不是实例：提前建 APIClient 会打开
    httpx 连接，让"纯离线读缓存"也付网络初始化的代价。
    """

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

    def _get_preprocess_handler(self) -> PreprocessHandler:
        """Get or create the preprocess handler, synced with pipeline-owned instances."""
        if self._preprocess_handler is None:
            self._preprocess_handler = PreprocessHandler()
        handler = self._preprocess_handler
        # 每次委托前同步：调用方（含测试）替换的是 pipeline 上的这两个实例，
        # 不同步就会有一半人拿到旧对象。
        handler.set_preprocessor(self._preprocessor)
        handler.set_image_evidence_extractor(self._image_evidence_extractor)
        return handler

    def _get_cluster_handler(self) -> ClusterHandler:
        """Get or create the cluster handler, wired to pipeline's lazy factories."""
        if self._cluster_handler is None:
            self._cluster_handler = ClusterHandler(
                cluster_analyzer_factory=lambda: self._get_cluster_analyzer(),
                code_change_analyzer_factory=lambda: self._get_code_change_analyzer(),
                label_generator_factory=lambda: self._ensure_label_generator(),
            )
        handler = self._cluster_handler
        # 工厂写成 lambda 而不是绑定方法：patch.object(pipeline, "_get_cluster_analyzer")
        # 换的是实例属性，捕获绑定方法会把 patch 之前的旧实现冻在 handler 里。
        if self._label_generator is not None:
            handler.set_label_generator(self._label_generator)
        return handler

    def _get_code_analysis_handler(self) -> CodeAnalysisHandler:
        """Get or create the code analysis handler, wired to pipeline's lazy factories."""
        if self._code_analysis_handler is None:
            self._code_analysis_handler = CodeAnalysisHandler(
                code_change_analyzer_factory=lambda: self._get_code_change_analyzer(),
                violation_detector_factory=lambda: self._get_violation_detector(),
                llm_provider_factory=lambda: self._get_code_analysis_llm_provider(),
            )
        # 依赖全部写成 lambda 而不是绑定方法：`patch.object(pipeline,
        # "_get_code_change_analyzer")`、`patch.object(pipeline, "_create_llm_provider")`
        # 都是既有注入点，捕获绑定方法会把 patch 之前的实现冻在建 handler 那一刻。
        return self._code_analysis_handler

    def _get_code_analysis_llm_provider(self) -> Any | None:
        """diff 语义分析用的 LLM provider；未配置 api_key 时返回 None（不建连接）。"""
        llm_config = self._config.get_config().llm
        if not llm_config.api_key:
            return None
        return self._create_llm_provider(llm_config)

    def _get_reuse_handler(self) -> ReuseHandler:
        """Get or create the duplicate-reuse handler (cache manager resolved per call)."""
        if self._reuse_handler is None:
            # lambda 读当前属性：`pipeline._cache_manager = None/MagicMock()` 是
            # 既有注入路径，构造期取实例会让它失效。
            self._reuse_handler = ReuseHandler(cache_manager_factory=lambda: self._cache_manager)
        return self._reuse_handler

    def _get_review_handler(self) -> ReviewHandler:
        """Get or create the Delphi review handler, wired to pipeline's reviewers."""
        if self._review_handler is None:
            # 工厂写 lambda：复审器在本类按配置懒建（provider 要登记进
            # `_llm_providers` 由 `close()` 收尾），且 `pipeline._conclusion_reviewer
            # = fake` 这类注入必须每次调用重新解析。
            self._review_handler = ReviewHandler(
                violation_reviewer_factory=lambda: self._get_delphi_reviewer(),
                conclusion_reviewer_factory=lambda: self._get_conclusion_reviewer(),
            )
        return self._review_handler

    def _get_standards_handler(self) -> StandardsHandler:
        """Get or create the standards handler (matcher resolved per call)."""
        if self._standards_handler is None:
            # lambda 而不是绑定方法：`patch.object(pipeline, "_get_standards_matcher")`
            # 是既有注入点，构造期取绑定方法会把 patch 之前的实现冻在 handler 里。
            self._standards_handler = StandardsHandler(
                matcher_factory=lambda: self._get_standards_matcher()
            )
        return self._standards_handler

    def _ensure_label_generator(self) -> LabelGenerator:
        """Build the label generator once, reusing the pipeline's LLM provider factory.

        LLM provider 的创建权与关闭权都在本类（`_create_llm_provider` 会登记进
        `_llm_providers`，由 `close()` 收尾），所以这段装配逻辑不下沉到 handler。
        """
        if self._label_generator is None:
            llm_config = self._config.get_config().llm
            provider = self._create_llm_provider(llm_config) if llm_config.api_key else None
            self._label_generator = LabelGenerator(llm_provider=provider)
        return self._label_generator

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


class ResourceFactoryMixin(_PipelineDeps):
    """重量级依赖的懒建工厂：embedding / 聚类 / 违规检测 / 规范匹配等。

    每个 getter 都是"首次用到才建、建好缓存在 pipeline 实例上"；工厂里的
    `self._create_llm_provider` 每次委托都重新解析——既有注入点
    `patch.object(pipeline, "_create_llm_provider")` 因此始终生效。
    """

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

    def _get_violation_detector(self) -> ViolationDetector:
        """Get or create ViolationDetector with real standards."""
        if self._violation_detector is None:
            standards_manager = StandardsManager()
            self._violation_detector = ViolationDetector(standards_manager)
        return self._violation_detector
