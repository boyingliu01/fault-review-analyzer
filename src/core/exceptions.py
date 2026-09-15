"""Unified exception hierarchy for Fault Review Analyzer.

Provides a structured exception hierarchy for consistent error handling
across all modules. Each exception includes an error_code for programmatic
handling and a context dict for debugging information.

Issue: #9 — Pipeline 错误处理框架

本模块是异常体系的**唯一事实源**（#13 的教训：同一职责不留第二份）。
相对 issue #9 原文的判据取舍（逐条核对过，不是照抄清单）：

1. AC 点名的路径是 `src/exceptions.py`，但 `src/core/exceptions.py` 已存在且
   已实现 AC#5（error_code / context / to_dict）。再建一份会让"catch 所有分析
   异常"出现两种写法，故在此补齐缺类而不新建模块。
2. AC 点名的 `ChromaDBError` 不建：全仓 `import chromadb` 零命中，向量存储实际
   走 `src/storage/`（SQLite + JSON），为一个不存在的组件建异常类是死代码。
3. AC 点名的 `PipelineError` 不建：`AnalysisPipeline` 唯一的 broad catch 是
   `run_single` 的刻意安全掩蔽，它**从不上抛**（对外契约是"永远返回带 error
   字段的 result"）。建了就是一个没人抛的异常类——与本 issue 要修的"体系建了
   没人用"是同一种债。等掩蔽策略改为结构化失败时再随需求引入。
4. `APIError` 有意**不**并入本层次：`src/api/exceptions.py` 面向 HTTP 契约
   （状态码 → 响应体），由 `tests/test_exceptions.py::test_api_errors_not_in_hierarchy`
   锁定，调用方需要能区分"外部接口故障"与"本项目分析故障"。

新增类只保留有真实抛出点的：`LLMError`（`src/analyzer/llm_provider.py`）。
"""

from __future__ import annotations

from typing import Any


class FaultAnalyzerError(Exception):
    """Base exception for all Fault Review Analyzer errors.

    All custom exceptions in the project should inherit from this class,
    enabling callers to catch all analyzer-related errors with a single
    except clause.

    Attributes:
        message: Human-readable error description.
        error_code: Machine-readable error code (e.g., "ANALYZER_001").
        context: Additional debugging information.
    """

    def __init__(
        self,
        message: str = "An unexpected error occurred",
        *,
        error_code: str = "ANALYZER_000",
        context: dict[str, Any] | None = None,
    ) -> None:
        self.message = message
        self.error_code = error_code
        self.context: dict[str, Any] = context or {}
        super().__init__(self.message)

    def __str__(self) -> str:
        return self.message

    def to_dict(self) -> dict[str, Any]:
        """Serialize error to dict for logging/API responses."""
        return {
            "error_code": self.error_code,
            "message": self.message,
            "context": self.context,
        }


# --- Analysis Errors ---


class AnalysisError(FaultAnalyzerError):
    """Error during fault analysis (clustering, labeling, root cause)."""

    def __init__(
        self,
        message: str = "Analysis failed",
        *,
        error_code: str = "ANALYSIS_000",
        context: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, error_code=error_code, context=context)


class ClusteringError(AnalysisError):
    """Error during HDBSCAN clustering phase."""

    def __init__(
        self,
        message: str = "Clustering failed",
        *,
        error_code: str = "CLUSTER_000",
        context: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, error_code=error_code, context=context)


class LabelingError(AnalysisError):
    """Error during LLM label generation."""

    def __init__(
        self,
        message: str = "Label generation failed",
        *,
        error_code: str = "LABEL_000",
        context: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, error_code=error_code, context=context)


class RootCauseError(AnalysisError):
    """Error during root cause analysis."""

    def __init__(
        self,
        message: str = "Root cause analysis failed",
        *,
        error_code: str = "ROOTCAUSE_000",
        context: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, error_code=error_code, context=context)


# --- Report Errors ---


class ReportGenerationError(FaultAnalyzerError):
    """Error during report generation."""

    def __init__(
        self,
        message: str = "Report generation failed",
        *,
        error_code: str = "REPORT_000",
        context: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, error_code=error_code, context=context)


# --- Configuration Errors ---


class ConfigurationError(FaultAnalyzerError):
    """Error in configuration (missing keys, invalid values)."""

    def __init__(
        self,
        message: str = "Configuration error",
        *,
        error_code: str = "CONFIG_000",
        context: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, error_code=error_code, context=context)


# --- Data Processing Errors ---


class DataProcessingError(FaultAnalyzerError):
    """Error during data preprocessing or transformation."""

    def __init__(
        self,
        message: str = "Data processing failed",
        *,
        error_code: str = "DATA_000",
        context: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, error_code=error_code, context=context)


class EmbeddingError(DataProcessingError):
    """Error during embedding generation."""

    def __init__(
        self,
        message: str = "Embedding generation failed",
        *,
        error_code: str = "EMBED_000",
        context: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, error_code=error_code, context=context)


class PreprocessingError(DataProcessingError):
    """Error during data preprocessing."""

    def __init__(
        self,
        message: str = "Preprocessing failed",
        *,
        error_code: str = "PREPROCESS_000",
        context: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, error_code=error_code, context=context)


# --- Rules Engine Errors ---


class RulesEngineError(FaultAnalyzerError):
    """Error in rules engine (rule evaluation, conflict detection)."""

    def __init__(
        self,
        message: str = "Rules engine error",
        *,
        error_code: str = "RULES_000",
        context: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, error_code=error_code, context=context)


# --- LLM Transport Errors ---


class LLMError(FaultAnalyzerError):
    """Error while calling an LLM endpoint.

    与 AnalysisError 分开放：AnalysisError 表示"分析逻辑没得出结论"，
    LLMError 表示"模型通道本身失败"（连接/限流/鉴权/畸形响应）。二者对运维的
    处置动作不同——前者调 prompt 或补数据，后者查网关与配额。

    context 约定字段：
        model: 目标模型名。
        attempts: 已尝试次数。
        exception_type: 原始异常类型名（保留在 ``__cause__`` 之外便于聚合统计）。
        retryable: 该异常是否属于可重试的传输类故障。
    """

    def __init__(
        self,
        message: str = "LLM call failed",
        *,
        error_code: str = "LLM_000",
        context: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, error_code=error_code, context=context)
