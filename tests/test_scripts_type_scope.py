"""`mypy scripts/` 豁免面门禁（批次11 / M2 type job）。

CI 的 type job 把 `scripts/` 纳入硬门禁（不是告警——告警门禁等于没有门禁）。
纳入时发现 3 个文件有类型错误，处置分两类：

- `scripts/test_api_server.py`：它的"路由校验"既无断言又踩了新版 FastAPI 惰性
  `include_router` 的坑，属假检查，直接删掉那段（见该文件 docstring）。
- `scripts/analyze_faults.py` / `analyze_faults_v2.py`：早期一次性调研脚本，与
  `[tool.ruff] exclude` 里同一批文件，无人调用、无测试，为其补类型注解没有回报，
  故进 `[[tool.mypy.overrides]] ignore_errors`。

本测试锁住第二类的**边界**，因为这类清单天然会腐烂：

1. 豁免条目只准变短（`_MAX_EXEMPT_MODULES`）——新增一条就是把一个脚本推出门禁；
2. 只准豁免 `scripts/` 直属模块，禁止 `scripts.*` 之类的整域通配；
3. 每个豁免模块对应的文件必须仍然存在（删除脚本时必须同步删条目）；
4. 每个豁免文件必须同时被 `[tool.ruff] exclude` 豁免——pyproject 里那条"与 ruff
   同一批文件"的注释必须是真话，否则两处口径会各自漂移。

`tomllib` 是 3.11+ 标准库；本仓库最低支持 3.10，故在 3.10 上 skip。CI 矩阵含
3.11/3.12，任一版本变红即拦住。
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import pytest

if TYPE_CHECKING:
    from types import ModuleType

# 3.10 上整模块 skip（见模块 docstring）
tomllib: ModuleType = pytest.importorskip("tomllib", reason="tomllib 为 3.11+ 标准库")

REPO_ROOT: Final = Path(__file__).resolve().parents[1]
PYPROJECT: Final = REPO_ROOT / "pyproject.toml"

# 批次11 起点：2 个一次性调研脚本。清零后请把本常量改为 0（或删除整个 override 块）。
_MAX_EXEMPT_MODULES: Final = 2

# 豁免表所在 override 的识别特征：pyproject 里有多条 [[tool.mypy.overrides]]，
# 用「同时设了 ignore_errors 且模块名以 scripts. 开头」定位，避免按下标取（脆弱）。
_SCRIPTS_PREFIX: Final = "scripts."


def _load_pyproject() -> dict[str, Any]:
    with PYPROJECT.open("rb") as fh:
        data: dict[str, Any] = tomllib.load(fh)
    return data


def _scripts_ignore_errors_modules(pyproject: dict[str, Any]) -> list[str]:
    """所有「针对 scripts/ 且 ignore_errors=true」的 mypy module 条目。"""
    overrides: list[dict[str, Any]] = pyproject["tool"]["mypy"].get("overrides", [])
    modules: list[str] = []
    for override in overrides:
        if override.get("ignore_errors") is not True:
            continue
        for module in override.get("module", []):
            if str(module).startswith(_SCRIPTS_PREFIX):
                modules.append(str(module))
    return modules


def _ruff_exclude(pyproject: dict[str, Any]) -> set[str]:
    return {str(item) for item in pyproject["tool"]["ruff"].get("exclude", [])}


@pytest.fixture(scope="module")
def pyproject() -> dict[str, Any]:
    return _load_pyproject()


class TestScriptsTypeExemptionBoundary:
    """mypy scripts/ 豁免清单的边界条件。"""

    def test_exempt_modules_are_flat(self, pyproject: dict[str, Any]) -> None:
        """只准豁免 scripts/ 直属模块：禁止嵌套包，也禁止 `scripts.*` 式通配。

        通配单独判一列而不是靠"."判断：`scripts.*` 去掉前缀后是 `*`（不含点），
        早先只查嵌套时它**漏过了本测试**，只被"文件必须存在"那条以一句
        "指向不存在的 scripts/*.py" 的误导性报错顺带拦下（反证实测）。
        """
        modules = _scripts_ignore_errors_modules(pyproject)
        wildcards = sorted(name for name in modules if any(ch in name for ch in "*?["))
        assert not wildcards, (
            f"豁免面出现通配条目 {wildcards}；`scripts.*` 会把整个 scripts/ 退出 CI type job"
        )
        nested = sorted(name for name in modules if "." in name[len(_SCRIPTS_PREFIX) :])
        assert not nested, f"豁免面出现嵌套模块 {nested}；`scripts.*` 式整域豁免会让 type job 失效"

    def test_exempt_module_count_does_not_grow(self, pyproject: dict[str, Any]) -> None:
        modules = _scripts_ignore_errors_modules(pyproject)
        assert len(modules) <= _MAX_EXEMPT_MODULES, (
            f"mypy scripts/ 豁免条目从 {_MAX_EXEMPT_MODULES} 涨到 {len(modules)}：{sorted(modules)}。"
            "新增豁免等于把该脚本退出 CI type job；请补类型注解而不是加条目"
        )

    def test_exempt_files_still_exist(self, pyproject: dict[str, Any]) -> None:
        """脚本删掉后条目必须同步删——陈旧条目会让人误以为还有豁免面。"""
        for name in _scripts_ignore_errors_modules(pyproject):
            stem = name[len(_SCRIPTS_PREFIX) :]
            path = REPO_ROOT / "scripts" / f"{stem}.py"
            assert path.is_file(), f"mypy 豁免条目 {name} 指向不存在的 {path}"

    def test_exempt_files_are_also_ruff_excluded(self, pyproject: dict[str, Any]) -> None:
        """pyproject 注释声称"与 ruff exclude 同一批文件"，这条声明必须可验证。"""
        exclude = _ruff_exclude(pyproject)
        orphans = sorted(
            name
            for name in _scripts_ignore_errors_modules(pyproject)
            if f"scripts/{name[len(_SCRIPTS_PREFIX) :]}.py" not in exclude
        )
        assert not orphans, f"{orphans} 被 mypy 豁免但不在 [tool.ruff] exclude 中，两处口径已分叉"

    def test_scripts_temp_is_excluded_from_scan(self, pyproject: dict[str, Any]) -> None:
        """scripts/temp/ 是 gitignored 草稿区；不排除则本地 `mypy scripts/` 与 CI 结果不一致。"""
        exclude_pattern = str(pyproject["tool"]["mypy"].get("exclude", ""))
        assert "scripts/temp" in exclude_pattern, (
            f"[tool.mypy] exclude 少了 scripts/temp 规则（当前 {exclude_pattern!r}）；"
            "未跟踪草稿只存在本机，会让本地与 CI 的门禁口径不一致"
        )


class TestScriptsTypeScopeIsReal:
    """type job 扫描面必须真的覆盖到运维脚本，而不是被 exclude 掏空。"""

    def test_tracked_scripts_far_outnumber_exempted(self) -> None:
        """tracked 脚本数远大于豁免数，否则"纳入门禁"名不副实。"""
        listed = _tracked_scripts()
        modules = _scripts_ignore_errors_modules(_load_pyproject())
        assert len(listed) > 3 * len(modules), (
            f"scripts/ 下 tracked 文件仅 {len(listed)} 个，豁免 {len(modules)} 个，"
            "扫描面已接近被豁免掏空"
        )


def _tracked_scripts() -> list[str]:
    """git 视角的 tracked scripts/*.py（天然不含 gitignored 的 scripts/temp/）。"""
    result = subprocess.run(  # noqa: S603
        ["git", "ls-files", "scripts/*.py"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]
