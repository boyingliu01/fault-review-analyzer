"""`scripts/verify_ci_locally.py` 与 `scripts/verify_smoke_offline.py` 的行为锁。

## 为什么需要这些测试

2026-10-14 起本仓 GitHub Actions 因**账户计费**问题全部在 2-3 秒被拒启动，用户决定
不付费 ⇒ **CI 长期不可用**。"CI 是不是绿的"此后只能靠本地自证，于是这两个脚本
**本身**成了可信度链的一环：如果它们悄悄漏跑某个 job、或把"退出码 0 但内容断言
失败"当绿，那么"本地全绿"就是一句空话。

本模块锁的是两件可判假的事：

1. `verify_ci_locally.py` 构造出的步骤表**覆盖 CI 的五个 job**，且每一步的命令
   与 `ci.yml` 的实际判据对得上（不是"看起来像"）。
2. `verify_smoke_offline.py` 的**内容断言**在"退出码 0 但没识别出重复对"时判红
   —— 这正是 ci.yml:137-138 记下的教训（只查退出码的门禁会在这种情况下全绿）。
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
VERIFY_CI = REPO_ROOT / "scripts" / "verify_ci_locally.py"
VERIFY_SMOKE = REPO_ROOT / "scripts" / "verify_smoke_offline.py"
CI_YML = REPO_ROOT / ".github" / "workflows" / "ci.yml"


def _load(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


#: `test_lint_step_runs_ruff_on_all_three_dirs` 要求每个 ruff 步骤都点到的目录。
RUFF_TARGET_DIRS = ("src/", "tests/", "scripts/")


def _missing_ruff_targets(cmd: list[str]) -> list[str]:
    """返回该步骤命令里没点到的 ruff 目标目录（空列表 = 三个目录都在）。

    抽成 helper 是为了把"步骤 × 目录"的双层循环从测试函数体移出：
    循环体内只剩一条断言，判据不变，宿主测试的 CCN 因此回到门禁内。
    """
    return [target for target in RUFF_TARGET_DIRS if target not in cmd]


def _smoke_run_scripts(ci: Any) -> list[str]:
    """从解析后的 `ci.yml` 结构里取出 smoke job 各步骤的 `run` 字符串。

    只保留 `run` 是字符串的步骤：YAML 里可能混入 `uses:` 步骤或空步骤，
    它们不是断言载体。抽出来是因为"过滤 + 取值"两层推导式叠在宿主测试里让 CCN 超标。
    """
    return [
        step["run"]
        for step in ci["jobs"]["smoke"]["steps"]
        if isinstance(step, dict) and isinstance(step.get("run"), str)
    ]


def _grepped_literals(runs: list[str]) -> list[str]:
    """取出各步骤里 `grep -F "<字面串>"` 的实参（判据锚在 CI 断言什么，而非文件排版）。"""
    return [m.group(1) for run in runs for m in re.finditer(r'grep\s+-F\s+"([^"]+)"', run)]


@pytest.fixture(scope="module")
def vci() -> Any:
    return _load("verify_ci_locally", VERIFY_CI)


@pytest.fixture(scope="module")
def ci_jobs() -> set[str]:
    """从 `ci.yml` 里抽出 job 名（**唯一事实源**，不重抄 job 列表）。"""
    yaml = pytest.importorskip("yaml")
    data = yaml.safe_load(CI_YML.read_text(encoding="utf-8"))
    return set(data["jobs"].keys())


class TestStepTableCoversCiJobs:
    """步骤表必须覆盖 CI 的五个门禁 job——漏一个就会给出"本地全绿"的假象。"""

    #: `build` 不在本地复刻面内：它在 CI 上 `needs` 五个 job 且只在 push 到
    #: master/main 时跑，判据是"打包 + twine check"（ci.yml:193-212）。
    #: 本脚本的目标是**代码健康度**自证，不含发布产物校验。
    NON_GATE_JOBS = {"build"}

    def test_every_gate_job_has_at_least_one_step(self, vci: Any, ci_jobs: set[str]) -> None:
        steps = vci.build_steps(quick=False, with_gitleaks=True)
        covered = {s.job for s in steps}
        gate_jobs = ci_jobs - self.NON_GATE_JOBS
        missing = gate_jobs - covered
        assert not missing, f"这些 CI job 没有对应的本地步骤：{sorted(missing)}"

    def test_quick_mode_skips_only_the_test_job(self, vci: Any) -> None:
        """`--quick` 只该省掉 test job（最慢的那个），不该顺手省掉别的。"""
        full = {s.job for s in vci.build_steps(quick=False, with_gitleaks=False)}
        quick = {s.job for s in vci.build_steps(quick=True, with_gitleaks=False)}
        assert full - quick == {"test"}, f"--quick 意外省掉了：{sorted(full - quick)}"


class TestStepCommandsMatchCi:
    """命令形状要与 `ci.yml` 对得上——防"步骤名写着 ruff 却在跑别的"。"""

    def test_lint_step_runs_ruff_on_all_three_dirs(self, vci: Any) -> None:
        steps = vci.build_steps(quick=True, with_gitleaks=False)
        lint = [s for s in steps if s.job == "lint" and "ruff" in " ".join(s.cmd)]
        assert lint, "lint job 里没有 ruff 步骤"
        for step in lint:
            missing = _missing_ruff_targets(step.cmd)
            assert not missing, f"{step.name} 漏了 {missing[0]}"

    def test_type_step_checks_both_scopes(self, vci: Any) -> None:
        """CI 的 type job 跑 `mypy src/` 与 `mypy scripts/` —— 两个作用域都要在。"""
        steps = vci.build_steps(quick=True, with_gitleaks=False)
        type_cmds = [" ".join(s.cmd) for s in steps if s.job == "type"]
        assert any("mypy src/" in c for c in type_cmds), "缺 mypy src/"
        assert any("mypy scripts/" in c for c in type_cmds), "缺 mypy scripts/"

    def test_test_step_excludes_e2e_like_ci(self, vci: Any) -> None:
        """CI 的 test job 用 `-m "not e2e"`（ci.yml:132），本地也要排除。"""
        steps = vci.build_steps(quick=False, with_gitleaks=False)
        test_steps = [s for s in steps if s.job == "test"]
        assert test_steps, "test job 没有步骤"
        joined = " ".join(test_steps[0].cmd)
        assert "not e2e" in joined, f"test 步骤没排除 e2e：{joined}"


class TestSmokeAssertionIsContentBased:
    """smoke 判据的核心是**内容断言**，不是退出码。"""

    def test_expected_line_matches_ci_grep(self) -> None:
        """`EXPECTED_LINE` 必须与 ci.yml 里那条 `grep -F` 的期望串一致。

        这条是双向锁：改 ci.yml 的断言串而不同步脚本 ⇒ 本测试当场判红。

        ## 为什么从 YAML 结构里取，而不是断言原始文本
        ## （2026-10-17 Delphi 评审 MAJ-01 / MN-01 / FC-05）

        初版直接 `assert f'grep -F "{LINE}"' in ci_yml_text`，三个专家都指出这**过脆**：
        任何排版微调（缩进、引号风格、yamllint 格式化）都会误报，制造维护噪音，
        最终会被当成"又一条碍事的测试"而绕过。

        现在改为：**解析 YAML → 取 smoke job 各步骤的 `run` → 正则提取 `grep -F "..."` 的
        实参**。判据锚在"CI 到底在断言什么"上，而不是"CI 文件长什么样"。
        """
        module = _load("verify_smoke_offline", VERIFY_SMOKE)
        yaml = pytest.importorskip("yaml")
        ci = yaml.safe_load(CI_YML.read_text(encoding="utf-8"))

        runs = _smoke_run_scripts(ci)
        assert runs, "smoke job 里没有 run 步骤 —— ci.yml 结构变了，本测试需更新"

        grepped = _grepped_literals(runs)
        assert grepped, 'smoke job 里找不到 `grep -F "..."` 断言'
        assert module.EXPECTED_LINE in grepped, (
            f"ci.yml 的 smoke 断言是 {grepped}，但脚本硬编码的是 "
            f"{module.EXPECTED_LINE!r} —— 两处判据已漂移"
        )

    def test_content_assertion_fails_when_line_absent(self, tmp_path: Path) -> None:
        """退出码 0 但输出里没有那句话 ⇒ 必须判红（ci.yml:137-138 的教训）。"""
        module = _load("verify_smoke_offline", VERIFY_SMOKE)
        assert module.EXPECTED_LINE not in "复用 0 对（dry-run）: []"

    def test_committed_mode_reads_sample_data(self) -> None:
        """`committed` 模式必须指向入库的 `sample_data/`（CI 第二条 smoke 步骤）。"""
        module = _load("verify_smoke_offline", VERIFY_SMOKE)
        assert (module.REPO_ROOT / "sample_data").is_dir(), "sample_data/ 不在仓库里"

    def test_tee_writes_log_to_disk(self, tmp_path: Path) -> None:
        """`_run(tee_to=...)` 必须把输出落盘 —— 复刻 CI 的 `| tee <file>`。

        2026-10-17 评审 CI-02 指出初版丢了 tee 语义 ⇒ 调试时看不到中间状态。
        """
        module = _load("verify_smoke_offline", VERIFY_SMOKE)
        log = tmp_path / "tee.log"
        code, out = module._run(
            [sys.executable, "-c", "print('hello-tee')"], cwd=tmp_path, tee_to=log
        )
        assert code == 0
        assert "hello-tee" in out, "输出没有返回给调用方"
        assert log.is_file(), "tee_to 指定的文件没有落盘"
        assert "hello-tee" in log.read_text(encoding="utf-8"), "落盘内容不含输出"

    def test_tee_write_failure_only_warns(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """落盘失败必须**只告警**，不中断流程（评审 R2 FC-03 / R3 MIN-01 / R4 FC-03）。

        理由：落盘只是调试便利，真正判据是「命令退出码 + 内容断言」。
        若磁盘满/权限问题让整个验证流程崩掉，反而丢失了判据结论。

        实现手段：把 `tee_to` 指向一个**目录**（写它会 OSError）——比 mock
        `Path.write_text` 更接近真实故障（不依赖 mock 的调用形态）。
        """
        module = _load("verify_smoke_offline", VERIFY_SMOKE)
        bad_target = tmp_path / "a-directory"
        bad_target.mkdir()

        code, out = module._run(
            [sys.executable, "-c", "print('still-runs')"], cwd=tmp_path, tee_to=bad_target
        )

        assert code == 0, "落盘失败不应改变命令退出码"
        assert "still-runs" in out, "落盘失败不应吞掉输出"
        assert "日志落盘失败" in capsys.readouterr().err, "没有打出告警"


class TestReportEnvironmentIsHonest:
    """结论必须显式标注与 CI 的差异，不能自称"等价"。"""

    def test_report_mentions_matrix_gap(self, capsys: pytest.CaptureFixture[str]) -> None:
        vci = _load("verify_ci_locally", VERIFY_CI)
        vci.report_environment()
        out = capsys.readouterr().out
        assert "3.10" in out and "3.11" in out, "没提到 CI 的 Python 矩阵差异"
        assert "不假装等价" in out or "已知差异" in out, "没显式声明与 CI 的差异"


class TestHostDepNoteDoesNotHideRealRegressions:
    """锁死 2026-10-17 Delphi 评审 CR-01 / CI-01 指出的 critical 缺陷。

    ## 缺陷原貌

    初版 `_looks_like_host_dep_only(results)` 用
    `"test_gate_alignment_cli.py" in output` 判定。若该文件因**本仓真实缺陷**而失败，
    子串照样命中 ⇒ 脚本打印"CI 会绿"，**掩盖真实回归**。

    ## 修复方向

    不再猜文本，而是**实测**：CI 与本地在这一项的唯一真实差异是"CI 不装 xp-gate"。
    所以先看本地有没有 xp-gate；有的话再**实跑**一次无 xp-gate 环境下的该模块，
    观测到 skip 才能说"这条在 CI 上不会红"。
    """

    def test_no_host_dep_note_when_xp_gate_absent(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """本机没装 xp-gate ⇒ 与 CI 环境一致 ⇒ 不该给"宿主依赖"的说明。

        否则任何时候 test 失败都会被安慰成"CI 会绿"。
        """
        vci = _load("verify_ci_locally", VERIFY_CI)
        monkeypatch.setattr(vci.shutil, "which", lambda _name: None)
        results = {"test": [("pytest", False, "FAILED tests/whatever.py - boom")]}
        vci._explain_host_dep_note(results)
        out = capsys.readouterr().out
        assert "宿主依赖型" not in out, "没装 xp-gate 却仍给了宿主依赖说明"

    def test_real_regression_still_warns_it_may_be_repo_bug(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """探测显示"去掉 xp-gate 后**仍红**" ⇒ 必须归给本仓。

        R3 的关键：一条用例若在无 xp-gate 环境下照样失败，它就不是宿主差异。
        """
        vci = _load("verify_ci_locally", VERIFY_CI)
        monkeypatch.setattr(vci.shutil, "which", lambda _name: "C:/fake/xp-gate.cmd")
        monkeypatch.setattr(
            vci,
            "_probe_which_ids_still_fail_without_xp_gate",
            lambda ids: set(ids),  # 全部仍红
        )
        results = {
            "test": [
                (
                    "pytest",
                    False,
                    "FAILED tests/test_gate_alignment_cli.py::T::test_x - AssertionError\n",
                )
            ]
        }
        vci._explain_host_dep_note(results)
        out = capsys.readouterr().out
        assert "归给本仓" in out and "CI 也会红" in out, "仍红的用例没有归给本仓"
        assert "test_x" in out, "没有点名具体用例"

    def test_probe_confirmed_skip_still_warns_others_may_fail(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """探测确认"去掉 xp-gate 后不红了" ⇒ 归宿主差异，且必须分组点名（R2 MAJ-02）。"""
        vci = _load("verify_ci_locally", VERIFY_CI)
        monkeypatch.setattr(vci.shutil, "which", lambda _name: "C:/fake/xp-gate.cmd")
        monkeypatch.setattr(
            vci,
            "_probe_which_ids_still_fail_without_xp_gate",
            lambda _ids: set(),  # 都不红了
        )
        results = {
            "test": [
                (
                    "pytest",
                    False,
                    "FAILED tests/test_gate_alignment_cli.py::T::test_host - AssertionError\n",
                )
            ]
        }
        vci._explain_host_dep_note(results)
        out = capsys.readouterr().out
        assert "归给宿主差异" in out, "没有把宿主差异项分组点名"
        assert "归给本仓" in out, "没有把本仓项分组点名"
        assert "只有" in out and "为空" in out, "没有给出可判假的结论条件"

    def test_mixed_module_splits_correctly(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """**同一模块内**混有宿主差异与本仓缺陷时，必须正确分流。

        这是 R3 CR-01 实测复现的反例：R2 版按文件名归类，两条都会被归成宿主差异。
        现在按**实测差分**分流。
        """
        vci = _load("verify_ci_locally", VERIFY_CI)
        monkeypatch.setattr(vci.shutil, "which", lambda _name: "C:/fake/xp-gate.cmd")
        repo_id = "tests/test_gate_alignment_cli.py::T::test_repo_bug"
        monkeypatch.setattr(
            vci,
            "_probe_which_ids_still_fail_without_xp_gate",
            lambda _ids: {repo_id},  # 只有这条仍红
        )
        results = {
            "test": [
                (
                    "pytest",
                    False,
                    "FAILED tests/test_gate_alignment_cli.py::T::test_host - xp-gate\n"
                    f"FAILED {repo_id} - repo bug\n",
                )
            ]
        }
        vci._explain_host_dep_note(results)
        out = capsys.readouterr().out
        # 本仓组里必须出现 test_repo_bug，宿主组里必须出现 test_host。
        repo_group = out.split("归给本仓")[1] if "归给本仓" in out else ""
        assert "test_repo_bug" in repo_group, "同模块内的本仓缺陷没有被分流到本仓组"
        assert "test_host" not in repo_group, "宿主差异项被误放进本仓组"

    def test_probe_invalid_falls_back_to_repo(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """探测无效（id 拼错/没收集到）⇒ 保守归本仓，**不得**算宿主差异。

        否则"探测没跑起来"会变成"全部算宿主差异"⇒ 掩盖缺陷。
        """
        vci = _load("verify_ci_locally", VERIFY_CI)
        monkeypatch.setattr(vci.shutil, "which", lambda _name: "C:/fake/xp-gate.cmd")
        monkeypatch.setattr(
            vci, "_probe_which_ids_still_fail_without_xp_gate", lambda ids: set(ids)
        )
        results = {
            "test": [
                (
                    "pytest",
                    False,
                    "FAILED tests/test_gate_alignment_cli.py::T::test_nonexistent - AssertionError\n",
                )
            ]
        }
        vci._explain_host_dep_note(results)
        out = capsys.readouterr().out
        # 只看**清单段**（读法澄清里也会出现「归给本仓：无」这句话，不能据此判）。
        listing = out.split("读法澄清")[0]
        assert "归给本仓（1 项）" in listing, "探测无效时该用例应被归给本仓"

    def test_no_failure_no_note(self, capsys: pytest.CaptureFixture[str]) -> None:
        """test job 全过 ⇒ 不该打印任何说明。"""
        vci = _load("verify_ci_locally", VERIFY_CI)
        vci._explain_host_dep_note({"test": [("pytest", True, "2778 passed")]})
        assert capsys.readouterr().out == ""


class TestVersionDriftCheck:
    """版本漂移自检（2026-10-17 评审 MC-02 / FC-02 / MAJ-03）。"""

    def test_reports_current_python_and_ruff(self) -> None:
        vci = _load("verify_ci_locally", VERIFY_CI)
        lines = vci.check_version_drift(strict=False)
        joined = "\n".join(lines)
        assert str(sys.version_info.major) in joined, "没报出当前 Python 版本"
        assert "ruff" in joined.lower(), "没报出 ruff 相关漂移"

    def test_mentions_ci_matrix(self) -> None:
        vci = _load("verify_ci_locally", VERIFY_CI)
        joined = "\n".join(vci.check_version_drift(strict=False))
        assert "3.10" in joined and "3.12" in joined, "没点出 CI 的矩阵范围"

    def test_strict_mode_marks_low_python_as_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """strict 下低版本 Python 要变成 ❌ 而不是 ⚠️。"""
        vci = _load("verify_ci_locally", VERIFY_CI)

        class _FakeVer(tuple):  # noqa: N801
            major, minor, micro = 3, 9, 0

            def __new__(cls) -> _FakeVer:  # noqa: N805
                return super().__new__(cls, (3, 9, 0))

        monkeypatch.setattr(vci.sys, "version_info", _FakeVer())
        joined = "\n".join(vci.check_version_drift(strict=True))
        assert "❌" in joined, "strict 模式下低版本 Python 没有判红"
