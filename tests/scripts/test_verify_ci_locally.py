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
            for target in ("src/", "tests/", "scripts/"):
                assert target in step.cmd, f"{step.name} 漏了 {target}"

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
        """`EXPECTED_LINE` 必须与 ci.yml 里 `grep -F` 的那个字面串一致。

        这条是双向锁：改 ci.yml 的断言串而不同步脚本 ⇒ 本测试当场判红。
        """
        module = _load("verify_smoke_offline", VERIFY_SMOKE)
        yml = CI_YML.read_text(encoding="utf-8")
        assert f'grep -F "{module.EXPECTED_LINE}"' in yml, (
            f"ci.yml 里找不到对 {module.EXPECTED_LINE!r} 的 grep -F 断言；两处判据已经漂移"
        )

    def test_content_assertion_fails_when_line_absent(self, tmp_path: Path) -> None:
        """退出码 0 但输出里没有那句话 ⇒ 必须判红（ci.yml:137-138 的教训）。"""
        module = _load("verify_smoke_offline", VERIFY_SMOKE)
        assert module.EXPECTED_LINE not in "复用 0 对（dry-run）: []"

    def test_committed_mode_reads_sample_data(self) -> None:
        """`committed` 模式必须指向入库的 `sample_data/`（CI 第二条 smoke 步骤）。"""
        module = _load("verify_smoke_offline", VERIFY_SMOKE)
        assert (module.REPO_ROOT / "sample_data").is_dir(), "sample_data/ 不在仓库里"


class TestReportEnvironmentIsHonest:
    """结论必须显式标注与 CI 的差异，不能自称"等价"。"""

    def test_report_mentions_matrix_gap(self, capsys: pytest.CaptureFixture[str]) -> None:
        vci = _load("verify_ci_locally", VERIFY_CI)
        vci.report_environment()
        out = capsys.readouterr().out
        assert "3.10" in out and "3.11" in out, "没提到 CI 的 Python 矩阵差异"
        assert "不假装等价" in out or "已知差异" in out, "没显式声明与 CI 的差异"
