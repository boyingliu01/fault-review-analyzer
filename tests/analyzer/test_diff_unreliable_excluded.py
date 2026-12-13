"""#84：不可信 diff 必须在**数据层**被排除，不能只贴标记。

#52 只做了标注：`operType=modify` + 空 `latestContent` 的文件会带
`diff_unreliable=True`，但它的假"整文件删除" diff 仍原样进入
`commit.diff` → `diff_stats` → 违规初筛（`material.py` 读 commit diff）→
LLM 根因分析。产物于是同时写着"这份 diff 不可信"与"删除了 1573 行"。

排除面分三层锁（client 侧判据在 `tests/api/test_diff_scope_and_fake_deletion.py`
的 `TestUnreliableDiffIsExcludedFromAnalysis`）：

- handler：`diff_provenance` 报出被排除文件清单（`diff_unreliable_files`）；
- 真实分析器：diff 已置空的 commit 不计入 `diff_stats`；
- pipeline：全部文件被排除时登记降级且不发起 LLM 调用；混合场景不降级，
  但清单照常报出。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.analysis.code_change_analyzer import CodeChangeAnalyzer
from src.analyzer.handlers.code_analysis import CodeAnalysisHandler, to_analysis_commits
from src.analyzer.pipeline import (
    STAGE_CODE_CHANGE,
    STAGE_DEGRADED,
    STAGE_SUCCESS,
    AnalysisPipeline,
    PipelineConfig,
    PipelineResult,
)
from src.api.models import CodeChange, CommitInfo, DevelopmentInfo, TaskInfo

TRUSTED_DIFF = "@@ -1,1 +1,2 @@\n class A {}\n+    void b() {}"
UNRELIABLE_REASON = (
    "operType=modify 但 latestContent 为空（A.java）：服务端未返回修改后内容，"
    "diffContent 呈现为'整文件删除'，该文件 diff 不可信"
)


def _unreliable_change(path: str = "A.java") -> CodeChange:
    return CodeChange(
        file_path=path,
        change_type="modify",
        old_content="package a;",
        new_content="",
        diff_unreliable=True,
        diff_unreliable_reason=UNRELIABLE_REASON,
    )


def _trusted_change(path: str = "B.java") -> CodeChange:
    return CodeChange(file_path=path, change_type="modify", old_content="x", new_content="y")


def _commit(*, diff: str, changes: list[CodeChange], unreliable: bool = False) -> CommitInfo:
    return CommitInfo(
        commit_id="a429a38e",
        message="[900118028] 5227a690..a429a38e",
        time=datetime(2026, 9, 22),
        changes=[c.file_path for c in changes],
        diff=diff,
        diff_scope="branch-aggregate 5227a690..a429a38e",
        diff_unreliable=unreliable,
        code_changes=changes,
    )


def _task(commit: CommitInfo) -> TaskInfo:
    return TaskInfo(
        task_id=900118028,
        title="t",
        description="d",
        create_time=datetime(2026, 9, 22),
        is_commit_code="Y",
        development=DevelopmentInfo(commits=[commit]),
    )


class TestProvenanceListsExcludedFiles:
    """`diff_provenance` 必须告诉读者"分析面缺了哪几个文件"。"""

    def test_unreliable_files_are_listed(self) -> None:
        provenance = CodeAnalysisHandler.diff_provenance(
            [
                {
                    "diff_unreliable": True,
                    "code_changes": [
                        {"file_path": "A.java", "diff_unreliable": True},
                        {"file_path": "B.java", "diff_unreliable": True},
                    ],
                }
            ]
        )
        assert provenance["diff_unreliable_files"] == ["A.java", "B.java"]

    def test_reliable_only_yields_no_exclusions(self) -> None:
        provenance = CodeAnalysisHandler.diff_provenance(
            [{"diff_unreliable": False, "code_changes": [{"file_path": "B.java"}]}]
        )
        assert provenance["diff_unreliable_files"] == []

    def test_no_commits_yields_empty_list(self) -> None:
        assert CodeAnalysisHandler.diff_provenance([])["diff_unreliable_files"] == []

    def test_files_are_deduplicated_and_order_preserved(self) -> None:
        """同文件跨 commit 重复、同 commit 重复都不该把清单撑大。"""
        change = {"file_path": "A.java", "diff_unreliable": True}
        provenance = CodeAnalysisHandler.diff_provenance(
            [
                {"diff_unreliable": True, "code_changes": [change, change]},
                {"diff_unreliable": True, "code_changes": [change]},
            ]
        )
        assert provenance["diff_unreliable_files"] == ["A.java"]

    def test_blank_file_path_is_ignored(self) -> None:
        provenance = CodeAnalysisHandler.diff_provenance(
            [
                {
                    "diff_unreliable": True,
                    "code_changes": [{"file_path": "", "diff_unreliable": True}],
                }
            ]
        )
        assert provenance["diff_unreliable_files"] == []


class TestRealAnalyzerIgnoresExcludedDiff:
    """假删除 diff 不在 commit 里，`diff_stats` 自然不计它（真实分析器，不用 mock）。"""

    @staticmethod
    def _stats(commits: list[CommitInfo]) -> dict[str, Any]:
        result = CodeChangeAnalyzer().analyze_code_changes(to_analysis_commits(commits))
        return cast("dict[str, Any]", result["diff_stats"])

    def test_excluded_diff_contributes_nothing(self) -> None:
        stats = self._stats([_commit(diff="", changes=[_unreliable_change()], unreliable=True)])
        assert stats == {"total_added": 0, "total_removed": 0}

    def test_trusted_diff_still_counted_in_mixed_case(self) -> None:
        """反向判据：排除只作用于不可信文件，可信文件的统计不受牵连。"""
        stats = self._stats(
            [
                _commit(
                    diff=TRUSTED_DIFF,
                    changes=[_unreliable_change(), _trusted_change()],
                    unreliable=True,
                )
            ]
        )
        assert stats == {"total_added": 1, "total_removed": 0}


def _make_pipeline(**pipeline_kwargs: Any) -> AnalysisPipeline:
    return AnalysisPipeline(config=MagicMock(), pipeline_config=PipelineConfig(**pipeline_kwargs))


def _analyzer() -> MagicMock:
    analyzer = MagicMock()
    analyzer.analyze_code_changes.return_value = {
        "summary": {"total_commits": 1},
        "diff_stats": {"total_added": 0, "total_removed": 0},
        "detected_patterns": [],
    }
    analyzer.generate_analysis_text.return_value = "无可用 diff"
    return analyzer


class TestPipelineRegistersExcludedDiffDegradation:
    """全部文件被排除时，产物必须说明"为什么代码证据是空的"。"""

    @pytest.mark.asyncio
    async def test_all_excluded_registers_degradation_and_skips_llm(self) -> None:
        pipeline = _make_pipeline(use_llm=True)
        result = PipelineResult(task_id=900118028)

        with (
            patch.object(pipeline, "_get_code_change_analyzer", return_value=_analyzer()),
            patch.object(pipeline, "_llm_analyze_code_diff", new_callable=AsyncMock) as mock_llm,
            patch.object(pipeline, "_detect_violations"),
        ):
            await pipeline._analyze_code_changes(
                _task(_commit(diff="", changes=[_unreliable_change()], unreliable=True)), result
            )

        assert mock_llm.await_count == 0, "无可信 diff 时不发起 LLM 调用（空证据不判真）"
        steps = [note.step for note in result.degradations]
        assert "code_analysis.diff_unreliable" in steps

        note = next(n for n in result.degradations if n.step == "code_analysis.diff_unreliable")
        assert "1 个文件" in note.reason
        assert "已从代码分析中排除" in note.reason
        assert "人工核对" in note.impact

    @pytest.mark.asyncio
    async def test_analysis_names_the_excluded_files(self) -> None:
        pipeline = _make_pipeline(use_llm=False)
        result = PipelineResult(task_id=900118028)

        with (
            patch.object(pipeline, "_get_code_change_analyzer", return_value=_analyzer()),
            patch.object(pipeline, "_detect_violations"),
        ):
            await pipeline._analyze_code_changes(
                _task(
                    _commit(
                        diff="",
                        changes=[_unreliable_change("A.java"), _unreliable_change("C.java")],
                        unreliable=True,
                    )
                ),
                result,
            )

        assert result.code_change_analysis is not None
        assert result.code_change_analysis["diff_unreliable_files"] == ["A.java", "C.java"]
        assert result.code_change_analysis["diff_unreliable"] is True

    @pytest.mark.asyncio
    async def test_mixed_case_does_not_degrade(self) -> None:
        """还剩可信文件时分析照常进行——不降级，但清单照常报出。"""
        pipeline = _make_pipeline(use_llm=True)
        result = PipelineResult(task_id=900118028)

        with (
            patch.object(pipeline, "_get_code_change_analyzer", return_value=_analyzer()),
            patch.object(pipeline, "_llm_analyze_code_diff", new_callable=AsyncMock) as mock_llm,
            patch.object(pipeline, "_detect_violations"),
        ):
            mock_llm.return_value = "改了 B.java"
            await pipeline._analyze_code_changes(
                _task(
                    _commit(
                        diff=TRUSTED_DIFF,
                        changes=[_unreliable_change(), _trusted_change()],
                        unreliable=True,
                    )
                ),
                result,
            )

        assert mock_llm.await_count == 1, "有可信 diff 时 LLM 语义分析照常进行"
        steps = [note.step for note in result.degradations]
        assert "code_analysis.diff_unreliable" not in steps
        assert result.code_change_analysis is not None
        assert result.code_change_analysis["diff_unreliable_files"] == ["A.java"]

    @pytest.mark.asyncio
    async def test_no_unreliable_files_means_no_degradation(self) -> None:
        pipeline = _make_pipeline(use_llm=False)
        result = PipelineResult(task_id=900118028)

        with (
            patch.object(pipeline, "_get_code_change_analyzer", return_value=_analyzer()),
            patch.object(pipeline, "_detect_violations"),
        ):
            await pipeline._analyze_code_changes(
                _task(_commit(diff=TRUSTED_DIFF, changes=[_trusted_change()])), result
            )

        steps = [note.step for note in result.degradations]
        assert "code_analysis.diff_unreliable" not in steps
        assert result.code_change_analysis is not None
        assert result.code_change_analysis["diff_unreliable_files"] == []


class TestStageStatusReportsExclusion:
    """降级登记经 `_run_aux_stage` 的增量分支映射到 `stage_status`。"""

    @pytest.mark.asyncio
    async def test_all_excluded_marks_code_change_degraded(self) -> None:
        pipeline = _make_pipeline(use_llm=False)
        result = PipelineResult(task_id=900118028)

        with (
            patch.object(pipeline, "_get_code_change_analyzer", return_value=_analyzer()),
            patch.object(pipeline, "_detect_violations"),
        ):
            await pipeline._run_code_change_stage(
                _task(_commit(diff="", changes=[_unreliable_change()], unreliable=True)), result
            )

        assert result.stage_status[STAGE_CODE_CHANGE] == STAGE_DEGRADED

    @pytest.mark.asyncio
    async def test_mixed_case_stays_success(self) -> None:
        pipeline = _make_pipeline(use_llm=False)
        result = PipelineResult(task_id=900118028)

        with (
            patch.object(pipeline, "_get_code_change_analyzer", return_value=_analyzer()),
            patch.object(pipeline, "_detect_violations"),
        ):
            await pipeline._run_code_change_stage(
                _task(
                    _commit(
                        diff=TRUSTED_DIFF,
                        changes=[_unreliable_change(), _trusted_change()],
                        unreliable=True,
                    )
                ),
                result,
            )

        assert result.stage_status[STAGE_CODE_CHANGE] == STAGE_SUCCESS
