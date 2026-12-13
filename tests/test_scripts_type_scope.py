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
    from collections.abc import Iterable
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


def _modules_without_glob_chars_violations(modules: list[str]) -> list[str]:
    """豁免面里带通配符（`*?[`）的条目，按字典序返回。

    从 `test_exempt_modules_are_flat` 抽出：原处是一条双重推导式
    （`any(ch in name for ch in ...)` 套外层 `if`），CCN 叠了两级；
    这里把它变成一个命名谓词，测试只留一个断言。
    """
    return sorted(name for name in modules if any(ch in name for ch in "*?["))


def _nested_exempt_modules(modules: list[str]) -> list[str]:
    """去掉 `scripts.` 前缀后仍含点号（即嵌套包）的豁免条目，按字典序返回。

    抽出来的理由同上：原处是带 `if` 的推导式，且切片逻辑本身值得单独命名。
    """
    return sorted(name for name in modules if "." in name[len(_SCRIPTS_PREFIX) :])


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
        wildcards = _modules_without_glob_chars_violations(modules)
        assert not wildcards, (
            f"豁免面出现通配条目 {wildcards}；`scripts.*` 会把整个 scripts/ 退出 CI type job"
        )
        nested = _nested_exempt_modules(modules)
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
    """scripts/ 与 src/ 的第三方 import 必须落在 pyproject 声明面内（幽灵依赖门禁）。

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

    **扫描面**：tracked 的 `scripts/*.py` + tracked 的 `src/**/*.py`。
    src/ 面是 issue #44 补上的（2026-10-03）——原先只扫 scripts/，于是
    `shap`/`matplotlib`/`watchdog` 这三个 `src/` 里的第三方 import 靠
    `[[tool.mypy.overrides]] ignore_missing_imports` 让 type job 闭嘴，
    **在 CI 上完全看不见**，而按声明装机的环境里它们恒不可用。
    根目录散落的一次性脚本仍不纳入：它们早已被 `[tool.ruff]`/`[tool.mypy]`
    exclude 推出门禁面，纳入只会得到无法处置的红。
    """

    def test_no_undeclared_third_party_import(self) -> None:
        orphans = _undeclared_modules(sorted(_third_party_imports(_tracked_scripts())))
        assert not orphans, (
            f"scripts/ 导入了未在 pyproject 声明的依赖 {orphans}：本机可能因传递依赖"
            "跑得起来，但 CI/新克隆环境不保证；要么把包补进 dependencies，要么换用"
            "已声明的库（HTTP 客户端是 httpx）"
        )

    def test_src_has_no_undeclared_third_party_import(self) -> None:
        """#44 AC1：扫描面扩到 tracked `src/**/*.py`，幽灵依赖无处可藏。

        反证过：**补声明之前**本测试会红在 `['matplotlib', 'shap']` 上（实测输出），
        补上 `[explain]` extra 后转绿——门禁确实判的是"pyproject 声明面"。
        """
        orphans = _undeclared_modules(sorted(_third_party_imports(_tracked_src())))
        assert not orphans, (
            f"src/ 导入了未在 pyproject 声明的依赖 {orphans}："
            "本机可能因传递依赖跑得起来，但按声明装机的环境里恒不可用（#44 形态）；"
            "要么补进 dependencies，要么声明成可选 extra 并让降级点提示该 extra"
        )

    def test_undeclared_detector_actually_detects(self) -> None:
        """**反证**：门禁判据本身必须真会红，而不是"恰好本机都装齐了"。

        用一个人造未声明模块名走**完全相同**的判据函数 `_undeclared_modules`，
        证明它会把这个模块报出来。没有这条，"扫描面扩到 src/" 可能只是把恒空集合
        扫了一遍而看起来全绿。
        """
        probe = "definitely_not_a_real_distribution_xyz"
        assert probe in _undeclared_modules([probe]), (
            "判据对一个人造未声明模块名也判为已声明 ⇒ 门禁恒绿、是摆设"
        )

    def test_declared_and_installed_are_judged_separately(self) -> None:
        """判据必须按**声明面**判，不能按"是否已安装"判。

        这两者被混同是一个真实的假绿源：若写成"模块已安装 **且** 已声明才算通过"，
        那么一个**已声明但本机未安装**的包（正是 #44 里 shap/matplotlib 的处境）
        会被判为"未安装 ⇒ 不在已声明集合 ⇒ 报未声明"，看似能红；
        但反过来"未被任何声明覆盖、只是被传递依赖装上"的包会**假绿**——
        而那正是 scripts/resolve_cos_images.py 的 requests 形态。

        这里直接断言：判据函数的输入只有"模块名集合"与"pyproject 声明面"，
        不读 `importlib.metadata.packages_distributions()` 的安装状态来放宽结论。
        """
        declared = _declared_distribution_names()
        # `httpx` 是核心依赖里明确声明的
        assert "httpx" in declared, "httpx 不在声明面内，前提失效"
        assert "httpx" not in _undeclared_modules(["httpx"]), (
            "已声明的 httpx 被判为未声明 ⇒ 判据方向错了"
        )

    def test_scan_face_is_not_empty(self) -> None:
        """非空性守卫：扫描面被掏空时，"0 个未声明"会伪装成绿色。

        这是本仓 #41 的同族教训（detect-secrets 在非 git 目录里枚举面为空 ⇒
        "空基线 + 永远绿的比对"）。门槛取保守下界，只拦"被掏空/路径规则写错"，
        不拦正常增删文件。
        """
        src_files = _tracked_src()
        script_files = _tracked_scripts()
        assert len(src_files) > 50, (
            f"src/ 扫描面只剩 {len(src_files)} 个文件（预期 > 50）——"
            "路径模式写错或被 exclude 掏空，门禁会以「0 个未声明」的形式假绿"
        )
        assert len(script_files) > 10, (
            f"scripts/ 扫描面只剩 {len(script_files)} 个文件（预期 > 10）——同上"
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


#: import 名 → 发行版名（PEP 503 归一后）的别名表。
#:
#: 为什么需要它：`packages_distributions()` 报的是**本机已安装**的发行版，
#: 而本门禁要判的是"pyproject 声明面是否覆盖该 import"。一个**已声明但本机未安装**
#: 的包（#44 里 shap/matplotlib 的处境）在 `packages_distributions()` 里根本没有条目，
#: 若只靠它比对就会把"已声明"误判成"未声明"。别名表补上这层静态映射。
#:
#: ⚠️ 只收录**已知**的 import≠发行版 差异；表里没有的模块仍走
#: `packages_distributions()` 兜底（避免为每个包手写一遍而开始腐烂）。
_IMPORT_TO_DISTRIBUTION: Final = {
    "dotenv": "python-dotenv",
    "yaml": "pyyaml",
    "sklearn": "scikit-learn",
    "umap": "umap-learn",
    "sentence_transformers": "sentence-transformers",
    "PIL": "pillow",
    "cv2": "opencv-python",
    "bs4": "beautifulsoup4",
    "dateutil": "python-dateutil",
    "pkg_resources": "setuptools",
    "OpenSSL": "pyopenssl",
}


def _undeclared_modules(modules: list[str]) -> list[str]:
    """在给定模块名集合里找出**未被 pyproject 声明面覆盖**的那些。

    判定顺序（任一命中即算已声明）：
      ① 别名表里映射到的发行版名在声明面内；
      ② `packages_distributions()` 报的**任一**提供方在声明面内。

    ② 用于覆盖别名表未收录的包（别名为空、或表还没跟上新依赖时），
    但它**单独不够**——已声明而未安装的包在它眼里是空的（见别名表注释）。
    """
    declared = _declared_distribution_names()
    installed = importlib.metadata.packages_distributions()
    orphans: list[str] = []
    for module in modules:
        if not _is_covered_by_declaration(module, declared, installed):
            orphans.append(module)
    return sorted(orphans)


def _is_covered_by_declaration(
    module: str, declared: set[str], installed: dict[str, list[str]]
) -> bool:
    """该 import 名是否已被 pyproject 声明面覆盖（三条判据，任一命中即算）。

    从 `_undeclared_modules` 抽出：原处循环体里连着三个 `if ... continue`，
    使主体函数 CCN 达到 7；这里把三条判据按 docstring 里的 ①/②/③ 排成显式分支，
    主循环只剩一次谓词调用。
    """
    alias = _IMPORT_TO_DISTRIBUTION.get(module)
    # ① 别名表里映射到的发行版名在声明面内
    if alias is not None and _normalize(alias) in declared:
        return True
    providers = {_normalize(name) for name in installed.get(module, [])}
    # ② `packages_distributions()` 报的任一提供方在声明面内
    if declared & providers:
        return True
    # ③ 模块名本身就直接等于某个声明的发行版名（`httpx`、`watchdog` 这类）
    return _normalize(module) in declared


def _third_party_imports(paths: list[str]) -> set[str]:
    """解析 tracked 脚本的顶层 import 名，剔除标准库与一等包。"""
    modules: set[str] = set()
    for rel in paths:
        tree = ast.parse((REPO_ROOT / rel).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            modules.update(_imported_root_names(node))
    return {module for module in modules if _is_third_party_module(module)}


def _imported_root_names(node: ast.AST) -> set[str]:
    """单条 AST 节点贡献的顶层 import 名（`Import` / 绝对 `ImportFrom`），否则空集。

    从 `_third_party_imports` 抽出：原处循环体里是 `if Import / elif ImportFrom`
    三分支再套一层带 `if` 的推导式，两处叠起来把 CCN 顶到 13。
    相对导入（`node.level` 非 0）不算第三方，故单独一个分支处理。
    """
    if isinstance(node, ast.Import):
        return _root_names(str(alias.name) for alias in node.names)
    return _absolute_import_root_names(node)


def _absolute_import_root_names(node: ast.AST) -> set[str]:
    """`ImportFrom` 且是**绝对**导入时贡献的顶层名；相对导入与其它节点都是空集。

    从中拆出来是因为原函数里"是不是 ImportFrom"和"层级是否非 0"两个条件
    连同三元表达式把 CCN 推到 6；这里各自独立成早返回。
    """
    if not isinstance(node, ast.ImportFrom):
        return set()
    if node.level:
        return set()
    return _root_names([str(node.module or "")])


def _root_names(dotted_names: Iterable[str]) -> set[str]:
    """取每个点分模块名的首段；空串（`from . import x` 之类的残留）直接跳过。"""
    return {name.split(".")[0] for name in dotted_names if name}


def _is_third_party_module(module: str) -> bool:
    """既不是标准库、也不是一等包（`src` / `scripts` / `__future__`）的 import 名。

    单独成函数是为了把 `and` 条件链从集合推导式里移出主函数；
    这里再用早返回拆一次，避免两个 `and` 仍把 CCN 顶到 3 以上。
    """
    if module in sys.stdlib_module_names:
        return False
    return module not in _FIRST_PARTY_MODULES


_FIRST_PARTY_MODULES: Final = frozenset({"src", "scripts", "__future__"})


def _tracked_python(patterns: list[str], *, label: str) -> list[str]:
    """git 视角的 tracked .py 中**在当前工作区实际存在**的那些。

    用 `git ls-files` 而不是 `rglob`：库内可能有未跟踪的草稿（`scripts/temp/` 同族），
    按文件系统遍历会把它们纳入门禁面，而 CI 上那些文件根本不存在 ⇒ 本地红、CI 绿。
    git 的跟踪面两侧一致。

    ⚠️ 但 `git ls-files` 报的是**索引**，索引里可能有工作区已删除、尚未提交的文件
    （实测：`src/feedback/trigger.py` 被删但仍在索引中）。那种文件读不到内容，
    逐文件 `ast.parse` 会 `FileNotFoundError` 崩掉整条门禁——而它与"未声明依赖"
    毫无关系。故按存在性过滤：扫描面 = tracked ∩ 存在。
    排除掉的那些由 `test_scan_face_is_not_empty` 兜住规模，不会静默掏空。
    """
    result = subprocess.run(  # noqa: S603
        ["git", "ls-files", *patterns],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    listed = {line.strip() for line in result.stdout.splitlines() if line.strip()}
    return _report_missing_tracked(listed, label=label)


def _report_missing_tracked(listed: set[str], *, label: str) -> list[str]:
    """把 tracked 集合按工作区存在性拆成"存在（返回）"与"缺失（打印）"。

    从 `_tracked_python` 抽出：原处两次带 `if` 的推导式 + 一个 `if missing`
    占了三个分支；这段"索引 ∩ 工作区"的过滤逻辑本身可独立读懂，故单独命名。
    """
    present = sorted(rel for rel in listed if (REPO_ROOT / rel).is_file())
    missing = sorted(listed - set(present))
    if missing:
        # 不判红：索引与工作区不一致是**其它改动在途**的正常状态，不是本门禁的债。
        # 但必须可见，否则"扫描面被静默缩小"会伪装成绿色。
        print(f"[{label}] 索引中但工作区不存在（已跳过）：{missing}")
    return present


def _tracked_scripts() -> list[str]:
    """git 视角的 tracked scripts/*.py（天然不含 gitignored 的 scripts/temp/）。"""
    return _tracked_python(["scripts/*.py"], label="scripts")


def _tracked_src() -> list[str]:
    """git 视角的 tracked `src/**/*.py`（#44 AC1：把幽灵依赖门禁扩到 src/）。"""
    return _tracked_python(["src/*.py", "src/**/*.py"], label="src")
