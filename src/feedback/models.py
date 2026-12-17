"""反馈层的数据模型出口（实现已迁到 `src/core/feedback_models.py`）。

为什么搬走：这些模型是**跨层共享的数据契约**——feedback 层产出，api 的 feedback
路由直接消费。定义留在 feedback 层时，api 读者变成对 feedback 层的依赖
（Gate 6 `api → feedback` 的一条）。搬进零依赖的 core 层后，跨层指向 core，方向正确。

⚠️ 本模块仍然存在并 re-export 全部名字：既有导入写法保持不变，不是第二份定义。
"""

from __future__ import annotations

from src.core.feedback_models import (
    Feedback,
    FeedbackCreate,
    FeedbackListResponse,
    FeedbackRating,
    FeedbackResponse,
    FeedbackReview,
    FeedbackStatsResponse,
    FeedbackType,
    RecurrencePattern,
    RecurrencePatternListResponse,
    pattern_fingerprint,
)

__all__ = [
    "FeedbackType",
    "FeedbackRating",
    "Feedback",
    "FeedbackCreate",
    "FeedbackReview",
    "FeedbackResponse",
    "FeedbackListResponse",
    "FeedbackStatsResponse",
    "pattern_fingerprint",
    "RecurrencePattern",
    "RecurrencePatternListResponse",
]
