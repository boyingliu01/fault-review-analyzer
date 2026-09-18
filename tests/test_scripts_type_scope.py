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
5. `scripts/` 的第三方 import 必须都在 pyproject 声明面内（见
   `TestScriptsDeclaredDependencies`）——"纳入 type job"只保证类型可检查，不保证
   依赖存在。

`tomllib` 是 3.11+ 标准库；本仓库最低支持 3.10，故在 3.10 上 skip。CI 矩阵含
3.11/3.12，任一版本变红即拦住。
"""

from __future__ import annotations

import ast
import importlib.metadata
import re
import subprocess
import sys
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


class TestScriptsDeclaredDependencies:
    """scripts/ 的第三方 import 必须落在 pyproject 声明面内（幽灵依赖门禁）。

    触发原因（实测）：`scripts/resolve_cos_images.py` 长期 `import requests`，而
    requests 既不在 `dependencies` 也不在任何 extras。本机因为别的包把它传递装上了
    所以跑得起来，CI 的 `.[dev]` 环境里它可能根本不存在，且 `mypy scripts/` 因缺
    stubs 直接判红——即"本地绿 / CI 红"与"脚本在新克隆里 ImportError"两个问题
    同源。已改用声明过的 httpx，本门禁防其复发。

    判据用 `importlib.metadata.packages_distributions()` 而不是手写 module→包名
    映射表：映射表要自己维护 `dotenv`→python-dotenv、`sklearn`→scikit-learn 这类
    别名，写一次就开始腐烂；当前解释器环境的元数据本身就是"这个模块是谁提供的"的
    唯一事实源。未安装的模块在映射里为空 → 同样判为未声明（它必然会在某台机器上
    ImportError），方向正确。

    扫描面只取 tracked 的 `scripts/*.py`：根目录散落的一次性脚本早已被
    `[tool.ruff]`/`[tool.mypy]` exclude 推出门禁面，纳入本测试只会得到无法处置的红。
    """

    def test_no_undeclared_third_party_import(self) -> None:
        declared = _declared_distribution_names()
        installed = importlib.metadata.packages_distributions()
        orphans = sorted(
            module
            for module in _third_party_imports(_tracked_scripts())
            if not (declared & {_normalize(name) for name in installed.get(module, [])})
        )
        assert not orphans, (
            f"scripts/ 导入了未在 pyproject 声明的依赖 {orphans}：本机可能因传递依赖"
            "跑得起来，但 CI/新克隆环境不保证；要么把包补进 dependencies，要么换用"
            "已声明的库（HTTP 客户端是 httpx）"
        )


def _normalize(name: str) -> str:
    """PEP 503 名字归一：大小写与 -/_ 等价（python-dotenv vs Python_dotenv）。"""
    return re.sub(r"[-_.]+", "-", name).lower()


def _declared_distribution_names() -> set[str]:
    """dependencies + 所有 optional-dependencies 组的包名集合（已剥版本说明符）。"""
    pyproject = _load_pyproject()
    project = pyproject["project"]
    specs: list[str] = list(project.get("dependencies", []))
    for group in project.get("optional-dependencies", {}).values():
        specs.extend(group)
    names: set[str] = set()
    for spec in specs:
        bare = re.split(r"[<>=!~;\[ ]", spec, maxsplit=1)[0]
        names.add(_normalize(bare))
    return names


def _third_party_imports(paths: list[str]) -> set[str]:
    """解析 tracked 脚本的顶层 import 名，剔除标准库与一等包。"""
    modules: set[str] = set()
    for rel in paths:
        tree = ast.parse((REPO_ROOT / rel).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [str(alias.name) for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and not node.level:
                names = [str(node.module or "")]
            modules.update(name.split(".")[0] for name in names if name)
    return {
        m for m in modules if m not in sys.stdlib_module_names and m not in _FIRST_PARTY_MODULES
    }


_FIRST_PARTY_MODULES: Final = frozenset({"src", "scripts", "__future__"})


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
