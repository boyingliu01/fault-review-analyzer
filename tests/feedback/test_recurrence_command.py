"""recurrence CLI 命令行为锁（#17：检测 + 落盘 + 通知）。

用真实 CacheManager（tmp_path）+ CliRunner，锁用户可见契约：
- 相似任务 ≥2 ⇒ 检出复发模式、落盘 JSON、exit 0；
- webhook 经 --webhook-url 触达（httpx 被替身拦下断言 payload）；
- 缓存空 ⇒ 黄色提示 + exit 1。
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from typer.testing import CliRunner

from src.cache import CacheManager
from src.cli.main import app

if TYPE_CHECKING:
    from pathlib import Path

SIMILAR_TITLE = "缓存击穿导致数据库连接池耗尽"
UNRELATED_TITLE = "前端页面按钮样式错位"


def _task(task_id: int, title: str, description: str) -> dict:
    return {
        "task_id": task_id,
        "title": title,
        "description": description,
        "status": "resolved",
        "priority": "high",
        "create_time": "2026-10-01T10:00:00",
        "resolve_time": "2026-10-01T14:00:00",
    }


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def config_file(tmp_path: Path):
    """tmp 缓存库（两相似 + 一无关任务）+ 指向它的配置文件。"""
    db_path = tmp_path / "cache.db"
    with CacheManager(db_path=db_path, ttl=3600) as manager:
        manager.save_task(7001, _task(7001, SIMILAR_TITLE, "连接池耗尽"))
        manager.save_task(7002, _task(7002, SIMILAR_TITLE, "连接池耗尽"))
        manager.save_task(7003, _task(7003, UNRELATED_TITLE, "样式回归"))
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
  db_path: "{db_path.as_posix()}"
  ttl: 3600
  enabled: true
""",
        encoding="utf-8",
    )
    return config_path


class TestDetectCommand:
    def test_detects_pattern_and_saves_json(self, runner, config_file, tmp_path):
        out_dir = tmp_path / "out"
        result = runner.invoke(
            app,
            ["recurrence", "detect", "--config", str(config_file), "--output", str(out_dir)],
        )
        assert result.exit_code == 0, result.output

        out_files = list(out_dir.glob("recurrence_patterns_*.json"))
        assert len(out_files) == 1
        payload = json.loads(out_files[0].read_text(encoding="utf-8"))
        assert payload["scanned_tasks"] == 3
        assert payload["total"] >= 1
        # 相似簇必须关联到两相似单，无关单不入族
        cluster_members = [p["task_ids"] for p in payload["patterns"]]
        assert any({"7001", "7002"} <= set(members) for members in cluster_members)
        assert not any("7003" in members for members in cluster_members)

    def test_webhook_url_forwarded(self, runner, config_file, tmp_path, monkeypatch):
        received: list[dict] = []
        monkeypatch.setattr(
            "src.cli.commands.recurrence.notify_recurrences",
            lambda _patterns, webhook_url=None, **_k: received.append(
                {"n": len(_patterns), "url": webhook_url}
            ),
        )
        result = runner.invoke(
            app,
            [
                "recurrence",
                "detect",
                "--config",
                str(config_file),
                "--output",
                str(tmp_path / "out2"),
                "--webhook-url",
                "https://example.test/hook",
            ],
        )
        assert result.exit_code == 0, result.output
        assert received and received[0]["url"] == "https://example.test/hook"
        assert received[0]["n"] >= 1

    def test_env_webhook_fallback(self, runner, config_file, tmp_path, monkeypatch):
        received: list[dict] = []
        monkeypatch.setattr(
            "src.cli.commands.recurrence.notify_recurrences",
            lambda _patterns, webhook_url=None, **_k: received.append(webhook_url),
        )
        monkeypatch.setenv("RECURRENCE_WEBHOOK_URL", "https://env.example.test/hook")
        result = runner.invoke(
            app,
            [
                "recurrence",
                "detect",
                "--config",
                str(config_file),
                "--output",
                str(tmp_path / "o3"),
            ],
        )
        assert result.exit_code == 0, result.output
        assert received == ["https://env.example.test/hook"]

    def test_no_patterns_exits_2(self, runner, tmp_path):
        """退出码语义：正常执行但未检出 ⇒ 2（非错误，供 CI 区分）。"""
        db_path = tmp_path / "nocluster.db"
        with CacheManager(db_path=db_path, ttl=3600) as manager:
            manager.save_task(8001, _task(8001, "前端页面按钮样式错位", "样式回归"))
            manager.save_task(8002, _task(8002, "登录失败次数过多被锁定", "风控策略"))
        config_path = tmp_path / "cfg2.yaml"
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
  db_path: "{db_path.as_posix()}"
  ttl: 3600
  enabled: true
""",
            encoding="utf-8",
        )
        result = runner.invoke(
            app,
            [
                "recurrence",
                "detect",
                "--config",
                str(config_path),
                "--output",
                str(tmp_path / "o4"),
            ],
        )
        assert result.exit_code == 2
        assert "未发现复发模式" in result.output

    def test_invalid_threshold_rejected(self, runner, config_file, tmp_path):
        result = runner.invoke(
            app,
            ["recurrence", "detect", "--threshold", "1.5", "--config", str(config_file)],
        )
        assert result.exit_code != 0
        assert "0-1" in result.output

    def test_empty_cache_exits_1(self, runner, tmp_path):
        db_path = tmp_path / "empty.db"
        with CacheManager(db_path=db_path, ttl=3600):
            pass
        config_path = tmp_path / "cfg.yaml"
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
  db_path: "{db_path.as_posix()}"
  ttl: 3600
  enabled: true
""",
            encoding="utf-8",
        )
        result = runner.invoke(app, ["recurrence", "detect", "--config", str(config_path)])
        assert result.exit_code == 1
        assert "缓存中没有任务数据" in result.output


class TestExitZeroFlag:
    def test_exit_zero_on_no_patterns(self, runner, tmp_path):
        db_path = tmp_path / "nocluster2.db"
        with CacheManager(db_path=db_path, ttl=3600) as manager:
            manager.save_task(8101, _task(8101, "前端页面按钮样式错位", "样式回归"))
            manager.save_task(8102, _task(8102, "登录失败次数过多被锁定", "风控策略"))
        config_path = tmp_path / "cfg3.yaml"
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
  db_path: "{db_path.as_posix()}"
  ttl: 3600
  enabled: true
""",
            encoding="utf-8",
        )
        result = runner.invoke(
            app,
            [
                "recurrence",
                "detect",
                "--config",
                str(config_path),
                "--output",
                str(tmp_path / "o5"),
                "--exit-zero-on-no-patterns",
            ],
        )
        assert result.exit_code == 0
