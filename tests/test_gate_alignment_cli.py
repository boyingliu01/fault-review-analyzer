"""#57 锁：xp-gate check-alignment 不得静默失败。

issue #57（2026-10-06 登记，2026-10-09 修复）实测三连：
传了 --spec 与 --output 却 exit 0、零输出、报告不产出 —— "静默失败"与"通过"
外观完全一致，Phase 4 (VERIFY) 的对齐证据可静默陈旧。

修复（npm 包 bin/xp-gate.js::runAlignmentCheck，Windows 四层根因一并处理）：
①反斜杠路径嵌入单引号 JS 字符串被转义吃掉（\\t 变 TAB）；
②ESM 拒绝盘符路径（ERR_UNSUPPORTED_ESM_URL_SCHEME）⇒ file:// URL；
③`npx tsx -e "<多行脚本>"` 经 cmd.exe 引号地狱 ⇒ 静默 exit 0 ⇒ 改写临时 .mts；
④testDirs=null 不可迭代、`2>/dev/null` 非 cmd 语法 ⇒ 宿主算好 headCommit。

判据（#45 AC2 同口径：未知状态一律当红）：
- spec 不存在 ⇒ exit != 0 且 stderr 有可读原因（fail-fast）；
- 给了 --output 却没产出报告 ⇒ exit != 0；
- 对齐结果 FAIL（报告已产出）⇒ exit 1 且 stdout 有 Status（业务红，非故障）。

本文件锁的是 **CLI 行为契约**（子进程实测），与 test_gate_mypy_scope 的"锁判据文本"
不同：这里没有可夹具化的本地判据函数（修复落在 npm 包内），故仅当宿主机装有
xp-gate CLI 时才执行 —— CLI 缺席时 skip，不造宿主依赖型假门禁。
"""

from __future__ import annotations

import shutil
import subprocess

import pytest

_XP_GATE = shutil.which("xp-gate")

pytestmark = pytest.mark.skipif(
    _XP_GATE is None,
    reason="xp-gate CLI 不在本机 PATH（修复落在 npm 包内，锁行为契约需宿主可执行）",
)


def _run(spec: str, output: str | None) -> subprocess.CompletedProcess[str]:
    cmd = [_XP_GATE, "check-alignment", "--spec", spec]
    if output is not None:
        cmd += ["--output", output]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=300)  # noqa: S603


class TestCheckAlignmentFailClosed:
    def test_missing_spec_exits_nonzero_with_readable_reason(self, tmp_path) -> None:
        """故意传不存在的 specPath ⇒ exit != 0 且 stderr 有可读原因（issue 判据 3）。"""
        result = _run(str(tmp_path / "no-such-spec.yaml"), str(tmp_path / "out.json"))
        assert result.returncode != 0, (
            f"spec 不存在却 exit 0 —— #57 静默失败复发：{result.stdout!r} {result.stderr!r}"
        )
        combined = (result.stderr + result.stdout).lower()
        assert "spec not found" in combined, f"stderr 无可读原因：{result.stderr!r}"

    def test_output_required_but_missing_must_fail(self, tmp_path) -> None:
        """给了 --output 却没产出报告 ⇒ exit != 0（issue 判据 1）。"""
        # 子进程故障形态不好稳定构造，退而锁最现实的一条：spec 存在但内容为空/不可解析时，
        # 无论子进程内部怎么死，只要报告没产出就必须非零退出。
        empty_spec = tmp_path / "empty-spec.md"
        empty_spec.write_text("", encoding="utf-8")
        out = tmp_path / "report.json"
        result = _run(str(empty_spec), str(out))
        if out.exists():
            pytest.skip("空 spec 也产出了报告（runFullAlignment 容忍空 spec），本条不适用")
        assert result.returncode != 0, (
            f"报告未产出却 exit 0 —— #57 判据 1 复发：{result.stdout!r} {result.stderr!r}"
        )
