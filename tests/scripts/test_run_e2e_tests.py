"""`tests/e2e/run_e2e_tests.py` 的命令构造锁（Delphi R2 M1/M2 与 C2-1 的处置）。

要锁住的是两句曾经**只写在 CHANGELOG 里、代码却没有**的话：
- "`--ui` 分支改用 ignore 收窄即修好" —— 真相是 addopts 里的 `--ignore=tests/e2e/ui`
  在 pytest 中**累积且无法被命令行取消**，不收复 addopts 就永远收不到 UI 用例；
- "对 pytest exit 5 打印明确错误" —— exit 5 = 收集 0 条，是最危险的一种"绿"。

本文件放在 tests/scripts/ 而非 tests/e2e/：后者由 `tests/e2e/conftest.py` 自动打
`e2e` 标记，会被默认 `addopts = -m "not e2e"` 整目录排除，锁面就成了摆设。
"""

from __future__ import annotations

import argparse
import importlib.util
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence
    from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "tests" / "e2e" / "run_e2e_tests.py"


def _load_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("run_e2e_tests_under_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MODULE = _load_module()


def _args(**flags: bool) -> argparse.Namespace:
    defaults = dict.fromkeys(["cli", "pipeline", "ui", "headed", "html", "parallel"], False)
    defaults.update(flags)
    return argparse.Namespace(**defaults)


def _pair(cmd: list[str], flag: str) -> str | None:
    """返回 pytest 侧 `-m <value>` / `-o <value>` 的取值，未出现则 None。

    只从 `pytest` 之后开始找：命令前缀本身就是 `[python, "-m", "pytest"]`，
    从 0 开始会把解释器的 `-m pytest` 误当成 pytest 的 marker 表达式。
    """
    tail = cmd[cmd.index("pytest") + 1 :]
    for i, token in enumerate(tail):
        if token == flag and i + 1 < len(tail):
            return tail[i + 1]
    return None


def _collect_only_cmd(cmd: list[str]) -> list[str]:
    """把命令改成 `--collect-only -q` 形式（只为量收集数，不执行用例）。

    `-v` 必须剔掉：pytest 的 verbosity = (-v 次数) - (-q 次数)，留着它就是 0，
    `--collect-only` 会输出 `<Function ...>` 树而非一行一条 nodeid，判据就没法解析。
    """
    kept = [tok for tok in cmd if tok != "-v"]
    # 前 3 个 token 是 [python, "-m", "pytest"]；插在它们之后 = pytest 自己的参数位。
    return kept[:3] + ["--collect-only", "-q"] + kept[3:]


def _node_ids(stdout: str) -> list[str]:
    """从 `--collect-only -q` 输出里取出 nodeid 行（含 `::` 的那些）。"""
    return [line for line in stdout.splitlines() if "::" in line]


def _has_path_fragment(lines: list[str], fragment: str) -> bool:
    """是否有任一行（统一成 `/` 分隔后）含该路径片段。"""
    return any(fragment in line.replace("\\", "/") for line in lines)


class TestAddoptsReset:
    """M2：四支都必须自己就是命令的完整事实源。"""

    # @test #53
    def test_every_branch_resets_addopts(self):
        for flags in ({}, {"cli": True}, {"pipeline": True}, {"ui": True}):
            cmd = MODULE.build_cmd(_args(**flags))
            assert _pair(cmd, "-o") == "addopts=", f"{flags} 支未重置 addopts，会被仓库默认值污染"

    # @test #53
    def test_every_branch_selects_e2e_marker(self):
        # addopts 已被重置，所以 -m e2e 必须由本脚本自己给出，漏一支就收集 0 条。
        for flags in ({}, {"cli": True}, {"pipeline": True}, {"ui": True}):
            cmd = MODULE.build_cmd(_args(**flags))
            assert _pair(cmd, "-m") == "e2e", f"{flags} 支未显式传 -m e2e"

    # @test #53
    def test_ui_branch_narrows_by_ignore_not_by_positional(self):
        cmd = MODULE.build_cmd(_args(ui=True))
        assert cmd.count("tests/e2e/") == 1, "再追加一个位置参数会变成跑全集而非 UI 子集"
        ignores = [tok for tok in cmd if tok.startswith("--ignore=")]
        assert "--ignore=tests/e2e/cli/" in ignores
        assert "--ignore=tests/e2e/pipeline/" in ignores
        assert not any("ui" in tok for tok in ignores), "--ui 支把自己也 ignore 掉了"

    # @test #53
    def test_default_branch_skips_browser_ui(self):
        cmd = MODULE.build_cmd(_args())
        assert "--ignore=tests/e2e/ui/" in cmd, "默认一支不该在离线机器上拉起真实浏览器"


class TestPassThroughFlags:
    # @test #53
    def test_headed_html_parallel_appended(self):
        cmd = MODULE.build_cmd(_args(ui=True, headed=True, html=True, parallel=True))
        assert "--headed" in cmd
        assert "--self-contained-html" in cmd
        assert _pair(cmd, "-n") == "auto"


class TestZeroCollectionIsLoud:
    """M1/C2-1：exit 5（收集 0 条）必须打印可判假的错误，而不是静默返回。"""

    @staticmethod
    def _fake_run(returncode: int):
        """替身 `subprocess.run`：用命名函数而非 lambda，是为了让"吞掉哪些参数"显式可读
        （`lambda *a, **k` 两个形参都不读，ruff ARG005 会对 lambda 形参报警）。
        断言口径不受影响——`run_tests` 只读 `returncode`。
        """

        def _run(
            args: Sequence[str], *_rest: object, **_kwargs: object
        ) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(args, returncode)

        return _run

    # @test #53
    def test_exit_5_prints_diagnostic(self, capsys, monkeypatch):
        monkeypatch.setattr(MODULE.subprocess, "run", self._fake_run(5))
        rc = MODULE.run_tests(_args(ui=True))
        captured = capsys.readouterr()
        assert rc == 5
        assert "0" in captured.err and "exit 5" in captured.err
        assert "-m e2e" in captured.err, "报错没指向根因（标记/ignore 组合）就等于没报错"

    # @test #53
    def test_normal_exit_stays_quiet(self, capsys, monkeypatch):
        monkeypatch.setattr(MODULE.subprocess, "run", self._fake_run(0))
        assert MODULE.run_tests(_args()) == 0
        assert "exit 5" not in capsys.readouterr().err


class TestCollectCountIsReal:
    """判据本身也要可判假：真的用 pytest --collect-only 量一次 UI 支。

    这一条不跑任何 e2e 用例（`-m e2e` 只用于选出集合，--collect-only 不执行），
    所以离线、无 token 也能跑，正好证明"UI 支能收到 UI 用例"不依赖网络。
    """

    # @test #53
    def test_ui_branch_collects_ui_tests(self):
        cmd = _collect_only_cmd(MODULE.build_cmd(_args(ui=True)))
        result = subprocess.run(
            cmd,
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        collected = _node_ids(result.stdout)
        assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-2000:]
        assert collected, f"UI 支收集 0 条：{result.stdout[-2000:]}"
        assert _has_path_fragment(collected, "e2e/ui"), collected[:5]
        assert not _has_path_fragment(collected, "e2e/cli"), collected[:5]
