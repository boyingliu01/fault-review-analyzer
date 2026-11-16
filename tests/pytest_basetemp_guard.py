"""仓内 --basetemp 命名守卫：仓内只允许一个固定名，杜绝临时目录按后缀增殖。

背景（2026-11-16）：一次工作区清理扫出 25 个 `.pytest-tmp*` 目录、约 177MB。
成因不是 pytest 本身，而是每轮随手换后缀（`-gate2`、`-verify7`、`-p4`）：
pytest 只清理**同名**的旧 basetemp，新名字永远清不到；`.gitignore` 里的
`.pytest-tmp*/` 又让它们对 `git status` 隐形，于是只增不减。

规则（fail-closed）：
- `--basetemp` 落在仓库内时，仓库根下的**第一级目录名**只允许 `.pytest-tmp`
  （日常跑测）或 `.pytest-tmp-ci`（`scripts/verify_ci_locally.py` 专用）；
  其下的子目录不受限——xdist 会给每个 worker 传 `<basetemp>/popen-gwN`；
- 落在仓库外不受限——需要并发跑两份时把 basetemp 指到仓外即可；
- 不传 `--basetemp` 不受影响（CI/Linux 默认走系统临时目录）。

由 `tests/conftest.py::pytest_configure` 调用；违规即 `pytest.UsageError`
（exit 4），且在 pytest 创建任何临时目录之前失败。
"""

from __future__ import annotations

import os
from pathlib import Path

ALLOWED_IN_REPO_BASETEMPS = frozenset({".pytest-tmp", ".pytest-tmp-ci"})


def validate_basetemp(basetemp: str | None, cwd: Path, repo_root: Path) -> str | None:
    """合规返回 None；违规返回给人看的中文错误消息。"""
    if not basetemp:
        return None
    raw = Path(basetemp)
    resolved = (raw if raw.is_absolute() else cwd / raw).resolve()
    root = repo_root.resolve()
    target = os.path.normcase(str(resolved))
    root_key = os.path.normcase(str(root))
    inside_repo = target == root_key or target.startswith(root_key + os.sep)
    if not inside_repo:
        return None
    for name in ALLOWED_IN_REPO_BASETEMPS:
        allowed_dir = os.path.normcase(str(root / name))
        if target == allowed_dir or target.startswith(allowed_dir + os.sep):
            return None
    allowed = "、".join(sorted(ALLOWED_IN_REPO_BASETEMPS))
    return (
        f"仓内 --basetemp 只允许 {allowed}（本次为 {basetemp!s}）。"
        "换名字会让每轮都留下永不清理的临时目录——pytest 只清空同名目录，"
        ".gitignore 又让它们对 git status 隐形。"
        "需要并发跑两份时，请把 --basetemp 指到仓库外。"
    )
