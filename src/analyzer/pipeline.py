from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, field, is_dataclass
from inspect import isawaitable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from loguru import logger
from pydantic import BaseModel

from src.analysis.code_change_analyzer import CodeChangeAnalyzer
from src.analysis.improvement_recommender import regenerate_improvements
from src.analysis.root_cause import ExistingFaultAnalysis
from src.analysis.root_cause import RootCauseAnalyzer as DeepRootCauseAnalyzer
from src.analysis.sql_change_analyzer import (
    SqlChangeSummary,
    build_sql_evidence_text,
    parse_sql_scripts,
)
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
from src.analyzer.image_evidence import ImageEvidenceExtractor
from src.analyzer.introduce_diff import (
    INTRODUCE_STATUS_DEGRADED,
    IntroduceDiffOutcome,
)
from src.analyzer.labeling import LabelGenerator
from src.analyzer.llm_provider import create_llm_provider
from src.analyzer.review import ConclusionReviewer, DelphiViolationReviewer
from src.api.client import APIClient
from src.cache.manager import CacheManager
from src.clustering.analyzer import ClusterAnalyzer
from src.config.manager import ConfigManager
from src.core.models import DegradationNote, SqlProbeAttempt
from src.core.preprocess_models import ProcessedTask, TextSegment
from src.core.task_models import SqlScript, TaskInfo
from src.embedding.generator import EmbeddingGenerator
from src.knowledge.manager import StandardsManager
from src.preprocessor.processor import DataPreprocessor
from src.report.generator import ReportFormat, ReportGenerator
from src.rules.engine import RulesEngine
from src.utils.logger import use_correlation_id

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
    #: 除主格式外还要渲染哪些格式（渲染发生在报告阶段、映射只有一份，见
    #: `_generate_result_report`）。单故障复盘 skill 用它一次拿到 JSON + HTML。
    extra_report_formats: tuple[ReportFormat, ...] = ()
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
    # #64：匹配**成因**（StandardsMatchResult.match_mode）。None=本步未执行；非 None=已执行，
    # 此时报告必须渲染"规范匹配"节，哪怕条款为空——空条款有四种不同含义。
    standards_match_mode: str | None = None
    improvements: list[dict] | None = None  # 改进建议与行动项
    delphi_review: dict[str, Any] | None = None  # 违规 Delphi 复审记录（共识裁决审计）
    conclusion_review: dict[str, Any] | None = None  # 结论域 Delphi 复审记录（复盘结论裁决审计）
    cluster_id: int | None = None
    report: str = ""
    #: 按 `PipelineConfig.extra_report_formats` 额外渲染的报告，键是 `ReportFormat.value`。
    #: 与 `report` 同源同一次渲染，差别只在格式——这样"多要一种格式"不必有人
    #: 再把 result→入参 的映射抄一遍（抄一份就会漏字段，见 #26 预研事实 4）。
    reports: dict[str, str] = field(default_factory=dict)
    error: str = ""
    image_evidence: str = ""  # 图片证据文本（无则空串，供报告/UI展示）
    #: 本次执行的**降级登记**（#32）：每条说明"这一步没拿到证据、结论是在缺什么的情况下
    #: 得出的"。由各 handler 在降级点显式 append（不靠日志反推），随报告进产物。
    #:
    #: 缺省必须是**空列表**而不是 None：老缓存记录/旧构造点读出来也要是 `[]`
    #: （批次4 已立"缺字段以确定性空值表达"的先例），否则读产物的人要同时处理
    #: "没有降级"与"字段缺失"两种空形状。
    degradations: list[DegradationNote] = field(default_factory=list)
    #: 六阶段执行状态元信息（#26 REQ-3）：键 = 阶段名（见 STAGE_FETCH 等常量），
    #: 值 = `success | no_material | degraded | failed`。
    #:
    #: 与 `degradations` 互补不重复：stage_status 是**机器可判**的枚举（Agent 按它
    #: 决定产物可不可直接采信），degradations 是**人读**的降级注记。degraded 的判定
    #: 通道就是"该阶段边界内新增了 degradations"，二者天然一致。
    #:
    #: 缺省必须是**空 dict**：老缓存/旧构造点读出来也是 `{}`（读侧 truthy 过滤后
    #: 键不存在，与"没有这个字段"同形，读的人不用处理两种空形状）。
    stage_status: dict[str, str] = field(default_factory=dict)
    #: 数据库模型变更脚本证据（#51）。脱敏边界（设计 R-6）：**原始脚本
    #: `sql_scripts` 只存在于内存态**（LLM prompt 与本地调试），刻意**不进**
    #: `_ANALYSIS_PAYLOAD_RESULT_FIELDS`——对外载荷（JSON/HTML）只出
    #: 确定性解析事实 `sql_change_summary` 与回退留痕 `sql_probe_chain`。
    #:
    #: 缺省空列表 / None：老缓存缺键时读侧 falsy 跳过，与"没有"同形。
    sql_scripts: list[SqlScript] = field(default_factory=list)
    sql_change_summary: SqlChangeSummary | None = None
    sql_probe_chain: list[SqlProbeAttempt] = field(default_factory=list)
    processing_time: float = 0.0  # 处理耗时（秒，不含 LLM 调用延迟）


#: stage_status 的合法取值（#26 REQ-3）。
STAGE_SUCCESS = "success"
STAGE_NO_MATERIAL = "no_material"
STAGE_DEGRADED = "degraded"
STAGE_FAILED = "failed"

#: run_single 的八个阶段键（#26 REQ-3 七键 + #51 新增 sql_evidence）。
#: improvements 归入 analysis，结论域与违规域两处 Delphi 复审聚合为 delphi_review。
STAGE_FETCH = "fetch"
STAGE_PREPROCESS = "preprocess"
STAGE_RULES = "rules"
STAGE_CODE_CHANGE = "code_change"
STAGE_SQL_EVIDENCE = "sql_evidence"
STAGE_ANALYSIS = "analysis"
STAGE_DELPHI_REVIEW = "delphi_review"
STAGE_STANDARDS_MATCH = "standards_match"
STAGE_INTRODUCE_DIFF = "introduce_diff"


def _all_no_material(statuses: list[str]) -> bool:
    """非空且**每一项**都是 no_material。

    空列表**不算**"均 no_material"——没有子阶段时该报 success，不是 no_material。
    """
    return bool(statuses) and all(s == STAGE_NO_MATERIAL for s in statuses)


def aggregate_stage_status(statuses: list[str]) -> str:
    """聚合子阶段状态为 delphi_review 一键的取值（#26 REQ-3 定稿规则）。

    任一 failed → failed；均 no_material → no_material；任一 degraded → degraded；
    否则 success。

    ⚠️ 判定顺序即优先级，不可重排：`failed` 最高，`no_material` 次之
    （且要求**非空**列表），`degraded` 再次。
    """
    if STAGE_FAILED in statuses:
        return STAGE_FAILED
    if _all_no_material(statuses):
        return STAGE_NO_MATERIAL
    if STAGE_DEGRADED in statuses:
        return STAGE_DEGRADED
    return STAGE_SUCCESS


#: PipelineResult → 分析产物的字段清单（#67 方案 A）。
#: 与 report 命令读取面 `_ANALYSIS_FIELDS` 的对应关系由
#: tests/analyzer/test_analysis_payload.py 锁住（segments 在 preprocessed 里，
#: 其余 9 键与 result 字段同名）。新增分析产物字段时两侧必须同步。
_ANALYSIS_PAYLOAD_RESULT_FIELDS = (
    "labels",
    "root_causes",
    "violations",
    "code_change_analysis",
    "standard_matches",
    "standards_match_mode",
    "conclusion_review",
    "delphi_review",
    "improvements",
    # #26 REQ-3：六阶段执行状态元信息。空 dict 在写侧丢弃（truthy 过滤）——
    # 老缓存没有这个键，读侧同形。
    "stage_status",
    # #51：数据库模型变更证据。脱敏边界（设计 R-6）：原始 sql_scripts 刻意
    # 不进载荷；外发的是确定性解析事实与回退留痕。
    "sql_change_summary",
    "sql_probe_chain",
    # 深度根因（5 层追问）：`RootCauseAnalysisResult` 是 dataclass，
    # `_jsonify_value` 已支持；写侧 truthy 过滤，老缓存缺键读侧同形。
    "deep_root_causes",
)


def _dump_model(value: BaseModel) -> dict[str, Any]:
    """pydantic 模型 → JSON 安全 dict（`mode="json"`，datetime 等也能落 JSON）。"""
    return value.model_dump(mode="json")


def _dump_one(item: Any) -> Any:
    """列表内单个元素：pydantic 就转，其余原样（非 pydantic 元素不许被拷贝成新对象）。"""
    if isinstance(item, BaseModel):
        return _dump_model(item)
    return item


def _jsonify_list(value: list[Any]) -> Any:
    """列表分支：含 pydantic 元素才重建（逐元素转换），否则**原样返回同一对象**。

    原样返回很重要：无谓拷贝会改变下游同一性判断。
    """
    if not any(isinstance(item, BaseModel) for item in value):
        return value
    return [_dump_one(item) for item in value]


def _jsonify_value(value: Any) -> Any:
    """把值转成 JSON 安全形态（#51）。

    - `BaseModel` → `model_dump(mode="json")`
    - `dataclass` 实例 → `asdict`（深度根因是 dataclass，不是 pydantic）
    - 含上述元素的 list → 逐元素转换（**仅**在确有必要时才重建列表，
      否则原样返回，避免无谓拷贝改变下游同一性）
    - 其余原样返回
    """
    if isinstance(value, BaseModel):
        return _dump_model(value)
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    if isinstance(value, list):
        return _jsonify_list(value)
    return value


def analysis_payload(result: PipelineResult) -> dict[str, Any]:
    """PipelineResult → 分析产物 dict（#67 写侧落库的**唯一**映射）。

    键 = report 命令读取面契约（`_ANALYSIS_FIELDS`）；值走 truthy 过滤——
    与读侧 `_analysis_kwargs` 的取值语义**刻意一致**：空列表在写侧丢弃、
    读侧同样跳过 falsy，两侧对"没有"的判定天然一致（R1-B/C 空值语义讨论的结论）。
    例外是 `standards_match_mode`（#64 的"空也有含义"信号）：非空字符串恒存活。
    """
    payload: dict[str, Any] = {}
    if result.preprocessed and result.preprocessed.get("segments"):
        payload["segments"] = result.preprocessed["segments"]
    for key in _ANALYSIS_PAYLOAD_RESULT_FIELDS:
        value = getattr(result, key, None)
        if value:
            # #51：pydantic 值在写侧统一落成 JSON 安全 dict（缓存层 json.dumps
            # 无自定义 encoder，pydantic 对象直塞会在落库处炸成降级）。
            payload[key] = _jsonify_value(value)
    return payload


#: sql_evidence 三级回退链的级名（顺序 = 探查顺序，审计依赖它）。
_SQL_LEVELS = ("introduce", "relationship")


class _SqlProber:
    """sql_evidence 的单号级探查器（#51）：自带"已处理级"台账与留痕副作用。

    存在的理由：`_collect_sql_evidence` 的内层闭包原先既做探查、又维护
    `probed_levels` 台账、又负责补 `skipped` 留痕，三件事缠在一个函数里。
    抽成对象后，主流程只剩"按顺序试三级、命中即止"。
    """

    def __init__(self, pipeline: "AnalysisPipeline", result: PipelineResult) -> None:
        self._pipeline = pipeline
        self._result = result
        self._probed_levels: set[str] = set()

    async def probe(self, level: str, task_no: str) -> bool:
        """单号级探查。返回是否命中；空/异常分别留痕，异常另登记降级。"""
        self._probed_levels.add(level)
        try:
            scripts = await self._pipeline._get_api_client().get_task_sql(task_no)
        except Exception as error:  # noqa: BLE001 与顶层兜底同纪律：只记类别不透传消息
            self._record_probe_error(level, task_no, error)
            return False
        if scripts:
            self._record_hit(level, task_no, scripts)
            return True
        self._result.sql_probe_chain.append(
            SqlProbeAttempt(level=level, request=task_no, outcome="empty")
        )
        return False

    def _record_probe_error(self, level: str, task_no: str, error: Exception) -> None:
        """取数异常：warning 日志 + probe_chain(error) + 登记降级。"""
        logger.bind(
            task_id=self._result.task_id,
            stage="sql_evidence",
            level=level,
            exception_type=type(error).__name__,
        ).warning("SQL 取数异常 | level={} | 单号见 probe_chain", level)
        self._result.sql_probe_chain.append(
            SqlProbeAttempt(
                level=level,
                request=task_no,
                outcome="error",
                detail=type(error).__name__,
            )
        )
        self._result.degradations.append(
            DegradationNote(
                step=f"sql_evidence.{level}",
                reason=(
                    f"SQL 脚本取数通道异常（{level} 级，单号 {task_no}，"
                    f"异常类别见 sql_probe_chain）"
                ),
                impact="数据库模型变更类证据缺失",
            )
        )

    def _record_hit(self, level: str, task_no: str, scripts: list[Any]) -> None:
        """命中：留痕 + 脚本并入 `result.sql_scripts`。"""
        self._result.sql_probe_chain.append(
            SqlProbeAttempt(
                level=level,
                request=task_no,
                outcome="hit",
                detail=f"{len(scripts)} 条脚本",
            )
        )
        self._result.sql_scripts.extend(scripts)

    async def try_introduce_level(self, introduce_no: str, fault_no: str) -> bool:
        """第②级：有可用引入单号才探查；否则补 `skipped` 留痕并记账。"""
        if introduce_no and introduce_no != fault_no:
            return await self.probe("introduce", introduce_no)
        self._result.sql_probe_chain.append(
            SqlProbeAttempt(level="introduce", request="", outcome="skipped")
        )
        # 走查确认轮修复：skipped 也计入已处理级，防命中补痕循环重复追加
        self._probed_levels.add("introduce")
        return False

    def fill_skipped_levels(self, hit: bool) -> None:
        """命中即止：为跳过的后续级补 skipped 留痕（顺序 = 探查顺序，审计可辨）。"""
        if not hit:
            return
        for level in _SQL_LEVELS:
            if level not in self._probed_levels:
                self._result.sql_probe_chain.append(
                    SqlProbeAttempt(level=level, request="", outcome="skipped")
                )


def _is_dataclass_instance(value: Any) -> bool:
    """是否为 dataclass **实例**。

    `asdict` 的类型签名只接受实例（不接受 class），而 `is_dataclass()` 对
    class 也返回 True，故必须再排除 `type`。
    """
    return is_dataclass(value) and not isinstance(value, type)


def _deep_root_cause_dicts(deep: Any) -> list[dict[str, Any]] | None:
    """深度根因结果 → 报告层吃的 dict 列表（未开启/无结果时返回 None）。"""
    causes = getattr(deep, "deep_root_causes", None) if deep else None
    if not causes:
        return None
    return [asdict(c) for c in causes if _is_dataclass_instance(c)]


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

    async def __aenter__(self) -> "AnalysisPipeline":
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: object,
    ) -> None:
        await self.close()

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

    def _record_unexpected_failure(
        self, result: PipelineResult, task_id: int, error: Exception
    ) -> None:
        """顶层兜底：记结构化摘要（不含任何变量值），并给对外的安全错误文案。

        #31（方案③ 摘要 + 关联 ID）：兜底此前只留 exception_type，代价是**对内也
        掩蔽**——线上某单失败后只能拿到"RuntimeError + task_id"，不知炸在哪一步，
        只能翻 traceback。这里补一份**结构化摘要**：异常**最内层**的
        文件名:行号 + 抛异常的函数名 + 异常类型 + 本单执行到哪一步(operation)。

        为什么这样不破坏既有不变式：摘要里**一个变量值都不带**——没有 str(error)、
        没有源码行文本、没有异常 args。被测试钉住的契约是"日志不含异常消息体"
        （tests/analyzer/test_pipeline_refactored.py::test_run_single_redacts_unexpected_exception
        用 sentinel 字符串同时锁 result 与 log 两侧），本摘要天然满足它：
        文件名/行号/函数名/异常类型都不是异常消息。

        安全掩蔽：意外异常消息可能含敏感内容（URL/密钥/SQL），不写入对外结果；
        排查通过日志中的 correlation_id + exception_type + task_id 关联。
        """
        summary = self._exception_summary(error)
        logger.bind(
            task_id=task_id,
            exception_type=type(error).__name__,
            exception_site=summary,
        ).error("Analysis pipeline failed | site={}", summary)
        result.error = "Analysis failed due to an internal error"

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

    @staticmethod
    def _warn_sql_ready_signal(result: PipelineResult, task_id: int) -> None:
        """R-4 就绪信号（warning 级，走查 arch-R2-5 收紧条件）。

        ① 取到脚本但无解析产物——解析/装配缺陷；② 链上无任何探查留痕——编排缺陷。
        两者互斥（先判"有 hit"，再看是否整条链空）。
        """
        if any(a.outcome == "hit" for a in result.sql_probe_chain):
            logger.bind(task_id=task_id).warning(
                "sql_evidence 命中脚本但解析产物缺失（解析/装配缺陷信号）"
            )
        elif not result.sql_probe_chain:
            logger.bind(task_id=task_id).warning(
                "sql_evidence 阶段既无解析产物也无探查留痕（编排异常信号）"
            )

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

    def _record_relationship_error(
        self, fault_no: str, result: PipelineResult, error: Exception
    ) -> None:
        """第③级查询异常：留痕 + 登记降级，返回 False 由调用方接管（不冒泡）。"""
        logger.bind(
            task_id=result.task_id, stage="sql_evidence", exception_type=type(error).__name__
        ).warning("主从单关系查询异常 | 单号 {} | 见 probe_chain", fault_no)
        result.sql_probe_chain.append(
            SqlProbeAttempt(
                level="relationship",
                request=fault_no,
                outcome="error",
                detail=type(error).__name__,
            )
        )
        result.degradations.append(
            DegradationNote(
                step="sql_evidence.relationship",
                reason="主从单关系查询异常（异常类别见 sql_probe_chain）",
                impact="数据库模型变更类证据缺失（回退链第③级不可用）",
            )
        )

    @staticmethod
    def _related_task_list(item: dict[str, Any]) -> list[Any]:
        """取一项的 `relatedTaskList`；缺失/null 时给空列表。"""
        return item.get("relatedTaskList") or []

    @staticmethod
    def _related_no_of(related: dict[str, Any]) -> str:
        """取一条关联记录的 `apiTask.taskNo`（strip；缺失/空 ⇒ 空串）。"""
        api_task = related.get("apiTask") or {}
        return str(api_task.get("taskNo") or "").strip()

    @classmethod
    def _iter_related_nos(cls, trunk_items: list[dict[str, Any]]) -> Iterator[str]:
        """逐个产出主从单响应里出现的关联单号（已 strip，可能为空串）。"""
        for item in trunk_items:
            for related in cls._related_task_list(item):
                yield cls._related_no_of(related)

    @classmethod
    def _collect_related_nos(cls, trunk_items: list[dict[str, Any]], seen: set[str]) -> list[str]:
        """从主从单响应里提取**去重且未见过的**关联单号（保持出现顺序）。

        `seen` 会被**就地更新**（与旧实现一致）：调用方传入的集合拿回去即含新收集的单号。
        """
        related_nos: list[str] = []
        for related_no in cls._iter_related_nos(trunk_items):
            if cls._is_new_no(related_no, seen):
                related_nos.append(related_no)
        return related_nos

    @staticmethod
    def _is_new_no(related_no: str, seen: set[str]) -> bool:
        """非空且未见过 ⇒ 记为已见并返回 True（就地更新 `seen`）。"""
        if not related_no:
            return False
        if related_no in seen:
            return False
        seen.add(related_no)
        return True

    async def _fetch_trunk_items(self, fault_no: str, result: PipelineResult) -> list[Any] | None:
        """取主从单关系；异常时留痕并返回 None（表示"第③级不可用"）。"""
        try:
            return await self._get_api_client().get_main_trunk_tasks(fault_no)
        except Exception as error:  # noqa: BLE001 只记类别不透传消息
            self._record_relationship_error(fault_no, result, error)
            return None

    async def _probe_relationship_level(
        self,
        fault_no: str,
        introduce_no: str,
        result: PipelineResult,
        _probe: Callable[[str, str], Any],
    ) -> bool:
        """回退链第③级：主从单关系解析（走查修复 tech-R2：异常与 _probe 同构降级）。"""
        trunk_items = await self._fetch_trunk_items(fault_no, result)
        if trunk_items is None:
            return False
        related_nos = self._collect_related_nos(trunk_items, {fault_no, introduce_no})
        if not related_nos:
            result.sql_probe_chain.append(
                SqlProbeAttempt(level="relationship", request=fault_no, outcome="empty")
            )
            return False
        for related_no in related_nos[:3]:  # 上限 3 个关联单，防批量拖慢
            if await _probe("relationship", related_no):
                return True
        return False

    @staticmethod
    def _review_stage_outcome(
        *,
        has_material: bool,
        produced: Any,
        before: int,
        result: PipelineResult,
    ) -> str:
        """复审阶段跑完后的状态映射（结论域与违规域共用，两域口径必须对称）。

        - 没有素材（无结论 / 无初筛候选）⇒ no_material
        - 复审器未启用/无凭据（产物 None）⇒ degraded
        - 否则按 degradations 增量：新增即 degraded，否则 success
        """
        if not has_material:
            return STAGE_NO_MATERIAL
        if produced is None:
            return STAGE_DEGRADED
        return STAGE_DEGRADED if len(result.degradations) > before else STAGE_SUCCESS

    def _log_review_failure(self, result: PipelineResult, domain: str, error: Exception) -> str:
        """复审异常：只记类别（不透传消息）+ 返回 failed（局部捕获不冒泡）。"""
        stage = f"{STAGE_DELPHI_REVIEW}.{domain}"
        logger.bind(
            task_id=result.task_id,
            stage=stage,
            exception_type=type(error).__name__,
        ).warning("Aux stage failed | stage={}", stage)
        return STAGE_FAILED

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

    @staticmethod
    def _exception_summary(error: BaseException) -> str:
        """异常的结构化**脱敏**摘要（#31 方案③）：`文件:行号 函数名（异常类型）`。

        只取 traceback **最内层**那一帧（真正抛出点，不是本兜底帧），且只取**位置与名字**
        ——不取 `str(error)`、不取异常 args、不取源码行文本。这样既能回答"炸在哪一步"
        （此前只能拿到 `RuntimeError` + task_id），又不违反"日志不含异常消息体"的既有契约
        （该契约由 `test_run_single_redacts_unexpected_exception` 用 sentinel 同时锁 result
        与 log 两侧）。

        任何一步取不到都退回降级形态（例如 `line=?` / `file=?`），**绝不**为了凑信息去
        `str(error)`——那正是要避免的泄露面。traceback 本身不可用时返回 "(site unknown)"。
        """
        tb = error.__traceback__
        if tb is None:
            return "(site unknown)"
        innermost = tb
        while innermost.tb_next is not None:
            innermost = innermost.tb_next
        frame = innermost.tb_frame
        filename = Path(frame.f_code.co_filename).name or "?"
        function = frame.f_code.co_name or "?"
        return f"{filename}:{innermost.tb_lineno} {function}() [{type(error).__name__}]"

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

    def _sql_evidence_text(self, result: PipelineResult) -> str:
        """组装数据库脚本证据段文本（#51；空 = 无脚本证据，不注入）。

        实现在 `build_sql_evidence_text`（与 Delphi 结论复审输入共用唯一一份）。
        """
        return build_sql_evidence_text(result.sql_scripts, result.sql_change_summary)

    def _inject_sql_evidence_segment(
        self, preprocessed: ProcessedTask, result: PipelineResult
    ) -> None:
        """把脚本证据段追加进 preprocessed.segments（#51 REQ-4，R-8 注入点）。

        只影响本次 LLM prompt（reasoning/labeling 都从 `preprocessed.segments`
        取段）；`result.preprocessed` 的对外快照在此之前已定型（脱敏边界 R-6：
        脚本原文不进外发载荷），故追加不会泄漏进报告/缓存。

        走查修复（arch-R2-2）：build_segment_details 对**每段**独立截
        `_MAX_SEGMENT_CHARS`，整段塞会在多脚本时把第 2 条起的脚本截没
        （正是 #51 指控的"证据被淹没"重现）——按"摘要一段 + 每脚本一段"拆分，
        每段头部+原文各吃各的预算。
        """
        summary_text = self._sql_evidence_text(result)
        if not summary_text:
            return
        parts = summary_text.split("\n【脚本")  # build_sql_evidence_text 的脚本分节符
        preprocessed.segments.append(
            TextSegment(task_id=preprocessed.task_id, type="sql_evidence", content=parts[0])
        )
        for chunk in parts[1:]:
            preprocessed.segments.append(
                TextSegment(
                    task_id=preprocessed.task_id,
                    type="sql_evidence",
                    content="【脚本" + chunk,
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
        """按配置生成报告。

        `result → 渲染入参` 的映射只在这里有一份：主格式写进 `result.report`，
        `extra_report_formats` 里点要的格式写进 `result.reports`。调用方（CLI /
        skill 入口 / API）要第二种格式时**只能走这条口**，不能再自己拼一遍入参——
        那份映射重复过一次的实际后果就是 #26 预研记下的"JSON 分支只 dump 5 个键"：
        报告静默少几个章节，没人发现。
        """
        self.rerender_result_report(task_data.model_dump(mode="json"), result)

    def rerender_result_report(self, task_dict: dict[str, Any], result: PipelineResult) -> None:
        """用 `result` 当前字段**重新渲染**报告到 `result.report(s)`。

        `result → 渲染入参` 的这一份映射只住在这里（`_generate_result_report` 也走它），
        因此"渲染完又改了 result 的某个字段、要再出一次产物"时不必在调用方重抄一遍入参
        ——#49 的场景正是如此：skill 入口在执行**之后**才把"本次没走向量通道 / 没做
        Delphi 复审"这些执行事实追加进 `result.degradations`，追加完必须让产物跟着变，
        否则那些事实仍旧只活在 stderr 上。

        入参取 `task_dict`（而非 `TaskInfo`）是因为重渲染发生在 run_single 之外，
        此时 `result.task_data` 已是 dict 形态。
        """
        if not self._pipeline_config.generate_report:
            return

        def render(fmt: ReportFormat) -> str:
            return self._generate_report(
                task_dict,
                result.preprocessed or {},
                result.labels,
                result.root_causes,
                violations=result.violations,
                code_change_analysis=result.code_change_analysis,
                standard_matches=result.standard_matches,
                conclusion_review=result.conclusion_review,
                delphi_review=result.delphi_review,
                improvements=result.improvements,
                degradations=result.degradations,
                standards_match_mode=result.standards_match_mode,
                stage_status=result.stage_status,
                # #51：pydantic → dict 归一（与 analysis_payload 写侧同口径），
                # 模板与 JSON 分支都吃 dict 形态。
                sql_change_summary=(
                    result.sql_change_summary.model_dump(mode="json")
                    if result.sql_change_summary
                    else None
                ),
                sql_probe_chain=[
                    attempt.model_dump(mode="json") for attempt in result.sql_probe_chain
                ],
                # 深度根因（5 层追问）：`deep_root_causes` 是
                # `RootCauseAnalysisResult`（dataclass），转 dict 后交给报告层。
                # 未开启 `analyze_root_cause_deep` 时为 None ⇒ 报告不渲染该块。
                deep_root_causes=_deep_root_cause_dicts(result.deep_root_causes),
                format=fmt,
            )

        result.report = render(self._pipeline_config.report_format)
        for fmt in self._pipeline_config.extra_report_formats:
            result.reports[fmt.value] = render(fmt)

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

    def _get_violation_detector(self) -> ViolationDetector:
        """Get or create ViolationDetector with real standards."""
        if self._violation_detector is None:
            standards_manager = StandardsManager()
            self._violation_detector = ViolationDetector(standards_manager)
        return self._violation_detector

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
        degradations: list[Any] | None = None,
        standards_match_mode: str | None = None,
        stage_status: dict[str, str] | None = None,
        sql_change_summary: dict[str, Any] | None = None,
        sql_probe_chain: list[dict[str, Any]] | None = None,
        deep_root_causes: list[dict[str, Any]] | None = None,
        format: ReportFormat | None = None,
    ) -> str:
        """Generate report for task.

        实现住在 ReportHandler.generate_report（唯一一份）：兜底填充句只在那一处
        生成，且仅当没有结构化 improvements 时才使用。

        `format` 缺省时取 `PipelineConfig.report_format`——调用方不该再各读一次配置，
        但同一份映射需要按别的格式渲染时（skill 要 JSON+HTML 两份）必须能指定。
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
            degradations=degradations,
            standards_match_mode=standards_match_mode,
            stage_status=stage_status,
            sql_change_summary=sql_change_summary,
            sql_probe_chain=sql_probe_chain,
            deep_root_causes=deep_root_causes,
            format=format or self._pipeline_config.report_format,
        )
