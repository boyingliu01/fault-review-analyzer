"""Tests for unified exception hierarchy (REQ-1, Issue #9)."""

from pathlib import Path

import pytest

from src.core.exceptions import (
    AnalysisError,
    ClusteringError,
    ConfigurationError,
    DataProcessingError,
    EmbeddingError,
    FaultAnalyzerError,
    LabelingError,
    LLMError,
    PreprocessingError,
    ReportGenerationError,
    RootCauseError,
    RulesEngineError,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestFaultAnalyzerError:
    """Test base exception class."""

    def test_base_error_with_message(self) -> None:
        """Base error stores message correctly."""
        error = FaultAnalyzerError("something went wrong")
        assert str(error) == "something went wrong"
        assert error.error_code == "ANALYZER_000"
        assert error.context == {}

    def test_base_error_with_error_code(self) -> None:
        """Base error stores custom error code."""
        error = FaultAnalyzerError("bad config", error_code="CONFIG_001")
        assert error.error_code == "CONFIG_001"

    def test_base_error_with_context(self) -> None:
        """Base error stores context dict."""
        ctx = {"task_id": 12345, "phase": "analyze"}
        error = FaultAnalyzerError("failed", context=ctx)
        assert error.context == ctx
        assert error.context["task_id"] == 12345

    def test_base_error_is_exception(self) -> None:
        """Base error is a proper Exception."""
        error = FaultAnalyzerError("test")
        assert isinstance(error, Exception)

    def test_base_error_can_be_raised_and_caught(self) -> None:
        """Base error can be raised and caught as Exception."""
        with pytest.raises(FaultAnalyzerError):
            raise FaultAnalyzerError("test error")


class TestAnalysisError:
    """Test analysis-specific errors."""

    def test_analysis_error_inherits_base(self) -> None:
        """AnalysisError inherits from FaultAnalyzerError."""
        error = AnalysisError("analysis failed")
        assert isinstance(error, FaultAnalyzerError)
        assert isinstance(error, Exception)

    def test_clustering_error_inherits_analysis(self) -> None:
        """ClusteringError inherits from AnalysisError."""
        error = ClusteringError("no clusters found")
        assert isinstance(error, AnalysisError)
        assert isinstance(error, FaultAnalyzerError)

    def test_labeling_error_inherits_analysis(self) -> None:
        """LabelingError inherits from AnalysisError."""
        error = LabelingError("LLM timeout")
        assert isinstance(error, AnalysisError)

    def test_root_cause_error_inherits_analysis(self) -> None:
        """RootCauseError inherits from AnalysisError."""
        error = RootCauseError("insufficient data")
        assert isinstance(error, AnalysisError)


class TestReportGenerationError:
    """Test report generation errors."""

    def test_report_error_inherits_base(self) -> None:
        """ReportGenerationError inherits from FaultAnalyzerError."""
        error = ReportGenerationError("template not found")
        assert isinstance(error, FaultAnalyzerError)

    def test_report_error_with_format_context(self) -> None:
        """Report error can include format context."""
        error = ReportGenerationError(
            "unsupported format",
            context={"format": "xml"},
        )
        assert error.context["format"] == "xml"


class TestConfigurationError:
    """Test configuration errors."""

    def test_config_error_inherits_base(self) -> None:
        """ConfigurationError inherits from FaultAnalyzerError."""
        error = ConfigurationError("missing API key")
        assert isinstance(error, FaultAnalyzerError)


class TestDataProcessingError:
    """Test data processing errors."""

    def test_data_processing_error_inherits_base(self) -> None:
        """DataProcessingError inherits from FaultAnalyzerError."""
        error = DataProcessingError("invalid data format")
        assert isinstance(error, FaultAnalyzerError)

    def test_embedding_error_inherits_data_processing(self) -> None:
        """EmbeddingError inherits from DataProcessingError."""
        error = EmbeddingError("dimension mismatch")
        assert isinstance(error, DataProcessingError)
        assert isinstance(error, FaultAnalyzerError)

    def test_preprocessing_error_inherits_data_processing(self) -> None:
        """PreprocessingError inherits from DataProcessingError."""
        error = PreprocessingError("empty input")
        assert isinstance(error, DataProcessingError)


class TestRulesEngineError:
    """Test rules engine errors."""

    def test_rules_error_inherits_base(self) -> None:
        """RulesEngineError inherits from FaultAnalyzerError."""
        error = RulesEngineError("rule not found")
        assert isinstance(error, FaultAnalyzerError)


class TestLLMError:
    """批次6 新增：模型通道失败（Issue #9）。"""

    def test_inherits_base_but_not_analysis(self) -> None:
        """LLMError 与 AnalysisError 平级：前者查网关与配额，后者调 prompt 或补数据。"""
        error = LLMError("gateway 502")
        assert isinstance(error, FaultAnalyzerError)
        assert not isinstance(error, AnalysisError)

    def test_carries_transport_context(self) -> None:
        """AC#5：异常携带排查所需上下文，且可序列化。"""
        error = LLMError(
            "LLM 调用失败: ConnectError",
            context={"model": "qwen3", "attempts": 3, "retryable": True},
        )
        payload = error.to_dict()
        assert payload["error_code"] == "LLM_000"
        assert payload["context"]["attempts"] == 3
        assert payload["context"]["model"] == "qwen3"

    def test_context_carries_no_prompt_text(self) -> None:
        """消息与 context 由抛出点自行构造：本类不自动吸收上游异常正文。

        上游正文是否被塞进来是抛出点的责任，`tests/test_llm_provider.py::
        TestGenerateFailureSemantics::test_error_message_has_no_request_payload`
        在那里锁；这里只锁"基类不会替你把 __cause__ 拼进 to_dict"。
        """
        error = LLMError("LLM 调用失败: RuntimeError", context={"exception_type": "RuntimeError"})
        payload = error.to_dict()
        assert payload["message"] == "LLM 调用失败: RuntimeError"
        assert set(payload["context"]) == {"exception_type"}


class TestSingleSourceOfTruth:
    """异常体系只允许有一份事实源（#13 的教训：同一职责不留第二份）。"""

    def test_no_root_level_exceptions_module(self) -> None:
        """#9 原文点名的 `src/exceptions.py` 不该被建出来。

        判据记在 `src/core/exceptions.py` 的模块 docstring 里：既有体系已在
        `src/core/`，再建一份会让"catch 所有分析异常"出现两种写法。
        """
        offenders = list((REPO_ROOT / "src").glob("exceptions.py"))
        assert not offenders, f"出现了第二份异常体系：{offenders}"

    def test_every_analysis_module_imports_from_core(self) -> None:
        """analyzer 域要用异常时只能从 core 引，避免各自定义局部基类。"""
        offenders: list[str] = []
        for path in (REPO_ROOT / "src" / "analyzer").rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            if "exceptions import" in text and "from src.core.exceptions" not in text:
                offenders.append(path.relative_to(REPO_ROOT).as_posix())
        assert not offenders, f"从非 core 位置引入异常体系：{offenders}"


class TestErrorHierarchyCatching:
    """Test that errors can be caught at different hierarchy levels."""

    def test_catch_all_with_base_error(self) -> None:
        """All custom errors catchable with FaultAnalyzerError."""
        errors = [
            AnalysisError("a"),
            ClusteringError("b"),
            ReportGenerationError("c"),
            ConfigurationError("d"),
            DataProcessingError("e"),
            RulesEngineError("f"),
            LLMError("g"),
        ]
        for error in errors:
            with pytest.raises(FaultAnalyzerError):
                raise error

    def test_catch_analysis_errors_specifically(self) -> None:
        """Analysis sub-errors catchable with AnalysisError."""
        for error_cls in [ClusteringError, LabelingError, RootCauseError]:
            with pytest.raises(AnalysisError):
                raise error_cls("test")

    def test_catch_data_processing_errors_specifically(self) -> None:
        """Data processing sub-errors catchable with DataProcessingError."""
        for error_cls in [EmbeddingError, PreprocessingError]:
            with pytest.raises(DataProcessingError):
                raise error_cls("test")

    def test_api_errors_not_in_hierarchy(self) -> None:
        """API errors are separate (not part of FaultAnalyzerError)."""
        from src.api.exceptions import APIError

        api_error = APIError("api fail")
        assert not isinstance(api_error, FaultAnalyzerError)
