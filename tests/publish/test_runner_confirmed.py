"""AC-13：`isConfirm` 否定集合、已确认拒写（fail-closed）。"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

import pytest

from src.publish.models import Reason
from src.publish.runner import orchestrate
from tests.publish.conftest import FakeCloud, clock, domestic_ok, perm_ok, write_artifact

if TYPE_CHECKING:
    from pathlib import Path

    from src.publish.cloud import PublishCloud


async def _run(tmp_path: Path, value: Any):
    write_artifact(tmp_path)
    cloud = FakeCloud(domestic=[domestic_ok(None, value), domestic_ok(), domestic_ok()])
    return await orchestrate(
        task_arg="123",
        user_id_arg="7",
        apply=False,
        dry_run_flag=False,
        output_root=tmp_path / "output",
        lock_root=tmp_path / "locks",
        audit_root=tmp_path / "audit",
        clock=clock,
        env={"DEVCLOUD_ACCESS_TOKEN": "token"},
        cloud=cast("PublishCloud", cloud),
    )


# @test REQ-4
class TestNegativeSet:
    @pytest.mark.parametrize("value", [None, "", "n", "N", "false", "FALSE", "0", "no", " NO "])
    async def test_not_confirmed(self, tmp_path: Path, value: Any) -> None:
        cloud = FakeCloud(
            domestic=[domestic_ok(None, value), domestic_ok(), domestic_ok()],
            permission=perm_ok(),
        )
        write_artifact(tmp_path)
        result = await orchestrate(
            task_arg="123",
            user_id_arg="7",
            apply=False,
            dry_run_flag=False,
            output_root=tmp_path / "output",
            lock_root=tmp_path / "locks",
            audit_root=tmp_path / "audit",
            clock=clock,
            env={"DEVCLOUD_ACCESS_TOKEN": "token"},
            cloud=cast("PublishCloud", cloud),
        )
        assert result.exit_code == 0
        assert cloud.write_calls == []


class TestConfirmed:
    @pytest.mark.parametrize("value", ["true", "TRUE", "1", "y", "YES", "0.0", "off"])
    async def test_confirmed_refuses_write(self, tmp_path: Path, value: str) -> None:
        result = await _run(tmp_path, value)
        assert result.exit_code == 3
        assert result.reason == Reason.CONFIRMED
        assert result.stdout_lines[0].startswith("跳过：已确认 source=adAnalysis.dev isConfirm=")

    async def test_confirmed_with_empty_conclusion_still_refuses(self, tmp_path: Path) -> None:
        result = await _run(tmp_path, "1")
        assert result.reason == Reason.CONFIRMED

    @pytest.mark.parametrize("value", [True, False, 1, [], {}])
    async def test_non_string_is_shape_invalid(self, tmp_path: Path, value: Any) -> None:
        result = await _run(tmp_path, value)
        assert result.exit_code == 1
        assert result.reason == Reason.READ_SHAPE_INVALID
        assert result.message.startswith("source=task-analysis；")

    async def test_shape_invalid_wins_over_earlier_confirmed_role(self, tmp_path: Path) -> None:
        """AC-13：任一角色 isConfirm 非字符串 ⇒ 1/read_shape_invalid。

        若按角色顺序"先到先得"，`dev` 已确认就会掩盖 `test` 的布尔值，终态
        随 `_ROLES` 顺序在 3/confirmed 与 1/read_shape_invalid 之间摆动。
        """
        write_artifact(tmp_path)
        cloud = FakeCloud(domestic=[domestic_ok(None, "1"), domestic_ok(None, True), domestic_ok()])
        result = await orchestrate(
            task_arg="123",
            user_id_arg="7",
            apply=False,
            dry_run_flag=False,
            output_root=tmp_path / "output",
            lock_root=tmp_path / "locks",
            audit_root=tmp_path / "audit",
            clock=clock,
            env={"DEVCLOUD_ACCESS_TOKEN": "token"},
            cloud=cast("PublishCloud", cloud),
        )
        assert result.exit_code == 1
        assert result.reason == Reason.READ_SHAPE_INVALID
