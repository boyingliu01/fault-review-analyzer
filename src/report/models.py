"""报告层的数据模型出口（实现已迁到 `src/core/report_models.py`）。

为什么搬走：这些 dataclass 是**跨层共享的数据契约**——report 层产出，
api 路由与 job runner、cli 的 report/analyze 命令都直接消费。定义留在
report 层时，api 读者会变成对 report 层的依赖（Gate 6 `api → report`）。
搬进零依赖的 core 层后，跨层指向 core，方向正确。

⚠️ 本模块仍然存在并 re-export 全部名字：既有导入写法保持不变，不是第二份定义。
"""

from __future__ import annotations

from src.core.report_models import (
    REPORT_FILE_EXTENSIONS,
    REVIEW_DISCLAIMER,
    AnalysisReport,
    BatchReport,
    BatchReviewReport,
    BatchReviewTaskEntry,
    ClusterReport,
    ReportFormat,
    ReportSection,
)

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
