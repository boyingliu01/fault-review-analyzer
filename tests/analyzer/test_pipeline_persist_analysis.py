"""pipeline 写侧落库测试（#67 方案 A，design.md §3.2）。

锁的行为契约：
- run_single 成功路径把 analysis_payload 写进 CacheManager（save_analysis 恰一次）；
  run_batch 委托 run_single，无需单测重复（同一收尾点）
- --no-cache（use_cache=False）= 完全不碰缓存，含写
- error 结果不写（分析失败没有"产物"可言）
- 写失败（sqlite 异常）降级：主流程不红、warning 日志含 task_id（§3.2 降级纪律）
"""

from __future__ import annotations

import sqlite3
from contextlib import ExitStack
from datetime import datetime
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from loguru import logger

from src.analyzer.pipeline import (
    STAGE_FETCH,
    AnalysisPipeline,
    PipelineConfig,
)
from src.api.models import TaskInfo
from src.config.manager import ConfigManager

# 重量级分析步骤全量 mock：本文件只锁"写侧接线"，不锁分析本身。
_STEP_NAMES = (
    "_fetch_task_data",
    "_prepare_task_data",
    "_analyze_code_changes",
    # #51：sql_evidence 阶段与其它重量级步骤同批 mock——不 mock 会真实构造
    # APIClient 并发起取数（probe_chain 落 error 留痕），payload 就不再是"空"形态
    "_collect_sql_evidence",
    "_analyze_with_llm",
    "_review_conclusions_with_delphi",
    "_match_standards",
    "_generate_improvements",
    "_apply_rule_checks",
    "_review_violations_with_delphi",
    "_generate_result_report",
)


def _config_manager(temp_dir) -> ConfigManager:
    return ConfigManager(
        config={
            "api": {
                "base_url": "https://api.example.com",
                "timeout": 30,
                "retry": 3,
                "api_key": "k",
                "api_path_prefix": "/api/v1",
            },
            "llm": {
                "provider": "openai",
                "model": "gpt-4",
                "api_key": "k",
                "temperature": 0.7,
                "max_tokens": 4096,
            },
            "embedding": {"provider": "openai", "model": "e", "api_key": "k", "batch_size": 100},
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
    )


def _task_info(task_id: int = 12345) -> TaskInfo:
    return TaskInfo(
        task_id=task_id,
        title="测试故障单",
        description="系统发生故障的描述",
        status="resolved",
        priority="high",
        create_time=datetime(2024, 1, 15, 10, 30, 0),
        resolve_time=datetime(2024, 1, 16, 14, 45, 0),
    )


def _fill_substantive_analysis(result: Any) -> None:
    """塞上实质分析字段 ⇒ payload 非空（truthy 过滤后仍有内容）。"""
    result.labels = [{"name": "系统稳定性", "confidence": 0.85}]
    result.root_causes = [{"description": "未检查空值"}]


class TestPipelinePersistsAnalysis:
    def _enter_stack(self, stack: ExitStack, use_cache: bool, tmp_path):
        mocks: dict[str, MagicMock] = {
            name: stack.enter_context(patch(f"src.analyzer.pipeline.AnalysisPipeline.{name}"))
            for name in _STEP_NAMES
        }
        cache_manager = MagicMock()
        stack.enter_context(
            patch.object(AnalysisPipeline, "_get_cache_manager", return_value=cache_manager)
        )
        pipeline = AnalysisPipeline(
            _config_manager(tmp_path),
            PipelineConfig(use_cache=use_cache),
        )
        return pipeline, cache_manager, mocks

    @pytest.mark.asyncio
    @pytest.mark.parametrize("use_cache", [True, False])
    async def test_persist_honors_use_cache(self, use_cache: bool, tmp_path) -> None:
        with ExitStack() as stack:
            pipeline, cache_manager, mocks = self._enter_stack(stack, use_cache, tmp_path)
            mocks["_fetch_task_data"].return_value = _task_info()
            mocks["_prepare_task_data"].return_value = MagicMock()
            mocks["_match_standards"].side_effect = lambda _task_data, result: (
                _fill_substantive_analysis(result)
            )

            result = await pipeline.run_single(12345)

            assert result.error == ""
            if use_cache:
                cache_manager.save_analysis.assert_called_once()
                task_id, payload = cache_manager.save_analysis.call_args.args
                assert task_id == 12345
                assert payload["labels"] == [{"name": "系统稳定性", "confidence": 0.85}]
                assert payload["root_causes"] == [{"description": "未检查空值"}]
            else:
                # --no-cache = 完全不碰缓存，含写
                cache_manager.save_analysis.assert_not_called()

    @pytest.mark.asyncio
    async def test_task_not_found_skips_persist(self, tmp_path) -> None:
        with ExitStack() as stack:
            pipeline, cache_manager, mocks = self._enter_stack(stack, True, tmp_path)
            mocks["_fetch_task_data"].return_value = None

            result = await pipeline.run_single(99999)

            assert result.error != ""
            cache_manager.save_analysis.assert_not_called()

    @pytest.mark.asyncio
    async def test_empty_payload_skips_persist(self, tmp_path) -> None:
        """分析步骤全被 mock ⇒ 无实质字段 ⇒ 只落 stage_status（#26 REQ-3 执行元数据）。

        #26 起 stage_status 是 run_single 必然产出的执行状态元信息，属于**应落库**
        的产物（report generate 读侧按同名字段渲染徽标）——"空 payload 不写行"的
        判据随之收窄为：除 stage_status 外无实质分析字段时，payload 只含 stage_status。
        """
        with ExitStack() as stack:
            pipeline, cache_manager, mocks = self._enter_stack(stack, True, tmp_path)
            mocks["_fetch_task_data"].return_value = _task_info()
            mocks["_prepare_task_data"].return_value = MagicMock()

            result = await pipeline.run_single(12345)

            assert result.error == ""
            cache_manager.save_analysis.assert_called_once()
            payload = cache_manager.save_analysis.call_args.args[1]
            assert set(payload) == {"stage_status"}, f"多落了非预期字段: {sorted(payload)}"
            assert payload["stage_status"][STAGE_FETCH] == "success"

    @pytest.mark.asyncio
    async def test_write_failure_degrades_with_task_id_in_log(self, tmp_path) -> None:
        with ExitStack() as stack:
            pipeline, cache_manager, mocks = self._enter_stack(stack, True, tmp_path)
            mocks["_fetch_task_data"].return_value = _task_info()
            mocks["_prepare_task_data"].return_value = MagicMock()
            mocks["_match_standards"].side_effect = lambda _task_data, result: (
                _fill_substantive_analysis(result)
            )
            cache_manager.save_analysis.side_effect = sqlite3.OperationalError("database is locked")

            log_messages: list[str] = []
            sink_id = logger.add(log_messages.append, format="{message} {extra}")
            try:
                result = await pipeline.run_single(12345)
            finally:
                logger.remove(sink_id)

            # 主流程不红（降级，不中断），且日志带 task_id 与异常类型
            assert result.error == ""
            assert any(
                "12345" in message and "OperationalError" in message for message in log_messages
            ), log_messages
