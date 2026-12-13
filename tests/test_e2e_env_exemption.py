"""锁住"e2e 用例不再被根 conftest 抹掉云凭据"这条例外（#59 验收时暴露）。

起因：`tests/conftest.py` 的 autouse `_isolate_config_env` 会把
`_CONFIG_ENV_VARS`（含 `DEVCLOUD_TOKEN`、`API_BASE_URL`）从**每一个**测试的环境里
删掉。而 #27 让 `POST /analyze` 走 fail-closed 云门禁 ⇒ 内网通、令牌真的 e2e
也必然拿到 503（2026-10-05 实测：`--cli` 支 9 failed，全部形状一致，
`required_env` 正是这两个变量）。这不是"隔离太严"的细节，而是**整条 API e2e
面结构上跑不到**——它看起来在跑，实际每次都必红。

判据口径：**必须双向**，只锁"e2e 放行"会把"普通测试还在被清理"这条更重要的
隔离默默扔掉（那才是本仓库单元测试可重跑的前提）。用嵌套 pytest 真跑一次而不用
桩对象：桩只能证明函数体怎么写，证不了 `request.node.get_closest_marker("e2e")`
在真实 fixture 解析顺序下确实拿到标记。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator

REPO_ROOT = Path(__file__).resolve().parents[1]
PROBE_SENTINEL = "probe-token-must-survive-e2e"

# 两条探针放在同一个文件里跑：一条无标记（隔离必须仍然生效），一条带 e2e 标记
# （凭据必须可见）。同一环境、同一次收集 ⇒ 任何一边退化都会红。
_PROBE_SOURCE = (
    '''\
import os

import pytest


def test_plain_test_still_has_credentials_wiped():
    assert os.environ.get("DEVCLOUD_TOKEN") is None


@pytest.mark.e2e
def test_e2e_marked_test_keeps_credentials():
    assert os.environ.get("DEVCLOUD_TOKEN") == "'''
    + PROBE_SENTINEL
    + """"
"""
)


@pytest.fixture
def probe_file(tmp_path: Path) -> Iterator[Path]:
    """探针必须落在仓库 tests/ 下，否则根 conftest.py 不参与 fixture 解析
    （tmp_path 不在 conftest 链上，放那里隔离就测不到隔离本身）。

    文件名带 pid：两个 pytest 进程并发跑本文件时，固定名会互相覆写探针内容
    （走查 B3）。残留安全性靠命名兜底——`_probe_*.py` 不匹配 pytest 默认收集
    模式（`test_*.py`/`*_test.py`），中断残留不会被主套件收进去。
    """
    target = REPO_ROOT / "tests" / f"_probe_e2e_env_exemption_tmp_{os.getpid()}.py"
    target.write_text(_PROBE_SOURCE, encoding="utf-8")
    try:
        yield target
    finally:
        target.unlink(missing_ok=True)


def _run_nested(probe_path: Path) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "DEVCLOUD_TOKEN": PROBE_SENTINEL, "API_BASE_URL": "https://probe.invalid"}
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            # `-o addopts=`：绕开仓库默认的 `-m "not e2e"`（否则 e2e 探针被 deselect，
            # 也绕开 --cov，避免嵌套进程覆写仓库根的 .coverage）。
            "-o",
            "addopts=",
            "-p",
            "no:cacheprovider",
            "-q",
            str(probe_path),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        check=False,
    )


class TestE2ECredentialExemption:
    # @test #59
    def test_both_probes_pass(self, probe_file: Path) -> None:
        result = _run_nested(probe_file)
        assert result.returncode == 0, result.stdout + result.stderr
        assert "2 passed" in result.stdout, result.stdout[-2000:]

    # @test #59
    def test_exemption_is_not_a_blanket_skip(self, probe_file: Path) -> None:
        """反向锁：摘掉标记后同一条断言必须变红。

        若例外被写成无条件 `return`（等于整条隔离失效），上一题的 e2e 探针照样
        通过，看不出来；把标记摘掉再跑一次，此时"凭据仍可见"就只能来自失控的例外。
        """
        probe_file.write_text(
            _PROBE_SOURCE.replace("@pytest.mark.e2e\n", ""),
            encoding="utf-8",
        )
        result = _run_nested(probe_file)
        assert result.returncode != 0, (
            "无标记却看得到凭据 ⇒ 隔离被无条件跳过，例外面失控\n" + result.stdout
        )
