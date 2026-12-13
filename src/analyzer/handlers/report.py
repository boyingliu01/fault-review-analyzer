"""ReportHandler — responsible for rules checking and report generation.

Issue: #13 — Pipeline 拆分重构
"""

from __future__ import annotations

from typing import Any

from src.report.generator import ReportFormat, ReportGenerator
from src.rules.engine import RulesEngine


class ReportHandler:
    """Handles rules checking and report generation.

    Encapsulates the rules engine and report generator logic
    previously embedded in AnalysisPipeline.
    """

    def __init__(
        self,
        rules_engine: RulesEngine | None = None,
        report_generator: ReportGenerator | None = None,
    ) -> None:
        self._rules_engine = rules_engine or RulesEngine()
        self._report_generator = report_generator

    def set_rules_engine(self, engine: RulesEngine) -> None:
        """Set or replace the rules engine."""
        self._rules_engine = engine

    def set_report_generator(self, generator: ReportGenerator) -> None:
        """Set or replace the report generator."""
        self._report_generator = generator

    def check_rules(self, task_data: dict[str, Any]) -> list[dict]:
        """Check rules for a task.

        Args:
            task_data: Task data as dict.

        Returns:
            List of violation dicts with rule_id, rule_name, severity, message, evidence.
        """
        violations = self._rules_engine.check(task_data)

        return [
            {
                "rule_id": v.rule_id,
                "rule_name": v.rule_name,
                "severity": v.severity,
                "message": v.message,
                "evidence": v.evidence,
            }
            for v in violations
        ]

    @staticmethod
    def _fallback_suggestions(
        improvements: list[dict[str, Any]] | None,
        root_causes: list[dict] | None,
    ) -> list[str]:
        """无结构化行动项时的兜底填充句（取前 3 条根因的类型）。

        improvements 存在就**不用**兜底：结构化措施优先，兜底句只是"什么都没有时
        别交白卷"。
        """
        if improvements or not root_causes:
            return []
        return [
            f"针对{rc.get('cause_type', '未知')}类型问题，建议加强相关环节的质量把控"
            for rc in root_causes[:3]
        ]

    def generate_report(
        self,
        task_data: dict[str, Any],
        preprocessed: dict[str, Any],
        labels: list[dict] | None = None,
        root_causes: list[dict] | None = None,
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
        format: ReportFormat = ReportFormat.MARKDOWN,
    ) -> str:
        """Generate a report for a task.

        这是报告渲染的**唯一实现**（AnalysisPipeline 通过委托使用它）。此前本方法
        自己现造一份"针对 X 类型问题，建议加强相关环节的质量把控"的填充句，与
        pipeline 那份逐字重复——两份同源码迟早分叉，故只在这里保留**一处**，且只在
        确实没有结构化行动项（improvements）时才用作兜底。违规项不混进建议：
        violations 自有章节。

        Args:
            task_data: Task data as dict.
            preprocessed: Preprocessed task data dict.
            labels: Generated labels (optional).
            root_causes: Identified root causes (optional).
            violations: Rule violations (optional).
            code_change_analysis: Code change analysis result (optional).
            standard_matches: Standards match results (optional).
            conclusion_review: 结论域 Delphi 复审记录 (optional).
            delphi_review: 违规域 Delphi 复审记录 (optional).
            improvements: 结构化改进措施（优先于兜底填充句）(optional).
            degradations: 本次执行的降级登记（`DegradationNote`）(optional)。本层只做
                透传，不加任何措辞：产物里的文案就是登记点写的文案（#32——降级由登记点
                显式声明，不在渲染层二次解释，也不许在这里"看情况补一句"）。
            standards_match_mode: 规范匹配的**成因**（`StandardsMatchResult.match_mode`，
                #64）。本层只做透传；措辞由 `src/report/standards_wording.py` 单点提供。
            standards_match_mode: 规范匹配的**成因**（`StandardsMatchResult.match_mode`）
                (optional)。#64：本层同样只做透传，不解释措辞（解释在 `standards_wording`）。
            format: 输出格式，默认 markdown。

        Returns:
            Generated report as string.
        """
        if self._report_generator is None:
            self._report_generator = ReportGenerator()

        suggestions = self._fallback_suggestions(improvements, root_causes)

        return self._report_generator.generate_single(
            task_data=task_data,
            segments=preprocessed.get("segments", []),
            labels=labels or [],
            root_causes=root_causes or [],
            suggestions=suggestions,
            format=format,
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
        )
