"""Gate 8（githooks/gate-8.sh）必须在**暂存面**上真实拦住密钥（2026-09-30 实测缺陷的回归锁）。

实测缺陷：三层 gate-8（仓库 `githooks/`、全局 `~/.config/xp-gate/`、xp-gate 0.19.3 包内）
都用 `gitleaks git --pre-commit`，而该旗标在 8.30.1 下扫的是 **git diff（未暂存内容）**，
不是待提交的暂存区。把一行真·随机高熵 `LLM_API_KEY` 暂存后实测：
`--pre-commit` 扫 0 字节 / no leaks found / exit 0，`--staged` 扫 125 字节 / leaks found: 1 / exit 1。
⇒ 主防线在提交前恒绿，密钥只能等 CI 的全历史扫描（push 之后）才发现。

这里用临时 git 仓库跑真实的 gate-8.sh + gitleaks，锁两个方向：该红会红（暂存密钥必须 BLOCK），
该绿会绿（干净暂存必须 PASS 且扫描确实执行）。
"""

from __future__ import annotations

import os
import secrets
import shutil
import subprocess
from pathlib import Path

import pytest

GATE_8 = Path(__file__).parents[1] / "githooks" / "gate-8.sh"

# gate-8.sh 由 pre-commit 在被 source 的上下文里执行，依赖 adapter-common 提供的两个函数；
# 单跑时给最小桩，避免把整条门禁链拖进这个测试。
_WRAPPER = """
gate_start_ms() { echo 0; }
record_gate_audit() { :; }
source ./gate-8.sh
"""


def _bash() -> str:
    git_bash = Path(os.environ.get("PROGRAMFILES", "")) / "Git" / "bin" / "bash.exe"
    if git_bash.exists():
        return str(git_bash)
    found = shutil.which("bash")
    if found is None:
        pytest.skip("bash is required for gate-8 tests")
    return found


def _clean_git_env() -> dict[str, str]:
    """剔除父进程的 GIT_*（本测试自己会在 tmp repo 里跑 git）。"""
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


@pytest.fixture
def gate_repo(tmp_path: Path) -> Path:
    git = shutil.which("git")
    if git is None:
        pytest.skip("git is required for gate-8 tests")
    root = tmp_path / "repo"
    root.mkdir()
    common = ["-C", str(root)]
    for cmd in (
        ["init", "-q"],
        ["config", "user.email", "test@example.com"],
        ["config", "user.name", "gate-8 test"],
        ["config", "commit.gpgsign", "false"],
    ):
        subprocess.run([git, *common, *cmd], check=True, capture_output=True, env=_clean_git_env())
    shutil.copy(GATE_8, root / "gate-8.sh")
    return root


def _run_gate(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [_bash(), "-c", _WRAPPER],
        cwd=str(root),
        capture_output=True,
        text=True,
        env=_clean_git_env(),
    )


def _stage(root: Path, name: str, body: str) -> None:
    (root / name).write_text(body, encoding="utf-8")
    subprocess.run(
        ["git", "add", name],
        cwd=str(root),
        check=True,
        capture_output=True,
        text=True,
        env=_clean_git_env(),
    )


def _gitleaks_available() -> bool:
    if shutil.which("gitleaks") is not None:
        return True
    # 与 gate-8.sh 的探测一致：$HOME/.local/bin 下的副本也算可用
    return (Path.home() / ".local" / "bin" / "gitleaks").exists()


needs_gitleaks = pytest.mark.skipif(
    not _gitleaks_available(),
    reason="gitleaks not on PATH — Gate 8 主防线无法端到端验证",
)


@needs_gitleaks
def test_staged_secret_blocks_commit(gate_repo: Path) -> None:
    """暂存区里放真·随机高熵 key（带 *_API_KEY= 上下文）→ gate-8 必须 exit 1 阻断。

    用占位串会得到"规则抓不到"的假结论，故值由 secrets 当场生成。
    """
    fake_key = f"sk-proj-{secrets.token_urlsafe(40)}"
    _stage(gate_repo, "config_probe.py", f'# probe\nLLM_API_KEY = "{fake_key}"\n')

    result = _run_gate(gate_repo)

    assert result.returncode == 1, (
        f"Gate 8 放行了含密钥的暂存区（假门禁）。\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )
    assert "BLOCKED" in result.stdout


@needs_gitleaks
def test_clean_staged_tree_passes(gate_repo: Path) -> None:
    _stage(gate_repo, "notes.md", "# 无密钥的普通改动\n")

    result = _run_gate(gate_repo)

    assert result.returncode == 0, f"干净暂存区被误拦。\nSTDOUT:\n{result.stdout}"
    assert "No secrets detected" in result.stdout


def test_gate_8_scans_the_staged_diff_not_the_working_diff() -> None:
    """文本锁：gitleaks 的**调用行**必须用 `--staged`。

    `--pre-commit` 扫的是未暂存 diff，在 pre-commit 时刻恒为 0 字节（注释里允许提到它，
    所以只判调用行）。
    """
    invocations = [
        line
        for line in GATE_8.read_text(encoding="utf-8").splitlines()
        if "$GITLEAKS_CMD git" in line
    ]

    assert invocations, "gate-8.sh 里找不到 gitleaks 调用行"
    for line in invocations:
        assert "--staged" in line, line
        assert "--pre-commit" not in line, line
