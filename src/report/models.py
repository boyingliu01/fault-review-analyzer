from dataclasses import dataclass, field
from typing import Any


@dataclass
class ReportSection:
    """Represents a section in a report."""

    title: str
    content: str
    level: int = 1


@dataclass
class AnalysisReport:
    """Complete analysis report data structure."""

    task_id: int
    title: str
    summary: str
    segments: list[dict] = field(default_factory=list)
    labels: list[dict] = field(default_factory=list)
    root_causes: list[dict] = field(default_factory=list)
    clusters: list[dict] = field(default_factory=list)
    suggestions: list[str] = field(default_factory=list)
    sections: list[ReportSection] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ClusterReport:
    """Cluster analysis report."""

    cluster_id: int
    task_count: int
    labels: list[dict]
    common_root_causes: list[dict]
    summary: str
    suggestions: list[str]
    tasks: list[dict] = field(default_factory=list)


@dataclass
class BatchReport:
    """Batch analysis report."""

    total_tasks: int
    cluster_count: int
    cluster_reports: list[ClusterReport]
    overall_summary: str
    recommendations: list[str]


@dataclass
class BatchReviewTaskEntry:
    """批量复盘任务内单条故障的输出物条目（S8, design §6）。"""

    task_id: int
    status: str
    conclusion_source: str | None = None
    conclusion_quality: str | None = None
    labels_summary: list[str] = field(default_factory=list)
    root_causes_summary: list[str] = field(default_factory=list)
    error: str | None = None
    # 复盘文件透传列（含人工结论列），报告对照展示并标注来源（AC-7.2, DR-007：不进 LLM 输入）
    passthrough: dict[str, Any] = field(default_factory=dict)


@dataclass
class BatchReviewReport:
    """批量复盘报告（与聚类批量报告 BatchReport 并存，m11）。"""

    job_id: str
    batch_name: str | None
    status: str
    totals: dict[str, int]
    elapsed_seconds: float | None = None
    detected_template: str | None = None
    tasks: list[BatchReviewTaskEntry] = field(default_factory=list)
