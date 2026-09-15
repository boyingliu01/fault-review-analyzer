"""Pipeline handlers package.

每个 handler 持有流水线**一个阶段的实现**；`AnalysisPipeline` 只做编排与依赖装配，
按步骤委托给这里的方法（#13）。

- FetchHandler: API/cache 取数
- PreprocessHandler: 文本预处理与图片证据增强
- ClusterHandler: 聚类文本构造、簇分配、簇语义标签与结果组装
- CodeAnalysisHandler: 代码变更分析、违规初筛、diff 的 LLM 语义分析
- AnalyzeHandler: LLM 分析（标签、普通/深度根因、引入单 diff）
- ReportHandler: 规范规则检查与报告渲染

⚠️ 不要在 pipeline 里再留一份同名实现。历史上 #13 的第一次尝试是"把代码复制到
handler 但从不切换调用方"（752 insertions / 0 deletions），两份同源码随后双向腐烂：
handler 缺 incident_context 注入与 API 降级，pipeline 缺需求-测试传导链采集——
后者使该特性在生产链路里从未运行过。

向量化一步**不设 handler**：实现已在 `src/embedding/generator.py`，pipeline 侧只有
1 行调用，再包一层只是多一次跳转。#13 要的是"pipeline 只留编排"，不是"每步配一个壳"。
"""

from src.analyzer.handlers.analyze import AnalyzeHandler
from src.analyzer.handlers.cluster import ClusterHandler
from src.analyzer.handlers.code_analysis import CodeAnalysisHandler
from src.analyzer.handlers.fetch import FetchHandler
from src.analyzer.handlers.preprocess import PreprocessHandler
from src.analyzer.handlers.report import ReportHandler

__all__ = [
    "AnalyzeHandler",
    "ClusterHandler",
    "CodeAnalysisHandler",
    "FetchHandler",
    "PreprocessHandler",
    "ReportHandler",
]
