"""复审模块 —— 高风险判定的二次复核（Delphi 多专家匿名多轮共识）。

两个域共用 DelphiReviewerBase 机制层：
- 违规域（delphi_reviewer）：初筛违规候选的复核（violation/false_positive/…）
- 结论域（conclusion_reviewer）：复盘根因结论的复核（confirmed/refuted/…）
"""

from src.analyzer.review.base import FAILURE_REASON_PREFIXES, DelphiReviewerBase
from src.analyzer.review.conclusion_reviewer import (
    ConclusionReviewer,
    apply_conclusion_review,
)
from src.analyzer.review.delphi_reviewer import (
    DelphiViolationReviewer,
    apply_review,
    build_context_window,
    normalize_evidence,
    parse_verdict_json,
)
from src.analyzer.review.material import (
    build_conclusion_fault_info,
    build_violation_diff_content,
    build_violation_fault_info,
)

__all__ = [
    "FAILURE_REASON_PREFIXES",
    "ConclusionReviewer",
    "DelphiReviewerBase",
    "DelphiViolationReviewer",
    "apply_conclusion_review",
    "apply_review",
    "build_conclusion_fault_info",
    "build_context_window",
    "build_violation_diff_content",
    "build_violation_fault_info",
    "normalize_evidence",
    "parse_verdict_json",
]
