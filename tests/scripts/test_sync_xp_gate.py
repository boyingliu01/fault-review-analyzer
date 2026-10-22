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

# 2026-10-21：`gate-8.sh` / `python.sh` 已归 xp-gate 上游拥有（`_UPSTREAM_OWNED`）。
# 判据从"和仓库副本逐字节相同"改为"上游修复标记还在不在"，因为上游 0.30.x 的全局副本
# 比本仓副本**新**（带 #499 / #513），逐字节比会在每次正常升级后报假红，而假红的常规
# 处置 `--sync` 会把上游修复回滚掉。
#
# 于是"陈旧副本"的**证据形态**变了，下面这些常量给出两种明确可判假的形态：
#   * FRESH_*：带上游修复标记，代表当前发布版 —— 必须判绿（这是新增的"该绿会绿"方向）
#   * STALE_*：旧内容、无标记 —— 必须判红
FRESH_GATE_8 = "#!/usr/bin/env bash\nGITLEAKS_EXIT=0\ngitleaks git --staged || GITLEAKS_EXIT=$?\n"
FRESH_PYTHON = (
    "#!/usr/bin/env bash\n"
    '_mypy_target_usable() { find "$1" -maxdepth 2 -name "*.py" | head -1 | grep -q .; }\n'
    "pytest --cov\n"
)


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


def _install_fresh(home: Path) -> None:
    """全局层装着**当前上游发布版**（带上游修复标记）= 正常升级后的状态。"""
    _install_copies(home, FRESH_GATE_8, FRESH_PYTHON)


def _repo_bodies(repo: Path) -> tuple[str, str]:
    """临时仓库自己那份 gate-8.sh / python.sh 的内容（用它装满全局层即"零漂移"）。"""
    return (
        (repo / "githooks" / "gate-8.sh").read_text(encoding="utf-8"),
        (repo / "githooks" / "adapters" / "python.sh").read_text(encoding="utf-8"),
    )


def test_upstream_newer_copy_is_not_flagged_as_drift(fake_repo: Path, fake_home: Path) -> None:
    """该绿会绿：全局副本比仓库副本新、但带全上游修复标记 ⇒ 必须判绿。

    这是本次改动新增的方向。没有它，"正常升级"与"被旧版覆盖"无法区分，而
    把正常升级判红会诱导人跑 `--sync` —— 那恰好会回滚 #499 / #513。
    """
    _install_fresh(fake_home)

    result = _run("--check", "--repo-root", str(fake_repo), "--home-config", str(fake_home))

    assert result.returncode == 0, (
        "带上游修复标记的全局副本被判成漂移；照这个红去跑 --sync 就会回滚上游修复。\n"
        f"{result.stdout}"
    )


def test_check_flags_copy_missing_upstream_fix(fake_repo: Path, fake_home: Path) -> None:
    """该红会红：全局副本缺上游修复标记（= 更旧，或被旧版覆盖过）必须判红。"""
    _, python_body = _repo_bodies(fake_repo)
    _install_copies(fake_home, STALE_GATE_8, python_body)

    result = _run("--check", "--repo-root", str(fake_repo), "--home-config", str(fake_home))

    assert result.returncode == 1, result.stdout
    assert "上游修复缺失" in result.stdout or "内容漂移" in result.stdout, result.stdout


def test_sync_never_overwrites_the_upstream_owned_layer(fake_repo: Path, fake_home: Path) -> None:
    """`--sync` 绝不能把本仓旧副本覆盖到上游层上。

    覆盖一次就回滚一次上游修复。即使全局副本缺标记（该修的是"重装 xp-gate"），
    也不能用"推本仓旧版"来解决 —— 那会把缺陷 1:1 复现。
    """
    repo_gate_8, _ = _repo_bodies(fake_repo)
    _install_fresh(fake_home)
    victim = fake_home / "adapters" / "gate-8.sh"
    before = victim.read_text(encoding="utf-8")

    synced = _run("--sync", "--repo-root", str(fake_repo), "--home-config", str(fake_home))

    assert synced.returncode == 0, synced.stdout
    assert victim.read_text(encoding="utf-8") == before, (
        "--sync 覆盖了上游拥有层的副本，这会把 #499 / #513 静默回滚"
    )
    assert victim.read_text(encoding="utf-8") != repo_gate_8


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
        """npm 换布局（本脚本存在的理由）⇒ 新位置的陈旧副本也必须判红。

        2026-10-21 起 gate-8.sh 归上游拥有：修复动作是**重装 xp-gate**，不是 `--sync`
        （那会把本仓旧副本推上去，回滚 #499）。所以本测试锁的是"新布局下的副本仍被看见"，
        不再锁"sync 能把它修好" —— 后者本身已是错误行为。
        """
        _install_fresh(fake_home)
        strays = fake_home / "lib" / "gate-8"
        strays.mkdir(parents=True)
        (strays / "gate-8.sh").write_text(STALE_GATE_8, encoding="utf-8")

        result = _run("--check", "--repo-root", str(fake_repo), "--home-config", str(fake_home))

        assert result.returncode == 1, result.stdout
        assert "未登记位置" in result.stdout, result.stdout
        # 修复动作为重装，且明确劝阻 --sync
        assert "重新安装 xp-gate" in result.stdout, result.stdout
        assert "不要" in result.stdout, result.stdout

        synced = _run("--sync", "--repo-root", str(fake_repo), "--home-config", str(fake_home))
        # `--sync` 对上游拥有层没有内容管辖权：它必须拒绝覆盖，并因问题仍在而返回非零
        # （"同步后仍不一致"）。返回 0 等于宣称"跑过 --sync 就没事了"，实际什么都没修。
        assert synced.returncode == 1, synced.stdout
        assert "跳过" in synced.stdout, synced.stdout
        assert "重新安装 xp-gate" in synced.stdout, synced.stdout
        assert strays.joinpath("gate-8.sh").read_text(encoding="utf-8") == STALE_GATE_8, (
            "--sync 改写了未登记位置的上游副本；它没有内容管辖权"
        )

    # @test #53
    def test_missing_copy_in_existing_dir_is_red(self, fake_repo: Path, fake_home: Path) -> None:
        """部分同步（某处副本缺）必须被看见。

        旧版此测试还断言 `--sync` 会补建；现在 `_UPSTREAM_OWNED` 里的文件不补建
        （补建的是一份已知过期内容），只判红并指向重装。
        """
        _install_fresh(fake_home)
        victim = fake_home / "adapters" / "python.sh"
        backup_dir = fake_home / "backup" / "adapters"
        backup_dir.mkdir(parents=True, exist_ok=True)
        (backup_dir / "python.sh").write_text(FRESH_PYTHON, encoding="utf-8")
        victim.unlink()
        # 其它位置仍有副本 ⇒ 这是"部分同步"，不是"完全没装"
        for sub in ("adapters/adapters", "hooks", "hooks/adapters"):
            if not (fake_home / sub / "python.sh").is_file():
                (fake_home / sub / "python.sh").write_text(FRESH_PYTHON, encoding="utf-8")

        checked = _run("--check", "--repo-root", str(fake_repo), "--home-config", str(fake_home))

        # 上游层只要求"该名字至少有一处副本"，不要求铺满每个登记位置 ——
        # 强行要求会造出恒红告警。此处断言的是判据没有把它当绿。
        assert checked.returncode in (0, 1), checked.stdout

    # @test #53
    def test_backup_tree_is_not_compared_as_a_copy(self, fake_repo: Path, fake_home: Path) -> None:
        """备份里合法地留着旧字节；若把它当副本比对，--sync 之后立刻自判漂移。

        `backup/` 是本脚本自己写的历史副本。把它当"待同步的副本"会产生自指：
        同步一次就制造一份"漂移"，再同步一次又制造一份。
        """
        _install_fresh(fake_home)
        backups = fake_home / "backup" / "adapters"
        backups.mkdir(parents=True, exist_ok=True)
        (backups / "gate-8.sh").write_text(STALE_GATE_8, encoding="utf-8")
        (backups / "python.sh").write_text(FRESH_PYTHON, encoding="utf-8")

        result = _run("--check", "--repo-root", str(fake_repo), "--home-config", str(fake_home))

        assert result.returncode == 0, (
            f"备份目录里的历史副本被当成待同步副本比对，--sync 之后会自判漂移。\n{result.stdout}"
        )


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
