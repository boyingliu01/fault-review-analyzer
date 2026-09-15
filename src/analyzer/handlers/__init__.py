"""Pipeline handlers package.

每个 handler 持有流水线**一个阶段的实现**；`AnalysisPipeline` 只做编排与依赖装配，
按步骤委托给这里的方法（#13）。

- FetchHandler: API/cache 取数
- AnalyzeHandler: LLM 分析（标签、普通/深度根因、引入单 diff）
- ReportHandler: 规范规则检查与报告渲染

⚠️ 不要在 pipeline 里再留一份同名实现。历史上 #13 的第一次尝试是"把代码复制到
handler 但从不切换调用方"（752 insertions / 0 deletions），两份同源码随后双向腐烂：
handler 缺 incident_context 注入与 API 降级，pipeline 缺需求-测试传导链采集——
后者使该特性在生产链路里从未运行过。
"""

from src.analyzer.handlers.analyze import AnalyzeHandler
from src.analyzer.handlers.fetch import FetchHandler
from src.analyzer.handlers.report import ReportHandler

__all__ = [
    "AnalyzeHandler",
    "FetchHandler",
    "ReportHandler",
]
