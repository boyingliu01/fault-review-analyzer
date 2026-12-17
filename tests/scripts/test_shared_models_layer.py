"""跨层共享的数据模型都住在 core 层，原层只做 re-export。

2026-12-17 · 第 2 批：在 task_models 之后，又把三组共享数据契约搬进 core——
`preprocess_models`（ProcessedTask / TextSegment / PreprocessResult）、
`report_models`（BatchReport / ReportFormat / …）、`feedback_models`（Feedback / …）。
连同 `report_models.ReportFormat`，共消掉 6 条 Gate 6 债务。

判据同 task_models：**同一对象**（不是第二份定义）、业务层不得再 import 原层模块、
反方向（跨层读者）指回 core。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

#: (原层模型模块, 名称集合) —— 全组都必须在 core 里声明，且与原层是同一对象。
_RELOCATED = [
    (
        "src.preprocessor",
        "models",
        "src.core.preprocess_models",
        ("TextSegment", "ProcessedTask", "PreprocessResult"),
    ),
    (
        "src.report",
        "models",
        "src.core.report_models",
        (
            "ReportSection",
            "AnalysisReport",
            "ClusterReport",
            "BatchReport",
            "BatchReviewTaskEntry",
            "BatchReviewReport",
            "ReportFormat",
            "REVIEW_DISCLAIMER",
            "REPORT_FILE_EXTENSIONS",
        ),
    ),
    (
        "src.feedback",
        "models",
        "src.core.feedback_models",
        (
            "FeedbackType",
            "FeedbackRating",
            "Feedback",
            "FeedbackCreate",
            "FeedbackReview",
            "FeedbackResponse",
            "FeedbackListResponse",
            "FeedbackStatsResponse",
            "RecurrencePattern",
            "RecurrencePatternListResponse",
            "pattern_fingerprint",
        ),
    ),
]

#: 这几个业务层模块不得再直接 import 被搬走的那层模型模块。
_GUARDED = {
    "preprocessor": ["src/analyzer"],
    "report": ["src/api"],
    "feedback": ["src/api"],
}


def _module_names(node: ast.AST) -> list[str]:
    """import 节点声明的模块名（`from a.b import c` 与 `import a.b` 两种写法）。"""
    if isinstance(node, ast.ImportFrom):
        return [node.module] if node.module else []
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    return []


def _imports_module(path: Path, module: str) -> bool:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return any(module in _module_names(node) for node in ast.walk(tree))


@pytest.mark.parametrize(("origin_pkg", "sub", "core_mod", "names"), _RELOCATED)
def test_models_are_the_same_objects_in_core(
    origin_pkg: str, sub: str, core_mod: str, names: tuple[str, ...]
) -> None:
    """原层模块里的名字必须就是 core 的那个对象（re-export，非第二份定义）。"""
    import importlib

    origin = importlib.import_module(f"{origin_pkg}.{sub}")
    core = importlib.import_module(core_mod)
    for name in names:
        assert getattr(origin, name) is getattr(core, name), name


@pytest.mark.parametrize(("layer_origin", "guards"), _GUARDED.items())
def test_guarded_layers_do_not_import_moved_model_modules(
    layer_origin: str, guards: list[str]
) -> None:
    """业务层不得再 import 迁走前的模型模块——那正是被删掉的 Gate 6 债务。"""
    target = f"src.{layer_origin}.models"
    offenders = [
        f"{path.relative_to(ROOT)}"
        for guard in guards
        for path in (ROOT / guard).rglob("*.py")
        if _imports_module(path, target)
    ]
    assert offenders == []


def test_report_format_is_defined_in_core() -> None:
    """ReportFormat 常量/enum 也是共享契约：api 路由不再 import report.generator。"""
    import src.core.report_models as core_report
    import src.report.generator as gen

    assert gen.ReportFormat is core_report.ReportFormat
    assert "class ReportFormat" not in (ROOT / "src/report/generator.py").read_text(
        encoding="utf-8"
    )
