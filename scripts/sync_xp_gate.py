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
# xp-gate 在全局目录下放置适配器的位置（flat + nested 两套都算副本）
GLOBAL_SUBDIRS: tuple[str, ...] = ("adapters", "adapters/adapters", "hooks", "hooks/adapters")

# 钩子体（pre-commit）本身在仓库里**没有**对应副本，因此无法用 TRACKED_FILES 比对；
# 而 npm 升级或 `xp-gate setup-global` 恰好会把它覆盖回旧版。旧版 python 覆盖率分支写作
# `COVERAGE_PERCENT=$(coverage report … | grep -o '[0-9]*%')`，而 `--format=total` 输出的是
# **裸数字**（"89"），该 grep 永不匹配 ⇒ issue #45 的 `"coverage": "N/A"` 仍判绿。
# 这里不比对全文（125KB 外部文件、逐行比对无意义），只断言"已知病灶没有被写回来"。
# 判据只看赋值语句：修复说明的注释里合法地出现了同一个字符串。
_KNOWN_BAD_COVERAGE_RE = re.compile(r"COVERAGE_PERCENT=\$\(.*grep -o '\[0-9\]\*%'")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def default_home_config() -> Path:
    return Path.home() / ".config" / "xp-gate"


def global_copies(home_config: Path) -> list[tuple[str, Path]]:
    """返回 (逻辑名, 全局层里的实际路径) —— 只列已存在的副本。"""
    found: list[tuple[str, Path]] = []
    for name in TRACKED_FILES:
        for sub in GLOBAL_SUBDIRS:
            candidate = home_config / sub / name
            if candidate.is_file():
                found.append((name, candidate))
    return found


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
    """钩子体不可读时返回空（无法判定 ≠ 有问题）；能读到时只找已知病灶赋值行。"""
    body = hooks_dir / "pre-commit"
    if not body.is_file():
        return []
    messages: list[str] = []
    for line in body.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.lstrip().startswith("#"):
            continue
        if _KNOWN_BAD_COVERAGE_RE.search(line):
            messages.append(
                f"钩子体的覆盖率解析退回已知病灶（{body}）：{line.strip()[:120]} "
                "——`--format=total` 输出裸数字，该 grep 永不匹配（issue #45 的 coverage N/A 假绿）"
            )
    return messages


def find_drift(repo_root: Path, home_config: Path) -> list[str]:
    """返回漂移描述列表；空列表 = 全局层与仓库口径一致。"""
    messages: list[str] = []
    for name, target in global_copies(home_config):
        source = repo_root / TRACKED_FILES[name]
        if not source.is_file():
            messages.append(f"仓库侧缺源文件：{source}")
            continue
        if not target.is_file():
            messages.append(f"全局层缺副本：{target}")
        elif _sha256(source) != _sha256(target):
            messages.append(f"内容漂移：{target}")
    if not global_copies(home_config):
        messages.append(
            f"全局层找不到任何副本（{home_config}）——若本仓库靠全局钩子执行，"
            "则当前生效的是 npm 包安装的那一层，请确认其内容"
        )
    return messages


def do_sync(repo_root: Path, home_config: Path, backup_root: Path) -> list[str]:
    """把仓库版覆盖到每个漂移的全局副本，覆盖前进备份目录。返回已执行的动作。"""
    actions: list[str] = []
    for name, target in global_copies(home_config):
        source = repo_root / TRACKED_FILES[name]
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
    problems = hook_problems + body_problems + find_drift(repo_root, home_config)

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
        return 0

    # --sync 只处理内容漂移；钩子不可达属 git 配置层，不在本脚本职权内
    backup_root = (
        home_config / "backup" / f"auto-{datetime.datetime.now(datetime.UTC):%Y%m%dT%H%M%SZ}"
    )
    actions = do_sync(repo_root, home_config, backup_root)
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
    remaining = find_drift(repo_root, home_config)
    for line in remaining:
        print(f"⚠️  同步后仍不一致：{line}")
    return 1 if remaining else 0


if __name__ == "__main__":
    sys.exit(main())
