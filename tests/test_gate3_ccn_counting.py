"""Gate 3 的计数与拦截契约（issue #94 的回归锁）。

实测缺陷（2026-11-18）：`githooks/gate-3.sh` 用 `grep "^Warning cnt"` 从 lizard 的
**表格**里数警告，而汇总行以 `Total nloc` 开头、`Warning cnt` 只是行中间的列名；
给显式文件参数时 lizard 连汇总块都不打印 ⇒ 计数恒 0 ⇒ 门禁恒 PASS（实测 CCN 20/22/14
的文件也打 PASSED）。此后按裁定改为**真拦**：超阈值 BLOCK，工具缺失/输出不可解析
同样 BLOCK（未知状态不读作干净）。

本文件不依赖真 lizard：在临时目录里放一个假 `lizard`，用它的固定输出驱动真实的
awk 计数与分支，因此锁的是本仓库这条实现，而不是宿主装了什么版本。

⚠️ 缺 bash 时整域 skip（CI 的 ubuntu runner 自带 bash，本地 Git Bash 亦在）。
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Final

import pytest

REPO_ROOT: Final = Path(__file__).resolve().parents[1]
GATE: Final = REPO_ROOT / "githooks" / "gate-3.sh"
BASH: Final[str | None] = shutil.which("bash")

pytestmark = pytest.mark.skipif(BASH is None, reason="需要 bash 执行门禁脚本")

_ROW_HIGH = '16,9,100,1,22,"f@1-3@src/a.py","src/a.py","f","f()",1,3\n'
_ROW_LOW = '4,2,12,1,4,"g@1-4@src/a.py","src/a.py","g","g()",1,4\n'

_FAKE_LIZARD: Final = f"""#!/bin/sh
mode="${{FAKE_LIZARD_MODE:-high}}"
case "$*" in *xp-gate-lizard-probe*) probe=1 ;; *) probe=0 ;; esac
case "$mode" in
  high) printf '%s' '{_ROW_HIGH}' ;;
  low) printf '%s' '{_ROW_LOW}' ;;
  probe_ok) [ "$probe" = 1 ] && printf '%s' '{_ROW_LOW}' ;;
  mainfail_probeok) [ "$probe" = 1 ] && printf '%s' '{_ROW_LOW}' || exit 1 ;;
  fail) exit 1 ;;
esac
exit 0
"""

#: 门禁被 source 进钩子进程，`exit 1` 直接结束本进程 ⇒ 用 EXIT trap 回读结论变量。
_HARNESS: Final = """#!/usr/bin/env bash
set -o pipefail
PROJECT_LANG=python
CHANGED_FILES="src/a.py"
gate_start_ms() { echo 0; }
record_gate_audit() { :; }
trap 'echo "STATUS=${GATE_3_STATUS} REASON=${GATE_3_REASON}"' EXIT
source "$1"
"""


def _write_exe(path: Path, text: str) -> None:
    path.write_bytes(text.encode("utf-8"))
    path.chmod(0o755)


def _write_grep_shim(fake_bin: Path) -> None:
    """极简 PATH 下门禁仍要能过滤扩展名：把真 grep 以绝对路径转出去。"""
    real = shutil.which("grep")
    assert real is not None, "宿主缺 grep，无法构造极简 PATH"
    _write_exe(fake_bin / "grep", f'#!/bin/sh\nexec "{Path(real).as_posix()}" "$@"\n')


def _prepare(tmp_path: Path) -> tuple[Path, Path, Path]:
    """返回 (harness, fake-bin, fake-home)。fake-bin 里只有假 lizard。"""
    harness = tmp_path / "run-gate3.sh"
    _write_exe(harness, _HARNESS)
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    _write_exe(fake_bin / "lizard", _FAKE_LIZARD)
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    return harness, fake_bin, fake_home


def _run(
    harness: Path,
    fake_bin: Path,
    fake_home: Path,
    mode: str,
    minimal_path: bool = False,
) -> subprocess.CompletedProcess[str]:
    path = str(fake_bin) if minimal_path else f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}"
    env = {
        **os.environ,
        "PATH": path,
        "HOME": str(fake_home),
        "FAKE_LIZARD_MODE": mode,
    }
    return subprocess.run(
        [str(BASH), str(harness), str(GATE)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        cwd=str(harness.parent),
    )


def _assert_blocked(proc: subprocess.CompletedProcess[str], reason: str) -> None:
    out = proc.stdout or ""
    assert proc.returncode == 1, f"必须 exit 1（真拦），实际 {proc.returncode}:\n{out}"
    assert "❌ BLOCKED" in out, out
    assert f"REASON={reason}" in out, out


class TestBlocking:
    def test_over_threshold_blocks_and_lists_the_function(self, tmp_path: Path) -> None:
        """计数必须来自 CSV 的 CCN 列——旧实现读表格汇总行，此处恒 0。"""
        harness, fake_bin, fake_home = _prepare(tmp_path)
        proc = _run(harness, fake_bin, fake_home, "high")
        _assert_blocked(proc, "ccn_over_threshold")
        assert "1 functions with CCN > 5" in proc.stdout
        assert "CCN  9  src/a.py :: f" in proc.stdout, "BLOCK 时必须点名超标函数"

    def test_under_threshold_passes(self, tmp_path: Path) -> None:
        harness, fake_bin, fake_home = _prepare(tmp_path)
        proc = _run(harness, fake_bin, fake_home, "low")
        assert proc.returncode == 0
        assert "✅ PASSED" in proc.stdout
        assert "STATUS=PASS" in proc.stdout

    def test_unparsable_output_blocks_even_if_probe_works(self, tmp_path: Path) -> None:
        """扫描批次失败不能被"输入没有函数"掩盖——那是两件事。"""
        harness, fake_bin, fake_home = _prepare(tmp_path)
        proc = _run(harness, fake_bin, fake_home, "mainfail_probeok")
        _assert_blocked(proc, "lizard_output_unparsable")


class TestEmptyResultDisambiguation:
    def test_no_rows_with_healthy_probe_is_a_skip(self, tmp_path: Path) -> None:
        """纯常量模块确实没有函数：阳性探针证明 lizard 正常，结论应为 SKIP。"""
        harness, fake_bin, fake_home = _prepare(tmp_path)
        proc = _run(harness, fake_bin, fake_home, "probe_ok")
        assert proc.returncode == 0, proc.stdout
        assert "REASON=no_functions_in_input" in proc.stdout
        assert "STATUS=SKIP" in proc.stdout

    def test_no_rows_with_broken_tool_blocks(self, tmp_path: Path) -> None:
        """探针也读不出 ⇒ 工具坏了，未知状态当红（不得读作"没有超标函数"）。"""
        harness, fake_bin, fake_home = _prepare(tmp_path)
        proc = _run(harness, fake_bin, fake_home, "fail")
        _assert_blocked(proc, "lizard_output_unparsable")


class TestToolPresence:
    def test_missing_lizard_blocks(self, tmp_path: Path) -> None:
        """lizard 是 pyproject 声明的 dev 依赖；缺失不能被读作"干净"。"""
        harness, fake_bin, fake_home = _prepare(tmp_path)
        (fake_bin / "lizard").unlink()
        _write_grep_shim(fake_bin)
        proc = _run(harness, fake_bin, fake_home, "high", minimal_path=True)
        _assert_blocked(proc, "tool_not_installed")


class TestImplementationLock:
    """文本锁：口径只能从 CSV 来，且不得退回"读表格汇总行"。"""

    def test_counts_from_csv_not_from_table_summary(self) -> None:
        text = GATE.read_text(encoding="utf-8")
        assert 'grep "^Warning cnt"' not in text, "不得退回读 lizard 表格汇总行（#94）"
        assert "--csv" in text
        assert "exit 1" in text, "真拦：超标必须 exit 1"

    def test_script_parses_under_bash(self) -> None:
        proc = subprocess.run([str(BASH), "-n", str(GATE)], capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr
