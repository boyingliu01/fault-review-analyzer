"""Contract tests for the installed xp-gate pre-push hook's honesty properties.

Three defects were measured on 2026-10-20 in the INSTALLED hook
(``~/.config/xp-gate/hooks/pre-push``), not in anything this repo ships:

1. **Gate UI could never fire.** The verdict was read with
   ``jq -r '.isUiSprint' 2>/dev/null || echo "false"``, but ``jq -r`` prints the
   EMPTY STRING and exits 0 on empty input, so ``|| echo`` never runs. With the
   detector script absent (its path is a ``src/npm-package/`` artifact this repo
   does not ship) and stderr discarded, the gate reported
   "No UI changes detected — skipping UI Gate" for EVERY push, including pushes
   that changed ``src/ui/``.

2. **Gate M (Python) recorded no status** on its timeout / unexpected-exit paths,
   so the closing summary could not distinguish a measured mutation score from
   one that was never measured.

3. **The closing banner claimed "ALL CHECKS PASSED"** even when Gate MP (mirror
   parity) and Gate M (Python) had not run.

These tests skip when the hook is not installed, so they never fail on a machine
without xp-gate — but they run wherever these behaviours could regress, which is
the only place they can be observed.
"""

from __future__ import annotations

import pathlib

import pytest

HOOK = pathlib.Path.home() / ".config" / "xp-gate" / "hooks" / "pre-push"

requires_hook = pytest.mark.skipif(
    not HOOK.is_file(), reason="xp-gate pre-push hook not installed on this machine"
)


def _text() -> str:
    return HOOK.read_text(encoding="utf-8", errors="replace")


@requires_hook
class TestGateUICannotSilentlyDisableItself:
    def test_no_bare_echo_false_fallback_on_jq(self) -> None:
        """``jq -r ... || echo "false"`` is a no-op: jq exits 0 on empty input."""
        text = _text()
        offenders = [
            line.strip()
            for line in text.splitlines()
            if "jq -r" in line and "|| echo" in line and not line.lstrip().startswith("#")
        ]
        assert not offenders, (
            "jq's `|| echo` fallback never fires (jq prints the empty string and "
            f"exits 0 on empty input), so the empty result reaches the comparison: {offenders}"
        )

    def test_unknown_verdict_falls_back_to_a_path_check(self) -> None:
        text = _text()
        assert '"unknown"' in text, "no explicit unknown state for the UI verdict"
        assert "UI_PATH_HITS" in text, (
            "an undetermined UI verdict must fall back to inspecting the path list"
        )

    def test_unknown_verdict_blocks_when_ui_paths_are_touched(self) -> None:
        text = _text()
        start = text.find('if [[ "$IS_UI_SPRINT" == "unknown" ]]; then')
        assert start != -1, "unknown-verdict branch missing"
        window = text[start : start + 2000]
        assert "exit 1" in window, (
            "an undetermined UI verdict on a push that touches UI paths must block"
        )


@requires_hook
class TestGateMPythonRecordsAStatusOnEveryPath:
    def test_status_has_a_default_before_the_branches(self) -> None:
        """Every exit path must leave a status, including 'no Python source'."""
        text = _text()
        default_pos = text.find('GATE_M_PY_SKIP_REASON="no changed Python source')
        assert default_pos != -1, (
            "the no-changed-source path records no status, so the summary prints "
            "'- M-python:  — unknown'"
        )
        first_branch = text.find('if [ -z "$PY_SOURCE_FILES" ]; then')
        assert first_branch != -1 and default_pos < first_branch, (
            "the default must be assigned before the branches"
        )

    def test_success_clears_the_skip_reason(self) -> None:
        text = _text()
        idx = text.find('GATE_M_PY_STATUS="PASS"')
        assert idx != -1, "the PASS arm does not set a status"
        assert 'GATE_M_PY_SKIP_REASON=""' in text[idx : idx + 200], (
            "the PASS arm must clear the skip reason it may have inherited"
        )


@requires_hook
class TestClosingBannerNamesWhatDidNotRun:
    def test_banner_does_not_claim_everything_passed_unconditionally(self) -> None:
        text = _text()
        # Ignore explanatory comments; only executable lines count.
        offenders = [
            line.strip()
            for line in text.splitlines()
            if 'echo "' in line and "ALL CHECKS PASSED" in line
        ]
        assert not offenders, f"the closing banner still asserts a blanket pass: {offenders}"

    def test_banner_enumerates_skipped_checks(self) -> None:
        text = _text()
        assert "PUSH ADMITTED" in text, "the banner does not distinguish admitted-with-gaps"
        assert "_append_not_run" in text, "skipped checks are not accumulated for the summary"
        assert "while IFS= read -r" in text, (
            "the summary must read entries line-by-line: a space-delimited list "
            "splits multi-word reasons into one bullet per word"
        )
