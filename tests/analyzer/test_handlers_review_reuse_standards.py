"""ReviewHandler / ReuseHandler / StandardsHandler 的独立单元测试（#13 AC「每个 Handler 有独立单测」）。

刻意不经过 pipeline：复审裁决、重复单识别、规范查询构造各有自己的契约，绑在
pipeline 上测就得连带 ConfigManager 装配与 handler 懒建那一套。
"""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.analyzer.handlers.reuse import ReuseHandler
from src.analyzer.handlers.review import ReviewHandler
from src.analyzer.handlers.standards import StandardsHandler
from src.api.models import TaskInfo

# ---------------------------------------------------------------------------
# 公共夹具
# ---------------------------------------------------------------------------

CONCLUSION: dict[str, Any] = {"cause_type": "设计缺陷", "description": "查询未做分页导致超时"}
VIOLATION: dict[str, Any] = {"rule_id": "J000066", "rule_name": "空捕获", "message": "m"}

MASTER_REC: dict[str, Any] = {
    "urId": 200,
    "root_causes": [dict(CONCLUSION)],
    # reviewed_at 是"已复盘主单"的判定依据（detector.candidate_from_task）：缺它
    # 就不允许作为复用来源
    "conclusion_review": {
        "reviewed_at": "2026-01-05T10:00:00",
        "method": "delphi_multi_expert_consensus",
        "items": [],
    },
    "improvements": [{"root_cause": "设计缺陷", "measure": "补充设计评审"}],
}


def _task_dict(tid: int) -> dict[str, Any]:
    return {
        "task_id": tid,
        "title": "订单导出超时",
        "description": "导出接口超时",
        "create_time": "2026-01-04 15:30:00",
        "development": None,
    }


def _task_info() -> TaskInfo:
    return TaskInfo(
        task_id=1,
        title="订单导出超时",
        description="导出接口超时",
        create_time=datetime(2026, 8, 23),
    )


def _record(
    verdicts: list[str], *, reason: str = "依据充分", opinion_reasons: list[str] | None = None
) -> dict[str, Any]:
    """构造复审记录（items 与候选按 index 对齐，同 apply_* 的契约）。"""
    opinions = (
        [{"reason": r} for r in opinion_reasons]
        if opinion_reasons is not None
        else [{"reason": reason}]
    )
    return {
        "items": [
            {"final_verdict": v, "reason": reason, "opinions": [dict(o) for o in opinions]}
            for v in verdicts
        ]
    }


def _reviewer(record: dict[str, Any]) -> MagicMock:
    return MagicMock(review=AsyncMock(return_value=record))


def _outcome(
    out: tuple[list[dict[str, Any]], dict[str, Any]] | None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """已注入复审器的用例必须有裁决结果（缺结果时以断言失败呈现，而不是 TypeError）。"""
    assert out is not None, "复审器已注入，handler 不该返回 None"
    return out


# ---------------------------------------------------------------------------
# ReviewHandler — 违规域
# ---------------------------------------------------------------------------


class TestReviewHandlerViolations:
    def _handler(self, reviewer: Any) -> ReviewHandler:
        return ReviewHandler(violation_reviewer_factory=lambda: reviewer)

    @pytest.mark.asyncio
    async def test_missing_reviewer_returns_none(self) -> None:
        """无复审器（未启用/无凭据）→ None，由调用方保守保留全部候选。"""
        handler = ReviewHandler(violation_reviewer_factory=lambda: None)
        assert await handler.review_violations({"task_id": 1}, [dict(VIOLATION)]) is None

    @pytest.mark.asyncio
    async def test_false_positive_is_revoked_and_audited(self) -> None:
        handler = self._handler(_reviewer(_record(["false_positive"])))
        kept, review = _outcome(await handler.review_violations({"task_id": 1}, [dict(VIOLATION)]))

        assert kept == []
        assert review["revoked"][0]["rule_id"] == "J000066"
        assert review["revoked"][0]["delphi_verdict"] == "false_positive"

    @pytest.mark.asyncio
    async def test_confirmed_violation_kept_with_expert_reason(self) -> None:
        handler = self._handler(_reviewer(_record(["violation"], reason="确有该问题")))
        kept, review = _outcome(await handler.review_violations({"task_id": 1}, [dict(VIOLATION)]))

        assert kept[0]["delphi_reason"] == "确有该问题"
        assert review["revoked"] == []

    @pytest.mark.asyncio
    async def test_evidence_goes_through_material_entry(self) -> None:
        """证据必须走 `build_violation_fault_info`（rank-5 同源入口），不许自行拼。"""
        handler = self._handler(_reviewer(_record(["violation"])))
        task_data = {"task_id": 1, "description": "d"}

        with patch("src.analyzer.handlers.review.build_violation_fault_info") as build:
            build.return_value = SimpleNamespace()
            await handler.review_violations(task_data, [dict(VIOLATION)])

        assert build.call_args.args == (task_data,)


# ---------------------------------------------------------------------------
# ReviewHandler — 结论域
# ---------------------------------------------------------------------------


class TestReviewHandlerConclusions:
    def _handler(self, reviewer: Any) -> ReviewHandler:
        return ReviewHandler(conclusion_reviewer_factory=lambda: reviewer)

    @pytest.mark.asyncio
    async def test_missing_reviewer_returns_none(self) -> None:
        handler = ReviewHandler(conclusion_reviewer_factory=lambda: None)
        result = await handler.review_conclusions({"task_id": 1}, [dict(CONCLUSION)])
        assert result is None

    @pytest.mark.asyncio
    async def test_full_revocation_marks_pending_rebuild(self) -> None:
        handler = self._handler(_reviewer(_record(["refuted"])))
        kept, review = _outcome(
            await handler.review_conclusions({"task_id": 1}, [dict(CONCLUSION)])
        )

        assert kept == []
        assert review["conclusion_status"] == "pending_rebuild"
        assert len(review["revoked"]) == 1

    @pytest.mark.asyncio
    async def test_partial_revocation_keeps_status_and_flags_deep_impact(self) -> None:
        handler = self._handler(_reviewer(_record(["refuted", "confirmed"])))
        conclusions = [dict(CONCLUSION), {"cause_type": "编码错误", "description": "d2"}]

        kept, review = _outcome(
            await handler.review_conclusions({"task_id": 1}, conclusions, has_deep_conclusions=True)
        )

        assert [c["cause_type"] for c in kept] == ["编码错误"]
        assert "conclusion_status" not in review
        assert "1 条" in review["deep_impact"]

    @pytest.mark.asyncio
    async def test_no_deep_impact_annotation_without_deep_conclusions(self) -> None:
        handler = self._handler(_reviewer(_record(["refuted"])))
        _, review = _outcome(await handler.review_conclusions({"task_id": 1}, [dict(CONCLUSION)]))
        assert "deep_impact" not in review

    @pytest.mark.asyncio
    async def test_all_experts_failed_is_observable(self) -> None:
        """全专家连续失败 → 结论其实没被真实复核，必须标注供人工甄别。"""
        handler = self._handler(
            _reviewer(
                _record(
                    ["confirmed"],
                    opinion_reasons=["reviewer_error: net timeout", "reviewer_error: net 502"],
                )
            )
        )
        _, review = _outcome(await handler.review_conclusions({"task_id": 1}, [dict(CONCLUSION)]))
        assert review["reviewer_error"] is True

    @pytest.mark.asyncio
    async def test_one_real_opinion_disables_the_flag(self) -> None:
        handler = self._handler(
            _reviewer(
                _record(["confirmed"], opinion_reasons=["reviewer_error: net timeout", "依据充分"])
            )
        )
        _, review = _outcome(await handler.review_conclusions({"task_id": 1}, [dict(CONCLUSION)]))
        assert "reviewer_error" not in review

    @pytest.mark.asyncio
    async def test_image_evidence_is_forwarded_to_fault_info(self) -> None:
        """INV-3：结论域锚定面必须含截图 OCR，且与脚本侧同源。"""
        handler = self._handler(_reviewer(_record(["confirmed"])))
        with patch("src.analyzer.handlers.review.build_conclusion_fault_info") as build:
            build.return_value = SimpleNamespace()
            await handler.review_conclusions(
                {"task_id": 1}, [dict(CONCLUSION)], image_evidence="截图里的报错"
            )

        assert build.call_args.args == ({"task_id": 1}, "截图里的报错")


# ---------------------------------------------------------------------------
# ReuseHandler
# ---------------------------------------------------------------------------


def _issue_map(**mapping: str) -> Any:
    def provider(tid: int) -> str | None:
        return mapping.get(str(tid))

    return provider


class TestReuseHandlerCacheAccess:
    def test_absent_cache_yields_empty_list(self) -> None:
        assert ReuseHandler(cache_manager_factory=lambda: None)._cache_tasks() == []

    def test_cache_read_failure_degrades_to_empty_list(self) -> None:
        cache = MagicMock(get_all_tasks=MagicMock(side_effect=RuntimeError("db locked")))
        assert ReuseHandler(cache_manager_factory=lambda: cache)._cache_tasks() == []

    def test_factory_is_resolved_on_every_call(self) -> None:
        """调用方随时替换 `_cache_manager`（测试与 CLI 都这么干），工厂不能被记。"""
        holder: dict[str, Any] = {"cache": None}
        handler = ReuseHandler(cache_manager_factory=lambda: holder["cache"])
        assert handler._cache_tasks() == []

        holder["cache"] = MagicMock(get_all_tasks=MagicMock(return_value=[{"task_id": 7}]))
        assert handler._cache_tasks() == [{"task_id": 7}]


class TestReuseHandlerDecision:
    def _handler(self, tasks: list[dict[str, Any]]) -> ReuseHandler:
        cache = MagicMock(get_all_tasks=MagicMock(return_value=tasks))
        return ReuseHandler(cache_manager_factory=lambda: cache)

    @pytest.mark.asyncio
    async def test_disabled_providers_never_reuse(self) -> None:
        handler = self._handler([_task_dict(200)])
        assert await handler.try_reuse(_task_dict(100)) is None

    @pytest.mark.asyncio
    async def test_issue_no_hit_returns_reused_conclusion(self) -> None:
        handler = self._handler([_task_dict(200)])
        reused = await handler.try_reuse(
            _task_dict(100),
            conclusion_provider=lambda tid: MASTER_REC if tid == 200 else None,
            issue_no_provider=_issue_map(**{"100": "IS22976", "200": "IS22976"}),
        )

        assert reused is not None
        assert reused["root_causes"] == MASTER_REC["root_causes"]
        assert reused["improvements"] == MASTER_REC["improvements"]
        assert reused["conclusion_review"]["reused_from"]["source"] == "issue_no"

    @pytest.mark.asyncio
    async def test_master_without_conclusion_is_not_reused(self) -> None:
        """主单结论缺失（缓存清理过）：宁可重盘不空转。"""
        handler = self._handler([_task_dict(200)])
        reused = await handler.try_reuse(
            _task_dict(100),
            conclusion_provider=lambda tid: (
                {"urId": 200, "root_causes": []} if tid == 200 else None
            ),
            issue_no_provider=_issue_map(**{"100": "IS22976", "200": "IS22976"}),
        )
        assert reused is None

    @pytest.mark.asyncio
    async def test_provider_exception_degrades_to_no_reuse(self) -> None:
        def boom(_tid: int) -> dict[str, Any] | None:
            raise RuntimeError("progress 读取失败")

        handler = self._handler([_task_dict(200)])
        assert (
            await handler.try_reuse(
                _task_dict(100),
                conclusion_provider=boom,
                issue_no_provider=_issue_map(**{"100": "IS22976", "200": "IS22976"}),
            )
            is None
        )


# ---------------------------------------------------------------------------
# StandardsHandler
# ---------------------------------------------------------------------------


def _match_result(*matches: Any, match_mode: str = "llm_rerank") -> SimpleNamespace:
    return SimpleNamespace(
        matches=list(matches), violated=[m for m in matches if m.violated], match_mode=match_mode
    )


class TestStandardsQuery:
    def test_query_is_driven_by_conclusions(self) -> None:
        query = StandardsHandler.build_query(
            _task_info(),
            labels=[{"name": "性能", "description": "超时"}],
            root_causes=[dict(CONCLUSION)],
            code_change_analysis={"analysis_text": "新增了分页处理"},
        )

        assert "订单导出超时" in query
        assert "性能 超时" in query
        assert "设计缺陷 查询未做分页导致超时" in query
        assert "新增了分页处理" in query

    def test_description_backfills_when_conclusions_thin(self) -> None:
        """结论太少时补原始描述，否则召回会漂。"""
        query = StandardsHandler.build_query(_task_info(), root_causes=[{"cause_type": "短"}])
        assert "导出接口超时" in query

    def test_long_analysis_text_is_truncated(self) -> None:
        query = StandardsHandler.build_query(
            _task_info(), code_change_analysis={"analysis_text": "x" * 3000}
        )
        assert query.count("x") == 1000

    def test_empty_task_yields_empty_query(self) -> None:
        task = TaskInfo(task_id=1, title="", description="", create_time=datetime(2026, 8, 23))
        assert StandardsHandler.build_query(task) == ""


class TestStandardsMatch:
    @pytest.mark.asyncio
    async def test_empty_query_does_not_build_matcher(self) -> None:
        """无查询文本时不得去装配 matcher（它会拉 embedding 与 LLM 依赖）。"""

        def _forbidden() -> Any:  # pragma: no cover - 被调用即失败
            raise AssertionError("matcher 不该被创建")

        task = TaskInfo(task_id=1, title="", description="", create_time=datetime(2026, 8, 23))
        handler = StandardsHandler(matcher_factory=_forbidden)
        # #64：空查询也是一种**成因**，必须报出来（`empty`），不能只回一个空列表
        assert await handler.match(task) == ([], "empty")

    @pytest.mark.asyncio
    async def test_matches_are_serialised_for_result(self) -> None:
        m1 = SimpleNamespace(
            rule_id="J000025", violated=True, to_dict=MagicMock(return_value={"rule_id": "J000025"})
        )
        matcher = MagicMock(match=AsyncMock(return_value=_match_result(m1)))
        handler = StandardsHandler(matcher_factory=lambda: matcher)

        matches, mode = await handler.match(_task_info(), root_causes=[dict(CONCLUSION)])

        assert matches == [{"rule_id": "J000025"}]
        assert mode == "llm_rerank"
        assert matcher.match.await_args.args[0].startswith("订单导出超时")

    @pytest.mark.asyncio
    async def test_no_match_returns_empty_list(self) -> None:
        matcher = MagicMock(match=AsyncMock(return_value=_match_result()))
        handler = StandardsHandler(matcher_factory=lambda: matcher)
        assert await handler.match(_task_info(), root_causes=[dict(CONCLUSION)]) == (
            [],
            "llm_rerank",
        )

    @pytest.mark.asyncio
    async def test_degraded_mode_survives_even_with_no_matches(self) -> None:
        """#64 的核心：条款为空时**成因仍必须带出去**，否则渲染层无从解释这一节为何空。"""
        matcher = MagicMock(
            match=AsyncMock(return_value=_match_result(match_mode="keyword_degraded_no_match"))
        )
        handler = StandardsHandler(matcher_factory=lambda: matcher)

        matches, mode = await handler.match(_task_info(), root_causes=[dict(CONCLUSION)])

        assert matches == []
        assert mode == "keyword_degraded_no_match"

    @pytest.mark.asyncio
    async def test_missing_mode_on_matcher_is_unknown_not_llm_rerank(self) -> None:
        """桩/旧 matcher 不带 `match_mode` 时读成空串（未知态），不许默认成"已精排"。"""
        matcher = MagicMock(match=AsyncMock(return_value=SimpleNamespace(matches=[], violated=[])))
        handler = StandardsHandler(matcher_factory=lambda: matcher)

        assert await handler.match(_task_info(), root_causes=[dict(CONCLUSION)]) == ([], "")
