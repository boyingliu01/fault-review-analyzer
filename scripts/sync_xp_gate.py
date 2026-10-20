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

# 仓库里可信的那一份 → 全局层里按文件名找到的所有副本
TRACKED_FILES: dict[str, Path] = {
    "gate-8.sh": Path("githooks/gate-8.sh"),
    "python.sh": Path("githooks/adapters/python.sh"),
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


def default_home_config() -> Path:
    return Path.home() / ".config" / "xp-gate"


def global_copies(home_config: Path) -> list[tuple[str, Path]]:
    """枚举全局层里**实际存在**的仓库口径副本（含预期之外的新布局）。

    用 rglob 而不是只走 GLOBAL_SUBDIRS，是为了堵住两条假绿路径（Delphi R2 B-1）：
    ① npm 升级换了目录布局 ⇒ 陈旧副本落在登记位置之外，按登记表枚举就永远看不见它；
    ② 只列"已存在的副本"⇒ 某个登记位置缺失时既不报红也永不被 --sync 补建，复验却仍绿。
    `backup/` 子树必须排除：那是本脚本自己写的历史副本，比对它会把"已同步"判成漂移。
    """
    if not home_config.is_dir():
        return []
    backup_root = home_config / "backup"
    found: list[tuple[str, Path]] = []
    for name in TRACKED_FILES:
        for candidate in sorted(home_config.rglob(name)):
            if not candidate.is_file():
                continue
            try:
                candidate.relative_to(backup_root)
            except ValueError:
                pass
            else:
                continue
            found.append((name, candidate))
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


def effective_hooks_dir(repo_root: Path) -> tuple[Path, list[str]]:
    """git 真正去找钩子的目录，以及"为什么不可达"的原因列表。"""
    problems: list[str] = []
    proc = subprocess.run(
        ["git", "rev-parse", "--git-path", "hooks"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
    )
    raw = proc.stdout.strip()
    if proc.returncode != 0 or not raw:
        problems.append("无法解析 git hooks 目录（git rev-parse --git-path hooks 失败）")
        return Path(), problems
    hooks = Path(raw)
    if not hooks.is_absolute():
        hooks = repo_root / hooks
    if not hooks.is_dir():
        problems.append(f"钩子目录不存在：{hooks}（git 对此不报错，只是静默找不到钩子）")
    elif not (hooks / "pre-commit").is_file():
        problems.append(f"钩子目录里没有 pre-commit：{hooks}")
    return hooks, problems


def _mypy_scope_problems(body: Path, live_lines: list[str]) -> list[str]:
    """钩子体的 mypy 扫描面必须等于仓库声明口径（`mypy src/` + `mypy scripts/`）。

    两种病灶形态都要红（issue #58）：①把"本次变更的 .py 清单"喂给 mypy（`tests/` 因此在面内，
    改测试就提交不了）；②`mypy .`（扫描面从未被声明过，实测恒红）。
    合法形态一律不得红：委托给适配器（钩子里压根没有 mypy 调用）、直接跑声明口径、
    以及没有 mypy 分支的极简钩子 —— 后两条是"第三向"锁的意义所在：
    判据若把合法委托也判红，人就会给它加 `|| true`，那正是本仓在清理的摆设检查生成机制。
    """
    dynamic_vars: set[str] = set()
    for line in live_lines:
        for match in _CHANGED_FILES_ASSIGN_RE.finditer(line):
            dynamic_vars.add(match.group("var").lower())
    # 第三形态（#58 数组循环）：`done <<< "$CHANGED_FILES"` ⇒ 回看窗口内的数组填充名。
    for idx, line in enumerate(live_lines):
        if _ARRAY_LOOP_FEED_RE.search(line):
            for back in live_lines[max(0, idx - _ARRAY_LOOP_LOOKBACK) : idx]:
                for match in _ARRAY_APPEND_RE.finditer(back):
                    dynamic_vars.add(match.group("var").lower())

    messages: list[str] = []
    for line in live_lines:
        call = _MYPY_COMMAND_RE.search(line)
        if call is None:
            continue
        args = call.group("args")
        for use in _VARIABLE_USE_RE.finditer(args):
            name = use.group("name").lower()
            if name in dynamic_vars or _PER_FILE_LIST_NAME_RE.fullmatch(name):
                messages.append(
                    f"钩子体的 mypy 分支退回按变更文件逐个跑（{body}）：{line.strip()[:120]} "
                    "——仓库声明的类型门禁口径只有 `mypy src/` + `mypy scripts/`"
                    "（CI type job 与 githooks/adapters/python.sh::run_static_analysis 同口径），"
                    "而 tests/ 从未在内（[tool.mypy] exclude 注释：「CI 从不跑 mypy tests/」）"
                    "⇒ 任何改到 tests/** 的提交都会被一条 CI 从不执行的判据拦住（issue #58）。"
                    "本脚本不改全局层：该分支应在上游 @boyingliu01/xp-gate 里复用适配器函数，"
                    "本地复核判据 = 干净树上 `mypy src/` 与 `mypy scripts/` 各自 exit 0，"
                    "而 `mypy <某个 tests/ 文件>` 红不代表门禁红。"
                )
                break
        if _MYPY_BARE_DOT_RE.search(args):
            messages.append(
                f"钩子体出现 `mypy .`（{body}）：{line.strip()[:120]} "
                "——`.` 会递归扫到 [tool.ruff] exclude 已声明为历史产物的根目录脚本与 tests/，"
                "实测 87 条 error 而 `mypy src/`/`mypy scripts/` 各自 exit 0 "
                "⇒ 钩子恒红且与本仓任何真实缺陷无关（issue #58 同族，"
                "适配器那份由 tests/test_gate_mypy_scope.py 锁住）。"
            )
    return messages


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
        for match in _SOURCED_LIB_RE.finditer(line):
            raw = match.group("path")
            # `${AUDIT_SCRIPT_DIR}/lib/x.sh` / `$AUDIT_SCRIPT_DIR/lib/x.sh` → `lib/x.sh`
            raw = _HOOK_VAR_PREFIX_RE.sub("", raw)
            candidate = Path(raw)
            if not candidate.is_absolute():
                candidate = hooks_dir / candidate
            try:
                resolved = candidate.resolve()
            except OSError:
                continue
            if resolved in seen or not _is_under(resolved, lib_dir) or not resolved.is_file():
                continue
            seen.add(resolved)
            library_text = resolved.read_text(encoding="utf-8", errors="replace")
            out.extend(ln for ln in library_text.splitlines() if not ln.lstrip().startswith("#"))
    return out


def hook_body_problems(hooks_dir: Path) -> list[str]:
    """钩子体不可读时返回空（无法判定 ≠ 有问题）；能读到时做**双向**断言。

    旧病灶（覆盖率 grep 写成 `[0-9]*%` 而 `--format=total` 输出裸数字）必须**不在**；
    新修复（解析不到覆盖率必须 fail-closed）必须**在**。只做前者会漏掉
    "上游把修复整段抹掉、且不带旧病灶"的情形 ⇒ --check 假绿而 #45 AC2 已回退。
    """
    body = hooks_dir / "pre-commit"
    if not body.is_file():
        return []
    messages: list[str] = []
    text = body.read_text(encoding="utf-8", errors="replace")
    # 注释里提到病灶字符串是允许的（本仓的说明文字就是这么写的），故只看未注释的行。
    live_lines = [ln for ln in text.splitlines() if not ln.lstrip().startswith("#")]
    # **钩子体 ≠ 单个文件**：xp-gate #523 把 Python 覆盖率分支从 `hooks/pre-commit`
    # 搬进了 `hooks/lib/coverage-total.sh`，钩子用 `source_gate_lib` 把它读进来。
    # 只扫 pre-commit 会把"修复就在它 source 的库里"判成"修复被抹掉"——一条**假红**，
    # 而假红的常见处置是手工去改进程里根本不存在的那段代码。
    # 反向约束（不能变成假绿）：只有**钩子确实 source 的** lib 文件才算数。
    # 否则随手丢一个带那句话的 lib/*.sh 就能让检查通过，而真正的覆盖率分支仍旧 fail-open。
    live_lines = live_lines + _sourced_lib_lines(body, hooks_dir, live_lines)
    for line in live_lines:
        if _KNOWN_BAD_COVERAGE_RE.search(line):
            messages.append(
                f"钩子体的覆盖率解析退回已知病灶（{body}）：{line.strip()[:120]} "
                "——`--format=total` 输出裸数字，该 grep 永不匹配（issue #45 的 coverage N/A 假绿）"
            )
    # ⚠️ 只有当钩子体**确实含 Python 覆盖率分支**时才要求 fail-closed 标记。
    # 否则会误伤两类合法形态：①该语言无关的极简/桩钩子；②上游把整个 Python 覆盖率
    # 分支删掉。判据取"有没有在核 Python 覆盖率"这个事实，而不是"有没有我们这句文案"。
    has_python_coverage_branch = any(
        _PYTHON_COVERAGE_BRANCH_RE.search(ln) or _PY_COV_INVOCATION_RE.search(ln)
        for ln in live_lines
    )
    if has_python_coverage_branch and not any(
        _FAILCLOSED_MARKER_RE.search(ln) for ln in live_lines
    ):
        messages.append(
            f"钩子体缺少 #45 AC2 的 fail-closed 标记（{body}）："
            "钩子体在核 Python 覆盖率，但未找到 "
            "'BLOCKED - Could not determine Python coverage percentage' 这条生效断言。"
            "若上游升级把该修复抹掉（且未带回旧 grep 病灶），覆盖率会退回"
            "'⚠️ 警告后判绿' ⇒ 复验判据：删掉 .coverage 后门禁必须非零退出。"
            "修复动作：人工把该分支改回 fail-closed，或运行 python scripts/sync_xp_gate.py --sync。"
        )
    messages.extend(_mypy_scope_problems(body, live_lines))
    return messages


def find_drift(repo_root: Path, home_config: Path, hooks_dir: Path) -> list[str]:
    """返回漂移描述列表；空列表 = 全局层与仓库口径一致。"""
    messages: list[str] = []
    copies = global_copies(home_config)
    seen: set[Path] = {target for _, target in copies}
    global_layer_in_use = _is_under(hooks_dir, home_config)
    # 某个名字只要有**一处**副本存在，就说明这套布局确实被 xp-gate 使用，
    # 其余登记位置缺失即"部分同步"（Delphi R2 B-1 的第二条假绿路径）。
    # 反过来，全局层零副本且钩子走项目层时不得判红（B-4：那会造一条恒红检查，
    # 而人对此的标准处置是加 `|| true` —— 正是本仓在清理的"摆设检查"生成机制）。
    names_with_copies = {name for name, _ in copies}
    for name, target in copies:
        source = repo_root / TRACKED_FILES[name]
        if not source.is_file():
            messages.append(f"仓库侧缺源文件：{source}")
            continue
        unregistered = target.parent.relative_to(home_config).as_posix() not in GLOBAL_SUBDIRS
        label = "未登记位置的副本" if unregistered else "全局副本"
        if _sha256(source) != _sha256(target):
            messages.append(f"内容漂移（{label}）：{target}")
    for name, target in registered_paths(home_config):
        if target in seen or target.is_file():
            continue
        if not (name in names_with_copies or global_layer_in_use):
            continue
        messages.append(
            f"登记位置缺副本：{target}（目录在、文件不在 = 部分同步；"
            "--sync 会补建，否则会一直假绿）"
        )
        source = repo_root / TRACKED_FILES[name]
        if not source.is_file():
            messages.append(f"仓库侧缺源文件：{source}")
    if not copies and global_layer_in_use:
        messages.append(
            f"git 取的钩子目录在全局层内（{hooks_dir}），但全局层找不到任何副本"
            f"（{home_config}）——实际执行的是 npm 包安装的那一层，请确认其内容"
        )
    return messages


def do_sync(repo_root: Path, home_config: Path, backup_root: Path, hooks_dir: Path) -> list[str]:
    """把仓库版覆盖到每个漂移的全局副本，覆盖前进备份目录。返回已执行的动作。"""
    actions: list[str] = []
    copies = global_copies(home_config)
    names_with_copies = {name for name, _ in copies}
    global_layer_in_use = _is_under(hooks_dir, home_config)
    targets: dict[Path, str] = {}
    for name, target in copies:
        targets[target] = name
    for name, target in registered_paths(home_config):
        if target.is_file() or name in names_with_copies or global_layer_in_use:
            targets.setdefault(target, name)
    for target, name in sorted(targets.items(), key=lambda kv: str(kv[0])):
        source = repo_root / TRACKED_FILES[name]
        if not source.is_file():
            continue
        if target.is_file() and _sha256(source) == _sha256(target):
            continue
        if target.is_file():
            rel = target.relative_to(home_config)
            backup = backup_root / rel
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, backup)
            actions.append(f"备份 {target} → {backup}")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        actions.append(f"覆盖 {target} ← {source}")
    return actions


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
    problems = hook_problems + body_problems + find_drift(repo_root, home_config, hooks_dir)

    if args.check:
        if problems:
            print("❌ xp-gate 全局层与仓库口径不一致：")
            for line in problems:
                print(f"   - {line}")
            if hook_problems:
                print(f"   钩子目录（git 当前取）：{hooks_dir}")
                print(
                    "   修复（需人执行，本脚本不改 git config）：git config --unset core.hooksPath"
                )
            if body_problems:
                print(
                    "   钩子体不在 TRACKED_FILES 内（仓库没有该副本），只能手改实际执行的那一份，"
                    "改完用 --check 复验"
                )
            print("   同步副本：python scripts/sync_xp_gate.py --sync")
            return 1
        print(
            f"✅ xp-gate 全局层与仓库口径一致（{len(global_copies(home_config))} 份副本，钩子目录 {hooks_dir}）"
        )
        print(
            "   这只证明**内容**一致；钩子是否真的被 git 执行到，用 "
            "git hook run pre-commit 当场判假。"
        )
        return 0

    # --sync 只处理内容漂移；钩子不可达属 git 配置层，不在本脚本职权内
    # datetime.UTC 是 3.11+，而本仓库 requires-python >=3.10 且 CI 矩阵含 3.10
    # （Delphi R2 B-2：用 UTC 会让 --sync 在 3.10 job 上 AttributeError 直接崩）。
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_root = home_config / "backup" / f"auto-{stamp}"
    actions = do_sync(repo_root, home_config, backup_root, hooks_dir)
    for line in actions:
        print(line)
    if not actions:
        print("无需覆盖：全局层已与仓库口径一致")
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


if __name__ == "__main__":
    sys.exit(main())
