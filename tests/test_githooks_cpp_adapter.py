"""C++ 适配器的测试退出码回归锁：ctest / make test 失败不能被 tail 吞掉。"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ADAPTER = Path(__file__).resolve().parents[1] / "githooks" / "adapters" / "cpp.sh"

pytestmark = pytest.mark.skipif(
    shutil.which("bash") is None,
    reason="需要 bash 才能 source C++ 适配器",
)


def _run_tests(tmp_path: Path, fake_tools: dict[str, str]) -> subprocess.CompletedProcess[str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in fake_tools.items():
        script = bin_dir / name
        script.write_text(f"#!/usr/bin/env bash\n{body}\n", encoding="utf-8")
        script.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ.get('PATH', '')}"}
    return subprocess.run(
        ["bash", "-c", f'source "{ADAPTER}"; run_tests'],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_make_test_failure_is_propagated(tmp_path: Path) -> None:
    (tmp_path / "Makefile").write_text("all:\n\t@true\n", encoding="utf-8")
    result = _run_tests(
        tmp_path,
        {"make": 'if [ "$1" = "test" ]; then exit 7; fi\nexit 0'},
    )
    assert result.returncode == 7, result.stderr


def test_ctest_failure_is_propagated(tmp_path: Path) -> None:
    (tmp_path / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 3.16)\n", encoding="utf-8"
    )
    (tmp_path / "build").mkdir()
    result = _run_tests(tmp_path, {"cmake": "exit 0", "ctest": "exit 9"})
    assert result.returncode == 9, result.stderr
