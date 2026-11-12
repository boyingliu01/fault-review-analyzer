"""AC-16 / AC-9：单号级锁的创建、陈旧判定、归属与幂等释放。"""

from __future__ import annotations

import json
import os
import re
import socket
from dataclasses import FrozenInstanceError
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from src.publish.lock import LockState, TaskLock

BJ = timezone(timedelta(hours=8))
FIXED = datetime(2026, 11, 3, 12, 0, 0, tzinfo=BJ)
HEX32 = "0123456789abcdef0123456789abcdef"


def _clock() -> datetime:
    return FIXED


def _ts(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def _write_lock(root: Path, task_no: str = "123", **overrides: Any) -> Path:
    path = root / f"{task_no}.lock"
    payload: dict[str, Any] = {
        "pid": 4242,
        "host": "host-a",
        "ts": _ts(FIXED),
        "lock_id": HEX32,
    }
    payload.update(overrides)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


# @test REQ-5
class TestAcquireFree:
    def test_creates_lock_with_contract_content(self, tmp_path: Path) -> None:
        lock = TaskLock(tmp_path, clock=_clock)
        state = lock.acquire("00123")
        assert state.state == "free"
        path = tmp_path / "123.lock"
        assert path.is_file()
        data = json.loads(path.read_text(encoding="utf-8"))
        assert set(data) == {"pid", "host", "ts", "lock_id"}
        assert data["pid"] == os.getpid()
        assert data["host"] == socket.gethostname()
        assert data["ts"] == _ts(FIXED)
        assert re.fullmatch(r"[0-9a-f]{32}", data["lock_id"])
        lock.release()

    def test_creates_nested_root(self, tmp_path: Path) -> None:
        lock = TaskLock(tmp_path / "a" / "b", clock=_clock)
        assert lock.acquire("123").state == "free"
        lock.release()

    def test_non_beijing_clock_is_normalized_before_write(self, tmp_path: Path) -> None:
        def utc_clock() -> datetime:
            return datetime(2026, 11, 3, 4, 0, 0, tzinfo=timezone.utc)

        lock = TaskLock(tmp_path, clock=utc_clock)
        assert lock.acquire("123").state == "free"
        data = json.loads((tmp_path / "123.lock").read_text(encoding="utf-8"))
        assert data["ts"] == "2026-11-03T12:00:00+08:00"
        seen = TaskLock(tmp_path, clock=utc_clock).acquire("123")
        assert seen.state == "held"
        assert seen.holder.endswith(",2026-11-03T12:00:00+08:00")
        lock.release()

    def test_uncertain_marker_does_not_block_lock(self, tmp_path: Path) -> None:
        (tmp_path / "123.uncertain").write_text("", encoding="utf-8")
        lock = TaskLock(tmp_path, clock=_clock)
        assert lock.acquire("123").state == "free"
        lock.release()

    def test_instance_can_be_reused_after_release(self, tmp_path: Path) -> None:
        lock = TaskLock(tmp_path, clock=_clock)
        assert lock.acquire("123").state == "free"
        assert lock.release() is True
        assert lock.acquire("456").state == "free"
        assert (tmp_path / "456.lock").is_file()
        assert lock.release() is True
        assert not (tmp_path / "456.lock").exists()

    def test_second_acquire_without_release_is_error(self, tmp_path: Path) -> None:
        lock = TaskLock(tmp_path, clock=_clock)
        assert lock.acquire("123").state == "free"
        assert lock.acquire("456").state == "error"
        # 原锁仍属本实例，release 必须仍能删掉它（不能因二次 acquire 变成无主文件）。
        assert lock.release() is True
        assert not (tmp_path / "123.lock").exists()

    def test_release_removes_own_lock(self, tmp_path: Path) -> None:
        lock = TaskLock(tmp_path, clock=_clock)
        lock.acquire("123")
        assert lock.release() is True
        assert not (tmp_path / "123.lock").exists()

    def test_release_is_idempotent(self, tmp_path: Path) -> None:
        lock = TaskLock(tmp_path, clock=_clock)
        lock.acquire("123")
        assert lock.release() is True
        assert lock.release() is True
        assert not (tmp_path / "123.lock").exists()

    def test_keep_survives_release(self, tmp_path: Path) -> None:
        lock = TaskLock(tmp_path, clock=_clock)
        lock.acquire("123")
        lock.keep()
        assert lock.release() is True
        assert (tmp_path / "123.lock").exists()


class TestHeld:
    def test_second_acquire_is_held(self, tmp_path: Path) -> None:
        first = TaskLock(tmp_path, clock=_clock)
        first.acquire("123")
        second = TaskLock(tmp_path, clock=_clock)
        state = second.acquire("123")
        assert state.state == "held"
        assert state.stale is False
        assert state.holder == (f"{os.getpid()},{socket.gethostname()},2026-11-03T12:00:00+08:00")
        assert state.raw
        first.release()

    @pytest.mark.parametrize(
        ("offset", "stale"),
        [
            (timedelta(seconds=1799), False),
            (timedelta(seconds=1800), True),
            (timedelta(seconds=3600), True),
            (timedelta(seconds=-60), False),
        ],
    )
    def test_stale_boundary(self, tmp_path: Path, offset: timedelta, stale: bool) -> None:
        _write_lock(tmp_path, ts=_ts(FIXED - offset))
        state = TaskLock(tmp_path, clock=_clock).acquire("123")
        assert state.state == "held"
        assert state.stale is stale
        assert (tmp_path / "123.lock").exists()

    def test_naive_clock_does_not_crash_on_inspect(self, tmp_path: Path) -> None:
        _write_lock(tmp_path)
        lock = TaskLock(tmp_path, clock=lambda: datetime(2026, 11, 3, 12, 0, 0))
        state = lock.acquire("123")
        assert state.state == "held"

    @pytest.mark.parametrize(
        "overrides",
        [
            {"ts": "2026-11-03T12:00:00Z"},
            {"ts": "2026-11-03T12:00:00.000+08:00"},
            {"ts": "not-a-time"},
            {"lock_id": HEX32.upper()},
            {"lock_id": "abc"},
            {"pid": 0},
            {"pid": -1},
            {"pid": "4242"},
            {"host": ""},
            {"host": 7},
        ],
    )
    def test_invalid_content_is_held_but_never_stale(
        self, tmp_path: Path, overrides: dict[str, Any]
    ) -> None:
        _write_lock(tmp_path, **overrides)
        state = TaskLock(tmp_path, clock=_clock).acquire("123")
        assert state.state == "held"
        assert state.stale is False
        assert state.holder == "<unreadable>"
        assert (tmp_path / "123.lock").exists()

    def test_malformed_json_is_unreadable(self, tmp_path: Path) -> None:
        path = tmp_path / "123.lock"
        path.write_text('{"pid": 1', encoding="utf-8")
        state = TaskLock(tmp_path, clock=_clock).acquire("123")
        assert state.state == "held"
        assert state.holder == "<unreadable>"
        assert state.raw == '{"pid": 1'

    def test_empty_file_is_unreadable(self, tmp_path: Path) -> None:
        (tmp_path / "123.lock").write_text("", encoding="utf-8")
        state = TaskLock(tmp_path, clock=_clock).acquire("123")
        assert state.state == "held"
        assert state.holder == "<unreadable>"

    def test_holder_strips_control_characters(self, tmp_path: Path) -> None:
        _write_lock(tmp_path, host="host\nwith\ttabs")
        state = TaskLock(tmp_path, clock=_clock).acquire("123")
        assert state.holder == "4242,host with tabs,2026-11-03T12:00:00+08:00"


class TestErrors:
    def test_uncreatable_root_is_error(self, tmp_path: Path) -> None:
        blocked = tmp_path / "blocked"
        blocked.write_text("x", encoding="utf-8")
        state = TaskLock(blocked, clock=_clock).acquire("123")
        assert state.state == "error"
        assert state.error

    def test_open_failure_is_error(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        def _boom(*args: Any, **kwargs: Any) -> int:
            raise OSError("denied")

        monkeypatch.setattr("src.publish.lock.os.open", _boom)
        state = TaskLock(tmp_path, clock=_clock).acquire("123")
        assert state.state == "error"

    def test_short_write_self_deletes_and_reports_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        lock = TaskLock(tmp_path, clock=_clock)

        def _zero(*args: Any, **kwargs: Any) -> int:
            return 0

        monkeypatch.setattr("src.publish.lock.os.write", _zero)
        state = lock.acquire("123")
        assert state.state == "error"
        assert not (tmp_path / "123.lock").exists()
        assert lock.release() is True

    def test_write_exception_self_deletes(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        lock = TaskLock(tmp_path, clock=_clock)

        def _boom(*args: Any, **kwargs: Any) -> int:
            raise OSError("disk full")

        monkeypatch.setattr("src.publish.lock.os.write", _boom)
        state = lock.acquire("123")
        assert state.state == "error"
        assert not (tmp_path / "123.lock").exists()

    def test_transient_fstat_failure_still_self_deletes(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        lock = TaskLock(tmp_path, clock=_clock)
        real_fstat = os.fstat
        calls = {"n": 0}

        def _flaky(fd: int) -> os.stat_result:
            calls["n"] += 1
            if calls["n"] == 1:
                raise OSError("transient")
            return real_fstat(fd)

        def _zero(*args: Any, **kwargs: Any) -> int:
            return 0

        monkeypatch.setattr("src.publish.lock.os.fstat", _flaky)
        monkeypatch.setattr("src.publish.lock.os.write", _zero)
        state = lock.acquire("123")
        assert state.state == "error"
        assert calls["n"] >= 2
        assert not (tmp_path / "123.lock").exists()

    def test_self_delete_failure_is_not_reported_as_released(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        lock = TaskLock(tmp_path, clock=_clock)
        real_unlink = Path.unlink

        def _write_boom(*args: Any, **kwargs: Any) -> int:
            raise OSError("disk full")

        def _unlink_boom(self: Path, *args: Any, **kwargs: Any) -> None:
            raise OSError("busy")

        monkeypatch.setattr("src.publish.lock.os.write", _write_boom)
        monkeypatch.setattr(Path, "unlink", _unlink_boom)
        state = lock.acquire("123")
        assert state.state == "error"
        assert (tmp_path / "123.lock").exists()
        monkeypatch.setattr(Path, "unlink", real_unlink)
        # 文件还在且内容不可读 ⇒ release 不能报 True（"没删掉"不得说成"已释放"）。
        assert lock.release() is False


class TestReleaseOwnership:
    def test_foreign_lock_is_not_deleted(self, tmp_path: Path) -> None:
        """归属不符 ⇒ 不删，且必须报 False（"没删掉"不能报成"已释放"）。"""
        lock = TaskLock(tmp_path, clock=_clock)
        lock.acquire("123")
        path = tmp_path / "123.lock"
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["lock_id"] = "f" * 32
        path.write_text(json.dumps(payload), encoding="utf-8")
        assert lock.release() is False
        assert path.exists()

    def test_unreadable_lock_is_not_deleted(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        lock = TaskLock(tmp_path, clock=_clock)
        lock.acquire("123")
        path = tmp_path / "123.lock"

        def _boom(self: Path) -> bytes:
            raise OSError("denied")

        monkeypatch.setattr(Path, "read_bytes", _boom)
        assert lock.release() is False
        assert path.exists()

    def test_externally_removed_lock_reports_released(self, tmp_path: Path) -> None:
        lock = TaskLock(tmp_path, clock=_clock)
        lock.acquire("123")
        (tmp_path / "123.lock").unlink()
        # 文件已不存在 ⇒ 本进程无残留，必须报 True 而不是"锁文件仍在"。
        assert lock.release() is True

    def test_release_retries_after_unlink_failure(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        lock = TaskLock(tmp_path, clock=_clock)
        lock.acquire("123")
        path = tmp_path / "123.lock"
        real_unlink = Path.unlink
        state = {"fail": True}

        def _flaky(self: Path, *args: Any, **kwargs: Any) -> None:
            if state["fail"]:
                state["fail"] = False
                raise OSError("busy")
            real_unlink(self, *args, **kwargs)

        monkeypatch.setattr(Path, "unlink", _flaky)
        assert lock.release() is False
        assert path.exists()
        assert lock.release() is True
        assert not path.exists()


def test_lock_state_is_frozen_dataclass() -> None:
    state = LockState(state="free")
    assert state.stale is False
    assert state.holder == ""
    with pytest.raises(FrozenInstanceError):
        state.state = "held"  # type: ignore[misc]
