"""AC-10 / AC-21：审计 16 键、脱敏执行序与落盘异常矩阵。"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from src.publish.audit import (
    _BODY_TOKEN_CHARS,
    _MAX_MESSAGE_CHARS,
    _STRIP_WINDOW_CHARS,
    AUDIT_FIELDS,
    build_record,
    sanitize_for_audit,
    sanitize_message,
    write_audit,
)
from src.publish.models import (
    Action,
    PublishResult,
    ReadResult,
    Reason,
    RenderedConclusion,
    WriteResult,
)

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

BJ = timezone(timedelta(hours=8))
CONCLUSION = "根因是连接池耗尽，建议扩容并加熔断。"


def _result(**overrides: Any) -> PublishResult:
    base: dict[str, Any] = {
        "action": Action.FAIL,
        "reason": Reason.HTTP_ERROR,
        "exit_code": 1,
        "step": "3",
        "audit_message": "服务端返回 502",
        "task_id": 123,
        "task_id_raw": "00123",
        "user_id": 7,
        "artifact_path": "output/review/review_123.json",
        "artifact_sha256": "a" * 64,
        "conclusion_sha256": "b" * 64,
        "conclusion_chars": 0,
        "original_chars": 0,
        "truncated": False,
        "conclusion": "",
        "terminal_http_status": 502,
        "terminal_business_code": None,
    }
    base.update(overrides)
    return PublishResult(**base)


# @test REQ-6
class TestRecordShape:
    def test_exactly_sixteen_whitelisted_keys(self) -> None:
        record = build_record(_result(), now=datetime(2026, 11, 3, 10, 0, 0, tzinfo=BJ))
        assert len(AUDIT_FIELDS) == 16
        assert set(record) == set(AUDIT_FIELDS)
        assert len(record) == 16

    def test_ts_is_beijing_time_and_second_precision(self) -> None:
        record = build_record(_result(), now=datetime(2026, 11, 3, 10, 0, 0, 123456, tzinfo=BJ))
        assert record["ts"] == "2026-11-03T10:00:00+08:00"

    def test_structured_fields_are_not_redacted(self) -> None:
        record = build_record(_result(), now=datetime(2026, 11, 3, tzinfo=BJ))
        assert record["artifact_sha256"] == "a" * 64
        assert record["conclusion_sha256"] == "b" * 64
        assert record["task_id"] == 123
        assert record["user_id"] == 7

    def test_role_is_always_dev(self) -> None:
        assert build_record(_result()).get("role") == "dev"

    def test_unparsable_task_id_is_null_not_missing(self) -> None:
        record = build_record(_result(task_id=None, task_id_raw=None, reason=Reason.USAGE_ERROR))
        assert "task_id" in record and record["task_id"] is None

    def test_chars_are_always_ints(self) -> None:
        record = build_record(_result(conclusion_chars=0, original_chars=0))
        assert isinstance(record["conclusion_chars"], int)
        assert isinstance(record["original_chars"], int)


class TestSanitizeBasics:
    def test_single_line_normalization(self) -> None:
        assert sanitize_message("a\r\nb\tc\x00d") == "a b c d"
        assert sanitize_message("  多\u3000空白  ") == "多 空白"

    def test_format_chars_cannot_split_tokens(self) -> None:
        # Cf（全部区段，含生僻区段）与不可见 C1 会切断 ≥20 长令牌，使两段各自短于阈值而漏脱敏。
        secret = "A1b2C3d4E5f6G7h8I9\u200bj0K1l2"  # pragma: allowlist secret
        assert sanitize_message(f"token {secret}") == "token <redacted>"
        assert sanitize_message("token A1b2C3d4E5f6G7h8I9\x9fj0K1l2") == "token <redacted>"
        assert sanitize_message("token A1b2C3d4E5f6G7h8I9\u0600j0K1l2") == "token <redacted>"
        assert sanitize_message("token A1b2C3d4E5f6G7h8I9\U000e0001j0K1l2") == "token <redacted>"
        assert sanitize_message("\u202eevil\u202c") == "evil"

    def test_text_after_200_is_truncated(self) -> None:
        out = sanitize_message("。" * 500)
        assert out == "。" * 200
        assert len(out) == 200

    def test_task_id_standalone_replacement(self) -> None:
        out = sanitize_message(
            "单 1234 与 123 与 00123 与 912345",
            task_id=123,
            task_id_raw="00123",
        )
        assert out == "单 1234 与 <task_id> 与 <task_id> 与 912345"

    def test_long_task_id_survives_token_redaction(self) -> None:
        out = sanitize_message(
            "单号 123456789012345678901",
            task_id=123456789012345678901,
            task_id_raw="123456789012345678901",
        )
        assert out == "单号 <task_id>"

    def test_bearer_is_redacted(self) -> None:
        assert sanitize_message("Authorization: Bearer abcDEF123") == "Authorization: <redacted>"

    def test_long_token_is_redacted(self) -> None:
        out = sanitize_message("token " + "A1b2C3d4E5f6G7h8I9j0K1l2")
        assert out == "token <redacted>"

    def test_fixed_names_are_exempt(self) -> None:
        out = sanitize_message("请设置 DEVCLOUD_ACCESS_TOKEN 后重跑，CI 与 GITHUB_ACTIONS 不写入")
        assert "DEVCLOUD_ACCESS_TOKEN" in out
        assert "CI" in out
        assert "GITHUB_ACTIONS" in out
        assert "<redacted>" not in out


class TestBodyStrip:
    def test_only_for_fail_with_conclusion(self) -> None:
        msg = "已生成 " + CONCLUSION
        assert sanitize_message(msg, conclusion=CONCLUSION, action="skip") == msg[:200]
        assert "<server-msg-withheld>" in sanitize_message(
            msg, conclusion=CONCLUSION, action="fail"
        )

    def test_no_conclusion_means_no_strip(self) -> None:
        msg = "。" * 30
        assert sanitize_message(msg, conclusion="", action="fail") == msg

    def test_source_prefix_is_preserved(self) -> None:
        msg = "source=task-analysis；服务端报错 " + CONCLUSION
        out = sanitize_message(msg, conclusion=CONCLUSION, action="fail")
        assert out.startswith("source=task-analysis；")
        assert "<server-msg-withheld>" in out
        assert CONCLUSION not in out

    def test_match_starting_before_200_boundary(self) -> None:
        window = "结论" * 10
        fits = sanitize_message("x" * 170 + window + "tail", conclusion=window * 2, action="fail")
        assert "<server-msg-withheld>" in fits
        crossing = sanitize_message(
            "x" * 181 + window + "tail", conclusion=window * 2, action="fail"
        )
        assert window not in crossing
        assert "结论" not in crossing

    def test_short_conclusion_uses_full_length_window(self) -> None:
        out = sanitize_message("abc短结论def", conclusion="短结论", action="fail")
        assert out == "abc<server-msg-withheld>def"

    def test_full_echo_with_non_multiple_of_20_length_leaves_no_tail(self) -> None:
        # 20 码点窗口只能吞掉整数倍：22 码点的结论整段回显时，尾部 2 码点必须一起吞掉。
        conclusion = "结" * 19 + "尾密9"
        out = sanitize_message(
            f"server says: {conclusion} done", conclusion=conclusion, action="fail"
        )
        assert "<server-msg-withheld>" in out
        assert "尾密9" not in out

    def test_tail_consumed_when_echo_starts_midway(self) -> None:
        conclusion = "措" * 19 + "SECRET-987654"
        out = sanitize_message("x" * 37 + conclusion, conclusion=conclusion, action="fail")
        assert "SECRET" not in out
        assert "987654" not in out

    def test_divergence_after_window_keeps_unrelated_text(self) -> None:
        conclusion = "结" * 19 + "BBBBB"
        out = sanitize_message("x" + "结" * 19 + "BZZZZZ", conclusion=conclusion, action="fail")
        assert out == "x<server-msg-withheld>ZZZZZ"

    def test_strip_runs_after_token_shortening(self) -> None:
        long_tokens = " ".join(["T" * 40, "U" * 40, "V" * 40])
        window = "结论" * 10
        msg = long_tokens + " " + "。" * 100 + window
        out = sanitize_message(msg, conclusion=window * 2, action="fail")
        assert "<server-msg-withheld>" in out
        assert "结论" not in out

    def test_content_beyond_1000_cannot_move_into_window(self) -> None:
        msg = "x" * 1100 + "C" * 20
        out = sanitize_message(msg, conclusion="C" * 40, action="fail")
        assert "<server-msg-withheld>" not in out

    def test_one_megabyte_is_fast_and_bounded(self) -> None:
        """1 MiB 服务端文本不得让脱敏退化成二次复杂度，且输出必须有界。

        两条判据互补，都不是"机器多快"的判据：
        - **标度比**：10 倍输入的耗时上限取 20 倍（线性预期 10 倍，留一倍噪声余量），
          二次实现约 100 倍。`max(..., 0.05)` 是 Windows `process_time` 的分辨率下限
          （15.6ms），无插桩时 100KB 那次可能量到 0 ⇒ 该地板单独会放行小型二次实现，
          故必须配下面那条绝对上限。
        - **绝对 CPU 上限 5s**：门禁按 `-n auto --cov` 跑，逐字符循环被插桩后同一函数
          实测 0.09s（裸跑）/ 0.69s（coverage）/ 1.27s（16 路 + 分支覆盖），原来的 1.0s
          墙钟上限判的是插桩与负载。5s 留 ~4 倍余量，而 1 MiB 的二次实现是分钟级。
        """

        def _cpu_seconds(size: int) -> float:
            start = time.process_time()
            sanitize_for_audit(
                "A" * size,
                task_id=123,
                task_id_raw="00123",
                conclusion="结论" * 4000,
                action="fail",
                reason="http_error",
            )
            return time.process_time() - start

        small = _cpu_seconds(100_000)
        large = _cpu_seconds(1_000_000)
        assert large <= max(small, 0.05) * 20, (
            f"脱敏耗时随输入超线性增长：100KB={small:.4f}s，1MB={large:.4f}s"
        )
        assert large < 5.0, f"1MiB 脱敏耗时 {large:.4f}s（CPU），疑似复杂度爆炸"

        out = sanitize_for_audit(
            "A" * 1_000_000,
            task_id=123,
            task_id_raw="00123",
            conclusion="结论" * 4000,
            action="fail",
            reason="http_error",
        )
        assert len(out) <= 200 + len(" task_id=123")


class TestAuditSuffix:
    def test_fail_gets_task_id_suffix(self) -> None:
        out = sanitize_for_audit(
            "boom", task_id=123, task_id_raw="00123", action="fail", reason="http_error"
        )
        assert out == "boom task_id=123"

    def test_usage_error_has_no_suffix(self) -> None:
        out = sanitize_for_audit("boom", task_id=123, action="fail", reason="usage_error")
        assert out == "boom"

    def test_skip_has_no_suffix(self) -> None:
        out = sanitize_for_audit("boom", task_id=123, action="skip", reason="confirmed")
        assert out == "boom"

    def test_suffix_is_outside_200_window(self) -> None:
        out = sanitize_for_audit("。" * 500, task_id=123, action="fail", reason="http_error")
        assert len(out) == 200 + len(" task_id=123")

    def test_none_task_id_gets_no_suffix(self) -> None:
        out = sanitize_for_audit("boom", task_id=None, action="fail", reason="http_error")
        assert out == "boom"


class TestWrite:
    def test_month_shard_and_serialization(self, tmp_path: Path) -> None:
        record = build_record(_result(), now=datetime(2026, 11, 30, 23, 59, 59, tzinfo=BJ))
        assert write_audit(tmp_path, record) is True
        path = tmp_path / "2026-11.jsonl"
        raw = path.read_bytes()
        expected = (
            json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
                "utf-8"
            )
            + b"\n"
        )
        assert raw == expected

    def test_two_executions_append_two_lines(self, tmp_path: Path) -> None:
        record = build_record(_result(), now=datetime(2026, 12, 1, tzinfo=BJ))
        assert write_audit(tmp_path, record)
        assert write_audit(tmp_path, record)
        lines = (tmp_path / "2026-12.jsonl").read_text(encoding="utf-8").splitlines()
        assert len(lines) == 2

    def test_serialization_error_writes_nothing(self, tmp_path: Path) -> None:
        record = build_record(_result(), now=datetime(2026, 11, 3, tzinfo=BJ))
        record["message"] = {1, 2}
        assert write_audit(tmp_path, record) is False
        assert not (tmp_path / "2026-11.jsonl").exists()

    def test_missing_ts_writes_nothing(self, tmp_path: Path) -> None:
        assert write_audit(tmp_path, {"message": "x"}) is False
        assert list(tmp_path.iterdir()) == []

    def test_non_month_ts_cannot_escape_audit_root(self, tmp_path: Path) -> None:
        # 月分片名由 ts 前 7 位拼出：外部构造的记录不得把文件写到 audit_root 之外。
        record = build_record(_result(), now=datetime(2026, 11, 3, tzinfo=BJ))
        record["ts"] = "../../escape"
        assert write_audit(tmp_path, record) is False
        assert list(tmp_path.iterdir()) == []

    def test_illegal_audit_root_is_swallowed(self, tmp_path: Path) -> None:
        # 路径含 NUL：mkdir/open 抛 ValueError（非 OSError），同样不得改变终态。
        record = build_record(_result(), now=datetime(2026, 11, 3, tzinfo=BJ))
        assert write_audit(tmp_path / "bad\x00root", record) is False

    def test_unencodable_message_writes_nothing(self, tmp_path: Path) -> None:
        # 未配对代理项：json.dumps 能产出字符串，UTF-8 编码才抛 UnicodeEncodeError。
        record = build_record(_result(), now=datetime(2026, 11, 3, tzinfo=BJ))
        record["message"] = "\ud800"
        assert write_audit(tmp_path, record) is False
        assert list(tmp_path.iterdir()) == []


class TestWriteFailures:
    """写入链路被拒时的终态：一律 False、不留半成品、失败被吞掉。"""

    def test_open_failure_is_swallowed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        record = build_record(_result(), now=datetime(2026, 11, 3, tzinfo=BJ))

        def _boom(*args: Any, **kwargs: Any) -> int:
            raise OSError("denied")

        monkeypatch.setattr("src.publish.audit.os.open", _boom)
        assert write_audit(tmp_path, record) is False

    def test_write_failure_is_swallowed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        record = build_record(_result(), now=datetime(2026, 11, 3, tzinfo=BJ))

        def _boom(*args: Any, **kwargs: Any) -> int:
            raise OSError("disk full")

        monkeypatch.setattr("src.publish.audit.os.write", _boom)
        assert write_audit(tmp_path, record) is False

    def test_close_failure_is_swallowed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        record = build_record(_result(), now=datetime(2026, 11, 3, tzinfo=BJ))

        def _boom(*args: Any, **kwargs: Any) -> None:
            raise OSError("close failed")

        monkeypatch.setattr("src.publish.audit.os.close", _boom)
        assert write_audit(tmp_path, record) is False

    def test_short_writes_are_retried(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        record = build_record(_result(), now=datetime(2026, 11, 3, tzinfo=BJ))
        real_write = os.write
        calls: list[int] = []

        def _half(fd: int, data: bytes) -> int:
            piece = data[: max(1, len(data) // 2)]
            calls.append(len(piece))
            return real_write(fd, piece)

        monkeypatch.setattr("src.publish.audit.os.write", _half)
        assert write_audit(tmp_path, record) is True
        assert len(calls) >= 2
        lines = (tmp_path / "2026-11.jsonl").read_text(encoding="utf-8").splitlines()
        assert len(lines) == 1

    def test_audit_path_is_a_file(self, tmp_path: Path) -> None:
        blocked = tmp_path / "blocked"
        blocked.write_text("x", encoding="utf-8")
        record = build_record(_result(), now=datetime(2026, 11, 3, tzinfo=BJ))
        assert write_audit(blocked, record) is False

    def test_zero_length_write_is_not_success(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        record = build_record(_result(), now=datetime(2026, 11, 3, tzinfo=BJ))

        def _zero(_fd: int, _data: bytes) -> int:
            return 0

        monkeypatch.setattr("src.publish.audit.os.write", _zero)
        assert write_audit(tmp_path, record) is False


class TestTaskIdBoundaries:
    def test_task_id_inside_long_token_is_not_split(self) -> None:
        # 单号恰好是长令牌的一部分：先替换会把令牌切成两段，各段都短于 20 码点 ⇒ 逃过脱敏。
        assert sanitize_message("token abc123def456ghi789jkl", task_id=123) == "token <redacted>"
        assert sanitize_message("token 123abcdefghijklmnopqrs", task_id=123) == "token <redacted>"
        # 边界集必须与 _LONG_TOKEN 一致：`- / = . +` 也是令牌内字符，切开后两段 <20 同样会漏。
        assert sanitize_message("token sk-123-abcdefghijklm", task_id=123) == "token <redacted>"
        assert sanitize_message("token a/123/bcdefghijklmnop", task_id=123) == "token <redacted>"
        assert sanitize_message("token x=123=bcdefghijklmnop", task_id=123) == "token <redacted>"

    def test_standalone_digits_still_protected(self) -> None:
        assert sanitize_message("单 123 号", task_id=123) == "单 <task_id> 号"


class TestStripWindowInvariant:
    def test_truncated_token_fragment_cannot_reach_output(self) -> None:
        """1000 码点前截断 + 200 码点后截断：跨 1000 边界的半串起点 ≥ 981 > 200。"""
        assert _MAX_MESSAGE_CHARS + _BODY_TOKEN_CHARS <= _STRIP_WINDOW_CHARS


class TestSourcePrefixWhitelist:
    def test_whitelisted_prefix_is_preserved(self) -> None:
        msg = "source=adAnalysis.test；服务端报错"
        assert sanitize_message(msg) == msg

    def test_unknown_prefix_does_not_bypass_redaction(self) -> None:
        out = sanitize_message("source=SK_SECRET_TOKEN_ABCDEFGHIJ；正文")
        assert "source=" not in out
        assert "SK_SECRET_TOKEN_ABCDEFGHIJ" not in out
        assert out.startswith("<redacted>；")

    def test_unknown_prefix_with_dots_is_redacted(self) -> None:
        out = sanitize_message("source=unknown.endpoint.verylong；正文")
        assert "unknown.endpoint" not in out


class TestConclusionNormalization:
    def test_multiline_conclusion_matches_flattened_echo(self) -> None:
        conclusion = "根因：连接池耗尽\n改进：扩容"
        msg = "服务端回显 根因：连接池耗尽 改进：扩容 尾部"
        out = sanitize_message(msg, conclusion=conclusion, action="fail")
        assert "<server-msg-withheld>" in out
        assert "连接池耗尽" not in out

    def test_long_token_in_conclusion_matches_redacted_echo(self) -> None:
        secret = "A1b2C3d4E5f6G7h8I9j0K1l2"  # pragma: allowlist secret
        conclusion = f"根因：泄漏 {secret} 导致"
        msg = f"回显 根因：泄漏 {secret} 导致"
        out = sanitize_message(msg, conclusion=conclusion, action="fail")
        assert secret not in out
        assert "<server-msg-withheld>" in out

    def test_format_chars_do_not_hide_conclusion_echo(self) -> None:
        conclusion = "根因是连接池耗尽，建议扩容并加熔断。"
        out = sanitize_message(
            "回显 根因是连接池\u200b耗尽，建议扩容并加熔断。",
            conclusion=conclusion,
            action="fail",
        )
        assert "连接池" not in out
        assert "<server-msg-withheld>" in out


class TestActionComparison:
    def test_string_and_enum_action_agree(self) -> None:
        msg = f"服务端回显 {CONCLUSION}"
        as_enum = sanitize_message(msg, conclusion=CONCLUSION, action=Action.FAIL)
        as_text = sanitize_message(msg, conclusion=CONCLUSION, action="fail")
        assert as_enum == as_text
        assert "<server-msg-withheld>" in as_text
        assert sanitize_message(msg, conclusion=CONCLUSION, action=Action.SKIP) == msg


class TestResultRepr:
    def test_conclusion_and_audit_message_are_not_in_repr(self) -> None:
        result = _result(conclusion="机密结论全文", audit_message="机密服务端原文")
        text = repr(result)
        assert "机密结论全文" not in text
        assert "机密服务端原文" not in text

    def test_dry_run_stdout_body_is_not_in_repr(self) -> None:
        # dry-run 预览正文会进 stdout_lines；repr 里同样不得出现，避免日志二次落盘。
        result = _result(stdout_lines=["预览：task_id=123", "机密结论文本"])
        assert "机密结论文本" not in repr(result)

    def test_stderr_lines_are_not_in_repr(self) -> None:
        result = _result(stderr_lines=["服务端回显：机密结论全文"])
        assert "机密结论全文" not in repr(result)

    def test_unsanitized_message_is_not_in_repr(self) -> None:
        result = _result(message="服务端回显：机密结论全文")
        assert "机密结论全文" not in repr(result)

    def test_rendered_conclusion_text_is_not_in_repr(self) -> None:
        rendered = RenderedConclusion(text="机密结论正文", original_chars=6, truncated=False)
        assert "机密结论正文" not in repr(rendered)

    def test_read_result_payload_is_not_in_repr(self) -> None:
        read = ReadResult(
            ok=True,
            payload={"apiDevTaskAnalysis": "机密结论正文"},
            http_status=200,
            business_code=None,
            reason=None,
            detail="机密服务端原文",
        )
        text = repr(read)
        assert "机密结论正文" not in text
        assert "机密服务端原文" not in text

    def test_write_result_detail_is_not_in_repr(self) -> None:
        write = WriteResult(ok=False, reason="write_rejected", detail="机密服务端原文")
        assert "机密服务端原文" not in repr(write)
