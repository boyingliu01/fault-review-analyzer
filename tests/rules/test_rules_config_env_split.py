"""`RULES_CUSTOM_PATH` 的拆项口径在配置层，配置层也不得再反向依赖规则层。

`ConfigManager` 过去在 `_parse_custom_path_env` 里延迟导入
`src.rules.engine._parse_custom_paths`——那是一条 config → rules 的回边，
与 rules → config 构成 Gate 6 的循环依赖。拆项规则本就属于配置层自己
（拆环境变量是配置模块的活），搬回 `src.config` 后这条边消失。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from src.config.manager import _split_custom_paths

ROOT = Path(__file__).resolve().parents[2]

#: 拆项口径的边界样本与期望（逗号 / 分号 / 混合 / 空项）。
_SPLIT_CASES: list[tuple[str, list[str]]] = [
    ("./a/rules/, ./b/rules/", ["./a/rules/", "./b/rules/"]),
    ("./a;./b;", ["./a", "./b"]),
    ("./data/rules/custom/", ["./data/rules/custom/"]),
    (" , ; ", []),
]
#: 搬走前那个辅助函数——规则层与配置层都不得再定义它（口径只留一份）。
_MOVED_HELPER = "_parse_custom_paths"
#: 这次被断掉的那半循环依赖：config 层不得再 import 规则层。
_FORBIDDEN_EDGE = ("config", "rules")
#: 被钉住的源文件（断边的那两个）。
_CONFIG_MANAGER = ROOT / "src" / "config" / "manager.py"
_RULES_ENGINE = ROOT / "src" / "rules" / "engine.py"
#: import 语句在 AST 里可能出现的两种节点（`from x import y` / `import x`）。
_IMPORT_NODES = (ast.ImportFrom, ast.Import)


def _module_names(node: ast.AST) -> list[str]:
    """import 节点声明的模块名（`from a.b import c`、`import a.b` 两种写法）。"""
    if isinstance(node, ast.ImportFrom):
        return [node.module] if node.module else []
    return [name.name for name in getattr(node, "names", [])]


def _import_nodes(path: Path) -> list[ast.AST]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [node for node in ast.walk(tree) if isinstance(node, _IMPORT_NODES)]


def _offending_nodes(layer: str, target: str) -> list[tuple[Path, ast.AST]]:
    """`src/<layer>/**.py` 里指向 `src.<target>` 的 import 节点及所在文件。"""
    prefix = ["src", target]
    hits = []
    for path in (ROOT / "src" / layer).rglob("*.py"):
        hits.extend(
            (path, node)
            for node in _import_nodes(path)
            if any(name.split(".")[:2] == prefix for name in _module_names(node))
        )
    return hits


def _defined_functions(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}


@pytest.mark.parametrize(("raw", "expected"), _SPLIT_CASES)
def test_env_split_handles_commas_semicolons_and_trailing_slash(
    raw: str, expected: list[str]
) -> None:
    assert _split_custom_paths(raw) == expected


def test_config_layer_does_not_import_rules_layer() -> None:
    """config → rules 的依赖边不得复活（Gate 6 循环依赖的其中一半）。"""
    layer, target = _FORBIDDEN_EDGE
    assert [f"{path}:{node.lineno}" for path, node in _offending_nodes(layer, target)] == []


def test_moved_helper_is_not_duplicated_in_rules_layer() -> None:
    """搬走的口径不应再留副本（两处实现会漂移）。"""
    assert _MOVED_HELPER not in _defined_functions(_RULES_ENGINE)
    assert _MOVED_HELPER not in _defined_functions(_CONFIG_MANAGER)
