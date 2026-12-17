"""报告数据容器：ReportType / ChartData / TableData / ReportData。

从 `src/report/generator.py` 拆出（2026-12-17，Gate 4 `large-file` + `many-exports`）：
`ReportData` 单类 700+ 行，连同图表/表格容器与旧的 `ReportType` 枚举一起搬出，
generator 从 1911 行降到千行以内、公开定义降到 10 个以下。本模块是**纯数据容器**
（无 I/O、不渲染）；渲染与 payload 组装仍在 `generator`。

⚠️ `generator` 回流 re-export 这 4 个名字（用 `__all__` 声明），既有
`from src.report.generator import ReportData, ReportType` 的读法一行都不用改。
"""

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any


class ReportType(Enum):
    """Type of report to generate."""

    SUMMARY = "summary"
    DETAILED = "detailed"
    CLUSTERING = "clustering"
    ROOT_CAUSE = "root_cause"
    TREND = "trend"


@dataclass
class ChartData:
    """Data structure for chart data in reports."""

    type: str
    title: str
    labels: list[str]
    datasets: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary for template rendering."""
        return {
            "type": self.type,
            "title": self.title,
            "labels": self.labels,
            "datasets": self.datasets,
        }


@dataclass
class TableData:
    """Data structure for table data in reports."""

    title: str
    headers: list[str]
    rows: list[list[Any]]

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary for template rendering."""
        return {
            "title": self.title,
            "headers": self.headers,
            "rows": self.rows,
        }


@dataclass
class ReportData:
    """Complete report data structure."""

    title: str
    type: ReportType
    generated_at: datetime
    summary: dict[str, Any]
    charts: list[ChartData] = field(default_factory=list)
    tables: list[TableData] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary for template rendering."""
        return {
            "title": self.title,
            "type": self.type.value,
            "generated_at": self.generated_at.strftime("%Y-%m-%d %H:%M:%S"),
            "summary": self.summary,
            "charts": [chart.to_dict() for chart in self.charts],
            "tables": [table.to_dict() for table in self.tables],
        }
