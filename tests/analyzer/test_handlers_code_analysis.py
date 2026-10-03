"""CodeAnalysisHandler 的独立单元测试（#13 AC「每个 Handler 有独立单测」）。

刻意不经过 pipeline：提交映射、diff 证据口径、violation 逐规则对齐、LLM 降级
这四段行为都有自己的契约，绑在 pipeline 上测就得连带装配 ConfigManager。
"""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.analyzer.handlers.code_analysis import CodeAnalysisHandler, to_analysis_commits
from src.api.models import CommitInfo, DevelopmentInfo, TaskInfo


def _commit(
    diff: str = "+int a;", *, commit_id: str = "c1", time: datetime | None = None
) -> CommitInfo:
    return CommitInfo(
        commit_id=commit_id,
        message="fix: npe",
        author="dev",
        time=time if time is not None else datetime(2026, 8, 24, 10, 30),
        changes=["A.java", "B.java"],
        diff=diff,
        branch="main",
        repository="repo",
    )


def _task(*commits: CommitInfo, is_commit_code: str = "N") -> TaskInfo:
    task = TaskInfo(
        task_id=12345,
        title="空指针",
        description="描述",
        create_time=datetime(2026, 8, 23),
        is_commit_code=is_commit_code,
    )
    if not commits:
        return task
    return task.model_copy(update={"development": DevelopmentInfo(commits=list(commits))})


def _detector(*, is_violation: bool = True, **fields: Any) -> MagicMock:
    detection = SimpleNamespace(
        is_violation=is_violation,
        rule_details=fields.get("rule_details", []),
        violated_rules=fields.get("violated_rules", []),
        violation_type=fields.get("violation_type", ""),
        evidence=fields.get("evidence", ""),
    )
    return MagicMock(detect=MagicMock(return_value=detection))


class TestToAnalysisCommits:
    """提交视图是全仓唯一一份映射（曾在 pipeline 与聚类侧各写一遍）。"""

    def test_maps_every_key_exactly(self) -> None:
        """映射是**精确**的：多一个少一个键都算契约变更。

        原断言是 8 个键（名字 `test_maps_eight_keys`）。#52 加了 3 个（`diff_scope` /
        `diff_unreliable` / `code_changes`）——diff 的**来源口径与可信度**必须跟着证据
        走到产物，否则失真的 `diff_stats` 会被当成事实（实测 11802887）。
        本条随之改名（不再钉住"8"这个会漂移的计数），判据本身不变：键集必须精确相等。
        """
        row = to_analysis_commits([_commit()])[0]

        assert row == {
            "commit_id": "c1",
            "author": "dev",
            "message": "fix: npe",
            "diff": "+int a;",
            "files_changed": ["A.java", "B.java"],
            "branch": "main",
            "repository": "repo",
            "timestamp": "2026-08-24T10:30:00",
            # #52：diff 口径与可信度（见 output/issue-52-acceptance.md）
            "diff_scope": "",
            "diff_unreliable": False,
            "code_changes": [],
        }

    def test_provenance_fields_are_forwarded(self) -> None:
        """#52：口径与可信度确实被**转发**（不是恒为默认值）。"""
        commit = _commit().model_copy(
            update={
                "diff_scope": "branch-aggregate aaaa..bbbb",
                "diff_unreliable": True,
                "code_changes": [],
            }
        )

        row = to_analysis_commits([commit])[0]

        assert row["diff_scope"] == "branch-aggregate aaaa..bbbb"
        assert row["diff_unreliable"] is True

    def test_missing_time_serializes_to_empty(self) -> None:
        """`time` 为 None 时落空串而不是字符串 "None"（model_copy 绕过校验构造该形态）。"""
        row = to_analysis_commits([_commit().model_copy(update={"time": None})])[0]

        assert row["timestamp"] == ""

    def test_preserves_commit_order(self) -> None:
        rows = to_analysis_commits([_commit("+a"), _commit("+b")])

        assert [r["diff"] for r in rows] == ["+a", "+b"]


class TestHasCodeChanges:
    """业务规则 1 的判定（`is_commit_code` 未填充时降级看 commits）。"""

    def test_no_development_is_false(self) -> None:
        assert CodeAnalysisHandler.has_code_changes(_task(is_commit_code="Y")) is False

    def test_flag_y_with_empty_commits_is_true(self) -> None:
        task = _task(is_commit_code="Y").model_copy(update={"development": DevelopmentInfo()})

        assert CodeAnalysisHandler.has_code_changes(task) is True

    def test_flag_n_with_commits_is_true(self) -> None:
        assert CodeAnalysisHandler.has_code_changes(_task(_commit())) is True

    def test_flag_n_without_commits_is_false(self) -> None:
        assert CodeAnalysisHandler.has_code_changes(_task()) is False

    def test_build_commits_data_empty_without_development(self) -> None:
        assert CodeAnalysisHandler.build_commits_data(_task()) == []


class TestCollectDiffContent:
    def test_only_added_lines_survive(self) -> None:
        task = _task(_commit(diff="@@ -1,2 +1,2 @@\n-old();\n+new();\n ctx"))

        assert CodeAnalysisHandler.collect_diff_content(task) == "new();"

    def test_commit_without_added_lines_is_skipped_not_blank(self) -> None:
        """两份实现曾在此分叉：旧的每个 commit 都留一个元素（多出空行）。"""
        task = _task(
            _commit(diff="@@ -1,2 +1,1 @@\n-gone();"),
            _commit(commit_id="c2", diff="@@ -1,1 +1,2 @@\n+kept();"),
        )

        assert CodeAnalysisHandler.collect_diff_content(task) == "kept();"

    def test_pure_deletion_yields_empty_evidence(self) -> None:
        task = _task(_commit(diff="@@ -1,2 +1,1 @@\n- gone();"))

        assert CodeAnalysisHandler.collect_diff_content(task) == ""


class TestBuildAnalysis:
    def test_missing_analyzer_fails_loud(self) -> None:
        handler = CodeAnalysisHandler()

        with pytest.raises(RuntimeError, match="CodeChangeAnalyzer"):
            handler.build_analysis([], "")

    def test_llm_text_is_both_merged_and_kept_separately(self) -> None:
        """`analysis_text` 是人读摘要，`llm_analysis` 是机器可读字段——只并不可留一份。"""
        analyzer = MagicMock()
        analyzer.analyze_code_changes.return_value = {
            "summary": "s",
            "diff_stats": {"files": 1},
            "detected_patterns": ["p"],
        }
        analyzer.generate_analysis_text.return_value = "摘要"
        handler = CodeAnalysisHandler(code_change_analyzer_factory=lambda: analyzer)

        result = handler.build_analysis([{"commit_id": "c1"}], "LLM结论")

        assert result["summary"] == "s"
        assert result["diff_stats"] == {"files": 1}
        assert result["detected_patterns"] == ["p"]
        assert result["analysis_text"] == "摘要; LLM分析: LLM结论"
        assert result["llm_analysis"] == "LLM结论"

    def test_empty_llm_keeps_analysis_text_untouched(self) -> None:
        analyzer = MagicMock()
        analyzer.analyze_code_changes.return_value = {
            "summary": "",
            "diff_stats": {},
            "detected_patterns": [],
        }
        analyzer.generate_analysis_text.return_value = "摘要"
        handler = CodeAnalysisHandler(code_change_analyzer_factory=lambda: analyzer)

        assert handler.build_analysis([], "")["analysis_text"] == "摘要"


class TestDetectViolations:
    def test_missing_detector_fails_loud(self) -> None:
        handler = CodeAnalysisHandler()

        with pytest.raises(RuntimeError, match="ViolationDetector"):
            handler.detect_violations("+x", _task())

    def test_clean_code_returns_empty(self) -> None:
        detector = _detector(is_violation=False)
        handler = CodeAnalysisHandler(violation_detector_factory=lambda: detector)

        assert handler.detect_violations("int a = 1;", _task()) == []

    def test_fault_info_carries_evidence_and_task_fields(self) -> None:
        detector = _detector(is_violation=False)
        handler = CodeAnalysisHandler(violation_detector_factory=lambda: detector)

        handler.detect_violations("+new();", _task(_commit()))

        fault_info = detector.detect.call_args[0][0]
        assert fault_info["task_id"] == 12345
        assert fault_info["title"] == "空指针"
        assert fault_info["code_snippet"] == "+new();"

    def test_rule_details_align_message_per_rule(self) -> None:
        """多规则命中时 message 必须逐规则对应（旧实现共用 violation_types[0] 会错位）。"""
        detector = _detector(
            rule_details=[
                {"rule_id": "J000080", "description": "禁止 System.out", "evidence": ["a"]},
                {"rule_id": "SEC-J00033", "description": "日志输出敏感信息", "evidence": ["b"]},
            ]
        )
        handler = CodeAnalysisHandler(violation_detector_factory=lambda: detector)

        violations = handler.detect_violations("+x", _task(_commit()))

        assert [(v["rule_id"], v["message"]) for v in violations] == [
            ("J000080", "禁止 System.out"),
            ("SEC-J00033", "日志输出敏感信息"),
        ]
        assert {v["rule_name"] for v in violations} == {"禁止 System.out", "日志输出敏感信息"}
        assert all(v["severity"] == "warning" for v in violations)

    def test_fallback_splits_rule_label(self) -> None:
        detector = _detector(
            violated_rules=["J000066:empty_catch", "magic_number"],
            violation_type="规范违规",
            evidence="catch (Exception e) {}",
        )
        handler = CodeAnalysisHandler(violation_detector_factory=lambda: detector)

        violations = handler.detect_violations("+x", _task(_commit()))

        assert [(v["rule_id"], v["rule_name"]) for v in violations] == [
            ("J000066", "empty_catch"),
            ("", "magic_number"),
        ]
        assert {v["message"] for v in violations} == {"规范违规"}
        assert violations[0]["evidence"] == ["catch (Exception e) {}"]


class TestLlmAnalyzeCodeDiff:
    @pytest.mark.asyncio
    async def test_without_provider_returns_empty(self) -> None:
        handler = CodeAnalysisHandler(llm_provider_factory=lambda: None)

        assert await handler.llm_analyze_code_diff([{"diff": "+x"}]) == ""

    @pytest.mark.asyncio
    async def test_no_diff_returns_empty_without_calling_llm(self) -> None:
        provider = MagicMock(generate=AsyncMock(return_value="不该被调用"))
        handler = CodeAnalysisHandler(llm_provider_factory=lambda: provider)

        assert await handler.llm_analyze_code_diff([{"message": "m", "diff": ""}]) == ""
        assert provider.generate.await_count == 0

    @pytest.mark.asyncio
    async def test_prompt_is_diff_only_and_result_truncated(self) -> None:
        provider = MagicMock(generate=AsyncMock(return_value="结" * 600))
        handler = CodeAnalysisHandler(llm_provider_factory=lambda: provider)

        out = await handler.llm_analyze_code_diff(
            [{"message": "fix", "diff": "+new();", "files_changed": ["A.java"]}]
        )

        assert len(out) == 500
        kwargs = provider.generate.await_args.kwargs
        assert "+new();" in kwargs["user"]
        assert "A.java" in kwargs["user"]
        assert "仅基于代码变更" in kwargs["system"]

    @pytest.mark.asyncio
    async def test_llm_failure_degrades_to_empty(self) -> None:
        provider = MagicMock(generate=AsyncMock(side_effect=RuntimeError("超时")))
        handler = CodeAnalysisHandler(llm_provider_factory=lambda: provider)

        assert await handler.llm_analyze_code_diff([{"diff": "+x"}]) == ""

    @pytest.mark.asyncio
    async def test_provider_is_created_once_and_reused(self) -> None:
        calls: list[int] = []
        provider = MagicMock(generate=AsyncMock(return_value="r"))

        def _factory() -> MagicMock:
            calls.append(1)
            return provider

        handler = CodeAnalysisHandler(llm_provider_factory=_factory)

        await handler.llm_analyze_code_diff([{"diff": "+x"}])
        await handler.llm_analyze_code_diff([{"diff": "+y"}])

        assert len(calls) == 1, "provider 每次调用都新建会泄漏连接（关闭权在 pipeline）"
