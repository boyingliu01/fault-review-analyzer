"""Tests for the refactored AnalysisPipeline class."""

import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, cast
from unittest.mock import MagicMock, patch

import pytest
from loguru import logger

from src.analyzer.pipeline import AnalysisPipeline, PipelineConfig, PipelineResult
from src.api.models import TaskInfo
from src.config.manager import ConfigManager
from src.utils.logger import current_correlation_id, use_correlation_id


class TestAnalysisPipelineRefactored:
    """Tests for the refactored AnalysisPipeline methods."""

    @pytest.fixture
    def temp_dir(self):
        """Create temporary directory for tests."""
        with tempfile.TemporaryDirectory() as tmpdir:
            yield Path(tmpdir)

    @pytest.fixture
    def config_manager(self, temp_dir):
        """Create a ConfigManager with test configuration."""
        config_data = {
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
            "clustering": {
                "algorithm": "hdbscan",
                "min_cluster_size": 5,
                "min_samples": 3,
                "metric": "cosine",
            },
            "cache": {
                "enabled": True,
                "ttl": 86400,
                "storage": "sqlite",
                "db_path": str(temp_dir / "cache.db"),
            },
            "output": {"format": "markdown", "directory": str(temp_dir / "output")},
        }
        return ConfigManager(config=config_data)

    @pytest.fixture
    def pipeline_config(self):
        """Create PipelineConfig for testing."""
        return PipelineConfig(
            use_cache=True,
            use_llm=False,
            generate_labels=True,
            analyze_root_cause=True,
            check_rules=False,
            generate_report=False,
        )

    @pytest.fixture
    def sample_task_info(self):
        """Create sample TaskInfo for testing."""
        return TaskInfo(
            task_id=12345,
            title="测试故障单",
            description="系统发生故障的描述",
            status="resolved",
            priority="high",
            create_time=datetime(2024, 1, 15, 10, 30, 0),
            resolve_time=datetime(2024, 1, 16, 14, 45, 0),
        )

    @pytest.fixture
    def sample_processed_task(self):
        """Create sample processed task data (using mock)."""
        mock_processed = MagicMock()
        mock_processed.task_id = 12345
        mock_processed.combined_text = "测试故障单 系统发生故障的描述"
        mock_processed.segments = [
            MagicMock(type="标题", content="测试故障单", metadata={}),
            MagicMock(type="描述", content="系统发生故障的描述", metadata={}),
        ]
        mock_processed.metadata = {
            "title": "测试故障单",
        }
        return mock_processed

    @pytest.fixture
    def sample_labels(self):
        """Create sample labels for testing."""
        return [
            {
                "name": "系统稳定性",
                "category": "性能",
                "confidence": 0.85,
                "description": "系统稳定性问题",
            },
            {"name": "用户交互", "category": "交互", "confidence": 0.75},
        ]

    @pytest.fixture
    def sample_root_causes(self):
        """Create sample root causes for testing."""
        return [
            {
                "cause_type": "代码缺陷",
                "description": "处理请求时未检查空值",
                "evidence": ["代码第100行未进行空值判断"],
                "confidence": 0.9,
            }
        ]

    @pytest.mark.asyncio
    @patch("src.analyzer.pipeline.AnalysisPipeline._fetch_task")
    async def test_fetch_task_data(
        self, mock_fetch_task, config_manager, pipeline_config, sample_task_info
    ):
        """Test _fetch_task_data method delegating to _fetch_task."""
        mock_fetch_task.return_value = sample_task_info

        pipeline = AnalysisPipeline(config_manager, pipeline_config)
        result = await pipeline._fetch_task_data(12345)

        assert result == sample_task_info
        mock_fetch_task.assert_called_once_with(12345)

    @pytest.mark.asyncio
    async def test_prepare_task_data(self, config_manager, pipeline_config, sample_task_info):
        """Test _prepare_task_data method."""
        pipeline = AnalysisPipeline(config_manager, pipeline_config)
        result = PipelineResult(task_id=12345)

        # Mock the preprocessor
        mock_preprocessed = MagicMock()
        mock_preprocessed.task_id = 12345
        mock_preprocessed.combined_text = "测试故障单 系统发生故障的描述"
        mock_preprocessed.segments = []
        mock_preprocessed.metadata = {"title": "测试故障单"}

        with patch.object(pipeline._preprocessor, "process", return_value=mock_preprocessed):
            preprocessed = await pipeline._prepare_task_data(sample_task_info, result)

            assert result.task_data == sample_task_info.model_dump()
            assert result.preprocessed is not None
            assert result.preprocessed["task_id"] == 12345
            assert "combined_text" in result.preprocessed
            assert "segments" in result.preprocessed
            assert preprocessed == mock_preprocessed

    @pytest.mark.asyncio
    async def test_analyze_with_llm_disabled(self, config_manager, sample_task_info):
        """Test _analyze_with_llm when LLM is disabled."""
        pipeline_config = PipelineConfig(use_llm=False)
        pipeline = AnalysisPipeline(config_manager, pipeline_config)
        result = PipelineResult(task_id=12345)

        mock_processed = MagicMock()
        await pipeline._analyze_with_llm(sample_task_info, mock_processed, result)

        # No changes to result when LLM is disabled
        assert result.labels is None
        assert result.root_causes is None
        assert result.deep_root_causes is None

    @pytest.mark.asyncio
    @patch("src.analyzer.pipeline.AnalysisPipeline._generate_labels")
    @patch("src.analyzer.pipeline.AnalysisPipeline._analyze_root_cause")
    @patch("src.analyzer.pipeline.AnalysisPipeline._analyze_root_cause_deep")
    async def test_analyze_with_llm_enabled(
        self,
        mock_deep_root_cause,
        mock_root_cause,
        mock_generate_labels,
        config_manager,
        sample_task_info,
        sample_labels,
        sample_root_causes,
    ):
        """Test _analyze_with_llm when LLM is enabled."""
        mock_generate_labels.return_value = sample_labels
        mock_root_cause.return_value = sample_root_causes
        mock_deep_root_cause.return_value = {"layer1": "deep analysis"}

        pipeline_config = PipelineConfig(
            use_llm=True,
            generate_labels=True,
            analyze_root_cause=True,
            analyze_root_cause_deep=True,
        )
        pipeline = AnalysisPipeline(config_manager, pipeline_config)
        result = PipelineResult(task_id=12345)

        mock_processed = MagicMock()
        await pipeline._analyze_with_llm(sample_task_info, mock_processed, result)

        assert result.labels == sample_labels
        assert result.root_causes == sample_root_causes
        assert result.deep_root_causes == {"layer1": "deep analysis"}
        mock_generate_labels.assert_called_once()
        mock_root_cause.assert_called_once()
        mock_deep_root_cause.assert_called_once()

    @pytest.mark.asyncio
    @patch("src.analyzer.pipeline.AnalysisPipeline._generate_labels")
    async def test_empty_labels_register_degradation(
        self, mock_generate_labels, config_manager, sample_task_info
    ):
        """标签为空必须登记降级——2026-10-27 实测到的**产物静默残缺**。

        现场：同一单号（12034581）连跑三次，标签数分别是 6 / 3 / 0，而三次产物
        的 `stage_status["analysis"]` **全是 `success`**、`degradations` 全为空。

        根因：`analysis` 阶段的 degraded/success 判定通道是"该阶段边界内是否
        新增 degradations"，而 `_run_labeling` 原先只是 `result.labels = ...`。
        `LabelGenerator._parse_failure` 在 LLM 返回空/格式坏时**不抛异常**、
        返回 `labels=[]`，于是什么都没登记 ⇒ 阶段标 success。

        危害：复盘会前拿到的材料看起来完整，实际标签是空的。空结果必须留下痕迹。
        """
        mock_generate_labels.return_value = []
        pipeline = AnalysisPipeline(
            config_manager, PipelineConfig(use_llm=True, generate_labels=True)
        )
        result = PipelineResult(task_id=12345)

        await pipeline._run_labeling(sample_task_info.model_dump(), MagicMock(), result)

        assert result.labels == []
        assert len(result.degradations) == 1, (
            "标签为空却没登记降级 —— 产物会静默残缺（阶段仍标 success）"
        )
        note = result.degradations[0]
        assert note.step == "analysis.labeling"
        assert "标签" in note.reason

    @pytest.mark.asyncio
    @patch("src.analyzer.pipeline.AnalysisPipeline._generate_labels")
    async def test_non_empty_labels_register_no_degradation(
        self, mock_generate_labels, config_manager, sample_task_info, sample_labels
    ):
        """有标签时不得凭空登记降级（否则每次复盘都挂一条无意义的缺口）。"""
        mock_generate_labels.return_value = sample_labels
        pipeline = AnalysisPipeline(
            config_manager, PipelineConfig(use_llm=True, generate_labels=True)
        )
        result = PipelineResult(task_id=12345)

        await pipeline._run_labeling(sample_task_info.model_dump(), MagicMock(), result)

        assert result.labels == sample_labels
        assert result.degradations == []

    @pytest.mark.asyncio
    @patch("src.analyzer.pipeline.AnalysisPipeline._generate_labels")
    async def test_labeling_disabled_registers_no_degradation(
        self, mock_generate_labels, config_manager, sample_task_info
    ):
        """显式关掉标签生成时不算缺口——那是用户的选择，不是执行失败。"""
        pipeline = AnalysisPipeline(
            config_manager, PipelineConfig(use_llm=True, generate_labels=False)
        )
        result = PipelineResult(task_id=12345)

        await pipeline._run_labeling(sample_task_info.model_dump(), MagicMock(), result)

        assert result.labels is None
        assert result.degradations == []
        mock_generate_labels.assert_not_called()

    @pytest.mark.asyncio
    @patch("src.analyzer.pipeline.AnalysisPipeline._analyze_root_cause_deep")
    @patch("src.analyzer.pipeline.AnalysisPipeline._analyze_root_cause")
    async def test_empty_root_causes_register_degradation(
        self,
        mock_root_cause,
        mock_deep,
        config_manager,
        sample_task_info,
    ):
        """根因为空必须登记降级——与空标签同构的**产物静默残缺**（2026-10-27 实测）。

        现场（3 模型 × 6 单号端到端对比）：`12034581`(local-deepseek-v4-flash)
        与 `12049314`(local-qwen3.8-flash) 都出现 `root_causes` 为空，而
        `stage_status["analysis"]` 仍是 `success`、`degradations` 仍是空。

        根因：`RootCauseGenerator._analyze_with_retry` 重试 2 次仍拿不到根因时
        **不抛异常**、静默返回空结果；`_run_root_cause_chain` 原先只做赋值。
        """
        mock_root_cause.return_value = []
        mock_deep.return_value = {}
        pipeline = AnalysisPipeline(
            config_manager, PipelineConfig(use_llm=True, analyze_root_cause=True)
        )
        result = PipelineResult(task_id=12345)

        await pipeline._run_root_cause_chain(
            sample_task_info.model_dump(), MagicMock(), result, "", None
        )

        assert result.root_causes == []
        steps = [n.step for n in result.degradations]
        assert "analysis.root_cause" in steps, (
            f"根因为空却没登记降级 —— 产物会静默残缺；实际 steps={steps}"
        )

    @pytest.mark.asyncio
    @patch("src.analyzer.pipeline.AnalysisPipeline._analyze_root_cause_deep")
    @patch("src.analyzer.pipeline.AnalysisPipeline._analyze_root_cause")
    async def test_non_empty_root_causes_register_no_degradation(
        self,
        mock_root_cause,
        mock_deep,
        config_manager,
        sample_task_info,
        sample_root_causes,
    ):
        """有根因时不得凭空登记降级。"""
        mock_root_cause.return_value = sample_root_causes
        mock_deep.return_value = {}
        pipeline = AnalysisPipeline(
            config_manager, PipelineConfig(use_llm=True, analyze_root_cause=True)
        )
        result = PipelineResult(task_id=12345)

        await pipeline._run_root_cause_chain(
            sample_task_info.model_dump(), MagicMock(), result, "", None
        )

        assert result.root_causes == sample_root_causes
        assert [n.step for n in result.degradations] == []

    @pytest.mark.asyncio
    @patch("src.analyzer.pipeline.AnalysisPipeline._analyze_root_cause_deep")
    @patch("src.analyzer.pipeline.AnalysisPipeline._analyze_root_cause")
    async def test_root_cause_disabled_registers_no_degradation(
        self, mock_root_cause, mock_deep, config_manager, sample_task_info
    ):
        """显式关掉根因分析时不算缺口（用户的选择，不是执行失败）。"""
        mock_deep.return_value = {}
        pipeline = AnalysisPipeline(
            config_manager, PipelineConfig(use_llm=True, analyze_root_cause=False)
        )
        result = PipelineResult(task_id=12345)

        await pipeline._run_root_cause_chain(
            sample_task_info.model_dump(), MagicMock(), result, "", None
        )

        assert result.root_causes is None
        assert [n.step for n in result.degradations] == []
        mock_root_cause.assert_not_called()

    def test_check_and_generate_report_no_rules_no_report(self, config_manager, sample_task_info):
        """Test _check_and_generate_report with both checks disabled."""
        pipeline_config = PipelineConfig(check_rules=False, generate_report=False)
        pipeline = AnalysisPipeline(config_manager, pipeline_config)
        result = PipelineResult(task_id=12345)

        mock_processed = MagicMock()
        mock_preprocessed_dict: dict[str, list] = {"segments": []}
        result.preprocessed = mock_preprocessed_dict

        pipeline._check_and_generate_report(sample_task_info, mock_processed, result)

        assert result.violations is None
        assert result.report == ""

    @patch("src.analyzer.pipeline.AnalysisPipeline._check_rules")
    @patch("src.analyzer.pipeline.AnalysisPipeline._generate_report")
    def test_check_and_generate_report_with_rules_and_report(
        self, mock_generate_report, mock_check_rules, config_manager, sample_task_info
    ):
        """Test _check_and_generate_report with both checks enabled."""
        rule_violation = {
            "rule_id": "R001",
            "rule_name": "Test Rule",
            "severity": "high",
            "message": "Test message",
        }
        code_violation = {
            "rule_id": "CODE001",
            "rule_name": "Code Change Rule",
            "severity": "medium",
            "message": "Code change message",
        }
        sample_violations = [rule_violation]
        expected_violations = [rule_violation, code_violation]
        sample_report_content = "Test Report Content"

        mock_check_rules.return_value = sample_violations
        mock_generate_report.return_value = sample_report_content

        pipeline_config = PipelineConfig(check_rules=True, generate_report=True)
        pipeline = AnalysisPipeline(config_manager, pipeline_config)
        result = PipelineResult(task_id=12345, violations=[code_violation])

        mock_processed = MagicMock()
        mock_preprocessed_dict: dict[str, list] = {"segments": []}
        result.preprocessed = mock_preprocessed_dict
        result.labels = []
        result.root_causes = []

        pipeline._check_and_generate_report(sample_task_info, mock_processed, result)

        assert result.violations == expected_violations
        assert result.report == sample_report_content
        mock_check_rules.assert_called_once()
        mock_generate_report.assert_called_once()
        assert mock_generate_report.call_args.kwargs["violations"] == expected_violations

    @pytest.mark.asyncio
    @patch("src.analyzer.pipeline.AnalysisPipeline._fetch_task_data")
    @patch("src.analyzer.pipeline.AnalysisPipeline._prepare_task_data")
    @patch("src.analyzer.pipeline.AnalysisPipeline._analyze_with_llm")
    @patch("src.analyzer.pipeline.AnalysisPipeline._generate_result_report")
    async def test_run_single_refactored(
        self,
        mock_generate_report,
        mock_analyze_llm,
        mock_prepare,
        mock_fetch_data,
        config_manager,
        pipeline_config,
        sample_task_info,
    ):
        """Test the full refactored run_single pipeline."""
        mock_fetch_data.return_value = sample_task_info
        mock_prepare.return_value = MagicMock()

        pipeline = AnalysisPipeline(config_manager, pipeline_config)
        try:
            result = await pipeline.run_single(12345)

            assert result.task_id == 12345
            mock_fetch_data.assert_called_once_with(12345)
            mock_prepare.assert_called_once()
            mock_analyze_llm.assert_called_once()
            mock_generate_report.assert_called_once()
        finally:
            # #67 起 run_single 成功路径会打开真实 SQLite 缓存写分析产物；
            # 不关句柄 Windows 下 TemporaryDirectory 清理报 WinError 32。
            if pipeline._cache_manager is not None:
                pipeline._cache_manager.close()

    @pytest.mark.asyncio
    @patch("src.analyzer.pipeline.AnalysisPipeline._fetch_task_data")
    async def test_run_single_task_not_found(
        self, mock_fetch_data, config_manager, pipeline_config
    ):
        """Test run_single when task is not found."""
        mock_fetch_data.return_value = None

        pipeline = AnalysisPipeline(config_manager, pipeline_config)
        result = await pipeline.run_single(99999)

        assert result.task_id == 99999
        assert "not found" in result.error
        mock_fetch_data.assert_called_once_with(99999)

    @pytest.mark.asyncio
    @patch("src.analyzer.pipeline.AnalysisPipeline._fetch_task_data")
    async def test_run_single_redacts_unexpected_exception(
        self, mock_fetch_data, config_manager, pipeline_config
    ):
        """Test run_single redacts unexpected exception details from results and logs."""
        sentinel_secret = "SENTINEL-SECRET-analysis-failure"
        mock_fetch_data.side_effect = RuntimeError(sentinel_secret)
        log_messages: list[str] = []
        sink_id = logger.add(log_messages.append, format="{message} {extra}")

        pipeline = AnalysisPipeline(config_manager, pipeline_config)
        try:
            result = await pipeline.run_single(12345)
        finally:
            logger.remove(sink_id)

        assert result.task_id == 12345
        assert result.error == "Analysis failed due to an internal error"
        assert sentinel_secret not in result.error
        assert any("RuntimeError" in message and "12345" in message for message in log_messages)
        assert all(sentinel_secret not in message for message in log_messages)

    def test_detect_violations_message_aligned_by_rule(self, config_manager, sample_task_info):
        """多规则命中时每条 violation 的 message 与 rule_id 一一对应。

        旧实现所有规则共用 violation_types[0]，导致 SEC-J00033 显示
        "非线程安全集合"等错位消息（11797806/11807893 复核发现）。
        """
        pipeline = AnalysisPipeline(config_manager, self._make_pipeline_config())
        diff = 'System.out.println("debug info");\nlogger.info("password={}", password);'

        violations = pipeline._detect_violations(diff, sample_task_info)

        by_id = {v["rule_id"]: v for v in violations}
        assert {"J000080", "SEC-J00033"} <= set(by_id)
        assert "System.out" in by_id["J000080"]["message"]
        assert "日志中输出敏感信息" in by_id["SEC-J00033"]["message"]
        assert by_id["SEC-J00033"]["message"] != by_id["J000080"]["message"]
        assert any("logger.info" in line for line in by_id["SEC-J00033"]["evidence"])

    def test_detect_violations_empty_when_clean(self, config_manager, sample_task_info):
        """无违规 diff 返回空列表。"""
        pipeline = AnalysisPipeline(config_manager, self._make_pipeline_config())

        violations = pipeline._detect_violations("int a = b + c;", sample_task_info)

        assert violations == []

    def test_delphi_revocation_updates_violations_and_audit(self, config_manager, sample_task_info):
        """共识误报撤销：violations 更新、delphi_review 记录含撤销审计。"""
        pipeline = AnalysisPipeline(config_manager, self._make_pipeline_config())
        result = PipelineResult(task_id=12345)
        result.violations = [
            {"rule_id": "J000025", "message": "非线程安全集合", "evidence": ["x"]},
            {"rule_id": "J000066", "message": "空catch", "evidence": ["y"]},
        ]
        pipeline._delphi_reviewer = cast("Any", _StubReviewer(["false_positive", "violation"]))

        import asyncio

        asyncio.run(pipeline._review_violations_with_delphi(sample_task_info, result))

        assert [v["rule_id"] for v in result.violations] == ["J000066"]
        assert result.violations[0]["delphi_verdict"] == "violation"
        review = result.delphi_review
        assert review is not None
        assert [v["rule_id"] for v in review["revoked"]] == ["J000025"]
        assert len(review["items"]) == 2

    def test_delphi_skipped_when_reviewer_unavailable(self, config_manager, sample_task_info):
        """复审器不可用（未启用/无凭据）时候选原样保留。"""
        pipeline = AnalysisPipeline(config_manager, self._make_pipeline_config())
        result = PipelineResult(task_id=12345)
        result.violations = [{"rule_id": "J000025", "message": "m", "evidence": []}]

        import asyncio

        asyncio.run(pipeline._review_violations_with_delphi(sample_task_info, result))

        assert len(result.violations) == 1
        assert result.delphi_review is None

    def test_get_delphi_reviewer_respects_config(self, config_manager):
        """review.enabled=False 时 _get_delphi_reviewer 返回 None。"""
        pipeline = AnalysisPipeline(config_manager, self._make_pipeline_config())
        assert pipeline._get_delphi_reviewer() is None

    @staticmethod
    def _make_pipeline_config() -> PipelineConfig:
        """独立构造 PipelineConfig（避免与类级 pipeline_config fixture 同名）。"""
        return PipelineConfig(check_rules=False, generate_report=False)


class _StubReviewer:
    """脚本化复审器：按候选顺序返回预定 verdict。"""

    def __init__(self, verdicts: list[str]):
        self._verdicts = verdicts

    async def review(self, _fault_info: dict, violations: list[dict]) -> dict:
        items = [
            {
                "rule_id": v.get("rule_id", ""),
                "message": v.get("message", ""),
                "final_verdict": self._verdicts[i],
                "consensus": True,
                "rounds": 1,
                "reason": "stub 裁决",
                "opinions": [],
            }
            for i, v in enumerate(violations)
        ]
        return {
            "reviewed_at": "2026-09-02T00:00:00",
            "method": "stub",
            "reviewers": ["expert_a", "expert_b"],
            "max_rounds": 2,
            "items": items,
        }


class TestCorrelationIdBinding:
    """#12 AC#2/#3 的生产侧锁：一次执行一个 correlation_id，且它在别的模块里也读得到。

    观测点放在**被委托出去的第一步**（`_fetch_task_data` / `_fetch_task`）里读
    `current_correlation_id()`：那些代码跑在 `FetchHandler` 内、不在 `pipeline.py` 里，所以
    读到非空值就同时证明了两件事——编排确实进了 `with` 块、字段确实跨模块可见。
    比"解析日志行里有没有那串 id"更直接，也不依赖输出格式。
    """

    @pytest.fixture
    def config_manager(self):
        """日志与编排不读 api/llm 段，空配置即可（上面那些分析用例才需要大份配置）。"""
        return ConfigManager(config={})

    @pytest.fixture
    def pipeline_config(self):
        return PipelineConfig(
            use_cache=False,
            use_llm=False,
            generate_labels=False,
            analyze_root_cause=False,
            check_rules=False,
            generate_report=False,
        )

    @staticmethod
    def _record_and_return_none(seen: list[str | None]):
        """替身：在 pipeline 之外的调用栈里记下当前 cid，然后按"取不到单"早退。"""

        async def fake(self, task_id: int):  # noqa: ANN001, ARG002 - 替身签名需匹配被替换方法
            seen.append(current_correlation_id())
            return None

        return fake

    @pytest.mark.asyncio
    async def test_each_run_single_execution_gets_its_own_id(
        self, config_manager, pipeline_config, monkeypatch
    ):
        seen: list[str | None] = []
        monkeypatch.setattr(
            AnalysisPipeline,
            "_fetch_task_data",
            self._record_and_return_none(seen),
        )
        pipeline = AnalysisPipeline(config_manager, pipeline_config)

        await pipeline.run_single(12345)
        await pipeline.run_single(12346)

        assert all(cid is not None for cid in seen)
        assert len(set(seen)) == 2

    @pytest.mark.asyncio
    async def test_run_batch_keeps_one_id_for_the_whole_batch(
        self, config_manager, pipeline_config, monkeypatch
    ):
        """N 个单一次执行：批量 owner 绑一次，内层必须继承而不是各自造 id。"""
        seen: list[str | None] = []
        monkeypatch.setattr(
            AnalysisPipeline,
            "_fetch_task_data",
            self._record_and_return_none(seen),
        )
        pipeline = AnalysisPipeline(config_manager, pipeline_config)

        await pipeline.run_batch([1, 2, 3])

        assert len(seen) == 3
        assert len(set(seen)) == 1
        assert seen[0] is not None

    @pytest.mark.asyncio
    async def test_run_clustering_binds_an_id_for_its_steps(
        self, config_manager, pipeline_config, monkeypatch
    ):
        seen: list[str | None] = []
        monkeypatch.setattr(
            AnalysisPipeline,
            "_fetch_task",
            self._record_and_return_none(seen),
        )
        pipeline = AnalysisPipeline(config_manager, pipeline_config)

        result = await pipeline.run_clustering([1, 2])

        assert seen  # 确实进到步骤内部了（否则早退会让本用例空过）
        assert all(cid is not None for cid in seen)
        assert len(set(seen)) == 1
        assert "error" in result  # 全单取不到 → 早退，与本用例无关但确认没走半程

    @pytest.mark.asyncio
    async def test_outer_binding_is_inherited_not_replaced(
        self, config_manager, pipeline_config, monkeypatch
    ):
        """API job worker 就是外层 owner：它绑过，pipeline 就不能另起一段。"""
        seen: list[str | None] = []
        monkeypatch.setattr(
            AnalysisPipeline,
            "_fetch_task_data",
            self._record_and_return_none(seen),
        )
        pipeline = AnalysisPipeline(config_manager, pipeline_config)

        with use_correlation_id("aaaaaaaaaaaa") as outer:
            await pipeline.run_single(12345)

        assert seen == [outer]

    @pytest.mark.asyncio
    async def test_pipeline_own_log_line_carries_the_execution_id(
        self, config_manager, pipeline_config, monkeypatch
    ):
        """AC#3 的最强形态：pipeline 自己打的那行日志，cid 与步骤内部观测到的同一个。

        这条同时锁住"patcher 在生产路径上真的装好了"——少了它，字段只在 contextvar 里、
        永远进不了日志行，而 #12 立项时的实际状况正是这样。
        """
        sentinel = RuntimeError("boom")
        seen: list[str | None] = []

        async def failing_fetch(self, task_id: int):  # noqa: ANN001 - 替身签名匹配被替换方法
            seen.append(current_correlation_id())
            raise sentinel

        monkeypatch.setattr(AnalysisPipeline, "_fetch_task_data", failing_fetch)
        pipeline = AnalysisPipeline(config_manager, pipeline_config)

        lines: list[str] = []
        sink_id = logger.add(
            lines.append, level="ERROR", format="{extra[correlation_id]}|{message}"
        )
        try:
            await pipeline.run_single(12345)
        finally:
            logger.remove(sink_id)

        assert len(lines) == 1
        logged_cid, message = lines[0].split("|", 1)
        # 消息形态在 #31 后带上了脱敏定位摘要（`Analysis pipeline failed | site=文件:行号 函数()
        # [异常类型]`）。字符串前缀相等而不是全等：摘要的**内容**由 traceback 决定（断言它
        # 等于某个固定串会把测试绑死在那一帧的行号上），而"这行仍属于本次执行"由 cid 断言锁。
        assert message.strip().startswith("Analysis pipeline failed")
        assert "site=" in message
        assert logged_cid == seen[0] != "-"
