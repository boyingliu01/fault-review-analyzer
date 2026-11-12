"""R4 第 4~5 步：国内三读不短路、a>b>c、国际补充与失败分级。"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from src.publish.models import Action, Reason
from src.publish.runner import orchestrate
from tests.publish.conftest import (
    FakeCloud,
    audit_records,
    clock,
    domestic_fail,
    domestic_ok,
    inter_fail,
    inter_ok,
    perm_ok,
    write_artifact,
)

if TYPE_CHECKING:
    from pathlib import Path

UNSET = object()


async def _run(tmp_path: Path, cloud: Any = UNSET, **overrides: Any):
    write_artifact(tmp_path)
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
        "cloud": FakeCloud() if cloud is UNSET else cloud,
    }
    params.update(overrides)
    return await orchestrate(**params)


# @test REQ-4
class TestDomesticEmptiness:
    async def test_existing_conclusion_skips_international_and_permission(
        self, tmp_path: Path
    ) -> None:
        cloud = FakeCloud(
            domestic=[domestic_ok(), domestic_ok("人工结论", None), domestic_ok()],
        )
        result = await _run(tmp_path, cloud)
        assert result.exit_code == 3
        assert result.action == Action.SKIP
        assert result.reason == Reason.EXISTING_CONCLUSION
        assert result.step == "4"
        assert result.message == "已有结论 source=adAnalysis.test"
        assert result.stdout_lines == ["跳过：已有结论 source=adAnalysis.test"]
        assert cloud.international_calls == []
        assert cloud.permission_calls == []
        record = audit_records(tmp_path / "audit")[-1]
        assert record["message"] == "已有结论 source=adAnalysis.test"
        assert record["http_status"] == 200

    async def test_first_role_wins(self, tmp_path: Path) -> None:
        cloud = FakeCloud(
            domestic=[domestic_ok("dev 结论"), domestic_ok(None), domestic_ok("mgr 结论")],
        )
        result = await _run(tmp_path, cloud)
        assert result.message == "已有结论 source=adAnalysis.dev"

    async def test_whitespace_only_conclusion_is_empty(self, tmp_path: Path) -> None:
        cloud = FakeCloud(
            domestic=[domestic_ok("  \u3000 "), domestic_ok(), domestic_ok()],
            permission=perm_ok(),
        )
        result = await _run(tmp_path, cloud)
        assert result.exit_code == 0
        assert result.action == Action.DRY_RUN

    async def test_all_three_read_even_when_first_hits(self, tmp_path: Path) -> None:
        cloud = FakeCloud(
            domestic=[domestic_ok("已有"), domestic_ok(), domestic_ok()],
        )
        await _run(tmp_path, cloud)
        assert [role for _, role, _ in cloud.domestic_calls] == ["dev", "test", "mgr"]


class TestPrecedence:
    async def test_read_failure_beats_later_confirmed(self, tmp_path: Path) -> None:
        cloud = FakeCloud(
            domestic=[
                domestic_fail(Reason.HTTP_ERROR, status=500),
                domestic_ok(None, "true"),
                domestic_ok(),
            ],
        )
        result = await _run(tmp_path, cloud)
        assert result.exit_code == 1
        assert result.reason == Reason.HTTP_ERROR
        assert result.step == "4"
        assert result.message.startswith("source=task-analysis；")
        assert cloud.domestic_calls and len(cloud.domestic_calls) == 3

    async def test_confirmed_beats_existing_conclusion(self, tmp_path: Path) -> None:
        cloud = FakeCloud(
            domestic=[domestic_ok("已有"), domestic_ok(None, "1"), domestic_ok()],
        )
        result = await _run(tmp_path, cloud)
        assert result.exit_code == 3
        assert result.reason == Reason.CONFIRMED
        assert result.message == "已确认 source=adAnalysis.test isConfirm=1"

    async def test_first_failure_role_reports_its_response(self, tmp_path: Path) -> None:
        cloud = FakeCloud(
            domestic=[
                domestic_ok(),
                domestic_fail(Reason.READ_SHAPE_INVALID, status=200, code="0"),
                domestic_fail(Reason.HTTP_ERROR, status=500),
            ],
        )
        result = await _run(tmp_path, cloud)
        assert result.reason == Reason.READ_SHAPE_INVALID
        assert result.terminal_http_status == 200
        assert result.terminal_business_code == "0"

    async def test_domestic_401_has_no_source_prefix(self, tmp_path: Path) -> None:
        cloud = FakeCloud(domestic=[domestic_fail(Reason.TOKEN_INVALID, status=401)])
        result = await _run(tmp_path, cloud)
        assert result.message == "令牌无效或已过期，请重新申请令牌后重跑"
        assert result.terminal_http_status == 401


class TestInternational:
    async def test_existing_conclusion_in_international(self, tmp_path: Path) -> None:
        cloud = FakeCloud(
            domestic=[domestic_ok(), domestic_ok(), domestic_ok()],
            international=inter_ok({"dev": None, "test": "国际结论", "mgr": None}),
        )
        result = await _run(tmp_path, cloud)
        assert result.exit_code == 3
        assert result.reason == Reason.EXISTING_CONCLUSION
        assert result.step == "5"
        assert result.message == "已有结论 source=inter-analysis.test"
        assert cloud.permission_calls == []
        record = audit_records(tmp_path / "audit")[-1]
        assert record["message"] == "已有结论 source=inter-analysis.test"

    async def test_international_unavailable_is_skip_exit_3(self, tmp_path: Path) -> None:
        cloud = FakeCloud(
            domestic=[domestic_ok(), domestic_ok(), domestic_ok()],
            international=inter_fail(status=401, code=None),
        )
        result = await _run(tmp_path, cloud)
        assert result.exit_code == 3
        assert result.action == Action.SKIP
        assert result.reason == Reason.INTER_UNAVAILABLE
        assert result.step == "5"
        assert result.message == "国际不可用 source=inter-analysis"
        assert result.stdout_lines == ["跳过：国际不可用 source=inter-analysis"]
        assert cloud.permission_calls == []
        record = audit_records(tmp_path / "audit")[-1]
        assert record["message"] == "国际不可用 source=inter-analysis"
        assert record["http_status"] == 401

    async def test_international_skipped_when_domestic_hit(self, tmp_path: Path) -> None:
        cloud = FakeCloud(
            domestic=[domestic_ok(), domestic_ok(), domestic_ok("mgr 结论")],
            international=inter_ok({"dev": "不应被读到"}),
        )
        result = await _run(tmp_path, cloud)
        assert result.reason == Reason.EXISTING_CONCLUSION
        assert cloud.international_calls == []
