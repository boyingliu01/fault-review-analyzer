"""仓内 `--basetemp` 命名守卫的判据（机制见 tests/pytest_basetemp_guard.py）。

锁三件事：
1. 合规判定本身（仓内固定名放行 / 仓内新名字拒绝 / 工作区根目录拒绝 / 系统临时目录放行）；
2. 真跑一次 pytest，确认违规名在**创建任何目录之前**以 exit 4 失败；
3. `pyproject.toml` 的 addopts 仍带着仓内默认 basetemp（否则"随手加后缀"的动机回归）。
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from tests.pytest_basetemp_guard import ALLOWED_IN_REPO_BASETEMPS, validate_basetemp

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestValidateBasetemp:
    def test_no_basetemp_is_allowed(self) -> None:
        assert validate_basetemp(None, REPO_ROOT, REPO_ROOT) is None

    @pytest.mark.parametrize("name", sorted(ALLOWED_IN_REPO_BASETEMPS))
    def test_allowed_repo_names_pass(self, name: str) -> None:
        assert validate_basetemp(name, REPO_ROOT, REPO_ROOT) is None

    @pytest.mark.parametrize("name", [".pytest-tmp/popen-gw3", ".pytest-tmp-ci/popen-gw0"])
    def test_xdist_worker_subdirs_pass(self, name: str) -> None:
        # xdist 给每个 worker 传 <basetemp>/popen-gwN，不能误杀
        assert validate_basetemp(name, REPO_ROOT, REPO_ROOT) is None

    @pytest.mark.parametrize(
        "name",
        [".pytest-tmp-gate2", ".pytest-tmp-verify7", ".pytest-tmp-p4", ".verify-tmp"],
    )
    def test_stray_repo_names_are_rejected(self, name: str) -> None:
        message = validate_basetemp(name, REPO_ROOT, REPO_ROOT)
        assert message is not None
        assert ".pytest-tmp" in message
        assert "仓库外" in message

    def test_stray_name_with_nested_subdir_is_rejected(self) -> None:
        assert validate_basetemp(".pytest-tmp-gate2/popen-gw0", REPO_ROOT, REPO_ROOT) is not None

    def test_basetemp_outside_repo_is_allowed(self) -> None:
        outside = Path(tempfile.gettempdir()) / "pytest-basetemp-outside"
        assert validate_basetemp(str(outside), REPO_ROOT, REPO_ROOT) is None

    def test_workspace_sibling_is_rejected(self) -> None:
        # 2026-11-18：工作区根目录下按后缀增殖的 tmp-pytest-* 就是从这里来的
        stray = REPO_ROOT.parent / "tmp-pytest-p1b2"
        message = validate_basetemp(str(stray), REPO_ROOT, REPO_ROOT)
        assert message is not None
        assert "工作区根目录" in message
        assert "系统临时目录" in message

    def test_relative_escape_to_workspace_is_rejected(self) -> None:
        message = validate_basetemp("../pytest-basetemp-outside", REPO_ROOT, REPO_ROOT)
        assert message is not None
        assert "工作区根目录" in message


class TestPytestActuallyRejects:
    def test_stray_basetemp_exits_4_before_creating_dir(self) -> None:
        stray = REPO_ROOT / ".pytest-tmp-bogus"
        assert not stray.exists()
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-o",
                "addopts=",
                "-p",
                "no:cacheprovider",
                "--collect-only",
                "-q",
                "--basetemp=.pytest-tmp-bogus",
                "tests/test_pytest_basetemp_policy.py",
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=180,
        )
        output = result.stdout + result.stderr
        assert result.returncode == 4, output
        assert ".pytest-tmp" in output
        assert not stray.exists()


class TestAddoptsKeepsCanonicalDefault:
    def test_pyproject_addopts_pins_repo_basetemp(self, pytestconfig: pytest.Config) -> None:
        assert "--basetemp=.pytest-tmp" in pytestconfig.getini("addopts")
