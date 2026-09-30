"""`scripts/sync_xp_gate.py` 的行为锁（Delphi R1 A1 / C-2 的处置）。

要锁住的是：**全局层退回假门禁时，必须有一条机器可判假的命令报红**，而不是只写在文档里。
本仓库实际执行的钩子来自 `~/.config/xp-gate/`（解析顺序 global flat → global nested → project），
且 `xp-gate setup-global` / npm 升级会把它覆盖回包内旧版 —— 那条旧版用
`gitleaks git --pre-commit`（扫未暂存 diff，pre-commit 时刻恒 0 字节）。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "sync_xp_gate.py"

STALE_GATE_8 = "#!/usr/bin/env bash\ngitleaks git --pre-commit\n"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


@pytest.fixture
def fake_repo(tmp_path: Path) -> Path:
    """带 .git/hooks/pre-commit 与 githooks/ 源文件的临时仓库。"""
    repo = tmp_path / "repo"
    (repo / "githooks" / "adapters").mkdir(parents=True)
    (repo / "githooks" / "gate-8.sh").write_text(
        "#!/usr/bin/env bash\ngitleaks git --staged\n", encoding="utf-8"
    )
    (repo / "githooks" / "adapters" / "python.sh").write_text(
        "#!/usr/bin/env bash\npytest --cov\n", encoding="utf-8"
    )
    git = "git"
    for cmd in (
        ["init", "-q"],
        ["config", "user.email", "test@example.com"],
        ["config", "user.name", "sync test"],
    ):
        subprocess.run([git, "-C", str(repo), *cmd], check=True, capture_output=True)
    # 可达性判据必须与作者机解耦：本机全局 core.hooksPath 指向 ~/.config/xp-gate/hooks，
    # 于是 `git init` 根本不建 .git/hooks，且 `--git-path hooks` 会解析到**真实**全局钩子目录，
    # 测试就变成了"检查开发机恰好装着钩子"。这里显式把它钉到临时仓库自己可控的目录。
    hooks = repo / ".git" / "hooks"
    hooks.mkdir(parents=True, exist_ok=True)
    (hooks / "pre-commit").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    subprocess.run(
        [git, "-C", str(repo), "config", "core.hooksPath", str(hooks)],
        check=True,
        capture_output=True,
    )
    return repo


@pytest.fixture
def fake_home(tmp_path: Path) -> Path:
    home = tmp_path / "home" / ".config" / "xp-gate"
    for sub in ("adapters", "adapters/adapters", "hooks", "hooks/adapters"):
        (home / sub).mkdir(parents=True, exist_ok=True)
    return home


def _install_copies(home: Path, gate_8_body: str, python_body: str) -> None:
    for sub in ("adapters", "adapters/adapters", "hooks", "hooks/adapters"):
        (home / sub / "gate-8.sh").write_text(gate_8_body, encoding="utf-8")
        (home / sub / "python.sh").write_text(python_body, encoding="utf-8")


def _repo_bodies(repo: Path) -> tuple[str, str]:
    """临时仓库自己那份 gate-8.sh / python.sh 的内容（用它装满全局层即"零漂移"）。"""
    return (
        (repo / "githooks" / "gate-8.sh").read_text(encoding="utf-8"),
        (repo / "githooks" / "adapters" / "python.sh").read_text(encoding="utf-8"),
    )


def test_check_flags_stale_global_copy(fake_repo: Path, fake_home: Path) -> None:
    """该红会红：全局层仍是 --pre-commit 旧版时 --check 必须 exit 1 并点名漂移。"""
    _, python_body = _repo_bodies(fake_repo)
    _install_copies(fake_home, STALE_GATE_8, python_body)

    result = _run("--check", "--repo-root", str(fake_repo), "--home-config", str(fake_home))

    assert result.returncode == 1, result.stdout
    assert "内容漂移" in result.stdout


def test_sync_clears_drift_and_backs_up_original(fake_repo: Path, fake_home: Path) -> None:
    """--sync 后复验必须转绿，且被覆盖的旧内容留在备份里（可回滚）。"""
    _, python_body = _repo_bodies(fake_repo)
    _install_copies(fake_home, STALE_GATE_8, python_body)
    victim = fake_home / "hooks" / "gate-8.sh"

    synced = _run("--sync", "--repo-root", str(fake_repo), "--home-config", str(fake_home))
    assert synced.returncode == 0, synced.stdout
    assert "--staged" in victim.read_text(encoding="utf-8")

    backups = list((fake_home / "backup").rglob("gate-8.sh"))
    assert backups, f"没有备份：{synced.stdout}"
    assert "--pre-commit" in backups[0].read_text(encoding="utf-8")

    checked = _run("--check", "--repo-root", str(fake_repo), "--home-config", str(fake_home))
    assert checked.returncode == 0, checked.stdout


def test_check_reports_unreachable_hooks_dir(tmp_path: Path, fake_home: Path) -> None:
    """#53 的原始症状（死路径 → 静默找不到钩子）也必须被 --check 判红。"""
    repo = tmp_path / "repo"
    (repo / "githooks" / "adapters").mkdir(parents=True)
    (repo / "githooks" / "gate-8.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    (repo / "githooks" / "adapters" / "python.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True)
    dead = tmp_path / "E:/gone/.git/hooks"
    subprocess.run(
        ["git", "-C", str(repo), "config", "core.hooksPath", str(dead)],
        check=True,
        capture_output=True,
    )
    gate_8_body, python_body = _repo_bodies(repo)
    _install_copies(fake_home, gate_8_body, python_body)

    result = _run("--check", "--repo-root", str(repo), "--home-config", str(fake_home))

    assert result.returncode == 1, result.stdout
    assert "钩子目录" in result.stdout
    assert "git config --unset core.hooksPath" in result.stdout


def test_sync_never_touches_git_config(fake_repo: Path, fake_home: Path) -> None:
    """脚本只覆盖副本，不得改 git 配置（Git Safety Protocol）。"""
    _, python_body = _repo_bodies(fake_repo)
    _install_copies(fake_home, STALE_GATE_8, python_body)
    before = subprocess.run(
        ["git", "-C", str(fake_repo), "config", "--local", "--list"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout

    _run("--sync", "--repo-root", str(fake_repo), "--home-config", str(fake_home))

    after = subprocess.run(
        ["git", "-C", str(fake_repo), "config", "--local", "--list"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert after == before


BAD_COVERAGE_LINE = (
    "COVERAGE_PERCENT=$(coverage report --format=total | grep -o '[0-9]*%' | head -1)\n"
)
FIXED_COVERAGE_LINE = (
    "COVERAGE_PERCENT=$(coverage report --format=total | grep -oE '^[0-9]+' | head -1)\n"
)


def _consistent_home(fake_repo: Path, fake_home: Path) -> None:
    gate_8_body, python_body = _repo_bodies(fake_repo)
    _install_copies(fake_home, gate_8_body, python_body)


def test_check_flags_regressed_coverage_parse_in_hook_body(
    fake_repo: Path, fake_home: Path
) -> None:
    """钩子体在仓库里没有副本，npm 覆盖只能靠判据发现：旧病灶写法回来即判红。"""
    _consistent_home(fake_repo, fake_home)
    body = fake_repo / ".git" / "hooks" / "pre-commit"
    body.write_text(f"#!/usr/bin/env bash\n{BAD_COVERAGE_LINE}\nexit 0\n", encoding="utf-8")

    result = _run("--check", "--repo-root", str(fake_repo), "--home-config", str(fake_home))

    assert result.returncode == 1, result.stdout
    assert "钩子体" in result.stdout
    assert "#45" in result.stdout


def test_marker_in_comment_does_not_trip_the_check(fake_repo: Path, fake_home: Path) -> None:
    """修复说明的注释里合法地出现了那个字符串 —— 不能因此判红（只看赋值行）。"""
    _consistent_home(fake_repo, fake_home)
    body = fake_repo / ".git" / "hooks" / "pre-commit"
    body.write_text(
        "#!/usr/bin/env bash\n"
        f"# The previous {BAD_COVERAGE_LINE.strip()}\n"
        "# never matched, so the gate reported N/A and still passed.\n"
        f"{FIXED_COVERAGE_LINE}\n"
        "exit 0\n",
        encoding="utf-8",
    )

    result = _run("--check", "--repo-root", str(fake_repo), "--home-config", str(fake_home))

    assert result.returncode == 0, result.stdout
