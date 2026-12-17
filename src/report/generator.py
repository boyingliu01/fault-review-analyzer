from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, Template, select_autoescape
from loguru import logger

from src.core.exceptions import ReportGenerationError
from src.core.report_models import (  # re-export，保持既有导入
    REPORT_FILE_EXTENSIONS,
    REVIEW_DISCLAIMER,
    ReportFormat,
)
from src.report.report_data import ChartData, ReportData, ReportType, TableData
from src.report.report_templates import (
    BATCH_TEMPLATE,
    CLUSTER_TEMPLATE,
    DEFAULT_HTML_TEMPLATE,
    DEFAULT_TEMPLATE,
)
from src.utils.helpers import normalize_evidence

from .models import BatchReport, ClusterReport
from .standards_wording import build_match_note

# #64 现象 A 的渲染形状：一个类别标题 + 该类别下的根因列表（顺序即首次出现顺序）。
RootCauseGroup = dict[str, Any]

#: generator 的公共面：4 个回流 re-export（report_data 拆出）+ 自有定义。
__all__ = [
    "ChartData",
    "REPORT_FILE_EXTENSIONS",
    "REVIEW_DISCLAIMER",
    "ReportData",
    "ReportFormat",
    "ReportGenerator",
    "ReportType",
    "TableData",
    "build_single_report_payload",
    "group_root_causes",
    "normalize_degradations",
    "parse_report_format",
]


def parse_report_format(value: str) -> ReportFormat:
    """把用户输入的格式名解析为 ReportFormat（大小写/空白无关）。

    给 CLI 用：让 --format 的取值在入口就失败并列出可选项，而不是走到渲染层
    才抛一句英文 "Unsupported report format"。
    """
    try:
        return ReportFormat(value.strip().lower())
    except ValueError:
        choices = ", ".join(sorted(f.value for f in ReportFormat))
        raise ValueError(f"不支持的报告格式 {value!r}，可选: {choices}") from None


def _degradation_note(step: Any, reason: Any, impact: Any) -> dict[str, str]:
    """组装一条降级记录；`reason` 为空则视为"没有这条"（返回空 dict）。

    ⚠️ `str(...)` 之前**不加** `or ""`：旧实现对 dict 来源就是裸 `str()`，
    所以 `{"reason": None}` 会变成字面量 `"None"` 并被保留。这里如实复刻，
    改掉就改变了产物文案（虽然那条记录本身是垃圾数据）。
    """
    text = str(reason).strip()
    if not text:
        return {}
    return {"step": str(step), "reason": text, "impact": str(impact)}


def _from_string(item: str) -> dict[str, str]:
    """`str` 来源：包成 step="skill" 的一条（原文即 reason）。"""
    text = item.strip()
    if not text:
        return {}
    return {"step": "skill", "reason": text, "impact": ""}


def _from_mapping(item: dict[str, Any]) -> dict[str, str]:
    """`dict` 来源：按 `step`/`reason`/`impact` 三个键取（缺键给空串）。"""
    return _degradation_note(item.get("step", ""), item.get("reason", ""), item.get("impact", ""))


def _from_object(item: Any) -> dict[str, str]:
    """pydantic 模型 / dataclass：按属性取值（取不到给空串）。

    与 dict 来源不同，这里属性**缺失或为 None** 时旧实现是 `or ""`，
    所以 None 归空串而不是字面量 "None" —— 两种来源的这个差异是原样保留的。
    """
    return _degradation_note(
        getattr(item, "step", "") or "",
        getattr(item, "reason", "") or "",
        getattr(item, "impact", "") or "",
    )


def _normalize_one(item: Any) -> dict[str, str]:
    """单条来源 → 归一后的 dict；空 dict 表示"这条不该进产物"。"""
    if isinstance(item, str):
        return _from_string(item)
    if isinstance(item, dict):
        return _from_mapping(item)
    return _from_object(item)


def normalize_degradations(
    degradations: Iterable[Any] | None,
) -> list[dict[str, str]]:
    """降级清单归一成载荷里的 dict 形状（#32 / #49）。

    两种来源都要吃得下，且**四种格式同源**：

    - `DegradationNote`（pydantic 模型，主 CLI 链路）：取 `step`/`reason`/`impact`；
    - `str`（skill 入口链路的执行事实文案，如"本次未走向量通道"）：包成
      `{"step": "skill", "reason": <原文>, "impact": ""}`，不让调用方为了塞一条
      字符串而现造一个模型。

    这里只做**形状**归一，不做措辞加工——登记点写的文案就是产物里的文案。降级清单
    只陈述执行事实，不陈述结论质量（不引入"产物可信度"评分，见使用说明 §6.2）。
    """
    return [note for note in map(_normalize_one, degradations or []) if note]


def group_root_causes(causes: Iterable[dict[str, Any]]) -> list[RootCauseGroup]:
    """按 `cause_type` 分组，**保留首次出现顺序**（#64 现象 A）。

    为什么不用模板里的 `root_causes | groupby('cause_type')`（实测否决）：jinja 的
    `groupby` 先做 `sorted()`，类别于是变成**字典序**——`测试遗漏`(U+6D4B) 排在
    `设计遗漏`(U+8BBE) 前面。根因列表本身是按重要性排的，把它的顺序换成 Unicode 码点序
    就是悄悄丢信息，所以分组挪到 Python 侧，模板只渲染 `root_cause_groups`。

    类型标签缺失的根因归到"未分类"，不另起一个空标题（空标题在目录里是一个跳不到的锚点）。
    """
    groups: dict[str, list[dict[str, Any]]] = {}
    for cause in causes:
        cause_type = str(cause.get("cause_type") or "").strip() or "未分类"
        groups.setdefault(cause_type, []).append(cause)
    return [{"cause_type": cause_type, "causes": items} for cause_type, items in groups.items()]


def _or_empty(value: list[Any] | None) -> list[Any]:
    """`None` → `[]`；其余原样（**falsy 的非 None 也原样**：空列表本来就是空列表）。

    载荷里十来处都是这个语义，逐个写 `x or []` 会让 CCN 逐行往上叠，
    也会把"空 tuple 要不要转 list"这种问题留成隐患 —— 这里不做类型转换。
    """
    return [] if value is None else value


def build_toc(
    *,
    degradations: list[Any],
    segments: list[Any],
    code_change_analysis: dict[str, Any] | None,
    sql_change_summary: dict[str, Any] | None,
    violations: list[Any],
    standards_section_visible: bool,
    labels: list[Any],
    root_causes: list[Any],
    conclusion_review: dict[str, Any] | None,
    delphi_review: dict[str, Any] | None,
    improvements: list[Any],
    suggestions: list[Any],
    charts: list[Any] | None = None,
) -> list[dict[str, str]]:
    """首屏章节导航（#82）：只列**本节确实会渲染**的锚点。

    条件必须与模板里的 `{% if %}` 同源，否则目录会出现点了没反应的死链
    （判据 `tests/report/test_single_html_readability.py::TestTableOfContents` 双向核对）。
    """
    visible = _toc_visible(
        degradations=degradations,
        segments=segments,
        code_change_analysis=code_change_analysis,
        sql_change_summary=sql_change_summary,
        violations=violations,
        standards_section_visible=standards_section_visible,
        labels=labels,
        root_causes=root_causes,
        conclusion_review=conclusion_review,
        delphi_review=delphi_review,
        improvements=improvements,
        suggestions=suggestions,
        charts=charts,
    )
    return [{"id": anchor, "title": title} for anchor, title in _NAV_ITEMS if visible[anchor]]


#: 目录条目与顺序（`basic` 恒在：基本信息总会被渲染）。
_NAV_ITEMS: tuple[tuple[str, str], ...] = (
    ("evidence-gaps", "证据缺口"),
    ("basic", "基本信息"),
    ("segments", "故障详情"),
    ("code-change", "代码变更分析"),
    ("sql", "数据库脚本证据"),
    ("violations", "规范违规检测"),
    ("standards", "规范匹配"),
    ("labels", "分类标签"),
    ("charts", "统计图表"),
    ("root-causes", "根因分析"),
    ("conclusion-review", "结论域复审"),
    ("delphi-audit", "违规复审审计（Delphi）"),
    ("improvements", "改进建议与行动项"),
    ("suggestions", "改进建议"),
)


def _toc_visible(
    *,
    degradations: list[Any],
    segments: list[Any],
    code_change_analysis: dict[str, Any] | None,
    sql_change_summary: dict[str, Any] | None,
    violations: list[Any],
    standards_section_visible: bool,
    labels: list[Any],
    root_causes: list[Any],
    conclusion_review: dict[str, Any] | None,
    delphi_review: dict[str, Any] | None,
    improvements: list[Any],
    suggestions: list[Any],
    charts: list[Any] | None = None,
) -> dict[str, bool]:
    """每个锚点本节是否渲染（`suggestions` 与 `improvements` 互斥，同模板的 if/elif）。"""
    return {
        "evidence-gaps": bool(degradations),
        "basic": True,
        "segments": bool(segments),
        "code-change": bool(code_change_analysis),
        "sql": bool(sql_change_summary),
        "violations": bool(violations),
        "standards": standards_section_visible,
        "labels": bool(labels),
        "charts": bool(charts),
        "root-causes": bool(root_causes),
        "conclusion-review": bool(conclusion_review),
        "delphi-audit": bool(delphi_review),
        "improvements": bool(improvements),
        "suggestions": not improvements and bool(suggestions),
    }


def build_single_report_payload(
    task_data: dict[str, Any],
    segments: list[dict[str, Any]] | None = None,
    labels: list[dict[str, Any]] | None = None,
    root_causes: list[dict[str, Any]] | None = None,
    suggestions: list[str] | None = None,
    violations: list[dict[str, Any]] | None = None,
    code_change_analysis: dict[str, Any] | None = None,
    standard_matches: list[dict[str, Any]] | None = None,
    conclusion_review: dict[str, Any] | None = None,
    delphi_review: dict[str, Any] | None = None,
    improvements: list[dict[str, Any]] | None = None,
    degradations: Iterable[Any] | None = None,
    standards_match_mode: str | None = None,
    stage_status: dict[str, str] | None = None,
    sql_change_summary: dict[str, Any] | None = None,
    sql_probe_chain: list[dict[str, Any]] | None = None,
    deep_root_causes: list[dict[str, Any]] | None = None,
    charts: list[dict[str, Any]] | None = None,
    generated_at: str = "",
) -> dict[str, Any]:
    """单故障报告的唯一渲染载荷。

    四种格式（markdown / html / json / pdf）都从这一份 dict 出，杜绝"某条分支忘了
    某个入参"——generate_single 的 JSON 分支曾经只 dump 五个键，把调用方传进来的
    violations / code_change_analysis / standard_matches / conclusion_review 全部
    丢掉，"给 LLM 读的那份 JSON"因此比给人读的 markdown 还少一半信息。
    新增字段只需加到这里，任何格式都不可能再漏。

    `degradations`（#32 / #49）是"本次是在缺了哪类证据的情况下得出结论"的执行事实
    清单：内容来自各降级点的显式登记（`DegradationNote`）与 skill 链路的执行事实
    文案（`str`），经 `normalize_degradations` 归一。它进 JSON、进 HTML 的顶部区块、
    也进 markdown——**因为实际用法是把文件转发出去，手册不会跟着走**。缺省是空列表
    （不是 None）：老缓存/旧调用点读出来也是 `[]`。

    `standards_match_mode`（#64 现象 B）是规范匹配的**成因**（向量精排 / 仅相似度 /
    关键词降级 / 无候选 / 空查询），由 `StandardsMatchResult.match_mode` 原样带出。
    它决定"规范匹配"这一节**是否渲染**与**如何解释空结果**：
    `None` = 匹配阶段没跑（开关关闭或老缓存）⇒ 整节不出现；非 `None` ⇒ 节必须在，
    即使 `standard_matches` 为空。说明文案取自 `standards_wording`，模板只渲染变量。

    `stage_status`（#26 REQ-3）是六阶段执行状态元信息（键 = 阶段名，值 =
    `success | no_material | degraded | failed`），机器可判——Agent 按它决定产物
    可不可直接采信；与 `degradations`（人读注记）互补。缺省 `{}`：老缓存/旧调用点
    读出来没有这个字段，HTML 徽标与 JSON 键都按空处理。

    `sql_change_summary` / `sql_probe_chain`（#51）是数据库脚本证据的两块：前者是
    确定性解析事实（类别计数/涉及表/列/回滚脚本计数/语句总数），后者是三级回退链
    的逐级留痕。脱敏边界（设计 R-6）：原始 `sql_content` 只进内网 LLM 通道与
    `--debug` 日志，**不进任何渲染载荷**。缺省 None/[]：老缓存读出来没有键，
    「数据库脚本证据」整节不出现。
    """
    normalized_causes = [
        {**rc, "evidence": normalize_evidence(rc.get("evidence"))} for rc in _or_empty(root_causes)
    ]
    normalized_degradations = normalize_degradations(degradations)
    standards_section_visible = bool(standard_matches) or standards_match_mode is not None
    # 证据形状归一（#14）：`RootCause.evidence` 注解是 list[str]，但 LLM 常输出一整段
    # 字符串，而 dataclass 不做运行时校验 —— 字符串一路传到模板的
    # `{% for ev in cause.evidence %}` 就**逐字符**成条（旧的快照基线正是把这个渲染
    # 当成了正确结果）。归一放在载荷这一层：四种格式都从这里出，历史缓存里的脏形状也
    # 一并覆盖，不必在 markdown/HTML 两份模板各写一遍 string 判断。不改调用方对象。
    toc = build_toc(
        degradations=normalized_degradations,
        segments=_or_empty(segments),
        code_change_analysis=code_change_analysis,
        sql_change_summary=sql_change_summary,
        violations=_or_empty(violations),
        standards_section_visible=standards_section_visible,
        labels=_or_empty(labels),
        root_causes=normalized_causes,
        conclusion_review=conclusion_review,
        delphi_review=delphi_review,
        improvements=_or_empty(improvements),
        suggestions=_or_empty(suggestions),
        charts=_or_empty(charts),
    )
    return {
        "task_data": task_data,
        "task_id": task_data.get("task_id", 0),
        "title": task_data.get("title", ""),
        "summary": task_data.get("summary", ""),
        "segments": _or_empty(segments),
        "labels": _or_empty(labels),
        "root_causes": normalized_causes,
        # #64 现象 A：模板按"类别 → 该类别的根因"渲染，标题集合因此无重复。
        # 分组不放模板（jinja 的 `groupby` 会先 `sorted()`，把模型给的排序换成字典序）。
        # ⚠️ 它是 `root_causes` 的**同一批对象**换个形状，不是新增信息 —— JSON 读者二选一即可。
        "root_cause_groups": group_root_causes(normalized_causes),
        # 深度根因（5 层追问）：并入「根因分析」段渲染，不单开章节。
        # 缺省空列表（不是 None）——老缓存/旧调用点读出来也是 `[]`，模板的
        # `{% if deep_root_causes %}` 自然不渲染。
        "deep_root_causes": _or_empty(deep_root_causes),
        # 图表数据（ROADMAP §9.1）：分组计数的纯数据面，供 JSON 读者与后续渲染面消费。
        # 缺省空列表——老缓存/旧调用点读出来也是 `[]`，不渲染。
        "charts": _or_empty(charts),
        "suggestions": _or_empty(suggestions),
        "improvements": _or_empty(improvements),
        "violations": _or_empty(violations),
        "code_change_analysis": code_change_analysis,
        "standard_matches": _or_empty(standard_matches),
        # #64：模式与说明成对出现。判据是 `标准条款非空 或 跑过匹配`——只看空列表不行
        # （空列表恰是四种成因共有的外观），只看模式也不行（老缓存/旧调用点只给条款不给模式）。
        "standards_match_mode": standards_match_mode,
        "standards_section_visible": standards_section_visible,
        "standards_match_note": build_match_note(
            standards_match_mode, has_matches=bool(standard_matches)
        ),
        "conclusion_review": conclusion_review,
        "delphi_review": delphi_review,
        "degradations": normalized_degradations,
        # #82：章节导航与模板里的 `<h2 id=…>` 同源，见 build_toc。
        "toc": toc,
        "stage_status": {} if stage_status is None else stage_status,
        "sql_change_summary": sql_change_summary,
        "sql_probe_chain": _or_empty(sql_probe_chain),
        "metadata": {"generated_at": generated_at, "disclaimer": REVIEW_DISCLAIMER},
    }


class ReportGenerator:
    """Generate reports from analysis results."""

    def __init__(self, template_dir: Path | None = None, output_dir: Path | None = None):
        """Initialize report generator.

        Args:
            template_dir: Directory containing custom templates
            output_dir: Output directory for generated reports
        """
        self._template_dir = template_dir
        self._output_dir = output_dir
        self.output_dir = output_dir
        self.templates_dir = template_dir or self._get_default_templates_dir()
        # 默认真的就是包内 templates/*.j2。此前只有显式传 template_dir 才建
        # Environment，在库那三份模板从没被加载过——改 single.md.j2 不影响任何输出，
        # 而 DEFAULT_TEMPLATE 常量才是实际渲染用的那份（两份内容早已漂移）。
        # autoescape 必须显式给出复合后缀：select_autoescape() 无参只认末段扩展名
        # （".html"），而我们的文件名是 single.html.j2 —— 末段是 .j2，无参调用会得到
        # default=False，HTML 报告里故障单标题照样原样注入。改成按 .html.j2 后缀命中，
        # .md.j2 落回 default=False（Markdown 里 & < 必须原样出）。
        self._env: Environment | None = None
        if self.templates_dir.is_dir():
            self._env = Environment(  # nosemgrep: python.flask.security.xss.audit.direct-use-of-jinja2.direct-use-of-jinja2
                loader=FileSystemLoader(str(self.templates_dir)),  # trusted templates on disk
                autoescape=select_autoescape(enabled_extensions=("html.j2", "htm.j2", "xml.j2")),
                keep_trailing_newline=True,  # 与内联常量逐字节可比，见 DEFAULT_TEMPLATE
            )

    @staticmethod
    def _get_default_templates_dir() -> Path:
        """包内模板目录（默认渲染路径实际读的就是这里的 *.j2）。"""
        return Path(__file__).parent / "templates"

    def generate_single(
        self,
        task_data: dict[str, Any],
        segments: list[dict] | None = None,
        labels: list[dict] | None = None,
        root_causes: list[dict] | None = None,
        suggestions: list[str] | None = None,
        format: ReportFormat = ReportFormat.MARKDOWN,
        violations: list[dict] | None = None,
        code_change_analysis: dict[str, Any] | None = None,
        standard_matches: list[dict] | None = None,
        conclusion_review: dict[str, Any] | None = None,
        delphi_review: dict[str, Any] | None = None,
        improvements: list[dict[str, Any]] | None = None,
        degradations: Iterable[Any] | None = None,
        standards_match_mode: str | None = None,
        stage_status: dict[str, str] | None = None,
        sql_change_summary: dict[str, Any] | None = None,
        sql_probe_chain: list[dict[str, Any]] | None = None,
        deep_root_causes: list[dict[str, Any]] | None = None,
        charts: list[dict[str, Any]] | None = None,
    ) -> str:
        """Generate a single task analysis report.

        `deep_root_causes`（可选）：深度根因的 5 层追问链
        （`RootCauseAnalysisResult.deep_root_causes` 的 dict 形态）。
        它并入「根因分析」段渲染，**不新增 TOC 条目**——目录与模板必须同源，
        多一条会带来死链风险（见 `build_toc` 的 docstring）。
        """
        payload = build_single_report_payload(
            task_data,
            segments=segments,
            labels=labels,
            root_causes=root_causes,
            suggestions=suggestions,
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
            charts=charts,
            generated_at=self._get_timestamp(),
        )

        if format == ReportFormat.MARKDOWN:
            return self._render_template("single.md.j2", DEFAULT_TEMPLATE, payload)
        if format == ReportFormat.HTML:
            return self._render_template(
                "single.html.j2", DEFAULT_HTML_TEMPLATE, payload, autoescape=True
            )
        if format == ReportFormat.PDF:
            raise self._pdf_not_implemented()
        if format == ReportFormat.JSON:
            import json

            # default=str：code_change_analysis 等中间结果可能带 datetime 等非原生可
            # 序列化对象，报告面不该因为一个时间戳就整体失败。
            return json.dumps(payload, ensure_ascii=False, indent=2, default=str)
        raise ValueError(f"Unsupported report format: {format}")

    def _render_template(
        self,
        template_name: str,
        fallback_source: str,
        payload: dict[str, Any],
        *,
        autoescape: bool = False,
    ) -> str:
        """按文件名渲染，缺失/损坏时回落内联常量。

        两条路径必须产出逐字节相同的结果（有契约测试锁定），所以兜底也用带
        keep_trailing_newline 的 Environment：裸 `Template(...)` 会吞掉结尾换行，
        文件模板不吞——同一个报告换一下加载来源就多/少一个空行。
        autoescape 由 Environment 按 .html.j2 后缀决定；入参 autoescape 只服务于
        兜底的内联字符串模板——那里没有文件名可判。
        """
        if self._env is not None:
            try:
                tpl = self._env.get_template(template_name)
                return str(
                    tpl.render(  # nosemgrep: python.flask.security.xss.audit.direct-use-of-jinja2.direct-use-of-jinja2
                        **payload
                    )
                )
            except Exception as e:
                logger.warning(f"模板 {template_name} 渲染失败，回落内联模板: {e}")
        fallback_env = Environment(  # nosemgrep: python.flask.security.xss.audit.direct-use-of-jinja2.direct-use-of-jinja2
            autoescape=autoescape,
            keep_trailing_newline=True,
        )
        return str(
            fallback_env.from_string(fallback_source).render(  # trusted template source
                **payload
            )
        )

    @staticmethod
    def _cluster_report_payload(cluster_report: ClusterReport) -> dict[str, Any]:
        """聚类报告的唯一载荷：markdown 与 JSON 都从这里出。

        原先模板渲染一份字段列表、JSON 再手写一份，两边各自漏字段（tasks 两边都没
        带），没有任何机制会发现。收口成一个载荷后新增字段只写一次。
        """
        return {
            "cluster_id": cluster_report.cluster_id,
            "task_count": cluster_report.task_count,
            "labels": cluster_report.labels,
            "common_root_causes": cluster_report.common_root_causes,
            "summary": cluster_report.summary,
            "suggestions": cluster_report.suggestions,
            "tasks": cluster_report.tasks,
        }

    @staticmethod
    def _batch_report_payload(batch_report: BatchReport, generated_at: str) -> dict[str, Any]:
        """批量报告载荷（含 overall_summary —— 它此前既不进 markdown 也不进 JSON）。"""
        return {
            "total_tasks": batch_report.total_tasks,
            "cluster_count": batch_report.cluster_count,
            "overall_summary": batch_report.overall_summary,
            "cluster_reports": [
                ReportGenerator._cluster_report_payload(cr) for cr in batch_report.cluster_reports
            ],
            "recommendations": batch_report.recommendations,
            "generated_at": generated_at,
        }

    def generate_cluster(
        self,
        cluster_report: ClusterReport,
        format: ReportFormat = ReportFormat.MARKDOWN,
    ) -> str:
        """Generate a cluster analysis report."""
        payload = self._cluster_report_payload(cluster_report)
        if format == ReportFormat.MARKDOWN:
            return self._render_template("cluster.md.j2", CLUSTER_TEMPLATE, payload)
        if format == ReportFormat.JSON:
            import json

            return json.dumps(payload, ensure_ascii=False, indent=2, default=str)
        raise ValueError(f"Unsupported report format: {format}")

    def generate_batch(
        self,
        batch_report: BatchReport,
        format: ReportFormat = ReportFormat.MARKDOWN,
    ) -> str:
        """Generate a batch analysis report."""
        payload = self._batch_report_payload(batch_report, self._get_timestamp())
        if format == ReportFormat.MARKDOWN:
            return self._render_template("batch.md.j2", BATCH_TEMPLATE, payload)
        if format == ReportFormat.JSON:
            import json

            return json.dumps(payload, ensure_ascii=False, indent=2, default=str)
        raise ValueError(f"Unsupported report format: {format}")

    def generate(
        self,
        data: ReportData,
        format: ReportFormat = ReportFormat.MARKDOWN,
        filename: str | None = None,
    ) -> Path | str:
        """Generate a report and save to file.

        Args:
            data: Report data structure
            format: Output format
            filename: Name of file to save

        Returns:
            Path to generated file or content string
        """
        # First validate data
        is_valid, errors = self.validate_data(data)
        if not is_valid:
            # #30 接线点：报告生成失败原先抛裸 ValueError，与"输入校验失败"无从区分。
            # 类型化后调用方/监控可按 error_code=REPORT_000 聚合"报告没生成出来"。
            raise ReportGenerationError(
                f"报告数据校验失败: {', '.join(errors)}",
                context={"format": str(format), "errors": list(errors)},
            )
        return self._generate_report(data, format, filename)

    def _generate_content(self, data: ReportData, format: ReportFormat) -> str:
        """Generate report content in specified format."""
        if format == ReportFormat.JSON:
            import json

            return json.dumps(data.to_dict(), ensure_ascii=False, indent=2)
        elif format == ReportFormat.HTML:
            return self._generate_html(data)
        elif format == ReportFormat.MARKDOWN:
            return self._generate_markdown(data)
        elif format == ReportFormat.PDF:
            raise self._pdf_not_implemented()
        else:
            raise ValueError(f"Unsupported report format: {format}")

    def _resolve_output_path(self, format: ReportFormat, filename: str | None) -> Path | None:
        """按格式补扩展名并拼出输出路径；缺 filename 或 output_dir 时返回 None。

        `filename` 已经带了正确后缀就不重复追加。
        """
        if not (filename and self.output_dir):
            return None
        ext = self._get_format_extension(format)
        full_filename = filename if filename.endswith(f".{ext}") else f"{filename}.{ext}"
        return self.output_dir / full_filename

    def _generate_report(
        self, data: ReportData, format: ReportFormat, filename: str | None
    ) -> Path | str:
        """Excel 走二进制导出，其余格式产出文本并按需落盘。

        Excel 必须先解析出路径（它没有"返回字符串"这种形态），其余格式
        没有路径时直接把内容返回给调用方。
        """
        output_path = self._resolve_output_path(format, filename)
        if format == ReportFormat.EXCEL:
            return self._export_excel_with_path(data, output_path, format, filename)
        content = self._generate_content(data, format)
        if output_path is not None:
            self.save_report(content, output_path)
            return output_path
        return content

    @staticmethod
    def _require_output_path(
        output_path: Path | None, format: ReportFormat, filename: str | None
    ) -> Path:
        """Excel 导出必须先有落盘路径（它没有"返回字符串"这种形态）。"""
        if output_path is None:
            raise ReportGenerationError(
                "Excel 导出需要同时提供 filename 与 output_dir",
                error_code="REPORT_001",
                context={"format": str(format), "has_filename": bool(filename)},
            )
        return output_path

    def _export_excel_with_path(
        self,
        data: ReportData,
        output_path: Path | None,
        format: ReportFormat,
        filename: str | None,
    ) -> Path:
        """Excel 导出：路径缺失即拒（REPORT_001），否则写盘并返回路径。"""
        path = self._require_output_path(output_path, format, filename)
        self._export_excel(data, path)
        return path

    @staticmethod
    def _pdf_not_implemented() -> NotImplementedError:
        """PDF 从未真实现：过去返回 HTML 内容、落盘却叫 .pdf（打不开的"成功"报告）。

        仓库没有任何 PDF 依赖（reportlab / weasyprint / fpdf 全部未安装），也没有
        HTML→PDF 的转换步骤。与其继续产出一份扩展名撒谎的文件，不如明确失败并
        指出替代路径——HTML 用浏览器就能打印成 PDF。
        """
        return NotImplementedError(
            "PDF 报告未实现（无 PDF 依赖）。请改用 format=html —— 浏览器可直接打印为 PDF。"
        )

    def _get_format_extension(self, format: ReportFormat) -> str:
        """Get file extension for report format."""
        return REPORT_FILE_EXTENSIONS.get(format, "txt")

    def _fill_summary_sheet(self, ws: Any, data: ReportData) -> None:
        """Sheet 1「摘要」：标题/类型/生成时间 + 摘要字段逐行。"""
        ws.title = "摘要"
        ws.append(["标题", data.title])
        ws.append(["类型", data.type.value])
        ws.append(["生成时间", data.generated_at.strftime("%Y-%m-%d %H:%M:%S")])
        ws.append([])
        ws.append(["字段", "值"])
        for key, value in data.summary.items():
            ws.append([str(key), self._excel_cell_value(value)])

    def _dataset_row(self, dataset: dict[str, Any]) -> list[Any]:
        """一个数据系列 → 一行：`[系列名, 值1, 值2, ...]`。"""
        values = [self._excel_cell_value(v) for v in dataset.get("data", [])]
        return [dataset.get("label", "")] + values

    def _fill_charts_sheet(self, ws: Any, data: ReportData) -> None:
        """Sheet 2「图表数据」：每张图一段（标题/类型/标签/各数据系列），图间空行分隔。"""
        if not data.charts:
            ws.append(["暂无图表数据"])
            return
        for chart in data.charts:
            ws.append([chart.title])
            ws.append(["类型", chart.type])
            ws.append(["标签"] + [str(label) for label in chart.labels])
            for dataset in chart.datasets:
                ws.append(self._dataset_row(dataset))
            ws.append([])

    def _fill_tables_sheet(self, ws: Any, data: ReportData) -> None:
        """Sheet 3「表格数据」：每张表一段（标题/表头/数据行），表间空行分隔。"""
        if not data.tables:
            ws.append(["暂无表格数据"])
            return
        for table in data.tables:
            ws.append([table.title])
            ws.append(list(table.headers))
            for row in table.rows:
                ws.append([self._excel_cell_value(cell) for cell in row])
            ws.append([])

    @staticmethod
    def _bold_first_row(ws: Any, font_cls: Any) -> None:
        """把首行（表头）加粗；空 sheet 直接跳过。

        `font_cls` 由调用方传 `openpyxl.styles.Font` —— 导入刻意留在
        `_export_excel` 的 try 块里，这样 `openpyxl.styles` 缺失也走同一条
        REPORT_002 提示（否则会变成裸 ImportError）。
        """
        header_row = ws[1]
        if header_row is None:
            return
        for cell in header_row:
            cell.font = font_cls(bold=True)

    def _export_excel(self, data: ReportData, output_path: Path) -> None:
        """导出 Excel 报告（GAP G11）。

        将 ReportData 的摘要、图表、表格数据写入多个 sheet 的 Excel 工作簿。

        Args:
            data: 报告数据
            output_path: 输出文件路径

        Raises:
            ReportGenerationError: openpyxl 不可用或写入失败
        """
        try:
            from openpyxl import Workbook
            from openpyxl.styles import Font
        except ImportError as e:  # pragma: no cover - 依赖缺失场景
            # #30 接线点：原先抛裸 ValueError，调用方无法与"数据非法"区分；
            # 且缺件提示应点名包与安装动作（同 `optional_deps` 的口径）。
            raise ReportGenerationError(
                "Excel 导出需要 openpyxl（它是本项目的核心依赖，出现 ImportError 说明安装不完整）。"
                "执行：pip install openpyxl 或重新 pip install -e .",
                error_code="REPORT_002",
                context={"format": "excel", "missing_module": "openpyxl"},
            ) from e

        output_path.parent.mkdir(parents=True, exist_ok=True)
        wb = Workbook()

        ws_summary = wb.active
        assert ws_summary is not None
        self._fill_summary_sheet(ws_summary, data)
        ws_charts = wb.create_sheet("图表数据")
        self._fill_charts_sheet(ws_charts, data)
        ws_tables = wb.create_sheet("表格数据")
        self._fill_tables_sheet(ws_tables, data)

        # 表头加粗
        for ws in (ws_summary, ws_charts, ws_tables):
            self._bold_first_row(ws, Font)

        wb.save(output_path)
        logger.info(f"Excel 报告已导出: {output_path}")

    @staticmethod
    def _excel_cell_value(value: Any) -> Any:
        """将嵌套结构转换为 Excel 可写的字符串值。"""
        if isinstance(value, (list, dict)):
            import json

            return json.dumps(value, ensure_ascii=False, default=str)
        return value

    def _generate_html(self, data: ReportData) -> str:
        """Generate HTML report content from ReportData.

        Args:
            data: Report data structure

        Returns:
            HTML content string
        """
        html_template = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <title>{{ title }}</title>
    <style>
        body { font-family: Arial, sans-serif; line-height: 1.6; margin: 40px; }
        h1 { color: #2c3e50; }
        h2 { color: #34495e; border-bottom: 2px solid #eee; padding-bottom: 10px; }
        h3 { color: #4a5568; }
        .section { margin-bottom: 30px; }
        .chart-container { margin: 20px 0; }
        .table-container { margin: 20px 0; }
        table { border-collapse: collapse; width: 100%; }
        th, td { border: 1px solid #ddd; padding: 8px; text-align: left; }
        th { background-color: #f2f2f2; }
    </style>
</head>
<body>
    <h1>{{ title }}</h1>
    <p><em>Generated: {{ generated_at }}</em></p>

    <div class="section">
        <h2>Summary</h2>
        {% for key, value in summary.items() %}
        <p><strong>{{ key }}:</strong> {{ value }}</p>
        {% endfor %}
    </div>

    {% if charts %}
    <div class="section">
        <h2>Charts</h2>
        {% for chart in charts %}
        <div class="chart-container">
            <h3>{{ chart.title }}</h3>
            <p>Chart type: {{ chart.type }}</p>
            <p>Labels: {{ chart.labels|join(', ') }}</p>
        </div>
        {% endfor %}
    </div>
    {% endif %}

    {% if tables %}
    <div class="section">
        <h2>Tables</h2>
        {% for table in tables %}
        <div class="table-container">
            <h3>{{ table.title }}</h3>
            <table>
                <thead>
                    <tr>
                        {% for header in table.headers %}
                        <th>{{ header }}</th>
                        {% endfor %}
                    </tr>
                </thead>
                <tbody>
                    {% for row in table.rows %}
                    <tr>
                        {% for cell in row %}
                        <td>{{ cell }}</td>
                        {% endfor %}
                    </tr>
                    {% endfor %}
                </tbody>
            </table>
        </div>
        {% endfor %}
    </div>
    {% endif %}
</body>
</html>
        """
        # 内联字符串模板没有文件名可让 select_autoescape 判断，必须显式开转义：
        # 这里渲染的是 HTML，而 tables/charts 的单元格里可能带任意文本
        # （从故障单摘要/标题聚合而来），不转义等于允许工单内容注入标签。
        template = Template(
            html_template, autoescape=True
        )  # nosemgrep: python.flask.security.xss.audit.direct-use-of-jinja2.direct-use-of-jinja2
        return str(
            template.render(**data.to_dict())
        )  # nosemgrep: python.flask.security.xss.audit.direct-use-of-jinja2.direct-use-of-jinja2

    @staticmethod
    def _markdown_charts(charts: list[Any]) -> str:
        """Charts 段；无图表返回空串（整节不出现）。"""
        if not charts:
            return ""
        md = "\n## Charts\n"
        for chart in charts:
            md += f"### {chart.title}\n"
            md += f"Type: {chart.type}\n"
            md += f"Labels: {', '.join(chart.labels)}\n"
        return md

    @staticmethod
    def _markdown_table(table: Any) -> str:
        """单张表的 GFM 片段：标题 + 表头 + 分隔行 + 数据行。"""
        md = f"### {table.title}\n"
        md += "| " + " | ".join(table.headers) + " |\n"
        md += "| " + " | ".join(["---" for _ in table.headers]) + " |\n"
        for row in table.rows:
            md += "| " + " | ".join(str(cell) for cell in row) + " |\n"
        return md

    @staticmethod
    def _markdown_tables(tables: list[Any]) -> str:
        """Tables 段（GFM 表格）；无表格返回空串（整节不出现）。"""
        if not tables:
            return ""
        return "\n## Tables\n" + "".join(ReportGenerator._markdown_table(table) for table in tables)

    def _generate_markdown(self, data: ReportData) -> str:
        """Generate Markdown report from ReportData."""
        md = f"# {data.title}\n\n"
        md += f"*Generated: {data.generated_at.strftime('%Y-%m-%d %H:%M:%S')}*\n\n"

        md += "## Summary\n"
        for key, value in data.summary.items():
            md += f"- **{key}**: {value}\n"

        md += self._markdown_charts(data.charts)
        md += self._markdown_tables(data.tables)
        return md

    def save_report(self, content: str, output_path: Path) -> None:
        """Save report to file.

        #18b：newline='' + 内容原样落盘（不做平台换行翻译）。默认文本模式在
        Windows 会把 \n 写成 \r\n，导致"同一份内容"CLI 落盘与 UI download_button
        的字节不一致——报告字节必须平台无关，跨机比对/校验和才有意义。
        """
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with output_path.open("w", encoding="utf-8", newline="") as f:
            f.write(content)

    def get_template(
        self, template_name: str, format: ReportFormat = ReportFormat.MARKDOWN
    ) -> str | None:
        """Get template content from template directory or default."""
        if self._env:
            try:
                ext = "md" if format == ReportFormat.MARKDOWN else "html"
                tpl = self._env.get_template(f"{template_name}.{ext}.j2")
                return tpl.source or ""  # type: ignore[attr-defined]
            except Exception:
                logger.warning(f"Template {template_name} not found in template directory")

        return None

    def validate_data(self, data: Any) -> tuple[bool, list[str]]:
        """Validate report data structure.

        Args:
            data: Data to validate

        Returns:
            Tuple (is_valid, errors)
        """
        errors = []
        if isinstance(data, ReportData):
            if not data.title:
                errors.append("Title is required")
            if not data.generated_at:
                errors.append("Generated_at is required")
            if not isinstance(data.summary, dict):
                errors.append("Summary must be a dictionary")
            return len(errors) == 0, errors

        return False, ["Invalid data type"]

    def _get_timestamp(self) -> str:
        """Get current timestamp."""

        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
