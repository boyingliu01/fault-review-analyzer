"""`scripts/gate_delivery_result.py` 的判定层测试。

这个脚本的存在本身就是一次修正：判定逻辑原先写在 `ci.yml` 的 bash 里，连续出了
三个"失败被判绿"的错，而 workflow 无法被本地测试覆盖：

1. `python … | tee log || true` + `PIPESTATUS` ⇒ `|| true` 把退出码覆盖成 0；
2. `if ! python …; then code=$?` ⇒ `if !` 取反后 `$?` 已是 0；
3. `grep 'VERIFIED_VIA_FALLBACK:'` 未锚定行首 ⇒ 日志里提到该串就误判。

搬进 Python 后，下面这些分支可以被真实断言覆盖——这正是本轮走查要的
"`code=0; cmd || code=$?` 必须有测试断言捕获的码等于真实退出码"。
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "gate_delivery_result.py"

MARKER = "VERIFIED_VIA_FALLBACK: OVERRIDE_REF=fix/pre-share-blockers -> internal-open-source"


@pytest.fixture(scope="module")
def gate() -> Any:
    spec = importlib.util.spec_from_file_location("gate_delivery_result", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class TestFailureAlwaysFails:
    """判据①：断言失败必须判红，**任何接受开关都覆盖不了**。"""

    @pytest.mark.parametrize("code", [1, 2, 3, 127])
    def test_any_nonzero_verify_code_fails(self, gate: Any, code: int) -> None:
        rc, annotations = gate.decide("随便的日志", code)
        assert rc == gate.EXIT_VERIFY_FAILED
        assert any("::error::" in a for a in annotations)

    def test_allow_flag_cannot_mask_failure(
        self, gate: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """走查 AR-03 的质疑点：接受开关会不会把失败变绿？答案必须是不会。"""
        rc, _ = gate.decide(f"{MARKER}\n其余日志", 2, accepted=True)
        assert rc == gate.EXIT_VERIFY_FAILED, "ALLOW=1 不得覆盖断言失败"

    def test_failure_beats_fallback_marker(
        self, gate: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """同时有回落标记与失败时，以失败为准（判定顺序即契约）。"""
        assert gate.decide(MARKER, 1, accepted=True)[0] == gate.EXIT_VERIFY_FAILED


class TestFallbackDetection:
    """判据②：回落标记的识别必须严格。"""

    def test_marker_detected(self, gate: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(gate.ALLOW_ENV, raising=False)
        rc, annotations = gate.decide(f"正常输出\n{MARKER}\nM1.2 验收：全部断言通过", 0)
        assert rc == gate.EXIT_FALLBACK_NOT_ACCEPTED
        assert any("回落树" in a for a in annotations)

    def test_marker_must_be_at_line_start(self, gate: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        """行中间的提及不算（走查 AR-04/TC-04）：否则测试名/注释回显就会误判。"""
        monkeypatch.delenv(gate.ALLOW_ENV, raising=False)
        log = "某个测试 test_marker_VERIFIED_VIA_FALLBACK: xxx 通过\nM1.2 验收：全部断言通过"
        rc, _ = gate.decide(log, 0)
        assert rc == gate.EXIT_OK, "行内提及不应被判成回落"

    def test_leading_whitespace_allowed(self, gate: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(gate.ALLOW_ENV, raising=False)
        assert gate.decide(f"   {MARKER}", 0)[0] == gate.EXIT_FALLBACK_NOT_ACCEPTED

    def test_no_marker_is_green(self, gate: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(gate.ALLOW_ENV, raising=False)
        rc, annotations = gate.decide("M1.2 验收：全部断言通过", 0)
        assert rc == gate.EXIT_OK
        assert any("::notice::" in a for a in annotations)

    def test_markers_are_deduped(self, gate: Any) -> None:
        """验收跑两次构建（A5 幂等），同一条回落会记两次，输出要去重。"""
        body = MARKER.split(": ", 1)[1]
        assert gate.fallback_lines(f"{MARKER}\n{MARKER}\n") == [body]


class TestAcceptFlag:
    """判据：ALLOW_DELIVERY_FALLBACK 只放行"回落"，且必须留痕。"""

    def test_accepted_fallback_is_green_with_warning(
        self, gate: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        rc, annotations = gate.decide(MARKER, 0, accepted=True)
        assert rc == gate.EXIT_OK
        assert any("::warning::" in a for a in annotations), "接受必须有可见留痕"

    @pytest.mark.parametrize("value", ["", "0", "true", "yes", " 0 "])
    def test_only_explicit_one_accepts(
        self, gate: Any, monkeypatch: pytest.MonkeyPatch, value: str
    ) -> None:
        """只认字符串 "1"：避免 `ALLOW=true` 这种"看起来像开"的值被误当接受。"""
        monkeypatch.setenv(gate.ALLOW_ENV, value)
        assert gate.fallback_accepted() is False
        assert gate.decide(MARKER, 0, accepted=False)[0] == gate.EXIT_FALLBACK_NOT_ACCEPTED


class TestCli:
    """CLI 层：日志缺失等异常状态不得静默放行。"""

    def test_missing_log_fails_closed(self, gate: Any, tmp_path: Path) -> None:
        rc = gate.main([str(tmp_path / "nope.log"), "--verify-exit-code", "0"])
        assert rc != gate.EXIT_OK, "日志缺失不能当'无回落'放行"

    def test_ok_path_returns_zero(self, gate: Any, tmp_path: Path) -> None:
        log = tmp_path / "v.log"
        log.write_text("M1.2 验收：全部断言通过", encoding="utf-8")
        assert gate.main([str(log), "--verify-exit-code", "0"]) == gate.EXIT_OK


class TestShellHarness:
    """CI 用的那份 shell harness 也要有测试——而且执行的是**同一份文件**。

    Delphi 走查 TC-02 指出：此前测试里"复刻"了一段同样的 bash，CI 版一旦漂移
    （shell 选项、引号、`code=0` 位置、重定向形式）测试照样绿。现在两边都执行
    `scripts/run_delivery_gate.sh`，漂移不再可能。

    FC-03：bash 不可用的平台（原生 Windows runner）skip 而不是假红——
    这个 job 本身 `runs-on: ubuntu-latest`，不依赖 Windows。
    """

    SCRIPT_SH = REPO_ROOT / "scripts" / "run_delivery_gate.sh"

    def _run(self, tmp_path: Path, verify_exit: int) -> tuple[int, str]:
        """把"可控退出码的假 verify"作为参数传给**真实的** harness。"""
        fake = tmp_path / "fake_verify.py"
        fake.write_text(
            f"import sys\nprint('M1.2 验收：全部断言通过' if {verify_exit} == 0 else 'FAIL: 模拟失败')\n"
            f"sys.exit({verify_exit})\n",
            encoding="utf-8",
        )
        import subprocess

        proc = subprocess.run(  # noqa: S603
            ["bash", str(self.SCRIPT_SH), sys.executable, str(fake)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            cwd=REPO_ROOT,
            env={**os.environ, "ALLOW_DELIVERY_FALLBACK": "0"},
            check=False,
        )
        return proc.returncode, proc.stdout + proc.stderr

    @pytest.mark.parametrize("verify_exit", [0, 1, 2, 127])
    def test_real_exit_code_reaches_gate(self, tmp_path: Path, verify_exit: int) -> None:
        """核心断言：harness 捕获的码 == 真实退出码（0/1/2/127 全覆盖）。"""
        rc, out = self._run(tmp_path, verify_exit)
        if verify_exit == 0:
            assert rc == 0, out
        else:
            assert rc == 1, f"非零退出应判红，实测 rc={rc}: {out}"
            assert "::error::" in out, out

    def test_script_is_shared_with_ci(self) -> None:
        """ci.yml 必须调用同一份脚本，而不是内联一段自己的 bash。"""
        ci = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        assert "bash scripts/run_delivery_gate.sh" in ci, "CI 未调用共享 harness，测试会与之漂移"
        # 只看**非注释行**：注释里提到 PIPESTATUS 是在解释"为什么不能那样写"。
        code_lines = [
            ln for ln in ci.splitlines() if ln.strip() and not ln.lstrip().startswith("#")
        ]
        assert not any("PIPESTATUS" in ln for ln in code_lines), (
            "CI 的可执行部分不应再出现手写管道退出码逻辑"
        )

    def test_temp_log_is_cleaned_up(self, tmp_path: Path) -> None:
        """AR-03：临时文件必须落在 TMPDIR 下并被清理。"""
        import subprocess

        tmpdir = tmp_path / "custom-tmp"
        tmpdir.mkdir()
        fake = tmp_path / "ok.py"
        fake.write_text("import sys; sys.exit(0)\n", encoding="utf-8")
        proc = subprocess.run(  # noqa: S603
            ["bash", str(self.SCRIPT_SH), sys.executable, str(fake)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            cwd=REPO_ROOT,
            env={**os.environ, "TMPDIR": str(tmpdir)},
            check=False,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert list(tmpdir.iterdir()) == [], "harness 未清理临时日志"


def gate_env() -> str:
    return "ALLOW_DELIVERY_FALLBACK"


class TestHarnessContract:
    """harness 的调用契约（走查多轮误读的点，用测试钉死）。

    多轮评审曾怀疑"无参数调用会因 `VERIFY_CMD` 未定义而在 `set -u` 下崩溃"。
    事实是脚本第 18 行就做了 `VERIFY_CMD=("$@")` 赋值，随后判空回落。
    这组测试把**两种调用方式**都跑一遍，避免继续靠读代码争论。
    """

    SCRIPT_SH = REPO_ROOT / "scripts" / "run_delivery_gate.sh"

    def test_script_has_shebang(self) -> None:
        first = self.SCRIPT_SH.read_text(encoding="utf-8").splitlines()[0]
        assert first.startswith("#!"), f"缺 shebang，直接执行会失败：{first!r}"

    def test_no_arg_invocation_uses_default_command(self, tmp_path: Path) -> None:
        """无参数 = CI 的调用方式：默认回落必须真的被执行（走查 AR-01）。

        假 `python3` 转发到真解释器并**记录 argv**，于是：
        ① argv 里应出现 `scripts/verify_delivery.py`（默认回落生效）；
        ② 脚本不应因 `set -u` 崩在未定义变量上（用 returncode 与 marker 双重判定）。

        注意：假 `python3` 同时承担"运行 verify"和"运行 gate 脚本"两种角色，
        所以这里只断言**参数形态**，不断言 gate 的输出内容——
        gate 自己的输出会被 write 到 harness 的日志文件里，不回到 stdout。
        """
        import subprocess

        bindir = tmp_path / "bin"
        bindir.mkdir()
        argv_log = tmp_path / "argv.txt"
        fake_py = bindir / "python3"
        fake_py.write_text(
            f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{argv_log}"\nexec {sys.executable} "$@"\n',
            encoding="utf-8",
        )
        fake_py.chmod(0o755)

        proc = subprocess.run(  # noqa: S603
            ["bash", str(self.SCRIPT_SH)],  # 无参数
            capture_output=True,
            text=True,
            encoding="utf-8",
            env={
                **os.environ,
                "PATH": f"{bindir}:{os.environ['PATH']}",
                "PYTHON": "",
                "ALLOW_DELIVERY_FALLBACK": "0",
            },
            check=False,
        )
        argv_text = argv_log.read_text(encoding="utf-8") if argv_log.is_file() else ""
        assert "verify_delivery.py" in argv_text, (
            f"无参调用未使用默认 verify 命令（VERIFY_CMD 回落失效）：argv={argv_text!r}"
        )
        assert "gate_delivery_result.py" in argv_text, f"未调用 gate 脚本：argv={argv_text!r}"
        # 走到这里说明两次调用都完成了，控制流没有崩在 set -u 上。
        assert proc.returncode in (0, 1), f"异常退出码 {proc.returncode}: {proc.stderr}"

    def test_positional_args_are_consumed(self, tmp_path: Path) -> None:
        """带参 = 测试的调用方式：`$@` 必须被当作待验收命令执行。"""
        import subprocess

        fake = tmp_path / "ok.py"
        fake.write_text("import sys; sys.exit(0)\n", encoding="utf-8")
        proc = subprocess.run(  # noqa: S603
            ["bash", str(self.SCRIPT_SH), sys.executable, str(fake)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "::notice::" in proc.stdout, "带参调用应正常走完判定"

    def test_cwd_independent(self, tmp_path: Path) -> None:
        """从任意目录执行都要能找到 gate 脚本（走查 TC-05）。"""
        import subprocess

        fake = tmp_path / "ok.py"
        fake.write_text("import sys; sys.exit(0)\n", encoding="utf-8")
        proc = subprocess.run(  # noqa: S603
            ["bash", str(self.SCRIPT_SH), sys.executable, str(fake)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            cwd=tmp_path,  # 关键：不在仓库根
            check=False,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr

    def test_symlinked_script_resolves_repo_root(self, tmp_path: Path) -> None:
        """被 `ln -s` 到别处时仍要能定位仓库根（走查 FC-02）。

        裸 `dirname "${BASH_SOURCE[0]}"` 在符号链接下得到的是链接所在目录，
        实测会拼出 `//scripts/gate_delivery_result.py` 而失败。
        """
        import subprocess

        fake = tmp_path / "ok.py"
        fake.write_text("import sys; sys.exit(0)\n", encoding="utf-8")
        link = tmp_path / "linked_gate.sh"
        link.symlink_to(self.SCRIPT_SH)
        proc = subprocess.run(  # noqa: S603
            ["bash", str(link), sys.executable, str(fake)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            cwd=tmp_path,
            check=False,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "::notice::" in proc.stdout, "符号链接下应正常走完判定"


class TestCiWiring:
    """CI 侧的变量接线（真实 CI 首跑 run 47071275241 才暴露的缺陷）。

    仓库变量 `ALLOW_DELIVERY_FALLBACK=1` 已设置，但 workflow 里**从未把它映射到
    `env:`** —— GitHub Actions 的 `vars.*` 不会自动出现在环境变量里。
    后果：脚本读到空值 ⇒ 按默认"不接受回落"判红，A1–A6 明明全 ✓ 却整 job 红。

    这类"配置存在但没接线"的问题本地测试发现不了（本地直接 export 即可），
    所以用测试锁住 workflow 的接线本身。
    """

    def test_delivery_step_maps_repo_variable(self) -> None:
        ci = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        step_start = ci.index("name: A1-A6 验收")
        step_body = ci[step_start : step_start + 800]
        assert "ALLOW_DELIVERY_FALLBACK" in step_body, "验收步骤未引用该变量"
        assert "${{ vars.ALLOW_DELIVERY_FALLBACK }}" in step_body, (
            "仓库变量必须显式映射到 env（vars.* 不会自动进入环境）"
        )
        assert "env:" in step_body, "缺少 env: 段，变量不会传进脚本"
