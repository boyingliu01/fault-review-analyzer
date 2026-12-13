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
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

# Windows 中文环境的默认 stdio 编码是 cp936；人类可读报告里有 ✅/❌，
# 不切 UTF-8 会在 print 处 UnicodeEncodeError（--json 分支恰好看不出来）。
for _std_stream in (sys.stdout, sys.stderr):
    _reconfigure = getattr(_std_stream, "reconfigure", None)
    if _reconfigure is not None:
        _reconfigure(encoding="utf-8", errors="replace")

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
#     从未对着内部平台真实格式核实过，硬接进配置校验只会造出新的误拒面。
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
    """清空读取/词法/import/绑定缓存（同一进程内改了树之后复用本模块时必须调用）。"""
    _READ_CACHE.clear()
    _TOKEN_CACHE.clear()
    _FILE_IMPORT_CACHE.clear()
    _BOUND_NAME_CACHE.clear()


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


def _is_root_level(path: str) -> bool:
    return "/" not in path and "\\" not in path


def _local_root_py() -> list[str]:
    """合成仓库：直接列根目录下的 .py 文件。"""
    return sorted(p.name for p in REPO_ROOT.glob("*.py") if p.is_file())


def _root_py_files() -> list[str]:
    """仓库根目录直属的 tracked .py（git ls-files 通配不跨 `/`，故 `*.py` 即根目录）。"""
    if _in_synthetic_repo():
        return _local_root_py()
    return [p for p in _git_ls_files("*.py") if _is_root_level(p)]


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
    """文件里定义的公开类/函数名（下划线开头的是私有，不参与；顺序保留、去重）。

    ⚠️ **类的方法也在面内**，这是有意的（#65）：判定"这个名字能不能归因到本模块"
    靠的是"全仓有几处定义"，而 `get`/`run`/`check` 这类名字之所以**不能**当读者证据，
    正因为几十上百个类都定义了它们。把方法剔出去会让 `get` 变成"唯一定义面"，
    等于把 #65 的盲区换个方向再犯一遍。
    """
    names: list[str] = []
    for node in ast.walk(_tree(rel)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and (
            not node.name.startswith("_")
        ):
            names.append(node.name)
    return list(dict.fromkeys(names))


def _alias_tokens(node: ast.alias) -> set[str]:
    """一条 import 引入的名字（末段 + 别名）。"""
    names = {node.name.split(".")[-1]}
    if node.asname:
        names.add(node.asname)
    return names


def _str_constant(node: ast.Constant) -> set[str]:
    """字符串常量的值（`__all__` 里的字符串 / `getattr(x, "name")` 这类间接引用）。"""
    return {node.value} if isinstance(node.value, str) else set()


def _node_tokens(node: ast.AST) -> set[str]:
    """单个 AST 节点贡献的标识符（不认识则空集）。"""
    if isinstance(node, ast.Name):
        return {node.id}
    if isinstance(node, ast.Attribute):
        return {node.attr}
    if isinstance(node, ast.alias):
        return _alias_tokens(node)
    if isinstance(node, ast.Constant):
        return _str_constant(node)
    return set()


def _name_tokens(text: str) -> set[str]:
    """文件里出现过的**标识符**集合。

    用 AST 取 Name/Attribute/alias 而不是正则搜文本：正则会把注释与字符串里的
    名字算成引用——`__init__.py` 的 `__all__` 与 docstring 里刚好都写着这些名字，
    正是它们让"零引用"这件事看起来不成立（#43 的实际形态）。
    """
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return set()
    tokens: set[str] = set()
    for node in ast.walk(tree):
        tokens |= _node_tokens(node)
    return tokens


def _cached_tokens(rel: str) -> set[str]:
    """`_name_tokens(_read(rel))` 的记忆化版本（见 `_READ_CACHE` 的性能说明）。"""
    if rel not in _TOKEN_CACHE:
        _TOKEN_CACHE[rel] = _name_tokens(_read(rel))
    return _TOKEN_CACHE[rel]


# ---------------------------------------------------------------------------
# 读者证据面（#65：从"名字撞上了"升级为"这条证据真的指向它"）
#
# 旧口径把**名字 token** 当读者，因此有两个方向相反的盲区（都是实测）：
#   · 漏判：`src/security/prompt_guard.py` 的 5 个公开符号里只有 `validate` 在 src/ 别处
#     出现，而那 4 个文件里的 `validate` 全是**它们自己的**方法/函数——一个从未被 import
#     过的模块因此看起来"有人用"。同理 `src/i18n/manager.py` 靠 `get`/`t` 顶命（`dict.get`！）。
#   · 误判：`src/rules/engine.py` 写的是 `from .models import Rule` ——**相对导入**在旧归一
#     逻辑里根本解析不出模块路径，所以一旦只认 import 证据，整个 `src/rules/` 会集体误报。
# 因此这里的三轨证据都要求"可归因"：import 语句解析到绝对路径、名字只在**唯一**定义面出现、
# 或模块本身是进程入口。
# ---------------------------------------------------------------------------


@dataclass
class ReaderEvidence:
    """一次扫描内共享的证据面（避免每个模块重解析全仓，见 `_READ_CACHE` 的性能说明）。"""

    sites: dict[str, set[str]]  # 公开符号 → 在 src/ 里定义它的文件（`__init__.py` 不算定义面）
    entry_points: set[str]  # 进程入口模块：不由 import 抵达，"无 import 读者"对它们不成立


def _relative_anchor(pkg: str, level: int) -> str:
    """相对导入的锚点包路径（`level=1` 就是当前包，`level=2` 上跳一层）。"""
    parts = pkg.split(".") if pkg else []
    climb = level - 1
    if climb >= len(parts):
        return ""
    return ".".join(parts[: len(parts) - climb])


def _join_module(anchor: str, module: str | None) -> str:
    """把锚点与模块名合成绝对路径（任一为空时取另一个）。"""
    if module and anchor:
        return f"{anchor}.{module}"
    return module or anchor


def _import_base(rel: str, node: ast.ImportFrom) -> str:
    """一条 `ImportFrom` 的基准模块路径（绝对导入原样，相对导入按包锚定）。"""
    if node.level == 0:
        return node.module or ""
    pkg = _module_path_of(rel).rpartition(".")[0]  # `src/rules/engine.py` → `src/rules`
    return _join_module(_relative_anchor(pkg, node.level), node.module)


_ImportEvidence = tuple[set[str], set[tuple[str, str]]]


def _symbol_paths(base: str, alias_names: list[str]) -> _ImportEvidence:
    """`from X import a, b` 的符号面：登记 (base, a) 对，src. 下再登记 a 作子模块路径。"""
    syms = {(base, name) for name in alias_names}
    if not base.startswith("src."):
        return {base}, syms
    return {base} | {f"{base}.{name}" for name in alias_names}, syms


def _from_import_evidence(rel: str, node: ast.ImportFrom) -> _ImportEvidence:
    """`from ... import ...` 的证据（基准路径 + 符号面）。"""
    base = _import_base(rel, node)
    if not base:
        return set(), set()
    return _symbol_paths(base, [alias.name for alias in node.names])


def _resolve_import(rel: str, node: ast.Import | ast.ImportFrom) -> _ImportEvidence:
    """把一条 import 语句解析成 (绝对模块路径集合, (模块路径, 名字) 集合)。

    覆盖四种写法：

        import src.foo.bar                  → {src.foo.bar}
        from src.foo import bar             → {src.foo, src.foo.bar} + (src.foo, bar)
        from . import bar        （同包）    → (src.foo, bar)
        from ..other import baz  （跨包）    → src.other.baz + (src.other, baz)

    `bar` 既可能是子模块也可能是符号，两种都登记——判"模块被 import"看路径，
    判"符号被 import"看 (模块, 名字) 对。

    ⚠️ `import a.b.c as d` 只登记 `a.b.c`，**不**登记 `d`：读者面里每个模块路径都带点
    （最小的是 `src.x`），而 alias 名永远不含点，所以登记进去的那条**永远匹配不上任何判据面**
    ——一条结构上惰形的行会被读成"别名也算读者"（本批走查就把它误读成了幽灵读者）。
    """
    if isinstance(node, ast.Import):
        return {alias.name for alias in node.names}, set()
    if isinstance(node, ast.ImportFrom):
        return _from_import_evidence(rel, node)
    return set(), set()


_FILE_IMPORT_CACHE: Final[dict[str, tuple[set[str], set[tuple[str, str]]]]] = {}


def _file_imports(rel: str) -> tuple[set[str], set[tuple[str, str]]]:
    """单个文件的 import 证据（记忆化）。`__init__.py` 的 re-export 不算读者，直接空集。"""
    if rel in _FILE_IMPORT_CACHE:
        return _FILE_IMPORT_CACHE[rel]
    if Path(rel).name == "__init__.py":
        empty: tuple[set[str], set[tuple[str, str]]] = (set(), set())
        _FILE_IMPORT_CACHE[rel] = empty
        return empty
    paths: set[str] = set()
    syms: set[tuple[str, str]] = set()
    for node in ast.walk(_tree(rel)):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            p, s = _resolve_import(rel, node)
            paths |= p
            syms |= s
    _FILE_IMPORT_CACHE[rel] = (paths, syms)
    return _FILE_IMPORT_CACHE[rel]


def _reader_src_files(excluding: str) -> list[str]:
    """读者候选面：src/ 里除本文件、除 `__init__.py` 的模块。

    `__init__.py` 被排除是核心：re-export（`from src.utils.metrics import MetricsCollector`
    + `__all__` 里再写一遍）会让"零引用"看起来不成立，而 re-export **不是读者**——
    "用导出符号冒充能力"正是本脚本要抓的形态（#33/#39 都是这样藏了三年）。
    """
    return [r for r in _src_py_files() if r != excluding and Path(r).name != "__init__.py"]


# "进程入口"的启动证据只能来自这些面：文档、脚本、CI、打包声明。
# tests/ 与各类工具缓存不算——否则任何模块写一句 `streamlit_app.py` 就能买豁免。
_LAUNCH_EVIDENCE_PREFIXES: Final[tuple[str, ...]] = (
    "docs/",
    "scripts/",
    "skills/",
    ".github/",
    "README.md",
    "AGENTS.md",
    "CLAUDE.md",
    "pyproject.toml",
    "Dockerfile",
    "docker-compose.yml",
    "Makefile",
)


def _rglob_tracked() -> list[str]:
    """合成仓库：直接走文件系统枚举（没有 git 索引可查）。"""
    return sorted(p.relative_to(REPO_ROOT).as_posix() for p in REPO_ROOT.rglob("*") if p.is_file())


def _git_all_files() -> list[str]:
    """真实仓库：按 git 索引枚举全部跟踪文件。"""
    out = subprocess.run(  # noqa: S603 - 固定 argv，无 shell 注入面
        ["git", "ls-files", "-z"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        check=True,
    )
    return [p for p in out.stdout.decode("utf-8").split("\0") if p]


def _all_tracked_files() -> list[str]:
    """全部跟踪文件（合成仓库走 rglob，否则走 git ls-files）。"""
    return _rglob_tracked() if _in_synthetic_repo() else _git_all_files()


def _under_prefix(path: str) -> bool:
    """路径是否落在启动证据白名单前缀内。"""
    return any(path == p or path.startswith(p) for p in _LAUNCH_EVIDENCE_PREFIXES)


def _is_launch_evidence(path: str) -> bool:
    """该路径是否算启动证据面文件（src/ 之外、白名单前缀内、确实存在）。"""
    if path.startswith("src/") or not _under_prefix(path):
        return False
    return (REPO_ROOT / path).is_file()


def _launch_evidence_files() -> list[str]:
    """可能记载"怎么启动"的跟踪文件（src/ 之外、白名单前缀内）。"""
    return [f for f in _all_tracked_files() if _is_launch_evidence(f)]


_TOKEN_BOUNDARY: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9_/]")


def _touches_identifier(ch: str) -> bool:
    """该字符是否会把命中位置黏进一个更长的名字。"""
    return bool(ch) and bool(_TOKEN_BOUNDARY.match(ch))


def _is_whole_word_hit(text: str, hit: int, needle: str) -> bool:
    """`hit` 处的命中是否整词（两侧都不得再接标识符字符或 `/`）。"""
    before = text[hit - 1] if hit else ""
    after = text[hit + len(needle) : hit + len(needle) + 1]
    return not _touches_identifier(before) and not _touches_identifier(after)


def _mentions(text: str, needle: str) -> bool:
    """`text` 是否**整词**提到 `needle`（命中位置的两侧不得再接标识符字符或 `/`）。

    两侧都管：只禁尾界的话，`xsrc.boot` 这类"更长名字的尾部"仍会给 `src.boot` 买到豁免。
    """
    start = 0
    while (hit := text.find(needle, start)) != -1:
        if _is_whole_word_hit(text, hit, needle):
            return True
        start = hit + 1
    return False


def _project_scripts_modules() -> set[str]:
    """`pyproject.toml` 的 `[project.scripts]` 里声明的模块路径（`a.b:attr` → `a.b`）。"""
    text = _read("pyproject.toml")
    if "[project.scripts]" not in text:
        return set()
    block = text.split("[project.scripts]", 1)[1]
    for marker in ("[project.entry", "[tool.", "[build-system]", "[dependency-groups]"):
        if marker in block:
            block = block.split(marker, 1)[0]
    return {m for m, _attr in re.findall(r'"([\w.]+):([\w.]+)"', block)}


_MAIN_GUARDS = ('if __name__ == "__main__"', "if __name__ == '__main__'")


def _has_main_guard(text: str) -> bool:
    return any(guard in text for guard in _MAIN_GUARDS)


def _launch_mentions(rel: str, module: str, launch_files: list[str]) -> bool:
    """启动证据面是否按路径提到该模块（整词）。"""
    return any(
        _mentions(_read(other), rel) or _mentions(_read(other), module) for other in launch_files
    )


def _guard_modules(launch_files: list[str]) -> set[str]:
    """有 `__main__` 守卫且被启动证据面按路径提到的模块路径。"""
    modules: set[str] = set()
    for rel in _src_py_files():
        if Path(rel).name != "__init__.py" and _has_main_guard(_read(rel)):
            module = _module_path_of(rel)
            if _launch_mentions(rel, module, launch_files):
                modules.add(module)
    return modules


def _entry_point_modules() -> set[str]:
    """不由 import 抵达、由进程启动抵达的模块 ⇒ 不得按"零 import 读者"判死。

    两条合法来源：① `[project.scripts]` 声明；② 有 `if __name__ == "__main__"` 守卫
    **且** 模块路径被"启动证据面"按路径提到。第 ② 条后半是必须的：只认守卫的话，
    任何零读者模块加一段自测 `__main__` 就能自我豁免（合成仓库里有一条测试钉住这点）。

    ⚠️ "提到"按**整词**判（`_mentions`），不按子串：文档写 `python -m src.boot_ext`
    时，子串匹配会让 `src/boot.py`（它的模块路径 `src.boot` 是那个串的前缀）也买到豁免。
    方向要紧——**误豁免 = 漏报**，正是 #65 要收的那一面。
    """
    return _project_scripts_modules() | _guard_modules(_launch_evidence_files())


def _collect_reader_evidence() -> ReaderEvidence:
    """汇总定义面与入口面（import 证据按文件即时取，见 `_file_imports`）。"""
    sites: dict[str, set[str]] = {}
    for rel in _src_py_files():
        if Path(rel).name == "__init__.py":
            continue
        for name in _public_definitions(rel):
            sites.setdefault(name, set()).add(rel)
    return ReaderEvidence(sites=sites, entry_points=_entry_point_modules())


def _targets(node: ast.expr) -> set[str]:
    """赋值目标里绑定的名字（含元组/列表解包与星号）。"""
    if isinstance(node, ast.Name):
        return {node.id}
    if isinstance(node, (ast.Tuple, ast.List)):
        names: set[str] = set()
        for elt in node.elts:
            names |= _targets(elt)
        return names
    if isinstance(node, ast.Starred):
        return _targets(node.value)
    return set()


def _arg_names(args: ast.arguments) -> set[str]:
    """函数签名的全部参数名。"""
    every = (*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg)
    return {a.arg for a in every if a is not None}


def _def_names(node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> set[str]:
    """函数/类定义绑定的名字（函数还要算上参数）。"""
    if isinstance(node, ast.ClassDef):
        return {node.name}
    return {node.name} | _arg_names(node.args)


def _alias_bound(node: ast.alias) -> set[str]:
    """一条 import 绑定的名字。"""
    names = {node.name.split(".")[-1]}
    if node.asname:
        names.add(node.asname)
    return names


def _assign_bound(node: ast.Assign) -> set[str]:
    names: set[str] = set()
    for t in node.targets:
        names |= _targets(t)
    return names


def _withitem_bound(node: ast.withitem) -> set[str]:
    return _targets(node.optional_vars) if node.optional_vars is not None else set()


def _except_bound(node: ast.ExceptHandler) -> set[str]:
    return {node.name} if node.name else set()


def _names_of(node: ast.Global | ast.Nonlocal) -> set[str]:
    return set(node.names)


def _target_of(
    node: ast.AugAssign | ast.AnnAssign | ast.For | ast.AsyncFor | ast.comprehension,
) -> set[str]:
    """这几类节点都只有一个 `.target`，绑定的就是它里面的名字。"""
    return _targets(node.target)


#: 节点类型 → 取绑定名的函数。用表而不是 if/elif 链：每加一种节点只需加一行。
_BoundRule = tuple[tuple[type[ast.AST], ...], Callable[[Any], set[str]]]
_BOUND_RULES: Final[tuple[_BoundRule, ...]] = (
    ((ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef), _def_names),
    ((ast.Assign,), _assign_bound),
    ((ast.AugAssign, ast.AnnAssign, ast.For, ast.AsyncFor, ast.comprehension), _target_of),
    ((ast.withitem,), _withitem_bound),
    ((ast.ExceptHandler,), _except_bound),
    ((ast.alias,), _alias_bound),
    ((ast.Global, ast.Nonlocal), _names_of),
)


def _node_bound(node: ast.AST) -> set[str]:
    """单个 AST 节点绑定的名字（不认识的节点为空集）。"""
    for kinds, rule in _BOUND_RULES:
        if isinstance(node, kinds):
            return set(rule(node))
    return set()


def _bound_names(rel: str) -> set[str]:
    """文件里**自己绑定**的名字（定义、参数、赋值、别名、循环/推导式目标……）。

    用途：`src/i18n/translations.py` 里的 `language` 是它**自己的参数名**，不是对
    `src/i18n/manager.py::I18nManager.language` 的引用。#65 的教训是"撞名 ≠ 读者"，
    而参数/局部变量正是最常见的撞名来源——只判"全仓唯一定义面"还漏这一层。
    """
    bound: set[str] = set()
    for tree_node in ast.walk(_tree(rel)):
        bound |= _node_bound(tree_node)
    return bound


_BOUND_NAME_CACHE: Final[dict[str, set[str]]] = {}


def _bound_names_cached(rel: str) -> set[str]:
    if rel not in _BOUND_NAME_CACHE:
        _BOUND_NAME_CACHE[rel] = _bound_names(rel)
    return _BOUND_NAME_CACHE[rel]


def _name_is_attributed(
    name: str, defining_file: str, reader_file: str, ev: ReaderEvidence
) -> bool:
    """`reader_file` 里出现的 `name` 是否**真的指向** `defining_file` 的符号。"""
    module = _module_path_of(defining_file)
    pkg = module.rpartition(".")[0]
    paths, syms = _file_imports(reader_file)
    if module in paths or (module, name) in syms or (pkg, name) in syms:
        return True
    # 名字在全仓 src/ 只有一处定义，且读者文件自己没有绑定这个名字 ⇒ 撞上即归因
    return ev.sites.get(name) == {defining_file} and name not in _bound_names_cached(reader_file)


def _src_symbol_reference_counts(
    defining_file: str, names: list[str], ev: ReaderEvidence
) -> dict[str, int]:
    """每个名字在 src/ 内（除本文件与 `__init__.py`）的**可归因**引用文件数。"""
    counts = dict.fromkeys(names, 0)
    for rel in _reader_src_files(defining_file):
        tokens = _cached_tokens(rel)
        for name in counts:
            if name in tokens and _name_is_attributed(name, defining_file, rel, ev):
                counts[name] += 1
    return counts


def _symbol_hit(module: str, names: list[str], syms: set[tuple[str, str]]) -> str | None:
    """该文件的符号面是否 import 了本模块的某个名字。"""
    pkg = module.rpartition(".")[0]
    for name in names:
        if (module, name) in syms or (pkg, name) in syms:
            return name
    return None


def _import_reason(rel: str, module: str, names: list[str], ev: ReaderEvidence) -> str | None:
    """是否有文件按「模块路径」或「符号」import 了本模块。"""
    for other in _reader_src_files(rel):
        paths, syms = _file_imports(other)
        if module in paths:
            return f"被 {other} 以模块路径 import"
        name = _symbol_hit(module, names, syms)
        if name is not None:
            return f"被 {other} 以符号 import（{name}）"
    return None


def _symbol_reason(rel: str, names: list[str], ev: ReaderEvidence) -> str | None:
    """是否有 src/ 文件按「定义面唯一」的公开符号引用本模块。"""
    for name, n in _src_symbol_reference_counts(rel, names, ev).items():
        if n:
            return f"公开符号 {name} 定义面唯一且在 {n} 个 src/ 文件中被引用"
    return None


def _module_reader_reason(rel: str, names: list[str], ev: ReaderEvidence) -> str | None:
    """模块有真实读者 ⇒ 返回证据说明；返回 `None` ⇒ 按 A 类零读者模块处置。

    **`from src.api.routes import analyze` 这类"按模块路径 import"必须先单独看**：
    `analyze` 在这里是**模块名**、不是被引用的符号，符号面根本看不到它 ⇒ 一个正在
    生产使用的 FastAPI 路由模块会被误判成"零读者模块"（实测：`src/api/routes/*.py`
    三条全在误报里）。同理 `src/analyzer/duplicate/issue_map.py` 由
    `src/api/file_parsers.py` 以 `from src.analyzer.duplicate.issue_map import (...)` 引用。
    """
    module = _module_path_of(rel)
    if module in ev.entry_points:
        return f"进程入口模块（{_entry_source(module)}），不经 import 抵达"
    return _import_reason(rel, module, names, ev) or _symbol_reason(rel, names, ev)


def _entry_source(module: str) -> str:
    return (
        "[project.scripts]"
        if module in _project_scripts_modules()
        else "__main__ 守卫 + 文档启动命令"
    )


def _unattributable_name_hits(rel: str, names: list[str], ev: ReaderEvidence) -> dict[str, int]:
    """旧口径会用来"顶命"、但**不可归因**的名字（供人工复核动态派发，不参与判定）。"""
    hits: dict[str, int] = {}
    for other in _reader_src_files(rel):
        tokens = _cached_tokens(other)
        for name in names:
            if name in tokens and not _name_is_attributed(name, rel, other, ev):
                hits[name] = hits.get(name, 0) + 1
    return hits


def _tests_referenced_symbols() -> set[str]:
    """所有在 tests/ 里出现过的标识符（同一个 AST 口径）。"""
    tokens: set[str] = set()
    for rel in _test_py_files():
        tokens |= _cached_tokens(rel)
    return tokens


def _module_path_of(rel: str) -> str:
    """文件路径 → 模块路径（`src/foo/bar.py` → `src.foo.bar`）。"""
    return rel.removesuffix(".py").replace("/", ".").replace("\\", ".")


def _dead_module_candidate(rel: str) -> list[str]:
    """该模块是否进入判定，以及它的公开符号面。

    `__init__.py` 只做 re-export，它的"定义"全是转手，读者判定毫无意义 ⇒ 返回空。
    """
    if Path(rel).name == "__init__.py":
        return []
    return _public_definitions(rel)


def _dead_module_hint(rel: str, definitions: list[str], ev: ReaderEvidence) -> str:
    """旧口径靠通用名顶命时的提示串（无此类命中则为空串）。"""
    hits = _unattributable_name_hits(rel, definitions, ev)
    if not hits:
        return ""
    rendered = "、".join(f"{n}({c})" for n, c in sorted(hits.items()))
    return "；旧口径曾靠这些通用名顶命（不可归因，请复核有无动态派发）：" + rendered


def _is_dead_module(rel: str) -> bool:
    """该路径是否应被报成 A 类零读者模块。"""
    return rel not in ALLOWLIST and rel not in KNOWN_DEAD_MODULES


def _dead_module_finding(rel: str, definitions: list[str], ev: ReaderEvidence) -> Finding:
    return Finding(
        kind="dead_module",
        path=rel,
        detail=(
            f"{len(definitions)} 个公开符号在 src/ 内没有任何可归因读者"
            "（无 import 证据、无唯一符号引用、非进程入口）——"
            "tests/ 在替它维持生命体征"
            f"{_dead_module_hint(rel, definitions, ev)}"
        ),
    )


def _dead_symbol_finding(rel: str, name: str) -> Finding:
    return Finding(
        kind="dead_symbol",
        path=rel,
        symbol=name,
        detail="同模块其它符号仍有 src/ 读者，但本符号零引用（仅供人工复查）",
    )


def _dead_symbols_of(
    rel: str, definitions: list[str], ev: ReaderEvidence, test_tokens: set[str]
) -> list[Finding]:
    """模块还在用 ⇒ 下钻到符号粒度（各符号**分别**统计，避免互相顶替）。"""
    counts = _src_symbol_reference_counts(rel, definitions, ev)
    return [
        _dead_symbol_finding(rel, name)
        for name in definitions
        if counts[name] == 0 and name in test_tokens and f"{rel}::{name}" not in ALLOWLIST
    ]


def _audited_definitions(rel: str, test_tokens: set[str]) -> list[str]:
    """该模块参与判定的公开符号面；不该参与判定时返回空。

    只判定"被测试引用过"的模块：测试从没碰过的模块由覆盖率与 ruff F401 管。
    """
    definitions = _dead_module_candidate(rel)
    if not definitions:
        return []
    return definitions if any(name in test_tokens for name in definitions) else []


def _scan_one_module(
    rel: str, definitions: list[str], ev: ReaderEvidence, test_tokens: set[str]
) -> tuple[Finding | None, list[Finding]]:
    """判定单个模块；返回 (A 类发现 或 None, B 类发现列表)。"""
    if _module_reader_reason(rel, definitions, ev) is not None:
        return None, _dead_symbols_of(rel, definitions, ev, test_tokens)
    if _is_dead_module(rel):
        return _dead_module_finding(rel, definitions, ev), []
    return None, []


def scan_dead_modules(test_tokens: set[str]) -> tuple[list[Finding], list[Finding]]:
    """返回 (A 类零读者模块, B 类模块内零引用符号)。

    先整体判模块：整块没人用 ⇒ A 类（不列符号，因为"整块删/接线"才是可执行的动作）。
    模块整体还在用 ⇒ 再看有没有**没删干净的残留符号**，列成 B 类。
    """
    dead_modules: list[Finding] = []
    dead_symbols: list[Finding] = []
    ev = _collect_reader_evidence()

    for rel in _src_py_files():
        definitions = _audited_definitions(rel, test_tokens)
        if not definitions:
            continue
        module_finding, symbol_findings = _scan_one_module(rel, definitions, ev, test_tokens)
        if module_finding is not None:
            dead_modules.append(module_finding)
        dead_symbols.extend(symbol_findings)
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


def _import_roots(node: ast.AST) -> set[str]:
    """一条 import 语句引入的顶层模块名。"""
    if isinstance(node, ast.Import):
        return {alias.name.split(".")[0] for alias in node.names}
    if isinstance(node, ast.ImportFrom) and node.module:
        return {node.module.split(".")[0]}
    return set()


def _imported_modules() -> set[str]:
    """src/ 与 scripts/ 里 import 过的顶层模块名（含 `from X import Y` 的 X）。"""
    modules: set[str] = set()
    for rel in _git_ls_files("scripts/*.py", "scripts/**/*.py") + _src_py_files():
        for node in ast.walk(_tree(rel)):
            modules |= _import_roots(node)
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


def _still_dead_entry(path: str, test_tokens: set[str], ev: ReaderEvidence) -> bool:
    """登记表里的某一条是否仍是零读者。"""
    if not (REPO_ROOT / path).is_file():
        return False  # 文件已被删除 ⇒ 该条目陈旧，由 stale 分支报出
    definitions = _public_definitions(path)
    if not any(name in test_tokens for name in definitions):
        return False
    return _module_reader_reason(path, definitions, ev) is None


def _known_modules_still_dead(test_tokens: set[str]) -> set[str]:
    """登记表里那些**本次扫描仍判定为零读者**的路径（未处置的存量）。"""
    ev = _collect_reader_evidence()
    return {path for path in KNOWN_DEAD_MODULES if _still_dead_entry(path, test_tokens, ev)}


def _section(title: str, body: list[str]) -> list[str]:
    """一段报告：标题 + 缩进正文；正文为空则整段省略。"""
    return [title, *(f"  {line}" for line in body)] if body else []


def _dead_module_block(result: ScanResult) -> list[str]:
    if not result.dead_modules:
        return []
    body = [f"{f.path}  — {f.detail}" for f in result.dead_modules]
    return _section("== A 类：**新增**零读者模块（判定为红，必须当场处置）==", body)


def _stale_block(result: ScanResult) -> list[str]:
    if not result.stale_known_modules:
        return []
    body = [f"{path}  — 请从清单删除该条目" for path in result.stale_known_modules]
    return _section("== 陈旧记账：已处置但仍登记在 KNOWN_DEAD_MODULES（判定为红）==", body)


def _dead_symbol_block(result: ScanResult) -> list[str]:
    if not result.dead_symbols:
        return []
    title = (
        f"== B 类：模块内零引用公开符号（{len(result.dead_symbols)} 条，仅供人工复查，不判红）=="
    )
    return _section(title, [f"{f.path}::{f.symbol}" for f in result.dead_symbols])


def _orphan_block(result: ScanResult) -> list[str]:
    if not result.orphan_scripts:
        return []
    body = [f"{f.path}  — {f.detail}" for f in result.orphan_scripts]
    return _section("== C 类：零引用根目录脚本（#34；仅报告，由 exclude 锁负责）==", body)


def _ledger_line(result: ScanResult) -> str:
    return (
        f"存量账（KNOWN_DEAD_MODULES）：{len(result.known_dead_modules)} / "
        f"上限 {_MAX_KNOWN_DEAD_MODULES}（只减不增）"
    )


def _render(result: ScanResult) -> str:
    lines = [
        *_dead_module_block(result),
        *_stale_block(result),
        *_dead_symbol_block(result),
        *_orphan_block(result),
        "",
        _ledger_line(result),
    ]
    if not result.dead_modules and not result.stale_known_modules:
        lines.append("✅ 无新增零读者模块，存量账无陈旧条目")
    return "\n".join(lines)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="零读者资产扫描（#43 根治口径 / #34）")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    parser.add_argument(
        "--allow-findings",
        action="store_true",
        help="只报告，不因存量而退出 1（仅供人工盘点使用，门禁用默认行为）",
    )
    return parser


def _result_json(result: ScanResult) -> str:
    """扫描结果的机器可读形态（`--json`）。"""
    payload = {
        "findings": [f.as_dict() for f in result.findings],
        "blocking": [f.as_dict() for f in result.blocking],
        "new_dead_module_count": len(result.dead_modules),
        "dead_symbol_count": len(result.dead_symbols),
        "orphan_root_script_count": len(result.orphan_scripts),
        "known_dead_modules": result.known_dead_modules,
        "known_dead_module_limit": _MAX_KNOWN_DEAD_MODULES,
        "stale_known_modules": result.stale_known_modules,
        "allowlist_size": len(ALLOWLIST),
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    result = scan()
    print(_result_json(result) if args.json else _render(result))
    return 1 if result.blocking and not args.allow_findings else 0


if __name__ == "__main__":
    sys.exit(main())
