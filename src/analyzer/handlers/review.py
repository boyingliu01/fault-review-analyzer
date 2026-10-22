"""ReviewHandler — Delphi 多专家复审（违规域 + 结论域）的唯一实现。

Issue: #13 — Pipeline 拆分重构（Stage D）
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from loguru import logger

from src.analyzer.review import (
    FAILURE_REASON_PREFIXES,
    apply_conclusion_review,
    apply_review,
    build_conclusion_fault_info,
    build_violation_fault_info,
)

if TYPE_CHECKING:
    from collections.abc import Callable


class ReviewHandler:
    """两个域的"复审 → 裁决 → 标注"实现（`AnalysisPipeline` 只留编排与字段写回）。

    复审器（reviewer）通过工厂取，且工厂在 pipeline 侧写成 `lambda:
    self._get_delphi_reviewer()`：一是复审器的 LLM provider 要登记进
    `pipeline._llm_providers` 由 `close()` 收尾，创建权不能在 handler 里另起炉灶；
    二是 `pipeline._conclusion_reviewer = fake` 这类既有注入路径必须在**每次调用时**
    重新解析，绑定方法或构造期取值都会把注入冻在旧实现上。

    返回值语义：`None` = 本次不复审（复审器未启用/无凭据），调用方保持原样；
    `(kept, review)` = 已完成裁决，`review` 里已含 `revoked` 与各类审计标注。
    """

    def __init__(
        self,
        violation_reviewer_factory: Callable[[], Any] | None = None,
        conclusion_reviewer_factory: Callable[[], Any] | None = None,
    ) -> None:
        self._violation_reviewer_factory = violation_reviewer_factory
        self._conclusion_reviewer_factory = conclusion_reviewer_factory

    def _resolve(self, factory: Callable[[], Any] | None) -> Any | None:
        """按工厂取复审器（未注入工厂 = 不复审，返回 None 让调用方保持原样）。"""
        return factory() if factory is not None else None

    async def review_violations(
        self, task_data: dict[str, Any], violations: list[dict[str, Any]]
    ) -> tuple[list[dict[str, Any]], dict[str, Any]] | None:
        """违规域：对初筛候选（规则引擎 + 违规检测器）做多专家共识裁决。

        共识误报/证据不足 -> 撤销（记入 `review["revoked"]` 审计）；共识成立 ->
        保留附专家依据；轮次用尽仍分歧 -> 保留并标记 diverged 待人工裁决。
        复审失败时保守保留全部候选，不影响主分析流程。
        """
        reviewer = self._resolve(self._violation_reviewer_factory)
        if reviewer is None:
            return None

        # 证据材料统一入口（rank 5）：违规域 code_snippet 仅新增行，对齐初筛命中面
        fault_info = build_violation_fault_info(task_data)
        review = await reviewer.review(fault_info, violations)
        kept, revoked = apply_review(violations, review)
        if revoked:
            logger.info(
                "urId={} Delphi 复审撤销 {} 条违规: {}",
                task_data.get("task_id"),
                len(revoked),
                [v.get("rule_id") for v in revoked],
            )
        review["revoked"] = revoked
        return kept, review

    @staticmethod
    def _log_revoked(task_data: dict[str, Any], revoked: list[dict[str, Any]]) -> None:
        logger.info(
            "urId={} 结论域 Delphi 复审撤销 {} 条复盘结论: {}",
            task_data.get("task_id"),
            len(revoked),
            [c.get("cause_type") for c in revoked],
        )

    @staticmethod
    def _all_experts_failed(review: dict[str, Any]) -> bool:
        """所有意见都是兜底失败产生的（说明结论未被真实复核）。"""
        opinions = [op for item in review.get("items", []) for op in item.get("opinions", [])]
        if not opinions:
            return False
        return all(str(op.get("reason", "")).startswith(FAILURE_REASON_PREFIXES) for op in opinions)

    @classmethod
    def _annotate_review(
        cls,
        review: dict[str, Any],
        kept: list[dict[str, Any]],
        revoked: list[dict[str, Any]],
        *,
        has_deep_conclusions: bool,
    ) -> None:
        """给人审补标注：撤销审计、待重建状态、深度结论影响、全专家失败。"""
        review["revoked"] = revoked
        if not kept:
            # 全单撤销：结论待人工重建（不自动重算，见 sprint 决策记录）
            review["conclusion_status"] = "pending_rebuild"
        if revoked and has_deep_conclusions:
            review["deep_impact"] = f"本单 {len(revoked)} 条复盘结论被撤销，深度结论可能受影响"
        if cls._all_experts_failed(review):
            # 全专家连续失败：结论未被真实复核（均为兜底 diverged），标注供人工甄别
            review["reviewer_error"] = True

    async def review_conclusions(
        self,
        task_data: dict[str, Any],
        conclusions: list[dict[str, Any]],
        *,
        image_evidence: str = "",
        has_deep_conclusions: bool = False,
        sql_evidence: str = "",
    ) -> tuple[list[dict[str, Any]], dict[str, Any]] | None:
        """结论域：多专家共识裁决复盘结论，并补齐人工甄别所需的标注。

        refuted/证据不足 -> 移出主列表（撤销项保留在 `revoked` 审计，全撤时标记
        `pending_rebuild` 待人工重建）；diverged/复审失败 -> 保守保留附
        `conclusion_verdict` 待人工标记。存在撤销且已有深度结论时附 `deep_impact`
        标注；全专家连续失败时附 `reviewer_error` 可观测标注。
        """
        reviewer = self._resolve(self._conclusion_reviewer_factory)
        if reviewer is None:
            return None

        # 证据材料统一入口（rank 5）：结论域 code_snippet 含新增+删除行，并透传
        # 截图 OCR（image_evidence）与数据库脚本证据（sql_evidence，#51）——
        # INV-3 反证锚定面必须与脚本侧同源，否则锚定面偏小会把 refuted 降级为
        # insufficient_evidence 而误撤有效结论
        fault_info = build_conclusion_fault_info(
            task_data, image_evidence, sql_evidence=sql_evidence
        )
        review = await reviewer.review(fault_info, conclusions)
        kept, revoked = apply_conclusion_review(conclusions, review)
        if revoked:
            self._log_revoked(task_data, revoked)
        self._annotate_review(review, kept, revoked, has_deep_conclusions=has_deep_conclusions)
        return kept, review
