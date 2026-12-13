"""`verify_delivery` 的 ref 前置检查（issue #93）。

实测缺陷：`scripts/build_delivery_tree.py` 在构造期就 `ls-tree` 三个验收 ref
（`fix/pre-share-blockers` / `delivery-oracle-v0.10.13` / `internal-open-source`），
ref 缺失时直接抛 `CalledProcessError` traceback，退出码与"断言失败"外观一致
（exit 2）⇒ 环境缺口会被读成最近一次改动引入的回归，且 A1–A6 的真实状态不可见。

本文件锁两件事：
1. 缺 ref 时**首行**给出"断言未执行"的结论，并以专属退出码（3）退出，构建器根本不被调用；
2. 构建器单独被调用时，也不会把 `git ls-tree` 的 traceback 冒到最外层。
"""

from __future__ import annotations

import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from scripts import build_delivery_tree as bt
from scripts import delivery_policy as P
from scripts import verify_delivery as vd

if TYPE_CHECKING:
    from pathlib import Path


class _StopBuild(Exception):
    """让 main() 在进入构建时立刻停下（证明前置检查已放行）。"""


@pytest.fixture
def argv_head(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["verify_delivery.py"])


class TestMissingRefPreflight:
    def test_missing_ref_blocks_build_with_dedicated_exit_code(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], argv_head: None
    ) -> None:
        # 模拟"首选 ref 缺失**且**回落源也缺失"——那才是真正的无从验收。
        # 只让回落链失效是不够的：若 internal-open-source 可解析，构建照样能跑
        # （这正是 #93 路线 2 的目的），该测试就守错了东西。
        monkeypatch.setattr(vd, "_ref_exists", lambda ref: ref != P.OVERRIDE_REF)
        monkeypatch.setattr(P, "resolve_delivery_ref", lambda _name, ref: ref)
        monkeypatch.setattr(vd, "run_build", lambda *_a, **_k: pytest.fail("缺 ref 时不得进入构建"))

        assert vd.main() == vd.MISSING_REF_EXIT_CODE

        err = capsys.readouterr().err
        first_line = err.splitlines()[0]
        assert "缺少验收 ref" in first_line
        assert "断言未执行" in first_line
        assert P.OVERRIDE_REF in err
        assert "issue #93" in err

    def test_all_refs_present_proceeds_to_build(
        self, monkeypatch: pytest.MonkeyPatch, argv_head: None
    ) -> None:
        monkeypatch.setattr(vd, "_ref_exists", lambda _ref: True)

        def _boom(*_a: object, **_k: object) -> str:
            raise _StopBuild

        monkeypatch.setattr(vd, "run_build", _boom)

        with pytest.raises(_StopBuild):
            vd.main()

    def test_exit_code_is_distinct_from_assertion_failure(self) -> None:
        assert vd.MISSING_REF_EXIT_CODE == 3
        assert vd.MISSING_REF_EXIT_CODE != 2
        assert "3 = **验收未执行**" in (vd.__doc__ or "")

    def test_every_build_time_ref_is_covered(self) -> None:
        """构建器真正解析的 ref 必须全部在检查面内，加一个漏一个就白修。

        判据看**首选名**（`_PREFERRED_REFS`）而不是解析后的结果：解析值会随本机
        是否 fetch 过 / 是否建过本地分支而变化（#93 的回落链），拿它做集合断言
        等于断言"本机恰好处于某个状态"。构建器读的正是这些首选常量，
        它们齐全才是"不会漏检"的真判据。
        """
        checked = {ref for _name, ref in vd._PREFERRED_REFS}
        assert {P.OVERRIDE_REF, P.CARRIED_REF, bt.ORACLE_REF} <= checked


class TestBuilderMissingRef:
    def test_ls_tree_reports_missing_ref_instead_of_traceback(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
    ) -> None:
        def _raise(*_a: str, **_k: object) -> str:
            raise subprocess.CalledProcessError(128, ["git", "ls-tree", "-r", "gone-ref"])

        monkeypatch.setattr(bt, "git", _raise)

        with pytest.raises(SystemExit) as exc:
            bt.ls_tree("gone-ref")

        assert exc.value.code == bt.MISSING_REF_EXIT_CODE
        err = capsys.readouterr().err
        assert "缺少验收 ref" in err
        assert "gone-ref" in err


class TestFallbackIsVisible:
    """回落必须在**结论面**可见，不能只打在 stderr（Delphi 走查 AR-01/TC-01/FC-01 三席一致）。

    回落让"忘推 ref"这种可修的操作失误看起来像通过：A1–A6 会在另一棵树上判绿。
    stderr 不是门禁，所以 `verify_delivery` 的结论行必须显式带出
    `VERIFIED_VIA_FALLBACK:` 前缀，供 CI grep / 判定。
    """

    def test_fallback_is_recorded(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(P, "ref_is_resolvable", lambda ref: ref in {"internal-open-source"})
        P.reset_fallbacks()
        assert P.resolve_delivery_ref("OVERRIDE_REF", "gone-ref") == "internal-open-source"
        assert P.FALLBACKS_USED == [("OVERRIDE_REF", "gone-ref", "internal-open-source")]

    def test_no_fallback_prefers_original(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(P, "ref_is_resolvable", lambda _ref: True)
        P.reset_fallbacks()
        assert P.resolve_delivery_ref("OVERRIDE_REF", "good-ref") == "good-ref"
        assert P.FALLBACKS_USED == []

    def test_reset_clears_history(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(P, "ref_is_resolvable", lambda ref: ref == "internal-open-source")
        P.resolve_delivery_ref("X", "gone")
        assert P.FALLBACKS_USED
        P.reset_fallbacks()
        assert P.FALLBACKS_USED == []
