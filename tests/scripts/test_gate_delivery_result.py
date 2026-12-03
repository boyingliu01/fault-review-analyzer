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
        monkeypatch.setenv(gate.ALLOW_ENV, "1")
        rc, _ = gate.decide(f"{MARKER}\n其余日志", 2)
        assert rc == gate.EXIT_VERIFY_FAILED, "ALLOW=1 不得覆盖断言失败"

    def test_failure_beats_fallback_marker(
        self, gate: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """同时有回落标记与失败时，以失败为准（判定顺序即契约）。"""
        monkeypatch.setenv(gate.ALLOW_ENV, "1")
        assert gate.decide(MARKER, 1)[0] == gate.EXIT_VERIFY_FAILED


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
        monkeypatch.setenv(gate.ALLOW_ENV, "1")
        rc, annotations = gate.decide(MARKER, 0)
        assert rc == gate.EXIT_OK
        assert any("::warning::" in a for a in annotations), "接受必须有可见留痕"

    @pytest.mark.parametrize("value", ["", "0", "true", "yes", " 0 "])
    def test_only_explicit_one_accepts(
        self, gate: Any, monkeypatch: pytest.MonkeyPatch, value: str
    ) -> None:
        """只认字符串 "1"：避免 `ALLOW=true` 这种"看起来像开"的值被误当接受。"""
        monkeypatch.setenv(gate.ALLOW_ENV, value)
        assert gate.decide(MARKER, 0)[0] == gate.EXIT_FALLBACK_NOT_ACCEPTED


class TestCli:
    """CLI 层：日志缺失等异常状态不得静默放行。"""

    def test_missing_log_fails_closed(self, gate: Any, tmp_path: Path) -> None:
        rc = gate.main([str(tmp_path / "nope.log"), "--verify-exit-code", "0"])
        assert rc != gate.EXIT_OK, "日志缺失不能当'无回落'放行"

    def test_ok_path_returns_zero(self, gate: Any, tmp_path: Path) -> None:
        log = tmp_path / "v.log"
        log.write_text("M1.2 验收：全部断言通过", encoding="utf-8")
        assert gate.main([str(log), "--verify-exit-code", "0"]) == gate.EXIT_OK
