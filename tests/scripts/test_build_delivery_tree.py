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
from typing import TYPE_CHECKING, Any

import pytest

from scripts import build_delivery_tree as bt
from scripts import delivery_policy as P
from scripts import gen_secrets_baseline as GS

if TYPE_CHECKING:
    from pathlib import Path

_REL = ".secrets.baseline"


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
