"""预处理层的数据模型出口（实现已迁到 `src/core/preprocess_models.py`）。

为什么搬走：`ProcessedTask` / `TextSegment` 是**跨层共享的数据契约**——preprocessor
层产出，analyzer 的 handler 与 pipeline 消费（pipeline 还要自己构造 `TextSegment`
注入 sql 证据）。定义留在本层，所有 analyzer 读者就都变成对 preprocessor 层的依赖
（Gate 6 的 4 条 `analyzer → preprocessor` 债务）。搬进零依赖的 core 层后，跨层指向
core，方向正确。

⚠️ 本模块仍然存在并 re-export 全部名字：既有导入写法保持不变，不是第二份定义。
"""

from __future__ import annotations

from src.core.preprocess_models import PreprocessResult, ProcessedTask, TextSegment

__all__ = ["TextSegment", "ProcessedTask", "PreprocessResult"]
