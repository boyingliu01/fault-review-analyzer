"""`__version__` 必须与 `pyproject.toml` 一致（防双写漂移）。

## 为什么需要这条

2026-10-03 实测：`src/__init__.py` 硬编码 `"0.1.0"`，`pyproject.toml` 是 `"0.5.0"`，
而已安装的 dist 元数据是 `"0.4.0"` —— **同一件事三个读数互不相同**，且
`fault-analyzer --version`（读前者）对一个 v0.5.0 发行版报 0.1.0。
这正是本仓在 `fail_under` 上点名过的双写漂移形态。

现 `__version__` 取值的**两条路径都不含第二个版本字面量**：
① 已安装元数据；② 就地解析 `pyproject.toml`。故漂移在结构上不可能发生。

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
    def test_no_second_version_literal_in_package_init(self) -> None:
        """`src/__init__.py` 里**不许**再出现任何形如 `x.y.z` 的版本字面量。

        这条替代了上一版的"回落常量 == pyproject"：Delphi feasibility 专家第 1 轮指出
        那个常量本身就是双写漂移的回归（改 `pyproject` 漏改常量 ⇒ 未安装环境下又报旧版本）。
        现改为解析 `pyproject.toml`，故**正确判据**是"该文件里没有第二个版本字面量"。
        """
        text = (REPO_ROOT / "src" / "__init__.py").read_text(encoding="utf-8")
        # 去掉 docstring（它解释缺陷时会引用 0.1.0/0.5.0 这类历史值）与注释
        code_lines = [ln for ln in text.splitlines() if not ln.lstrip().startswith("#")]
        code = "\n".join(code_lines)
        code = re.sub(r'"""[\s\S]*?"""', "", code)

        # ⚠️ 哨兵值 `0.0.0+unknown` 是**刻意**存在的（读不到任何来源时的显式未知），
        #    它不是一个可用版本，故从判据里排除；排除后若还有别的版本字面量才是漂移。
        code_without_sentinel = code.replace("0.0.0+unknown", "")

        literals = re.findall(r"[\"'](\d+\.\d+\.\d+[^\"']*)[\"']", code_without_sentinel)
        assert literals == [], (
            f"`src/__init__.py` 的**代码**里出现了版本字面量 {literals} —— "
            "版本只允许有 `pyproject.toml` 一个事实源；出现第二个就会漂移"
        )

    def test_resolved_version_matches_pyproject(self) -> None:
        """实际暴露的 `__version__` 必须是 `pyproject.toml` 那个版本。

        ⚠️ 本机若是**过期的 editable 安装**（实测 dist 元数据曾停在 0.4.0），
        这条会红 —— 那是真实信号（安装面与源码面不一致），届时重装即可：
        `pip install -e ".[dev]"`。不要为了让它变绿而放宽断言。

        ⚠️ CI **确实**在执行前装了包：`.github/actions/setup-env/action.yml:36` 是
        `pip install -e ".[dev]"`，故元数据在 CI 上一定可得 —— 本条不会因"CI 是纯源码树"
        而假红（这一点已实测核对，不是假设）。
        """
        declared = _declared_version()
        assert src.__version__ == declared, (
            f"`src.__version__` 解析为 {src.__version__!r}，与 `pyproject.toml` 的 "
            f"{declared!r} 不一致。若因 editable 安装过期，请重装而非放宽本条"
        )

    def test_never_falls_back_to_unknown(self) -> None:
        """正常环境（本仓或 CI）下绝不允许落到 `0.0.0+unknown` 哨兵值。"""
        assert src.__version__ != src._UNKNOWN_VERSION, (
            "`__version__` 落到了哨兵值 —— 说明元数据与 `pyproject.toml` 两条路都读不到，"
            "此时 CLI 报的版本不是事实"
        )

    def test_pyproject_parser_reads_the_declared_value(self) -> None:
        """兜底解析器本身要与 `tomllib` 的读数一致（否则回落路径会给出错版本）。"""
        declared = _declared_version()
        parsed = src._version_from_pyproject()
        assert parsed == declared, (
            f"`_version_from_pyproject()` 解析出 {parsed!r}，而 `tomllib` 读到的权威值是 "
            f"{declared!r} —— 兜底路径与唯一事实源脱节"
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
        """无参调用打印帮助并 exit 0（加 `invoke_without_command` 后仍需保持）。

        ⚠️ **不要断言输出文本里含 `--version`**：rich 会按终端宽度裁剪 Options 面板，
        极窄宽度下渲染成 `-…  …`，字面量根本不存在 —— 该断言测的是**渲染器**而不是本仓契约，
        且在本机绿、CI 红（CI 的 test (3.10) 实测就是这样挂的：
        `AssertionError: 无参帮助里应仍列出 --version`）。实测宽度 20 列即复现。

        故只断言真正的契约：**exit 0** 且输出里有 usage/命令面。
        """
        from typer.testing import CliRunner

        from src.cli.main import app

        result = CliRunner().invoke(app, [])
        assert result.exit_code == 0, (
            f"无参调用应打印帮助并 exit 0，实测 {result.exit_code}：{result.output!r}"
        )
        assert "Usage" in result.output or "usage" in result.output, (
            f"无参调用应打印用法说明：{result.output!r}"
        )
