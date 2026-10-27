"""守护测试：静态路由不得被先注册的参数化路由吞掉。

起因（#17 取证）：`src/api/routes/feedback.py` 里 `GET /{feedback_id}` 写在
`GET /recurrences` **之前**，匹配按声明顺序首个命中即返回，于是
`GET /feedback/recurrences` 被当成 `feedback_id="recurrences"` 去查库返回 404——
这条 route 是复发检测在产线上的唯一出口，却因为没有任何测试而长期"看起来存在"。

本文件把这类错误一次性锁死：遍历 app 的全部路由，任何**后续**的纯静态路径都不得能被
**前面**某个参数化路径匹配到。新增路由时无需改本测试，冲突会自己浮出来。
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from starlette.routing import BaseRoute, Match

from src.api.server import create_app


def flatten_routes(routes: list[BaseRoute]) -> list[Any]:
    """按匹配顺序展开路由，兼容新版 FastAPI 的惰性 `include_router`。

    新版 `app.include_router()` 不再把子路由平铺进 `app.routes`，而是塞一个
    `_IncludedRouter` 占位（实测本 app：`len(app.routes) == 13`，其中 12 个是占位）。
    直接遍历会一条业务路由都看不到，守护测试会**静默空转**——这比没有测试更糟，
    所以下面用 `_MIN_ROUTES` 兜底断言。
    """
    flat: list[Any] = []
    for route in routes:
        candidates = getattr(route, "effective_candidates", None)
        if callable(candidates):
            flat.extend(flatten_routes(list(candidates())))
            continue
        # 展开后拿到的是 `_EffectiveRouteContext`（新版 FastAPI 的包装），不是 APIRoute；
        # 它照样暴露 path_format / methods / endpoint / matches，因此按能力而非类型筛选
        if getattr(route, "path_format", None) is not None:
            flat.append(route)
    return flat


_MIN_ROUTES = 30  # 实测本 app 展开后 47 条；骤降说明展开逻辑失效


def _param_pattern(route: Any) -> re.Pattern[str] | None:
    """参数化路由的匹配正则；纯静态路由返回 None。"""
    if "{" not in (route.path_format or ""):
        return None
    path_regex = getattr(route, "path_regex", None)
    return re.compile(path_regex.pattern) if path_regex is not None else None


def _same_method(earlier: Any, later: Any) -> bool:
    """两条路由是否至少共享一个 HTTP 方法（方法不相交就不构成遮蔽）。"""
    return bool(set(earlier.methods or set()) & set(later.methods or set()))


def _shadowed_by(later: Any, earlier: Any) -> bool:
    """`earlier` 是否会抢先吞掉 `later`：参数化正则整串匹配且方法有交集。

    抽成独立谓词是因为这里同时叠了"是否参数化""是否匹配""方法是否相交"
    三层判断，留在测试主体里会让遮蔽规则的判读成本高于规则本身。
    """
    pattern = _param_pattern(earlier)
    if pattern is None or not pattern.fullmatch(later.path_format):
        return False
    return _same_method(earlier, later)


def _first_shadowing_route(later: Any, earlier_routes: list[Any]) -> Any | None:
    """按注册顺序找第一条吞掉 `later` 的路由；没有则返回 None。

    按声明顺序取第一条是有意义的：匹配是首个命中即返回，只报元凶，
    不像"全量两两比对"那样给同一条路径刷出一堆噪声（原实现也是 break 的语义）。
    """
    for earlier in earlier_routes:
        if _shadowed_by(later, earlier):
            return earlier
    return None


def _collect_shadowings(routes: list[Any]) -> list[str]:
    """遍历全部路由，收集"后续静态路由被先前参数化路由遮蔽"的描述。"""
    violations: list[str] = []
    for index, later in enumerate(routes):
        if _param_pattern(later) is not None:
            continue
        culprit = _first_shadowing_route(later, routes[:index])
        if culprit is not None:
            violations.append(f"{later.path_format} 被先注册的 {culprit.path_format} 吞掉")
    return violations


def test_no_static_route_is_shadowed_by_earlier_parameterized_route() -> None:
    """每条静态路径必须落在它自己的处理函数上，而不是被 `/{xxx}` 提前截走。"""
    app = create_app(valid_tokens={"t"})
    routes = flatten_routes(list(app.routes))
    assert len(routes) >= _MIN_ROUTES, (
        f"只展开了 {len(routes)} 条路由，守护测试可能在空转，先修 flatten_routes"
    )

    violations = _collect_shadowings(routes)

    assert not violations, "参数化路由遮蔽了后续静态路由：\n" + "\n".join(sorted(set(violations)))


@pytest.mark.parametrize("path", ["/feedback/recurrences", "/feedback/stats/summary"])
def test_feedback_static_routes_are_not_routed_to_get_feedback(path: str) -> None:
    """直接锁住 `/feedback/{feedback_id}` 不再吃掉这两条静态路径。

    断言的是"命中的 endpoint 是谁"，比状态码更贴近本类缺陷：被吞掉时 endpoint 会变成
    `get_feedback`，而修复前该请求在产线上是个干净的 404。
    """
    app = create_app(valid_tokens={"t"})
    scope: dict[str, Any] = {
        "type": "http",
        "method": "GET",
        "path": path,
        "root_path": "",
        "headers": [],
        "query_string": b"",
        "path_params": {},
    }

    for route in flatten_routes(list(app.routes)):
        match, _ = route.matches(scope)
        if match == Match.NONE:
            continue
        assert route.endpoint.__name__ != "get_feedback", (
            f"{path} 仍然被解析到 get_feedback（`/{{feedback_id}}` 通配在前）"
        )
        return

    pytest.fail(f"{path} 没有匹配到任何路由")
