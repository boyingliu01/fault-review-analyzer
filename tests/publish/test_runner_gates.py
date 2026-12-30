"""R4 第 1/1.5/2/3/6/7 步：用法错误、写禁用、探测、产物、权限与 dry-run。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.publish.cloud import TokenCheck
from src.publish.models import Action, Reason
from src.publish.runner import _audit_int, orchestrate
from tests.publish.conftest import (
    FIXED,
    FakeCloud,
    audit_records,
    clock,
    domestic_ok,
    perm_fail,
    perm_ok,
    write_artifact,
)

BJ = FIXED
ALLOW = {"DEVCLOUD_ACCESS_TOKEN": "token", "DEVCLOUD_WRITEBACK_ALLOW": "1"}


_UNSET = object()


async def _run(tmp_path: Path, cloud: Any = _UNSET, **overrides: Any):
    params: dict[str, Any] = {
        "task_arg": "123",
        "user_id_arg": "7",
        "apply": False,
        "dry_run_flag": False,
        "output_root": tmp_path / "output",
        "lock_root": tmp_path / "locks",
        "audit_root": tmp_path / "audit",
        "clock": clock,
        "env": {"DEVCLOUD_ACCESS_TOKEN": "token"},
        "cloud": FakeCloud() if cloud is _UNSET else cloud,
    }
    params.update(overrides)
    return await orchestrate(**params)


def _write(tmp_path: Path, payload: dict[str, Any] | None = None) -> None:
    write_artifact(tmp_path, "123", payload)


# @test REQ-7
class TestUsageErrors:
    @pytest.mark.parametrize(
        ("overrides", "message"),
        [
            ({"apply": True, "dry_run_flag": True}, "--apply 与 --dry-run 不能同时使用"),
            ({"task_arg": "abc"}, "单号必须为正整数"),
            ({"task_arg": "0"}, "单号必须为正整数"),
            ({"task_arg": "-1"}, "单号必须为正整数"),
            ({"task_arg": "+5"}, "单号必须为正整数"),
            ({"task_arg": "9223372036854775808"}, "单号超出 int64 范围"),
            ({"user_id_arg": None}, "缺少 --user-id"),
            ({"user_id_arg": ""}, "--user-id 必须为正整数"),
            ({"user_id_arg": "abc"}, "--user-id 必须为正整数"),
            ({"user_id_arg": "0"}, "--user-id 必须为正整数"),
            ({"user_id_arg": "+5"}, "--user-id 必须为正整数"),
            ({"user_id_arg": "2147483648"}, "--user-id 超出 int32 范围"),
        ],
    )
    async def test_message_and_exit_code(
        self, tmp_path: Path, overrides: dict[str, Any], message: str
    ) -> None:
        _write(tmp_path)
        cloud = FakeCloud()
        result = await _run(tmp_path, cloud, **overrides)
        assert result.exit_code == 2
        assert result.action == Action.FAIL
        assert result.reason == Reason.USAGE_ERROR
        assert result.step == "1"
        assert result.message == message
        assert result.stdout_lines[0] == f"失败：step=1 reason=usage_error message={message}"
        assert cloud.token_calls == 0
        assert cloud.domestic_calls == []
        record = audit_records(tmp_path / "audit")[-1]
        assert record["message"] == message
        assert record["user_id"] is None or isinstance(record["user_id"], int)

    async def test_mutual_exclusion_is_checked_first(self, tmp_path: Path) -> None:
        result = await _run(
            tmp_path, task_arg="abc", user_id_arg=None, apply=True, dry_run_flag=True
        )
        assert result.message == "--apply 与 --dry-run 不能同时使用"

    async def test_task_before_user(self, tmp_path: Path) -> None:
        result = await _run(tmp_path, task_arg="abc", user_id_arg=None)
        assert result.message == "单号必须为正整数"

    async def test_audit_keeps_raw_numeric_task_id(self, tmp_path: Path) -> None:
        write_artifact(tmp_path, "2147483648")
        result = await _run(tmp_path, task_arg="2147483648", user_id_arg="7")
        assert result.exit_code == 0
        record = audit_records(tmp_path / "audit")[-1]
        assert record["task_id"] == 2147483648

    @pytest.mark.parametrize(
        ("overrides", "message", "null_key"),
        [
            ({"task_arg": "9" * 5000}, "单号必须为正整数", "task_id"),
            ({"user_id_arg": "9" * 5000}, "--user-id 必须为正整数", "user_id"),
        ],
    )
    async def test_overlong_digits_stay_usage_error_with_audit(
        self,
        tmp_path: Path,
        overrides: dict[str, Any],
        message: str,
        null_key: str,
    ) -> None:
        # int() 在 Python 3.11+ 对 >4300 位十进制串抛 ValueError；
        # 未捕获会逃出 orchestrate 的 try，既不返回 PublishResult 也不落审计。
        _write(tmp_path)
        result = await _run(tmp_path, **overrides)
        assert result.exit_code == 2
        assert result.reason == Reason.USAGE_ERROR
        assert result.message == message
        record = audit_records(tmp_path / "audit")[-1]
        assert record["message"] == message
        assert record[null_key] is None


class TestWriteDisabled:
    @pytest.mark.parametrize(
        ("env", "message"),
        [
            (
                {"DEVCLOUD_ACCESS_TOKEN": "token", "CI": "true", "DEVCLOUD_WRITEBACK_ALLOW": "1"},
                "写入已被禁用（CI 环境）",
            ),
            (
                {
                    "DEVCLOUD_ACCESS_TOKEN": "token",
                    "GITHUB_ACTIONS": "1",
                    "DEVCLOUD_WRITEBACK_ALLOW": "1",
                },
                "写入已被禁用（CI 环境）",
            ),
            (
                {"DEVCLOUD_ACCESS_TOKEN": "token", "DEVCLOUD_WRITEBACK_ALLOW": "true"},
                "写入已被禁用（未设置 DEVCLOUD_WRITEBACK_ALLOW=1）",
            ),
            (
                {"DEVCLOUD_ACCESS_TOKEN": "token"},
                "写入已被禁用（未设置 DEVCLOUD_WRITEBACK_ALLOW=1）",
            ),
        ],
    )
    async def test_switch_gates(self, tmp_path: Path, env: dict[str, str], message: str) -> None:
        _write(tmp_path)
        cloud = FakeCloud()
        result = await _run(tmp_path, cloud, apply=True, env=env)
        assert result.exit_code == 1
        assert result.action == Action.FAIL
        assert result.reason == Reason.WRITE_DISABLED
        assert result.step == "1.5"
        assert result.message == message
        assert cloud.token_calls == 0

    async def test_unc_path_is_blocked(self, tmp_path: Path) -> None:
        _write(tmp_path)
        result = await _run(
            tmp_path,
            apply=True,
            env=ALLOW,
            lock_root=Path("//server/share/publish-locks"),
        )
        assert result.exit_code == 1
        assert result.reason == Reason.WRITE_DISABLED
        assert result.message == "写入已被禁用（锁目录位于网络路径）"

    async def test_unknown_volume_is_blocked(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _write(tmp_path)
        monkeypatch.setattr("src.publish.runner._drive_kind", lambda _path: "unknown")
        result = await _run(tmp_path, apply=True, env=ALLOW)
        assert result.exit_code == 1
        assert result.message == "写入已被禁用（无法确认锁目录卷类型）"

    async def test_realpath_failure_is_blocked(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # REQ-7：卷类型查询异常 ⇒ fail-closed，不能因为解析不出真身就放行写入。
        _write(tmp_path)

        def _boom(_path: str) -> str:
            raise OSError("unresolvable")

        monkeypatch.setattr("src.publish.runner.os.path.realpath", _boom)
        result = await _run(tmp_path, apply=True, env=ALLOW)
        assert result.exit_code == 1
        assert result.reason == Reason.WRITE_DISABLED
        assert result.message == "写入已被禁用（无法确认锁目录卷类型）"


class TestAuditInt:
    """AC-10 的整数清洗必须与解释器版本无关（3.10 无 4300 位限制）。"""

    def test_all_zero_overlong_is_zero(self) -> None:
        assert _audit_int("0" * 4301) == 0

    def test_overlong_significant_digits_is_null(self) -> None:
        assert _audit_int("9" * 4301) is None
        assert _audit_int("0" * 10 + "9" * 4301) is None

    @pytest.mark.parametrize("raw", ["1_0", "+5", "１２３", "5.0", "-1", "0x10", ""])
    def test_non_decimal_is_null(self, raw: str) -> None:
        assert _audit_int(raw) is None


class TestDryRun:
    async def test_preview_line_and_body(self, tmp_path: Path) -> None:
        _write(tmp_path)
        cloud = FakeCloud(
            domestic=[domestic_ok(), domestic_ok(), domestic_ok()],
            permission=perm_ok(),
        )
        result = await _run(tmp_path, cloud)
        assert result.exit_code == 0
        assert result.action == Action.DRY_RUN
        assert result.reason == Reason.NONE
        assert result.step == "7"
        first = result.stdout_lines[0]
        assert first.startswith("预览：task_id=123 role=dev user_id=7 chars=")
        assert f"sha256={result.conclusion_sha256}" in first
        assert result.stdout_lines[1] == "提示：DEVCLOUD_WRITEBACK_ALLOW=未开启"
        assert result.stdout_lines[2] == ""
        assert (
            result.stdout_lines[3] == "【本结论由 AI 生成，仅供复盘参考，最终以人工复盘结论为准】"
        )
        assert cloud.domestic_calls == [
            (123, "dev", "123"),
            (123, "test", "123"),
            (123, "mgr", "123"),
        ]
        assert cloud.international_calls == ["123"]
        assert cloud.permission_calls == [123]
        assert cloud.write_calls == []
        assert not (tmp_path / "locks").exists()
        record = audit_records(tmp_path / "audit")[-1]
        assert record["action"] == "dry_run"
        assert record["message"] is None
        assert record["http_status"] == 200

    async def test_allow_switch_hint_is_exact(self, tmp_path: Path) -> None:
        _write(tmp_path)
        result = await _run(tmp_path, env=ALLOW)
        assert result.stdout_lines[1] == "提示：DEVCLOUD_WRITEBACK_ALLOW=已开启"

    async def test_switch_value_is_case_sensitive(self, tmp_path: Path) -> None:
        _write(tmp_path)
        result = await _run(
            tmp_path, env={"DEVCLOUD_ACCESS_TOKEN": "token", "DEVCLOUD_WRITEBACK_ALLOW": "TRUE"}
        )
        assert result.stdout_lines[1] == "提示：DEVCLOUD_WRITEBACK_ALLOW=未开启"

    async def test_dry_run_ignores_uncertain_marker_but_hints(self, tmp_path: Path) -> None:
        _write(tmp_path)
        locks = tmp_path / "locks"
        locks.mkdir()
        marker = locks / "123.uncertain"
        marker.write_text('{"ts":"2026-11-03T11:00:00+08:00"}', encoding="utf-8")
        result = await _run(tmp_path)
        assert result.exit_code == 0
        assert any(str(marker) in line for line in result.stderr_lines)

    async def test_dry_run_does_not_create_lock_root(self, tmp_path: Path) -> None:
        _write(tmp_path)
        await _run(tmp_path)
        assert not (tmp_path / "locks").exists()


class TestTokenProbe:
    @pytest.mark.parametrize(
        ("token", "message", "status"),
        [
            (
                TokenCheck(False, Reason.TOKEN_INVALID.value),
                "令牌无效或已过期，请重新申请令牌后重跑",
                None,
            ),
            (
                TokenCheck(False, Reason.TOKEN_INVALID.value, network=True),
                "无法连接内部平台，请检查网络后重跑",
                None,
            ),
            (TokenCheck(False, Reason.HTTP_ERROR.value), "令牌探测失败，请稍后重试", None),
        ],
    )
    async def test_failure_mapping(
        self, tmp_path: Path, token: TokenCheck, message: str, status: int | None
    ) -> None:
        _write(tmp_path)
        cloud = FakeCloud(token=token)
        result = await _run(tmp_path, cloud)
        assert result.exit_code == 1
        assert result.reason == token.reason
        assert result.step == "2"
        assert result.message == message
        assert result.terminal_http_status == status
        assert cloud.domestic_calls == []

    async def test_missing_token_short_circuits_without_cloud(self, tmp_path: Path) -> None:
        _write(tmp_path)
        result = await _run(tmp_path, cloud=None, env={})
        assert result.exit_code == 1
        assert result.reason == Reason.TOKEN_INVALID
        assert result.message == "缺少 DEVCLOUD_ACCESS_TOKEN，请设置环境变量后重试"
        record = audit_records(tmp_path / "audit")[-1]
        assert record["task_id"] == 123


class TestArtifact:
    async def test_missing_artifact(self, tmp_path: Path) -> None:
        result = await _run(tmp_path)
        assert result.exit_code == 1
        assert result.reason == Reason.ARTIFACT_MISSING
        assert result.step == "3"
        assert "review_123.json" in result.message
        assert result.artifact_path is not None
        assert result.artifact_sha256 is None

    async def test_corrupt_artifact(self, tmp_path: Path) -> None:
        path = tmp_path / "output" / "review" / "review_123.json"
        path.parent.mkdir(parents=True)
        path.write_text("{not json", encoding="utf-8")
        result = await _run(tmp_path)
        assert result.exit_code == 1
        assert result.reason == Reason.ARTIFACT_INVALID
        assert result.step == "3c"
        assert result.artifact_sha256 is None
        assert "review_123.json" in str(result.artifact_path)

    async def test_empty_conclusion(self, tmp_path: Path) -> None:
        _write(tmp_path, {"root_causes": [], "improvements": []})
        result = await _run(tmp_path)
        assert result.exit_code == 1
        assert result.reason == Reason.EMPTY_CONCLUSION
        assert result.step == "3b"
        assert result.conclusion_sha256 is None
        assert result.conclusion_chars == 0
        assert result.artifact_sha256 is not None


class TestPermissionGate:
    async def test_permission_denied_has_source_prefix(self, tmp_path: Path) -> None:
        _write(tmp_path)
        cloud = FakeCloud(
            domestic=[domestic_ok(), domestic_ok(), domestic_ok()],
            permission=perm_fail(detail="权限不足"),
        )
        result = await _run(tmp_path, cloud)
        assert result.exit_code == 1
        assert result.reason == Reason.PERMISSION_DENIED
        assert result.step == "6"
        assert result.message == "source=task-analysis-priv；权限不足"
        record = audit_records(tmp_path / "audit")[-1]
        assert record["message"].startswith("source=task-analysis-priv；")

    async def test_permission_shape_invalid(self, tmp_path: Path) -> None:
        _write(tmp_path)
        cloud = FakeCloud(
            domestic=[domestic_ok(), domestic_ok(), domestic_ok()],
            permission=perm_fail(Reason.READ_SHAPE_INVALID),
        )
        result = await _run(tmp_path, cloud)
        assert result.reason == Reason.READ_SHAPE_INVALID
        assert result.message.startswith("source=task-analysis-priv；")


def test_report_url_prefix_env_appends_link(monkeypatch, tmp_path) -> None:
    """REPORT_URL_PREFIX 非空时，写回正文末尾带详细报告链接；空则不带。"""
    from src.publish import runner

    assert runner._report_url_from({"REPORT_URL_PREFIX": "https://r.example.com/reports"}, 42) == (
        "https://r.example.com/reports/review_42.html"
    )
    assert runner._report_url_from({}, 42) == ""
    assert runner._report_url_from({"REPORT_URL_PREFIX": "ftp://x"}, 42) == ""
