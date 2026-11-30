r"""仓内 --basetemp 命名守卫：仓内只允许一个固定名，杜绝临时目录按后缀增殖。

背景（2026-11-16）：一次工作区清理扫出 25 个 `.pytest-tmp*` 目录、约 177MB。
成因不是 pytest 本身，而是每轮随手换后缀（`-gate2`、`-verify7`、`-p4`）：
pytest 只清理**同名**的旧 basetemp，新名字永远清不到；`.gitignore` 里的
`.pytest-tmp*/` 又让它们对 `git status` 隐形，于是只增不减。

规则（fail-closed）：
- `--basetemp` 落在仓库内时，仓库根下的**第一级目录名**只允许 `.pytest-tmp`
  （日常跑测）或 `.pytest-tmp-ci`（`scripts/verify_ci_locally.py` 专用）；
  其下的子目录不受限——xdist 会给每个 worker 传 `<basetemp>/popen-gwN`；
- 落在**工作区根目录**（仓库的上一级，例如包含多个项目的 `D:\projects`）时拒绝：
  2026-11-18 又扫出 8 个 `tmp-pytest-*`（207 个夹具仓、111MB），全是把 basetemp
  指到工作区根目录并每轮换后缀造成的；需要并发跑两份时请指到系统临时目录；
- 落在仓库与工作区之外（系统临时目录等）不受限；
- 不传 `--basetemp` 不受影响（CI/Linux 默认走系统临时目录）。

由 `tests/conftest.py::pytest_configure` 调用；违规即 `pytest.UsageError`
（exit 4），且在 pytest 创建任何临时目录之前失败。
"""

from __future__ import annotations

import os
from pathlib import Path

ALLOWED_IN_REPO_BASETEMPS = frozenset({".pytest-tmp", ".pytest-tmp-ci"})


def _is_under(target: str, parent: str) -> bool:
    return target == parent or target.startswith(parent + os.sep)


def _inside_repo_problem(target: str, root: Path, basetemp: str | None) -> str | None:
    for name in ALLOWED_IN_REPO_BASETEMPS:
        if _is_under(target, os.path.normcase(str(root / name))):
            return None
    allowed = "、".join(sorted(ALLOWED_IN_REPO_BASETEMPS))
    return (
        f"仓内 --basetemp 只允许 {allowed}（本次为 {basetemp!s}）。"
        "换名字会让每轮都留下永不清理的临时目录——pytest 只清空同名目录，"
        ".gitignore 又让它们对 git status 隐形。"
        "需要并发跑两份时，请把 --basetemp 指到仓库外。"
    )


def _workspace_problem(target: str, root: Path, basetemp: str | None) -> str | None:
    """仓库的上一级（工作区根）同样拒绝：那里的 tmp-pytest-* 会按后缀增殖。"""
    if not _is_under(target, os.path.normcase(str(root.parent))):
        return None
    return (
        f"--basetemp 不能放在工作区根目录（本次为 {basetemp!s}）。"
        "工作区根目录下的临时目录会随轮次改名不断增殖，且 pytest 只清理同名目录。"
        "请用仓内固定名（.pytest-tmp）或指到系统临时目录。"
    )


def validate_basetemp(basetemp: str | None, cwd: Path, repo_root: Path) -> str | None:
    """合规返回 None；违规返回给人看的中文错误消息。"""
    if not basetemp:
        return None
    raw = Path(basetemp)
    resolved = (raw if raw.is_absolute() else cwd / raw).resolve()
    root = repo_root.resolve()
    target = os.path.normcase(str(resolved))
    if _is_under(target, os.path.normcase(str(root))):
        return _inside_repo_problem(target, root, basetemp)
    return _workspace_problem(target, root, basetemp)
