"""notifier 行为锁（#17 AC3：Webhook / 日志）。

纪律：通知是尽力而为——webhook 失败只记日志不抛出，绝不把主流程变红。
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from loguru import logger

from src.feedback.models import RecurrencePattern
from src.feedback.notifier import (
    log_notification,
    notify_recurrences,
    send_webhook_notification,
)


def _pattern(name: str = "缓存击穿-DB过载", count: int = 3) -> RecurrencePattern:
    return RecurrencePattern(
        pattern_id="fp-test",
        name=name,
        keywords=["缓存", "DB", "过载"],
        task_ids=["1001", "1002", "1003"],
        occurrence_count=count,
    )


class TestLogNotification:
    def test_logs_warning_per_pattern(self):
        records: list[str] = []
        handler_id = logger.add(records.append, level="WARNING")
        try:
            log_notification([_pattern()])
        finally:
            logger.remove(handler_id)
        assert any("复发模式告警" in r and "缓存击穿-DB过载" in r for r in records)

    def test_empty_patterns_silent(self):
        records: list[str] = []
        handler_id = logger.add(records.append, level="WARNING")
        try:
            log_notification([])
        finally:
            logger.remove(handler_id)
        assert not any("复发模式告警" in r for r in records)


class FakeResponse:
    def __init__(self, status_code: int) -> None:
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class TestWebhook:
    def test_success_posts_pattern_payload(self, monkeypatch):
        captured: dict[str, Any] = {}

        def fake_post(url, content=None, headers=None, timeout=None):
            captured["url"] = url
            captured["payload"] = json.loads(content)
            return FakeResponse(200)

        monkeypatch.setattr("src.feedback.notifier.httpx.post", fake_post)
        sent = send_webhook_notification([_pattern()], "https://example.test/hook")

        assert [p.name for p in sent] == ["缓存击穿-DB过载"]
        assert captured["url"] == "https://example.test/hook"
        assert captured["payload"]["type"] == "recurrence_patterns"
        assert captured["payload"]["total"] == 1
        assert captured["payload"]["patterns"][0]["name"] == "缓存击穿-DB过载"

    def test_http_error_returns_false_not_raise(self, monkeypatch):
        """5xx 走 httpx.HTTPStatusError（httpx.HTTPError 子类）⇒ 被收窄的捕获面接住。"""
        import httpx

        def _raise_500(*_a: object, **_k: object) -> FakeResponse:
            resp = FakeResponse(500)
            resp.raise_for_status = lambda: (_ for _ in ()).throw(
                httpx.HTTPStatusError("server error", request=None, response=None)  # type: ignore[arg-type]
            )
            return resp

        monkeypatch.setattr("src.feedback.notifier.httpx.post", _raise_500)
        assert send_webhook_notification([_pattern()], "https://example.test/hook") == []

    def test_programming_error_not_swallowed(self, monkeypatch):
        """编程错误（非通知路径异常）必须穿透——吞掉会把 bug 伪装成 webhook 挂了。"""

        def boom(*_a: object, **_k: object) -> FakeResponse:
            raise AttributeError("bug in payload building")

        monkeypatch.setattr("src.feedback.notifier.httpx.post", boom)
        with pytest.raises(AttributeError):
            send_webhook_notification([_pattern()], "https://example.test/hook")

    def test_network_error_returns_false_not_raise(self, monkeypatch):
        def boom(*a: Any, **k: Any) -> None:
            raise ConnectionError("network down")

        monkeypatch.setattr("src.feedback.notifier.httpx.post", boom)
        assert send_webhook_notification([_pattern()], "https://example.test/hook") == []

    def test_empty_url_skipped(self):
        assert send_webhook_notification([_pattern()], "") == []

    def test_debounce_blocks_second_send_within_window(self, tmp_path, monkeypatch):
        state_file = tmp_path / ".state.json"
        calls: list[int] = []

        def fake_post(*_a: object, **_k: object) -> FakeResponse:
            calls.append(1)
            return FakeResponse(200)

        monkeypatch.setattr("src.feedback.notifier.httpx.post", fake_post)
        first = send_webhook_notification(
            [_pattern()], "https://example.test/hook", debounce_state_file=state_file
        )
        second = send_webhook_notification(
            [_pattern()], "https://example.test/hook", debounce_state_file=state_file
        )
        assert len(first) == 1
        assert second == []  # 窗口内被防抖
        assert len(calls) == 1
        assert state_file.exists()

    def test_debounce_failed_send_does_not_arm(self, tmp_path, monkeypatch):
        """推送失败不写防抖时间戳——下次运行仍会重试。"""
        import httpx

        state_file = tmp_path / ".state.json"

        def _raise_500(*_a: object, **_k: object) -> FakeResponse:
            resp = FakeResponse(500)
            resp.raise_for_status = lambda: (_ for _ in ()).throw(
                httpx.HTTPStatusError("server error", request=None, response=None)  # type: ignore[arg-type]
            )
            return resp

        monkeypatch.setattr("src.feedback.notifier.httpx.post", _raise_500)
        send_webhook_notification(
            [_pattern()], "https://example.test/hook", debounce_state_file=state_file
        )
        assert (
            send_webhook_notification(
                [_pattern()], "https://example.test/hook", debounce_state_file=state_file
            )
            == []
        )  # 仍会尝试（虽然又失败）——防抖未被失败武装
        assert not state_file.exists()

    def test_debounce_zero_window_disables(self, tmp_path, monkeypatch):
        state_file = tmp_path / ".state.json"
        calls: list[int] = []

        def fake_post(*_a: object, **_k: object) -> FakeResponse:
            calls.append(1)
            return FakeResponse(200)

        monkeypatch.setattr("src.feedback.notifier.httpx.post", fake_post)
        for _ in range(2):
            send_webhook_notification(
                [_pattern()],
                "https://example.test/hook",
                debounce_state_file=state_file,
                debounce_minutes=0,
            )
        assert len(calls) == 2


class TestNotifyRecurrences:
    def test_webhook_url_triggers_both_channels(self, monkeypatch):
        records: list[str] = []
        handler_id = logger.add(records.append, level="WARNING")
        called: list[str] = []

        def fake_send(patterns: object, url: str, **_k: object) -> list:
            called.append(url)
            return []

        monkeypatch.setattr("src.feedback.notifier.send_webhook_notification", fake_send)
        try:
            notify_recurrences([_pattern()], "https://example.test/hook")
        finally:
            logger.remove(handler_id)
        assert called == ["https://example.test/hook"]
        assert any("复发模式告警" in r for r in records)

    def test_no_url_log_only(self, monkeypatch):
        called: list[str] = []

        def fake_send(patterns: object, url: str, **_k: object) -> list:
            called.append(url)
            return []

        monkeypatch.setattr("src.feedback.notifier.send_webhook_notification", fake_send)
        notify_recurrences([_pattern()], None)
        assert called == []


class TestWebhookTimeoutEnv:
    def test_timeout_from_env(self, monkeypatch):
        import importlib

        monkeypatch.setenv("RECURRENCE_WEBHOOK_TIMEOUT", "3.5")
        import src.feedback.notifier as notifier

        importlib.reload(notifier)
        try:
            assert notifier._WEBHOOK_TIMEOUT_SECONDS == 3.5
        finally:
            importlib.reload(notifier)  # 恢复环境默认，避免污染其他测试
