"""发布硬门禁（REQ-9 / 设计 §8.2）：没有 CI 自动写入，没有代码自动开锁。

三条都可判假：
1. workflow 全文不含 `DEVCLOUD_WRITEBACK_ALLOW`（CI 永不放行 `--apply`）；
2. 全仓只有 runner 读这个变量，且没有"默认开/由 CI 推断"的路径；
3. 锁目录与仓库根 `st_dev` 比较：不一致/不可判 ⇒ exit 1。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import TYPE_CHECKING

import yaml

from src.config.manager import REPO_ROOT

if TYPE_CHECKING:
    from types import ModuleType

    import pytest

WORKFLOWS = Path(".github/workflows")
SWITCH = "DEVCLOUD_WRITEBACK_ALLOW"


def _scan_sources() -> dict[Path, str]:
    files = [p for p in (REPO_ROOT / "src").rglob("*.py") if p.is_file()]
    return {p: p.read_text(encoding="utf-8") for p in files}


# @test REQ-9
class TestCiNeverEnablesWrites:
    def test_workflows_do_not_mention_the_switch(self) -> None:
        offenders = []
        for path in sorted((REPO_ROOT / WORKFLOWS).glob("*.y*ml")):
            text = path.read_text(encoding="utf-8")
            if SWITCH in text.upper():
                offenders.append(path.name)
        assert not offenders, (
            f"以下 workflow 出现了 {SWITCH}：{offenders}；"
            "CI 一旦设置它，自动化就能真实写入内部平台——这是双钥匙的硬门禁"
        )

    def test_only_runner_reads_the_switch(self) -> None:
        readers = [
            p.relative_to(REPO_ROOT).as_posix() for p, t in _scan_sources().items() if SWITCH in t
        ]
        assert readers == ["src/publish/runner.py"], (
            f"读取 {SWITCH} 的文件应只有 src/publish/runner.py，实际：{readers}"
        )

    def test_runner_never_assigns_or_infers_the_switch(self) -> None:
        text = (REPO_ROOT / "src/publish/runner.py").read_text(encoding="utf-8")
        assert f'"{SWITCH}" = ' not in text and f"{SWITCH}] =" not in text, (
            f"runner 不得给 {SWITCH} 赋值（自动开启等于拆掉第二把钥匙）"
        )
        assert "GITHUB_ACTIONS" in text and "CI_DISABLED_MESSAGE" in text


def _load_checker() -> ModuleType:
    path = REPO_ROOT / "scripts/check_publish_lock_root.py"
    spec = importlib.util.spec_from_file_location("check_publish_lock_root", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestLockRootSelfCheck:
    def test_same_volume_passes(self, tmp_path: Path) -> None:
        """同卷必须放行，且先建目录、探针不留残留。

        两个锚点都取 `tmp_path`：宿主的 TEMP 与仓库可能不同卷（本机仓库 D:、TEMP C:），
        拿真实 `REPO_ROOT` 配 `tmp_path` 会造出一条依赖宿主磁盘布局的假门禁——
        带 `--basetemp=<仓内目录>` 跑绿、门禁默认 basetemp 跑红。
        """
        module = _load_checker()
        ok, message = module.check(tmp_path, tmp_path / "locks")
        assert ok is True, message
        assert (tmp_path / "locks").is_dir(), "自检应先建出目录再比较"
        assert list((tmp_path / "locks").iterdir()) == [], "可写探针不得留残留文件"

    def test_default_lock_dir_is_relative_to_repo_root(self) -> None:
        """缺省锁目录必须是相对路径：`REPO_ROOT / DEFAULT_LOCK_DIR` 才由构造保证同卷。

        改成绝对路径（例如指向共享盘）就能绕过发布自检的同卷前提，故在此钉住。
        """
        from src.publish.lock import DEFAULT_LOCK_DIR

        assert not Path(DEFAULT_LOCK_DIR).is_absolute(), (
            f"DEFAULT_LOCK_DIR={DEFAULT_LOCK_DIR!r} 是绝对路径，脱离仓库根后同卷判据失去意义"
        )

    def test_default_dir_is_shared_with_lock_module(self) -> None:
        from src.publish.lock import DEFAULT_LOCK_DIR

        module = _load_checker()
        assert module.DEFAULT_LOCK_DIR == DEFAULT_LOCK_DIR

    def test_unwritable_lock_root_fails(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        module = _load_checker()

        def _denied(_path: Path) -> None:
            raise PermissionError("denied")

        monkeypatch.setattr(module, "_probe_writable", _denied)
        ok, message = module.check(REPO_ROOT, tmp_path / "locks")
        assert ok is False
        assert "不可用" in message
        assert "denied" in message

    def test_different_volume_fails(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        module = _load_checker()
        monkeypatch.setattr(module, "_device", lambda path: 1 if Path(path) == REPO_ROOT else 2)
        ok, message = module.check(REPO_ROOT, tmp_path / "locks")
        assert ok is False
        assert "不在同一卷" in message

    def test_unavailable_lock_root_fails(self, tmp_path: Path) -> None:
        module = _load_checker()
        blocker = tmp_path / "blocker"
        blocker.write_text("not a directory", encoding="utf-8")
        ok, message = module.check(REPO_ROOT, blocker / "locks")
        assert ok is False
        assert "无法判定" in message

    def test_main_exit_codes(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        module = _load_checker()
        # 同上：把仓库根锚点也搬到 tmp_path 所在的卷，退出码才不随宿主磁盘布局漂移。
        monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
        assert module.main(["--lock-root", str(tmp_path / "locks")]) == 0
        assert capsys.readouterr().out.startswith("OK ")

        blocker = tmp_path / "file"
        blocker.write_text("x", encoding="utf-8")
        assert module.main(["--lock-root", str(blocker / "locks")]) == 1
        assert capsys.readouterr().out.startswith("FAIL ")


class TestWorkflowIsReal:
    def test_ci_workflow_parses(self) -> None:
        path = REPO_ROOT / WORKFLOWS / "ci.yml"
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert isinstance(data, dict) and "jobs" in data
