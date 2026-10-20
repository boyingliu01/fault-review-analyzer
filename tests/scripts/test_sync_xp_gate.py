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
    # 死路径一律用 tmp_path 下的相对名：写成 `tmp_path / "E:/gone/…"` 在 Windows 上会被
    # 绝对路径吞掉（落到真实 E:\gone\…），于是这条锁依赖"作者机恰好没有 E 盘"这一机器事实。
    dead = tmp_path / "a-hooks-dir-that-does-not-exist"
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
# #45 AC2 的 fail-closed 标记：钩子体只要**在核 Python 覆盖率**（含 `coverage report` 调用
# 或 `"python")` 分支），判据就会要求这条断言在场。真实钩子体是两者都有的，故夹具照此建模；
# 只有 `FIXED_COVERAGE_LINE` 而缺这条 ⇒ 会被判红，见 test_fix_present_but_not_fail_closed_is_red。
FAIL_CLOSED_LINE = 'echo "❌ BLOCKED - Could not determine Python coverage percentage."\n'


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
        f"{FIXED_COVERAGE_LINE}"
        f"{FAIL_CLOSED_LINE}"
        "exit 0\n",
        encoding="utf-8",
    )

    result = _run("--check", "--repo-root", str(fake_repo), "--home-config", str(fake_home))

    assert result.returncode == 0, result.stdout


def test_fix_present_but_not_fail_closed_is_red(fake_repo: Path, fake_home: Path) -> None:
    """反向断言：#45 AC2 的修复被抹掉（且不带旧 grep 病灶）必须判红。

    这是本判据存在的理由——旧判据只找"旧病灶写法回来了"，对"新修复被整段删掉"
    完全无感，于是 --check 假绿而 AC2 已静默回退。
    """
    _consistent_home(fake_repo, fake_home)
    body = fake_repo / ".git" / "hooks" / "pre-commit"
    body.write_text(
        "#!/usr/bin/env bash\n"
        f"{FIXED_COVERAGE_LINE}"  # 解析已修好，但没有 fail-closed
        'echo "⚠️  Could not determine Python coverage percentage."\n'
        "exit 0\n",
        encoding="utf-8",
    )

    result = _run("--check", "--repo-root", str(fake_repo), "--home-config", str(fake_home))

    assert result.returncode == 1, result.stdout
    assert "fail-closed" in result.stdout


def test_hook_without_python_coverage_branch_is_not_required_to_have_marker(
    fake_repo: Path, fake_home: Path
) -> None:
    """不含 Python 覆盖率分支的钩子体不该被要求带 fail-closed 标记（避免误伤）。

    判据是"有没有在核 Python 覆盖率"这个事实，不是"有没有我们这句文案"。
    """
    _consistent_home(fake_repo, fake_home)
    body = fake_repo / ".git" / "hooks" / "pre-commit"
    body.write_text(
        '#!/usr/bin/env bash\ncase "$LANG" in\n  "go")\n    go test ./...\n    ;;\nesac\nexit 0\n',
        encoding="utf-8",
    )

    result = _run("--check", "--repo-root", str(fake_repo), "--home-config", str(fake_home))

    assert result.returncode == 0, result.stdout


# ===========================================================================
# xp-gate #523：Python 覆盖率分支从 `hooks/pre-commit` 搬进了
# `hooks/lib/coverage-total.sh`（钩子用 `source_gate_lib` 读进来）。
#
# 2026-10-20 实测缺陷：判据只扫 `hooks/pre-commit` 这一个文件，于是
# **修好的安装**（标记就在钩子确实 source 的那个库里）被判"fail-closed 标记缺失"
# ——一条**假红**。假红的常见处置是"手工去改进程里根本不存在的那段代码"，
# 或者干脆给它加 `|| true`，正是本仓在清理的"摆设检查"生成机制。
#
# 但修法不能变成假绿：只有**钩子确实 source 的** lib 文件才算数。
# ===========================================================================

_HOOK_WITH_LIB_SOURCE = (
    "#!/usr/bin/env bash\n"
    'LANG_DIR="${AUDIT_SCRIPT_DIR}"\n'
    'source_gate_lib "${AUDIT_SCRIPT_DIR}/lib/coverage-total.sh"\n'
    'case "$CURRENT_LANG" in\n'
    '  "python")\n'
    "    enforce_python_coverage || exit 1\n"
    "    ;;\n"
    "esac\n"
    "exit 0\n"
)


def _write_hook_with_lib(repo: Path, lib_body: str | None) -> Path:
    """把钩子写成"覆盖率分支在 lib 里"的形态，lib_body=None 表示该库不存在。"""
    hooks = repo / ".git" / "hooks"
    (hooks / "pre-commit").write_text(_HOOK_WITH_LIB_SOURCE, encoding="utf-8")
    if lib_body is not None:
        lib_dir = hooks / "lib"
        lib_dir.mkdir(parents=True, exist_ok=True)
        (lib_dir / "coverage-total.sh").write_text(lib_body, encoding="utf-8")
    return hooks


def test_fail_closed_marker_in_sourced_lib_is_accepted(fake_repo: Path, fake_home: Path) -> None:
    """修复在钩子**确实 source** 的 lib 里 ⇒ 必须判绿（否则是真假红）。"""
    _consistent_home(fake_repo, fake_home)
    _write_hook_with_lib(
        fake_repo,
        "#!/usr/bin/env bash\nenforce_python_coverage() {\n"
        f"  {FIXED_COVERAGE_LINE}"
        f"  {FAIL_CLOSED_LINE}"
        "}\n",
    )

    result = _run("--check", "--repo-root", str(fake_repo), "--home-config", str(fake_home))

    assert result.returncode == 0, result.stdout


def test_marker_in_unrelated_lib_is_not_accepted(fake_repo: Path, fake_home: Path) -> None:
    """假绿防线：标记在 hooks 里、但**没被 source** 的库中 ⇒ 仍判红。

    否则随手丢一个带那句话的 lib/*.sh 就能让检查通过，而真正跑的覆盖率分支依旧 fail-open。
    """
    _consistent_home(fake_repo, fake_home)
    hooks = _write_hook_with_lib(fake_repo, "#!/usr/bin/env bash\necho nothing\n")
    (hooks / "lib" / "stray.sh").write_text(
        f"#!/usr/bin/env bash\n{FAIL_CLOSED_LINE}", encoding="utf-8"
    )

    result = _run("--check", "--repo-root", str(fake_repo), "--home-config", str(fake_home))

    assert result.returncode == 1, result.stdout
    assert "fail-closed" in result.stdout


def test_sourced_lib_outside_hooks_is_not_trusted(fake_repo: Path, fake_home: Path) -> None:
    """只有 `hooks/lib/` 下的库参与判定：scope 之外的同名文件不得让检查变绿。"""
    _consistent_home(fake_repo, fake_home)
    hooks = _write_hook_with_lib(fake_repo, "#!/usr/bin/env bash\necho nothing\n")
    elsewhere = fake_repo / ".git" / "hooks-outside"
    elsewhere.mkdir(parents=True, exist_ok=True)
    (elsewhere / "coverage-total.sh").write_text(FAIL_CLOSED_LINE, encoding="utf-8")
    (hooks / "pre-commit").write_text(
        "#!/usr/bin/env bash\n"
        'source_gate_lib "${AUDIT_SCRIPT_DIR}/../hooks-outside/coverage-total.sh"\n'
        'case "$CURRENT_LANG" in\n  "python")\n    enforce_python_coverage || exit 1\n    ;;\nesac\n',
        encoding="utf-8",
    )

    result = _run("--check", "--repo-root", str(fake_repo), "--home-config", str(fake_home))

    assert result.returncode == 1, result.stdout
    assert "fail-closed" in result.stdout


class TestHookBodyMypyScopeEndToEnd:
    """#58 端到端：钩子体的 mypy 分支越界时 `--check` 必须 exit 1 并点名。

    单元测试见 `tests/test_gate_mypy_scope.py::TestHookBodyMypyScope`（判据本身）；
    这里锁的是"判据接进了 `--check` 的返回码与输出"，否则判据写对了也永远不会被人看到。
    """

    # @test #58
    def test_per_file_mypy_branch_is_red(self, fake_repo: Path, fake_home: Path) -> None:
        _consistent_home(fake_repo, fake_home)
        body = fake_repo / ".git" / "hooks" / "pre-commit"
        body.write_text(
            "#!/usr/bin/env bash\n"
            'PY_MYPY_FILES=$(echo "$CHANGED_FILES" | grep "\\.py$" || true)\n'
            "mypy --ignore-missing-imports $PY_MYPY_FILES 2>&1 | head -20 | tail -10\n"
            "exit 0\n",
            encoding="utf-8",
        )

        result = _run("--check", "--repo-root", str(fake_repo), "--home-config", str(fake_home))

        assert result.returncode == 1, result.stdout
        assert "钩子体" in result.stdout
        assert "#58" in result.stdout

    # @test #58
    def test_hook_delegating_to_adapter_is_green(self, fake_repo: Path, fake_home: Path) -> None:
        """委托给适配器是上游该走的修法；判据若把它也判红，等于制造一条人人会绕过的检查。"""
        _consistent_home(fake_repo, fake_home)
        body = fake_repo / ".git" / "hooks" / "pre-commit"
        body.write_text(
            "#!/usr/bin/env bash\n"
            'ADAPTER_FILE=$(resolve_adapter_path "$CURRENT_LANG")\n'
            'source "$ADAPTER_FILE"\nrun_static_analysis || return 1\nexit 0\n',
            encoding="utf-8",
        )

        result = _run("--check", "--repo-root", str(fake_repo), "--home-config", str(fake_home))

        assert result.returncode == 0, result.stdout


class TestEnumerationIsNotAnAllowlist:
    """Delphi R2 B-1：登记表之外的副本、以及"目录在文件不在"的部分同步，都不得逃逸。"""

    # @test #53
    def test_copy_outside_registered_layout_still_checked(
        self, fake_repo: Path, fake_home: Path
    ) -> None:
        """npm 换布局（本脚本存在的理由）⇒ 新位置的陈旧副本也必须判红。"""
        _consistent_home(fake_repo, fake_home)
        strays = fake_home / "lib" / "gate-8"
        strays.mkdir(parents=True)
        (strays / "gate-8.sh").write_text(STALE_GATE_8, encoding="utf-8")

        result = _run("--check", "--repo-root", str(fake_repo), "--home-config", str(fake_home))

        assert result.returncode == 1, result.stdout
        assert "未登记位置" in result.stdout, result.stdout

        synced = _run("--sync", "--repo-root", str(fake_repo), "--home-config", str(fake_home))
        assert synced.returncode == 0, synced.stdout
        assert "--staged" in (strays / "gate-8.sh").read_text(encoding="utf-8")
        assert (
            _run(
                "--check", "--repo-root", str(fake_repo), "--home-config", str(fake_home)
            ).returncode
            == 0
        )

    # @test #53
    def test_missing_copy_in_existing_dir_is_red_and_sync_recreates(
        self, fake_repo: Path, fake_home: Path
    ) -> None:
        """部分同步（python.sh 缺、gate-8.sh 在）曾经双向逃逸：check 不报、sync 不补。"""
        _consistent_home(fake_repo, fake_home)
        victim = fake_home / "adapters" / "python.sh"
        victim.unlink()

        checked = _run("--check", "--repo-root", str(fake_repo), "--home-config", str(fake_home))
        assert checked.returncode == 1, checked.stdout
        assert "缺副本" in checked.stdout, checked.stdout

        synced = _run("--sync", "--repo-root", str(fake_repo), "--home-config", str(fake_home))
        assert synced.returncode == 0, synced.stdout
        assert victim.is_file(), "sync 没有补建缺失副本"
        assert (
            _run(
                "--check", "--repo-root", str(fake_repo), "--home-config", str(fake_home)
            ).returncode
            == 0
        )

    # @test #53
    def test_backup_tree_is_not_compared_as_a_copy(self, fake_repo: Path, fake_home: Path) -> None:
        """备份里合法地留着旧字节；若把它当副本比对，--sync 之后立刻自判漂移。"""
        _install_copies(fake_home, STALE_GATE_8, _repo_bodies(fake_repo)[1])
        assert (
            _run(
                "--sync", "--repo-root", str(fake_repo), "--home-config", str(fake_home)
            ).returncode
            == 0
        )
        backups = list((fake_home / "backup").rglob("gate-8.sh"))
        assert backups, "前置条件不成立：这次 sync 没产生备份"

        result = _run("--check", "--repo-root", str(fake_repo), "--home-config", str(fake_home))
        assert result.returncode == 0, result.stdout


class TestProjectOnlyHookLayout:
    """Delphi R2 B-4：钩子若真的走仓库项目层，全局层零副本不是问题 —— 别造一条恒红检查。"""

    # @test #53
    def test_zero_global_copies_is_not_red_when_hooks_are_local(
        self, fake_repo: Path, fake_home: Path
    ) -> None:
        assert (fake_repo / ".git" / "hooks" / "pre-commit").is_file(), (
            "前置条件：本 fixture 的钩子目录在项目层"
        )
        result = _run("--check", "--repo-root", str(fake_repo), "--home-config", str(fake_home))
        assert result.returncode == 0, result.stdout

    # @test #53
    def test_zero_global_copies_is_red_when_hooks_are_global(
        self, fake_repo: Path, fake_home: Path
    ) -> None:
        hooks = fake_home / "hooks"
        hooks.mkdir(parents=True, exist_ok=True)
        (hooks / "pre-commit").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
        subprocess.run(
            ["git", "-C", str(fake_repo), "config", "core.hooksPath", str(hooks)],
            check=True,
            capture_output=True,
        )

        result = _run("--check", "--repo-root", str(fake_repo), "--home-config", str(fake_home))

        assert result.returncode == 1, result.stdout
        assert "npm 包安装的那一层" in result.stdout, result.stdout
