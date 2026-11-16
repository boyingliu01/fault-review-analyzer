"""锁与审计的默认根必须随 `--output-dir`，不得回落到 `REPO_ROOT`（A-15）。

由来：`REPO_ROOT` 是 `src/config/manager.py` 按 `__file__` 上溯两级算的。源码检出时
它就是仓库根，所以 `REPO_ROOT/output/publish-locks` 与 `./output/publish-locks` 恰好
同一处，缺陷看不见；`pip install` 成 wheel 后它变成 `site-packages`，锁与审计会落到
不可写、且与产物分居两处的位置——而产物仍按 `--output-dir` 写在 cwd。

判据（双向）：
1. 不给 lock_root/audit_root 时，dry-run 把审计建在 output_root 下，apply 把锁也建在那里；
2. 同一次运行里把 `REPO_ROOT` 换成哨兵路径，哨兵必须**不存在**（证明默认值没读它）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

import pytest

from src.publish.runner import orchestrate
from tests.publish.conftest import FakeCloud, clock, domestic_ok, inter_ok, perm_ok, write_artifact

if TYPE_CHECKING:
    from pathlib import Path

    from src.publish.cloud import PublishCloud

ALLOW = {"DEVCLOUD_ACCESS_TOKEN": "token", "DEVCLOUD_WRITEBACK_ALLOW": "1"}


async def _run(tmp_path: Path, *, apply: bool) -> tuple[Any, Path, Path]:
    sentinel = tmp_path / "site-packages-like"
    write_artifact(tmp_path)
    output_root = tmp_path / "output"
    cloud = FakeCloud(
        domestic=[domestic_ok() for _ in range(6)],
        international=[inter_ok(), inter_ok()],
        permission=[perm_ok(), perm_ok()],
    )
    result = await orchestrate(
        task_arg="123",
        user_id_arg="7",
        apply=apply,
        dry_run_flag=False,
        output_root=output_root,
        clock=clock,
        env=ALLOW,
        cloud=cast("PublishCloud", cloud),
    )
    return result, output_root, sentinel


@pytest.mark.asyncio
async def test_dry_run_audit_root_follows_output_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("src.publish.runner.REPO_ROOT", tmp_path / "site-packages-like")
    result, output_root, sentinel = await _run(tmp_path, apply=False)

    assert result.exit_code == 0, result.stdout_lines
    assert (output_root / "publish-audit").is_dir(), "审计默认根没挂在 --output-dir 下"
    assert not sentinel.exists(), "默认根仍然读 REPO_ROOT（wheel 安装态会落到 site-packages）"


@pytest.mark.asyncio
async def test_apply_lock_root_follows_output_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("src.publish.runner.REPO_ROOT", tmp_path / "site-packages-like")
    result, output_root, sentinel = await _run(tmp_path, apply=True)

    assert result.exit_code == 0, result.stdout_lines
    assert (output_root / "publish-locks").is_dir(), "锁默认根没挂在 --output-dir 下"
    assert not sentinel.exists(), "默认根仍然读 REPO_ROOT（wheel 安装态会落到 site-packages）"
