"""`scripts/ccn_debt_report.py` 的口径锁。

## 为什么要测这个量具

技术债清理计划（`docs/TECH_DEBT_PLAN.md`）里所有"进度"数字都出自这个脚本。
量具自己错了，进度就是假的。已经踩过一次：第一版用正则逐行匹配 lizard 输出，
把各文件明细里的**全部函数**都当成超标行，得出 1606 个超标函数的错误数字
（真实是 331）。所以这里把三件事锁住：

1. 只解析 lizard 的 **Warnings 区块**，明细区的同形行不算；
2. 风险排序是「有测试保护的在前」，且这是启发式（漏认测试 = 排到后面，方向保守）；
3. `--json` 的字段与总数能和 Python 直接统计对上。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import ccn_debt_report as report

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPT = REPO_ROOT / "scripts" / "ccn_debt_report.py"


LIZARD_SAMPLE = """\
================================================
  NLOC    CCN   token  PARAM  length  location
------------------------------------------------
      10      3     50      1      12 small_ok@1-12@a.py
      40     17    200      2      50 big_bad@20-70@b.py
================================================

Warnings (cyclomatic_complexity > 5, length > 1000, nloc > 1000000, or parameter_count > 100)
================================================
      40     17    200      2      50 big_bad@20-70@b.py
      30      8    100      1      40 medium_bad@5-45@c.py
================================================
Total nloc   Avg.NLOC  AvgCCN  Avg.token   Fun Cnt
      80       30      12     150        2
"""


def _parse(text: str) -> list[report.Entry]:
    """复用 scan 的解析逻辑，但喂固定文本（不真的跑 lizard）。"""
    return report.parse_warnings(text)


class TestParsingOnlyTakesWarningsBlock:
    def test_detail_rows_are_not_counted(self):
        """明细区的 big_bad（CCN 17）与 small_ok（CCN 3）都不能进结果。"""
        names = [e.name for e in _parse(LIZARD_SAMPLE)]
        assert names == ["big_bad", "medium_bad"]
        assert "small_ok" not in names

    def test_correct_ccn_and_location(self):
        entries = _parse(LIZARD_SAMPLE)
        assert [(e.path, e.ccn, e.start) for e in entries] == [("b.py", 17, 20), ("c.py", 8, 5)]

    def test_over_by_is_measured_against_threshold(self):
        entries = {e.name: e for e in _parse(LIZARD_SAMPLE)}
        assert entries["big_bad"].over_by == 12
        assert entries["medium_bad"].over_by == 3


class TestThresholdIsTheGateCriterion:
    def test_threshold_matches_gate3(self):
        """Gate 3 用 `lizard -C 5`，此处不可漂移。"""
        assert report.THRESHOLD == 5


class TestRiskOrdering:
    def _entries(self) -> list[report.Entry]:
        return [
            report.Entry("big.py", "huge", 42, 200, 1),
            report.Entry("small.py", "tiny", 6, 5, 1),
            report.Entry("mid.py", "mid", 9, 20, 1),
        ]

    def test_protected_files_rank_first(self):
        face = {"small": ["tests/test_small.py"]}
        grouped = report.by_file(self._entries())
        ranked = sorted(
            grouped.items(), key=lambda kv: report.risk_score(kv[1], report.has_tests(kv[0], face))
        )
        # 有测试的 small.py 排第一，即使 big.py 的 CCN 最高。
        assert ranked[0][0] == "small.py"

    def test_unprotected_comes_after_even_if_simpler(self):
        face: dict[str, list[str]] = {}
        grouped = report.by_file(self._entries())
        ranked = sorted(
            grouped.items(), key=lambda kv: report.risk_score(kv[1], report.has_tests(kv[0], face))
        )
        # 都没测试时按超标幅度：small(1) < mid(4) < big(37)
        assert [p for p, _ in ranked] == ["small.py", "mid.py", "big.py"]

    def test_has_tests_is_module_based(self):
        face = {"client": ["tests/api/test_client.py"]}
        assert report.has_tests("src/api/client.py", face)
        assert not report.has_tests("src/api/other.py", face)


class TestTestFaceRecognisesSubprocessStyle:
    """测试不 import、而是跑 `scripts/x.py` 的，也必须算"有测试保护"。

    漏认这一类会把本该优先清理的文件排到最后，优先级判据就失效了。
    实测漏认了 `parse_standards`、`gen_standards_provenance` 等 4 个文件。
    """

    def test_script_path_reference_is_recognised(self):
        body = 'cmd = [sys.executable, "scripts/gen_standards_provenance.py", "--check"]'
        assert "gen_standards_provenance" in report._referenced_names(body)

    def test_backslash_path_is_recognised(self):
        body = 'cmd = [sys.executable, r"scripts\\parse_standards.py"]'
        assert "parse_standards" in report._referenced_names(body)

    def test_nested_script_path_is_recognised(self):
        body = 'run("scripts/temp/verify_e2e.py")'
        assert "verify_e2e" in report._referenced_names(body)

    def test_import_still_recognised(self):
        body = "from scripts.sanitize_output import Sanitizer"
        assert "sanitize_output" in report._referenced_names(body)

    def test_mention_without_py_suffix_is_not_a_reference(self):
        """文档里提到 `scripts/foo` 但没有 `.py` 不算测试引用。"""
        body = "由 `scripts/gen_standards_provenance` 生成"
        assert "gen_standards_provenance" not in report._referenced_names(body)


class TestScopeIsGitTrackedFilesOnly:
    """债务全集必须是「git 跟踪的 .py」，不是「目录下所有 .py」。

    `scripts/temp/` 是 gitignored 草稿区（实测 34 个文件、0 个被跟踪）。lizard 走目录
    会把它们算进债务 -> 技术债总量里混进从不提交、不会进 CI、也不会被 Gate 3 拦下的文件。
    实测这一条让总数虚高 6 个函数 / 6 个文件。
    """

    def test_gitignored_scratch_area_is_excluded(self):
        files = report._tracked_py(["scripts"])
        assert files, "应当扫到跟踪的脚本"
        assert not [f for f in files if f.startswith("scripts/temp/")], (
            "scripts/temp/ 是 gitignored 草稿区，不得计入债务"
        )

    def test_untracked_path_yields_empty_list(self):
        """精确到不存在的路径时返回空，而不是回退去扫整个目录。"""
        assert report._git_ls_files(["scripts/__no_such_file__.py"]) == []
        assert report._tracked_py(["scripts/__no_such_file__.py"]) == []


def _run(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        timeout=900,
        check=False,
    )


@pytest.mark.slow
class TestLiveRun:
    """真跑一遍 lizard，确认脚本本身可用且数字自洽。"""

    def test_json_output_is_internally_consistent(self):
        proc = _run(["--json", "--target", "scripts/ccn_debt_report.py"])
        assert proc.returncode == 0, proc.stderr
        payload = json.loads(proc.stdout)
        counted = sum(f["count"] for f in payload["files"].values())
        assert counted == payload["total_functions"]
        for info in payload["files"].values():
            assert info["max_ccn"] == max(fn["ccn"] for fn in info["functions"])

    def test_self_has_no_oversized_functions(self):
        """这个工具自己要过 Gate 3 —— 否则它就是新的债务。"""
        proc = _run(["--json", "--target", "scripts/ccn_debt_report.py"])
        payload = json.loads(proc.stdout)
        assert payload["total_functions"] == 0, payload["files"]

    def test_unknown_file_reports_zero_not_crash(self):
        proc = _run(["--file", "scripts/does_not_exist.py"])
        assert proc.returncode == 0
        assert "无超标函数" in proc.stdout
