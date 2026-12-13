"""CLI 接线（REQ-8 / AC-18）：退出码与 stdout 逐字，断言"发不发请求"。

云端一律 `FakeCloud`（conftest），orchestrate 只在测试里被替换成"注入假云端的真实
orchestrate"——CLI 自己的参数解析、echo、退出码全部走真实代码。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from typer.testing import CliRunner

from src.cli.review_entry import app
from src.publish.cloud import TokenCheck
from src.publish.models import Reason
from tests.publish.conftest import (
    FIXED,
    FakeCloud,
    audit_records,
    clock,
    domestic_ok,
    inter_fail,
    perm_fail,
    write_artifact,
)

if TYPE_CHECKING:
    import pytest


def _install_cloud(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, cloud: Any) -> Any:
    """把真实 orchestrate 包一层：注入云端与测试目录，其余参数由 CLI 决定。"""
    import src.publish.runner as runner_module

    real = runner_module.orchestrate

    async def patched(**kwargs: Any):
        kwargs.update(
            cloud=cloud,
            lock_root=tmp_path / "locks",
            audit_root=tmp_path / "audit",
            clock=clock,
        )
        return await real(**kwargs)

    monkeypatch.setattr(runner_module, "orchestrate", patched)
    for name in ("CI", "GITHUB_ACTIONS", "DEVCLOUD_WRITEBACK_ALLOW"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DEVCLOUD_ACCESS_TOKEN", "token")
    return cloud


def _invoke(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    args: list[str],
    *,
    cloud: Any = None,
    env: dict[str, str] | None = None,
):
    fake = _install_cloud(monkeypatch, tmp_path, cloud if cloud is not None else FakeCloud())
    result = CliRunner().invoke(app, args, env=env or {})
    return result, fake


def _args(tmp_path: Path, *extra: str) -> list[str]:
    return ["publish", "123", "--user-id", "7", "-o", str(tmp_path / "output"), *extra]


def _empty(n: int) -> list[Any]:
    return [domestic_ok() for _ in range(n)]


def _write_lock(tmp_path: Path, content: dict[str, Any] | None = None) -> Path:
    locks = tmp_path / "locks"
    locks.mkdir(parents=True, exist_ok=True)
    path = locks / "123.lock"
    body = (
        content
        if content is not None
        else {
            "pid": 4242,
            "host": "host-a",
            "ts": FIXED.isoformat(timespec="seconds"),
            "lock_id": "0123456789abcdef0123456789abcdef",
        }
    )
    path.write_text(json.dumps(body), encoding="utf-8")
    return path


# @test REQ-7
class TestDryRunGolden:
    def test_default_is_dry_run(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        write_artifact(tmp_path, "123")
        result, cloud = _invoke(tmp_path, monkeypatch, _args(tmp_path))

        assert result.exit_code == 0, result.output
        lines = result.output.splitlines()
        assert lines[0].startswith("预览：task_id=123 role=dev user_id=7 chars=")
        assert " sha256=" in lines[0]
        assert lines[1] == "提示：DEVCLOUD_WRITEBACK_ALLOW=未开启"
        assert lines[2] == ""
        assert lines[3] == "【本结论由 AI 生成，仅供复盘参考，最终以人工复盘结论为准】"
        assert cloud.write_calls == []
        record = audit_records(tmp_path / "audit")[-1]
        assert (record["action"], record["step"], record["http_status"]) == (
            "dry_run",
            "7",
            200,
        )
        assert record["message"] is None

    def test_allow_hint_is_exact(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        write_artifact(tmp_path, "123")
        result, _ = _invoke(
            tmp_path,
            monkeypatch,
            _args(tmp_path),
            env={"DEVCLOUD_WRITEBACK_ALLOW": "1"},
        )
        assert result.exit_code == 0
        assert result.output.splitlines()[1] == "提示：DEVCLOUD_WRITEBACK_ALLOW=已开启"

    def test_apply_and_dry_run_are_mutually_exclusive(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        write_artifact(tmp_path, "123")
        result, cloud = _invoke(tmp_path, monkeypatch, _args(tmp_path, "--apply", "--dry-run"))
        assert result.exit_code == 2
        assert result.output.splitlines()[0] == (
            "失败：step=1 reason=usage_error message=--apply 与 --dry-run 不能同时使用"
        )
        assert cloud.token_calls == 0


class TestWriteGolden:
    def test_apply_writes_once(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        write_artifact(tmp_path, "123")
        cloud = FakeCloud(
            domestic=_empty(6),
            permission=None,
        )
        result, cloud = _invoke(
            tmp_path,
            monkeypatch,
            _args(tmp_path, "--apply"),
            cloud=cloud,
            env={"DEVCLOUD_WRITEBACK_ALLOW": "1"},
        )

        assert result.exit_code == 0, result.output
        lines = result.output.splitlines()
        assert len(lines) == 1
        assert lines[0].startswith("已写入：task_id=123 role=dev chars=")
        assert " sha256=" in lines[0]
        assert len(cloud.write_calls) == 1
        record = audit_records(tmp_path / "audit")[-1]
        assert (record["action"], record["step"]) == ("write", "8")
        assert record["message"] is None


class TestSkipGolden:
    def test_existing_conclusion(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        write_artifact(tmp_path, "123")
        result, cloud = _invoke(
            tmp_path,
            monkeypatch,
            _args(tmp_path),
            cloud=FakeCloud(domestic=[domestic_ok("人工复盘结论")]),
        )
        assert result.exit_code == 3
        assert result.output.splitlines() == ["跳过：已有结论 source=adAnalysis.dev"]
        assert cloud.write_calls == []

    def test_confirmed(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        write_artifact(tmp_path, "123")
        result, _ = _invoke(
            tmp_path,
            monkeypatch,
            _args(tmp_path),
            cloud=FakeCloud(domestic=[domestic_ok(is_confirm="true")]),
        )
        assert result.exit_code == 3
        assert result.output.splitlines() == ["跳过：已确认 source=adAnalysis.dev isConfirm=true"]

    def test_international_unavailable(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        write_artifact(tmp_path, "123")
        result, _ = _invoke(
            tmp_path,
            monkeypatch,
            _args(tmp_path),
            cloud=FakeCloud(domestic=_empty(3), international=[inter_fail(status=503)]),
        )
        assert result.exit_code == 3
        assert result.output.splitlines() == ["跳过：国际不可用 source=inter-analysis"]

    def test_lock_held(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        write_artifact(tmp_path, "123")
        path = _write_lock(tmp_path)
        result, cloud = _invoke(
            tmp_path,
            monkeypatch,
            _args(tmp_path, "--apply"),
            cloud=FakeCloud(domestic=_empty(3)),
            env={"DEVCLOUD_WRITEBACK_ALLOW": "1"},
        )
        assert result.exit_code == 3
        assert result.output.splitlines() == [
            "跳过：锁已存在 lock=" + str(path) + " holder=4242,host-a,2026-11-03T12:00:00+08:00"
        ]
        assert cloud.write_calls == []

    def test_uncertain_marker(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        write_artifact(tmp_path, "123")
        locks = tmp_path / "locks"
        locks.mkdir(parents=True, exist_ok=True)
        marker = locks / "123.uncertain"
        marker.write_text("{}", encoding="utf-8")
        result, cloud = _invoke(
            tmp_path,
            monkeypatch,
            _args(tmp_path, "--apply"),
            env={"DEVCLOUD_WRITEBACK_ALLOW": "1"},
        )
        assert result.exit_code == 3
        line = result.output.splitlines()[0]
        prefix = "跳过：存在未确认写入标记 path="
        assert line.startswith(prefix)
        assert Path(line[len(prefix) :]).resolve() == marker.resolve()
        assert cloud.token_calls == 0


class TestFailGolden:
    def test_usage_missing_user_id_audits_null(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        write_artifact(tmp_path, "123")
        result, cloud = _invoke(
            tmp_path,
            monkeypatch,
            ["publish", "123", "-o", str(tmp_path / "output")],
        )
        assert result.exit_code == 2
        assert result.output.splitlines()[0] == (
            "失败：step=1 reason=usage_error message=缺少 --user-id"
        )
        assert cloud.token_calls == 0
        record = audit_records(tmp_path / "audit")[-1]
        assert record["user_id"] is None
        assert record["reason"] == "usage_error"

    def test_artifact_missing(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        result, cloud = _invoke(tmp_path, monkeypatch, _args(tmp_path))
        assert result.exit_code == 1
        first = result.output.splitlines()[0]
        assert first.startswith("失败：step=3 reason=artifact_missing message=")
        assert cloud.domestic_calls == []

    def test_token_invalid(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        write_artifact(tmp_path, "123")
        result, cloud = _invoke(
            tmp_path,
            monkeypatch,
            _args(tmp_path),
            cloud=FakeCloud(token=TokenCheck(False, Reason.TOKEN_INVALID.value)),
        )
        assert result.exit_code == 1
        assert result.output.splitlines()[0] == (
            "失败：step=2 reason=token_invalid message=令牌无效或已过期，请重新申请令牌后重跑"
        )
        assert cloud.domestic_calls == []

    def test_permission_denied(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        write_artifact(tmp_path, "123")
        result, cloud = _invoke(
            tmp_path,
            monkeypatch,
            _args(tmp_path),
            cloud=FakeCloud(
                domestic=_empty(3),
                permission=[perm_fail(detail="权限不足")],
            ),
        )
        assert result.exit_code == 1
        assert result.output.splitlines()[0] == (
            "失败：step=6 reason=permission_denied code=0 "
            "message=source=task-analysis-priv；权限不足"
        )
        assert cloud.write_calls == []
