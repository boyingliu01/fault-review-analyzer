"""stage_status 六阶段执行状态元信息的语义测试（#26 REQ-3）。

锁三件事：
1. **辅助阶段异常局部捕获**（技术评审 R2 major 的验收断言）：rules/code_change/
   standards_match 及 delphi_review 两域抛异常 ⇒ 只记 failed，不得冒泡至 run_single
   顶层兜底（否则 result.error 非空、产物不落盘）——"辅助阶段抛异常仍照出产物"。
2. **取值映射**：成功路径 success；边界内新增 degradations ⇒ degraded；
   无素材（无代码变更/开关关闭/无复审候选）⇒ no_material；必需阶段（fetch）失败
   走既有 error 路径并记 failed。
3. **delphi_review 聚合规则**：任一 failed → failed；均 no_material → no_material；
   任一 degraded → degraded；否则 success。
"""

from __future__ import annotations

from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest

from src.analyzer.introduce_diff import (
    INTRODUCE_STATUS_DEGRADED,
    INTRODUCE_STATUS_NO_MATERIAL,
    INTRODUCE_STATUS_SUCCESS,
    IntroduceDiffOutcome,
)
from src.analyzer.pipeline import (
    STAGE_ANALYSIS,
    STAGE_CODE_CHANGE,
    STAGE_DELPHI_REVIEW,
    STAGE_FETCH,
    STAGE_INTRODUCE_DIFF,
    STAGE_PREPROCESS,
    STAGE_RULES,
    STAGE_STANDARDS_MATCH,
    AnalysisPipeline,
    PipelineConfig,
    PipelineResult,
    aggregate_stage_status,
)
from src.api.models import TaskInfo
from src.config.manager import ConfigManager
from src.core.models import DegradationNote


def _task_info() -> TaskInfo:
    return TaskInfo(
        task_id=12345,
        title="测试故障单",
        description="系统发生故障的描述",
        status="resolved",
        priority="high",
        create_time=datetime(2024, 1, 15, 10, 30, 0),
        resolve_time=datetime(2024, 1, 16, 14, 45, 0),
    )


def _config_manager() -> ConfigManager:
    return ConfigManager(
        config={
            "api": {
                "base_url": "https://api.example.com",
                "timeout": 30,
                "retry": 3,
                "api_key": "test-api-key",
                "api_path_prefix": "/api/v1",
            },
            "llm": {
                "provider": "openai",
                "model": "gpt-4",
                "api_key": "test-llm-key",
                "temperature": 0.7,
                "max_tokens": 4096,
            },
            "embedding": {
                "provider": "openai",
                "model": "text-embedding-3-small",
                "api_key": "test-embedding-key",
                "batch_size": 100,
            },
            "cache": {
                "enabled": False,
                "ttl": 86400,
                "storage": "sqlite",
                "db_path": "unused.db",
            },
            "output": {"format": "markdown", "directory": "unused-output"},
        }
    )


def _pipeline_config(**overrides: bool) -> PipelineConfig:
    flags = {
        "use_cache": False,
        "use_llm": False,
        "check_rules": False,
        "match_standards": False,
        "generate_report": False,
    }
    flags.update(overrides)
    return PipelineConfig(**flags)  # type: ignore[arg-type]


class TestAggregateStageStatus:
    """delphi_review 聚合规则（设计定稿，独立单测）。"""

    def test_any_failed_wins(self) -> None:
        assert aggregate_stage_status(["success", "failed", "degraded"]) == "failed"

    def test_all_no_material(self) -> None:
        assert aggregate_stage_status(["no_material", "no_material"]) == "no_material"

    def test_any_degraded_over_success(self) -> None:
        assert aggregate_stage_status(["success", "degraded"]) == "degraded"

    def test_all_success(self) -> None:
        assert aggregate_stage_status(["success", "success"]) == "success"


class TestRunSingleStageStatus:
    """run_single 边界采集语义。"""

    @staticmethod
    def _stage_only_kwargs() -> dict[str, str]:
        return {"stage_status": None}  # 占位：真实断言直接读 result.stage_status

    @pytest.mark.asyncio
    @patch("src.analyzer.pipeline.AnalysisPipeline._generate_result_report")
    @patch("src.analyzer.pipeline.AnalysisPipeline._prepare_task_data")
    @patch("src.analyzer.pipeline.AnalysisPipeline._fetch_task_data")
    async def test_happy_path_maps_success_and_no_material(
        self, mock_fetch, mock_prepare, mock_report
    ):
        """无素材路径：fetch/preprocess/analysis=success；code_change/rules/
        standards_match=开关关或无素材⇒no_material；无候选⇒delphi_review=no_material。"""
        mock_fetch.return_value = _task_info()
        mock_prepare.return_value = MagicMock()
        # use_llm=False ⇒ _analyze_with_llm 直接返回（不抛）⇒ analysis success
        pipeline = AnalysisPipeline(_config_manager(), _pipeline_config())
        result = await pipeline.run_single(12345)

        assert result.error == ""
        assert result.stage_status[STAGE_FETCH] == "success"
        assert result.stage_status[STAGE_PREPROCESS] == "success"
        assert result.stage_status[STAGE_ANALYSIS] == "success"
        assert result.stage_status[STAGE_CODE_CHANGE] == "no_material"
        assert result.stage_status[STAGE_RULES] == "no_material"
        assert result.stage_status[STAGE_STANDARDS_MATCH] == "no_material"
        assert result.stage_status[STAGE_DELPHI_REVIEW] == "no_material"

    @pytest.mark.asyncio
    @patch("src.analyzer.pipeline.AnalysisPipeline._generate_result_report")
    @patch("src.analyzer.pipeline.AnalysisPipeline._prepare_task_data")
    @patch("src.analyzer.pipeline.AnalysisPipeline._fetch_task_data")
    async def test_aux_stage_failure_is_swallowed_locally(
        self, mock_fetch, mock_prepare, mock_report
    ):
        """辅助阶段（code_change）抛异常 ⇒ 只记 failed，不冒泡至顶层兜底。"""
        mock_fetch.return_value = _task_info()
        mock_prepare.return_value = MagicMock()
        pipeline = AnalysisPipeline(_config_manager(), _pipeline_config())

        with patch.object(
            pipeline,
            "_analyze_code_changes",
            side_effect=RuntimeError("aux boom"),
        ):
            result = await pipeline.run_single(12345)

        assert result.error == "", "辅助阶段异常不得置 result.error（顶层兜底未触发）"
        assert result.stage_status[STAGE_CODE_CHANGE] == "failed"
        assert result.stage_status[STAGE_ANALYSIS] == "success", "后续必需阶段照常执行"
        mock_report.assert_called_once(), "产物渲染照常发生（exit 0 语义）"

    @pytest.mark.asyncio
    @patch("src.analyzer.pipeline.AnalysisPipeline._generate_result_report")
    @patch("src.analyzer.pipeline.AnalysisPipeline._prepare_task_data")
    @patch("src.analyzer.pipeline.AnalysisPipeline._fetch_task_data")
    async def test_delphi_substage_failure_aggregates_failed(
        self, mock_fetch, mock_prepare, mock_report
    ):
        """结论域复审抛异常 ⇒ delphi_review 聚合为 failed，但仍不冒泡、产物照出。"""
        mock_fetch.return_value = _task_info()
        mock_prepare.return_value = MagicMock()
        pipeline = AnalysisPipeline(_config_manager(), _pipeline_config())

        with patch.object(
            pipeline,
            "_review_conclusions_with_delphi",
            side_effect=RuntimeError("review boom"),
        ):
            result = await pipeline.run_single(12345)

        assert result.error == ""
        assert result.stage_status[STAGE_DELPHI_REVIEW] == "failed"
        mock_report.assert_called_once()

    @pytest.mark.asyncio
    @patch("src.analyzer.pipeline.AnalysisPipeline._generate_result_report")
    @patch("src.analyzer.pipeline.AnalysisPipeline._prepare_task_data")
    @patch("src.analyzer.pipeline.AnalysisPipeline._fetch_task_data")
    async def test_degradation_during_stage_maps_degraded(
        self, mock_fetch, mock_prepare, mock_report
    ):
        """阶段边界内新增 degradations ⇒ degraded（与降级登记通道一致）。"""

        def _prepare_with_degradation(task_data, result):
            result.degradations.append(
                DegradationNote(step="preprocess.image_evidence", reason="读图失败")
            )
            return MagicMock()

        mock_fetch.return_value = _task_info()
        mock_prepare.side_effect = _prepare_with_degradation
        pipeline = AnalysisPipeline(_config_manager(), _pipeline_config())
        result = await pipeline.run_single(12345)

        assert result.stage_status[STAGE_PREPROCESS] == "degraded"
        assert result.stage_status[STAGE_FETCH] == "success"

    @pytest.mark.asyncio
    @patch("src.analyzer.pipeline.AnalysisPipeline._fetch_task_data")
    async def test_fetch_not_found_marks_failed(self, mock_fetch):
        """单号不存在 ⇒ fetch=failed + 既有 error 路径（不落盘产物）。"""
        mock_fetch.return_value = None
        pipeline = AnalysisPipeline(_config_manager(), _pipeline_config())
        result = await pipeline.run_single(99999)

        assert "not found" in result.error
        assert result.stage_status[STAGE_FETCH] == "failed"

    @pytest.mark.asyncio
    @patch("src.analyzer.pipeline.AnalysisPipeline._generate_result_report")
    @patch("src.analyzer.pipeline.AnalysisPipeline._prepare_task_data")
    @patch("src.analyzer.pipeline.AnalysisPipeline._fetch_task_data")
    async def test_enabled_stages_run_and_report_success(
        self, mock_fetch, mock_prepare, mock_report
    ):
        """开关打开的阶段真实执行（mock 边界方法）⇒ success 而非 no_material。"""
        mock_fetch.return_value = _task_info()
        mock_prepare.return_value = MagicMock()
        pipeline = AnalysisPipeline(
            _config_manager(), _pipeline_config(check_rules=True, match_standards=True)
        )
        with (
            patch.object(pipeline, "_apply_rule_checks"),
            patch.object(pipeline, "_match_standards"),
        ):
            result = await pipeline.run_single(12345)

        assert result.stage_status[STAGE_RULES] == "success"
        assert result.stage_status[STAGE_STANDARDS_MATCH] == "success"


class TestIntroduceDiffEvidenceTrace:
    """引入侧代码变更取数必须留痕（issue #91，实测单 12069971）。"""

    @staticmethod
    def _pipeline() -> AnalysisPipeline:
        return AnalysisPipeline(_config_manager(), _pipeline_config(use_llm=True))

    @pytest.mark.asyncio
    async def test_degraded_outcome_registers_degradation_and_status(self) -> None:
        pipeline = self._pipeline()
        outcome = IntroduceDiffOutcome(
            status=INTRODUCE_STATUS_DEGRADED,
            reason="未解析到引入单号（平台未回显 introduce_task_no）",
        )
        result = PipelineResult(task_id=12345)
        with (
            patch.object(pipeline, "_fetch_introduce_task_diff", return_value=outcome),
            patch.object(pipeline, "_run_labeling"),
            patch.object(pipeline, "_try_reuse_related_conclusion", return_value=True),
        ):
            await pipeline._analyze_with_llm(
                _task_info(),
                MagicMock(segments=[]),
                result,  # type: ignore[arg-type]
            )

        assert result.stage_status[STAGE_INTRODUCE_DIFF] == "degraded"
        notes = [d for d in result.degradations if d.step == "analysis.introduce_diff"]
        assert len(notes) == 1
        assert "未解析到引入单号" in notes[0].reason
        assert "引入侧代码证据缺失" in notes[0].impact

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "outcome,expected",
        [
            (IntroduceDiffOutcome(status=INTRODUCE_STATUS_SUCCESS, text="diff"), "success"),
            (IntroduceDiffOutcome(status=INTRODUCE_STATUS_NO_MATERIAL), "no_material"),
        ],
    )
    async def test_available_or_absent_evidence_has_no_degradation(
        self, outcome: IntroduceDiffOutcome, expected: str
    ) -> None:
        pipeline = self._pipeline()
        result = PipelineResult(task_id=12345)
        with (
            patch.object(pipeline, "_fetch_introduce_task_diff", return_value=outcome),
            patch.object(pipeline, "_run_labeling"),
            patch.object(pipeline, "_try_reuse_related_conclusion", return_value=True),
        ):
            await pipeline._analyze_with_llm(
                _task_info(),
                MagicMock(segments=[]),
                result,  # type: ignore[arg-type]
            )

        assert result.stage_status[STAGE_INTRODUCE_DIFF] == expected
        assert not [d for d in result.degradations if d.step == "analysis.introduce_diff"]
