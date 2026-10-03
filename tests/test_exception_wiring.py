"""#30：`src/core/exceptions.py` 的每个保留类都必须有**真实**抛出点。

## 判据形态（本文件是 issue #30 的承重锁面）

`tests/test_broad_except_hygiene.py::TestExceptionClassEarnsItsPlace` 只做**源码文本级**
断言（"src/ 里搜得到 `raise XxxError`"）。文本锁有一个众所周知的缺口：
`raise ClusteringError(...)` 可以写在一个**永远不会被执行**的分支里，测试照样全绿——
那就成了 G4 实测教训里说的"必须被忽略的门禁"。

所以本文件对每个类断言的是**行为**：在一个**真实失败路径**上触发它，并用
`pytest.raises` 确认抛出的正是该类、`error_code` 正确、`__cause__` 未被吞掉。

## 双向反证（不是嘴上说说）

`output/_g6_counterproof_30.py` 把三处接线点逐一还原成**接线前的裸异常**形态并跑本文件：

| 形态 | 预期 |
|---|---|
| 接线后（现状） | 全绿 |
| `ClusteringError` 还原为 `ValueError` | 对应用例**红** |
| `EmbeddingError` 还原为裸 `raise` | 对应用例**红** |
| `ReportGenerationError` 还原为 `ValueError` | 对应用例**红** |

## ⚠️ 为什么这条门禁**只能**限定在 `src/core/exceptions.py`

G4 做全仓"零读者符号"扫描时实测：第一版报 127 条、收紧后仍 91 条，
**绝大多数不是缺陷**——异常类由调用方 `raise`、pydantic 模型走属性、框架按名调用，
源码字面搜不到。把那些判红等于造一个必须被忽略的门禁，**比没有门禁更糟**。

本文件的适用范围之所以成立，是因为 `src/core/exceptions.py` 里的类**语义上就是**
被本项目 `src/` 主动抛出的类型；"有没有抛出点"在这里是**可判定**的。
这个判据**不可推广**成全仓扫描，故本文件只扫这一个模块。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from src.core.exceptions import (
    ClusteringError,
    EmbeddingError,
    FaultAnalyzerError,
    LLMError,
    ReportGenerationError,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestClusteringErrorIsWired:
    """接线点：`src/clustering/analyzer.py::ClusterAnalyzer.fit_predict`。"""

    def test_empty_embeddings_raise_clustering_error(self) -> None:
        """**真实失败路径**：喂空向量必须抛 `ClusteringError`（原先抛裸 `ValueError`）。"""
        from src.clustering.analyzer import ClusterAnalyzer

        analyzer = ClusterAnalyzer()
        with pytest.raises(ClusteringError) as excinfo:
            analyzer.fit_predict(np.array([]))
        assert excinfo.value.error_code == "CLUSTER_000"
        assert excinfo.value.context.get("algorithm") == "hdbscan"
        assert "空" in str(excinfo.value)

    def test_unknown_algorithm_raises_clustering_error(self) -> None:
        from src.clustering.analyzer import ClusterAnalyzer

        analyzer = ClusterAnalyzer(algorithm="definitely-not-an-algorithm")
        with pytest.raises(ClusteringError) as excinfo:
            analyzer.fit_predict(np.array([[1.0, 2.0], [3.0, 4.0]]))
        assert excinfo.value.error_code == "CLUSTER_001"
        assert "definitely-not-an-algorithm" in str(excinfo.value)

    def test_clustering_error_is_catchable_as_base(self) -> None:
        """调用方按基类统一兜底也必须能捕到（否则接线就断了既有 except 分支）。"""
        from src.clustering.analyzer import ClusterAnalyzer

        with pytest.raises(FaultAnalyzerError):
            ClusterAnalyzer().fit_predict(np.array([]))

    def test_happy_path_does_not_raise_clustering_error(self) -> None:
        """反向：正常输入不得抛异常（接线不能把功能弄坏）。"""
        from src.clustering.analyzer import ClusterAnalyzer

        embeddings = np.random.default_rng(0).random((12, 4))
        result = ClusterAnalyzer(min_cluster_size=3, min_samples=2).fit_predict(embeddings)
        assert result is not None
        assert len(result.labels) == 12


class TestEmbeddingErrorIsWired:
    """接线点：`src/embedding/generator.py` 的 `embed_text` / `_embed_batch_internal`。"""

    def _generator(self, **overrides: Any) -> Any:
        from src.embedding.generator import EmbeddingGenerator

        params: dict[str, Any] = {
            "provider": "openai",
            "model": "text-embedding-3-small",
            "api_key": "test-key-not-real",
            "base_url": "https://example.invalid/v1",
        }
        params.update(overrides)
        return EmbeddingGenerator(**params)

    def test_upstream_failure_raises_embedding_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """**真实失败路径**：上游调用失败必须抛 `EmbeddingError`（原先裸 `raise`）。

        这样监控才能按 `EMBED_000` 聚合"向量通道挂了"——原先只能看到裸的
        `RuntimeError`，与业务异常混在一起。
        """
        generator = self._generator()

        class _Boom:
            class embeddings:  # noqa: N801 - 复刻 SDK 的命名空间形状
                @staticmethod
                async def create(**_: Any) -> Any:
                    raise RuntimeError("upstream exploded")

        monkeypatch.setattr(generator, "_get_client", lambda: _Boom())

        with pytest.raises(EmbeddingError) as excinfo:
            asyncio.run(generator.embed_text("一段故障描述"))
        assert excinfo.value.error_code == "EMBED_000"
        assert excinfo.value.context.get("exception_type") == "RuntimeError"
        assert excinfo.value.context.get("model") == "text-embedding-3-small"
        # 原始异常必须留在 __cause__（#31 确立的"对内不掩蔽"口径）
        assert isinstance(excinfo.value.__cause__, RuntimeError)

    def test_batch_upstream_failure_raises_embedding_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        generator = self._generator()

        class _Boom:
            class embeddings:  # noqa: N801
                @staticmethod
                async def create(**_: Any) -> Any:
                    raise RuntimeError("batch exploded")

        monkeypatch.setattr(generator, "_get_client", lambda: _Boom())

        with pytest.raises(EmbeddingError) as excinfo:
            asyncio.run(generator._embed_batch_internal(["a", "b"]))
        assert excinfo.value.error_code == "EMBED_000"
        assert excinfo.value.context.get("batch_size") == 2
        assert isinstance(excinfo.value.__cause__, RuntimeError)

    def test_uninitialised_client_raises_embedding_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        generator = self._generator()
        monkeypatch.setattr(generator, "_get_client", lambda: None)
        with pytest.raises(EmbeddingError) as excinfo:
            asyncio.run(generator._embed_batch_internal(["a"]))
        assert excinfo.value.error_code == "EMBED_001"

    def test_embedding_error_is_catchable_as_base(self, monkeypatch: pytest.MonkeyPatch) -> None:
        generator = self._generator()

        class _Boom:
            class embeddings:  # noqa: N801
                @staticmethod
                async def create(**_: Any) -> Any:
                    raise RuntimeError("boom")

        monkeypatch.setattr(generator, "_get_client", lambda: _Boom())
        with pytest.raises(FaultAnalyzerError):
            asyncio.run(generator.embed_text("x"))

    def test_blank_text_still_raises_valueerror_not_embedding_error(self) -> None:
        """**边界不容漂移**：空文本是**入参校验**，接线前就是裸 `ValueError`，
        且抛出点在 `try` 之外 ⇒ 不得被改成 `EmbeddingError`。

        这条是"接线不能顺手扩大语义"的反向锁：`ValueError` 表示"调用方传错了"，
        `EmbeddingError` 表示"向量通道失败"，两者处置动作不同。
        """
        generator = self._generator()
        with pytest.raises(ValueError) as excinfo:
            asyncio.run(generator.embed_text("   "))
        assert not isinstance(excinfo.value, EmbeddingError)


class TestReportGenerationErrorIsWired:
    """接线点：`src/report/generator.py::ReportGenerator.generate` / `_export_excel`。"""

    def _invalid_report_data(self) -> Any:
        """空标题 + 空摘要 ⇒ 触发 `validate_data` 的失败分支。"""
        from datetime import datetime

        from src.report.generator import ReportData, ReportType

        return ReportData(
            title="",
            type=ReportType.SUMMARY,
            generated_at=datetime.now(),
            summary={},
        )

    def _valid_report_data(self) -> Any:
        from datetime import datetime

        from src.report.generator import ReportData, ReportType

        return ReportData(
            title="故障复盘",
            type=ReportType.SUMMARY,
            generated_at=datetime.now(),
            summary={"任务": "11745664"},
        )

    def test_invalid_data_raises_report_generation_error(self, tmp_path: Path) -> None:
        """**真实失败路径**：报告数据校验失败必须抛 `ReportGenerationError`。"""
        from src.report.generator import ReportGenerator

        generator = ReportGenerator(output_dir=tmp_path)
        with pytest.raises(ReportGenerationError) as excinfo:
            generator.generate(self._invalid_report_data())
        assert excinfo.value.error_code == "REPORT_000"
        assert excinfo.value.context.get("errors")

    def test_excel_without_target_raises_report_generation_error(self, tmp_path: Path) -> None:
        from src.report.generator import ReportFormat, ReportGenerator

        generator = ReportGenerator(output_dir=None)
        with pytest.raises(ReportGenerationError) as excinfo:
            generator.generate(self._valid_report_data(), format=ReportFormat.EXCEL, filename=None)
        assert excinfo.value.error_code == "REPORT_001"

    def test_report_generation_error_is_catchable_as_base(self, tmp_path: Path) -> None:
        from src.report.generator import ReportGenerator

        with pytest.raises(FaultAnalyzerError):
            ReportGenerator(output_dir=tmp_path).generate(self._invalid_report_data())

    def test_excel_export_point_names_the_extra(self) -> None:
        """Excel 依赖缺失点必须点名包**与该装的 extra**（同 #44 AC3 口径）。

        `openpyxl` 在本机装着，故行为分支用**源码结构 + 消息文本**锁；
        真正的缺件行为由 `test_export_excel_import_error_is_actionable` 用 import hook 验。
        """
        source = (REPO_ROOT / "src" / "report" / "generator.py").read_text(encoding="utf-8")
        assert "REPORT_002" in source
        assert "pip install" in source
        assert "openpyxl" in source

    def test_export_excel_import_error_is_actionable(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """屏蔽 openpyxl 后，抛的是带安装指令的 `ReportGenerationError`。"""
        import builtins

        from src.report.generator import ReportGenerator

        real_import = builtins.__import__

        def _guard(name: str, *args: Any, **kwargs: Any) -> Any:
            if name.split(".")[0] == "openpyxl":
                raise ImportError(f"blocked for test: {name}")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", _guard)
        generator = ReportGenerator(output_dir=tmp_path)
        with pytest.raises(ReportGenerationError) as excinfo:
            generator._export_excel(self._valid_report_data(), tmp_path / "out.xlsx")
        assert excinfo.value.error_code == "REPORT_002"
        assert "pip install" in str(excinfo.value)
        assert "openpyxl" in str(excinfo.value)
        assert isinstance(excinfo.value.__cause__, ImportError)

    def test_happy_path_markdown_report_still_works(self, tmp_path: Path) -> None:
        """反向：正常报告生成不得受影响。"""
        from src.report.generator import ReportFormat, ReportGenerator

        generator = ReportGenerator(output_dir=tmp_path)
        out = generator.generate(
            self._valid_report_data(), format=ReportFormat.MARKDOWN, filename="r.md"
        )
        assert Path(out).exists()
        assert "故障复盘" in Path(out).read_text(encoding="utf-8")


class TestLLMErrorIsWired:
    """接线点：`src/analyzer/llm_provider.py`（批次6 已有，此处只做回归锚点）。"""

    def test_llm_provider_module_raises_llm_error(self) -> None:
        source = (REPO_ROOT / "src" / "analyzer" / "llm_provider.py").read_text(encoding="utf-8")
        assert "raise LLMError(" in source, (
            "LLMError 的抛出点消失了——它是批次6 建立的唯一类型化通道失败出口"
        )

    def test_llm_error_class_is_still_exception_subclass(self) -> None:
        assert issubclass(LLMError, FaultAnalyzerError)


class TestNoDecorativeClassesRemain:
    """#30 的收口断言：装饰类不允许回到模块里（与 test_exceptions.py 互为冗余）。"""

    def test_no_raise_site_means_no_class(self) -> None:
        """模块里每个类（除基类）都能在本文件里找到对应的接线点测试类。

        这是"文本锁"与"行为锁"的**交叉校验**：文本锁说"src/ 里有 raise"，
        行为锁说"真实路径上确实抛得出来"。两者都在，才算这个类真的挣到了位置。
        """
        import src.core.exceptions as module

        defined = {
            name
            for name, obj in vars(module).items()
            if isinstance(obj, type) and issubclass(obj, Exception) and not name.startswith("_")
        }
        covered = {
            "FaultAnalyzerError",  # 基类，由下面显式登记
            "ClusteringError",
            "EmbeddingError",
            "ReportGenerationError",
            "LLMError",
        }
        assert defined == covered, (
            f"异常类集合与本文件的接线点覆盖不一致：模块={sorted(defined)}，"
            f"已锁={sorted(covered)}。新增类必须同时补行为锁"
        )

    def test_base_class_has_no_raise_site_by_design(self) -> None:
        """基类**故意**没有抛出点（只用于统一捕获）——这条就是它的登记处。"""
        hits: list[str] = []
        for path in list((REPO_ROOT / "src").rglob("*.py")) + list(
            (REPO_ROOT / "scripts").rglob("*.py")
        ):
            text = path.read_text(encoding="utf-8")
            if "raise FaultAnalyzerError(" in text:
                hits.append(path.relative_to(REPO_ROOT).as_posix())
        assert not hits, (
            f"基类 `FaultAnalyzerError` 出现了直接 raise 点：{hits}。"
            "按 #30 的口径它只用于捕获；若确要直接抛它，请更新本条测试与模块 docstring"
        )
