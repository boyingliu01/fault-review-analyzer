"""A6（交付树密钥基线自洽）的判定逻辑锁。

A6 是"在导出的 T' 上跑交付版 `gen_secrets_baseline.py --check`"，但**只看退出码是不够的**：
2026-09-29 实测发现 detect-secrets 在非 git 目录里会静默扫 0 个文件并 exit 0（它默认只枚举
git 跟踪文件），于是"exit 0"可以来自"什么都没扫"——门禁变摆设。这里锁住补充的非空性守卫：
基线里有 finding 而报 0 处扫描，必须判红。

真实端到端（真扫描、真 staging）由 `scripts/verify_delivery.py` 本体覆盖，本文件不依赖
detect-secrets 可执行文件。
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from scripts import verify_delivery as vd

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


class _Proc:
    def __init__(self, returncode: int, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def _staging(tmp_path: Path, findings: int) -> Path:
    staging = tmp_path / "staging"
    (staging / "scripts").mkdir(parents=True)
    (staging / "scripts" / "gen_secrets_baseline.py").write_text("# stub\n", encoding="utf-8")
    items = [
        {"type": "Secret Keyword", "filename": f"src/s{i}.py", "hashed_secret": str(i) * 40}
        for i in range(findings)
    ]
    results = {item["filename"]: [item] for item in items}
    (staging / ".secrets.baseline").write_text(
        json.dumps({"version": "1.5.0", "results": results}), encoding="utf-8"
    )
    return staging


def _fake_check(monkeypatch: pytest.MonkeyPatch, proc: _Proc) -> dict[str, Any]:
    seen: dict[str, Any] = {}

    def _run(cmd: list[str], **_kw: Any) -> _Proc:
        seen["cmd"] = cmd
        seen["cwd"] = _kw.get("cwd")
        return proc

    monkeypatch.setattr(vd, "subprocess", SimpleNamespace(run=_run))
    return seen


class TestNonVacuityGuard:
    def test_empty_scan_with_nonempty_baseline_is_red(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        staging = _staging(tmp_path, findings=3)
        _fake_check(
            monkeypatch,
            _Proc(0, "✅ 基线核对通过：当前扫描 0 处 finding 全部在 .secrets.baseline 内\n"),
        )

        ok, detail = vd.check_delivery_secrets(staging)

        assert ok is False, "基线有 3 条 finding 却报 0 处扫描，只可能是扫描面为空"
        assert "空扫描" in detail and "3" in detail

    def test_real_scan_passes(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        staging = _staging(tmp_path, findings=3)
        _fake_check(
            monkeypatch,
            _Proc(0, "✅ 基线核对通过：当前扫描 3 处 finding 全部在 .secrets.baseline 内\n"),
        )

        ok, detail = vd.check_delivery_secrets(staging)

        assert ok is True
        assert "3 处" in detail, "成功时回显扫描条数，便于人工判断非空"

    def test_check_failure_reports_first_stderr_line(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        staging = _staging(tmp_path, findings=3)
        _fake_check(
            monkeypatch,
            _Proc(1, "", "❌ 基线外新发现 2 处疑似密钥：\n   src/leaked.py  abcd\n"),
        )

        ok, detail = vd.check_delivery_secrets(staging)

        assert ok is False
        assert "src/leaked.py" not in detail and "基线外新发现" in detail, (
            "回显首行即可（明细在交付仓 CI 日志里），避免 A1 报告被密钥清单撑爆"
        )

    def test_missing_script_is_red(self, tmp_path: Path) -> None:
        ok, detail = vd.check_delivery_secrets(tmp_path)

        assert ok is False
        assert "gen_secrets_baseline.py" in detail

    def test_check_runs_delivery_script_in_staging_cwd(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        staging = _staging(tmp_path, findings=1)
        seen = _fake_check(
            monkeypatch,
            _Proc(0, "✅ 基线核对通过：当前扫描 1 处 finding 全部在 .secrets.baseline 内\n"),
        )

        vd.check_delivery_secrets(staging)

        assert seen["cwd"] == staging, "必须跑交付树里那份脚本、cwd 为 staging（= CI 口径）"
        assert str(seen["cmd"][1]).replace("\\", "/").endswith("scripts/gen_secrets_baseline.py")
