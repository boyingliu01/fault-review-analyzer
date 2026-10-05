"""`[tool.ruff].exclude` 的**只减不增**锁（#34）。

为什么需要它：exclude 清单是"这个文件退出 lint 门禁"的**唯一记录**。清单本身没有
任何机制防止下一个人往里加一行——加一行当时毫无感觉，代价是把一个新文件永久移出
静态检查面。历史上这张清单长到 **18 个根目录脚本**，而其中 `playwright.config.py`
带着 2 处 F821（`pytest` 未 import，函数里的 fixture 装饰器根本求值不了）躺了很久，
没有任何门禁报过（它被排除了）。

本文件锁三件事，照 #9 门禁（`tests/test_scripts_type_scope.py`）的等值/上限写法：

1. **不许新增**：清单条数 ≤ 上限常量（`_MAX_EXCLUDE_ENTRIES`）。
2. **上限与实物等值**：删了条目必须同步把上限调小，否则余量可以被重新吃掉而无人察觉。
3. **不许"象征性新增"**：清单里每一条都必须能被**真·正则/真 ruff** 判定，
   而不是写一行无效的（如重复项、已不存在的路径）。已删除的路径留在清单里等于
   陈旧记账——下一个人会以为那里还有豁免面。

第 3 条的"文件存在性"只对**非通配**条目断言：清单里大量是 `*.yaml`、`.qoder`
这类扩展名/目录规则，它们的合法性由 ruff 自己负责。逐文件条目（`xxx.py`，
含 `/` 的路径）必须真实存在。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import pytest

if TYPE_CHECKING:
    from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parents[1]
PYPROJECT = REPO_ROOT / "pyproject.toml"


def _tomllib() -> ModuleType:
    """按**函数内** `importorskip` 取 `tomllib` —— 本仓已定案的 3.10 兼容写法。

    ⚠️ `tomllib` 是 **3.11+** 标准库，而本仓最低支持 3.10。两种错误写法都踩过：

    - **模块头 `import tomllib`** ⇒ 3.10 上整个文件**收集期报错**
      （`ModuleNotFoundError`，且 pytest 报的是 collection error 不是 skip）。
      本文件在 2026-10-03 的 v0.5.0 提交里正是这么写的，CI **test (3.10)** 当场红。
    - **模块头 `pytest.importorskip("tomllib")`** ⇒ 整文件**静默消失**（skip 算绿），
      于是"锁"在最需要它的版本上不存在，且没有任何报警。

    故一律在**用到它的函数内** `importorskip`：3.10 上相关用例 skip（可见、带原因），
    其余断言照常执行。判据以 `5d6a919`（同族修复）为范本。
    """
    module = pytest.importorskip(
        "tomllib", reason="tomllib 为 3.11+ 标准库，3.10 上跳过读 pyproject 的判据"
    )
    return cast("ModuleType", module)


# ---------------------------------------------------------------------------
# 上限：**只减不增**。#34 落地后该清单的逐文件根目录条目已清零。
# ---------------------------------------------------------------------------
# 当前值 = 实测条数（见文件末尾的 TestExcludeLockIsCurrentlySatisfied）。
# 删条目的正确动作：把这里改小。加条目的正确动作：先改这条注释说明理由，再改数字
# ——但绝大多数情况下**应该去修那个文件**，而不是把它排除掉。
# 2026-10-06（#63）：61 → 60，移出的是 `scripts/parse_standards.py` —— 它是
# `data/standards/production/*.json`（安全规则的下界）的唯一生成链路，被排除就等于
# "产出这套下界的代码从不被静态检查"。移出后修掉 5 条 E741/F841，重跑产物 sha256 不变
# （⇒ 排除它从来不是"因为它修不动"，只是没人看过它）。
_MAX_EXCLUDE_ENTRIES = 60

# 扩展名/目录型规则（非逐文件），其存在性不按文件断言
_WILDCARD_MARKERS = ("*",)


def _exclude_entries() -> list[str]:
    with PYPROJECT.open("rb") as fh:
        cfg = _tomllib().load(fh)
    return [str(e) for e in cfg["tool"]["ruff"]["exclude"]]


def _is_per_file_entry(entry: str) -> bool:
    """是不是"逐文件"条目（`foo.py` / `a/b.py`），相对通配规则而言。"""
    if any(marker in entry for marker in _WILDCARD_MARKERS):
        return False
    return entry.endswith(".py")


class TestExcludeOnlyShrinks:
    """① 不许新增 ② 上限等值。"""

    def test_entry_count_within_limit(self) -> None:
        entries = _exclude_entries()
        assert len(entries) <= _MAX_EXCLUDE_ENTRIES, (
            f"[tool.ruff].exclude 有 {len(entries)} 条，超过上限 {_MAX_EXCLUDE_ENTRIES}。\n"
            f"这等于让文件退出 lint 门禁。默认动作是**修那个文件**；"
            f"只有确实无法修时才动上限，并在 pyproject 注释里写明理由。\n"
            f"当前清单：{entries}"
        )

    def test_limit_equals_actual_count(self) -> None:
        """等值断言：删条目必须同步调小上限，否则余量可被静默吃掉。"""
        entries = _exclude_entries()
        assert len(entries) == _MAX_EXCLUDE_ENTRIES, (
            f"上限常量 {_MAX_EXCLUDE_ENTRIES} != 实际 {len(entries)} 条。\n"
            "删掉条目后请把 `_MAX_EXCLUDE_ENTRIES` 一起调小——"
            "否则'只减不增'这条约束留出了可以被慢慢吃掉的余量"
        )

    def test_root_directory_scripts_are_fully_cleared(self) -> None:
        """#34 的核心判据：根目录逐文件条目必须为**空**。

        这条不是"当前恰好为空"，而是**方向性锁**：任何把根目录脚本重新排除进
        清单的改动都会在这里变红，并指向 #34 的处置口径（删或收编进 scripts/）。
        """
        root_entries = [
            e
            for e in _exclude_entries()
            if _is_per_file_entry(e) and "/" not in e.replace("\\", "/")
        ]
        assert root_entries == [], (
            f"exclude 里又出现了根目录脚本：{root_entries}。\n"
            "#34 已把这 18 个逐条处置完（删/收编进 scripts/），口径见 "
            "output/issue-34-acceptance.md。新增根目录脚本请直接放进 scripts/ 并保持 "
            "lint 清洁，**不要**把它排除掉"
        )


class TestExcludeEntriesAreReal:
    """③ 不许陈旧记账 / 无效条目。"""

    def test_no_duplicate_entries(self) -> None:
        entries = _exclude_entries()
        duplicates = sorted({e for e in entries if entries.count(e) > 1})
        assert not duplicates, f"exclude 里有重复条目：{duplicates}"

    def test_per_file_entries_point_at_existing_paths(self) -> None:
        """逐文件条目必须真实存在——已删除的文件留在清单里是陈旧记账。"""
        missing = sorted(
            e for e in _exclude_entries() if _is_per_file_entry(e) and not (REPO_ROOT / e).is_file()
        )
        assert not missing, (
            f"exclude 里这些路径已不存在：{missing}。\n"
            "文件删了就要把对应条目一起删掉，否则清单在说谎："
            "它宣称那里还有需要豁免的东西"
        )

    def test_scripts_type_scope_exemptions_still_in_exclude(self) -> None:
        """与 `tests/test_scripts_type_scope.py` 的耦合面：被 mypy 豁免的模块
        必须**同时**在 ruff exclude 里（否则会出现"绕过了 ruff 但没过 mypy"的缝）。"""
        with PYPROJECT.open("rb") as fh:
            cfg = _tomllib().load(fh)
        overrides: list[dict[str, Any]] = cfg["tool"]["mypy"]["overrides"]
        exempt_modules: list[str] = []
        for override in overrides:
            if override.get("ignore_errors") is True:
                exempt_modules.extend(override.get("module", []))

        entries = set(_exclude_entries())
        for module in exempt_modules:
            rel = module.replace(".", "/") + ".py"
            assert rel in entries, (
                f"mypy 豁免了 {module}，但 {rel} 不在 ruff exclude 里："
                "同一个文件不能只逃过一侧的门禁"
            )


class TestExcludeLockIsCurrentlySatisfied:
    """把上面三条锁在**真实 ruff 调用**上复验一遍（防止纯文本断言自说自话）。"""

    def test_ruff_actually_checks_root_python_files(self) -> None:
        """根目录的 .py 现在必须真的进 ruff 的面。

        判据用真 ruff：造一个临时根目录脚本，`ruff check` 必须能看见它
        （而不是被 exclude 吞掉）。这是"exclude 真的空了"的行为验证，
        与上面读 toml 的文本断言互补。
        """
        probe = REPO_ROOT / "_exclude_lock_probe.py"
        try:
            probe.write_text("import os\n", encoding="utf-8")  # F401 必然命中
            result = subprocess.run(  # noqa: S603 - 固定 argv，无 shell 注入面
                [sys.executable, "-m", "ruff", "check", probe.name],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            assert "F401" in (result.stdout + result.stderr), (
                "临时根目录脚本没有被 ruff 检查到——说明根目录仍在被 exclude 吞掉。\n"
                f"stdout={result.stdout}\nstderr={result.stderr}"
            )
        finally:
            probe.unlink(missing_ok=True)

    def test_repo_ruff_face_is_clean(self) -> None:
        """已跟踪面（含仓库根、scripts/、tests/）当前必须是绿的。

        ⚠️ 这里刻意**不用** `ruff check .`：仓库根还躺着本机未跟踪的 `.verify_*.py`
        探针草稿（在 `.gitignore` 面外），它们不属于交付物，红了也不该拦住门禁——
        用 `.` 会让本测试变成"某台机器的草稿状态"的假门禁。改用 `git ls-files`
        取**已跟踪**路径，与 CI 的实际门禁面（干净检出）一致。
        """
        tracked = subprocess.run(  # noqa: S603 - 固定 argv，无 shell 注入面
            ["git", "ls-files", "-z", "*.py"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            check=True,
        ).stdout.decode("utf-8")
        paths = [p for p in tracked.split("\0") if p and (REPO_ROOT / p).is_file()]
        assert paths, "git ls-files 没列出任何 py 文件——判据本身失效了"

        result = subprocess.run(  # noqa: S603
            [sys.executable, "-m", "ruff", "check", "--no-cache", *paths],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert result.returncode == 0, (
            f"已跟踪的 py 面 `ruff check` 判红（exclude 收窄后这些是新暴露的问题，"
            f"共 {len(paths)} 个文件）：\n{result.stdout}\n{result.stderr}"
        )


if __name__ == "__main__":  # pragma: no cover - 手工复核用
    pytest.main([__file__, "-v"])
