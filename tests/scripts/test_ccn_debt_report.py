"""`scripts/ccn_debt_report.py` 的口径锁。

## 为什么要测这个量具

技术债清理计划（`docs/TECH_DEBT_PLAN.md`）里所有"进度"数字都出自这个脚本。
量具自己错了，进度就是假的。已经踩过**两次**：

1. 第一版用正则逐行匹配 lizard 输出，把各文件明细里的**全部函数**都当成超标行，
   得出 1606 个超标函数的错误数字（真实是 331）；
2. 第二版"修"成**只解析 Warnings 区块**，但 `lizard -C 5` **根本不产生该区块**
   （实测 1.21.3：`-C 1/2/3/4` 有、`-C 5/6` 没有），于是看板**长期恒报 0**，
   而"0"看起来像"债务清光了"。这是本仓历史上最坏的 fail-open 之一。

现在锁这几件事：

1. 解析**函数明细表**再按 `CCN > 5` 自行筛选 —— 既不把全部函数算成超标，
   也不依赖 lizard 的 Warnings 阈值语义；
2. 同一函数在明细表与 Warnings 区块里各出现一次时**只算一次**（去重）；
3. lizard 缺失/崩溃/无输出 ⇒ **报错退出**，绝不返回空列表冒充"零债务"；
   但 `rc=1` 表示"扫出了警告"，是正常结果，不能当失败；
4. 风险排序是「有测试保护的在前」，且这是启发式（漏认测试 = 排到后面，方向保守）。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import ccn_debt_report as report
from tests.knowledge.conftest import HAS_TRACKED_STANDARDS

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPT = REPO_ROOT / "scripts" / "ccn_debt_report.py"


LIZARD_SAMPLE = """\
================================================
  NLOC    CCN   token  PARAM  length  location
------------------------------------------------
      10      3     50      1      12 small_ok@1-12@a.py
      20      6     80      1      22 edge_six@30-52@a.py
      40     17    200      2      50 big_bad@20-70@b.py
================================================

!!!! Warnings (cyclomatic_complexity > 15 or length > 1000 or nloc > 1000000 or parameter_count > 100) !!!!
================================================
  NLOC    CCN   token  PARAM  length  location
------------------------------------------------
      40     17    200      2      50 big_bad@20-70@b.py
================================================
Total nloc   Avg.NLOC  AvgCCN  Avg.token   Fun Cnt
      80       30      12     150        2
"""


def _parse(text: str) -> list[report.Entry]:
    """复用 scan 的解析逻辑，但喂固定文本（不真的跑 lizard）。"""
    return report.parse_warnings(text)


class TestParsesDetailTableAndFiltersByCcn:
    """第三版口径：解析明细表 + 自行筛 CCN > 5。

    ⚠️ 旧的 `TestParsingOnlyTakesWarningsBlock` 锁的是**错误设计**（只读 Warnings
    区块），而 `-C 5` 根本不产生该区块，于是它"通过"的同时看板恒报 0。
    因更好的实现而失效的测试要按新语义重写，不能反过来迁就旧实现。
    """

    def test_only_functions_above_threshold_are_counted(self):
        """CCN 3 的 `small_ok` 不算；CCN 6 的 `edge_six` 算（刚超一点）。"""
        names = [e.name for e in _parse(LIZARD_SAMPLE)]
        assert "small_ok" not in names
        assert "edge_six" in names

    def test_function_appearing_in_both_tables_counts_once(self):
        """`big_bad` 在明细表与 Warnings 区块里都出现，只能算一次。

        ⚠️ 这是实测踩到的真实缺陷：去重前 `scripts/ccn_debt_report.py` 自身的
        同一个函数被算成 2 个，债务数字虚高。
        """
        names = [e.name for e in _parse(LIZARD_SAMPLE)]
        assert names.count("big_bad") == 1

    def test_correct_ccn_and_location(self):
        entries = _parse(LIZARD_SAMPLE)
        assert [(e.path, e.ccn, e.start) for e in entries] == [
            ("a.py", 6, 30),
            ("b.py", 17, 20),
        ]

    def test_over_by_is_measured_against_threshold(self):
        entries = {e.name: e for e in _parse(LIZARD_SAMPLE)}
        assert entries["big_bad"].over_by == 12
        assert entries["edge_six"].over_by == 1

    def test_empty_output_is_empty_not_crash(self):
        """纯空输入由 `scan()` 负责拦成 rc=2；`parse` 本身只返回空列表。"""
        assert _parse("") == []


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


class TestArchivedSprintScriptsAreExcludedFromTheDefaultFace:
    """xp-gate 的 sprint 归档目录不计入技术债口径。

    `.sprint-state/verify_batch.py` 与 `.sprint-history/sprint-*/verify_batch.py` 是
    某一次 sprint 的**一次性验证脚本**，被 `phase-outputs/*.md` 与
    `verification-events.jsonl` 逐条引用作为验收取证。它们 `main` 的 CCN 是 11，
    但删不得改不得（改了就断了溯源）。所以口径上排除，并在这里锁住，
    防止哪天悄悄漏回默认扫描面、把"债务 0"这个数字污染成 2。
    """

    def test_default_targets_do_not_include_archive_dirs(self):
        default = report._build_parser().get_default("target")
        assert default == ["scripts", "src"], f"默认扫描面被改了：{default}"

    def test_archive_dirs_are_not_in_default_face(self):
        for target in report._build_parser().get_default("target"):
            assert not target.startswith(".sprint-"), f"{target} 不该进默认扫描面"

    @pytest.mark.skipif(
        not HAS_TRACKED_STANDARDS,
        reason=(
            "归档脚本住在 .sprint-state/.sprint-history（开发过程资产），公开仓按设计不入库；"
            '"归档是否仍在库里"这个问题在公开仓不适用，内部仓会执行本用例。'
        ),
    )
    def test_archive_files_are_still_tracked_so_exclusion_is_deliberate(self):
        """排除的是"统计口径"，不是"文件不存在" —— 该断言只在内部仓成立。"""
        tracked = report._git_ls_files([".sprint-state", ".sprint-history"]) or []
        assert any("verify_batch.py" in f for f in tracked), (
            "归档脚本已不在库里，那条排除说明可以销账了（不是缺陷，但注释该更新）"
        )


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


class TestLizardFailureIsNeverReportedAsZeroDebt:
    """量具 fail-closed：测不出来 ≠ 没有债务。

    ⚠️ 这条锁是有来历的：`-C 5` 不产生 Warnings 区块的那段时间里，看板每次都打印
    "超标函数总数：0"，看上去像"债务清光了"。如果只锁"0 是 0"，这种 bug 永不被发现；
    必须锁"**工具不可用时不许返回 0**"这个方向。
    """

    def test_missing_lizard_raises_instead_of_returning_empty(self, monkeypatch):
        def _boom(_targets):
            return ["scripts/ccn_debt_report.py"]

        monkeypatch.setattr(report, "_tracked_py", _boom)
        monkeypatch.setattr(report, "find_lizard", lambda: "definitely-not-a-real-lizard-xyz")
        with pytest.raises(report.LizardUnavailable):
            report.scan(["scripts"])

    def test_nonzero_exit_raises(self, monkeypatch):
        class _Proc:
            returncode = 2
            stdout = ""
            stderr = "boom"

        monkeypatch.setattr(report, "_tracked_py", lambda _t: ["x.py"])
        monkeypatch.setattr(report, "find_lizard", lambda: "lizard")
        monkeypatch.setattr(report.subprocess, "run", lambda *_a, **_k: _Proc())
        with pytest.raises(report.LizardUnavailable):
            report.scan(["scripts"])

    def test_exit_code_one_is_a_normal_finding_not_a_failure(self, monkeypatch):
        """rc=1 是 lizard "扫出了警告"的正常结果，绝不能被当成失败。"""
        sample = (
            "  NLOC    CCN   token  PARAM  length  location\n"
            "-------\n"
            "      40     17    200      2      50 big@20-70@b.py\n"
        )

        class _Proc:
            returncode = 1
            stdout = sample
            stderr = ""

        monkeypatch.setattr(report, "_tracked_py", lambda _t: ["b.py"])
        monkeypatch.setattr(report, "find_lizard", lambda: "lizard")
        monkeypatch.setattr(report.subprocess, "run", lambda *_a, **_k: _Proc())
        entries = report.scan(["scripts"])
        assert [e.name for e in entries] == ["big"]

    def test_main_returns_two_and_says_so_on_failure(self, monkeypatch, capsys):
        monkeypatch.setattr(report, "_tracked_py", lambda _t: ["x.py"])
        monkeypatch.setattr(report, "find_lizard", lambda: "definitely-not-a-real-lizard-xyz")
        rc = report.main(["--target", "scripts"])
        assert rc == 2
        err = capsys.readouterr().err
        assert "无法计量" in err
        assert "超标函数总数" not in err

    def test_empty_stdout_raises(self, monkeypatch):
        class _Proc:
            returncode = 0
            stdout = "   "
            stderr = ""

        monkeypatch.setattr(report, "_tracked_py", lambda _t: ["x.py"])
        monkeypatch.setattr(report, "find_lizard", lambda: "lizard")
        monkeypatch.setattr(report.subprocess, "run", lambda *_a, **_k: _Proc())
        with pytest.raises(report.LizardUnavailable):
            report.scan(["scripts"])
