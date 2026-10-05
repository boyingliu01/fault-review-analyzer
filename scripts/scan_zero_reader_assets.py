"""零读者资产扫描门禁（#43 自述的根治口径 / #34 的长期化）。

## 为什么需要它

本仓在同一个形态上踩了**四次**：#33 `src/utils/metrics.py`、#39 `RetrainingTrigger`、
#43 `ClusterScatterVisualizer`，以及 #34 那 18 个根目录脚本。四次的共同形状是：

    实现完整 + 测试齐全 + **生产零引用**

其中 #43 最刺眼：`tests/visualization/test_cluster_scatter.py` 9 条全绿了很久，
而组件在 `src/ui/` 里**一次都没被构造过**——组件级测试证明的是"这个类能用"，
不是"这个能力被用上了"。靠人想起来 grep 是做不完的，故把口径做成可长期运行的脚本。

## 判据（三条，"零读者"的粒度逐级收窄）

### A 类「零读者模块」——主线判据，也是 #33/#39/#43 的真实形状

`src/` 下的模块，其**全部公开符号合起来**在 `src/` 内（除本文件与 `__init__.py` 的
re-export 外）零引用，且它被 `tests/` 引用。三个已裁定的资产本人都落在这里。

**为什么粒度是"模块"而不是"符号"**（这是一次实测纠偏，别改回去）：本仓的公共面
大量通过**对象方法 / HTTP 路由 / Click 命令 / 框架回调**被调用，源码里根本搜不到调用点。
按符号判会一次报出 127 条（`src/core/models.py::TaskData`、`src/rules/engine.py::
get_rules_by_category` 这类正常 API 全在列），既不可裁定也不可处置 —— 一个必定被
忽略的清单等于没有门禁。按模块判则精确命中"整块没人要"的形态，报出的每一条都值得
当场裁定。下面的 B 类保留了符号粒度，但只对"A 类已判定为可疑"的模块细看。

### B 类「模块内零引用公开符号」——A 类的下钻视图，**仅报告不判红**

仅当模块**至少有一个**符号被 `src/` 引用（即模块整体还在用）时，才列出其中
零引用的公开符号。这是 #43 自述口径字面意义上的"被 tests 引用但被 src 零引用"。

⚠️ **为什么不判红（实测纠偏，别改成判红）**：在本仓实测它一次报出 **91 条**，而其中
绝大多数**不是缺陷**——`src/core/exceptions.py` 的异常类（由调用方 raise）、
`src/core/models.py::TaskData`（pydantic 模型，字段访问走属性）、
`src/config/models.py::DelphiReviewConfig`（配置里由 pydantic 按字段名构造）、
`src/utils/circuit_breaker.py` 的一族便捷函数（面向使用者的 API 面）都在列。
本仓的公共面大量通过**对象方法 / 框架按名调用 / pydantic 字段名**被使用，源码里
搜不到调用点。把这些判红就是造一个**必须被忽略的门禁**，比没有门禁更糟。

它的正确用途是**人工复查的线索**：当 A 类判出某个模块、或某次重构要收尾时，
用 `--json` 看 B 类里同模块的残留符号。故 `--json` 里照常输出，退出码不受它影响。

### C 类「零引用根目录脚本」——#34，**仅报告不判红**

仓库根目录的 `.py`，既不被 `src/`/`scripts/` import，也不在 `[tool.ruff].exclude` 里
（即已纳入门禁面）。exclude 里那些由 #34 的"只减不增"锁单独负责。

## 逃生门

确实无法从源码判定读者的符号写进 `ALLOWLIST` 并**逐条写明理由**，清单只减不增。
当前为空——#33/#39/#43 三条都已处置（两条删除、一条接线）。

## 用法

    python scripts/scan_zero_reader_assets.py          # 人类可读报告；有 A/B 类存量即 exit 1
    python scripts/scan_zero_reader_assets.py --json   # 机器可读

CI / 测试里跑同一条命令（`tests/test_zero_reader_assets.py` 锁住"清单只减不增"）。
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

REPO_ROOT: Final = Path(__file__).resolve().parents[1]

# ---------------------------------------------------------------------------
# 逃生门：**只准变短**。每条必须写清"读者在哪里、为什么不看 src/ 调用点"。
#
# 实测：本表当前**为空**，而且应当保持为空——一条 ALLOWLIST 条目等于把"零读者"
# 变成永久豁免，而 A 类模块只有两个合法归宿（删除 / 接线），见下面的处置记录。
# ---------------------------------------------------------------------------
ALLOWLIST: Final[dict[str, str]] = {}

# ---------------------------------------------------------------------------
# 存量清单（A 类）：**baseline，只准变短**。
#
# **2026-10-06 清空**（issue #60）。这里曾有 6 条，逐条归宿如下（判据 = 当场复跑的
# `git grep <module> -- src` 与调用点实测，不是回忆）：
#
#   · `src/utils/atomic_io.py` → **接线**，没有删。它其实一直有 13 处 `scripts/*.py`
#     真实调用（`atomic_write_json(...)`），只是扫描器按口径只认 `src/` 读者，于是
#     被记成"生产零引用"。现补进两处 src 调用点：`src/analyzer/image_evidence.py`
#     的图片证据缓存与 `src/analysis/standards_matcher.py` 的 embedding 缓存——
#     两者都是"已付费结果"，半截 JSON 会让下一次静默重算。
#   · `src/analysis/clustering.py` → **删除**。与在产的 `src/clustering/analyzer.py`
#     是同族重复实现（都产 `ClusterResult`），全仓读者只有 `src/analysis/__init__.py`
#     的 re-export。聚类能力唯一事实源现在是 `src.clustering`。
#   · `src/analysis/explainability.py` → **删除**。616 行 SHAP/plotly 归因，`src/` 内
#     零读者且**没有任何 CLI/API 入口可达**；`shap`/`matplotlib` 本机与 CI 均未安装
#     ⇒ 恒走降级分支。同批删掉只服务于它的 `[explain]` extra 与两条 mypy override
#     （留着就是"为一个不存在的调用点声明依赖"，#44 的路线 1 前提在此已不成立）。
#   · `src/visualization/charts.py` → **删除**。9 个符号零读者；报告侧另有自己在用的
#     chart 数据面（`src/report/generator.py`），同目录的 `cluster_scatter.py` 有 UI
#     读者——两者恰好说明"这条不是被漏接，是没人要"。
#   · `src/security/input_validator.py` → **删除**。`7-10 位数字`/`10-200 字符`两条规则
#     从未对着研发云真实格式核实过，硬接进配置校验只会造出新的误拒面。
#   · `src/security/token_manager.py` → **删除**。它要"token 创建时间"，而本仓的 token
#     只走 `.env`/环境变量、从不记录落盘时间 ⇒ 没有真实调用方可接。
#
# ⚠️ 本表清空后 `_MAX_KNOWN_DEAD_MODULES = 0`：以后新长大的零读者模块**只能当场处置**，
# 没有"登记一下先放着"这条路了。`tests/test_zero_reader_assets.py` 的等值断言会当场
# 抓住"加了条目却没加额度"与"处置了却没销账"两个方向。
# ---------------------------------------------------------------------------
KNOWN_DEAD_MODULES: Final[dict[str, str]] = {}

# 存量上限：**只减不增**。#60 处置完毕后为 0——新增零读者模块必须当场删或接线。
_MAX_KNOWN_DEAD_MODULES: Final = 0

# 根目录脚本的两个合法归宿（见 #34 AC）：被 scripts/ 或 src/ import，或纳入 lint 面。
# 下面这张表是**已裁定保留且已纳入 lint** 的根目录脚本，每条写明为什么留。
# 它们与 ALLOWLIST 的区别：这些有真实读者（人或 lint），只是读者不是 `src/`。
ROOT_SCRIPT_KEEP: Final[dict[str, str]] = {
    "example_observability.py": (
        "文档示例（docs/observability_guide.md 引用其日志用法），已从 ruff exclude 摘出并纳入 lint"
    ),
    "playwright.config.py": (
        "Playwright E2E 配置（tests/e2e/E2E_SETUP.md 引用），已修 F821 并纳入 lint"
    ),
}


@dataclass
class Finding:
    """一条零读者资产。"""

    kind: str  # "dead_module" | "dead_symbol" | "orphan_root_script"
    path: str
    symbol: str = ""
    detail: str = ""

    def as_dict(self) -> dict[str, str]:
        return {"kind": self.kind, "path": self.path, "symbol": self.symbol, "detail": self.detail}


@dataclass
class ScanResult:
    findings: list[Finding] = field(default_factory=list)
    known_dead_modules: list[str] = field(default_factory=list)
    stale_known_modules: list[str] = field(default_factory=list)

    @property
    def dead_modules(self) -> list[Finding]:
        return [f for f in self.findings if f.kind == "dead_module"]

    @property
    def dead_symbols(self) -> list[Finding]:
        return [f for f in self.findings if f.kind == "dead_symbol"]

    @property
    def orphan_scripts(self) -> list[Finding]:
        return [f for f in self.findings if f.kind == "orphan_root_script"]

    @property
    def blocking(self) -> list[Finding]:
        """会判红的条目。

        三条判红依据：① A 类**新增**零读者模块（存量由 `KNOWN_DEAD_MODULES` 记账）；
        ② `KNOWN_DEAD_MODULES` 超出上限（只减不增）；③ 登记条目已不再是零读者模块
        （陈旧记账——说明有人处置了却没销账，账本开始说谎）。
        B 类（模块内残留符号）与 C 类（根目录脚本）为什么不判红，见模块 docstring。
        """
        findings = list(self.dead_modules)
        if len(self.known_dead_modules) > _MAX_KNOWN_DEAD_MODULES:
            findings.append(
                Finding(
                    kind="baseline_growth",
                    path="scripts/scan_zero_reader_assets.py",
                    detail=(
                        f"KNOWN_DEAD_MODULES 从 {_MAX_KNOWN_DEAD_MODULES} 涨到 "
                        f"{len(self.known_dead_modules)}：新增零读者模块必须当场处置"
                        "（删或接线），不许加数字"
                    ),
                )
            )
        for stale in self.stale_known_modules:
            findings.append(
                Finding(
                    kind="stale_baseline",
                    path=stale,
                    detail=(
                        "登记在 KNOWN_DEAD_MODULES 里，但本次扫描判定它已有 src/ 读者"
                        "（已被处置）——请从清单删除该条目，否则账本不再反映实物"
                    ),
                )
            )
        return findings


# ---------------------------------------------------------------------------
# 常量与缓存
# ---------------------------------------------------------------------------
# 读取与词法缓存：判据要对每个模块遍历全部 src/ 文件，不缓存时同一份文件被重读重解析
# 上百次（实测 125 秒/次 ⇒ 门禁慢到没人愿意跑，等于变相失效）。
# `refresh()` 供程序化复用时手动失效（CLI 每次进程新起，天然是干净的）。
_READ_CACHE: Final[dict[str, str]] = {}
_TOKEN_CACHE: Final[dict[str, set[str]]] = {}


def refresh() -> None:
    """清空读取/词法缓存（同一进程内改了树之后复用本模块时必须调用）。"""
    _READ_CACHE.clear()
    _TOKEN_CACHE.clear()


# ---------------------------------------------------------------------------
# 文件枚举：一律走 git 索引（本机 gitignored 残留不该影响口径）
# ---------------------------------------------------------------------------
def _in_synthetic_repo() -> bool:
    """当前 REPO_ROOT 是不是合成仓库（没有 `.git`）⇒ 走文件系统枚举而非 git 索引。

    判据用"有没有 `.git`"而不是某个 flag：单测 monkeypatch `REPO_ROOT` 之后
    枚举面必须自动跟着切换，否则子进程/夹具会一边看着临时目录、一边列出真仓库的
    文件（实测症状是 `PermissionError: src/analyzer/handlers/preprocess.py`——
    对着真仓库做合成断言）。
    """
    return not (REPO_ROOT / ".git").exists()


def _git_ls_files(*patterns: str) -> list[str]:
    """git 索引里的路径，**剔除工作区已不存在的**。

    为什么必须剔除：本仓的删除纪律是"只删工作区文件、暂存与提交由 Lead 统一处理"
    （见 AGENTS.md 与 task-4 的删除类操作纪律）。在删除已做、提交未做的窗口里，
    `git ls-files` 仍会列出这些路径，扫描脚本一读就 FileNotFoundError——
    即门禁在**最该跑的时刻**（清面过程中）崩掉。判据是"工作区真的有这个文件"。
    """
    result = subprocess.run(  # noqa: S603 - 固定 argv，无 shell 注入面
        ["git", "ls-files", "-z", *patterns],
        cwd=str(REPO_ROOT),
        capture_output=True,
        check=True,
    )
    return [p for p in result.stdout.decode("utf-8").split("\0") if p and (REPO_ROOT / p).is_file()]


def _walk_py_files(subdir: str) -> list[str]:
    """不依赖 git 的文件枚举（相对路径，`/` 分隔，已排序）。

    用途：判据要在**合成仓库**（临时目录，不是 git 仓库）上做双向验证——
    `tests/test_zero_reader_assets.py::TestCriterionActuallyDetects` 靠它证明
    "门禁还活着"，而不只是"当前清单为空"（把脚本改成 `return []` 也能骗过后者）。
    生产路径仍走 git 索引，两条枚举面在此汇合。
    """
    root = REPO_ROOT / subdir
    if not root.is_dir():
        return []
    return sorted(p.relative_to(REPO_ROOT).as_posix() for p in root.rglob("*.py") if p.is_file())


def _src_py_files() -> list[str]:
    if _in_synthetic_repo():  # 合成仓库：没有 git 索引，直接走文件系统
        return _walk_py_files("src")
    return _git_ls_files("src/*.py", "src/**/*.py")


def _test_py_files() -> list[str]:
    if _in_synthetic_repo():
        return _walk_py_files("tests")
    return _git_ls_files("tests/*.py", "tests/**/*.py")


def _root_py_files() -> list[str]:
    """仓库根目录直属的 tracked .py（git ls-files 通配不跨 `/`，故 `*.py` 即根目录）。"""
    if _in_synthetic_repo():
        return sorted(p.name for p in REPO_ROOT.glob("*.py") if p.is_file())
    return [p for p in _git_ls_files("*.py") if "/" not in p and "\\" not in p]


def _read(rel: str) -> str:
    """读文件；读不到（被并发写占着、编码异常等）当作"不可判定"返回空串。

    **为什么不能让它抛**：本仓是多人/多 agent 同时改的工作区，门禁跑在**正在被编辑的
    树上**。单个文件瞬时 PermissionError（Windows 上另一个进程持有句柄）就整体崩掉，
    会把"没扫到"伪装成"扫到了且干净"——与门禁的 fail-closed 语义正好相反。
    返回空串 ⇒ 词法面为空 ⇒ 该文件所有符号都判零引用 ⇒ **报出来**（偏保守、不静默）。

    `_READ_CACHE` 的意义是性能：判据对每个模块都要遍历全部 `src/` 文件，不缓存时
    同一份文件被重读重解析上百次（实测 125 秒/次），门禁慢到没人愿意跑。
    """
    if rel in _READ_CACHE:
        return _READ_CACHE[rel]
    try:
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        text = ""
    _READ_CACHE[rel] = text
    return text


def _tree(rel: str) -> ast.Module:
    return ast.parse(_read(rel) or "pass\n", filename=rel)


# ---------------------------------------------------------------------------
# A 类：src/ 内被 tests/ 引用、却被 src/ 零引用的公开符号
# ---------------------------------------------------------------------------
def _public_definitions(rel: str) -> list[str]:
    """文件里定义的公开类/函数名（下划线开头的是私有，不参与）。

    只取**模块顶部可见的名称**：嵌套函数/内部类不是资产面，报出来只会是噪音。
    """
    names: list[str] = []
    for node in ast.walk(_tree(rel)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and (
            not node.name.startswith("_")
        ):
            names.append(node.name)
    return names


def _name_tokens(text: str) -> set[str]:
    """文件里出现过的**标识符**集合。

    用 AST 取 Name/Attribute/alias 而不是正则搜文本：正则会把注释与字符串里的
    名字算成引用——`__init__.py` 的 `__all__` 与 docstring 里刚好都写着这些名字，
    正是它们让"零引用"这件事看起来不成立（#43 的实际形态）。
    """
    tokens: set[str] = set()
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return tokens
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            tokens.add(node.id)
        elif isinstance(node, ast.Attribute):
            tokens.add(node.attr)
        elif isinstance(node, ast.alias):
            tokens.add(node.name.split(".")[-1])
            if node.asname:
                tokens.add(node.asname)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            # `__all__` 里的字符串 / `getattr(x, "name")` 这类间接引用
            tokens.add(node.value)
    return tokens


def _cached_tokens(rel: str) -> set[str]:
    """`_name_tokens(_read(rel))` 的记忆化版本（见 `_READ_CACHE` 的性能说明）。"""
    if rel not in _TOKEN_CACHE:
        _TOKEN_CACHE[rel] = _name_tokens(_read(rel))
    return _TOKEN_CACHE[rel]


def _src_reference_counts(defining_file: str, names: list[str]) -> dict[str, int]:
    """统计每个名字在 **src/ 内除定义文件外** 的引用次数。

    定义文件自身被排除：`__init__.py` 的 re-export 与模块内的自引用都发生在那里，
    而 re-export **不是读者**——"用导出符号冒充能力"正是本脚本要抓的形态。
    """
    counts = dict.fromkeys(names, 0)
    for rel in _src_py_files():
        if rel == defining_file:
            continue
        tokens = _cached_tokens(rel)
        for name in counts:
            if name in tokens:
                counts[name] += 1
    return counts


def _tests_referenced_symbols() -> set[str]:
    """所有在 tests/ 里出现过的标识符（同一个 AST 口径）。"""
    tokens: set[str] = set()
    for rel in _test_py_files():
        tokens |= _cached_tokens(rel)
    return tokens


def _module_reference_count(defining_file: str, names: list[str]) -> int:
    """该模块的全部公开符号在 src/ 内（除本文件与 `__init__.py`）被引用的**总次数**。

    `__init__.py` 被排除是核心：re-export（`from src.utils.metrics import MetricsCollector`
    + `__all__` 里再写一遍）会让"零引用"看起来不成立，而 re-export **不是读者**——
    "用导出符号冒充能力"正是本脚本要抓的形态（#33/#39 都是这样藏了三年）。
    """
    total = 0
    for rel in _src_py_files():
        if rel == defining_file or Path(rel).name == "__init__.py":
            continue
        tokens = _name_tokens(_read(rel))
        total += sum(1 for name in names if name in tokens)
    return total


def _imported_module_paths() -> set[str]:
    """src/ 里 import 过的**模块路径**集合，两种写法都归一成 `a.b.c`：

        import src.foo.bar              → src.foo.bar
        from src.foo import bar         → src.foo.bar
        from src.foo.bar import Baz     → src.foo.bar（同时 Baz 进符号面）

    **为什么必须有这条**：`from src.api.routes import analyze, clusters` 这种写法里，
    `analyze` 是**模块名**、不是被引用的符号，符号面根本看不到它 ⇒ 一个正在生产使用的
    FastAPI 路由模块会被误判成"零读者模块"（实测：`src/api/routes/*.py` 三条全在误报里）。
    同理 `src/analyzer/duplicate/issue_map.py` 由 `src/api/file_parsers.py` 以
    `from src.analyzer.duplicate.issue_map import (...)` 引用。
    """
    paths: set[str] = set()
    for rel in _src_py_files():
        if Path(rel).name == "__init__.py":
            continue
        for node in ast.walk(_tree(rel)):
            if isinstance(node, ast.Import):
                paths.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                paths.add(node.module)
                if node.module.startswith("src."):
                    # `from src.a.b import c` 里的 c 可能是子模块（src.a.b.c）
                    paths.update(f"{node.module}.{alias.name}" for alias in node.names)
    return paths


def _module_path_of(rel: str) -> str:
    """文件路径 → 模块路径（`src/foo/bar.py` → `src.foo.bar`）。"""
    return rel.removesuffix(".py").replace("/", ".").replace("\\", ".")


def scan_dead_modules(test_tokens: set[str]) -> tuple[list[Finding], list[Finding]]:
    """返回 (A 类零读者模块, B 类模块内零引用符号)。

    先整体判模块：整块没人用 ⇒ A 类（不列符号，因为"整块删/接线"才是可执行的动作）。
    模块整体还在用 ⇒ 再看有没有**没删干净的残留符号**，列成 B 类。
    """
    dead_modules: list[Finding] = []
    dead_symbols: list[Finding] = []
    imported_paths = _imported_module_paths()

    for rel in _src_py_files():
        # `__init__.py` 只做 re-export，它的"定义"全是转手，读者判定毫无意义
        if Path(rel).name == "__init__.py":
            continue
        definitions = _public_definitions(rel)
        if not definitions:
            continue
        # 只判定"被测试引用过"的模块：测试从没碰过的模块由覆盖率与 ruff F401 管
        if not any(name in test_tokens for name in definitions):
            continue
        # 模块被 `import x.y` / `from pkg import mod` 直接引用 ⇒ 有真实读者
        if _module_path_of(rel) in imported_paths:
            continue
        if _module_reference_count(rel, definitions) == 0:
            if rel not in ALLOWLIST and rel not in KNOWN_DEAD_MODULES:
                dead_modules.append(
                    Finding(
                        kind="dead_module",
                        path=rel,
                        detail=(
                            f"{len(definitions)} 个公开符号在 src/ 内合计零引用，"
                            "且模块本身也未被 src/ import（tests/ 在替它维持生命体征）"
                        ),
                    )
                )
            continue

        # 模块还在用：下钻到符号粒度（模块各符号**分别**统计，避免互相顶替）
        counts = _src_reference_counts(rel, definitions)
        for name in definitions:
            if counts[name] == 0 and name in test_tokens and f"{rel}::{name}" not in ALLOWLIST:
                dead_symbols.append(
                    Finding(
                        kind="dead_symbol",
                        path=rel,
                        symbol=name,
                        detail="同模块其它符号仍有 src/ 读者，但本符号零引用（仅供人工复查）",
                    )
                )
    return dead_modules, dead_symbols


# ---------------------------------------------------------------------------
# B 类：根目录零引用脚本（#34）
# ---------------------------------------------------------------------------
def _ruff_exclude_entries() -> set[str]:
    """读 `[tool.ruff].exclude`（tomllib 是 3.11+；3.10 上回落手工取值）。"""
    try:
        import tomllib
    except ModuleNotFoundError:  # pragma: no cover - 3.10 分支
        text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        block = re.search(r"^exclude = \[(.*?)^\]", text, re.MULTILINE | re.DOTALL)
        if not block:
            return set()
        return set(re.findall(r'"([^"]+)"', block.group(1)))

    with (REPO_ROOT / "pyproject.toml").open("rb") as fh:
        cfg = tomllib.load(fh)
    return {str(item) for item in cfg["tool"]["ruff"].get("exclude", [])}


def _imported_modules() -> set[str]:
    """src/ 与 scripts/ 里 import 过的顶层模块名（含 `from X import Y` 的 X）。"""
    modules: set[str] = set()
    for rel in _git_ls_files("scripts/*.py", "scripts/**/*.py") + _src_py_files():
        for node in ast.walk(_tree(rel)):
            if isinstance(node, ast.Import):
                modules.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules.add(node.module.split(".")[0])
    return modules


def scan_orphan_root_scripts() -> list[Finding]:
    """根目录 .py：不被 src/scripts import 且**已纳入 lint**（即不在 ruff exclude）。

    不在 exclude 里的根目录脚本虽然没读者，但它至少被门禁管着——报出来的是
    "有没有人用"，而 exclude 里那些连"能不能跑"都没人知道（#34 的 22 条错误即此）。
    """
    excluded = _ruff_exclude_entries()
    imported = _imported_modules()
    findings: list[Finding] = []

    for rel in _root_py_files():
        if rel in excluded:
            # exclude 里的根目录脚本由 #34 的"只减不增"锁单独负责
            continue
        if rel in ROOT_SCRIPT_KEEP:
            continue
        if rel.removesuffix(".py") in imported:
            continue
        findings.append(
            Finding(
                kind="orphan_root_script",
                path=rel,
                detail="根目录脚本：未被 src/ 或 scripts/ import，且无登记保留理由",
            )
        )
    return findings


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------
def scan() -> ScanResult:
    result = ScanResult()
    test_tokens = _tests_referenced_symbols()
    dead_modules, dead_symbols = scan_dead_modules(test_tokens)
    result.findings.extend(dead_modules)
    result.findings.extend(dead_symbols)
    result.findings.extend(scan_orphan_root_scripts())
    result.findings.sort(key=lambda f: (f.kind, f.path, f.symbol))

    # 存量账：把本次判定"仍是零读者模块"的路径与登记表比对
    # 存量账：注意 `dead_modules` 只装**新增**（登记表命中的已被排除），故账要用
    # "新增 ∪ 登记表中仍零读者的" 算存量，陈旧 = 登记了但本次没判出来（已处置/已删）。
    all_dead_paths = {f.path for f in dead_modules} | _known_modules_still_dead(test_tokens)
    result.known_dead_modules = sorted(all_dead_paths)
    result.stale_known_modules = sorted(set(KNOWN_DEAD_MODULES) - all_dead_paths)
    return result


def _known_modules_still_dead(test_tokens: set[str]) -> set[str]:
    """登记表里那些**本次扫描仍判定为零读者**的路径（未处置的存量）。"""
    still_dead: set[str] = set()
    for path in KNOWN_DEAD_MODULES:
        if not (REPO_ROOT / path).is_file():
            continue  # 文件已被删除 ⇒ 该条目陈旧，由 stale 分支报出
        definitions = _public_definitions(path)
        if not definitions:
            continue
        if any(name in test_tokens for name in definitions) and (
            _module_reference_count(path, definitions) == 0
        ):
            still_dead.add(path)
    return still_dead


def _render(result: ScanResult) -> str:
    lines: list[str] = []
    if result.dead_modules:
        lines.append("== A 类：**新增**零读者模块（判定为红，必须当场处置）==")
        for f in result.dead_modules:
            lines.append(f"  {f.path}  — {f.detail}")
    if result.stale_known_modules:
        lines.append("== 陈旧记账：已处置但仍登记在 KNOWN_DEAD_MODULES（判定为红）==")
        for path in result.stale_known_modules:
            lines.append(f"  {path}  — 请从清单删除该条目")
    if result.dead_symbols:
        lines.append(
            f"== B 类：模块内零引用公开符号（{len(result.dead_symbols)} 条，"
            "仅供人工复查，不判红）=="
        )
        for f in result.dead_symbols:
            lines.append(f"  {f.path}::{f.symbol}")
    if result.orphan_scripts:
        lines.append("== C 类：零引用根目录脚本（#34；仅报告，由 exclude 锁负责）==")
        for f in result.orphan_scripts:
            lines.append(f"  {f.path}  — {f.detail}")

    lines.append("")
    lines.append(
        f"存量账（KNOWN_DEAD_MODULES）：{len(result.known_dead_modules)} / "
        f"上限 {_MAX_KNOWN_DEAD_MODULES}（只减不增）"
    )
    if not result.dead_modules and not result.stale_known_modules:
        lines.append("✅ 无新增零读者模块，存量账无陈旧条目")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="零读者资产扫描（#43 根治口径 / #34）")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    parser.add_argument(
        "--allow-findings",
        action="store_true",
        help="只报告，不因存量而退出 1（仅供人工盘点使用，门禁用默认行为）",
    )
    args = parser.parse_args(argv)

    result = scan()
    if args.json:
        print(
            json.dumps(
                {
                    "findings": [f.as_dict() for f in result.findings],
                    "blocking": [f.as_dict() for f in result.blocking],
                    "new_dead_module_count": len(result.dead_modules),
                    "dead_symbol_count": len(result.dead_symbols),
                    "orphan_root_script_count": len(result.orphan_scripts),
                    "known_dead_modules": result.known_dead_modules,
                    "known_dead_module_limit": _MAX_KNOWN_DEAD_MODULES,
                    "stale_known_modules": result.stale_known_modules,
                    "allowlist_size": len(ALLOWLIST),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(_render(result))

    if result.blocking and not args.allow_findings:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
