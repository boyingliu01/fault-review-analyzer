"""分析模块 - 代码变更分析、根因分析、违规检测与改进建议

⚠️ 本包曾 re-export `ClusteringAnalyzer`（`src/analysis/clustering.py`），issue #60 实测其在
`src/` 内零读者而删除：在产链路用的是 `src/clustering/analyzer.py::ClusterAnalyzer`，两份实现
形状相同（都产 `ClusterResult`）但前者无人调用。聚类能力一律走 `src.clustering`，不要在这里找。
原 docstring 里的"可解释性分析"（`explainability.py`，SHAP 归因）同批删除——`shap`/`matplotlib`
在本机与 CI 都未安装，那条路恒走降级，且没有任何 CLI/API 入口可达。
"""

from .code_change_analyzer import CodeChangeAnalyzer
from .enhanced_llm_analyzer import EnhancedLLMAnalyzer
from .improvement_recommender import ImprovementRecommender
from .root_cause.analyzer import RootCauseAnalyzer as DeepRootCauseAnalyzer
from .root_cause.models import ExistingFaultAnalysis, FaultAnalysisInput
from .violation_detector import ViolationDetector

__all__ = [
    "DeepRootCauseAnalyzer",
    "FaultAnalysisInput",
    "ExistingFaultAnalysis",
    "EnhancedLLMAnalyzer",
    "ViolationDetector",
    "ImprovementRecommender",
    "CodeChangeAnalyzer",
]
