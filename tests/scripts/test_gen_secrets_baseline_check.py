"""`gen_secrets_baseline.py --check` 的门禁语义（批次11 / M2 security job）。

CI 的 security job 用 `--check` 判定"仓库里出现了基线外的疑似密钥"。这里锁五条契约：

1. 基线外有新 finding → 退出码 1，且报错里点名文件（CI 日志要能直接定位）；
2. 全部已知 → 退出码 0；
3. **同一 `(filename, hashed_secret)` 只换行号 → 仍然 0**。这条是本门禁可用性的关键：
   若按行号比对，任何一次挪行都会把无关 PR 变红，几天后就会被 --no-verify 绕过；
4. 基线文件不存在 → 退出码 2（与"发现密钥"区分开，避免把环境问题报成安全事故）。
5. 已安装工具版本 ≠ 基线 `version` → 同样退出码 2；插件集变了，比对结果本身就不可信。

对应实测事实：改造前 CI 用的是 `detect-secrets scan --baseline .secrets.baseline`，
该命令**永远退出 0**（它只是把更新后的基线打到 stdout），所以基线早已落后 4 处
（`docs/observability_guide.md` 的日志样例 + `src/cli/commands/config.py` 的 3 个
环境变量名字面量）而 CI 一直全绿 —— 正是本测试要防的"摆设门禁"。
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest

from scripts import gen_secrets_baseline as gen

if TYPE_CHECKING:
    from pathlib import Path


def _finding(filename: str, hashed: str, line: int) -> dict[str, Any]:
    return {
        "type": "Secret Keyword",
        "filename": filename,
        "hashed_secret": hashed,
        "is_verified": False,
        "line_number": line,
        "is_added": False,
        "is_removed": False,
    }


def _baseline(*findings: dict[str, Any]) -> dict[str, Any]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for finding in findings:
        grouped.setdefault(str(finding["filename"]), []).append(finding)
    return {"version": "1.5.47", "results": grouped, "generated_at": "2026-09-17T00:00:00Z"}


@pytest.fixture
def committed_baseline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """把模块指向 tmp 目录下的假基线，并让扫描过程完全离线可编排。"""
    baseline = tmp_path / ".secrets.baseline"
    monkeypatch.setattr(gen, "BASELINE", baseline)
    return baseline


def _fake_scan(monkeypatch: pytest.MonkeyPatch, fresh: dict[str, Any]) -> None:
    monkeypatch.setattr(gen, "_scan", lambda _exe: fresh)


class TestCheckExitCode:
    """--check 的退出码语义。"""

    def test_new_finding_outside_baseline_fails(
        self, committed_baseline: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
    ) -> None:
        committed_baseline.write_text(
            json.dumps(_baseline(_finding("src/known.py", "a" * 40, 10))), encoding="utf-8"
        )
        _fake_scan(
            monkeypatch,
            _baseline(
                _finding("src/known.py", "a" * 40, 10),
                _finding("src/leaked.py", "b" * 40, 3),  # 基线外
            ),
        )

        assert gen._check("detect-secrets") == 1
        err = capsys.readouterr().err
        assert "src/leaked.py" in err, "报错必须点名新发现的文件，否则 CI 日志无法定位"
        assert "src/known.py" not in err.split("基线外新发现")[1], "已知项不得被重复报告"

    def test_known_findings_pass(
        self, committed_baseline: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        finding = _finding("src/known.py", "c" * 40, 10)
        committed_baseline.write_text(json.dumps(_baseline(finding)), encoding="utf-8")
        _fake_scan(monkeypatch, _baseline(dict(finding)))

        assert gen._check("detect-secrets") == 0

    def test_line_move_alone_does_not_fail(
        self, committed_baseline: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """挪行不等于新密钥：按 (filename, hashed_secret) 比对才不会被告警疲劳淹没。"""
        committed_baseline.write_text(
            json.dumps(_baseline(_finding("src/known.py", "d" * 40, 10))), encoding="utf-8"
        )
        _fake_scan(monkeypatch, _baseline(_finding("src/known.py", "d" * 40, 888)))

        assert gen._check("detect-secrets") == 0

    def test_missing_baseline_is_distinct_exit_code(
        self, committed_baseline: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
    ) -> None:
        _fake_scan(monkeypatch, _baseline())

        assert gen._check("detect-secrets") == 2  # 基线不存在，不是"发现密钥"
        assert ".secrets.baseline" in capsys.readouterr().err

    def test_version_mismatch_is_not_reported_as_secret(
        self, committed_baseline: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
    ) -> None:
        """工具版本与基线版本不一致时结果不可信，必须报成环境问题而不是"新密钥"。"""
        stale = _baseline(_finding("src/known.py", "e" * 40, 10))
        stale["version"] = "1.4.0"
        committed_baseline.write_text(json.dumps(stale), encoding="utf-8")
        _fake_scan(monkeypatch, _baseline(_finding("src/known.py", "e" * 40, 10)))

        assert gen._check("detect-secrets") == 2
        err = capsys.readouterr().err
        assert "版本不一致" in err and "新发现" not in err


class TestCheckIsWiredIntoCli:
    """`--check` 必须是真开关，而不是一个永远走生成的假参数。"""

    def test_check_flag_short_circuits_before_writing(
        self, committed_baseline: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[str] = []

        def _scan_spy(_exe: str) -> dict[str, Any]:
            calls.append("scan")
            return _baseline()

        monkeypatch.setattr(gen, "_find_detect_secrets", lambda: "detect-secrets")
        monkeypatch.setattr(gen, "_scan", _scan_spy)

        assert gen.main(["--check"]) == 2  # 基线不存在 → 2，且没有落盘
        assert not committed_baseline.exists(), "--check 不允许写基线文件"
        assert calls == [], "基线缺失时应提前失败，不必扫描整库"

        committed_baseline.write_text(json.dumps(_baseline()), encoding="utf-8")
        assert gen.main(["--check"]) == 0
        assert calls == ["scan"], "--check 走到扫描才算真的核对"

    def test_default_mode_still_generates(
        self, committed_baseline: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(gen, "_find_detect_secrets", lambda: "detect-secrets")
        monkeypatch.setattr(gen, "_scan", lambda _exe: _baseline())

        assert gen.main([]) == 0
        assert committed_baseline.exists(), "不带 --check 时仍是生成器"
