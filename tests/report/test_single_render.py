"""single_render 共享渲染链行为锁（#18b）。

issue #18 判据原文：UI 下载到的字节与 `fault-analyzer report --format
<同一格式>` 落盘内容一致，**不要在 UI 里另写一份渲染逻辑**。

同源的结构性保证：CLI 单任务分支与 UI 报告区块都调
`src/report/single_render.render_single_report`（同一份 task_data +
同一份 analysis + 同一个 generate_single）。本文件冻结 generate_single 的
generated_at 时间戳后，用真实 CacheManager + CliRunner 做**字节级**比对。
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from typer.testing import CliRunner

from src.cache import CacheManager
from src.cli.main import app
from src.report import ReportFormat
from src.report.single_render import (
    analysis_kwargs,
    has_analysis,
    render_single_report,
    single_stem,
)

if TYPE_CHECKING:
    from pathlib import Path

TASK_ID = 61001

TASK_DATA = {
    "task_id": TASK_ID,
    "title": "同源渲染链测试任务",
    "description": "UI 下载与 CLI 落盘字节一致的行为锁",
    "status": "resolved",
    "priority": "high",
    "create_time": "2026-10-10T10:00:00",
    "resolve_time": "2026-10-10T12:00:00",
}

ANALYSIS = {
    "labels": [{"name": "数据一致性", "confidence": 0.9}],
    "root_causes": [{"description": "事务边界内未覆盖分支写入", "confidence": 0.88}],
    "improvements": [{"priority": "high", "measure": "补齐事务边界测试"}],
}


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def seeded_cache(tmp_path: Path):
    """tmp 缓存库：含 task 与 analysis 记录；返回 db_path。"""
    db_path = tmp_path / "cache.db"
    with CacheManager(db_path=db_path, ttl=3600) as manager:
        manager.save_task(TASK_ID, TASK_DATA)
        manager.save_analysis(TASK_ID, ANALYSIS)
    return db_path


@pytest.fixture
def config_file(tmp_path: Path, seeded_cache: Path) -> Path:
    """指向 seeded_cache 的最小配置文件（与 test_report_chain 同形态）。"""
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        f"""\
api:
  base_url: "https://example.com"
  timeout: 30
  retry: 3
  api_key: "test-token"
llm:
  provider: "openai"
  model: "gpt-4"
  api_key: ""
embedding:
  provider: "openai"
  model: "text-embedding-3-small"
  api_key: ""
clustering:
  algorithm: "hdbscan"
  min_cluster_size: 3
  min_samples: 2
  metric: "cosine"
cache:
  db_path: "{str(seeded_cache).replace(chr(92), "/")}"
  ttl: 3600
  enabled: true
""",
        encoding="utf-8",
    )
    return config_path


@pytest.fixture
def frozen_timestamp(monkeypatch):
    """冻结 generate_single 的 generated_at——否则两次调用时间戳必然不同。"""

    def _frozen(self: object) -> str:
        return "2026-10-10 12:00:00"

    monkeypatch.setattr("src.report.generator.ReportGenerator._get_timestamp", _frozen)


class TestByteIdentityWithCli:
    """AC：UI 共享链产出 == CLI 落盘字节（冻结时间戳后逐字节相等）。"""

    @pytest.mark.parametrize("fmt_value", ["markdown", "html", "json"])
    def test_ui_chain_bytes_equal_cli_file(
        self, runner, config_file, tmp_path, frozen_timestamp, fmt_value
    ):
        out_dir = tmp_path / "out"
        result = runner.invoke(
            app,
            [
                "report",
                "generate",
                str(TASK_ID),
                "--format",
                fmt_value,
                "--output",
                str(out_dir),
                "--config",
                str(config_file),
            ],
        )
        assert result.exit_code == 0, result.output

        from src.config import ConfigManager

        cli_files = list(out_dir.glob(f"task_{TASK_ID}_report.*"))
        assert len(cli_files) == 1, result.output
        cli_bytes = cli_files[0].read_bytes()

        # UI 侧：同一条共享链（streamlit_app._render_report_section 内部就是这个调用）
        config = ConfigManager(config_file).load(validate=False)
        with CacheManager(db_path=config.cache.db_path) as cache_manager:
            ui_content, analysis = render_single_report(
                cache_manager, TASK_ID, ReportFormat(fmt_value)
            )

        assert ui_content.encode("utf-8") == cli_bytes
        assert has_analysis(analysis)

    def test_missing_task_raises_lookup_error(self, seeded_cache):
        with (
            CacheManager(db_path=seeded_cache) as cache_manager,
            pytest.raises(LookupError, match="不在缓存"),
        ):
            render_single_report(cache_manager, 99999999, ReportFormat.MARKDOWN)


class TestNamingSemantics:
    """无分析产物 ⇒ basic 另名（CLI 与 UI 同名规则，同源于 single_stem）。"""

    def test_stem_with_analysis(self):
        assert single_stem(ANALYSIS, TASK_ID) == f"task_{TASK_ID}_report"

    def test_stem_without_analysis(self):
        assert single_stem({}, TASK_ID) == f"task_{TASK_ID}_basic_report"
        assert single_stem({"root_causes": []}, TASK_ID) == f"task_{TASK_ID}_basic_report"

    def test_analysis_kwargs_truthy_filter(self):
        kwargs = analysis_kwargs({**ANALYSIS, "violations": [], "code_change_analysis": None})
        assert "violations" not in kwargs  # 空列表被 truthy 过滤
        assert "code_change_analysis" not in kwargs
        assert kwargs["labels"] == ANALYSIS["labels"]


class TestJsonPayloadIntegrity:
    """JSON 格式与 markdown 同源同 payload（格式只换渲染层）。"""

    def test_json_payload_has_task_fields(self, seeded_cache, frozen_timestamp):
        with CacheManager(db_path=seeded_cache) as cache_manager:
            content, _ = render_single_report(cache_manager, TASK_ID, ReportFormat.JSON)
        payload = json.loads(content)
        assert payload["task_data"]["task_id"] == TASK_ID
