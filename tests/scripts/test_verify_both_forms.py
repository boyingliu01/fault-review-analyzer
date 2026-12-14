"""`scripts/verify_both_forms.py` 的判据锁。

## 为什么这个脚本也要测

它做的是**破坏性动作**：把公司资产临时移出仓库，跑测试，再移回来。
一旦恢复逻辑有 bug，用户的核心资产会留在临时目录里被清理掉——那是不可接受的。

所以本文件重点锁**恢复**，而不是"跑得通"：

1. 正常路径：移走 → 恢复 → 文件都回来了；
2. **异常路径**：测试跑挂了，也必须恢复（`finally` 语义）；
3. 缺席资产：本来就不存在的路径不能被当成"已移走"去恢复，也不能报错；
4. 计数解析：pytest 输出解析正确，解析不到时给 0 而不是崩。

## 不测什么

不真的跑 pytest（几分钟），而是替换 `_pytest_output`。用假数据验证
**编排逻辑**——真跑由脚本本身负责，属于手工动作。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "verify_both_forms.py"


@pytest.fixture(scope="module")
def mod() -> Any:
    spec = importlib.util.spec_from_file_location("verify_both_forms_ut", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class TestParseCounts:
    """计数只用于展示，但展示错了会误导人判断"哪些没验证"。"""

    def test_parses_full_summary(self, mod: Any) -> None:
        out = "= 3606 passed, 191 skipped, 32 warnings in 64s ="
        assert mod._parse_counts(out) == (3606, 0, 191, 0)

    def test_parses_failures(self, mod: Any) -> None:
        out = "== 2 failed, 3605 passed, 191 skipped, 32 warnings in 77s =="
        assert mod._parse_counts(out) == (3605, 2, 191, 0)

    def test_parses_errors(self, mod: Any) -> None:
        assert mod._parse_counts("1 passed, 3 error in 1s")[3] == 3

    def test_missing_means_zero(self, mod: Any) -> None:
        assert mod._parse_counts("完全无关的输出") == (0, 0, 0, 0)


class TestStashAndRestore:
    """恢复是脚本的**安全性质**，必须逐条锁住。"""

    def test_moved_paths_come_back(self, mod: Any, tmp_path: Path, monkeypatch: Any) -> None:
        asset = tmp_path / "asset.txt"
        asset.write_text("公司资产", encoding="utf-8")
        monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)

        moved = mod._stash(["asset.txt"], tmp_path / "stash")
        assert moved and not asset.exists(), "移走后原位置应为空"

        assert mod._restore(moved) == []
        assert asset.read_text(encoding="utf-8") == "公司资产"

    def test_absent_path_is_skipped_quietly(
        self, mod: Any, tmp_path: Path, monkeypatch: Any
    ) -> None:
        """本来就不存在的路径：不当作"已移走"，也不报错。"""
        monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
        assert mod._stash(["not-there.txt"], tmp_path / "stash") == []

    def test_restore_detects_missing_source(self, mod: Any, tmp_path: Path) -> None:
        """恢复失败必须被报出来——静默失败会让人以为资产还在。"""
        src = tmp_path / "gone.txt"  # 从未存在
        dst = tmp_path / "stash" / "gone.txt"
        assert mod._restore([(src, dst)]) != [], "源不存在却没报错，恢复失败会被吞掉"


class TestRunFormRestoresOnFailure:
    """**异常路径也必须恢复**：测试挂掉时把资产留在临时目录是不可接受的。"""

    def test_restores_even_when_pytest_output_is_garbage(
        self, mod: Any, tmp_path: Path, monkeypatch: Any, capsys: Any
    ) -> None:
        # 按真实布局建：`<root>/data/standards/production/`（`_stash` 用 REPO_ROOT 拼路径）
        asset = tmp_path / "data" / "standards" / "production"
        asset.mkdir(parents=True)
        (asset / "x_standards.json").write_text("{}", encoding="utf-8")
        monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
        monkeypatch.setattr(mod, "PUBLIC_ABSENT", ("data/standards/production",))
        # 模拟"测试跑挂了"：退出码非 0、输出无法解析
        monkeypatch.setattr(mod, "_pytest_output", lambda: ("完全无关的输出", 1))

        result = mod.run_form("公开形态", hide_public=True, quiet=True)

        assert not result.ok, "退出码非 0 时应判失败"
        restored = tmp_path / "data" / "standards" / "production" / "x_standards.json"
        assert restored.is_file(), "测试失败后资产没恢复——这是最坏的情况"

    def test_internal_form_moves_nothing(self, mod: Any, monkeypatch: Any) -> None:
        """内部形态不该动任何文件。"""
        calls: list[list[str]] = []
        monkeypatch.setattr(mod, "_stash", lambda paths, _stash_dir: calls.append(paths) or [])
        monkeypatch.setattr(mod, "_pytest_output", lambda: ("1 passed in 1s", 0))
        mod.run_form("内部形态", hide_public=False, quiet=True)
        assert calls == [], "内部形态不应调用 _stash"
