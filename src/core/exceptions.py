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

## #30 的决断（2026-10-03）：**接线 3 个、删掉 6 个**

#30 取证：本模块 12 个类里只有 2 个有抛出点（`LLMError`；`DataProcessingError` 的三处
随 #7 删 `pdf_parser.py` 一起消失，故现在只剩 1 个）。issue 给的两条路是"接线"或"删类"，
**不要都做**。本批按**逐个类的真实失败边界**裁定，而不是一刀切：

**接线（真有以异常形式逃逸的边界，且调用方能按类型分流）**

| 类 | 接线点 | 为什么它值得存在 |
|---|---|---|
| `ClusteringError` | `src/clustering/analyzer.py::fit_predict` | 原抛裸 `ValueError("Embeddings cannot be empty")` / `ValueError("Unknown algorithm")`——调用方无法与"输入校验失败"区分；类型化后可单独捕获 |
| `EmbeddingError` | `src/embedding/generator.py::embed_text` / `embed_batch` | 原先熔断/客户端未初始化原样上抛裸异常，`record_failure` 之后**没有任何地方**能按类型聚合"向量通道挂了" |
| `ReportGenerationError` | `src/report/generator.py` 的渲染落盘边界 | 原抛裸 `ValueError`/底层 `ImportError`（如缺 openpyxl），报告失败与"数据缺失"在调用方看来一样 |

**删除（确认没有任何真实失败边界会以该类型逃逸）**

| 类 | 删除理由（#30 取证原文 + 本批复核） |
|---|---|
| `AnalysisError` | `ClusteringError` 的父类；删掉子类后它自己也无人抛。**留着就是分组装饰** |
| `LabelingError` | `src/analyzer/labeling/**` 对标签生成失败一律降级为空/兜底标签，**从不上抛**——没有失败边界 |
| `RootCauseError` | 根因分析失败以 `INSUFFICIENT_CAUSE` **结论**呈现，不走异常 |
| `ConfigurationError` | 配置校验走 `ConfigValidator` 返回**错误列表**（#35 已定案"校验器不打日志、只交渲染层"），不抛异常 |
| `PreprocessingError` | `src/preprocessor/**` 零 `except`，预处理失败原样上抛——没有本层可加的语义 |
| `RulesEngineError` | 规则正则执行失败只 `warning` 后**跳过该条规则**，从不上抛（#36 已把装载面收进 `RulesEngine`） |
| `DataProcessingError` | 随 #7 删 `pdf_parser.py` 带走其唯一 3 个 raise 点；删掉 `EmbeddingError` 后它不再有子类，自身零抛出 |

**判据（本批新增，防"装饰类"重新累积）**：
`tests/test_exception_wiring.py` 对每个保留的类断言**真有抛出点**，
且该抛出点能被 `pytest.raises` 在**真实失败路径**上触发（不是 `raise X()` 的空转），
另做**双向反证**：把某个接线点的 `raise XxxError` 换回裸异常，对应测试必须转红。

**教训（G4 实测，直接决定本文件的判据形态）**：全仓"零读者符号"扫描第一版报 127 条、
收紧后仍 91 条，绝大多数**不是缺陷**（异常类由调用方 raise、pydantic 模型走属性、
框架按名调用，源码字面搜不到）。⇒ 判"异常类无抛出点"**只在本模块范围内成立**
（这里的类就是被 `src/` 主动 `raise` 的），**不能推广成一条全仓门禁**——
那会造出一个必须被忽略的假红门禁，比没有门禁更糟。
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


class ClusteringError(FaultAnalyzerError):
    """Error during HDBSCAN clustering phase.

    抛出点：`src/clustering/analyzer.py::ClusterAnalyzer.fit_predict`
    （空输入、未知算法名）。
    """

    def __init__(
        self,
        message: str = "Clustering failed",
        *,
        error_code: str = "CLUSTER_000",
        context: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, error_code=error_code, context=context)


# --- Report Errors ---


class ReportGenerationError(FaultAnalyzerError):
    """Error during report generation.

    抛出点：`src/report/generator.py` 的渲染/落盘边界。
    """

    def __init__(
        self,
        message: str = "Report generation failed",
        *,
        error_code: str = "REPORT_000",
        context: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, error_code=error_code, context=context)


# --- Data Processing Errors ---


class EmbeddingError(FaultAnalyzerError):
    """Error during embedding generation.

    抛出点：`src/embedding/generator.py::EmbeddingGenerator.embed_text` /
    `embed_batch`（熔断打开、客户端未初始化、上游返回畸形数据）。

    与 `DataProcessingError` 的分组关系已随 #30 删除该类而消失：本类现在直接挂在
    基类下。理由——留着零抛出点的分组父类，就是 issue #30 要清的那种"装饰类型"。
    """

    def __init__(
        self,
        message: str = "Embedding generation failed",
        *,
        error_code: str = "EMBED_000",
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
