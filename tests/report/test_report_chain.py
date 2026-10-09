"""analyze→report 链路行为锁（#67 AC3 双向锁，design.md §5 行为矩阵）。

用真实 CacheManager（tmp_path）+ CliRunner 走 CLI 子命令，锁的是**用户可见契约**：

- analyze 后（pipeline 写侧以 save_analysis 直接模拟，避免真跑 LLM）：
  report generate 渲染出分析节（标签/根因），文件名 task_<TID>_report.md，exit 0；
- 未 analyze：仅基本信息，task_<TID>_basic_report.md 另名落盘，**exit 1**，
  且 task_<TID>_report.md 不得被产出（同目录不覆盖，#67 最尖锐的一条）。

这两条是双向锁：写侧接通前第二条永远红（覆盖回归），接通后第一条才可能绿。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from typer.testing import CliRunner

from src.cache import CacheManager
from src.cli.main import app

if TYPE_CHECKING:
    from pathlib import Path

TASK_ID = 50001

TASK_DATA = {
    "task_id": TASK_ID,
    "title": "CLI链路测试任务",
    "description": "用于analyze→report链路行为锁",
    "status": "resolved",
    "priority": "high",
    "create_time": "2024-07-01T10:00:00",
    "resolve_time": "2024-07-01T14:00:00",
}

ANALYSIS = {
    "labels": [{"name": "系统稳定性", "confidence": 0.85}],
    "root_causes": [{"description": "处理请求时未检查空值", "confidence": 0.9}],
    "improvements": [{"action": "补空值校验"}],
}


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def env(tmp_path: Path):
    """tmp 缓存库 + 指向它的配置文件；返回 (config_path, cache, out_dir)。"""
    db_path = tmp_path / "cache.db"
    with CacheManager(db_path=db_path, ttl=3600) as manager:
        manager.save_task(TASK_ID, TASK_DATA)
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
  db_path: "{str(db_path).replace(chr(92), "/")}"
  ttl: 3600
  enabled: true
output:
  directory: "{str(tmp_path / "output").replace(chr(92), "/")}"
""",
            encoding="utf-8",
        )
        yield config_path, manager, tmp_path / "out"


class TestReportChain:
    def test_after_analyze_renders_analysis_exit_0(self, runner: CliRunner, env) -> None:
        """AC3 正向：analyze 后 report 必须渲染出分析节（红→绿的主锁）。"""
        config_path, cache, out_dir = env
        # 模拟 pipeline 写侧（analyze 完成后的库内状态）
        cache.save_analysis(TASK_ID, ANALYSIS)

        result = runner.invoke(
            app,
            ["report", "generate", str(TASK_ID), "-o", str(out_dir), "--config", str(config_path)],
        )

        assert result.exit_code == 0, result.output
        report_file = out_dir / f"task_{TASK_ID}_report.md"
        assert report_file.exists(), result.output
        content = report_file.read_text(encoding="utf-8")
        assert "系统稳定性" in content  # 标签渲染出来了
        assert "未检查空值" in content  # 根因渲染出来了

    def test_without_analyze_basic_only_exit_1_no_overwrite(self, runner: CliRunner, env) -> None:
        """AC3 反向 + AC2：未 analyze ⇒ basic 另名落盘 + exit 1，不产出成品名文件。"""
        config_path, cache, out_dir = env

        result = runner.invoke(
            app,
            ["report", "generate", str(TASK_ID), "-o", str(out_dir), "--config", str(config_path)],
        )

        assert result.exit_code == 1, result.output
        assert f"task_{TASK_ID}_report.md" not in [p.name for p in out_dir.glob("*")]
        basic = out_dir / f"task_{TASK_ID}_basic_report.md"
        assert basic.exists()

    def test_same_dir_no_overwrite_after_chain(self, runner: CliRunner, env) -> None:
        """#67 最尖锐场景：analyze -o 与 report -o 同目录，成品不被基本信息版覆盖。"""
        config_path, cache, out_dir = env
        # 先模拟 analyze 的落盘产物（-o DIR ⇒ task_<TID>_report.md）
        out_dir.mkdir(parents=True, exist_ok=True)
        analyze_product = out_dir / f"task_{TASK_ID}_report.md"
        analyze_product.write_text("analyze 的分析报告（5392 字节量级）", encoding="utf-8")
        # 再模拟 pipeline 落库
        cache.save_analysis(TASK_ID, ANALYSIS)

        result = runner.invoke(
            app,
            ["report", "generate", str(TASK_ID), "-o", str(out_dir), "--config", str(config_path)],
        )

        assert result.exit_code == 0, result.output
        # 同名文件被重新渲染成分析版，而不是被覆盖成 854 字节基本信息版
        content = analyze_product.read_text(encoding="utf-8")
        assert "未检查空值" in content
