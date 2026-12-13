"""Tests for unified exception hierarchy (REQ-1, Issue #9; 收窄于 #30)。"""

from pathlib import Path

import pytest

from src.core.exceptions import (
    ClusteringError,
    EmbeddingError,
    FaultAnalyzerError,
    LLMError,
    ReportGenerationError,
)

REPO_ROOT = Path(__file__).resolve().parents[1]

# #30 决断后**保留**的异常类（每个都必须有真实抛出点，见 tests/test_exception_wiring.py）。
RETAINED_CLASSES = (
    FaultAnalyzerError,
    ClusteringError,
    EmbeddingError,
    ReportGenerationError,
    LLMError,
)

# #30 删除的装饰类。留着它们当"预留位"正是 issue #30 要清的债。
DELETED_CLASSES = (
    "AnalysisError",
    "LabelingError",
    "RootCauseError",
    "ConfigurationError",
    "DataProcessingError",
    "PreprocessingError",
    "RulesEngineError",
)


def _is_public_exception_class(obj: object) -> bool:
    """判定 obj 是否为"对外可见的异常类"（类型 + Exception 子类 + 非下划线开头）。"""
    return isinstance(obj, type) and issubclass(obj, Exception)


def _exported_exception_names(module: object) -> set[str]:
    """收集模块命名空间里对外暴露的异常类名。

    摊平成显式循环而不是一条叠了三个 `if` 的集合推导：推导式里的每个 `if`
    各算 1 点 CCN，叠起来会把调用方测试顶过 Gate 3 的 5 点上限。
    """
    names: set[str] = set()
    for name, obj in vars(module).items():
        if not _is_public_exception_class(obj):
            continue
        if name.startswith("_"):
            continue
        names.add(name)
    return names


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


class TestRetainedErrorsShareTheBase:
    """保留的每个类都必须挂在基类下（既能单独捕获、也能统一兜底）。"""

    @pytest.mark.parametrize("error_cls", RETAINED_CLASSES)
    def test_inherits_base(self, error_cls: type[FaultAnalyzerError]) -> None:
        error = error_cls("boom")
        assert isinstance(error, FaultAnalyzerError)
        assert isinstance(error, Exception)
        with pytest.raises(FaultAnalyzerError):
            raise error

    @pytest.mark.parametrize("error_cls", RETAINED_CLASSES)
    def test_to_dict_is_serialisable(self, error_cls: type[FaultAnalyzerError]) -> None:
        payload = error_cls("boom").to_dict()
        assert set(payload) == {"error_code", "message", "context"}
        assert payload["message"] == "boom"

    def test_each_retained_class_has_a_distinct_error_code(self) -> None:
        """error_code 是监控聚合键——同一个码出现在两个类上就失去区分度。"""
        codes = [cls("x").error_code for cls in RETAINED_CLASSES]
        assert len(codes) == len(set(codes)), f"error_code 重复：{codes}"


class TestErrorHierarchyCatching:
    """层次结构仍支持"按类捕获"与"统一兜底"两种写法。"""

    def test_catch_all_with_base_error(self) -> None:
        for error_cls in RETAINED_CLASSES:
            with pytest.raises(FaultAnalyzerError):
                raise error_cls("x")

    def test_clustering_and_embedding_are_catchable_separately(self) -> None:
        """两类分别代表"聚类阶段"与"向量通道"，调用方要能分开处置。"""
        with pytest.raises(ClusteringError):
            raise ClusteringError("empty")
        with pytest.raises(EmbeddingError):
            raise EmbeddingError("circuit open")
        # 互不误捕
        assert not issubclass(EmbeddingError, ClusteringError)
        assert not issubclass(ClusteringError, EmbeddingError)

    def test_llm_error_is_catchable_separately_from_report_and_clustering(self) -> None:
        """LLMError 与两者平级：前者查网关与配额。"""
        assert not issubclass(LLMError, ClusteringError)
        assert not issubclass(LLMError, EmbeddingError)
        assert not issubclass(LLMError, ReportGenerationError)

    def test_api_errors_not_in_hierarchy(self) -> None:
        """API errors are separate (not part of FaultAnalyzerError)."""
        from src.api.exceptions import APIError

        api_error = APIError("api fail")
        assert not isinstance(api_error, FaultAnalyzerError)


class TestLLMError:
    """批次6 新增：模型通道失败（Issue #9）。"""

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


class TestDeletedDecorationClasses:
    """#30：删掉的 7 个装饰类**不得**悄悄回来。

    issue #30 原文的判据是"留下 3 个能真正捕获的类胜过 12 个装饰类"。
    本批接线 3 个 + 保留基类与 LLMError、删掉 7 个零抛出点的。
    这条测试是**唯一**能阻止"下次有人顺手把它们加回来"的地方——
    单靠 code review 挡不住。
    """

    @pytest.mark.parametrize("name", DELETED_CLASSES)
    def test_class_is_gone(self, name: str) -> None:
        import src.core.exceptions as module

        assert not hasattr(module, name), (
            f"`{name}` 被重新定义到 src/core/exceptions.py。"
            "它在 #30 里因'定义了但从不抛出'被删除；要加回来必须先有一个真实抛出点，"
            "并在 tests/test_exception_wiring.py 里补上该抛出点的断言"
        )

    def test_module_exports_exactly_the_retained_set(self) -> None:
        """模块里的异常类集合必须**恰好**是保留的那 5 个（不多不少）。"""
        import src.core.exceptions as module

        defined = _exported_exception_names(module)
        assert defined == {cls.__name__ for cls in RETAINED_CLASSES}, (
            f"异常类集合与 #30 决断不符：多出 {sorted(defined - {c.__name__ for c in RETAINED_CLASSES})}，"
            f"缺少 {sorted({cls.__name__ for cls in RETAINED_CLASSES} - defined)}"
        )


class TestSingleSourceOfTruth:
    """异常体系只允许有一份事实源（#13 的教训：同一职责不留第二份）。"""

    def test_no_root_level_exceptions_module(self) -> None:
        """#9 原文点名的 `src/exceptions.py` 不该被建出来。

        判据记在 `src/core/exceptions.py` 的模块 docstring 里：既有体系已在
        `src/core/`，再建一份会让"catch 所有分析异常"出现两种写法。
        """
        offenders = list((REPO_ROOT / "src").glob("exceptions.py"))
        assert not offenders, f"出现了第二份异常体系：{offenders}"

    def test_every_analyzer_module_imports_from_core(self) -> None:
        """analyzer 域要用异常时只能从 core 引，避免各自定义局部基类。"""
        offenders: list[str] = []
        for path in (REPO_ROOT / "src" / "analyzer").rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            if "exceptions import" in text and "from src.core.exceptions" not in text:
                offenders.append(path.relative_to(REPO_ROOT).as_posix())
        assert not offenders, f"从非 core 位置引入异常体系：{offenders}"
