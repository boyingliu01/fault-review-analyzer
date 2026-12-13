import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

#: 本文件全是子进程 + 临时 git 仓库 + 环境构造类用例（sprint-gate 门禁集成测试），
#: 并发敏感：Windows Git Bash 启动会重置 PATH，`shutil.which("git"/"bash")` 在 WorkBuddy
#: 沙箱里可能解析到内置 PortableGit（自带 `/usr/bin/python3`）而非系统 Git，导致
#: `test_gate_blocks_by_naming_missing_python` 的"无 python"判据被 bash 自带解释器悄悄破坏
#: （全量并发偶发红、单条/单文件通过）。用 xdist_group 把整文件钉在同一 worker 串行执行，
#: 消除跨 worker 的 PATH/工具链解析漂移；`_env_without_any_python` 再做运行时实跑兜底 skip。
pytestmark = pytest.mark.xdist_group("sprint_gate")

#: 一个真实存在的**空** gitconfig，供 `GIT_CONFIG_GLOBAL` 指向。
#: ⚠️ Delphi architecture 第 1 轮指出用 `os.devnull` 可移植性存疑（Windows 下它是设备名
#: `'nul'`，git 各版本对"把设备名当配置文件读"的处理不保证一致）。本机实测 git 2.54 能忽略它，
#: 但"本机可用"≠"跨平台可用"；给一个真实的空文件没有版本歧义，代价只是一次临时写入。
_EMPTY_GIT_CONFIG = Path(tempfile.gettempdir()) / "dsh-empty-gitconfig.ini"
_EMPTY_GIT_CONFIG.write_text("", encoding="utf-8")

#: Windows 的"应用执行别名"目录：`python.exe` / `python3.exe` 在这里是**指向 Microsoft Store
#: 的存根**，未装 Store 版 Python 时它的退出码非 0，但**是否被探到取决于 PATH 顺序**，
#: 于是同一条 `"$candidate" --version` 探测这次成功、下次失败。#54 的"随机换名"就来自这里
#: （以及宿主 PATH 里 venv 在不在）——不是测试框架抖动。
_WINDOWS_APPS_HINT = "WindowsApps"

#: 仓库根。本文件位于 tests/integration/ 下（2026-10-10 从 tests/ 迁入，子进程型
#: 真实集成按金字塔规范归位接口层），故 parents[2] 才是仓库根——迁层时这里是
#: 静默坏点：路径不存在会让每条用例红得莫名其妙，而不是报"迁移错误"。
_REPO_ROOT = Path(__file__).parents[2]


def _interpreter_dir() -> str:
    """当前测试解释器所在目录（`sys.executable` 的父目录）。

    用它当门禁脚本探测 Python 的**首选**目录：测试进程自己知道用的是哪个解释器，
    不需要宿主 PATH 里恰好有 `python`。
    """
    return str(Path(sys.executable).resolve().parent)


def _isolate_path(path_value: str | None) -> str:
    """重排 PATH：解释器目录置顶，Windows Store 存根目录剔除。

    置顶而不是追加：追加时 `python3` 仍可能先命中 WindowsApps 的存根（探测顺序取决于宿主）。
    """
    interpreter = _interpreter_dir()
    parts = (path_value or "").split(os.pathsep)
    kept = [_p for _p in parts if _is_usable_entry(_p, interpreter)]
    return os.pathsep.join([interpreter, *kept])


def _is_usable_entry(part: str, interpreter: str) -> bool:
    """该 PATH 条目是否应保留（非空、不是 Store 存根、不是解释器目录本身）。"""
    if not part:
        return False
    return _WINDOWS_APPS_HINT not in part and Path(part) != Path(interpreter)


def _clean_git_env() -> dict[str, str]:
    """构造与宿主无关的子进程环境。

    隔离三件事，缺一即测试结果随**启动方式**变化（#54 之所以看起来"随机"）：

    1. **父进程 `GIT_*`**（pre-commit 等 hook 环境会设 `GIT_DIR`/`GIT_INDEX_FILE`…）：
       不剔除则 tmp repo 的 git 子进程会被重定向到外层仓库。
    2. **git 的全局/系统配置**（`~/.gitconfig`、`/etc/gitconfig`）：主机若有全局
       `core.hooksPath` 等配置会注入每个 tmp repo，且随机器/配置而变。
       设 `GIT_CONFIG_NOSYSTEM=1` + `GIT_CONFIG_GLOBAL` 指向空文件。
    3. **PATH 上的解释器**：`githooks/sprint-gate.sh` 开局要探测可用的 `python3`/`python`，
       探测不到就 `❌ Gate MS: working python/python3 not found in PATH.` 并 `exit 1`。
       这条判据实测是本批 3 条红（所有断言 `returncode == 0` 的用例）的**真因**：
       未激活 venv 启动 pytest 时宿主 PATH 里没有 `python`，WindowsApps 的 Store 存根
       是否可探到又取决于 PATH 顺序 ⇒ 同一棵树这次绿那次红。
       现把测试解释器目录置顶、剔除 WindowsApps，使解释器**必然**可探到且是真实可用的那个。
    """
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_CONFIG_GLOBAL"] = str(_EMPTY_GIT_CONFIG)
    env["PATH"] = _isolate_path(env.get("PATH"))
    return env


def _gate_bash() -> str:
    """门禁脚本最终经由哪个 bash 执行（与 `_run_gate` 保持一致，避免探针用错解释器）。

    实测在 WorkBuddy 沙箱里 `shutil.which("bash")` 可能解析到**内置 PortableGit**
    （自带 `/usr/bin/python3`，启动时还会把自己的 `/usr/bin` 塞回 PATH），而系统 Git 的
    `C:\\Program Files\\Git\\bin\\bash.exe` 不带 python。`_env_without_any_python` 必须探测
    与 `_run_gate` **同一个** bash，否则"无 python"判据会被 bash 自己的 PATH 重置悄悄破坏
    （#54 全量并发 flaky 的真根因）。这里把选择逻辑收敛到一处，两边共用。
    """
    git_bash = Path(os.environ.get("PROGRAMFILES", "")) / "Git" / "bin" / "bash.exe"
    return str(git_bash) if git_bash.exists() else (shutil.which("bash") or "")


def _dir_has_python(directory: Path) -> bool:
    """该目录里有没有可执行的 python（按**文件是否存在**判，不按目录名猜）。"""
    return (directory / "python.exe").exists() or (directory / "python3.exe").exists()


def _path_entries(path_value: str | None) -> list[Path]:
    """把 PATH 字符串拆成"真实存在的目录"列表，保留顺序。

    分两步写（先拆、再过滤为空、再筛存在）而不是一行里叠三个 `if`：
    后者被 lizard 判 CCN 6，而本仓要求测试代码也 ≤ 5（xp-gate#634 之前的现状）。
    """
    raw = (path_value or "").split(os.pathsep)
    entries = [Path(item) for item in raw]
    return [entry for entry in entries if _is_existing_dir(entry)]


def _is_existing_dir(entry: Path) -> bool:
    """空串会被 `Path("")` 变成 `.`（当前目录），必须显式排除。"""
    return bool(entry.name or str(entry) not in ("", ".")) and entry.is_dir()


def _python_free_entries(env_path: str | None, must_keep: set[str]) -> list[str]:
    """从 PATH 里挑出"不含 python、也不是必须保留目录"的条目。

    拆出来是为了让主函数留在 CCN ≤ 5（原先三个 `continue` 分支叠在一个 for 里）。
    """
    kept: list[str] = []
    for directory in _path_entries(env_path):
        if _dir_has_python(directory):
            continue
        resolved = str(directory.resolve())
        if resolved in must_keep or resolved == _interpreter_dir():
            continue
        kept.append(resolved)
    return kept


def _must_keep_dirs(git_path: str | None, bash: str) -> list[str]:
    """git 与 bash 所在目录必须保留（否则门禁脚本连 git 都调不到）。"""
    parents: list[str] = []
    for part in (git_path, bash):
        if not part:
            continue
        parent = str(Path(part).resolve().parent)
        if parent not in parents:
            parents.append(parent)
    return parents


def _env_without_any_python() -> dict[str, str] | None:
    """反向判据用的环境：保留 git 与 bash，但 PATH 上**任何**可执行的 python 都不留。

    判据是"该目录里有没有 `python.exe`/`python3.exe`"，不是目录名——写死目录名就变成
    一条只在本机成立的假设（本仓反复踩过的"本机绿、别处红"）。
    返回 `None` 表示这台机器组不出这样的环境（例如 git 与 python 装在同一个目录，或
    bash 自带/重置 PATH 后又找到 python），调用方据此 skip，而不是给出一条假绿断言。

    为什么还要在 bash 里**实跑一遍**：Python 进程从 PATH 剔 python 只对"本进程直接拉起"
    的子进程有效；Windows Git Bash 启动时会**重置 PATH**（把自己的 `/usr/bin` 塞回），
    若那个 bash 恰好自带 `/usr/bin/python3`（如 WorkBuddy 内置 PortableGit），门禁脚本仍会
    找到 python 而静默放行。所以必须用 `_run_gate` 将要用的那个 bash 实跑探测，探到就 skip。

    本函数原先 CCN 17（三段 `continue` 分支 + 两处 `or` 探测 + 两处早退）。
    现拆出 `_dir_has_python` / `_path_entries` / `_python_free_entries` / `_must_keep_dirs`，
    主函数只留编排逻辑。
    """
    env = _clean_git_env()
    bash = _gate_bash()
    git_path = shutil.which("git")
    if git_path is None or not bash:
        return None
    kept = _must_keep_dirs(git_path, bash)
    kept.extend(_python_free_entries(env.get("PATH"), set(kept)))
    env["PATH"] = os.pathsep.join(kept)
    if _path_has_python(env["PATH"]):
        return None
    # bash 启动会重置 PATH——用实际执行门禁的同一个 bash 实跑探测，仍能探到 python 就组不出
    # 这样的环境，必须 skip，否则断言会因 bash 自带解释器而假红。
    if _bash_finds_python(bash, env):
        return None
    return env


def _path_has_python(path_value: str) -> bool:
    """PATH 上还能否找到 python / python3。"""
    return bool(shutil.which("python", path=path_value) or shutil.which("python3", path=path_value))


def _bash_finds_python(bash: str, env: dict[str, str]) -> bool:
    """用**实际执行门禁的那个 bash** 探测一次 PATH 上能否找到 python。"""
    probe = subprocess.run(
        [bash, "-c", "command -v python3 || command -v python || true"],
        env=env,
        capture_output=True,
        text=True,
    )
    return bool(probe.stdout.strip())


def _make_gate_repo(tmp_path: Path, include_alignment_script: bool) -> tuple[Path, Path]:
    """搭出临时仓库骨架（githooks/ 与 .sprint-state/），返回 (repo, state_dir)。"""
    repo = tmp_path / "repo"
    state_dir = repo / ".sprint-state"
    hooks_dir = repo / "githooks"
    state_dir.mkdir(parents=True)
    hooks_dir.mkdir()

    source_gate = _REPO_ROOT / "githooks" / "sprint-gate.sh"
    gate = hooks_dir / "sprint-gate.sh"
    gate.write_text(source_gate.read_text(encoding="utf-8"), encoding="utf-8")
    # Check 4 调的是仓库里的核对脚本；夹具必须把它一并带进临时仓库，否则
    # "脚本缺失"那条分支会替主分支说话（门禁看着跑了，其实没跑）。
    scripts_dir = repo / "scripts"
    scripts_dir.mkdir()
    if include_alignment_script:
        shutil.copy(_REPO_ROOT / "scripts" / "check_alignment_evidence.py", scripts_dir)
    return repo, state_dir


def _write_sprint_state(
    state_dir: Path, branch: str, merged: Any, include_merged: bool, completed_phases: int
) -> None:
    """写 `sprint-state.json`：`phase_history` 的条数由 `completed_phases` 决定。"""
    isolation: dict[str, Any] = {"branch": branch}
    if include_merged:
        isolation["merged"] = merged
    history = [
        {"phase": i, "phase_name": f"P{i}", "status": "completed"}
        for i in range(1, completed_phases + 1)
    ]
    (state_dir / "sprint-state.json").write_text(
        json.dumps(
            {
                "isolation": isolation,
                "phase": 6,
                "status": "user_acceptance_pending",
                "phase_history": history,
            }
        ),
        encoding="utf-8",
    )


def _init_fixture_repo(repo: Path, env: dict[str, str]) -> None:
    """初始化临时 git 仓库并提交夹具内容。"""
    (repo / ".no-hooks").mkdir()
    setup_commands: list[list[str]] = [
        ["git", "init", "-q"],
        ["git", "checkout", "-q", "-b", "chore/handoff"],
        ["git", "config", "core.hooksPath", ".no-hooks"],
        ["git", "config", "user.email", "test@example.com"],
        ["git", "config", "user.name", "Test"],
        ["git", "add", "."],
        ["git", "commit", "-q", "-m", "test fixture"],
    ]
    for cmd in setup_commands:
        subprocess.run(cmd, cwd=repo, check=True, env=env)


def _run_gate(
    tmp_path: Path,
    merged: Any,
    branch: str = "master",
    include_merged: bool = True,
    env: dict[str, str] | None = None,
    completed_phases: int = 0,
    fresh_alignment_evidence: bool = False,
    include_alignment_script: bool = True,
) -> subprocess.CompletedProcess[str]:
    """在临时 git 仓库里跑一次 `sprint-gate.sh --pre-push`。

    `env` 缺省走 `_clean_git_env()`（自洽环境）；只有反向判据那条测试才显式传，
    用来锁"门禁在缺解释器时必须点名报错"，而不是让它随宿主变化。

    `completed_phases` 决定 `phase_history` 里写几条 completed（#57 的 Check 4 只在
    >= 4 时触发）。`fresh_alignment_evidence` 则顺手把一份**属于本临时仓库**的对齐证据
    摆好（spec_hash 与 head_commit 都对得上），用来验"新鲜证据不报警"的反向判据。

    夹具搭建已拆成 `_make_gate_repo` / `_write_sprint_state` / `_init_fixture_repo` /
    `_write_alignment_evidence`，本函数只负责按顺序调用并返回门禁进程结果（CCN 9 → ≤5）。
    """
    bash = _gate_bash()
    if not bash:
        pytest.skip("bash is required for sprint gate tests")

    env = _clean_git_env() if env is None else env

    repo, state_dir = _make_gate_repo(tmp_path, include_alignment_script)
    _write_sprint_state(state_dir, branch, merged, include_merged, completed_phases)
    if fresh_alignment_evidence:
        (state_dir / "specification.yaml").write_text("requirements: []\n", encoding="utf-8")

    _init_fixture_repo(repo, env)

    if fresh_alignment_evidence:
        _write_alignment_evidence(repo, state_dir, env)

    return _invoke_gate(repo, bash, env, fresh_alignment_evidence)


def _write_alignment_evidence(repo: Path, state_dir: Path, env: dict[str, str]) -> None:
    """摆一份**属于本临时仓库**的对齐证据（spec_hash 与 head_commit 都对得上）。

    这份证据必须由本仓库自己的 HEAD 与 spec 算出，否则验的是"随便一份报告"，
    而不是"新鲜证据不报警"这个反向判据。
    """
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
        env=env,
    ).stdout.strip()
    spec_bytes = (state_dir / "specification.yaml").read_bytes()
    out = state_dir / "phase-outputs"
    out.mkdir(parents=True, exist_ok=True)
    (out / "test-alignment-report.json").write_text(
        json.dumps(
            {
                "alignment_status": "PASS",
                "score": 100.0,
                "head_commit": head,
                "spec_hash": hashlib.sha256(spec_bytes).hexdigest(),
                "misaligned_tests": [],
            }
        ),
        encoding="utf-8",
    )


def _invoke_gate(
    repo: Path, bash: str, env: dict[str, str], fresh_alignment_evidence: bool
) -> subprocess.CompletedProcess[str]:
    """真正调起 `sprint-gate.sh --pre-push` 并返回进程结果。"""
    gate = repo / "githooks" / "sprint-gate.sh"
    return subprocess.run(
        [bash, str(gate), "--pre-push"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


def test_merged_sprint_does_not_block_new_branch(tmp_path: Path) -> None:
    result = _run_gate(tmp_path, True)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "completed sprint" in result.stdout


@pytest.mark.parametrize("merged", [False, "true", "false", "TRUE", 1, 0, None, [], {}])
def test_non_true_merged_values_do_not_bypass_branch_mismatch(tmp_path: Path, merged: Any) -> None:
    result = _run_gate(tmp_path, merged)

    assert result.returncode != 0
    assert "completed sprint" not in result.stdout


def test_missing_merged_does_not_bypass_branch_mismatch(tmp_path: Path) -> None:
    result = _run_gate(tmp_path, None, include_merged=False)

    assert result.returncode != 0
    assert "completed sprint" not in result.stdout


def test_matching_branch_with_unmerged_sprint_passes(tmp_path: Path) -> None:
    result = _run_gate(tmp_path, False, branch="chore/handoff")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "PASS" in result.stdout


def test_legacy_state_without_merged_passes_on_matching_branch(tmp_path: Path) -> None:
    result = _run_gate(tmp_path, None, branch="chore/handoff", include_merged=False)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "PASS" in result.stdout


# ---------------------------------------------------------------------------
# #54 的收口判据：随机性来自宿主 PATH，不是框架抖动
# ---------------------------------------------------------------------------


def test_interpreter_dir_leads_path_and_store_stub_is_dropped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`_isolate_path` 必须把测试解释器目录置顶，并剔除 Windows Store 存根目录。

    置顶（不是追加）是这条判据的重点：追加时 `python3` 仍可能先命中 WindowsApps 的存根，
    探测结果就还随宿主 PATH 顺序变。夹具路径按平台给**同构**形态——`os.pathsep` 在 Linux
    是 `:`，Windows 盘符路径会被它劈碎（2026-10-06 CI 三版本实测）。
    """
    if sys.platform == "win32":
        store_stub, unrelated = r"C:\Users\x\AppData\Local\Microsoft\WindowsApps", "C:\\some\\dir"
    else:
        store_stub, unrelated = "/home/x/AppData/Local/Microsoft/WindowsApps", "/some/dir"
    host_path = os.pathsep.join([store_stub, unrelated])
    monkeypatch.setenv("PATH", host_path)

    result_path = _isolate_path(os.environ["PATH"])
    parts = result_path.split(os.pathsep)

    assert parts[0] == _interpreter_dir(), f"解释器目录未置顶：{parts[:3]}"
    assert not any(_WINDOWS_APPS_HINT in p for p in parts), f"Store 存根目录没被剔除：{parts}"
    assert unrelated in parts, "无关宿主目录不应被顺手删掉"


def test_path_isolation_is_the_same_no_matter_how_the_host_looks() -> None:
    """宿主 PATH 三种形态（有 venv / 只有 Store 存根 / 什么都没有）下，
    `_clean_git_env()` 给出的 PATH 必须**首项同为解释器目录且都不含存根目录**。

    这就是"同一条命令这次绿那次红"的机理面：判定不依赖宿主有什么。
    路径同样按平台给同构形态（WindowsApps 子串在两侧都是剔除判据）。
    """
    if sys.platform == "win32":
        store_stub = r"C:\Users\x\AppData\Local\Microsoft\WindowsApps"
    else:
        store_stub = "/home/x/AppData/Local/Microsoft/WindowsApps"
    variants = [
        os.pathsep.join([_interpreter_dir(), store_stub]),
        store_stub,
        "",
    ]
    for host_path in variants:
        env = _clean_git_env()
        env["PATH"] = _isolate_path(host_path)
        parts = env["PATH"].split(os.pathsep)
        assert parts[0] == _interpreter_dir(), f"宿主变体 {host_path!r} 下未置顶"
        assert not any(_WINDOWS_APPS_HINT in p for p in parts)
        assert (Path(_interpreter_dir()) / "python.exe").exists() or sys.platform != "win32", (
            "置顶目录里必须有可执行的 python，否则置顶只是自我安慰"
        )


def test_gate_blocks_by_naming_missing_python(tmp_path: Path) -> None:
    """反向判据（#54 AC3）：故意注入"PATH 上没有 python"这一污染，
    **确定地**变红且点名原因。

    为什么需要这条：本文件原来的三条红看起来像"随机换名的 flaky"，实为宿主 PATH 缺
    解释器 ⇒ 门禁脚本开局 `exit 1`。把"缺解释器"变成一条**必红且有可读原因**的断言，
    下次再出现这类红就能一眼分辨是环境问题，而不是怀疑测试抖动。
    """
    env = _env_without_any_python()
    if env is None:
        pytest.skip("这台机器组不出'PATH 上无任何 python'的环境（git 与 python 同目录）")

    result = _run_gate(tmp_path, True, env=env)

    assert result.returncode != 0, "缺解释器时门禁必须拦，不能静默放行"
    assert "python" in (result.stdout + result.stderr).lower(), (
        f"拦截必须点名原因，实测输出：{result.stdout + result.stderr!r}"
    )


class TestPhase4AlignmentEvidence:
    """#57：声称 Phase 4 完成时，对齐证据必须**当场可复核**，不能靠历史文件。

    上游 `xp-gate check-alignment` 在没写出报告时也 `exit 0`，而门禁读的是
    `.sprint-state/phase-outputs/test-alignment-report.json` —— 于是"没产出"与"上一轮的
    旧报告"都长得像通过。本类锁的是仓库侧那半：核对脚本被真的调用、报警有可读原因、
    新鲜证据不报警（反向判据），以及"还没到 Phase 4"时不该有无谓的噪音。
    """

    def test_claimed_phase4_without_evidence_is_surfaced(self, tmp_path: Path) -> None:
        result = _run_gate(tmp_path, False, branch="chore/handoff", completed_phases=4)
        out = result.stdout + result.stderr
        assert "对齐证据不可信" in out, f"证据缺失必须报警，实测：{out!r}"
        assert "python scripts/generate_alignment_report.py" in out, "报警要能直接照做"
        # 目前定的是"报警不阻断"（翻红属 #57 的待裁定项）——这条断言把决定钉在这里，
        # 谁改成阻断都必须顺手改这条，而不是让行为悄悄漂移。
        assert result.returncode == 0

    def test_fresh_evidence_produces_no_warning(self, tmp_path: Path) -> None:
        """反向判据：spec_hash 与 head_commit 都对得上的证据**不得**报警。"""
        result = _run_gate(
            tmp_path,
            False,
            branch="chore/handoff",
            completed_phases=4,
            fresh_alignment_evidence=True,
        )
        out = result.stdout + result.stderr
        assert "对齐证据" not in out, f"新鲜证据被报警 ⇒ 门禁恒红 ⇒ 另一种假门禁：{out!r}"
        assert result.returncode == 0

    def test_check_is_skipped_before_phase4(self, tmp_path: Path) -> None:
        result = _run_gate(tmp_path, False, branch="chore/handoff", completed_phases=3)
        assert "对齐证据" not in result.stdout + result.stderr

    def test_missing_checker_script_is_surfaced_not_silently_skipped(self, tmp_path: Path) -> None:
        """核对脚本本身缺失时也必须出声——静默跳过就是 #57 的原病灶。"""
        result = _run_gate(
            tmp_path,
            False,
            branch="chore/handoff",
            completed_phases=4,
            include_alignment_script=False,
        )
        out = result.stdout + result.stderr
        assert "核对脚本缺失" in out, f"实测：{out!r}"


# ---------------------------------------------------------------------------
# --pre-commit 模式：xp-gate 0.37.3 的 Gate 11 调的是这个模式
#
# 缺这个模式时本脚本打 Usage 并 exit 1 ⇒ **每一次提交**都被 Gate 11 拦死，与 sprint
# 状态无关；而 project-first 的模块解析顺序让仓库这份成为实际执行的那份。
# 判决口径必须与 hooks/lib/sprint-gate-report.sh 对得上：一行扁平 JSON、
# decision ∈ allow|deny|skip，且只有 allow_reason=checks-passed 才配得上 PASSED。
# ---------------------------------------------------------------------------

_APPROVED_REVIEW = {"verdict": "APPROVED", "timestamp": "2026-11-03T07:00:00Z"}


def _state(phase: int = 4, status: str = "in_progress", days_open: int = 0) -> dict[str, Any]:
    """一份最小 sprint 状态；`days_open` 决定 started_at 距今多久（超期判据用）。"""
    started = datetime.now(timezone.utc) - timedelta(days=days_open)
    return {
        "phase": phase,
        "status": status,
        "started_at": started.isoformat().replace("+00:00", "Z"),
        "isolation": {"branch": "chore/handoff", "merged": False},
        "phase_history": [],
    }


def _pre_commit_fixture(
    tmp_path: Path, state: dict[str, Any] | None, review: dict[str, Any] | None
) -> tuple[Path, dict[str, str]]:
    """搭临时仓库并写入状态/评审结论，返回 (repo, env)。

    `None` 表示**不写该文件**："文件缺失"与"内容不对"是两条不同的判决路径，
    夹具必须能分别构造，否则两条用例测的是同一条分支。
    """
    if not _gate_bash():
        pytest.skip("bash is required for sprint gate tests")
    env = _clean_git_env()
    repo, state_dir = _make_gate_repo(tmp_path, False)
    if state is not None:
        (state_dir / "sprint-state.json").write_text(
            json.dumps(state, ensure_ascii=False), encoding="utf-8"
        )
    if review is not None:
        (state_dir / "delphi-reviewed.json").write_text(
            json.dumps(review, ensure_ascii=False), encoding="utf-8"
        )
    _init_fixture_repo(repo, env)
    return repo, env


def _invoke_mode(repo: Path, env: dict[str, str], mode: str) -> subprocess.CompletedProcess[str]:
    """按指定模式调起门禁（`_invoke_gate` 只跑 --pre-push，保持原样不动）。"""
    return subprocess.run(
        [_gate_bash(), str(repo / "githooks" / "sprint-gate.sh"), mode],
        cwd=repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        env=env,
    )


def _decision(result: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    """取最后一行 JSON —— 与钩子 `sed … | tail -1` 的取值口径一致。"""
    lines = [line for line in result.stdout.splitlines() if line.strip().startswith("{")]
    assert lines, f"pre-commit 必须给出 JSON decision，实测：{result.stdout + result.stderr!r}"
    payload: dict[str, Any] = json.loads(lines[-1])
    return payload


class TestPreCommitMode:
    def test_approved_sprint_is_allowed_with_checks_passed(self, tmp_path: Path) -> None:
        repo, env = _pre_commit_fixture(tmp_path, _state(), _APPROVED_REVIEW)
        result = _invoke_mode(repo, env, "--pre-commit")

        assert result.returncode == 0, result.stdout + result.stderr
        decision = _decision(result)
        assert decision["decision"] == "allow"
        # 只有 checks-passed 让钩子记 PASSED；其余 allow 一律读作 SKIP（上游 #584）。
        assert decision["allow_reason"] == "checks-passed"
        json_lines = [ln for ln in result.stdout.splitlines() if ln.strip().startswith("{")]
        assert len(json_lines) == 1, f"判决必须是单行扁平 JSON：{result.stdout!r}"

    def test_missing_delphi_review_denies(self, tmp_path: Path) -> None:
        repo, env = _pre_commit_fixture(tmp_path, _state(), None)
        result = _invoke_mode(repo, env, "--pre-commit")

        assert result.returncode != 0, "phase >= 1 却没有评审结论时必须拦"
        decision = _decision(result)
        assert decision["decision"] == "deny"
        assert "delphi" in decision["reason"].lower()

    @pytest.mark.parametrize("verdict", ["REQUEST_CHANGES", "APPROVED_WITH_CONDITIONS", ""])
    def test_non_approved_verdict_denies(self, tmp_path: Path, verdict: str) -> None:
        repo, env = _pre_commit_fixture(tmp_path, _state(), {"verdict": verdict})
        result = _invoke_mode(repo, env, "--pre-commit")

        assert result.returncode != 0
        assert _decision(result)["decision"] == "deny"

    def test_unparseable_delphi_review_denies(self, tmp_path: Path) -> None:
        repo, env = _pre_commit_fixture(tmp_path, _state(), _APPROVED_REVIEW)
        (repo / ".sprint-state" / "delphi-reviewed.json").write_text("{not json", encoding="utf-8")
        result = _invoke_mode(repo, env, "--pre-commit")

        assert result.returncode != 0
        assert _decision(result)["decision"] == "deny"

    def test_unparseable_sprint_state_denies_not_skips(self, tmp_path: Path) -> None:
        """本仓比上游严：上游此处 skip+warning（fail-open），读不懂的状态不得放行。"""
        repo, env = _pre_commit_fixture(tmp_path, _state(), _APPROVED_REVIEW)
        (repo / ".sprint-state" / "sprint-state.json").write_text("{not json", encoding="utf-8")
        result = _invoke_mode(repo, env, "--pre-commit")

        assert result.returncode != 0
        assert _decision(result)["decision"] == "deny"

    def test_non_boolean_merged_denies_in_pre_commit_too(self, tmp_path: Path) -> None:
        state = _state()
        state["isolation"]["merged"] = "true"
        repo, env = _pre_commit_fixture(tmp_path, state, _APPROVED_REVIEW)
        result = _invoke_mode(repo, env, "--pre-commit")

        assert result.returncode != 0
        assert _decision(result)["decision"] == "deny"

    def test_no_state_file_skips(self, tmp_path: Path) -> None:
        repo, env = _pre_commit_fixture(tmp_path, None, None)
        result = _invoke_mode(repo, env, "--pre-commit")

        assert result.returncode == 0
        assert _decision(result)["decision"] == "skip"

    def test_stale_in_progress_sprint_skips(self, tmp_path: Path) -> None:
        repo, env = _pre_commit_fixture(tmp_path, _state(days_open=30), _APPROVED_REVIEW)
        result = _invoke_mode(repo, env, "--pre-commit")

        assert result.returncode == 0
        decision = _decision(result)
        assert decision["decision"] == "skip"
        assert "STALE" in decision["reason"]

    def test_stale_threshold_is_configurable(self, tmp_path: Path) -> None:
        repo, env = _pre_commit_fixture(tmp_path, _state(days_open=3), _APPROVED_REVIEW)
        env["SPRINT_STALE_DAYS"] = "1"
        result = _invoke_mode(repo, env, "--pre-commit")

        assert result.returncode == 0
        assert _decision(result)["decision"] == "skip"

    def test_pre_plan_phase_allows_without_claiming_checks_passed(self, tmp_path: Path) -> None:
        repo, env = _pre_commit_fixture(tmp_path, _state(phase=0), None)
        result = _invoke_mode(repo, env, "--pre-commit")

        assert result.returncode == 0
        decision = _decision(result)
        assert decision["decision"] == "allow"
        assert decision["allow_reason"] == "phase-not-reached"

    def test_usage_error_names_both_modes(self, tmp_path: Path) -> None:
        repo, env = _pre_commit_fixture(tmp_path, _state(), _APPROVED_REVIEW)
        result = _invoke_mode(repo, env, "--definitely-not-a-mode")

        assert result.returncode != 0
        assert "--pre-commit" in result.stdout
        assert "--pre-push" in result.stdout

    def test_missing_python_denies_with_a_recognisable_decision(self, tmp_path: Path) -> None:
        """缺解释器时若只打人类文本，钩子会记 "no recognisable decision" **并判 PASSED**。"""
        env_without_python = _env_without_any_python()
        if env_without_python is None:
            pytest.skip("这台机器组不出'PATH 上无任何 python'的环境")
        repo, _env = _pre_commit_fixture(tmp_path, _state(), _APPROVED_REVIEW)
        result = _invoke_mode(repo, env_without_python, "--pre-commit")

        assert result.returncode != 0
        decision = _decision(result)
        assert decision["decision"] == "deny"
        assert "python" in decision["reason"].lower()


class TestStateFileIsReadAsUtf8:
    """Windows 上 `open()` 默认 cp936：含中文的状态文件会被读成 UnicodeDecodeError，
    门禁于是报 "invalid JSON" —— 连 --pre-push 都推不出去（实测 0xaa @ position 119）。
    """

    def test_chinese_state_file_parses_in_both_modes(self, tmp_path: Path) -> None:
        state = _state()
        state["task_description"] = "故障复盘结论回写 —— 🔴 只在云端结论为空时写入"
        repo, env = _pre_commit_fixture(tmp_path, state, _APPROVED_REVIEW)
        # tests/conftest.py 给子进程默认开 PYTHONUTF8=1，那会把这条缺陷**掩盖掉**
        # （实测：开着时旧脚本也绿）。真实 git 钩子环境不设它，所以这里显式关掉，
        # 让子进程按宿主 locale 解码 —— 与门禁实际运行时的条件一致。
        env["PYTHONUTF8"] = "0"

        pre_commit = _invoke_mode(repo, env, "--pre-commit")
        assert pre_commit.returncode == 0, pre_commit.stdout + pre_commit.stderr
        assert _decision(pre_commit)["decision"] == "allow"

        pre_push = _invoke_mode(repo, env, "--pre-push")
        assert "invalid JSON" not in pre_push.stdout + pre_push.stderr
        assert pre_push.returncode == 0, pre_push.stdout + pre_push.stderr

    def test_every_state_file_open_declares_encoding(self) -> None:
        """文本锁：行为判据在 UTF-8 locale 的机器上会假绿（旧代码也过），
        所以"显式给 encoding"这件事必须另有一条与宿主 locale 无关的判据。
        """
        text = (_REPO_ROOT / "githooks" / "sprint-gate.sh").read_text(encoding="utf-8")
        code = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))
        calls = re.findall(r"open\([^)]*\)", code)
        assert calls, "脚本里应当有读状态文件的 open() 调用"
        bare = [call for call in calls if "encoding=" not in call]
        assert not bare, f"这些 open() 没声明 encoding，会按宿主 locale 解码：{bare}"
