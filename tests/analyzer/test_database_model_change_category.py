"""数据库模型变更类目与脚本证据注入（#51 REQ-4/REQ-5，SLICE-2+5 红-绿回归 fixture）。

红-绿时序（设计 R-9）：本文件**先于**实现落地并跑红，实现后转绿固化回归。

锁四件事：
1. **类目表达**：`CAUSE_TYPES` 含 `database_model_change`（根因轴，#51 REQ-4）；
2. **判据5 fixture①**：无 Java 变更 + 仅 SQL 脚本（ALTER TABLE ADD/MODIFY）⇒
   mock provider 按"prompt 是否含脚本证据"铸造 `cause_type=database_model_change`
   （仅验通道接线，不锁 LLM 语义）+ `sql_change_summary` 类别计数确定性断言；
3. **判据5 fixture②**：Java 变更 + SQL 共存 ⇒ 两类证据独立并列
   （`code_change_analysis` 与 `sql_change_summary` 并存，互不吞并）；
4. **prompt 注入**：reasoning/labeling prompt 均含"数据库脚本证据"段
   （sql_change_summary 摘要 + 每脚本头部 ≤2000 字符原文）；Delphi 结论复审
   输入（fault_info）同样含脚本证据段；`sql_scripts` 为空时不注入。

mock 形态与 tests/analyzer/test_pipeline_sql_evidence.py 同构：patch 掉
_fetch_task_data / _prepare_task_data / _generate_result_report，API 客户端经
`_get_api_client` 打桩；LLM 侧注入捕获 prompt 的铸造 provider 与假结论复审器。

合成样本声明（REQ-5：禁真实数据入仓）：本文件全部脚本/任务数据均为自造。
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.analyzer.labeling import LabelGenerator
from src.analyzer.pipeline import AnalysisPipeline, PipelineConfig
from src.analyzer.reasoning import RootCauseAnalyzer
from src.api.models import CommitInfo, DevelopmentInfo, SqlScript, TaskInfo
from src.config.manager import ConfigManager
from src.preprocessor.models import ProcessedTask
from src.rules.categories import CAUSE_TYPES

#: prompt 注入段的锚文本（实现侧的段标题；红态缺失即注入缺失的判据）
SQL_EVIDENCE_HEADING = "数据库脚本证据"

#: 脚本原文头部截断预算（设计 R-8：每脚本原文头部 ≤2000 字符）
SCRIPT_HEAD_BUDGET = 2000

_IN_BUDGET_MARKER = "SQL-HEAD-IN-BUDGET-MARKER"
_OUT_OF_BUDGET_MARKER = "SQL-TAIL-OUT-OF-BUDGET-MARKER-9f3a"


def _task_info(with_java: bool = False) -> TaskInfo:
    """合成故障单（禁真实数据）：with_java=True 时携带一条自造 Java 修复 diff。"""
    kwargs: dict[str, Any] = {
        "task_id": 12345,
        "title": "合成故障单-数据库模型变更回归夹具",
        "description": "订单表缺少状态列导致写入失败的合成描述",
        "status": "resolved",
        "priority": "high",
        "create_time": datetime(2024, 1, 15, 10, 30, 0),
        "resolve_time": datetime(2024, 1, 16, 14, 45, 0),
    }
    if with_java:
        kwargs["development"] = DevelopmentInfo(
            commits=[
                CommitInfo(
                    commit_id="abc1234",
                    message="fix: add missing status column default handling",
                    author="fixture-author",
                    time=datetime(2024, 1, 15, 12, 0, 0),
                    diff=(
                        "--- a/Foo.java\n+++ b/Foo.java\n"
                        "+if (order.getStatus() == null) { order.setStatus(DEFAULT); }"
                    ),
                )
            ]
        )
    return TaskInfo(**kwargs)


def _sql_scripts() -> list[SqlScript]:
    """判据5 合成脚本 ×2：①ADD COLUMN ②MODIFY COLUMN（均非回滚）。"""
    return [
        SqlScript(
            sql_content=("ALTER TABLE t_order ADD COLUMN status VARCHAR(32) NOT NULL DEFAULT '0';"),
            db_type="MySQL",
        ),
        SqlScript(
            sql_content="ALTER TABLE t_order MODIFY COLUMN amount DECIMAL(18,2);",
            db_type="MySQL",
        ),
    ]


def _oversized_sql_script() -> SqlScript:
    """超长脚本：头部预算内的标记 + 预算外标记（截断断言用）。"""
    filler = "x" * (SCRIPT_HEAD_BUDGET + 100)
    content = (
        f"ALTER TABLE t_big ADD COLUMN remark VARCHAR(64); -- {_IN_BUDGET_MARKER}\n"
        f"{filler}\n{_OUT_OF_BUDGET_MARKER}"
    )
    return SqlScript(sql_content=content, db_type="MySQL")


def _processed() -> ProcessedTask:
    return ProcessedTask(task_id=12345, segments=[], combined_text="")


class _CastingProvider:
    """mock LLM provider：捕获 prompt，按"是否含脚本证据"铸造结论（仅验通道接线）。

    铸造规则：user prompt 含 "ALTER TABLE"（脚本原文标记）⇒ 根因 cause_type 铸成
    `database_model_change`，否则铸成"编码错误"。注入缺失 ⇒ prompt 无脚本原文
    ⇒ 铸造回落"编码错误" ⇒ 断言红（语义：注入缺失，而非 import 错误）。
    """

    def __init__(self) -> None:
        self.system_prompts: list[str] = []
        self.user_prompts: list[str] = []

    async def generate(self, system: str, user: str) -> str:
        self.system_prompts.append(system)
        self.user_prompts.append(user)
        if "分类标签" in system:
            return json.dumps(
                {
                    "labels": [
                        {
                            "name": "数据库变更",
                            "confidence": 0.9,
                            "category": "运维环节",
                            "description": "mock 标签",
                        }
                    ],
                    "summary": "mock 概要",
                    "reasoning": "mock 推理",
                },
                ensure_ascii=False,
            )
        cause = "database_model_change" if "ALTER TABLE" in user else "编码错误"
        return json.dumps(
            {
                "root_causes": [
                    {
                        "cause_type": cause,
                        "description": "mock 根因（铸造）",
                        "evidence": ["mock 证据"],
                    }
                ],
                "analysis_summary": "mock 总结",
                "technical_factors": [],
                "process_factors": [],
                "management_factors": [],
            },
            ensure_ascii=False,
        )


class _FakeConclusionReviewer:
    """假结论域复审器：捕获 fault_info（Delphi 复审的输入面）。"""

    def __init__(self) -> None:
        self.fault_infos: list[dict[str, Any]] = []

    async def review(
        self, fault_info: dict[str, Any], conclusions: list[dict[str, Any]]
    ) -> dict[str, Any]:
        self.fault_infos.append(fault_info)
        return {
            "items": [
                {
                    "final_verdict": "confirmed",
                    "reason": "mock 确认",
                    "opinions": [{"reason": "confirmed: mock"}],
                }
                for _ in conclusions
            ]
        }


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
                "base_url": "https://llm.example.internal/v1",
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


def _pipeline_config() -> PipelineConfig:
    return PipelineConfig(
        use_cache=False,
        use_llm=True,
        generate_labels=True,
        analyze_root_cause=True,
        analyze_root_cause_deep=False,
        check_rules=False,
        match_standards=False,
        generate_report=False,
    )


def _mock_api_client(scripts: list[SqlScript]) -> MagicMock:
    client = MagicMock()
    client.get_task_sql = AsyncMock(return_value=scripts)
    client.get_main_trunk_tasks = AsyncMock(return_value=[])
    return client


def _wire_llm(pipeline: AnalysisPipeline, provider: _CastingProvider) -> None:
    """把铸造 provider 接进 reasoning/labeling 两条链路（既有注入点）。"""
    pipeline._root_cause_analyzer = RootCauseAnalyzer(llm_provider=provider)
    pipeline._label_generator = LabelGenerator(llm_provider=provider)


async def _run(pipeline: AnalysisPipeline, scripts: list[SqlScript], with_java: bool = False):
    with (
        patch("src.analyzer.pipeline.AnalysisPipeline._generate_result_report"),
        patch(
            "src.analyzer.pipeline.AnalysisPipeline._llm_analyze_code_diff",
            new=AsyncMock(return_value="mock 代码变更分析"),
        ),
        patch(
            "src.analyzer.pipeline.AnalysisPipeline._prepare_task_data", return_value=_processed()
        ),
        patch(
            "src.analyzer.pipeline.AnalysisPipeline._fetch_task_data",
            return_value=_task_info(with_java),
        ),
        patch.object(pipeline, "_get_api_client", return_value=_mock_api_client(scripts)),
    ):
        return await pipeline.run_single(12345)


class TestCauseTypeRegistry:
    """类目表达：CAUSE_TYPES 含 database_model_change（#51 REQ-4）。"""

    # @test REQ-51-4 数据库模型变更证据（#51/#69）
    # @covers AC-51-5-1, AC-51-6-1
    def test_cause_types_contains_database_model_change(self) -> None:
        assert "database_model_change" in CAUSE_TYPES, (
            "CAUSE_TYPES 缺 database_model_change 类目——数据库模型变更根因"
            "在现有根因轴上不可表达（红因：类目缺失）"
        )


class TestSqlOnlyFixture:
    """判据5 fixture①：无 Java 变更 + 仅 SQL 脚本。"""

    @pytest.mark.asyncio
    async def test_sql_only_scripts_cast_database_model_change(self) -> None:
        provider = _CastingProvider()
        pipeline = AnalysisPipeline(_config_manager(), _pipeline_config())
        _wire_llm(pipeline, provider)

        result = await _run(pipeline, _sql_scripts())

        assert result.error == ""
        assert result.root_causes, "前置：根因链路应有结论"
        assert any(rc["cause_type"] == "database_model_change" for rc in result.root_causes), (
            "prompt 未携带脚本证据 ⇒ 铸造 provider 回落'编码错误'；"
            "根因结论无 database_model_change（红因：注入缺失）"
        )
        # sql_change_summary 确定性断言（解析器为确定性实现，直接锁计数）
        summary = result.sql_change_summary
        assert summary is not None
        assert summary.category_counts["add_column"] == 1
        assert summary.category_counts["modify_column"] == 1
        assert summary.statement_count == 2
        assert "t_order" in summary.tables

    @pytest.mark.asyncio
    async def test_no_scripts_no_cast_no_injection(self) -> None:
        """反向：sql_scripts 为空 ⇒ 不注入脚本证据段、不铸造数据库类目。"""
        provider = _CastingProvider()
        pipeline = AnalysisPipeline(_config_manager(), _pipeline_config())
        _wire_llm(pipeline, provider)

        result = await _run(pipeline, [])

        assert result.sql_scripts == []
        assert result.sql_change_summary is None
        assert result.root_causes
        assert all(rc["cause_type"] != "database_model_change" for rc in result.root_causes)
        reasoning_prompts = [p for p in provider.user_prompts if "根因" in p or "root" in p]
        all_prompts = "\n".join(provider.user_prompts)
        assert SQL_EVIDENCE_HEADING not in all_prompts, (
            "无脚本时不得注入空脚本证据段（缺失属常态，渲染空段会诱导误判）"
        )
        assert reasoning_prompts, "前置：reasoning prompt 应被捕获"


class TestCoexistingFixture:
    """判据5 fixture②：Java 变更 + SQL 共存，两类证据独立并列。"""

    @pytest.mark.asyncio
    async def test_java_and_sql_evidence_coexist(self) -> None:
        provider = _CastingProvider()
        pipeline = AnalysisPipeline(_config_manager(), _pipeline_config())
        _wire_llm(pipeline, provider)

        result = await _run(pipeline, _sql_scripts(), with_java=True)

        assert result.error == ""
        # 代码变更证据在案
        assert result.code_change_analysis is not None, (
            "Java diff 在场时 code_change_analysis 不得缺席"
        )
        # SQL 证据在案，且未被代码变更证据吞并
        assert result.sql_change_summary is not None
        assert result.sql_change_summary.statement_count == 2
        assert result.sql_scripts, "原始脚本应在内存态在案（prompt 注入源）"
        # 两类证据同时进 prompt（并列注入，不互斥）
        assert any(rc["cause_type"] == "database_model_change" for rc in result.root_causes), (
            "Java+SQL 共存样本中脚本证据被代码变更证据淹没 ⇒ 未铸造数据库类目"
            "（红因：注入缺失/吞并）"
        )


class TestPromptInjection:
    """reasoning/labeling prompt 注入断言：含脚本摘要与"数据库"字样 + 截断预算。"""

    @pytest.mark.asyncio
    async def test_reasoning_and_labeling_prompts_carry_script_evidence(self) -> None:
        provider = _CastingProvider()
        pipeline = AnalysisPipeline(_config_manager(), _pipeline_config())
        _wire_llm(pipeline, provider)

        await _run(pipeline, _sql_scripts())

        assert provider.user_prompts, "前置：prompt 应被捕获"
        for prompt in provider.user_prompts:
            assert SQL_EVIDENCE_HEADING in prompt, (
                f"prompt 缺{SQL_EVIDENCE_HEADING}段（红因：注入缺失）"
            )
            assert "数据库" in prompt
            assert "ALTER TABLE" in prompt, "prompt 缺脚本原文"
            assert "add_column" in prompt or "ADD COLUMN" in prompt, (
                "prompt 缺 sql_change_summary 摘要"
            )

    @pytest.mark.asyncio
    async def test_script_head_truncated_to_budget(self) -> None:
        provider = _CastingProvider()
        pipeline = AnalysisPipeline(_config_manager(), _pipeline_config())
        _wire_llm(pipeline, provider)

        await _run(pipeline, [_oversized_sql_script()])

        all_prompts = "\n".join(provider.user_prompts)
        assert _IN_BUDGET_MARKER in all_prompts, "脚本原文头部（预算内）未进 prompt"
        assert _OUT_OF_BUDGET_MARKER not in all_prompts, (
            f"脚本原文超出 {SCRIPT_HEAD_BUDGET} 字符截断预算 ⇒ 整段原文泄漏进 prompt"
        )


class TestDelphiConclusionReviewInput:
    """Delphi 结论复审输入含脚本证据段（#51 REQ-4）。"""

    @pytest.mark.asyncio
    async def test_conclusion_review_fault_info_carries_sql_evidence(self) -> None:
        provider = _CastingProvider()
        pipeline = AnalysisPipeline(_config_manager(), _pipeline_config())
        _wire_llm(pipeline, provider)
        reviewer = _FakeConclusionReviewer()
        pipeline._conclusion_reviewer = reviewer  # type: ignore[assignment]  # 测试假复审器

        await _run(pipeline, _sql_scripts(), with_java=True)

        assert reviewer.fault_infos, "前置：结论复审应被触发"
        for fault_info in reviewer.fault_infos:
            blob = json.dumps(fault_info, ensure_ascii=False)
            assert SQL_EVIDENCE_HEADING in blob, (
                "Delphi 结论复审输入（fault_info）缺数据库脚本证据段（红因：注入缺失）"
            )
            assert "ALTER TABLE" in blob, "复审输入缺脚本原文"

    @pytest.mark.asyncio
    async def test_conclusion_review_input_without_scripts_has_no_sql_section(self) -> None:
        provider = _CastingProvider()
        pipeline = AnalysisPipeline(_config_manager(), _pipeline_config())
        _wire_llm(pipeline, provider)
        reviewer = _FakeConclusionReviewer()
        pipeline._conclusion_reviewer = reviewer  # type: ignore[assignment]  # 测试假复审器

        await _run(pipeline, [], with_java=True)

        assert reviewer.fault_infos, "前置：结论复审应被触发"
        for fault_info in reviewer.fault_infos:
            blob = json.dumps(fault_info, ensure_ascii=False)
            assert SQL_EVIDENCE_HEADING not in blob, "无脚本时复审输入不得渲染空脚本证据段"
