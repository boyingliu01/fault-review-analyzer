"""`__version__` 必须与 `pyproject.toml` 一致（防双写漂移）。

## 为什么需要这条

2026-10-03 实测：`src/__init__.py` 硬编码 `"0.1.0"`，`pyproject.toml` 是 `"0.5.0"`，
而已安装的 dist 元数据是 `"0.4.0"` —— **同一件事三个读数互不相同**，且
`fault-analyzer --version`（读前者）对一个 v0.5.0 发行版报 0.1.0。
这正是本仓在 `fail_under` 上点名过的双写漂移形态。

现 `__version__` 运行时可从已安装元数据解析（唯一事实源 = `pyproject.toml`），
但**未安装时**会回落到 `src/__init__.py::_FALLBACK_VERSION` 常量。那个常量是新的
潜在漂移源，故本条把它钉在 `pyproject.toml` 上。

⚠️ `tomllib` 是 3.11+ 标准库而本仓最低支持 3.10，故按本仓定案写法用**函数内**
`importorskip`（范本 `5d6a919`）。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import src

REPO_ROOT = Path(__file__).resolve().parents[1]
PYPROJECT = REPO_ROOT / "pyproject.toml"


def _declared_version() -> str:
    """从 `pyproject.toml` 读 `[project].version` —— 版本的唯一事实源。"""
    tomllib_mod = pytest.importorskip(
        "tomllib", reason="tomllib 为 3.11+ 标准库，3.10 上跳过读 pyproject 的判据"
    )
    with PYPROJECT.open("rb") as fh:
        data = tomllib_mod.load(fh)
    declared: str = data["project"]["version"]
    return declared


class TestVersionHasOneSourceOfTruth:
    def test_fallback_constant_matches_pyproject(self) -> None:
        """回落常量必须与 `pyproject.toml` 同值，否则未安装场景下又报旧版本。"""
        declared = _declared_version()
        assert declared == src._FALLBACK_VERSION, (
            f"`src/__init__.py::_FALLBACK_VERSION` 是 {src._FALLBACK_VERSION!r}，"
            f"而 `pyproject.toml` 声明 {declared!r} —— "
            "两者是同一个版本的两份写法，必须同步（改版本时两处一起改）"
        )

    def test_resolved_version_matches_pyproject(self) -> None:
        """实际暴露的 `__version__` 也必须是那个版本。

        ⚠️ 本机若是**过期的 editable 安装**（实测 dist 元数据曾停在 0.4.0），
        这条会红 —— 那是真实信号（安装面与源码面不一致），届时重装即可：
        `pip install -e ".[dev]"`。不要为了让它变绿而放宽断言。
        """
        declared = _declared_version()
        assert src.__version__ == declared, (
            f"`src.__version__` 解析为 {src.__version__!r}，与 `pyproject.toml` 的 "
            f"{declared!r} 不一致。若因 editable 安装过期，请重装而非放宽本条"
        )

    def test_cli_version_flag_reports_the_declared_version(self) -> None:
        """`fault-analyzer --version` 必须**单独可用**且报声明版本。

        ⚠️ 本条锁的是**两个**缺陷（2026-10-03 实测，均有真 CLI 复现）：
        ① `--version` 曾在 `--help` 里被宣传，但单独调用一律
           **exit 2 / "Missing command"** —— 因为 `@app.callback()` 少了
           `invoke_without_command=True`。写成"带个子命令才测"的断言会漏掉它。
        ② 它报的是 `src/__init__.py` 里硬编码的 **0.1.0**，而 `pyproject.toml` 是 0.5.0。
        """
        from typer.testing import CliRunner

        from src.cli.main import app

        declared = _declared_version()
        result = CliRunner().invoke(app, ["--version"])
        assert result.exit_code == 0, (
            f"`--version` 单独调用必须 exit 0，实测 {result.exit_code}：{result.output!r}"
        )
        assert declared in result.output, (
            f"`--version` 输出里没有声明版本 {declared!r}：{result.output!r}"
        )
        # 反向：不许再报旧的那个硬编码值
        assert not re.search(r"\b0\.1\.0\b", result.output), (
            f"`--version` 仍在报旧的硬编码版本：{result.output!r}"
        )

    def test_no_args_prints_help_and_exits_zero(self) -> None:
        """无参调用打印帮助并 exit 0（加 `invoke_without_command` 后仍需保持）。"""
        from typer.testing import CliRunner

        from src.cli.main import app

        result = CliRunner().invoke(app, [])
        assert result.exit_code == 0, (
            f"无参调用应打印帮助并 exit 0，实测 {result.exit_code}：{result.output!r}"
        )
        assert "--version" in result.output, "无参帮助里应仍列出 `--version`"
