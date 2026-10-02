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
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        if _KNOWN_BAD_COVERAGE_RE.search(line):
            messages.append(
                f"钩子体的覆盖率解析退回已知病灶（{body}）：{line.strip()[:120]} "
                "——`--format=total` 输出裸数字，该 grep 永不匹配（issue #45 的 coverage N/A 假绿）"
            )
    # 注释里提到该字符串是允许的（本仓的说明文字就是这么写的），故只看未注释的行。
    live_lines = [ln for ln in text.splitlines() if not ln.lstrip().startswith("#")]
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
