"""API 层的数据模型出口（实现已迁到 `src/core/task_models.py`）。

为什么搬走：这些模型是**跨层共享的数据契约**——api 层构造（`APIClient`），
analyzer / preprocessor / analysis 层消费。放在 api 层时，任何非 api 层的读者
都变成对 api 层的依赖（Gate 6 层边界报 `analysis → api`、`analyzer → api`、
`preprocessor → api` 共 8 条）。搬进零依赖的 core 层后，跨层指向 core，方向正确。

⚠️ 本模块仍然存在并 re-export 全部名字：`from src.api.models import TaskInfo`
这类既有导入（含测试、脚本、外部使用者）保持不变，不是第二份定义。
"""

from __future__ import annotations

from src.core.task_models import (
    CodeChange,
    CodeReview,
    CommitInfo,
    DesignInfo,
    DevelopmentInfo,
    FetchResult,
    ProductionInfo,
    RequirementInfo,
    SqlScript,
    TaskInfo,
    TestingInfo,
    TimelineEvent,
)

__all__ = [
    "SqlScript",
    "CodeChange",
    "CommitInfo",
    "CodeReview",
    "DevelopmentInfo",
    "TimelineEvent",
    "ProductionInfo",
    "RequirementInfo",
    "DesignInfo",
    "TestingInfo",
    "TaskInfo",
    "FetchResult",
]
