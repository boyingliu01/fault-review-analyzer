"""任务/单据模型住在 core 层，api 层只做 re-export。

2026-12-17：这些模型（TaskInfo / SqlScript / CommitInfo / CodeReview …）原本定义在
`src/api/models.py`，被 analyzer / preprocessor / analysis 三层消费，Gate 6 因此报了
8 条 `analysis → api` / `analyzer → api` / `preprocessor → api`。

模型是跨层共享的数据契约，不属于 api 层；搬进零依赖的 core 后指向 core 方向正确。
本文件钉住两件事，防止模型被搬回 api 层（那会让 8 条债务重新出现）：

1. 所有名字都从 `src.core.task_models` 导出，且与 `src.api.models` 是**同一对象**
   （re-export 而非第二份定义——两份定义会漂移）；
2. 业务层（analyzer / preprocessor / analysis）不得再 import `src.api.models`。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

#: 曾被 api 层"扣留"的全部模型名（原 `src/api/models.py` 的 `__all__`）。
_MODEL_NAMES = (
    "SqlScript",
    "CodeChange",
    "CommitInfo",
    "CodeReview",
    "DevelopmentInfo",
    "TimelineEvent",
    "ProductionInfo",
    "RequirementInfo",
    "DesignInfo",
    "TestingInfo",
    "TaskInfo",
    "FetchResult",
)
#: 业务层：不得再指向 api 层。
_CONSUMER_LAYERS = ("analyzer", "preprocessor", "analysis")
_API_MODELS = "src/api/models.py"
_CORE_TASK_MODELS = "src/core/task_models.py"


def _module_names(node: ast.AST) -> list[str]:
    """import 节点声明的模块名（`from a.b import c` 与 `import a.b` 两种写法）。"""
    if isinstance(node, ast.ImportFrom):
        return [node.module] if node.module else []
    return [alias.name for alias in getattr(node, "names", [])]


def _imports_api_models(path: Path) -> bool:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return any("src.api.models" in _module_names(node) for node in ast.walk(tree))


@pytest.mark.parametrize("name", _MODEL_NAMES)
def test_model_is_defined_in_core_not_in_api(name: str) -> None:
    """`src.api.models.<name>` 必须是 `src.core.task_models.<name>` 的 re-export。"""
    from src.api import models as api_models
    from src.core import task_models

    assert getattr(api_models, name) is getattr(task_models, name)
    assert getattr(task_models, name).__module__ == "src.core.task_models"


def test_core_declares_the_whole_model_set() -> None:
    """core 里声明的模型名集合 == 原 api 层那一套，不多不少。"""
    from src.core import task_models

    assert set(task_models.__all__) == set(_MODEL_NAMES)


@pytest.mark.parametrize("layer", _CONSUMER_LAYERS)
def test_consumer_layers_do_not_import_api_models(layer: str) -> None:
    """业务层不得再 import `src.api.models` —— 那 8 条 Gate 6 债务的来源。"""
    offenders = [
        f"{path.relative_to(ROOT)}"
        for path in (ROOT / "src" / layer).rglob("*.py")
        if _imports_api_models(path)
    ]
    assert offenders == []


def test_models_source_of_truth_is_core() -> None:
    """模型定义只写在 core；api 层的 models 文件必须薄到只剩 re-export。"""
    body = (ROOT / _API_MODELS).read_text(encoding="utf-8")
    assert "class " not in body  # 没有第二份类定义
    core_source = (ROOT / _CORE_TASK_MODELS).read_text(encoding="utf-8")
    assert "class " in core_source
