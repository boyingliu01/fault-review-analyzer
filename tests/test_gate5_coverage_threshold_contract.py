"""Contract tests for the coverage-threshold and Gate-5 status reporting.

Two defects were found in the INSTALLED xp-gate hook (not in this repo's
``githooks/``), both measured on 2026-10-20:

1. Gate 5 assigned ``GATE_5_STATUS="PASS"`` unconditionally *after* the
   docs-only branch had already set ``SKIP``, so a docs-only commit printed
   "SKIPPED - Tests & coverage" and then recorded PASS in
   ``.xp-gate/quality-status/master.json`` as
   ``{"status": "PASS", "actual": {"coverage": "N/A"}}``.
2. The same report printed ``"thresholds": {"lines": 80, ...}`` as a literal,
   while this repo's ``[tool.coverage.report] fail_under`` is 82 — so the one
   number a reader would quote ("we have 9 points of headroom") was 2 too
   generous and disagreed with ``pyproject.toml`` and CI on the same commit.

These tests read the live hook when it is present and skip otherwise, and they
assert the repo-side invariant (pyproject is the single source of truth) in all
cases, so they are meaningful on a machine without xp-gate installed too.
"""

from __future__ import annotations

import pathlib
import re
import shutil

import pytest
import tomllib

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
PYPROJECT = REPO_ROOT / "pyproject.toml"
HOOK = pathlib.Path.home() / ".config" / "xp-gate" / "hooks" / "pre-commit"

requires_hook = pytest.mark.skipif(
    not HOOK.is_file(), reason="xp-gate pre-commit hook not installed on this machine"
)


def _declared_fail_under() -> int:
    data = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    return int(data["tool"]["coverage"]["report"]["fail_under"])


def _usable_bash() -> str | None:
    """Return a bash that can actually run the hook helper.

    On Windows ``shutil.which("bash")`` resolves to ``C:\\WINDOWS\\system32\\bash.exe``,
    which is the WSL launcher: it mangles the quoting of a ``python -c`` payload
    and fails with a syntax error rather than executing the script. Prefer Git
    Bash, which is what the xp-gate hooks actually run under.
    """
    candidates = [
        r"C:\Program Files\git\bin\bash.exe",
        r"C:\Program Files (x86)\git\bin\bash.exe",
    ]
    for candidate in candidates:
        if pathlib.Path(candidate).is_file():
            return candidate
    return shutil.which("bash")


class TestPyprojectIsTheSingleSourceOfTruth:
    """Always runnable — these hold even without an xp-gate installation."""

    def test_fail_under_is_an_int_in_range(self) -> None:
        value = _declared_fail_under()
        assert 0 < value <= 100, f"fail_under={value} is not a usable percentage"

    def test_ci_does_not_restate_the_threshold(self) -> None:
        """CI must inherit fail_under, not hard-code it.

        The runbook says the threshold lives in pyproject and is "not re-copied
        on the command line". A second literal in CI is the same drift that
        produced the hook bug this module guards.
        """
        ci = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        offenders = [
            line.strip()
            for line in ci.splitlines()
            if "--cov-fail-under" in line and not line.lstrip().startswith("#")
        ]
        assert not offenders, f"CI re-states the coverage threshold: {offenders}"


@requires_hook
class TestGate5DoesNotClaimPassWhenSkipped:
    def test_status_is_not_assigned_unconditionally_after_the_skip_branch(self) -> None:
        """No bare ``GATE_5_STATUS="PASS"`` outside a conditional.

        The defect was a top-level assignment placed after the docs-only branch.
        Accept the assigned-if-empty form (``if [ -z ... ]; then ... fi``).
        """
        text = HOOK.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        bare: list[int] = []
        for idx, line in enumerate(lines):
            if line.strip() != 'GATE_5_STATUS="PASS"':
                continue
            if line[: len(line) - len(line.lstrip())] == "":
                bare.append(idx + 1)
        assert not bare, (
            f"top-level GATE_5_STATUS=PASS at line(s) {bare}: an unconditional "
            "assignment after the docs-only branch turns SKIP into PASS"
        )

    def test_report_render_default_is_skip_not_pass(self) -> None:
        text = HOOK.read_text(encoding="utf-8", errors="replace")
        assert '"status": "${GATE_5_STATUS:-SKIP}"' in text, (
            "the quality report still defaults Gate 5 to PASS when unset"
        )


@requires_hook
class TestGate5ReportsTheEnforcedThreshold:
    def test_report_does_not_hardcode_the_threshold(self) -> None:
        text = HOOK.read_text(encoding="utf-8", errors="replace")
        assert '"functions": 80, "branches": 70' not in text, (
            "the report still prints a literal thresholds block instead of "
            "the value actually enforced"
        )

    def test_report_reads_the_resolved_threshold(self) -> None:
        text = HOOK.read_text(encoding="utf-8", errors="replace")
        assert '"lines": ${PY_COV_FAIL_UNDER}' in text, (
            "the report's coverage threshold must be the resolved fail_under"
        )

    def test_threshold_is_resolved_from_pyproject_not_hardcoded(self) -> None:
        """The resolver must read pyproject (tomllib), never assume 80."""
        text = HOOK.read_text(encoding="utf-8", errors="replace")
        resolver = re.search(
            r"_py_resolve_cov_threshold\(\)\s*\{(?P<body>.*?)\n\}",
            text,
            re.DOTALL,
        )
        assert resolver, "the named resolver is missing"
        body = resolver.group("body")
        assert "fail_under" in body, "the resolver does not read fail_under"
        assert "pyproject.toml" in body or ".coveragerc" in body, (
            "the resolver reads no config file"
        )

    def test_resolved_value_matches_pyproject(self) -> None:
        """Behavioural lock: run the hook's own helper and compare.

        Grepping for text cannot prove the resolver returns the right number;
        the original bug was a *plausible* wrong number (80 vs 82), which reads
        as correct in any grep. Execute the helper in isolation instead.
        """
        import subprocess

        bash = _usable_bash()
        if not bash:
            pytest.skip("no usable bash to execute the resolver")

        text = HOOK.read_text(encoding="utf-8", errors="replace")
        match = re.search(
            r"(_py_resolve_cov_threshold\(\)\s*\{.*?\n\})\n",
            text,
            re.DOTALL,
        )
        assert match, "resolver definition not found"
        script = (
            match.group(1)
            + "\n"
            + 'PY_COV_FAIL_UNDER="$(_py_resolve_cov_threshold)"\n'
            + 'echo "$PY_COV_FAIL_UNDER"\n'
        )
        completed = subprocess.run(  # noqa: S603 - fixed script, no user input
            [bash, "-c", script],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert completed.returncode == 0, completed.stderr
        resolved = completed.stdout.strip()
        assert resolved.isdigit(), f"resolver printed {resolved!r}, not a number"
        assert int(resolved) == _declared_fail_under(), (
            f"hook enforces {resolved}% but pyproject declares "
            f"{_declared_fail_under()}% — the enforced bar and the declared bar "
            "must be the same number"
        )


@requires_hook
class TestGate5PartialRunIsNotAPass:
    """A subset run must not report PASS against a percentage far below the bar.

    Measured on commit 3d0caa1: ``Gate 5: Tests + Coverage   PASS (coverage: 23%)``
    where the bar is 82. The summary is the line people read; a PASS there is a
    coverage claim the run cannot support.
    """

    def test_guard_reports_degraded_for_partial_runs(self) -> None:
        text = HOOK.read_text(encoding="utf-8", errors="replace")
        assert 'GATE_5_STATUS="DEGRADED"' in text, (
            "a partial (subset) test run must report DEGRADED, not PASS"
        )

    def test_status_logic_executes_correctly(self) -> None:
        """Drive the real guard block; grepping alone cannot prove the branch."""
        import subprocess

        bash = _usable_bash()
        if not bash:
            pytest.skip("no usable bash")
        text = HOOK.read_text(encoding="utf-8", errors="replace")
        guard = re.search(
            r'if \[ -z "\$\{GATE_5_STATUS:-\}" \]; then.*?\nfi\n',
            text,
            re.DOTALL,
        )
        assert guard, "Gate 5 status guard block not found"
        snippet = guard.group(0)

        cases = [
            ('PARTIAL_TEST_RUN="true"\nGATE_5_STATUS=""\n', "DEGRADED"),
            ('PARTIAL_TEST_RUN="false"\nGATE_5_STATUS=""\n', "PASS"),
            ('PARTIAL_TEST_RUN="false"\nGATE_5_STATUS="SKIP"\n', "SKIP"),
        ]
        for prelude, expected in cases:
            completed = subprocess.run(  # noqa: S603 - fixed script, no user input
                [bash, "-c", prelude + snippet + 'echo "$GATE_5_STATUS"'],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            got = completed.stdout.strip()
            assert got == expected, (
                f"with {prelude!r} the guard produced {got!r}, expected {expected!r}"
            )


@requires_hook
class TestDegradedIsScoredAsWarnNotFail:
    """DEGRADED must degrade the verdict to WARN, never to FAIL, never to PASS.

    Measured on commit d50d965: after Gate 5 began reporting DEGRADED, the
    summary read ``verdict: FAIL`` / ``score 8.9`` for a commit that had no
    failing test and no gate error — the status fell through the scoring loop's
    ``*)`` arm, which means "hard failure". Blocking on a condition the hook
    deliberately tolerates (subset coverage is a normal outcome of #494) teaches
    people to reach for --no-verify.
    """

    def test_degraded_arm_exists_and_bumps_warn(self) -> None:
        text = HOOK.read_text(encoding="utf-8", errors="replace")
        arm = re.search(r"^\s*DEGRADED\).*$", text, re.MULTILINE)
        assert arm, "no dedicated DEGRADED arm in the scoring loop"
        line = arm.group(0)
        assert "DEGRADED_COUNT" in line, "DEGRADED not counted for the report"
        assert "WARN_COUNT" in line, (
            "DEGRADED must increment WARN_COUNT: the verdict is FAIL whenever "
            "(NONPASS_COUNT - WARN_COUNT) > 0"
        )
        assert "NONPASS_COUNT" in line, "DEGRADED must still forbid a PASS verdict"

    def test_executed_verdict_is_warn(self) -> None:
        import subprocess

        bash = _usable_bash()
        if not bash:
            pytest.skip("no usable bash")
        text = HOOK.read_text(encoding="utf-8", errors="replace")
        arm = re.search(r"^\s*DEGRADED\).*$", text, re.MULTILINE)
        assert arm, "no DEGRADED arm"
        script = (
            "DEGRADED_COUNT=0\nNONPASS_COUNT=0\nWARN_COUNT=0\n"
            f"case DEGRADED in\n{arm.group(0)}\n  *) NONPASS_COUNT=$((NONPASS_COUNT+1));;\n esac\n"
            "PASSED_COUNT=8\nEFFECTIVE_TOTAL=9\nVERDICT=PASS\n"
            'if [ "$NONPASS_COUNT" -gt 0 ]; then\n'
            '  if [ "$((NONPASS_COUNT - WARN_COUNT))" -gt 0 ]; then VERDICT=FAIL;'
            " else VERDICT=WARN; fi\n"
            "fi\n"
            'echo "$VERDICT"\n'
        )
        completed = subprocess.run(  # noqa: S603 - fixed script, no user input
            [bash, "-c", script],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert completed.returncode == 0, completed.stderr
        assert completed.stdout.strip() == "WARN", (
            f"a single DEGRADED gate produced verdict {completed.stdout.strip()!r}; "
            "expected WARN (non-blocking, but never PASS)"
        )
