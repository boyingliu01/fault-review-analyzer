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
import re
import secrets
import shutil
import subprocess
from pathlib import Path

import pytest

GATE_8 = Path(__file__).parents[1] / "githooks" / "gate-8.sh"
GITLEAKS_CONFIG = Path(__file__).parents[1] / ".gitleaks.toml"

# gate-8.sh 由 pre-commit 在被 source 的上下文里执行，依赖 adapter-common 提供的两个函数；
# 单跑时给最小桩，避免把整条门禁链拖进这个测试。
_WRAPPER = """
gate_start_ms() { echo 0; }
record_gate_audit() { :; }
source ./gate-8.sh
"""

# gitleaks 的调用形态：命令变量或字面量 gitleaks，后接 `git` 子命令。
# 只按 `"$GITLEAKS_CMD git"` 这个字面量筛会被两种改写绕过（续行反斜杠、另起一行硬编码
# `gitleaks git --pre-commit`），故按形态匹配（Delphi R1 B-3）。
_INVOCATION_RE = re.compile(r"(?:\$GITLEAKS_CMD|\bgitleaks\b)\s+git\s")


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
    # 连同仓库的 allowlist 一起拷：否则跑的是 gitleaks 默认规则，".gitleaks.toml 被改宽到
    # 豁免密钥形态"这类漂移不会让本锁变红（Delphi R1 B-1）。
    shutil.copy(GITLEAKS_CONFIG, root / ".gitleaks.toml")
    return root


def _run_gate(root: Path, report_path: Path | None = None) -> subprocess.CompletedProcess[str]:
    env = _clean_git_env()
    if report_path is not None:
        # gate-8.sh 默认把 JSON 报告写到字面量 /tmp/…；在非 Git-Bash 环境（原生 PowerShell、
        # 无 /tmp 的容器）里那是条假设，测试用变量把它锚到 tmp_path（Delphi R1 C-5）。
        env["GITLEAKS_REPORT_PATH"] = report_path.as_posix()
    return subprocess.run(
        [_bash(), "-c", _WRAPPER],
        cwd=str(root),
        capture_output=True,
        text=True,
        env=env,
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
def test_staged_secret_blocks_commit(gate_repo: Path, tmp_path: Path) -> None:
    """暂存区里放真·随机高熵 key（带 *_API_KEY= 上下文）→ gate-8 必须 exit 1 阻断。

    用占位串会得到"规则抓不到"的假结论，故值由 secrets 当场生成。
    """
    fake_key = f"sk-proj-{secrets.token_urlsafe(40)}"
    _stage(gate_repo, "config_probe.py", f'# probe\nLLM_API_KEY = "{fake_key}"\n')

    result = _run_gate(gate_repo, tmp_path / "gitleaks-report.json")

    assert result.returncode == 1, (
        f"Gate 8 放行了含密钥的暂存区（假门禁）。\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )
    # 判"检出密钥"那条分支，而不是只判 BLOCKED——fail-closed 的崩溃分支也打 BLOCKED，
    # 用它会让"工具坏了"看起来像"门禁有效"（Delphi R1 B-2）。
    assert "Secrets detected" in result.stdout


@needs_gitleaks
def test_clean_staged_tree_passes(gate_repo: Path, tmp_path: Path) -> None:
    _stage(gate_repo, "notes.md", "# 无密钥的普通改动\n")

    result = _run_gate(gate_repo, tmp_path / "gitleaks-report.json")

    assert result.returncode == 0, f"干净暂存区被误拦。\nSTDOUT:\n{result.stdout}"
    assert "No secrets detected" in result.stdout


def test_gate_8_scans_the_staged_diff_not_the_working_diff() -> None:
    """文本锁：每一条 gitleaks 调用都必须用 `--staged`，且非注释行里不得再出现 `--pre-commit`。

    `--pre-commit` 扫的是未暂存 diff，在 pre-commit 时刻恒为 0 字节（注释里允许提到它，
    所以先剔掉注释行）。
    """
    code_lines = [
        line
        for line in GATE_8.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("#")
    ]
    invocations = [line for line in code_lines if _INVOCATION_RE.search(line)]

    assert invocations, "gate-8.sh 里找不到 gitleaks 调用行"
    for line in invocations:
        assert "--staged" in line, line
    joined = "\n".join(code_lines)
    assert "--pre-commit" not in joined, "非注释行里仍有 --pre-commit（未暂存面扫描 = 假门禁）"
