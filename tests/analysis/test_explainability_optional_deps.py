"""#44 AC3/AC4：可选绘图/归因依赖的**解耦**与**可用 extra 提示**。

病灶（实测）：`src/analysis/explainability.py` 原先把
`matplotlib.pyplot` + `plotly.express` + `plotly.graph_objects` 挤在**同一个 try**：

    try:
        import matplotlib.pyplot as plt
        import plotly.express as px
        import plotly.graph_objects as go
    except ImportError:
        plt = None; go = None; px = None
        logger.warning("Plotting libraries not installed. ...")

后果（现场复现）：`matplotlib` 当时**未声明**、`plotly` **已声明**。未声明的
matplotlib 一旦缺失，ImportError 就把三者一起置 None ⇒
**未声明的依赖拖死了已声明的能力**，且告警 "Plotting libraries not installed"
在本机是**假话**（`import plotly` 明明成功）。

本文件锁四件事：
  ① 三支 import 各自独立（源码结构锁 + 行为锁）；
  ② matplotlib 缺失时 plotly 仍可用（AC4 的核心断言）；
  ③ 每个降级告警**点名缺失的包与该装的 extra**（AC3：不接受静默 except）；
  ④ shap 缺失时给出 `[explain]` 的安装指令（AC3）。

行为锁用**子进程 + import hook 拦截**实现，而不是改本机环境：本机 matplotlib
恰好未装，若写"依赖本机缺件"的断言，装上 matplotlib 的机器上就会变成假绿。
"""

from __future__ import annotations

import ast
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
MODULE = REPO_ROOT / "src" / "analysis" / "explainability.py"

# 在子进程里：把指定模块的 import 强制变成 ImportError，然后导入目标模块，
# 打印四个可用性标志与全部 loguru 警告文本。
_PROBE = r"""
import sys, types, io, json

blocked = set(sys.argv[1].split(",")) if sys.argv[1] else set()

class _Blocker:
    def find_module(self, name, path=None):
        return self if name.split(".")[0] in blocked else None
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in blocked:
            raise ImportError(f"blocked for test: {name}")
        return None

sys.meta_path.insert(0, _Blocker())

records = []
from loguru import logger
logger.remove()
logger.add(lambda m: records.append(m), level="WARNING")

import src.analysis.explainability as ex

print("JSON" + json.dumps({
    "shap": ex.shap is not None,
    "plt": ex.plt is not None,
    "px": ex.px is not None,
    "go": ex.go is not None,
    "warnings": [r.record["message"] for r in records],
}))
"""


def _probe(blocked: list[str]) -> dict:
    import json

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


class TestOptionalImportDecoupling:
    """AC4：三支 import 解耦，缺 matplotlib 不得拖死 plotly。"""

    def test_source_has_three_independent_try_blocks(self) -> None:
        """源码结构锁：三个 try 各自只 import 一族，且各自有 except 分支。"""
        tree = ast.parse(MODULE.read_text(encoding="utf-8"))
        top_level_tries = [node for node in tree.body if isinstance(node, ast.Try)]
        assert len(top_level_tries) >= 4, (
            f"顶层 try 只有 {len(top_level_tries)} 个（预期 ≥4：shap / matplotlib / "
            "plotly.express / plotly.graph_objects 各一）。三包同 try 会让"
            "「未声明的 matplotlib 缺失」拖死「已声明的 plotly」（#44 病灶）"
        )
        # 每个 try 体内不得同时出现 matplotlib 与 plotly
        for node in top_level_tries:
            imported = {
                (alias.name or "").split(".")[0]
                for stmt in node.body
                if isinstance(stmt, (ast.Import, ast.ImportFrom))
                for alias in stmt.names
            }
            joined = " ".join(
                (stmt.module or "") if isinstance(stmt, ast.ImportFrom) else ""
                for stmt in node.body
                if isinstance(stmt, (ast.Import, ast.ImportFrom))
            )
            assert not ({"matplotlib"} <= imported and "plotly" in joined + " ".join(imported)), (
                "仍有 try 块把 matplotlib 与 plotly 绑在一起——#44 的耦合未拆开"
            )

    def test_missing_matplotlib_keeps_plotly_available(self) -> None:
        """**AC4 核心**：屏蔽 matplotlib 后，`px`/`go` 必须仍可用。

        这是修复前会失败的那条：同 try 下 matplotlib 一缺，plotly 一起变 None。
        （`_probe` 把可用性序列化成 bool，故断言用 `is True` 而不是 `is not None`。）
        """
        result = _probe(["matplotlib"])
        assert result["px"] is True, (
            "matplotlib 缺失时 plotly.express 也被置 None ⇒ 未声明的依赖拖死了已声明的"
            f"能力（#44 病灶未修）。实测结果：{result}"
        )
        assert result["go"] is True, (
            f"matplotlib 缺失时 plotly.graph_objects 也被置 None（#44 病灶未修）：{result}"
        )

    def test_missing_plotly_does_not_disable_shap(self) -> None:
        """反向解耦：屏蔽 plotly 不得影响 shap 的可用性判定。"""
        result = _probe(["plotly"])
        assert not result["px"] and not result["go"], (
            f"屏蔽 plotly 后 px/go 仍可用 ⇒ 拦截没生效，本测试无意义：{result}"
        )
        base = _probe([])["shap"]
        assert result["shap"] == base, (
            f"屏蔽 plotly 改变了 shap 可用性（{base} -> {result['shap']}）⇒ 仍有耦合"
        )

    def test_missing_matplotlib_does_not_disable_shap(self) -> None:
        """跨族解耦：屏蔽 matplotlib 不得改变 shap 的可用性。"""
        base = _probe([])["shap"]
        blocked = _probe(["matplotlib"])["shap"]
        assert base == blocked, (
            f"屏蔽 matplotlib 改变了 shap 可用性（{base} -> {blocked}）⇒ 仍有耦合"
        )


class TestDegradationMessages:
    """AC3：降级点必须**点名缺失的包与该装的 extra**，不接受静默 except。"""

    def test_matplotlib_missing_names_the_explain_extra(self) -> None:
        result = _probe(["matplotlib"])
        joined = "\n".join(result["warnings"])
        assert "matplotlib" in joined, f"matplotlib 缺失却没有点名它（告警：{result['warnings']}）"
        assert "explain" in joined, (
            f"matplotlib 降级告警没给出 extra 名 `explain`（告警：{result['warnings']}）——"
            "AC3 要求提示可直接执行的安装动作，而不是一句「绘图库没装」"
        )

    def test_shap_missing_names_the_explain_extra(self) -> None:
        result = _probe(["shap"])
        joined = "\n".join(result["warnings"])
        assert "shap" in joined.lower(), f"shap 缺失却没有点名它（告警：{result['warnings']}）"
        assert "explain" in joined, (
            f"shap 降级告警没给出 extra 名 `explain`（告警：{result['warnings']}）"
        )

    def test_no_generic_plotting_libraries_message(self) -> None:
        """文本锁：那句**假话**告警不得回归。

        "Plotting libraries not installed" 在本机是假的——`import plotly` 成功，
        只有 matplotlib 真缺。该聚合文案正是把三种不同缺件混成一句的产物。
        """
        source = MODULE.read_text(encoding="utf-8")
        code = "\n".join(line for line in source.splitlines() if not line.lstrip().startswith("#"))
        assert not re.search(r"Plotting libraries not installed", code), (
            "聚合式告警「Plotting libraries not installed」回来了——"
            "它无法区分缺的是 matplotlib 还是 plotly，且在只缺 matplotlib 时是假话"
        )

    def test_each_warning_mentions_an_extra_or_core_install(self) -> None:
        """每条降级告警都必须给出可执行动作（extra 名或 pip 命令）。"""
        source = MODULE.read_text(encoding="utf-8")
        tree = ast.parse(source)
        warnings: list[str] = []
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "warning"
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                warnings.append(node.args[0].value)
        assert warnings, "explainability.py 里找不到任何 logger.warning"
        for text in warnings:
            assert "pip install" in text or "[" in text, (
                f"降级告警缺少可执行指引（extra 名或 pip 命令）：{text!r}"
            )


class TestDeclaredExtrasMatchImports:
    """AC2：新增 extra 必须与 pyproject 声明面一致，且 mypy 豁免表不长于开工时。"""

    def test_explain_and_rules_watch_extras_declared(self) -> None:
        # ⚠️ `tomllib` 是 3.11+ 标准库，本仓最低支持 3.10：直接 `import tomllib` 会让本用例
        # 在 3.10 上以 `ModuleNotFoundError` **失败**（不是 skip）。必须走 `importorskip`。
        tomllib = pytest.importorskip(
            "tomllib", reason="tomllib 为 3.11+ 标准库，3.10 上跳过读 pyproject 的判据"
        )

        with (REPO_ROOT / "pyproject.toml").open("rb") as fh:
            data = tomllib.load(fh)
        extras = data["project"]["optional-dependencies"]
        assert "explain" in extras, "缺少 `explain` extra（shap + matplotlib，issue #44 路线 1）"
        assert "rules-watch" in extras, "缺少 `rules-watch` extra（watchdog，issue #44 路线 1）"
        explain = " ".join(extras["explain"]).lower()
        assert "shap" in explain and "matplotlib" in explain, (
            f"`explain` extra 未同时含 shap 与 matplotlib：{extras['explain']}"
        )
        assert "watchdog" in " ".join(extras["rules-watch"]).lower(), (
            f"`rules-watch` extra 未含 watchdog：{extras['rules-watch']}"
        )

    def test_mypy_ignore_missing_imports_list_did_not_grow(self) -> None:
        """AC2：`ignore_missing_imports` 的 module 列表**不长于**开工时（13 条）。

        开工时实测 13 条。走路线 1（声明 extra）时这三条**必须保留**——它们是
        "该包可以不存在"的可选语义，不是"我们不想装它"。本条只防"顺手又加一条
        把新的幽灵依赖塞进豁免表"。
        """
        tomllib = pytest.importorskip(
            "tomllib", reason="tomllib 为 3.11+ 标准库，3.10 上跳过读 pyproject 的判据"
        )

        with (REPO_ROOT / "pyproject.toml").open("rb") as fh:
            data = tomllib.load(fh)
        overrides = data["tool"]["mypy"]["overrides"]
        targets = [
            o for o in overrides if o.get("ignore_missing_imports") is True and "module" in o
        ]
        modules = [m for o in targets for m in o["module"]]
        assert len(modules) <= 13, (
            f"ignore_missing_imports 的 module 从开工时的 13 条涨到 {len(modules)}：{modules}；"
            "新增条目等于把另一条未声明依赖推出 type 门禁——请改为补 pyproject 声明"
        )
        for required in ("shap", "matplotlib", "watchdog.*"):
            assert required in modules, (
                f"豁免表里 {required!r} 被删了。走路线 1（可选 extra）时它必须保留："
                "该包**可以不存在**，删掉会让没装 extra 的环境 mypy 直接报错"
            )

    def test_watchdog_import_site_is_declared_but_message_is_terse(self) -> None:
        """watchdog 的降级点必须**点名 extra**；缺口存在即**红**（原版只 warn 不 assert）。

        历史：`src/rules/engine_enhanced.py` 的 watchdog import 原先**无 try**，
        缺件时抛裸 `ModuleNotFoundError`。G5 时该文件不在其写面内，故此处只做
        **只读登记**——但原实现写成"没有 extra 字样就 `warnings.warn`"而**不 assert**，
        于是缺口一修，警告消失、测试恒绿、缺口也不再被登记：正是本批在删的那类
        "只报不红"的门禁（verifier 的 D4 同族）。

        现改为**双向判据**：源码里必须能看到 extra 名，否则红。
        行为层（缺 watchdog 时抛的是不是带 extra 的 `ImportError`）由 G6 的独立锁面
        `tests/analysis/test_watchdog_extra_hint.py::TestWatchdogMissingGivesActionableError`
        用子进程 + import hook 实测覆盖——本机恰好装着 watchdog，
        只做文本锁、不测行为，会在"卸掉 watchdog"的机器上变成假绿。
        """
        source = (REPO_ROOT / "src" / "rules" / "engine_enhanced.py").read_text(encoding="utf-8")
        assert "watchdog" in source, "engine_enhanced.py 里的 watchdog import 消失了，请复核"
        assert "rules-watch" in source, (
            "`src/rules/engine_enhanced.py` 的 watchdog 降级点没有点名 `rules-watch` extra "
            "（#44 AC3 未达成）：缺件时调用方只看到裸 `ModuleNotFoundError`，"
            "无从知道该装哪个 extra。应走 `src.utils.optional_deps.import_optional`。"
        )
        assert "import_optional" in source, (
            "该处未复用 `src.utils.optional_deps.import_optional` —— 本仓对"
            "「缺件时给出可执行安装指令」的既有唯一实现；就地手写消息拼接等于新造第二份事实源"
        )
