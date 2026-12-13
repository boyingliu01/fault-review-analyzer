"""build_delivery_tree 的 `.secrets.baseline` 重生成（2026-09-29 #41 实测缺陷的回归锁）。

实测缺陷：交付树沿用主线 `.secrets.baseline` 时，交付仓 CI 的 security job 开盒即红——
交付侧 token 改写改变了 finding 的哈希（同一条误报、不同占位文本，实测 4 处：
`src/rules/engine.py` 与 `tests/rules/test_security001_regression.py` 的配置键常量）。
修复 = 构建器在 T' 内容上重生成基线（唯一正确来源就是 T' 自身内容）。

这里锁它的四个 fail-closed、成功路径与**字节稳定性**（`generated_at` 是墙钟值，不消掉会让
A5 幂等判红）；真实扫描由 `verify_delivery.py` 的 A6 端到端覆盖
（在导出的 T' 上跑交付版 `--check`），本文件不依赖 detect-secrets 可执行文件。
"""

from __future__ import annotations

import json
import sys
from typing import TYPE_CHECKING, Any

import pytest

from scripts import build_delivery_tree as bt
from scripts import delivery_policy as P
from scripts import gen_secrets_baseline as GS

if TYPE_CHECKING:
    from pathlib import Path

_REL = ".secrets.baseline"

#: oracle 侧三面台账（MAINLINE_DELETED / ORACLE_ONLY_ALLOWED / INTENTIONAL_DIFF）。
#: 上一行的常量与 `test_faces_covered_are_exactly_the_three_oracle_side_ledgers` 的断言
#: 复述同一份名单；改面名必须两边一起改，否则该测试当场判红。
_ORACLE_SIDE_LEDGER_FACES = ("MAINLINE_DELETED", "ORACLE_ONLY_ALLOWED", "INTENTIONAL_DIFF")


def _oracle_side_paths() -> set[str]:
    """三条 oracle 侧台账面的路径并集（`test_*` 里比对前的"前提树"）。"""
    return {p for face in _ORACLE_SIDE_LEDGER_FACES for p in getattr(P, face)}


def _first_entry_per_nonempty_face() -> dict[str, str]:
    """每面抽一条代表路径，空面跳过并返回 `{}` 语义。

    抽成 helper 是因为"面 × 判空 × 取首条"三层结构叠在一个字典推导式里，
    让宿主测试的 CCN 超门禁；这里只需表达"非空面各抽一条"这一件事。
    """
    return {
        face: sorted(getattr(P, face))[0]
        for face in _ORACLE_SIDE_LEDGER_FACES
        if getattr(P, face)  # 空面（合法销账）无条目可抽
    }


def _bare_builder() -> bt.DeliveryBuilder:
    """绕过 __init__（它要连 git refs），只装 report 容器。"""
    b = object.__new__(bt.DeliveryBuilder)
    b.report = {"actions": {}, "errors": []}
    return b


def _baseline_text(version: str = "1.5.0") -> str:
    body = {"version": version, "results": {}, "generated_at": "2026-09-29T00:00:00Z"}
    return json.dumps(body, indent=2, ensure_ascii=False) + "\n"


def _entry(text: str) -> bt.BuildEntry:
    return ("100644", text, "verbatim", None)


def _fresh_baseline(*findings: tuple[str, str]) -> dict[str, Any]:
    results: dict[str, list[dict[str, Any]]] = {}
    for filename, hashed in findings:
        results.setdefault(filename, []).append(
            {"type": "Secret Keyword", "filename": filename, "hashed_secret": hashed}
        )
    return {"version": "1.5.0", "results": results, "generated_at": "2026-09-29T00:00:00Z"}


@pytest.fixture
def builder(monkeypatch: pytest.MonkeyPatch) -> bt.DeliveryBuilder:
    b = _bare_builder()
    monkeypatch.setattr(b, "_write_files", lambda _built, _out: None)
    monkeypatch.setattr(GS, "_find_detect_secrets", lambda: "detect-secrets")
    return b


class TestRegenFailClosed:
    """四处 fail-closed：缺文件 / 被覆盖面占用 / 工具版本与仓库锁定不符 / 扫描失败。"""

    def test_missing_baseline_fails(self, builder: bt.DeliveryBuilder) -> None:
        built: dict[str, bt.BuildEntry] = {"README.md": _entry("x")}
        builder.regen_secrets_baseline(built)
        assert any(_REL in e and "exit 2" in e for e in builder.report["errors"]), (
            "缺基线必须报「交付仓 CI 会 exit 2」，而不是静默放过"
        )

    def test_override_face_conflict_fails(
        self, builder: bt.DeliveryBuilder, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(P, "OVERRIDE_FILES", P.OVERRIDE_FILES | {_REL})
        built: dict[str, bt.BuildEntry] = {_REL: _entry(_baseline_text())}
        builder.regen_secrets_baseline(built)
        assert any("OVERRIDE_FILES" in e for e in builder.report["errors"])

    def test_version_mismatch_fails(
        self, builder: bt.DeliveryBuilder, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """本机工具版本 ≠ 仓库锁定版本时生成的基线会被 CI 判 exit 2，必须当场拦住。"""
        fresh = _fresh_baseline()
        fresh["version"] = "1.5.47"
        monkeypatch.setattr(GS, "scan_tree", lambda _root, _exe: fresh)
        built: dict[str, bt.BuildEntry] = {_REL: _entry(_baseline_text("1.5.0"))}
        builder.regen_secrets_baseline(built)
        assert any("版本不一致" in e and "1.5.47" in e for e in builder.report["errors"])

    def test_scan_failure_is_fail_closed(
        self, builder: bt.DeliveryBuilder, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """scan_tree 的 SystemExit 出口（工具缺失/扫描异常）必须转成构建错误，不能裸抛。"""

        def _boom(root: Path, exe: str) -> dict[str, Any]:
            raise SystemExit("❌ detect-secrets scan 失败 (exit 1):")

        monkeypatch.setattr(GS, "scan_tree", _boom)
        built: dict[str, bt.BuildEntry] = {_REL: _entry(_baseline_text())}
        builder.regen_secrets_baseline(built)
        assert any("重生成失败" in e for e in builder.report["errors"])


class TestRegenSuccess:
    def test_content_is_replaced_with_fresh_scan(
        self, builder: bt.DeliveryBuilder, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fresh = _fresh_baseline(("src/rules/engine.py", "a" * 40))
        monkeypatch.setattr(GS, "scan_tree", lambda _root, _exe: fresh)
        built: dict[str, bt.BuildEntry] = {_REL: _entry(_baseline_text())}

        builder.regen_secrets_baseline(built)

        assert not builder.report["errors"]
        mode, content, action, _ = built[_REL]
        assert mode == "100644"
        assert action == "secrets-baseline-regen"
        assert json.loads(content) == fresh, "内容必须是本次扫描结果，而不是任何现成副本"
        assert content.endswith("\n") and "\r" not in content, (
            "落盘格式与 gen_secrets_baseline 一致"
        )
        assert "1 findings / 1 files" in builder.report["actions"][_REL]

    def test_write_files_sees_final_content(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """扫描前必须先把全部内容落盘——否则扫的是空目录，重生成就是自欺。"""
        seen: dict[str, Any] = {}

        def _spy(built: dict[str, bt.BuildEntry], out: Path) -> None:
            seen["out"] = out
            seen["paths"] = sorted(built)

        b = _bare_builder()
        monkeypatch.setattr(b, "_write_files", _spy)
        monkeypatch.setattr(GS, "_find_detect_secrets", lambda: "detect-secrets")
        monkeypatch.setattr(GS, "scan_tree", lambda _root, _exe: _fresh_baseline())

        built: dict[str, bt.BuildEntry] = {_REL: _entry(_baseline_text()), "src/a.py": _entry("y")}
        b.regen_secrets_baseline(built)

        assert seen["paths"] == sorted(built), "落盘集合必须等于待扫描的 T' 内容面"
        assert seen["out"].name.startswith("tprime-secrets-scan-")

    def test_regen_is_byte_stable_across_scan_timestamps(
        self, builder: bt.DeliveryBuilder, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """`generated_at` 是 detect-secrets 的墙钟值，必须消掉，否则 A5 幂等判红。

        实测（2026-09-29 #41）：首版重生成直接把扫描结果序列化进 T'，两次构建产出
        不同 tree hash（`2a1c2c8e…` ≠ `9693dfc9…`，文件数/差异数全同）——A5 因此 ✗。
        """
        outputs: list[str] = []

        def _scan(_root: Path, _exe: str) -> dict[str, Any]:
            fresh = _fresh_baseline(("src/a.py", "a" * 40))
            fresh["generated_at"] = f"2026-09-29T13:{len(outputs):02d}:00Z"  # 每次墙钟都不同
            return fresh

        monkeypatch.setattr(GS, "scan_tree", _scan)
        for _ in range(2):
            built: dict[str, bt.BuildEntry] = {_REL: _entry(_baseline_text())}
            builder.regen_secrets_baseline(built)
            outputs.append(built[_REL][1])

        assert not builder.report["errors"]
        assert outputs[0] == outputs[1], "同源树两次重生成必须逐字节相同（A5 幂等）"
        assert json.loads(outputs[0])["generated_at"] == "2026-09-29T00:00:00Z", (
            "时间戳取被重生成那份（来源）的值，而不是扫描当下"
        )


class TestLedgerAgainstOracle:
    """F1（走查批 E）：三个"oracle 侧"清单面的前提必须在**当前** oracle 树里。

    2026-10-06 实测：`MAINLINE_DELETED` 里 22 条（#34 的一次性脚本 + 2 个寄生测试 +
    走查证据）按旧 oracle 登记，而 `internal-open-source` 后来被重置过（reflog 四次
    Reset）——新 oracle 从未含这些路径，两侧都无的条目不再构成比对面，却留在账上。
    这类腐烂过去只有跑到 `verify_delivery.py` 才报，且报的是"陈旧记账"这种结果描述；
    构建阶段先按语义点名，改账的人不必反推 oracle 换过。
    """

    def test_consistent_ledger_reports_nothing(self) -> None:
        oracle = {
            p
            for face in ("MAINLINE_DELETED", "ORACLE_ONLY_ALLOWED", "INTENTIONAL_DIFF")
            for p in getattr(P, face)
        }
        assert bt.ledger_violations_against_oracle(oracle) == []

    def test_missing_entry_is_named_with_face_and_meaning(self) -> None:
        """三条面各抽一条"从 oracle 里消失"，报出的必须是**面名 + 语义 + 路径**，不是计数。

        任一面对 oracle 合法销账后可为空（2026-10-13 ORACLE_ONLY_ALLOWED 重基线后即空）；
        空面无可抽条目，跳过该面，剩余非空面仍须各自点名。
        """
        oracle = _oracle_side_paths()
        dropped = _first_entry_per_nonempty_face()
        assert dropped, "三条 oracle 侧台账面全部为空，测试失去比对前提"
        problems = bt.ledger_violations_against_oracle(oracle - set(dropped.values()))

        assert len(problems) == len(dropped)
        for face_name, path in dropped.items():
            hit = [m for m in problems if m.startswith(f"{face_name} ")]
            assert len(hit) == 1, f"{face_name} 未被单独点名：{problems}"
            assert path in hit[0]
            assert "不在当前 oracle" in hit[0]

    def test_faces_covered_are_exactly_the_three_oracle_side_ledgers(self) -> None:
        """漏一面 = 该面的前提无人核对；多一面 = 把"T' 侧"的账当成 oracle 侧判红。

        `_MUST_APPEAR_IN_T`（MUST_INCLUDE/REINSTATE/OVERRIDE）描述的是 T' 侧，
        EXCLUDE_FILES 描述"主线存在但不放行"——两者都与 oracle 树无关，不得混进来。
        """
        assert {name for name, _ in bt._LEDGER_FACES_REQUIRING_ORACLE} == {
            "MAINLINE_DELETED",
            "ORACLE_ONLY_ALLOWED",
            "INTENTIONAL_DIFF",
        }

    def test_main_wires_the_check_into_fail_closed_errors(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """判据必须是**构建器真会调它**，否则只是又一条没人接线的自检（#60 同族形态）。

        注入点选 `ls_tree`（三棵树都空 ⇒ oracle 空，是最强情形）而不是替换 `__init__`：
        替换构造器会绕过真实初始化（token 正则预编译、report 容器），`__init__` 此后
        新增任何副作用都不会被这条测试走到，甚至可能把它一起带崩（批 F 的 F1-1）。
        `build()` 仍然拦停——这条测试要验的是"检查发生在构建之前并进了 errors"，
        不是重跑一遍建树。
        """
        captured: list[list[str]] = []

        class _Stop(Exception):
            pass

        def _fake_build(self: bt.DeliveryBuilder) -> dict[str, bt.BuildEntry]:
            captured.append(list(self.report["errors"]))
            raise _Stop  # 到此为止：不跑真正的建树与密钥重生成

        monkeypatch.setattr(bt, "ls_tree", lambda _ref: {})
        monkeypatch.setattr(bt.DeliveryBuilder, "build", _fake_build)
        monkeypatch.setattr(sys, "argv", ["build_delivery_tree.py", "--quiet"])

        with pytest.raises(_Stop):
            bt.main()

        assert captured and any("不在当前 oracle" in m for m in captured[0]), (
            "空 oracle 必须当场产生 fail-closed 错误（exit 2），而不是静默构建"
        )
