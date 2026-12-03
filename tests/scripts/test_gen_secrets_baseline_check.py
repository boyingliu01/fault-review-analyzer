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
import os
from types import SimpleNamespace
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
    return {"version": "1.5.0", "results": grouped, "generated_at": "2026-09-17T00:00:00Z"}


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


class _FakeProc:
    def __init__(self, returncode: int, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def _spy_scan(monkeypatch: pytest.MonkeyPatch, *, tracked: bool) -> dict[str, Any]:
    """接管 gen 模块的 subprocess：git 枚举面可控，scan 返回空基线。

    返回记录字典：`cmds` 是全部调用序列，`scan_kwargs` 是 scan 子进程收到的
    kwargs（含 `env`）——后者是 quotepath 回归锁唯一能观察到的事实来源。
    """
    record: dict[str, Any] = {"cmds": [], "scan_kwargs": {}}

    def _run(cmd: list[str], **kw: Any) -> _FakeProc:
        record["cmds"].append(list(cmd))
        if "ls-files" in cmd:
            return _FakeProc(0, "src/a.py\n" if tracked else "")
        record["scan_kwargs"] = kw
        return _FakeProc(0, json.dumps(_baseline()))

    monkeypatch.setattr(gen, "subprocess", SimpleNamespace(run=_run))
    return record


class TestScanTreeEnumerationMode:
    """`scan_tree` 的枚举面与子进程环境：两处都可能让扫描"少扫但看起来正常"。

    ① `--all-files` 判据：枚举面为空时必须显式补上，否则扫描静默为空 = 假门禁。
    实测事实（2026-09-29 #41）：detect-secrets 1.5.0 在非 git 目录里 `scan` 只往 stderr
    警告一句 "Did not detect git repository"，然后产出**空 results 并 exit 0**。构建器的
    交付基线重生成与 A6 都在临时目录里跑——按默认枚举会把交付基线变成空基线、把 `--check`
    变成"永远绿的空比对"。同批还修掉一类漏扫：目录在库内但整树未跟踪时（如
    `output/_tprime_staging`），默认枚举只比对"相对路径名是否撞上跟踪文件"，撞不上的
    文件根本不扫。

    ② `core.quotepath`：git 默认转义非 ASCII 路径，中文名文件进不了扫描面。
    """

    def test_repo_root_uses_git_enumeration(self) -> None:
        assert gen._git_lists_tracked_files(gen.REPO_ROOT) is True

    def test_non_repo_dir_has_no_enumeration(self, tmp_path: Path) -> None:
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")

        assert gen._git_lists_tracked_files(tmp_path) is False

    def test_all_files_added_when_git_enumerates_nothing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        record = _spy_scan(monkeypatch, tracked=False)

        gen.scan_tree(tmp_path, "detect-secrets")

        assert "--all-files" in record["cmds"][-1], (
            "非 git 目录不补 --all-files 就等于扫了 0 个文件"
        )

    def test_default_enumeration_kept_for_tracked_repo(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        record = _spy_scan(monkeypatch, tracked=True)

        gen.scan_tree(tmp_path, "detect-secrets")

        assert "--all-files" not in record["cmds"][-1], (
            "仓库根必须沿用 git 跟踪面，否则已入库基线的口径会被改掉"
        )

    def test_scan_subprocess_disables_quotepath(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """扫描子进程必须带 `core.quotepath=false`，否则中文名文件静默漏检。

        实测（2026-09-29 #41）：git 默认把非 ASCII 路径转义成 `"docs/\\347\\240..."`，
        detect-secrets 拿它与遍历时的真实路径对不上，4 个中文名文件（含
        `docs/研发云集成改造方案.md` 的 `api_key` 合成占位）整库扫描查不到、
        单文件扫描却能抓到；基线 39 个键零非 ASCII 是旁证。
        """
        record = _spy_scan(monkeypatch, tracked=True)

        gen.scan_tree(tmp_path, "detect-secrets")

        env = record["scan_kwargs"]["env"]
        assert env["GIT_CONFIG_COUNT"] == "1"
        assert env["GIT_CONFIG_KEY_0"] == "core.quotepath"
        assert env["GIT_CONFIG_VALUE_0"] == "false"
        assert env["PATH"] == os.environ["PATH"], "注入不得顺手清掉继承环境"

    def test_windows_backslash_paths_are_normalized(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """--all-files 路径下 detect-secrets 回的是反斜杠键，规范化必须照旧吃下。"""
        raw = _baseline(_finding("src\\rules\\engine.py", "f" * 40, 10))
        monkeypatch.setattr(gen, "_git_lists_tracked_files", lambda _root: False)

        def _run(_cmd: list[str], **_kw: Any) -> _FakeProc:
            return _FakeProc(0, json.dumps(raw))

        monkeypatch.setattr(gen, "subprocess", SimpleNamespace(run=_run))

        result: Any = gen.scan_tree(tmp_path, "detect-secrets")

        assert list(result["results"]) == ["src/rules/engine.py"]
        assert result["results"]["src/rules/engine.py"][0]["filename"] == "src/rules/engine.py"


class TestBaselineInvalidationTriggers:
    """基线何时会失效：这一组是"我这次踩到的"那两个真实原因（PR #96 CI 首跑）。

    接入了新 CI job 后 CI 首跑 Secret Scanning 变红，本地复现才发现：
    ① 同一行的**内容**改了（变量名替换）⇒ hashed_secret 变 ⇒ 正确判红；
    ② `ruff format` 把 `# pragma: allowlist secret` 拆行挪走后 ⇒ 豁免失效 ⇒ 正确判红。
    两者都不是工具的 bug，而是"基线是逐行指纹"这一事实的必然后果。
    这组测试把这条语义钉住，避免以后有人误以为"基线过了就永远过"。
    """

    def test_same_line_content_change_fails(
        self, committed_baseline: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """同一文件同一行、命中内容变了（哈希不同）⇒ 判红，不能因"位置没动"就放过。"""
        committed_baseline.write_text(
            json.dumps(_baseline(_finding("cfg.json", "e" * 40, 20))), encoding="utf-8"
        )
        _fake_scan(monkeypatch, _baseline(_finding("cfg.json", "f" * 40, 20)))

        assert gen._check("detect-secrets") == 1

    def test_finding_removed_from_baselined_file_is_not_reported(
        self, committed_baseline: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """文件不再命中 ⇒ 不报（基线里多一条不会制造告警）。"""
        committed_baseline.write_text(
            json.dumps(_baseline(_finding("cfg.json", "g" * 40, 20))), encoding="utf-8"
        )
        _fake_scan(monkeypatch, _baseline())

        assert gen._check("detect-secrets") == 0
