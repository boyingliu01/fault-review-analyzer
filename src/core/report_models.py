"""报告层的数据模型（原 `src/report/models.py`）。

与 task_models / preprocess_models 同一次判断：这些是**跨层共享的纯数据
结构**——report 层产出，api 路由（`routes/reports.py`）与 job runner 消费，
cli 的 report/analyze 命令也直接用。定义留在 report 层，api 读者就变成
对 report 层的依赖（Gate 6 的 `api → report` 债务）。

⚠️ 导入兼容：report 层的 models 模块仍然存在并 re-export 全部名字，既有导入
写法不变（Gate 6 扫描是纯文本的，文档字符串里不照抄那条 import 语句）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

__all__ = [
    "ReportFormat",
    "REVIEW_DISCLAIMER",
    "REPORT_FILE_EXTENSIONS",
    "ReportSection",
    "AnalysisReport",
    "ClusterReport",
    "BatchReport",
    "BatchReviewTaskEntry",
    "BatchReviewReport",
]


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


class ReportFormat(Enum):
    """Supported report formats."""

    MARKDOWN = "markdown"
    HTML = "html"
    PDF = "pdf"
    JSON = "json"
    EXCEL = "excel"


#: 单故障复盘产物的边界声明，随文件一起走（issue #26 验收项）。
#:
#: 为什么必须进产物而不是只写在使用手册里：本项目的实际用法是把 HTML/JSON 转给
#: 各研发团队作为**他们动手复盘之前**的参考输入。手册会丢、转发时没人附上，而
#: 收到文件的人第一眼看到"根因：XXX"很容易当成结论直接用。声明印在文件里，
#: 转发多少次都还在。
#:
#: 措辞与既有裁定对齐：根因结论**不携带** LLM 自评置信度（未校准的高分会反向误导，
#: 见 src/analyzer/reasoning/models.py），所以这里也不出现任何分数。
#: 四种格式共用 `build_single_report_payload`，改这一处即四处同步。
REVIEW_DISCLAIMER = (
    "本文件由故障复盘分析程序自动生成，是复盘会前的参考输入而非复盘结论；"
    "每条判定都附证据，是否采纳由人工复盘会议决定。根因结论不给出模型自评置信度。"
)


# 格式 → 落盘后缀的唯一对照表。此前 CLI 收下 --format 却按 .md 硬编码写文件，
# 让 --format html 产出一个装着 HTML 的 .md；后缀必须由格式推导，不能再各写一份。
REPORT_FILE_EXTENSIONS: dict[ReportFormat, str] = {
    ReportFormat.MARKDOWN: "md",
    ReportFormat.HTML: "html",
    ReportFormat.PDF: "pdf",
    ReportFormat.JSON: "json",
    ReportFormat.EXCEL: "xlsx",
}
