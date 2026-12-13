"""R4 第 8 步：锁、锁内重跑、写前权限复查、写分级与 AC-17 不确定态。"""

from __future__ import annotations

import json
from datetime import timedelta
from typing import TYPE_CHECKING, Any, cast

import pytest

from src.publish.lock import LockState
from src.publish.models import Action, Reason, WriteResult
from src.publish.runner import orchestrate
from tests.publish.conftest import (
    FIXED,
    FakeCloud,
    audit_records,
    clock,
    domestic_fail,
    domestic_ok,
    inter_fail,
    inter_ok,
    perm_fail,
    perm_ok,
    write_artifact,
)

if TYPE_CHECKING:
    from pathlib import Path

    from src.publish.cloud import PublishCloud

ALLOW = {"DEVCLOUD_ACCESS_TOKEN": "token", "DEVCLOUD_WRITEBACK_ALLOW": "1"}
UNSET = object()


def _empty(n: int) -> list[Any]:
    return [domestic_ok() for _ in range(n)]


async def _apply(tmp_path: Path, cloud: Any = UNSET, **overrides: Any):
    write_artifact(tmp_path)
    params: dict[str, Any] = {
        "task_arg": "123",
        "user_id_arg": "7",
        "apply": True,
        "dry_run_flag": False,
        "output_root": tmp_path / "output",
        "lock_root": tmp_path / "locks",
        "audit_root": tmp_path / "audit",
        "clock": clock,
        "env": ALLOW,
        "cloud": FakeCloud(
            domestic=_empty(6),
            international=[inter_ok(), inter_ok()],
            permission=[perm_ok(), perm_ok()],
        )
        if cloud is UNSET
        else cloud,
    }
    params.update(overrides)
    return await orchestrate(**params)


def _write_lock(
    tmp_path: Path, *, content: dict[str, Any] | None = None, raw: str | None = None
) -> Path:
    root = tmp_path / "locks"
    root.mkdir(parents=True, exist_ok=True)
    path = root / "123.lock"
    if raw is not None:
        path.write_text(raw, encoding="utf-8")
    else:
        path.write_text(
            json.dumps(
                content
                or {
                    "pid": 4242,
                    "host": "host-a",
                    "ts": FIXED.isoformat(timespec="seconds"),
                    "lock_id": "0123456789abcdef0123456789abcdef",
                }
            ),
            encoding="utf-8",
        )
    return path


# @test REQ-7
class TestSuccess:
    async def test_writes_once_and_releases_lock(self, tmp_path: Path) -> None:
        cloud = FakeCloud(
            domestic=_empty(6),
            international=[inter_ok(), inter_ok()],
            permission=[perm_ok(), perm_ok()],
        )
        result = await _apply(tmp_path, cloud)
        assert result.exit_code == 0
        assert result.action == Action.WRITE
        assert result.reason == Reason.NONE
        assert result.step == "8"
        assert result.stdout_lines == [
            f"已写入：task_id=123 role=dev chars={result.conclusion_chars} "
            f"sha256={result.conclusion_sha256}"
        ]
        assert len(cloud.write_calls) == 1
        sent = cloud.write_calls[0]
        assert sent["task_id"] == 123
        assert sent["user_id"] == 7
        assert sent["conclusion"].startswith("【本结论由 AI 生成")
        assert not (tmp_path / "locks" / "123.lock").exists()
        record = audit_records(tmp_path / "audit")[-1]
        assert record["action"] == "write"
        assert record["reason"] == "none"
        assert record["message"] is None
        assert record["http_status"] == 200
        assert record["business_code"] == "0"

    async def test_request_counts(self, tmp_path: Path) -> None:
        cloud = FakeCloud(
            domestic=_empty(6),
            international=[inter_ok(), inter_ok()],
            permission=[perm_ok(), perm_ok()],
        )
        await _apply(tmp_path, cloud)
        assert cloud.token_calls == 1
        assert len(cloud.domestic_calls) == 6
        assert len(cloud.international_calls) == 2
        assert len(cloud.permission_calls) == 2
        assert len(cloud.write_calls) == 1


class TestLockInRerun:
    async def test_confirmed_after_lock_refuses_write(self, tmp_path: Path) -> None:
        cloud = FakeCloud(
            domestic=[*_empty(3), domestic_ok(), domestic_ok(None, "1"), domestic_ok()],
            international=[inter_ok()],
            permission=[perm_ok()],
        )
        result = await _apply(tmp_path, cloud)
        assert result.exit_code == 3
        assert result.reason == Reason.CONFIRMED
        assert result.step == "8"
        assert cloud.write_calls == []
        assert cloud.international_calls == ["123"]
        record = audit_records(tmp_path / "audit")[-1]
        assert record["step"] == "8"
        assert record["message"] == "已确认 source=adAnalysis.test isConfirm=1"

    async def test_existing_conclusion_after_lock(self, tmp_path: Path) -> None:
        cloud = FakeCloud(
            domestic=[*_empty(3), domestic_ok("人工结论"), domestic_ok(), domestic_ok()],
            international=[inter_ok()],
            permission=[perm_ok()],
        )
        result = await _apply(tmp_path, cloud)
        assert result.reason == Reason.EXISTING_CONCLUSION
        assert result.message == "已有结论 source=adAnalysis.dev"
        assert result.step == "8"
        assert cloud.write_calls == []

    async def test_reread_failure_after_lock(self, tmp_path: Path) -> None:
        cloud = FakeCloud(
            domestic=[
                *_empty(3),
                domestic_fail(Reason.HTTP_ERROR, status=500),
                domestic_ok(),
                domestic_ok(),
            ],
            international=[inter_ok()],
            permission=[perm_ok()],
        )
        result = await _apply(tmp_path, cloud)
        assert result.exit_code == 1
        assert result.reason == Reason.HTTP_ERROR
        assert result.step == "8"
        assert cloud.write_calls == []

    async def test_international_conclusion_after_lock(self, tmp_path: Path) -> None:
        cloud = FakeCloud(
            domestic=_empty(6),
            international=[inter_ok(), inter_ok({"dev": None, "test": "国际结论", "mgr": None})],
            permission=[perm_ok()],
        )
        result = await _apply(tmp_path, cloud)
        assert result.reason == Reason.EXISTING_CONCLUSION
        assert result.message == "已有结论 source=inter-analysis.test"
        assert result.step == "8"
        assert cloud.write_calls == []

    async def test_international_unavailable_after_lock(self, tmp_path: Path) -> None:
        cloud = FakeCloud(
            domestic=_empty(6),
            international=[inter_ok(), inter_fail(status=503)],
            permission=[perm_ok()],
        )
        result = await _apply(tmp_path, cloud)
        assert result.exit_code == 3
        assert result.reason == Reason.INTER_UNAVAILABLE
        assert result.step == "8"
        assert cloud.write_calls == []

    async def test_permission_recheck_failure(self, tmp_path: Path) -> None:
        cloud = FakeCloud(
            domestic=_empty(6),
            international=[inter_ok(), inter_ok()],
            permission=[perm_ok(), perm_fail(detail="权限不足")],
        )
        result = await _apply(tmp_path, cloud)
        assert result.exit_code == 1
        assert result.reason == Reason.PERMISSION_DENIED
        assert result.step == "8"
        assert result.message == "source=task-analysis-priv；权限不足"
        assert cloud.write_calls == []


class TestWriteMapping:
    async def test_401(self, tmp_path: Path) -> None:
        cloud = FakeCloud(
            domestic=_empty(6),
            international=[inter_ok(), inter_ok()],
            permission=[perm_ok(), perm_ok()],
            write=WriteResult(False, Reason.WRITE_AUTH_FAILED.value, 401, None),
        )
        result = await _apply(tmp_path, cloud)
        assert result.reason == Reason.WRITE_AUTH_FAILED
        assert result.message == "令牌无效或已过期，请重新申请令牌后重跑"
        assert not (tmp_path / "locks" / "123.uncertain").exists()

    @pytest.mark.parametrize(
        ("status", "reason", "fragment"),
        [
            (403, Reason.PERMISSION_DENIED, "无权限写入该故障单（HTTP 403）"),
            (404, Reason.TASK_NOT_FOUND, "故障单不存在（HTTP 404）"),
            (500, Reason.HTTP_ERROR, "内部平台返回服务端错误（HTTP 500）"),
        ],
    )
    async def test_status_failures(
        self, tmp_path: Path, status: int, reason: Reason, fragment: str
    ) -> None:
        cloud = FakeCloud(
            domestic=_empty(6),
            international=[inter_ok(), inter_ok()],
            permission=[perm_ok(), perm_ok()],
            write=WriteResult(False, reason.value, status, None),
        )
        result = await _apply(tmp_path, cloud)
        assert result.reason == reason
        assert result.message == fragment
        assert result.terminal_http_status == status

    async def test_business_rejection_keeps_message(self, tmp_path: Path) -> None:
        cloud = FakeCloud(
            domestic=_empty(6),
            international=[inter_ok(), inter_ok()],
            permission=[perm_ok(), perm_ok()],
            write=WriteResult(False, Reason.WRITE_REJECTED.value, 200, "E42", "结论超长"),
        )
        result = await _apply(tmp_path, cloud)
        assert result.reason == Reason.WRITE_REJECTED
        assert result.message == "结论超长"
        assert result.terminal_business_code == "E42"
        assert not (tmp_path / "locks" / "123.uncertain").exists()

    @pytest.mark.parametrize("status", [201, 204, 302])
    async def test_unknown_2xx_and_3xx_create_marker(self, tmp_path: Path, status: int) -> None:
        cloud = FakeCloud(
            domestic=_empty(6),
            international=[inter_ok(), inter_ok()],
            permission=[perm_ok(), perm_ok()],
            write=WriteResult(False, Reason.HTTP_ERROR.value, status, None, create_marker=True),
        )
        result = await _apply(tmp_path, cloud)
        assert result.reason == Reason.HTTP_ERROR
        assert result.message == (
            f"写入结果未知（HTTP {status}），已阻断再次 --apply，请人工核对页面后删除未确认标记"
        )
        assert (tmp_path / "locks" / "123.uncertain").is_file()
        assert not (tmp_path / "locks" / "123.lock").exists()

    async def test_200_without_success_code_uses_fixed_message(self, tmp_path: Path) -> None:
        cloud = FakeCloud(
            domestic=_empty(6),
            international=[inter_ok(), inter_ok()],
            permission=[perm_ok(), perm_ok()],
            write=WriteResult(False, Reason.HTTP_ERROR.value, 200, None, create_marker=True),
        )
        result = await _apply(tmp_path, cloud)
        assert result.message == (
            "写入结果未知（未取得成功业务码），已阻断再次 --apply，请人工核对页面后删除未确认标记"
        )
        assert result.terminal_business_code is None
        assert (tmp_path / "locks" / "123.uncertain").is_file()

    async def test_connect_does_not_create_marker(self, tmp_path: Path) -> None:
        cloud = FakeCloud(
            domestic=_empty(6),
            international=[inter_ok(), inter_ok()],
            permission=[perm_ok(), perm_ok()],
            write=WriteResult(False, Reason.HTTP_ERROR.value, None, None),
        )
        result = await _apply(tmp_path, cloud)
        assert result.reason == Reason.HTTP_ERROR
        assert result.message == "无法连接内部平台，请检查网络后重跑"
        assert not (tmp_path / "locks" / "123.uncertain").exists()

    async def test_unknown_write_reason_still_creates_marker(self, tmp_path: Path) -> None:
        # 适配层给出未知 reason 时不得在 create_marker 之前抛 ValueError（AC-17 阻断优先）。
        cloud = FakeCloud(
            domestic=_empty(6),
            international=[inter_ok(), inter_ok()],
            permission=[perm_ok(), perm_ok()],
            write=WriteResult(False, "not-a-reason", 200, None, create_marker=True),
        )
        result = await _apply(tmp_path, cloud)
        assert result.reason == Reason.HTTP_ERROR
        assert result.exit_code == 1
        assert (tmp_path / "locks" / "123.uncertain").is_file()
        assert not (tmp_path / "locks" / "123.lock").exists()

    async def test_marker_without_http_status_does_not_say_rerun(self, tmp_path: Path) -> None:
        # 已建 `.uncertain` 即已阻断重跑，文案不得引导"检查网络后重跑"。
        cloud = FakeCloud(
            domestic=_empty(6),
            international=[inter_ok(), inter_ok()],
            permission=[perm_ok(), perm_ok()],
            write=WriteResult(False, Reason.HTTP_ERROR.value, None, None, create_marker=True),
        )
        result = await _apply(tmp_path, cloud)
        assert result.reason == Reason.HTTP_ERROR
        assert result.message == (
            "写入结果未知（未取得 HTTP 状态），已阻断再次 --apply，请人工核对页面后删除未确认标记"
        )
        assert (tmp_path / "locks" / "123.uncertain").is_file()


class TestWriteTimeout:
    def _cloud(self, reread: Any) -> FakeCloud:
        return FakeCloud(
            domestic=[*_empty(6), reread],
            international=[inter_ok(), inter_ok()],
            permission=[perm_ok(), perm_ok()],
            write=WriteResult(False, Reason.WRITE_TIMEOUT.value, None, None, create_marker=True),
        )

    async def test_reread_has_conclusion(self, tmp_path: Path) -> None:
        result = await _apply(tmp_path, self._cloud(domestic_ok("已落库")))
        assert result.exit_code == 1
        assert result.reason == Reason.WRITE_TIMEOUT
        assert result.message == "可能已写入，请人工核对"
        assert result.terminal_http_status == 200
        assert not (tmp_path / "locks" / "123.uncertain").exists()

    async def test_reread_still_empty(self, tmp_path: Path) -> None:
        result = await _apply(tmp_path, self._cloud(domestic_ok()))
        assert result.reason == Reason.WRITE_TIMEOUT
        assert result.message == (
            "写入结果未知（服务端可能已落库、页面可能延迟），已阻断再次 --apply，"
            "请人工核对页面后删除未确认标记"
        )
        assert (tmp_path / "locks" / "123.uncertain").is_file()

    async def test_reread_failed(self, tmp_path: Path) -> None:
        result = await _apply(tmp_path, self._cloud(domestic_fail(Reason.HTTP_ERROR, status=500)))
        assert result.reason == Reason.READ_FAILED
        assert result.message == (
            "写入结果未知，且复核读失败，已阻断再次 --apply，请人工核对页面后删除未确认标记"
        )
        assert result.terminal_http_status == 500
        assert (tmp_path / "locks" / "123.uncertain").is_file()

    async def test_reread_confirmed_counts_as_written(self, tmp_path: Path) -> None:
        result = await _apply(tmp_path, self._cloud(domestic_ok(None, "1")))
        assert result.reason == Reason.WRITE_TIMEOUT
        assert result.message == "可能已写入，请人工核对"
        assert not (tmp_path / "locks" / "123.uncertain").exists()


class TestMarkerFailure:
    async def test_marker_failure_keeps_lock(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "src.publish.runner._create_uncertain_marker",
            lambda root, task_no, _clock: (False, root / f"{task_no}.uncertain"),
        )
        cloud = FakeCloud(
            domestic=[*_empty(6), domestic_ok()],
            international=[inter_ok(), inter_ok()],
            permission=[perm_ok(), perm_ok()],
            write=WriteResult(False, Reason.WRITE_TIMEOUT.value, None, None, create_marker=True),
        )
        result = await _apply(tmp_path, cloud)
        assert result.reason == Reason.WRITE_TIMEOUT
        assert (tmp_path / "locks" / "123.lock").exists()
        assert "未确认标记写入失败" in " ".join(result.stderr_lines)


class TestLockState:
    async def test_fresh_lock_is_skip(self, tmp_path: Path) -> None:
        path = _write_lock(tmp_path)
        cloud = FakeCloud(
            domestic=_empty(3),
            international=[inter_ok()],
            permission=[perm_ok()],
        )
        result = await _apply(tmp_path, cloud)
        assert result.exit_code == 3
        assert result.reason == Reason.LOCK_HELD
        assert result.step == "8"
        assert result.message == "holder=4242,host-a,2026-11-03T12:00:00+08:00"
        assert result.stdout_lines == [
            f"跳过：锁已存在 lock={path} holder=4242,host-a,2026-11-03T12:00:00+08:00"
        ]
        assert cloud.write_calls == []
        assert len(cloud.domestic_calls) == 3
        record = audit_records(tmp_path / "audit")[-1]
        assert record["message"] == "holder=4242,host-a,2026-11-03T12:00:00+08:00"
        assert "lock=" not in str(record["message"])

    async def test_stale_lock_only_adds_hint(self, tmp_path: Path) -> None:
        stale = FIXED - timedelta(seconds=1801)
        _write_lock(
            tmp_path,
            content={
                "pid": 4242,
                "host": "host-a",
                "ts": stale.isoformat(timespec="seconds"),
                "lock_id": "0123456789abcdef0123456789abcdef",
            },
        )
        result = await _apply(
            tmp_path,
            FakeCloud(domestic=_empty(3), international=[inter_ok()], permission=[perm_ok()]),
        )
        assert result.reason == Reason.LOCK_HELD
        assert result.stdout_lines[0].endswith(" stale=true 确认后手动删除")
        record = audit_records(tmp_path / "audit")[-1]
        assert record["message"].endswith(" stale=true")
        assert "确认后手动删除" not in str(record["message"])

    async def test_invalid_lock_is_unreadable(self, tmp_path: Path) -> None:
        _write_lock(tmp_path, raw="not-json Bearer secret-token-value")
        result = await _apply(
            tmp_path,
            FakeCloud(domestic=_empty(3), international=[inter_ok()], permission=[perm_ok()]),
        )
        assert result.reason == Reason.LOCK_HELD
        assert "holder=<unreadable>" in result.stdout_lines[0]
        record = audit_records(tmp_path / "audit")[-1]
        assert record["message"] == "holder=<unreadable>"

    async def test_lock_oserror_is_lock_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "src.publish.runner.TaskLock.acquire",
            lambda _self, _task_no: LockState(state="error", error="denied"),
        )
        result = await _apply(tmp_path)
        assert result.exit_code == 1
        assert result.reason == Reason.LOCK_ERROR
        assert result.step == "8"
        assert "denied" in result.message

    async def test_release_failure_after_write_only_warns(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("src.publish.runner.TaskLock.release", lambda _self: False)
        result = await _apply(tmp_path)
        assert result.exit_code == 0
        assert result.action == Action.WRITE
        assert any("锁" in line for line in result.stderr_lines)

    async def test_release_failure_keeps_lock_inner_terminal_state(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """REQ-5：锁内复核失败 ⇒ 按该步终态退出，不被 lock_error 覆盖。"""
        monkeypatch.setattr("src.publish.runner.TaskLock.release", lambda _self: False)
        cloud = FakeCloud(
            domestic=[*_empty(3), domestic_fail(Reason.HTTP_ERROR, status=500)],
            international=[inter_ok()],
            permission=[perm_ok()],
        )
        result = await _apply(tmp_path, cloud)
        assert result.exit_code == 1
        assert result.reason == Reason.HTTP_ERROR
        assert any("锁释放失败" in line for line in result.stderr_lines)


# @test AC-21
class TestAuditDoesNotLeakConclusionBody:
    async def test_dry_run_body_only_reaches_stdout(self, tmp_path: Path) -> None:
        """正文只进 stdout：审计 JSONL 逐字节不得命中结论（含固定首行之外的正文）。"""
        marker = "机密结论正文-MARKER-7f3a"
        write_artifact(tmp_path, payload={"root_causes": [{"description": marker}]})
        result = await orchestrate(
            task_arg="123",
            user_id_arg="7",
            apply=False,
            dry_run_flag=True,
            output_root=tmp_path / "output",
            lock_root=tmp_path / "locks",
            audit_root=tmp_path / "audit",
            clock=clock,
            env={"DEVCLOUD_ACCESS_TOKEN": "token"},
            cloud=cast(
                "PublishCloud",
                FakeCloud(
                    domestic=_empty(3),
                    international=[inter_ok()],
                    permission=[perm_ok()],
                ),
            ),
        )
        assert result.exit_code == 0
        assert any(marker in line for line in result.stdout_lines)
        raw = (tmp_path / "audit" / "2026-11.jsonl").read_text(encoding="utf-8")
        assert marker not in raw
        assert "机密结论正文" not in raw
