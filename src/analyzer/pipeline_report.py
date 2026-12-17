"""报告渲染编排（ReportMixin，从 pipeline.py 拆出，Gate 4 large-file，2026-12-17）。

`_generate_result_report` / `rerender_result_report`（result → 渲染入参的**唯一**
一份映射）、`_generate_report`（转发 ReportHandler）与规则前置合并留在编排器里
只是行数——整块搬进 mixin 后调用面不变：`pipeline.rerender_result_report(...)`
（CLI review_entry 走这条口）与 `patch("src.analyzer.pipeline.AnalysisPipeline._generate_report")`
这类既有测试注入点都照旧生效。
"""

from typing import Any

from src.analyzer.pipeline_assembly import _PipelineDeps
from src.analyzer.pipeline_models import PipelineResult, _deep_root_cause_dicts
from src.core.task_models import TaskInfo
from src.report.generator import ReportFormat


class ReportMixin(_PipelineDeps):
    """报告渲染编排：result → 渲染入参的映射只在这里有一份。"""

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
