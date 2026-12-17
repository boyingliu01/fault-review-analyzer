"""Pipeline 的配置/结果数据类、阶段常量与落库载荷映射（从 pipeline.py 拆出）。

为什么拆（Gate 4 clean-code.large-file，2026-12-17）：`src/analyzer/pipeline.py`
曾 2078 行，其中 `PipelineConfig`/`PipelineResult` 两个数据类、`STAGE_*` 阶段常量与
`analysis_payload` 落库映射是**纯数据面**——不含任何编排逻辑，搬到本模块后
`pipeline.py` 只剩编排器本体，且这些名字仍从 `src.analyzer.pipeline` re-export
（`from src.analyzer.pipeline import PipelineConfig` 等既有导入一行都不用改）。
函数体原样搬运，行为不变。
"""

from collections.abc import Callable
from dataclasses import asdict, dataclass, field, is_dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from src.analysis.sql_change_analyzer import SqlChangeSummary
from src.core.models import DegradationNote, SqlProbeAttempt
from src.core.task_models import SqlScript
from src.report.generator import ReportFormat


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
