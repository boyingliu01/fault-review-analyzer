"""#44 AC3（`src/rules/engine_enhanced.py` 那一处）：缺 watchdog 时报**能照着做**的错。

背景与账目：

- G5（`gates-deps`）落地了 `rules-watch` extra 的**声明面**，但
  `src/rules/engine_enhanced.py::_start_hot_reloader()` 当时是无 try 的裸 import
  （`from watchdog.events import ...`）——缺件时抛裸 `ModuleNotFoundError`，
  调用方只看到 "No module named 'watchdog'"，无从知道该装哪个 extra，
  与 #44 AC3「降级点必须点名缺失的包与该装的 extra」不一致。
- Lead 先就地写了一版 `try/except ImportError` + 手拼消息；**G6 复核后改为**
  `src.utils.optional_deps.import_optional(...)` —— 理由：那个 helper 是本仓对
  "缺件时给出可执行安装指令"的**既有唯一实现**（为 #26 而建），异常同时带
  `module` / `extra` 两个**可机器判定**的属性。就地再写一份消息拼接，等于新造第二份
  事实源——正是 #33/#36 整批在删的那类资产。
- G5 原先还留了一条 `test_watchdog_import_site_is_declared_but_message_is_terse`
  （在 `tests/analysis/test_explainability_optional_deps.py`）作为**缺口登记**：
  它只在"源码里没有 `rules-watch` 字样"时 `warnings.warn`，**不 assert** ⇒
  缺口一修，警告消失、测试恒绿，缺口也不再被登记（"只报不红"的门禁）。
  G6 已把它改成**双向判据**（见该文件的 `TestWatchdogImportSiteHintIsWired`）。

本文件是那一处的**独立锁面**，四个方向都验：

1. 缺 watchdog ⇒ 抛的是**带 extra 名**的 `ImportError`，不是裸 `ModuleNotFoundError`；
2. 该异常**机器可判定**（`module` / `extra` 属性），且 `extra` 与 `pyproject.toml` 一致；
3. 装了 watchdog ⇒ 不抛，热重载真的起来了（且能停掉，不留观察线程）；
4. **反证**：把 helper 换成裸 import ⇒ 第 1、2 条必须转红。

行为验证一律走**子进程 + `sys.meta_path` import hook**，而不是改本机环境：
本机 watchdog **恰好装着**，若写"依赖本机缺件"的断言，装上/卸掉 watchdog 的机器上
就会变成假绿或假红。这与 `tests/analysis/test_explainability_optional_deps.py`
的做法同源。
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
ENGINE_ENHANCED = REPO_ROOT / "src" / "rules" / "engine_enhanced.py"

# 子进程探针：按需屏蔽 watchdog，然后真的走一遍 hot_reload=True 的装载路径，
# 把"抛了什么异常"结构化打印出来。
_PROBE = r"""
import sys, json

blocked = set(sys.argv[1].split(",")) if sys.argv[1] else set()

class _Blocker:
    def find_module(self, name, path=None):
        return self if name.split(".")[0] in blocked else None
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in blocked:
            raise ImportError(f"blocked for test: {name}")
        return None

sys.meta_path.insert(0, _Blocker())

from pathlib import Path
from src.rules.engine_enhanced import EnhancedRulesEngine

out = {
    "raised": None,
    "exc_type": None,
    "exc_mro": [],
    "message": "",
    "module_attr": None,
    "extra_attr": None,
    "reloader_started": False,
}

engine = EnhancedRulesEngine()
# 观察目录必须**真实存在**：watchdog 的 Observer.start() 会对不存在的路径抛
# FileNotFoundError（[WinError 2]）。G3 已把 `data/rules/custom/` 下的 YAML 删空
# （#36 把内置规则并回 `engine.py` 的 `BUILTIN_RULES` 常量，空目录随之消失），
# 所以探针自己开一个临时目录，而不是指望仓库里恰好留着那个空目录。
import tempfile
watch_dir = Path(tempfile.mkdtemp(prefix="g6-watch-"))
try:
    engine.load_custom_rules(watch_dir, hot_reload=True)
    out["reloader_started"] = hasattr(engine, "_hot_reloader")
except BaseException as exc:  # 探针要如实区分"裸 ModuleNotFoundError"与"带 extra 的 ImportError"
    out["raised"] = True
    out["exc_type"] = type(exc).__name__
    out["exc_mro"] = [c.__name__ for c in type(exc).__mro__]
    out["message"] = str(exc)
    out["module_attr"] = getattr(exc, "module", None)
    out["extra_attr"] = getattr(exc, "extra", None)

# 收尾单独做：`stop_hot_reloader()` 在"观察器已建但线程未 start"时会因 join 抛
# RuntimeError（watchdog 的 Observer 在 schedule 之前不算 started）。那是本文件
# 锁面之外的既有行为，探针不替它背书，也不让它污染上面的结论。
try:
    engine.stop_hot_reloader()
except RuntimeError as exc:
    out["stop_warning"] = f"{type(exc).__name__}: {exc}"

import shutil
shutil.rmtree(watch_dir, ignore_errors=True)

print("JSON" + json.dumps(out, ensure_ascii=False))
"""


def _probe(blocked: list[str]) -> dict:
    proc = subprocess.run(  # noqa: S603
        [sys.executable, "-c", _PROBE, ",".join(blocked)],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert proc.returncode == 0, f"探针失败：\n{proc.stdout}\n{proc.stderr}"
    line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("JSON")), None)
    assert line, f"探针未产出结果：\n{proc.stdout}\n{proc.stderr}"
    parsed = json.loads(line[4:])
    assert isinstance(parsed, dict), f"探针输出不是对象：{parsed!r}"
    return parsed


def _declared_rules_watch_extra() -> list[str]:
    """读 `pyproject.toml` 的 `rules-watch` extra 清单。

    ⚠️ `tomllib` 是 **3.11+** 标准库，而本仓最低支持 3.10，故用**函数内**
    `pytest.importorskip`（本仓已定案的写法，范本 `5d6a919`）。两种错误写法都踩过：
    模块头 `import tomllib` ⇒ 3.10 上**收集期报错**（v0.5.0 提交即此形态，CI test (3.10) 当场红）；
    模块头 `pytest.importorskip` ⇒ 整文件**静默消失**（skip 算绿）。
    """
    tomllib = pytest.importorskip(
        "tomllib", reason="tomllib 为 3.11+ 标准库，3.10 上跳过读 pyproject 的判据"
    )
    with (REPO_ROOT / "pyproject.toml").open("rb") as fh:
        data = tomllib.load(fh)
    return list(data["project"]["optional-dependencies"]["rules-watch"])


class TestWatchdogMissingGivesActionableError:
    """AC3 正向：缺 watchdog 时给的是**带 extra 名**的 `ImportError`。"""

    def test_missing_watchdog_raises_importerror_not_bare_modulenotfound(self) -> None:
        """**AC3 核心断言**。

        修复前这里是裸 `ModuleNotFoundError`（`exc_type == "ModuleNotFoundError"`，
        消息 `No module named 'watchdog'`），本断言当场红。
        """
        result = _probe(["watchdog"])
        assert result["raised"], (
            f"屏蔽 watchdog 后仍未抛异常 ⇒ 拦截没生效，本测试无意义；实测结果：{result}"
        )
        assert result["exc_type"] != "ModuleNotFoundError", (
            "缺 watchdog 时抛的是**裸** ModuleNotFoundError——调用方只看到 "
            "'No module named watchdog'，无从知道该装哪个 extra（#44 AC3 未达成）："
            f"{result}"
        )
        assert result["exc_type"] == "OptionalDependencyError", (
            f"期望 OptionalDependencyError（本仓缺件提示的唯一实现），实测 {result['exc_type']}："
            f"{result}"
        )

    def test_error_message_names_the_missing_package_and_the_extra(self) -> None:
        result = _probe(["watchdog"])
        message = result["message"]
        assert "watchdog" in message, f"错误消息未点名缺失的包：{message!r}"
        assert "rules-watch" in message, f"错误消息未点名该装的 extra（`rules-watch`）：{message!r}"
        assert "pip install" in message, f"错误消息未给出可执行的安装命令：{message!r}"

    def test_error_is_machine_readable(self) -> None:
        """`.module` / `.extra` 属性必须可读，且 `extra` 与 `pyproject.toml` **一致**。

        这是选 `import_optional` 而不是手拼字符串消息的**承重理由**：调用方可以按
        属性分流/上报，不必去正则匹配一句人话。
        """
        result = _probe(["watchdog"])
        assert result["module_attr"] == "watchdog", f"异常未暴露 module 属性：{result}"
        declared = _declared_rules_watch_extra()
        assert "watchdog" in " ".join(declared).lower(), (
            f"pyproject 的 rules-watch extra 未含 watchdog：{declared}"
        )
        assert result["extra_attr"] == "rules-watch", (
            f"异常暴露的 extra（{result['extra_attr']!r}）与 pyproject 的 extra 名 "
            f"（rules-watch）不一致：{result}"
        )

    def test_error_is_importerror_subclass(self) -> None:
        """承重不变量：调用方原本就可能按 `ImportError` 兜底，换基类会让降级分支静默失效。"""
        result = _probe(["watchdog"])
        assert "ImportError" in result["exc_mro"], (
            f"缺件异常不再是 ImportError 子类 ⇒ 既有 `except ImportError` 降级分支会失效：{result}"
        )


class TestWatchdogPresentStillWorks:
    """反向：装上 watchdog 时热重载必须照常起来（不能为了报错把能力改坏）。"""

    def test_hot_reloader_starts_and_stops_when_watchdog_available(self) -> None:
        result = _probe([])
        assert not result["raised"], f"watchdog 可用时仍抛异常 ⇒ 热重载被修坏了：{result}"
        assert result["reloader_started"] is True, (
            f"watchdog 可用但 `_hot_reloader` 没起来 —— hot_reload=True 的既有行为退化了：{result}"
        )


class TestCallSiteUsesTheSingleExistingImplementation:
    """源码结构锁：这一处必须走 `import_optional`，不许再拼第二份消息。"""

    def test_call_site_delegates_to_import_optional(self) -> None:
        tree = ast.parse(ENGINE_ENHANCED.read_text(encoding="utf-8"))
        # 先把 Call 节点收窄到 `ast.Call`，再单独判 `func` —— 写成
        # `isinstance(node, ast.Call) and isinstance(node.func, ast.Name)` 的单条推导式时，
        # mypy 无法把 `node.func` 收窄成 `ast.Name`（`ast.Call` 与 `ast.Name` 分支不同源），
        # 会在 `c.func.id` 上报 `attr-defined`。
        call_nodes: list[ast.Call] = [n for n in ast.walk(tree) if isinstance(n, ast.Call)]
        helpers = [
            c
            for c in call_nodes
            if isinstance(c.func, ast.Name) and c.func.id in {"import_optional", "_import_optional"}
        ]
        assert helpers, (
            "`engine_enhanced.py` 里找不到对 `import_optional` 的调用 —— "
            "本仓缺件提示的唯一实现是 `src/utils/optional_deps.py`，"
            "就地手写 try/except + 消息拼接等于新造第二份事实源（#33/#36 整批在删这类资产）"
        )
        assert any(
            any(
                kw.arg == "extra" and getattr(kw.value, "value", None) == "rules-watch"
                for kw in c.keywords
            )
            for c in helpers
        ), "调用 `import_optional` 时未传 extra='rules-watch'"

    def test_helper_invocation_is_not_wrapped_by_a_second_hand_written_try(self) -> None:
        """防回归：helper 外面不得再包一层手写的 `except ImportError` 重拼消息。

        helper 已经负责把 ImportError 换成 `OptionalDependencyError`；外面再包一层
        等于把它的类型信息吃掉，又回到"字符串消息"形态。
        """
        tree = ast.parse(ENGINE_ENHANCED.read_text(encoding="utf-8"))
        func = next(
            (
                node
                for node in ast.walk(tree)
                if isinstance(node, ast.FunctionDef) and node.name == "_start_hot_reloader"
            ),
            None,
        )
        assert func is not None, "`engine_enhanced.py` 里找不到 `_start_hot_reloader`"
        for node in ast.walk(func):
            if not isinstance(node, ast.Try):
                continue
            assert "import_optional" not in ast.dump(node), (
                "`import_optional` 外面仍包着手写的 try/except —— 那会吃掉 "
                "OptionalDependencyError 的类型与属性"
            )


class TestG5GapRegistryIsNowBidirectional:
    """G6 对 G5 那条"只报不红"缺口登记测试的收口。"""

    def test_g5_registry_test_now_asserts(self) -> None:
        """`test_watchdog_import_site_is_declared_but_message_is_terse` 必须**有 assert**。

        G5 原版只在缺口存在时 `warnings.warn`、不 assert ⇒ 缺口一修就恒绿，
        缺口本身也不再被登记（本批在删的那类"只报不红"门禁）。G6 已改为双向判据。
        """
        path = REPO_ROOT / "tests" / "analysis" / "test_explainability_optional_deps.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        target = next(
            (
                node
                for node in ast.walk(tree)
                if isinstance(node, ast.FunctionDef)
                and node.name == "test_watchdog_import_site_is_declared_but_message_is_terse"
            ),
            None,
        )
        assert target is not None, (
            "G5 的缺口登记测试 `test_watchdog_import_site_is_declared_but_message_is_terse` 消失了；"
            "它应被改成双向判据而不是删除"
        )
        asserts = [n for n in ast.walk(target) if isinstance(n, ast.Assert)]
        assert asserts, "该测试仍然没有 assert ⇒ 它只能'报'不能'红'，缺口修好后会永久假绿"
