"""预处理阶段的数据模型（原 `src/preprocessor/models.py`）。

与 `src/core/task_models.py` 同一次判断：这些是**跨层共享的数据契约**——
`DataPreprocessor` 产出 `ProcessedTask` / `TextSegment`，analyzer 的
`PreprocessHandler` / `ClusterHandler` / `AnalyzeHandler` / `pipeline` 消费它们，
且 pipeline 自己还要构造 `TextSegment`（sql 证据注入）。定义留在 preprocessor 层，
所有 analyzer 读者就都变成对 preprocessor 层的依赖（Gate 6 4 条
`analyzer → preprocessor` 债务）。

⚠️ 导入兼容：preprocessor 层的 models 模块仍然存在并 re-export 全部名字，
既有导入写法不变（Gate 6 扫描是纯文本的，文档字符串里不照抄那条 import 语句）。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

__all__ = ["TextSegment", "ProcessedTask", "PreprocessResult"]


class TextSegment(BaseModel):
    task_id: int = Field(..., description="任务ID")
    type: str = Field(..., description="文本类型")
    content: str = Field(..., description="文本内容")
    metadata: dict[str, Any] = Field(default_factory=dict, description="元数据")


class ProcessedTask(BaseModel):
    task_id: int = Field(..., description="任务ID")
    segments: list[TextSegment] = Field(default_factory=list, description="文本片段列表")
    combined_text: str = Field(default="", description="合并文本")
    metadata: dict[str, Any] = Field(default_factory=dict, description="元数据")

    def get_segments_by_type(self, segment_type: str) -> list[TextSegment]:
        return [s for s in self.segments if s.type == segment_type]


class PreprocessResult(BaseModel):
    tasks: list[ProcessedTask] = Field(default_factory=list)
    total_count: int = Field(default=0)
    success_count: int = Field(default=0)
    error_count: int = Field(default=0)
    errors: list[dict[str, Any]] = Field(default_factory=list)
