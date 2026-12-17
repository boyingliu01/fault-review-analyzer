"""sql_evidence 三级回退链的取数与证据段注入（从 pipeline.py 拆出，Gate 4 large-file，2026-12-17）。

#51 的数据库模型变更证据链整体搬出：`_SqlProber`（单号级探查器 + 留痕副作用）、
就绪信号告警、主从单关系第③级（含关联单号提取）、证据段文本组装与
`preprocessed.segments` 注入。这些方法只围绕"证据怎么取、怎么进 prompt"，
不参与六阶段编排顺序，故整块搬出。

函数体原样搬运；`pipeline.py` 以别名保有 `_warn_sql_ready_signal`、
`_inject_sql_evidence_segment` 等方法（`self.xxx` 调用面与既有测试注入点不变），
`_SqlProber` 仍从 `src.analyzer.pipeline` 导入（`_collect_sql_evidence` 运行时要用）。
唯一例外是 `_finalize_sql_evidence`：它**留在 pipeline.py**——那是 tracked 文件里
`parse_sql_scripts` 的唯一真实调用点，`scan_zero_reader_assets` 按 `git ls-files`
数读者，搬走会让 `src/analysis/sql_change_analyzer.py` 在新文件未入库时被判零读者。
"""

from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING, Any

from loguru import logger

from src.analysis.sql_change_analyzer import build_sql_evidence_text
from src.analyzer.pipeline_models import PipelineResult
from src.core.models import DegradationNote, SqlProbeAttempt
from src.core.preprocess_models import ProcessedTask, TextSegment

if TYPE_CHECKING:
    # 仅用于类型注解：`_SqlProber.__init__` 的 pipeline 形参与字符串前向引用，
    # 运行时 pipeline.py 反向 import 本模块，延迟到 TYPE_CHECKING 才不成环。
    from src.analyzer.pipeline import AnalysisPipeline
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


def _record_relationship_error(
    self: "AnalysisPipeline", fault_no: str, result: PipelineResult, error: Exception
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


def _related_task_list(item: dict[str, Any]) -> list[Any]:
    """取一项的 `relatedTaskList`；缺失/null 时给空列表。"""
    return item.get("relatedTaskList") or []


def _related_no_of(related: dict[str, Any]) -> str:
    """取一条关联记录的 `apiTask.taskNo`（strip；缺失/空 ⇒ 空串）。"""
    api_task = related.get("apiTask") or {}
    return str(api_task.get("taskNo") or "").strip()


def _iter_related_nos(cls: Any, trunk_items: list[dict[str, Any]]) -> Iterator[str]:
    """逐个产出主从单响应里出现的关联单号（已 strip，可能为空串）。"""
    for item in trunk_items:
        for related in cls._related_task_list(item):
            yield cls._related_no_of(related)


def _collect_related_nos(cls: Any, trunk_items: list[dict[str, Any]], seen: set[str]) -> list[str]:
    """从主从单响应里提取**去重且未见过的**关联单号（保持出现顺序）。

    `seen` 会被**就地更新**（与旧实现一致）：调用方传入的集合拿回去即含新收集的单号。
    """
    related_nos: list[str] = []
    for related_no in cls._iter_related_nos(trunk_items):
        if cls._is_new_no(related_no, seen):
            related_nos.append(related_no)
    return related_nos


def _is_new_no(related_no: str, seen: set[str]) -> bool:
    """非空且未见过 ⇒ 记为已见并返回 True（就地更新 `seen`）。"""
    if not related_no:
        return False
    if related_no in seen:
        return False
    seen.add(related_no)
    return True


async def _fetch_trunk_items(
    self: "AnalysisPipeline", fault_no: str, result: PipelineResult
) -> list[Any] | None:
    """取主从单关系；异常时留痕并返回 None（表示"第③级不可用"）。"""
    try:
        return await self._get_api_client().get_main_trunk_tasks(fault_no)
    except Exception as error:  # noqa: BLE001 只记类别不透传消息
        self._record_relationship_error(fault_no, result, error)
        return None


async def _probe_relationship_level(
    self: "AnalysisPipeline",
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


def _sql_evidence_text(self: "AnalysisPipeline", result: PipelineResult) -> str:
    """组装数据库脚本证据段文本（#51；空 = 无脚本证据，不注入）。

    实现在 `build_sql_evidence_text`（与 Delphi 结论复审输入共用唯一一份）。
    """
    return build_sql_evidence_text(result.sql_scripts, result.sql_change_summary)


def _inject_sql_evidence_segment(
    self: "AnalysisPipeline", preprocessed: ProcessedTask, result: PipelineResult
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
