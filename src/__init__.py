"""Fault Review Analyzer - AI驱动的故障复盘分析工具

## `__version__` 的唯一事实源是 `pyproject.toml`

2026-10-03 实测：本文件曾硬编码 `"0.1.0"`，而 `pyproject.toml` 已是 `0.5.0`
⇒ `fault-analyzer --version` 对一个 v0.5.0 的发行版**报 0.1.0**。
三个读数互不相同（`pyproject` 0.5.0／本文件 0.1.0／已安装 dist 0.4.0），
正是本仓点名过的 `fail_under` 式双写漂移。

故改为运行时从**已安装的发行版元数据**取（`pyproject.toml` 的 `version` 是构建时
写进元数据的那一份，即唯一事实源），并在未安装（如直接跑源码树）时回落到显式常量，
避免 `import src` 因元数据缺失而抛异常。

⚠️ 本仓没有 `scripts/sync-version.cjs`（xp-gate Gate 0 的提示里提到了它，但文件不存在），
所以**不能**靠"跑同步脚本"来消分歧 —— 让读取端指向唯一事实源才是可靠做法。
"""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

#: 分发名（`pyproject.toml` 的 `[project].name`）
_DIST_NAME = "fault-review-analyzer"

#: 未安装（直接跑源码树）时的回落值。**只在此处出现一次**，避免第二份漂移源。
_FALLBACK_VERSION = "0.5.0"


def _resolve_version() -> str:
    """从已安装元数据取版本；取不到则回落到 `_FALLBACK_VERSION`。

    回落是**刻意**的：源码树直接运行时没有 dist 元数据，此时若抛异常会让
    `import src` 整体不可用（牵连所有测试与 CLI）；回落到常量至少保证可用，
    且该常量本身在 `tests/test_version_consistency.py` 里被钉住与 `pyproject` 一致。
    """
    try:
        return version(_DIST_NAME)
    except PackageNotFoundError:
        return _FALLBACK_VERSION


__version__ = _resolve_version()
