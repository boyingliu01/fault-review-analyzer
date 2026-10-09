"""#57：Phase 4 对齐证据的新鲜度核对必须**可判假**。

上游（`@boyingliu-xp-gate`）的病灶是 `xp-gate check-alignment` 在**没写出报告时仍 exit 0**
（`execSync` 吞异常），于是"要求产出但没产出"与"通过"同外观；而 Phase 4 转 completed
必需这份报告 ⇒ 门禁读到的是**上一轮的旧文件**。本仓库自己就有一条活证据：
`.sprint-state/sprint-state.json` 记 sprint-20261003-43 的 Phase 4 = completed，磁盘上的
报告却是 2026-09-04、`head_commit=145fbf0…`（该 sprint 之前的提交）。

npm 侧根因只能上游修（见 issue #57 的 AC1-3）。这里锁的是仓库侧那一半：
`scripts/check_alignment_evidence.py` 把"缺文件 / 非 JSON / head_commit 未知 / 证据不属于
当前这条线 / spec 换过 / 结论未通过"全部判红——未知状态一律当红（#45 AC2 同口径）。

`test_commits_after_the_evidence_do_not_make_it_red` 是**反向**判据：它钉住"用祖先关系
而不是 `head_commit == HEAD`"这个决定。严格相等会让 Phase 4 之后的正常提交（补文档、
加测试）全部推不上去——那会把一条真门禁做成一条恒红门禁。

环境隔离沿用 #54 的教训：宿主全局 git config 不得影响夹具（`GIT_CONFIG_GLOBAL` 指向
临时空文件），否则换一台机器就是另一种红。
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from typing import TYPE_CHECKING, Any

import pytest

from scripts.check_alignment_evidence import REGENERATE_HINT, check_evidence, main

if TYPE_CHECKING:
    from pathlib import Path

SPEC_TEXT = "requirements:\n  - id: REQ-001\n    text: 报告需要分组渲染\n"


def _git(repo: Path, *args: str) -> str:
    """在临时仓库里跑 git，并屏蔽宿主的全局/系统 git config（#54 的隔离教训）。

    同时剥离 hook 链泄漏的 GIT_* 仓库上下文变量（名单同
    scripts/check_alignment_evidence._clean_git_env）：门禁 pre-commit 下跑测试时
    git 会向 hook 导出 GIT_DIR，子进程的 git 调用会无视 cwd 全部落到真实仓库——
    2026-10-09 实测把 first/second/orphan 测试提交打进主仓历史并让本文件红一片。
    """
    blank = repo.parent / "empty-gitconfig"
    if not blank.exists():
        blank.write_text("", encoding="utf-8")
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("GIT_")
        or k in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CEILING_DIRECTORIES")
    }
    env["GIT_CONFIG_GLOBAL"] = str(blank)
    env["GIT_CONFIG_SYSTEM"] = str(blank)
    proc = subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, check=True, env=env
    )
    return proc.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> tuple[Path, str]:
    """一个有两个提交的小仓库，`.sprint-state/` 里有一份合法规范。

    返回 (repo, 第一个提交的 hash)——证据通常生成于第一个提交，之后的提交用来验
    "祖先关系不恒红"。
    """
    r = tmp_path / "repo"
    state = r / ".sprint-state"
    state.mkdir(parents=True)
    (state / "specification.yaml").write_text(SPEC_TEXT, encoding="utf-8")
    _git(r, "init", "-q")
    _git(r, "config", "user.email", "test@example.com")
    _git(r, "config", "user.name", "Test")
    _git(r, "config", "core.hooksPath", ".no-hooks")
    (r / "a.txt").write_text("first\n", encoding="utf-8")
    _git(r, "add", ".")
    _git(r, "commit", "-q", "-m", "first")
    first = _git(r, "rev-parse", "HEAD")
    (r / "a.txt").write_text("second\n", encoding="utf-8")
    _git(r, "commit", "-aqm", "second")
    return r, first


def _write_report(repo: Path, **overrides: Any) -> Path:
    spec_path = repo / ".sprint-state" / "specification.yaml"
    report = {
        "alignment_status": "PASS",
        "score": 100.0,
        "head_commit": _git(repo, "rev-parse", "HEAD"),
        "spec_hash": hashlib.sha256(spec_path.read_bytes()).hexdigest(),
        "misaligned_tests": [],
        "errors": [],
    }
    report.update(overrides)
    out = repo / ".sprint-state" / "phase-outputs" / "test-alignment-report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    return out


def _check(repo: Path, report: Path | None = None) -> list[str]:
    return check_evidence(
        report or repo / ".sprint-state" / "phase-outputs" / "test-alignment-report.json",
        repo / ".sprint-state" / "specification.yaml",
        root=repo,
    )


class TestGreenPath:
    def test_fresh_passing_evidence_has_no_problem(self, repo: tuple[Path, str]) -> None:
        r, _ = repo
        _write_report(r)
        assert _check(r) == []

    def test_commits_after_the_evidence_do_not_make_it_red(self, repo: tuple[Path, str]) -> None:
        """反向判据：证据生成于 HEAD~1 仍算新鲜（祖先关系，不是相等）。"""
        r, first = repo
        _write_report(r, head_commit=first)
        assert _check(r) == [], "Phase 4 之后的正常提交不该把门禁做成恒红"


class TestUnknownIsRed:
    def test_missing_report_is_red(self, repo: tuple[Path, str]) -> None:
        r, _ = repo
        problems = _check(r)
        assert len(problems) == 1
        assert "对齐证据不存在" in problems[0]
        assert REGENERATE_HINT in problems[0], "红必须给出可执行的下一步"

    def test_malformed_json_is_red(self, repo: tuple[Path, str]) -> None:
        r, _ = repo
        out = _write_report(r)
        out.write_text("{not json", encoding="utf-8")
        assert any("不是合法 JSON" in p for p in _check(r, out))

    def test_unknown_head_commit_is_red(self, repo: tuple[Path, str]) -> None:
        """生成时 git 失败会写 `unknown`（见 generate_alignment_report.get_head_commit）。"""
        r, _ = repo
        out = _write_report(r, head_commit="unknown")
        assert any("head_commit" in p for p in _check(r, out))

    def test_missing_spec_file_is_red(self, repo: tuple[Path, str]) -> None:
        """没有规范就无从判断证据属于哪一轮 ⇒ 未知当红。"""
        r, _ = repo
        out = _write_report(r)
        (r / ".sprint-state" / "specification.yaml").unlink()
        assert any("规范文件不存在" in p for p in _check(r, out))


class TestStaleEvidenceIsRed:
    def test_evidence_about_another_spec_is_red(self, repo: tuple[Path, str]) -> None:
        """本轮撞上的形态：换了一轮 sprint（规范变了）却仍在用上一轮的报告。"""
        r, _ = repo
        out = _write_report(r)
        (r / ".sprint-state" / "specification.yaml").write_text(
            "requirements:\n  - id: REQ-002\n", encoding="utf-8"
        )
        problems = _check(r, out)
        assert any("spec_hash" in p for p in problems)

    @pytest.fixture
    def orphan_commit(self, repo: tuple[Path, str]) -> tuple[Path, str]:
        """一条与主线无共同祖先的真提交（orphan 分支）⇒ merge-base 以 exit 1 判"不是"。"""
        r, _ = repo
        branch = _git(r, "rev-parse", "--abbrev-ref", "HEAD")
        _git(r, "checkout", "-q", "--orphan", "unrelated-line")
        (r / "side.txt").write_text("side\n", encoding="utf-8")
        _git(r, "add", "-A")
        _git(r, "commit", "-q", "-m", "orphan")
        orphan = _git(r, "rev-parse", "HEAD")
        _git(r, "checkout", "-q", branch)
        return r, orphan

    def test_evidence_from_an_unrelated_commit_is_red(
        self, orphan_commit: tuple[Path, str]
    ) -> None:
        r, orphan = orphan_commit
        out = _write_report(r, head_commit=orphan)
        assert any("不是 HEAD" in p for p in _check(r, out))

    def test_nonexistent_commit_is_unverifiable_not_stale(self, repo: tuple[Path, str]) -> None:
        """引用仓库里不存在的提交：git 以 exit 128 报错，不是 exit 1 的"不是祖先"。

        把 git 故障混进 False 会把"核对不了"谎报成"不属于当前这条线"——两条红
        长得一样，读的人就分不清该修证据还是该修环境。未知状态必须点名自己。
        """
        r, _ = repo
        out = _write_report(r, head_commit="0" * 40)
        problems = _check(r, out)
        assert any("无法核对证据归属" in p for p in problems)
        assert not any("不是 HEAD" in p for p in problems), (
            "git 出错（未知）不得伪装成'不是祖先'（过时）"
        )

    def test_git_broken_reports_unverifiable_head(
        self, repo: tuple[Path, str], tmp_path: Path
    ) -> None:
        """root 取不到 HEAD 时单独报"核对不了"，不得掉进"证据过时"的消息分支
        （走查 A1：吞掉 git 失败会误导修复方向）。畸形 `.git` 文件让 rev-parse
        **确定性**失败——不依赖 tmp 目录是否恰好位于某个真仓库之下。"""
        r, _ = repo
        out = _write_report(r)
        not_a_repo = tmp_path / "plain-dir"
        not_a_repo.mkdir()
        (not_a_repo / ".git").write_text("", encoding="utf-8")
        problems = check_evidence(out, r / ".sprint-state" / "specification.yaml", root=not_a_repo)
        assert any("无法确定当前 HEAD" in p for p in problems)
        assert not any("不是 HEAD" in p for p in problems)

    def test_head_ahead_of_repo_is_red(self, repo: tuple[Path, str]) -> None:
        """显式传一个仓库里不存在的 ref 时也必须红，不能因取不到 HEAD 而放行。"""
        r, _ = repo
        out = _write_report(r)
        problems = check_evidence(
            out,
            r / ".sprint-state" / "specification.yaml",
            root=r,
            head="1" * 40,
        )
        assert problems, "head 无法解析时不得判绿"


class TestAlignmentConclusionIsRed:
    def test_fail_status_is_red(self, repo: tuple[Path, str]) -> None:
        r, _ = repo
        out = _write_report(
            r, alignment_status="FAIL", score=40.0, misaligned_tests=[{"test_name": "REQ-001"}]
        )
        problems = _check(r, out)
        assert any("alignment_status=FAIL" in p for p in problems)


class TestCliContract:
    def _argv(self, r: Path, out: Path | None = None) -> list[str]:
        report = out or r / ".sprint-state" / "phase-outputs" / "test-alignment-report.json"
        return [
            "--report",
            str(report),
            "--spec",
            str(r / ".sprint-state" / "specification.yaml"),
            "--root",
            str(r),
        ]

    def test_main_returns_one_when_problems(self, repo: tuple[Path, str], capsys: Any) -> None:
        r, _ = repo
        assert main(self._argv(r)) == 1
        printed = capsys.readouterr().out
        assert "❌" in printed
        assert REGENERATE_HINT in printed, "CLI 的红必须能直接照做"

    def test_main_returns_zero_on_fresh_evidence(self, repo: tuple[Path, str], capsys: Any) -> None:
        r, _ = repo
        out = _write_report(r)
        assert main(self._argv(r, out)) == 0
        assert "✅" in capsys.readouterr().out
