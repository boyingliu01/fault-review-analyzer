"""路由装饰器必须落在路由处理器上，而不是被遗留到相邻的私有 helper 上。

**为什么需要这条测试**：重构时用文本替换拆分一个函数，如果替换锚点**没有包含
它上方的 `@router.get(...)` / `@router.post(...)`**，装饰器就会留在"被新插入到它
前面的那个函数"上。后果是对应 URL 指向了 helper（FastAPI 会把路径参数当成缺失的
查询参数），所有请求一律变成 **422**，而 helper 本身的单测照样绿。

这个坑在本仓库**已经踩中过两次**：
- `src/api/routes/clusters.py` 的 `GET /clusters/{cluster_id}`
- `src/api/routes/analyze.py` 的 `GET /tasks/{task_id}/result`

两次都是被"具体状态码必须是 404"的测试抓住的。这里再加一层**结构性**守护：
装饰器挂到的函数名不允许以下划线开头（路由处理器一律是公开函数）。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROUTES_DIR = Path(__file__).resolve().parent.parent.parent / "src" / "api" / "routes"


def _is_router_call(node: ast.expr) -> bool:
    """该装饰器表达式是否是 `router.<method>(...)`。"""
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    return (
        isinstance(func, ast.Attribute)
        and isinstance(func.value, ast.Name)
        and (func.value.id == "router")
    )


def _routed_functions(tree: ast.Module) -> list[tuple[str, int, str]]:
    """返回 (装饰器文本, 行号, 被装饰函数名)。"""
    found: list[tuple[str, int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        for dec in node.decorator_list:
            if _is_router_call(dec):
                assert isinstance(dec, ast.Call)  # 供类型检查收窄
                found.append((f"router.{dec.func.attr}", node.lineno, node.name))  # type: ignore[attr-defined]
    return found


@pytest.mark.parametrize(
    "route_file",
    sorted(p for p in ROUTES_DIR.glob("*.py") if p.name != "__init__.py"),
    ids=lambda p: p.name,
)
def test_router_decorator_is_not_left_on_a_private_helper(route_file: Path) -> None:
    """每个 router 装饰器都必须挂在一个公开的路由处理器上。"""
    tree = ast.parse(route_file.read_text(encoding="utf-8"))
    offenders = [
        (kind, lineno, name)
        for kind, lineno, name in _routed_functions(tree)
        if name.startswith("_")
    ]
    assert not offenders, (
        f"{route_file.name}: 路由装饰器挂到了私有函数上 {offenders} —— "
        "多半是拆分函数时替换锚点没包含装饰器。该 URL 会一律返回 422。"
    )


@pytest.mark.parametrize(
    "route_file",
    sorted(p for p in ROUTES_DIR.glob("*.py") if p.name != "__init__.py"),
    ids=lambda p: p.name,
)
def test_every_route_has_at_least_one_handler(route_file: Path) -> None:
    """有 router 装饰器的文件必须至少挂上一个公开处理器（防止整段被误删）。"""
    tree = ast.parse(route_file.read_text(encoding="utf-8"))
    handlers = [name for _, _, name in _routed_functions(tree) if not name.startswith("_")]
    assert handlers, f"{route_file.name}: 找不到任何 router 装饰的处理器"
