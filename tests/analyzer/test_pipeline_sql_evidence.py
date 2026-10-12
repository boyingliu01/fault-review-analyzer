"""sql_evidence 阶段三态与编排断言（#51，设计 R-3 / R-4 / R-5 第 10 项）。

锁四件事：
1. **success**：api 返回脚本 ⇒ 阶段 success + `sql_change_summary` 非 None +
   `probe_chain[0].outcome == hit` + 落库载荷（`analysis_payload`）含 dict 版 summary；
2. **no_material**：三级全空（无异常）⇒ 阶段 no_material，probe_chain 留痕
   empty / skipped；
3. **degraded**：`get_task_sql` 抛 `APIConnectionError` ⇒ degraded（**不是 failed**，
   R-3：取数异常在 step 内消化后借 aux 边界的 degradations 增量分支落 degraded）+
   degradations 有 `sql_evidence.*` 条目 + probe_chain 有 error 条目；
4. **编排键序（R-4）**：stage_status 键序中 `sql_evidence` 在 `code_change` 之后、
   `analysis` 之前（dict 保序断言）；脱敏边界（R-6）：payload 键集合不含
   `sql_scripts`。

mock 形态与 tests/analyzer/test_pipeline_stage_status.py 同构：patch 掉
_fetch_task_data / _prepare_task_data / _generate_result_report，API 客户端经
`_get_api_client` 打桩（AsyncMock 承接 get_task_sql / get_main_trunk_tasks）。
"""

from __future__ import annotations

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.analyzer.pipeline import (
    STAGE_ANALYSIS,
    STAGE_CODE_CHANGE,
    STAGE_FAILED,
    STAGE_FETCH,
    STAGE_PREPROCESS,
    STAGE_SQL_EVIDENCE,
    AnalysisPipeline,
    PipelineConfig,
    analysis_payload,
)
from src.api.exceptions import APIConnectionError
from src.api.models import SqlScript, TaskInfo
from src.config.manager import ConfigManager


def _task_info(introduce_task_no: str | None = None) -> TaskInfo:
    return TaskInfo(
        task_id=12345,
        title="测试故障单",
        description="系统发生故障的描述",
        status="resolved",
        priority="high",
        create_time=datetime(2024, 1, 15, 10, 30, 0),
        resolve_time=datetime(2024, 1, 16, 14, 45, 0),
        introduce_task_no=introduce_task_no,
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


def _sql_scripts() -> list[SqlScript]:
    return [
        SqlScript(
            sql_content="ALTER TABLE t_order ADD COLUMN status VARCHAR(32) NOT NULL;",
            db_type="MySQL",
        ),
        SqlScript(sql_content="CREATE INDEX idx_status ON t_order (status);", db_type="MySQL"),
    ]


def _mock_api_client(scripts: list[SqlScript], trunk: list[dict] | None = None) -> MagicMock:
    client = MagicMock()
    client.get_task_sql = AsyncMock(return_value=scripts)
    client.get_main_trunk_tasks = AsyncMock(return_value=trunk or [])
    return client


def _stage_patches(mock_fetch: MagicMock, mock_prepare: MagicMock) -> None:
    mock_fetch.return_value = _task_info()
    mock_prepare.return_value = MagicMock()


class TestSqlEvidenceStageThreeStates:
    """AC-3 三态：success / no_material / degraded。"""

    @pytest.mark.asyncio
    @patch("src.analyzer.pipeline.AnalysisPipeline._generate_result_report")
    @patch("src.analyzer.pipeline.AnalysisPipeline._prepare_task_data")
    @patch("src.analyzer.pipeline.AnalysisPipeline._fetch_task_data")
    # @test REQ-51-2 数据库模型变更证据（#51）
    # @covers AC-51-2-1, AC-51-3-1
    async def test_hit_maps_success_and_payload_carries_summary(
        self, mock_fetch, mock_prepare, mock_report
    ):
        """①api 返回 2 条脚本 ⇒ success + summary 非 None + probe_chain[0]=hit
        + 落库载荷含 dict 形态 sql_change_summary。"""
        _stage_patches(mock_fetch, mock_prepare)
        pipeline = AnalysisPipeline(_config_manager(), _pipeline_config())

        with patch.object(
            pipeline, "_get_api_client", return_value=_mock_api_client(_sql_scripts())
        ):
            # introduce_task_no 可解析 ⇒ 三级链无 skipped 前置，probe_chain[0] 即 fault 级
            mock_fetch.return_value = _task_info(introduce_task_no="88888")
            result = await pipeline.run_single(12345, sql_task_no="67890")

        assert result.error == ""
        assert result.stage_status[STAGE_SQL_EVIDENCE] == "success"
        assert result.sql_change_summary is not None
        assert result.sql_probe_chain[0].outcome == "hit"
        assert result.sql_probe_chain[0].level == "fault"
        assert result.sql_probe_chain[0].request == "67890"

        payload = analysis_payload(result)
        assert isinstance(payload["sql_change_summary"], dict)
        assert payload["sql_change_summary"]["statement_count"] >= 1
        assert isinstance(payload["sql_probe_chain"], list)
        assert all(isinstance(item, dict) for item in payload["sql_probe_chain"])

    @pytest.mark.asyncio
    @patch("src.analyzer.pipeline.AnalysisPipeline._generate_result_report")
    @patch("src.analyzer.pipeline.AnalysisPipeline._prepare_task_data")
    @patch("src.analyzer.pipeline.AnalysisPipeline._fetch_task_data")
    async def test_all_levels_empty_maps_no_material(self, mock_fetch, mock_prepare, mock_report):
        """②三级全空（无异常）⇒ no_material + probe_chain 记录 empty/skipped。"""
        _stage_patches(mock_fetch, mock_prepare)
        pipeline = AnalysisPipeline(_config_manager(), _pipeline_config())

        with patch.object(pipeline, "_get_api_client", return_value=_mock_api_client([])):
            result = await pipeline.run_single(12345)

        assert result.error == ""
        assert result.stage_status[STAGE_SQL_EVIDENCE] == "no_material"
        assert result.sql_change_summary is None
        assert result.sql_scripts == []
        outcomes = {attempt.level: attempt.outcome for attempt in result.sql_probe_chain}
        assert outcomes["fault"] == "empty"
        assert outcomes["introduce"] == "skipped"
        assert outcomes["relationship"] == "empty"

    @pytest.mark.asyncio
    @patch("src.analyzer.pipeline.AnalysisPipeline._generate_result_report")
    @patch("src.analyzer.pipeline.AnalysisPipeline._prepare_task_data")
    @patch("src.analyzer.pipeline.AnalysisPipeline._fetch_task_data")
    async def test_connection_error_maps_degraded_not_failed(
        self, mock_fetch, mock_prepare, mock_report
    ):
        """③get_task_sql 抛 APIConnectionError ⇒ degraded（R-3：不落 failed）+
        degradations 有 sql_evidence.* 条目 + probe_chain 有 error 条目。"""
        _stage_patches(mock_fetch, mock_prepare)
        pipeline = AnalysisPipeline(_config_manager(), _pipeline_config())
        failing_client = _mock_api_client([])
        failing_client.get_task_sql = AsyncMock(
            side_effect=APIConnectionError("Cannot reach API server")
        )

        with patch.object(pipeline, "_get_api_client", return_value=failing_client):
            result = await pipeline.run_single(12345)

        assert result.error == "", "取数异常在 step 内消化，不得触发顶层兜底"
        assert result.stage_status[STAGE_SQL_EVIDENCE] == "degraded"
        assert result.stage_status[STAGE_SQL_EVIDENCE] != STAGE_FAILED
        sql_degradations = [
            note for note in result.degradations if note.step.startswith("sql_evidence.")
        ]
        assert sql_degradations, "降级登记必须点名 sql_evidence.<level>"
        assert any(attempt.outcome == "error" for attempt in result.sql_probe_chain)


class TestSqlEvidenceOrchestrationAndRedaction:
    """R-4 编排键序 + R-6 脱敏边界。"""

    @pytest.mark.asyncio
    @patch("src.analyzer.pipeline.AnalysisPipeline._generate_result_report")
    @patch("src.analyzer.pipeline.AnalysisPipeline._prepare_task_data")
    @patch("src.analyzer.pipeline.AnalysisPipeline._fetch_task_data")
    async def test_stage_status_key_order_sql_evidence_between_code_change_and_analysis(
        self, mock_fetch, mock_prepare, mock_report
    ):
        """成功路径 stage_status 键序：code_change → sql_evidence → analysis（dict 保序）。"""
        _stage_patches(mock_fetch, mock_prepare)
        pipeline = AnalysisPipeline(_config_manager(), _pipeline_config())

        with patch.object(
            pipeline, "_get_api_client", return_value=_mock_api_client(_sql_scripts())
        ):
            result = await pipeline.run_single(12345)

        keys = list(result.stage_status)
        assert STAGE_FETCH in keys and STAGE_PREPROCESS in keys
        assert (
            keys.index(STAGE_CODE_CHANGE)
            < keys.index(STAGE_SQL_EVIDENCE)
            < keys.index(STAGE_ANALYSIS)
        )

    @pytest.mark.asyncio
    @patch("src.analyzer.pipeline.AnalysisPipeline._generate_result_report")
    @patch("src.analyzer.pipeline.AnalysisPipeline._prepare_task_data")
    @patch("src.analyzer.pipeline.AnalysisPipeline._fetch_task_data")
    async def test_payload_never_carries_raw_sql_scripts(
        self, mock_fetch, mock_prepare, mock_report
    ):
        """R-6 脱敏边界锁：原始 sql_scripts 只在内存态 PipelineResult，不进落库载荷。"""
        _stage_patches(mock_fetch, mock_prepare)
        pipeline = AnalysisPipeline(_config_manager(), _pipeline_config())

        with patch.object(
            pipeline, "_get_api_client", return_value=_mock_api_client(_sql_scripts())
        ):
            result = await pipeline.run_single(12345)

        assert result.sql_scripts, "前置：本次确实取到了脚本（内存态）"
        payload = analysis_payload(result)
        assert "sql_scripts" not in payload, "原始脚本内容不得进外发载荷"
        assert "sql_content" not in str(payload), "脚本原文不得经任何嵌套结构泄漏"


class TestProbeChainIntegrity:
    """走查确认轮回归：probe_chain 三级各一条、顺序恒定、无重复留痕。"""

    @pytest.mark.asyncio
    @patch("src.analyzer.pipeline.AnalysisPipeline._generate_result_report")
    @patch("src.analyzer.pipeline.AnalysisPipeline._prepare_task_data")
    @patch("src.analyzer.pipeline.AnalysisPipeline._fetch_task_data")
    # @test REQ-51-2 数据库模型变更证据（#51）
    # @covers AC-51-3-1
    async def test_relationship_hit_no_duplicate_levels(
        self, mock_fetch, mock_prepare, mock_report
    ):
        """fault empty + 无引入单 + 第③级命中 ⇒ [fault, introduce, relationship]
        各恰好一条（skipped 补痕与探查留痕不得重复）。"""
        _stage_patches(mock_fetch, mock_prepare)
        pipeline = AnalysisPipeline(_config_manager(), _pipeline_config())
        trunk = [{"taskNo": "12345", "relatedTaskList": [{"apiTask": {"taskNo": "67890"}}]}]
        script = SqlScript(sql_content="ALTER TABLE t_order ADD COLUMN c INT;", db_type="MySQL")
        client = _mock_api_client([], trunk=trunk)
        client.get_task_sql = AsyncMock(side_effect=[[], [script]])  # fault 空，relationship 命中
        with patch.object(pipeline, "_get_api_client", return_value=client):
            result = await pipeline.run_single(12345)

        assert result.stage_status[STAGE_SQL_EVIDENCE] == "success"
        levels = [a.level for a in result.sql_probe_chain]
        assert levels == ["fault", "introduce", "relationship"]
        assert [a.outcome for a in result.sql_probe_chain] == ["empty", "skipped", "hit"]
        assert result.sql_change_summary is not None
