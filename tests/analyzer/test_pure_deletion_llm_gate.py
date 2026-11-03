"""#29 纯删除型代码变更从未进入 LLM 语义分析 —— 两个门槛必须拆开。

`_analyze_code_changes` 原先让 LLM 语义分析与违规初筛**共用同一个门槛**
（`all_diff_content`，即"有没有新增行"）：

    all_diff_content = handler.collect_diff_content(task_data)     # 只含 + 行
    if self._pipeline_config.use_llm and all_diff_content:         # ← 门槛看的是新增行
        llm_analysis = await self._llm_analyze_code_diff(commits_data)   # ← 入参是原始 diff

而 `CodeAnalysisHandler.llm_analyze_code_diff` 的 prompt 明确要求"区分'删除代码'和
'将代码移入条件分支'是完全不同的操作"，`extract_added_lines` 对纯删除 diff 返回 `""`。
于是"删除引入的故障"（删掉空检查 / 删掉事务注解）这一整类最难自动归因的变更，
**一次都没被 LLM 看过**。

两个门槛各自需要的证据并不相同，所以判据也分两条（拆开时不许互相牵连）：

- 违规初筛：保持 `if all_diff_content:` —— 只针对本次**新增**的代码，
  这是 11964851 误报修复的本意，**不能放宽**；
- LLM 语义分析：任一 commit 有原始 diff 即分析（删除行正是它要看的证据）。
"""

from __future__ import annotations

import inspect
from datetime import datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.analyzer.handlers.code_analysis import CodeAnalysisHandler
from src.analyzer.pipeline import AnalysisPipeline, PipelineConfig, PipelineResult
from src.api.models import CodeChange, CommitInfo, DevelopmentInfo, TaskInfo

PURE_DELETION_DIFF = "@@ -1,4 +1,2 @@\n- if (order == null) {\n-     throw new NPE();\n- }\n ctx"
MIXED_DIFF = "@@ -1,2 +1,3 @@\n- old\n+ new\n+ extra"


def _make_pipeline(**pipeline_kwargs: Any) -> AnalysisPipeline:
    return AnalysisPipeline(config=MagicMock(), pipeline_config=PipelineConfig(**pipeline_kwargs))


def _task(diff: str, commit_id: str = "abc123") -> TaskInfo:
    return TaskInfo(
        task_id=12345,
        title="t",
        description="d",
        create_time=datetime(2026, 8, 23),
        is_commit_code="Y",
        development=DevelopmentInfo(
            commits=[
                CommitInfo(
                    commit_id=commit_id,
                    message="fix: 删除空检查",
                    time=datetime(2026, 8, 23),
                    diff=diff,
                )
            ]
        ),
    )


def _analyzer(analysis_text: str = "diff 摘要") -> MagicMock:
    analyzer = MagicMock()
    analyzer.analyze_code_changes.return_value = {
        "summary": "s",
        "diff_stats": {"total_added": 0, "total_removed": 3},
        "detected_patterns": [],
    }
    analyzer.generate_analysis_text.return_value = analysis_text
    return analyzer


class TestPureDeletionReachesLlmAnalysis:
    """AC①②：单 commit 纯删除 + use_llm=True → `llm_analysis` 非空。"""

    @pytest.mark.asyncio
    async def test_pure_deletion_llm_analysis_is_non_empty(self) -> None:
        """**直接**判据（不依赖改锁）：纯删除时 `llm_analysis` 必须是真内容。

        这条是与 `test_pipeline_delegation.py` 那条改过的锁**独立**的一条，
        免得"改锁"成了 AC② 的唯一证据。
        """
        pipeline = _make_pipeline(use_llm=True)
        result = PipelineResult(task_id=12345)

        with (
            patch.object(pipeline, "_get_code_change_analyzer", return_value=_analyzer()),
            patch.object(pipeline, "_llm_analyze_code_diff", new_callable=AsyncMock) as mock_llm,
            patch.object(pipeline, "_detect_violations"),
        ):
            mock_llm.return_value = "删除了判空分支"
            await pipeline._analyze_code_changes(_task(PURE_DELETION_DIFF), result)

        assert result.code_change_analysis is not None
        assert result.code_change_analysis["llm_analysis"] == "删除了判空分支"
        assert result.code_change_analysis["llm_analysis"] != ""
        assert "LLM分析" in result.code_change_analysis["analysis_text"]

    @pytest.mark.asyncio
    async def test_pure_deletion_is_sent_to_llm(self) -> None:
        pipeline = _make_pipeline(use_llm=True)
        result = PipelineResult(task_id=12345)

        with (
            patch.object(pipeline, "_get_code_change_analyzer", return_value=_analyzer()),
            patch.object(pipeline, "_llm_analyze_code_diff", new_callable=AsyncMock) as mock_llm,
            patch.object(pipeline, "_detect_violations") as mock_detect,
        ):
            mock_llm.return_value = "删除了入参判空分支，异常将从更深处抛出"
            await pipeline._analyze_code_changes(_task(PURE_DELETION_DIFF), result)

        assert mock_llm.await_count == 1, "纯删除变更必须进入 LLM 语义分析（#29 的核心判据）"
        assert result.code_change_analysis is not None
        assert (
            result.code_change_analysis["llm_analysis"] == "删除了入参判空分支，异常将从更深处抛出"
        )
        assert result.code_change_analysis["llm_analysis"], "llm_analysis 不得为空串"
        assert mock_detect.call_count == 0, "初筛门槛不放宽：新增行证据为空仍不送初筛"

    @pytest.mark.asyncio
    async def test_llm_receives_the_raw_diff_not_the_added_lines_only(self) -> None:
        """入参是原始 diff 列表（含 - 行）——prompt 就是按含删除行设计的。"""
        pipeline = _make_pipeline(use_llm=True)
        result = PipelineResult(task_id=12345)

        with (
            patch.object(pipeline, "_get_code_change_analyzer", return_value=_analyzer()),
            patch.object(pipeline, "_llm_analyze_code_diff", new_callable=AsyncMock) as mock_llm,
            patch.object(pipeline, "_detect_violations"),
        ):
            mock_llm.return_value = "结论"
            await pipeline._analyze_code_changes(_task(PURE_DELETION_DIFF), result)

        assert mock_llm.await_args is not None
        forwarded = mock_llm.await_args.args[0]
        assert forwarded[0]["diff"] == PURE_DELETION_DIFF, "传给 LLM 的必须是含删除行的原始 diff"

    @pytest.mark.asyncio
    async def test_added_only_diff_still_reaches_llm(self) -> None:
        """非退化：有新增行的路径行为不变。"""
        pipeline = _make_pipeline(use_llm=True)
        result = PipelineResult(task_id=12345)

        with (
            patch.object(pipeline, "_get_code_change_analyzer", return_value=_analyzer()),
            patch.object(pipeline, "_llm_analyze_code_diff", new_callable=AsyncMock) as mock_llm,
            patch.object(pipeline, "_detect_violations", return_value=[]),
        ):
            mock_llm.return_value = "结论"
            await pipeline._analyze_code_changes(_task(MIXED_DIFF), result)

        assert mock_llm.await_count == 1


class TestLlmGateDoesNotWiden:
    """AC③④：门槛只放宽到"任一 commit 有原始 diff"，不放宽到别的条件。"""

    @pytest.mark.asyncio
    async def test_use_llm_false_makes_zero_llm_calls(self) -> None:
        """use_llm=False → 零 LLM 调用（现状即有，勿退化），纯删除也不例外。"""
        pipeline = _make_pipeline(use_llm=False)
        result = PipelineResult(task_id=12345)

        with (
            patch.object(pipeline, "_get_code_change_analyzer", return_value=_analyzer()),
            patch.object(pipeline, "_llm_analyze_code_diff", new_callable=AsyncMock) as mock_llm,
            patch.object(pipeline, "_detect_violations") as mock_detect,
        ):
            await pipeline._analyze_code_changes(_task(PURE_DELETION_DIFF), result)

        assert mock_llm.await_count == 0
        assert mock_detect.call_count == 0
        assert result.code_change_analysis is not None
        assert result.code_change_analysis["llm_analysis"] == ""

    @pytest.mark.asyncio
    async def test_commit_without_any_diff_does_not_call_llm(self) -> None:
        """无原始 diff 的 commit 不该叫 LLM（空证据不判真）。"""
        pipeline = _make_pipeline(use_llm=True)
        result = PipelineResult(task_id=12345)

        with (
            patch.object(pipeline, "_get_code_change_analyzer", return_value=_analyzer()),
            patch.object(pipeline, "_llm_analyze_code_diff", new_callable=AsyncMock) as mock_llm,
            patch.object(pipeline, "_detect_violations") as mock_detect,
        ):
            await pipeline._analyze_code_changes(_task(""), result)

        assert mock_llm.await_count == 0
        assert mock_detect.call_count == 0

    @pytest.mark.asyncio
    async def test_all_unreliable_diff_skips_llm_and_records_degradation(self) -> None:
        """#84：全部 diff 不可信 → 不叫 LLM，并留下可审计的 degradation 记录。

        "没有 diff"与"有 diff 但已被排除"必须在产物里分得开：前者是这单没代码
        变更，后者是服务端缺数据——混为一谈会让根因分析误以为"代码没动过"。
        """
        task = _task("")
        commit = task.development.commits[0]  # type: ignore[union-attr]
        commit.diff_unreliable = True
        commit.code_changes = [
            CodeChange(
                file_path="A.java",
                change_type="modify",
                diff_unreliable=True,
                diff_unreliable_reason="operType=modify 但 latestContent 为空",
            )
        ]
        pipeline = _make_pipeline(use_llm=True)
        result = PipelineResult(task_id=12345)

        with (
            patch.object(pipeline, "_get_code_change_analyzer", return_value=_analyzer()),
            patch.object(pipeline, "_llm_analyze_code_diff", new_callable=AsyncMock) as mock_llm,
            patch.object(pipeline, "_detect_violations") as mock_detect,
        ):
            await pipeline._analyze_code_changes(task, result)

        assert mock_llm.await_count == 0, "不可信 diff 不得作为 LLM 的根因证据"
        assert mock_detect.call_count == 0
        assert "code_analysis.diff_unreliable" in [note.step for note in result.degradations]

    @pytest.mark.asyncio
    async def test_mixed_diff_records_partial_exclusion_degradation(self) -> None:
        """混合场景：LLM 仍分析可信 diff，但结构化产物必须登记被排除的文件。"""
        task = _task(MIXED_DIFF)
        task.development.commits.append(  # type: ignore[union-attr]
            CommitInfo(
                commit_id="def456",
                message="fix: 另一处修改",
                time=datetime(2026, 8, 23),
                diff="",
                diff_unreliable=True,
                code_changes=[
                    CodeChange(
                        file_path="B.java",
                        change_type="modify",
                        diff_unreliable=True,
                        diff_unreliable_reason="operType=modify 但 latestContent 为空",
                    )
                ],
            )
        )
        pipeline = _make_pipeline(use_llm=True)
        result = PipelineResult(task_id=12345)

        with (
            patch.object(pipeline, "_get_code_change_analyzer", return_value=_analyzer()),
            patch.object(pipeline, "_llm_analyze_code_diff", new_callable=AsyncMock) as mock_llm,
            patch.object(pipeline, "_detect_violations"),
        ):
            mock_llm.return_value = "结论"
            await pipeline._analyze_code_changes(task, result)

        assert mock_llm.await_count == 1, "可信 diff 仍要进入 LLM"
        notes = [n for n in result.degradations if n.step == "code_analysis.diff_unreliable"]
        assert len(notes) == 1
        assert "仅分析其余可信 diff" in notes[0].reason

    @pytest.mark.asyncio
    async def test_pure_deletion_skips_violation_screening(self) -> None:
        """AC④ 本轮复述锁：初筛门槛 `if all_diff_content:` **不能放宽**。

        与 `test_pipeline_delegation.py::TestCodeAnalysisOrchestration
        ::test_pure_deletion_diff_skips_violation_screening` 同判据，放在本文件是为了
        让"两个门槛拆开了但初筛没被牵连"这条 AC 与 #29 的其余判据同处一屏。
        """
        pipeline = _make_pipeline(use_llm=True)
        result = PipelineResult(task_id=12345)

        with (
            patch.object(pipeline, "_get_code_change_analyzer", return_value=_analyzer()),
            patch.object(pipeline, "_llm_analyze_code_diff", new_callable=AsyncMock),
            patch.object(pipeline, "_detect_violations") as mock_detect,
        ):
            await pipeline._analyze_code_changes(_task(PURE_DELETION_DIFF), result)

        assert mock_detect.call_count == 0
        # 不用 `in (None, [])`：那会把"初筛没跑（未置位）"与"初筛跑了但没命中"
        # 当成同一件事，正是本批在修的"把不同原因混为一谈"。本路径上
        # `PipelineResult.violations` 的声明默认值是 `None` 且初筛被跳过，
        # 所以**必须**是 None——初筛若悄悄跑了，这里就该红。
        assert result.violations is None

    @pytest.mark.asyncio
    async def test_no_code_changes_short_circuits_before_llm(self) -> None:
        """业务规则 1 仍然前置：无代码变更的故障单不碰 LLM。"""
        pipeline = _make_pipeline(use_llm=True)
        task = _task(PURE_DELETION_DIFF)
        task.is_commit_code = "N"
        task.development = None
        result = PipelineResult(task_id=12345)

        with patch.object(pipeline, "_llm_analyze_code_diff", new_callable=AsyncMock) as mock_llm:
            await pipeline._analyze_code_changes(task, result)

        assert mock_llm.await_count == 0


class TestGateSplitIsStructural:
    """结构锁：门槛判据必须真的分成两条，不能又合并回 `all_diff_content`。

    ⚠️ 扫描范围是 `_analyze_code_changes` **连同它拆出去的门槛方法**
    （`_llm_diff_analysis` / `_merge_violations`）。原先只扫 `_analyze_code_changes`
    一个函数体，两处门槛各自抽成方法后这条锁就落空了——"落在空处"比"变窄"更危险，
    因为它形状上还是绿的，所以这里显式列出参与编排的方法族。
    """

    #: 参与"两道门槛"编排的方法（门槛重组时必须同步这个清单）。
    _GATE_METHODS = ("_analyze_code_changes", "_llm_diff_analysis", "_merge_violations")

    @classmethod
    def _source(cls) -> str:
        return "\n".join(
            inspect.getsource(getattr(AnalysisPipeline, name)) for name in cls._GATE_METHODS
        )

    def test_llm_gate_reads_raw_diff_not_added_lines(self) -> None:
        source = self._source()
        assert "has_raw_diff" in source, (
            "LLM 门槛须判'任一 commit 有原始 diff'，否则纯删除型永远进不去"
        )
        # 两个条件可以在同一行（`if use_llm and has_raw_diff`），也可以拆成两道守卫，
        # 但**必须都在**且都在看 LLM 门槛的那个方法里。
        llm_gate = inspect.getsource(AnalysisPipeline._llm_diff_analysis)
        assert "use_llm" in llm_gate, "LLM 门槛必须判 use_llm（关掉 LLM 就不能发起调用）"
        assert "has_raw_diff" in llm_gate, "LLM 门槛必须判 has_raw_diff（#29 的核心）"
        combined = [
            line for line in source.splitlines() if "use_llm" in line and "all_diff_content" in line
        ]
        assert not combined, "LLM 门槛不得再与新增行证据共用条件（#29 的根因就是两者共用）"

    def test_violation_gate_still_reads_added_lines(self) -> None:
        source = self._source()
        assert "if all_diff_content:" in source or "if not all_diff_content:" in source, (
            "违规初筛门槛必须仍然只看 `all_diff_content`（= 新增行），"
            "不得改用原始 diff 或其它更宽的条件（11964851 误报修复的本意）"
        )


class TestHandlerGateHelperIsSingleSourced:
    """门槛判据的唯一实现住在 handler，pipeline 只调用。"""

    def test_handler_exposes_raw_diff_gate(self) -> None:
        assert hasattr(CodeAnalysisHandler, "has_raw_diff"), (
            "门槛判据由 handler 提供，避免 pipeline 再写一份 `c.get('diff')` 迭代"
        )

    def test_has_raw_diff_true_for_pure_deletion(self) -> None:
        assert CodeAnalysisHandler.has_raw_diff([{"diff": PURE_DELETION_DIFF}]) is True

    def test_has_raw_diff_false_for_empty_diff(self) -> None:
        assert CodeAnalysisHandler.has_raw_diff([{"diff": ""}, {"diff": None}]) is False

    def test_has_raw_diff_false_for_no_commits(self) -> None:
        assert CodeAnalysisHandler.has_raw_diff([]) is False
