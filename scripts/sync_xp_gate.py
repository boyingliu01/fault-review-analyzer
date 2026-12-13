"""把"仓库口径的门禁文件"与"本机实际在执行的那一份"之间的漂移变成**可判假**的检查。

背景（issue #45 / #53，2026-09-30 实测）：xp-gate 的适配器解析顺序是
`global flat → global nested → project`，即 `~/.config/xp-gate/{adapters,hooks}/…` **优先于**
本仓库的 `githooks/`。于是"改了仓库的 gate-8.sh"在本机等于没改；而 npm 包
`@boyingliu01/xp-gate` 升级或 `xp-gate setup-global` 会把全局层覆盖回旧版（旧版带
`gitleaks git --pre-commit` 这条假门禁）。此前这一步只能靠人肉 diff，文档里写的是叙述而非判据。

用法：
    python scripts/sync_xp_gate.py --check    # 只读：有漂移/钩子不可达即 exit 1
    python scripts/sync_xp_gate.py --sync     # 备份后把仓库版覆盖到全局层各副本

本脚本**不改 git config**：钩子不可达时只打印修复命令，由人执行。
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

# Windows 中文环境的默认 stdio 编码是 cp936；本脚本会打印 ✅/❌/emoji，
# 不切 UTF-8 会在打印处 UnicodeEncodeError（与用哪个 shell 无关）。
for _std_stream in (sys.stdout, sys.stderr):
    _reconfigure = getattr(_std_stream, "reconfigure", None)
    if _reconfigure is not None:
        _reconfigure(encoding="utf-8", errors="replace")

# 仓库里可信的那一份 → 全局层里按文件名找到的所有副本
TRACKED_FILES: dict[str, Path] = {
    "gate-8.sh": Path("githooks/gate-8.sh"),
    "python.sh": Path("githooks/adapters/python.sh"),
}

# 上游拥有制（2026-10-21 加）：这些文件的内容归 xp-gate 上游所有，本仓副本是**旧版遗迹**。
# 实测：gate-8.sh 仓库 3975 B（无 #499）← 全局 6712 B（有 #499）；
#       python.sh 仓库 6969 B（无 _mypy_target_usable）← 全局 13081 B（有 #513）。
#
# 纯字节比对在这里会产出假红，而假红的常规处置是 `--sync`，等于把本仓旧版覆盖到上游
# 新版上、静默回滚 #499/#513。但**也不能**直接豁免比对：那会让"陈旧副本/换布局的野外
# 副本/部分同步"三类真实故障全部失明（tests/scripts/test_sync_xp_gate.py 有 5 条锁守着）。
#
# 故判据取**上游修复标记**：缺任一 ⇒ 判红（比发布版旧或被覆盖过）。标记是可判假的行为
# 符号，不是文件大小或文案（大不等于新）。实测可区分性：仓库旧版 0 次、全局新版 ≥1 次。
# 这三类故障本质是同一件事——"手里那份不是上游当前那份"——所以一条标记判据同时覆盖它们。
_UPSTREAM_OWNED: dict[str, tuple[str, ...]] = {
    # #499：gitleaks 非 0/1 退出必须 fail-closed。标记取**代码符号** `GITLEAKS_EXIT`，
    # 不取 `#499` —— 后者在上游文件里只出现在注释中，而本判据按设计只看非注释行
    # （否则本仓说明文字提一句编号就会被当成"修复存在"）。实测可区分性：
    # 本仓旧版 0 次、全局 0.30.5 版 4 次。
    "gate-8.sh": ("GITLEAKS_EXIT",),
    # #513：mypy scope 目录需真含 .py，否则对 TS 仓库恒 exit 2。函数名即修复本体。
    "python.sh": ("_mypy_target_usable",),
}
# 预期放置位置（flat + nested 两套都算副本）。**只是预期，不是枚举边界** ——
# 真正的枚举见 discover_copies() 的 rglob：npm 换目录时会把新布局里的陈旧副本一并抓到。
GLOBAL_SUBDIRS: tuple[str, ...] = ("adapters", "adapters/adapters", "hooks", "hooks/adapters")

# 钩子体（pre-commit）本身在仓库里**没有**对应副本，因此无法用 TRACKED_FILES 比对；
# 而 npm 升级或 `xp-gate setup-global` 恰好会把它覆盖回旧版。旧版 python 覆盖率分支写作
# `COVERAGE_PERCENT=$(coverage report … | grep -o '[0-9]*%')`，而 `--format=total` 输出的是
# **裸数字**（"89"），该 grep 永不匹配 ⇒ issue #45 的 `"coverage": "N/A"` 仍判绿。
# 这里不比对全文（125KB 外部文件、逐行比对无意义），只断言"已知病灶没有被写回来"。
# 判据只看赋值语句：修复说明的注释里合法地出现了同一个字符串。
# ⚠️ 这是**单版本 canary**（对准 npm 包 0.19.3 的确切字节）：上游若换写法（改变量名、
# 用双引号、加续行反斜杠），本判据会静默失配。`xp-gate` 升级后必须人工复核一次钩子体，
# 不能只信 --check 绿。
_KNOWN_BAD_COVERAGE_RE = re.compile(r"COVERAGE_PERCENT=\$\(.*grep -o '\[0-9\]\*%'")

# 反向断言（issue #45 AC2，2026-10-02 加）：上面那条只防"旧病灶被写回来"，
# 防不住"新修复被抹掉"。npm 升级/setup-global 若把钩子体换成**既没有旧 grep 病灶、
# 也没有 fail-closed** 的版本（例如上游改了变量名或干脆回到"仅警告"），
# _KNOWN_BAD_COVERAGE_RE 不会命中 ⇒ --check 假绿，而 #45 AC2 已静默回退。
# 故此处再断言"未知覆盖率必须判红"这条行为标记仍在。
# 判据取 echo 行的语义文本（不是行号、不是整段比对），上游改缩进/改变量名仍能命中。
_FAILCLOSED_MARKER_RE = re.compile(r"BLOCKED\s*-\s*Could not determine Python coverage percentage")

# "该钩子体确实在核 Python 覆盖率"的判据（用于决定要不要要求上面那条 fail-closed 标记）。
# 两条任一命中即认为该分支存在：
#   ① 语言分派写到了 python 分支（`"python")` 形态，容忍引号/空格差异）；
#   ② 直接调用了 coverage 取值命令（`coverage report --format=total`）。
# 之所以不直接找 `COVERAGE_PERCENT=`：上游可能改变量名，那样会把"存在该分支"误判成"不存在"，
# 于是静默跳过断言 —— 又变回假绿。
_PYTHON_COVERAGE_BRANCH_RE = re.compile(r"""["']python["']\s*\)""")
_PY_COV_INVOCATION_RE = re.compile(r"coverage\s+report\b")

# 钩子 source 一个 lib 脚本的两种写法（`source X` / `source_gate_lib X`）。
# 路径里允许 `$VAR` 与 `${VAR}` 之外的展开吗？不允许——没法静态求值。
# 钩子对 lib 的引用实际都是 `"${AUDIT_SCRIPT_DIR}/lib/x.sh"` 形态，故把
# 变量前缀归一成 hooks 目录后再判，见 _sourced_lib_lines 与 _HOOK_VAR_PREFIX_RE。
_SOURCED_LIB_RE = re.compile(
    r"""(?:source|source_gate_lib)\s+["']?(?P<path>[^"'\s]+lib/[^"'\s]+)["']?"""
)
# `${AUDIT_SCRIPT_DIR}/lib/x.sh` 的前缀：一个 shell 变量引用（`${X}` 或 `$X`）+ 可选 `/`。
# 只接受"变量紧跟 lib 段"这一种形态，不做通用展开。
_HOOK_VAR_PREFIX_RE = re.compile(r"^\$\{[A-Za-z_][A-Za-z0-9_]*\}/?|^\$[A-Za-z_][A-Za-z0-9_]*/?")

# 病灶（issue #58，2026-10-06 加）：钩子体的 mypy 分支把**本次变更的每个 `.py` 文件**逐个喂给
# mypy，而仓库声明的类型门禁口径只有 `mypy src/` + `mypy scripts/`（`.github/workflows/ci.yml`
# 的 type job 与 `githooks/adapters/python.sh::run_static_analysis` 逐字同口径）。
# 后果不是"多扫了几个文件"，而是**改 tests/ 就提交不了**：`tests/` 从未被声明进 mypy 面
# （`pyproject.toml` 的 `[tool.mypy] exclude` 注释原文「CI 从不跑 `mypy tests/`」），
# 且该目录本身有既有 error（实测 unused-ignore 等）。2026-10-06 提交 #64 时实测被
# `❌ BLOCKED - MYPI TYPE ERRORS detected` 拦住，5 条全是 `tests/` 里在 HEAD 上逐字存在的
# unused-ignore —— 同一时刻 `mypy src/` 与 `mypy scripts/` 各自 exit 0。
# 适配器那份早在 2026-10-01 就按 CI 口径修好了（`tests/test_gate_mypy_scope.py` 锁着），
# **npm 包里并列存在的第二份实现没被同步** ⇒ 本条判据补的是钩子体这一面。
# 判据取"文件清单来路"这个事实，而不是 npm 0.19.3 的确切字节：
#   ① 变量赋值来自变更清单（`CHANGED_FILES` / `STAGED_FILES` / `git diff` / `git ls-files`）且取 `.py`；
#   ② 该变量被 mypy 消费；或变量名自身就是"给 mypy 的文件清单"这一形态（上游改名也能命中）。
_CHANGED_FILES_ASSIGN_RE = re.compile(
    r"(?P<var>[A-Za-z_]\w*)=\$\(.*?"
    r"(?:\bCHANGED_FILES\b|\bSTAGED_FILES\b|git[ -]diff|git ls-files)"
    r".*?\.py",
    re.IGNORECASE,
)
# 一个 mypy 调用：小写 `mypy` 作为独立词（`$PY_MYPY_FILES` 里的 `MYPY` 不会误判成调用），
# args 捕获到行尾；真正的病灶判据只看 args 里出现了什么。
_MYPY_COMMAND_RE = re.compile(r"(?<![A-Za-z0-9_.$-])mypy\s+(?P<args>[^\n]*)")
_VARIABLE_USE_RE = re.compile(r"\$\{?(?P<name>[A-Za-z_]\w*)")
# "这变量是给 mypy 的文件清单"这一命名形态（覆盖 `PY_MYPY_FILES` 改名成 `MYPY_TARGETS` 等）。
_PER_FILE_LIST_NAME_RE = re.compile(
    r"[a-z0-9_]*mypy[a-z0-9_]*(?:files|paths|targets|target|srcs)[a-z0-9_]*"
)
# `mypy .`（裸点）——#58 的同族另一形态：`.` 的扫描面从未被仓库声明过。
_MYPY_BARE_DOT_RE = re.compile(r"(?:^|\s)(?:-\S+\s+)*\.(?=\s|$|[;&|])")
# 第三形态（2026-10-09 实测补盲区）：npm 0.19.5+ 把"变更清单 → 数组"改写成 while-read
# 循环（变量名 MYPY_ARGS），两个旧信号都打空——赋值不是 `$(...)` 形态（信号①失明），
# 变量名不含 files/targets 等词（信号②失明）。但循环终点的 `done <<< "$CHANGED_FILES"`
# 是稳定的结构事实。判据：该行出现 ⇒ 回看窗口内被 `(+=)` 填充的数组名，
# 与 mypy 调用 args 里的变量引用交叉即判红（回看窗口见 _ARRAY_LOOP_LOOKBACK）。
_ARRAY_LOOP_FEED_RE = re.compile(r"done\s*<<<\s*[\"']?\$\{?(?:CHANGED_FILES|STAGED_FILES)\b")
_ARRAY_APPEND_RE = re.compile(r"(?P<var>[A-Za-z_]\w*)\+?=\(")
#: 回看窗口：真实病灶循环 5 行（赋值/case/追加/esac/done），取 2 倍余量。
#: 调大只会提高抓到数组名的概率，潜在误收的代价被第二步交叉检查
#: （该变量必须出现在 mypy args 里）兜住，故宁大勿小。
_ARRAY_LOOP_LOOKBACK = 10


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _live_lines(path: Path) -> str:
    """读文件并去掉注释行；读不出来返回空串（无法判定 ≠ 有问题）。"""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))


def _missing_upstream_markers(name: str, copy_path: Path) -> list[str]:
    """上游拥有层：返回该副本**缺失**的上游修复标记（空列表 = 没问题）。

    只看非注释行：本仓说明文字会合法提到这些编号，注释里出现不算修复存在。
    读不出来时返回 [] —— 无法判定 ≠ 有问题。
    """
    markers = _UPSTREAM_OWNED.get(name, ())
    live = _live_lines(copy_path)
    return [m for m in markers if m not in live]


def default_home_config() -> Path:
    return Path.home() / ".config" / "xp-gate"


def _is_backup_noise(candidate: Path, backup_root: Path) -> bool:
    """`backup/` 子树是本脚本自己写的历史副本，比对它会把"已同步"判成漂移。"""
    return _is_under(candidate, backup_root)


def _copies_of_name(name: str, home_config: Path, backup_root: Path) -> list[tuple[str, Path]]:
    """某个文件名在全局层里的全部真实副本（排除 backup/ 子树）。"""
    return [
        (name, candidate)
        for candidate in sorted(home_config.rglob(name))
        if candidate.is_file() and not _is_backup_noise(candidate, backup_root)
    ]


def global_copies(home_config: Path) -> list[tuple[str, Path]]:
    """枚举全局层里**实际存在**的仓库口径副本（含预期之外的新布局）。

    用 rglob 而不是只走 GLOBAL_SUBDIRS，是为了堵住两条假绿路径（Delphi R2 B-1）：
    ① npm 升级换了目录布局 ⇒ 陈旧副本落在登记位置之外，按登记表枚举就永远看不见它；
    ② 只列"已存在的副本"⇒ 某个登记位置缺失时既不报红也永不被 --sync 补建，复验却仍绿。
    """
    if not home_config.is_dir():
        return []
    backup_root = home_config / "backup"
    found: list[tuple[str, Path]] = []
    for name in TRACKED_FILES:
        found.extend(_copies_of_name(name, home_config, backup_root))
    return found


def registered_paths(home_config: Path) -> list[tuple[str, Path]]:
    """GLOBAL_SUBDIRS 里应存在的位置（父目录已在 = xp-gate 确实用到该目录）。"""
    out: list[tuple[str, Path]] = []
    for name in TRACKED_FILES:
        for sub in GLOBAL_SUBDIRS:
            target = home_config / sub / name
            if target.is_file() or target.parent.is_dir():
                out.append((name, target))
    return out


def _is_under(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except (ValueError, OSError):
        return False
    return True


def _query_git_hooks_path(repo_root: Path) -> str:
    proc = subprocess.run(
        ["git", "rev-parse", "--git-path", "hooks"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        return ""
    return proc.stdout.strip()


def _hooks_dir_problems(hooks: Path) -> list[str]:
    if not hooks.is_dir():
        return [f"钩子目录不存在：{hooks}（git 对此不报错，只是静默找不到钩子）"]
    if not (hooks / "pre-commit").is_file():
        return [f"钩子目录里没有 pre-commit：{hooks}"]
    return []


def effective_hooks_dir(repo_root: Path) -> tuple[Path, list[str]]:
    """git 真正去找钩子的目录，以及"为什么不可达"的原因列表。"""
    raw = _query_git_hooks_path(repo_root)
    if not raw:
        return Path(), ["无法解析 git hooks 目录（git rev-parse --git-path hooks 失败）"]
    hooks = Path(raw)
    if not hooks.is_absolute():
        hooks = repo_root / hooks
    return hooks, _hooks_dir_problems(hooks)


_MYPY_PER_FILE_HINT = (
    "——仓库声明的类型门禁口径只有 `mypy src/` + `mypy scripts/`"
    "（CI type job 与 githooks/adapters/python.sh::run_static_analysis 同口径），"
    "而 tests/ 从未在内（[tool.mypy] exclude 注释：「CI 从不跑 mypy tests/」）"
    "⇒ 任何改到 tests/** 的提交都会被一条 CI 从不执行的判据拦住（issue #58）。"
    "本脚本不改全局层：该分支应在上游 @boyingliu01/xp-gate 里复用适配器函数，"
    "本地复核判据 = 干净树上 `mypy src/` 与 `mypy scripts/` 各自 exit 0，"
    "而 `mypy <某个 tests/ 文件>` 红不代表门禁红。"
)

_MYPY_BARE_DOT_HINT = (
    "——`.` 会递归扫到 [tool.ruff] exclude 已声明为历史产物的根目录脚本与 tests/，"
    "实测 87 条 error 而 `mypy src/`/`mypy scripts/` 各自 exit 0 "
    "⇒ 钩子恒红且与本仓任何真实缺陷无关（issue #58 同族，"
    "适配器那份由 tests/test_gate_mypy_scope.py 锁住）。"
)


def _array_loop_vars(live_lines: list[str]) -> set[str]:
    """第三形态（#58 数组循环）：`done <<< "$CHANGED_FILES"` ⇒ 回看窗口内的数组填充名。"""
    found: set[str] = set()
    for idx, line in enumerate(live_lines):
        if not _ARRAY_LOOP_FEED_RE.search(line):
            continue
        window = live_lines[max(0, idx - _ARRAY_LOOP_LOOKBACK) : idx]
        for back in window:
            for match in _ARRAY_APPEND_RE.finditer(back):
                found.add(match.group("var").lower())
    return found


def _collect_dynamic_mypy_vars(live_lines: list[str]) -> set[str]:
    """找出"来自变更清单"的变量名（信号①的两形态 + 第三形态）。"""
    dynamic: set[str] = set()
    for line in live_lines:
        for match in _CHANGED_FILES_ASSIGN_RE.finditer(line):
            dynamic.add(match.group("var").lower())
    return dynamic | _array_loop_vars(live_lines)


def _is_per_file_mypy_arg(arg_name: str, dynamic_vars: set[str]) -> bool:
    """该 mypy 实参是不是"按变更文件逐个跑"（病灶）形态。"""
    lowered = arg_name.lower()
    return lowered in dynamic_vars or bool(_PER_FILE_LIST_NAME_RE.fullmatch(lowered))


def _mypy_call_problems(body: Path, line: str, dynamic_vars: set[str]) -> list[str]:
    """单条 mypy 调用行的病灶判定（两种形态各一条消息）。"""
    call = _MYPY_COMMAND_RE.search(line)
    if call is None:
        return []
    args = call.group("args")
    messages: list[str] = []
    if any(
        _is_per_file_mypy_arg(use.group("name"), dynamic_vars)
        for use in _VARIABLE_USE_RE.finditer(args)
    ):
        messages.append(
            f"钩子体的 mypy 分支退回按变更文件逐个跑（{body}）：{line.strip()[:120]} "
            + _MYPY_PER_FILE_HINT
        )
    if _MYPY_BARE_DOT_RE.search(args):
        messages.append(
            f"钩子体出现 `mypy .`（{body}）：{line.strip()[:120]} " + _MYPY_BARE_DOT_HINT
        )
    return messages


def _mypy_scope_problems(body: Path, live_lines: list[str]) -> list[str]:
    """钩子体的 mypy 扫描面必须等于仓库声明口径（`mypy src/` + `mypy scripts/`）。

    两种病灶形态都要红（issue #58）：①把"本次变更的 .py 清单"喂给 mypy（`tests/` 因此在面内，
    改测试就提交不了）；②`mypy .`（扫描面从未被声明过，实测恒红）。
    合法形态一律不得红：委托给适配器（钩子里压根没有 mypy 调用）、直接跑声明口径、
    以及没有 mypy 分支的极简钩子 —— 后两条是"第三向"锁的意义所在：
    判据若把合法委托也判红，人就会给它加 `|| true`，那正是本仓在清理的摆设检查生成机制。
    """
    dynamic_vars = _collect_dynamic_mypy_vars(live_lines)
    messages: list[str] = []
    for line in live_lines:
        messages.extend(_mypy_call_problems(body, line, dynamic_vars))
    return messages


def _resolve_lib_path(raw: str, hooks_dir: Path) -> Path | None:
    """把钩子里的 lib 路径解析成绝对路径；不可解析返回 None。"""
    stripped = _HOOK_VAR_PREFIX_RE.sub("", raw)
    candidate = Path(stripped)
    if not candidate.is_absolute():
        candidate = hooks_dir / candidate
    try:
        return candidate.resolve()
    except OSError:
        return None


def _readable_lib(resolved: Path | None, lib_dir: Path, seen: set[Path]) -> Path | None:
    """该 source 目标是否值得读取（在 lib/ 下、存在、且未读过）；是则登记并返回。"""
    if resolved is None or resolved in seen:
        return None
    if not _is_under(resolved, lib_dir) or not resolved.is_file():
        return None
    seen.add(resolved)
    return resolved


def _non_comment_lines(path: Path) -> list[str]:
    """文件里的非注释行（注释里提到病灶字符串是允许的，故一律不看注释）。"""
    text = path.read_text(encoding="utf-8", errors="replace")
    return [ln for ln in text.splitlines() if not ln.lstrip().startswith("#")]


def _sourced_libs_in(line: str, hooks_dir: Path, lib_dir: Path, seen: set[Path]) -> list[Path]:
    """单行里 source 到、且值得读取的 lib 文件（按出现顺序，去重）。"""
    libs: list[Path] = []
    for match in _SOURCED_LIB_RE.finditer(line):
        lib = _readable_lib(_resolve_lib_path(match.group("path"), hooks_dir), lib_dir, seen)
        if lib is not None:
            libs.append(lib)
    return libs


def _sourced_lib_lines(body: Path, hooks_dir: Path, body_lines: list[str]) -> list[str]:
    """返回钩子**确实 source 的** lib/*.sh 的非注释行（接在钩子体之后一起判）。

    判据是钩子的 source 语句，不是"目录里有什么"：`source_gate_lib "…/lib/x.sh"`
    与 `source "…/lib/x.sh"` 两种写法都算；语句里没有出现的文件一律不参与判定，
    这样"放个带标记的空壳文件"不能把判据糊弄过去。

    ⚠️ 钩子里的路径是 `"${AUDIT_SCRIPT_DIR}/lib/x.sh"` 形态（变量 + lib 段）。本函数
    只接受以 `${VAR}` / `$VAR` 开头、且 lib 段紧跟其后的写法，把变量整体替换成 hooks
    目录后再解析——不做通用 shell 展开（那等于在检查脚本里跑 shell）。
    """
    lib_dir = (hooks_dir / "lib").resolve()
    out: list[str] = []
    seen: set[Path] = set()
    for line in body_lines:
        for lib in _sourced_libs_in(line, hooks_dir, lib_dir, seen):
            out.extend(_non_comment_lines(lib))
    return out


def _has_python_coverage_branch(live_lines: list[str]) -> bool:
    """ "该钩子体确实在核 Python 覆盖率"这个事实（决定要不要要求 fail-closed 标记）。

    两条任一命中即认为该分支存在：
      ① 语言分派写到了 python 分支（`"python")` 形态，容忍引号/空格差异）；
      ② 直接调用了 coverage 取值命令（`coverage report --format=total`）。
    之所以不直接找 `COVERAGE_PERCENT=`：上游可能改变量名，那样会把"存在该分支"误判成
    "不存在"，于是静默跳过断言 —— 又变回假绿。
    """
    return any(
        _PYTHON_COVERAGE_BRANCH_RE.search(ln) or _PY_COV_INVOCATION_RE.search(ln)
        for ln in live_lines
    )


_FAILCLOSED_HINT = (
    "钩子体在核 Python 覆盖率，但未找到 "
    "'BLOCKED - Could not determine Python coverage percentage' 这条生效断言。"
    "若上游升级把该修复抹掉（且未带回旧 grep 病灶），覆盖率会退回"
    "'⚠️ 警告后判绿' ⇒ 复验判据：删掉 .coverage 后门禁必须非零退出。"
    "修复动作：运行 python scripts/patch_xp_gate_hooks.py --apply 重放该修复。"
)


def _known_bad_problems(body: Path, live_lines: list[str]) -> list[str]:
    """旧病灶（覆盖率 grep 写成 `[0-9]*%`）必须不在。"""
    return [
        f"钩子体的覆盖率解析退回已知病灶（{body}）：{line.strip()[:120]} "
        "——`--format=total` 输出裸数字，该 grep 永不匹配（issue #45 的 coverage N/A 假绿）"
        for line in live_lines
        if _KNOWN_BAD_COVERAGE_RE.search(line)
    ]


def _failclosed_problems(body: Path, live_lines: list[str]) -> list[str]:
    """新修复（解析不到覆盖率必须 fail-closed）必须在。

    ⚠️ 只有当钩子体**确实含 Python 覆盖率分支**时才要求该标记。否则会误伤两类合法形态：
    ①该语言无关的极简/桩钩子；②上游把整个 Python 覆盖率分支删掉。判据取"有没有在核
    Python 覆盖率"这个事实，而不是"有没有我们这句文案"。
    """
    if not _has_python_coverage_branch(live_lines):
        return []
    if any(_FAILCLOSED_MARKER_RE.search(ln) for ln in live_lines):
        return []
    return [f"钩子体缺少 #45 AC2 的 fail-closed 标记（{body}）：" + _FAILCLOSED_HINT]


def _coverage_branch_problems(body: Path, live_lines: list[str]) -> list[str]:
    """旧病灶必须不在 + 新修复必须在（issue #45 与 AC2）。"""
    return _known_bad_problems(body, live_lines) + _failclosed_problems(body, live_lines)


def hook_body_problems(hooks_dir: Path) -> list[str]:
    """钩子体不可读时返回空（无法判定 ≠ 有问题）；能读到时做**双向**断言。

    旧病灶（覆盖率 grep 写成 `[0-9]*%` 而 `--format=total` 输出裸数字）必须**不在**；
    新修复（解析不到覆盖率必须 fail-closed）必须**在**。只做前者会漏掉
    "上游把修复整段抹掉、且不带旧病灶"的情形 ⇒ --check 假绿而 #45 AC2 已回退。
    """
    body = hooks_dir / "pre-commit"
    if not body.is_file():
        return []
    # 注释里提到病灶字符串是允许的（本仓的说明文字就是这么写的），故只看未注释的行。
    live_lines = _non_comment_lines(body)
    # **钩子体 ≠ 单个文件**：xp-gate #523 把 Python 覆盖率分支从 `hooks/pre-commit`
    # 搬进了 `hooks/lib/coverage-total.sh`，钩子用 `source_gate_lib` 把它读进来。
    # 只扫 pre-commit 会把"修复就在它 source 的库里"判成"修复被抹掉"——一条**假红**，
    # 而假红的常见处置是手工去改进程里根本不存在的那段代码。
    # 反向约束（不能变成假绿）：只有**钩子确实 source 的** lib 文件才算数。
    # 否则随手丢一个带那句话的 lib/*.sh 就能让检查通过，而真正的覆盖率分支仍旧 fail-open。
    live_lines = live_lines + _sourced_lib_lines(body, hooks_dir, live_lines)
    messages = _coverage_branch_problems(body, live_lines)
    messages.extend(_mypy_scope_problems(body, live_lines))
    return messages


def _copy_label(target: Path, home_config: Path) -> str:
    """副本在登记位置内 → "全局副本"；否则 → "未登记位置的副本"。"""
    registered = target.parent.relative_to(home_config).as_posix() in GLOBAL_SUBDIRS
    return "全局副本" if registered else "未登记位置的副本"


def _upstream_copy_problem(name: str, source: Path, target: Path, label: str) -> str | None:
    """上游拥有层的副本判定（无问题返回 None）。

    **和仓库副本逐字节相同**永远是绿的（那样"同步"这个前提成立），所以测试里
    "仓库内容装满全局层 = 零漂移"的契约不变。不同的情形才需要判断方向：可能是正常
    升级（全局更新，绿），也可能是陈旧/被覆盖（缺上游修复标记，红）。判据取后者，
    因为它可判假，而"更大"不是证据 —— 大不等于新。
    """
    if _sha256(source) == _sha256(target):
        return None
    missing = _missing_upstream_markers(name, target)
    if not missing:
        return None
    return (
        f"上游修复缺失（{label}）：{target} 未包含 {missing}"
        "——该副本比 xp-gate 发布版更旧，或被旧版覆盖过；"
        "修复动作：重新安装 xp-gate，**不要**用 --sync 推本仓旧副本"
    )


def _local_copy_problem(source: Path, target: Path, label: str) -> str | None:
    """仓库口径文件的副本判定：字节不同即漂移。"""
    if _sha256(source) == _sha256(target):
        return None
    return f"内容漂移（{label}）：{target}"


def _existing_copy_problems(repo_root: Path, home_config: Path) -> list[str]:
    """检查全局层里**已存在**的每一份副本。"""
    messages: list[str] = []
    for name, target in global_copies(home_config):
        source = repo_root / TRACKED_FILES[name]
        if not source.is_file():
            messages.append(f"仓库侧缺源文件：{source}")
            continue
        label = _copy_label(target, home_config)
        if name in _UPSTREAM_OWNED:
            problem = _upstream_copy_problem(name, source, target, label)
        else:
            problem = _local_copy_problem(source, target, label)
        if problem:
            messages.append(problem)
    return messages


def _missing_copy_is_reportable(
    name: str, names_with_copies: set[str], global_layer_in_use: bool
) -> bool:
    """登记位置缺副本是否值得报。

    某个名字只要有**一处**副本存在，就说明这套布局确实被 xp-gate 使用，
    其余登记位置缺失即"部分同步"（Delphi R2 B-1 的第二条假绿路径）。
    反过来，全局层零副本且钩子走项目层时不得判红（B-4：那会造一条恒红检查，
    而人对此的标准处置是加 `|| true` —— 正是本仓在清理的"摆设检查"生成机制）。

    上游层额外豁免：它只铺到实际用到的那一处（0.30.x 只往 adapters/）。要求每个登记
    位置都有副本会造出恒红告警。只有该名字**在任何位置都没有副本**时才继续判。
    """
    if not (name in names_with_copies or global_layer_in_use):
        return False
    return not (name in _UPSTREAM_OWNED and name in names_with_copies)


def _missing_copy_entry_problems(name: str, target: Path, repo_root: Path) -> list[str]:
    """单个"登记位置缺副本"的报错消息（可能附带"仓库侧缺源文件"）。"""
    messages = [
        f"登记位置缺副本：{target}（目录在、文件不在 = 部分同步；--sync 会补建，否则会一直假绿）"
    ]
    source = repo_root / TRACKED_FILES[name]
    if not source.is_file():
        messages.append(f"仓库侧缺源文件：{source}")
    return messages


def _absent_registered_paths(
    home_config: Path, seen: set[Path], names_with_copies: set[str], global_layer_in_use: bool
) -> list[tuple[str, Path]]:
    """登记位置里"目录在、文件不在"的那些（已按可报性过滤）。"""
    return [
        (name, target)
        for name, target in registered_paths(home_config)
        if target not in seen
        and not target.is_file()
        and _missing_copy_is_reportable(name, names_with_copies, global_layer_in_use)
    ]


def _missing_copy_problems(
    repo_root: Path, home_config: Path, global_layer_in_use: bool
) -> list[str]:
    """检查登记位置里**缺失**的副本（部分同步）。"""
    copies = global_copies(home_config)
    absent = _absent_registered_paths(
        home_config, {t for _, t in copies}, {n for n, _ in copies}, global_layer_in_use
    )
    messages: list[str] = []
    for name, target in absent:
        messages.extend(_missing_copy_entry_problems(name, target, repo_root))
    return messages


def find_drift(repo_root: Path, home_config: Path, hooks_dir: Path) -> list[str]:
    """返回漂移描述列表；空列表 = 全局层与仓库口径一致。"""
    global_layer_in_use = _is_under(hooks_dir, home_config)
    messages = _existing_copy_problems(repo_root, home_config)
    messages.extend(_missing_copy_problems(repo_root, home_config, global_layer_in_use))
    if not global_copies(home_config) and global_layer_in_use:
        messages.append(
            f"git 取的钩子目录在全局层内（{hooks_dir}），但全局层找不到任何副本"
            f"（{home_config}）——实际执行的是 npm 包安装的那一层，请确认其内容"
        )
    return messages


def _should_sync_to(name: str, target: Path, names_with_copies: set[str], in_use: bool) -> bool:
    """该登记位置是否需要 --sync 过一遍（缺副本时补建，而不是只处理已有的）。"""
    return target.is_file() or name in names_with_copies or in_use


def _sync_targets(home_config: Path, hooks_dir: Path) -> dict[Path, str]:
    """--sync 要处理的全部（副本路径 → 文件口径名）。"""
    copies = global_copies(home_config)
    names_with_copies = {name for name, _ in copies}
    in_use = _is_under(hooks_dir, home_config)
    targets: dict[Path, str] = {target: name for name, target in copies}
    for name, target in registered_paths(home_config):
        if _should_sync_to(name, target, names_with_copies, in_use):
            targets.setdefault(target, name)
    return targets


def _skip_upstream_owned(name: str, target: Path) -> str | None:
    """上游拥有层永不覆盖：返回动作描述（跳过原因），无副本时返回 "" 表示静默跳过。"""
    if target.is_file():
        missing = _missing_upstream_markers(name, target)
        if not missing:
            return None
        return (
            f"跳过 {target}：缺上游标记 {missing}，请重新安装 xp-gate"
            "（用本仓旧副本覆盖会回滚上游修复）"
        )
    return f"跳过 {target}：上游未安装该文件，本仓副本是旧版，不补建"


def _overwrite_with_backup(
    source: Path, target: Path, home_config: Path, backup_root: Path
) -> list[str]:
    """备份后覆盖；返回动作描述列表（空 = 无需动作）。"""
    if target.is_file() and _sha256(source) == _sha256(target):
        return []
    actions: list[str] = []
    if target.is_file():
        backup = backup_root / target.relative_to(home_config)
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(target, backup)
        actions.append(f"备份 {target} → {backup}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    actions.append(f"覆盖 {target} ← {source}")
    return actions


def do_sync(repo_root: Path, home_config: Path, backup_root: Path, hooks_dir: Path) -> list[str]:
    """把仓库版覆盖到每个漂移的全局副本，覆盖前进备份目录。返回已执行的动作。"""
    actions: list[str] = []
    targets = _sync_targets(home_config, hooks_dir)
    for target, name in sorted(targets.items(), key=lambda kv: str(kv[0])):
        if name in _UPSTREAM_OWNED:
            # 上游拥有内容：**绝不**用本仓旧副本覆盖。缺标记时正确动作是重装 xp-gate。
            # 覆盖一次就回滚一次上游修复（#499 / #513），这正是本表存在的原因。
            message = _skip_upstream_owned(name, target)
            if message:
                actions.append(message)
            continue
        source = repo_root / TRACKED_FILES[name]
        if not source.is_file():
            continue
        actions.extend(_overwrite_with_backup(source, target, home_config, backup_root))
    return actions


def _print_check_failure(
    problems: list[str], hook_problems: list[str], body_problems: list[str], hooks_dir: Path
) -> None:
    print("❌ xp-gate 全局层与仓库口径不一致：")
    for line in problems:
        print(f"   - {line}")
    if hook_problems:
        print(f"   钩子目录（git 当前取）：{hooks_dir}")
        print("   修复（需人执行，本脚本不改 git config）：git config --unset core.hooksPath")
    if body_problems:
        print("   钩子体只存在于实际执行的那一份，仓库没有对应副本。")
        print("   修复：python scripts/patch_xp_gate_hooks.py --apply，然后重跑 --check 复验")
    print("   同步副本：python scripts/sync_xp_gate.py --sync")


def _run_check(
    repo_root: Path,
    home_config: Path,
    hooks_dir: Path,
    hook_problems: list[str],
    body_problems: list[str],
) -> int:
    problems = hook_problems + body_problems + find_drift(repo_root, home_config, hooks_dir)
    if problems:
        _print_check_failure(problems, hook_problems, body_problems, hooks_dir)
        return 1
    count = len(global_copies(home_config))
    print(f"✅ xp-gate 全局层与仓库口径一致（{count} 份副本，钩子目录 {hooks_dir}）")
    print(
        "   这只证明**内容**一致；钩子是否真的被 git 执行到，用 git hook run pre-commit 当场判假。"
    )
    return 0


def _print_sync_actions(actions: list[str]) -> None:
    for line in actions:
        print(line)
    if not actions:
        print("无需覆盖：全局层已与仓库口径一致")


def _run_sync(repo_root: Path, home_config: Path, hooks_dir: Path, hook_problems: list[str]) -> int:
    # --sync 只处理内容漂移；钩子不可达属 git 配置层，不在本脚本职权内。
    # datetime.UTC 是 3.11+，而本仓库 requires-python >=3.10 且 CI 矩阵含 3.10
    # （Delphi R2 B-2：用 UTC 会让 --sync 在 3.10 job 上 AttributeError 直接崩）。
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_root = home_config / "backup" / f"auto-{stamp}"
    _print_sync_actions(do_sync(repo_root, home_config, backup_root, hooks_dir))
    if hook_problems:
        for line in hook_problems:
            print(f"⚠️  {line}")
        print(
            "   本脚本不改 git config：请人执行 git config --unset core.hooksPath 后用 --check 复验"
        )
        return 1
    remaining = find_drift(repo_root, home_config, hooks_dir)
    for line in remaining:
        print(f"⚠️  同步后仍不一致：{line}")
    return 1 if remaining else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="只读比对，有漂移即 exit 1")
    mode.add_argument("--sync", action="store_true", help="备份后把仓库版覆盖到全局层")
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--home-config", type=Path, default=default_home_config())
    args = parser.parse_args(argv)

    repo_root: Path = args.repo_root.resolve()
    home_config: Path = args.home_config
    hooks_dir, hook_problems = effective_hooks_dir(repo_root)
    body_problems = hook_body_problems(hooks_dir)
    if args.check:
        return _run_check(repo_root, home_config, hooks_dir, hook_problems, body_problems)
    return _run_sync(repo_root, home_config, hooks_dir, hook_problems)


if __name__ == "__main__":
    sys.exit(main())
