"""反馈层的数据模型（原 `src/feedback/models.py`）。

与 task_models / preprocess_models / report_models 同一次判断：这些是
**跨层共享的数据契约**——feedback 层产出，api 的 feedback 路由直接读它们。
定义留在 feedback 层时，api 读者变成对 feedback 层的依赖（Gate 6 `api → feedback`
三条里的一条）。搬进零依赖的 core 层后，跨层指向 core，方向正确。

⚠️ 导入兼容：feedback 层的 models 模块仍然存在并 re-export 全部名字，既有导入
写法不变（Gate 6 扫描是纯文本的，文档字符串里不照抄那条 import 语句）。
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterable  # noqa: TC003  pydantic 在运行时求值注解，不能进 TYPE_CHECKING
from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, model_validator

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


class FeedbackType(str, Enum):
    LABEL_CORRECTION = "label_correction"  # 标签纠正
    ROOT_CAUSE_CORRECTION = "root_cause_correction"  # 根因纠正
    FALSE_POSITIVE = "false_positive"  # 误报
    FALSE_NEGATIVE = "false_negative"  # 漏报
    GENERAL = "general"  # 一般反馈


class FeedbackRating(int, Enum):
    VERY_POOR = 1
    POOR = 2
    FAIR = 3
    GOOD = 4
    EXCELLENT = 5


class Feedback(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    task_id: str
    feedback_type: FeedbackType
    original_result: dict[str, Any]  # 原始分析结果
    corrected_result: dict[str, Any] | None = None  # 纠正后的结果
    rating: FeedbackRating
    comment: str | None = None
    created_by: str
    created_at: datetime = Field(default_factory=datetime.now)
    reviewed: bool = False
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None


# API 请求/响应模型
class FeedbackCreate(BaseModel):
    task_id: str
    feedback_type: FeedbackType
    original_result: dict[str, Any]
    corrected_result: dict[str, Any] | None = None
    rating: FeedbackRating
    comment: str | None = None
    created_by: str


class FeedbackReview(BaseModel):
    reviewed_by: str


class FeedbackResponse(Feedback):
    model_config = {"from_attributes": True}


class FeedbackListResponse(BaseModel):
    total: int
    items: list[FeedbackResponse]
    offset: int
    limit: int


class FeedbackStatsResponse(BaseModel):
    total_feedback: int
    by_type: dict[str, int]
    by_rating: dict[int, int]
    reviewed_count: int
    correction_ratio: float
    positive_ratio: float


def pattern_fingerprint(task_ids: Iterable[str]) -> str:
    """复发模式的内容指纹：排序后 task_ids 的 SHA-256 前 12 位十六进制。

    指纹只依赖**成员集合**（先排序，故与输入顺序无关），所以：

    - 同一族故障重跑一次分析 ⇒ 同一 `pattern_id`，可跨请求/跨批次作跟踪键；
    - 成员不同 ⇒ 不同 `pattern_id`。

    这里是 `pattern_id` 与 `RecurrenceDetector._pattern_name` 的**唯一**指纹来源
    （#38 已把 name 改成内容派生，两处各算一遍迟早漂移）。
    """
    payload = "\x1f".join(sorted(str(tid) for tid in task_ids)).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:12]


class RecurrencePattern(BaseModel):
    """复发模式 - 检测到的重复故障模式"""

    # issue #61：语义定为**模式指纹**，不是实例 UUID。复发检测的用途是"同一族故障
    # 跨次分析关联回同一模式"，而 `uuid4()` 每次构造都是新值 ⇒ 同一模式重跑一次就
    # 换一个 id，面板/告警按它去重必然把一族散成 N 条。字段名与语义不符属"能骗人
    # 的字段"（同 #28 已删的 llm.provider），故默认留空、由成员集合派生。
    pattern_id: str = ""
    name: str  # 模式名称
    description: str = ""  # 模式描述
    keywords: list[str] = Field(default_factory=list)  # 模式关键词
    task_ids: list[str] = Field(default_factory=list)  # 关联的故障单ID
    occurrence_count: int = Field(default=0, ge=0)  # 出现次数
    first_seen: datetime = Field(default_factory=datetime.now)  # 首次发现
    last_seen: datetime = Field(default_factory=datetime.now)  # 最近发现
    similarity_threshold: float = Field(default=0.7, ge=0.0, le=1.0)  # 相似度阈值
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)  # 置信度
    severity: str = Field(default="medium")  # 严重程度: high/medium/low
    metadata: dict[str, Any] = Field(default_factory=dict)  # 额外元数据

    @model_validator(mode="after")
    def _fill_pattern_fingerprint(self) -> RecurrencePattern:
        if not self.pattern_id:
            self.pattern_id = pattern_fingerprint(self.task_ids)
        return self


class RecurrencePatternListResponse(BaseModel):
    total: int
    items: list[RecurrencePattern]
    offset: int
    limit: int
