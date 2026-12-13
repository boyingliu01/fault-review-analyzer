#!/usr/bin/env python
"""CLI 启动器：先按**仓库根优先**载入 `.env`，再执行 `fault-analyzer`。

#34 从仓库根 `run_cli.py` 收编而来。收编理由：它是 18 个根目录一次性脚本里**唯一
有真实用途**的那个——`fault-analyzer` 装好后的入口不读 `.env`，直接跑会因为拿不到
`DEVCLOUD_ACCESS_TOKEN` 而被 fail-closed 校验拒绝（见 AGENTS.md 的"配置口径"），于是
"改本机 `.env` 再跑一次"这件事缺一个入口。其余 17 个已按 #34 逐条处置（删/留）。

与原版的差异（都不是行为倒退）：
- **`.env` 路径按仓库根解析**，不再依赖 cwd。原版 `load_dotenv(override=True)` 用
  cwd 相对路径：从别的目录调用时会**静默不载入**，症状与"忘了配 token"完全一样。
- `override=True` 保留（这正是该启动器的语义：让 `.env` 赢过宿主里可能残留的旧值），
  但仅在 `.env` 真的存在时生效，避免覆盖宿主显式导出的环境变量却不给任何提示。
- 补 `main()` 与 `sys.exit(main())`：可被 `python -m`/测试 import 而不触发副作用。
"""

from __future__ import annotations

import sys
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    """载入 `.env` 后运行 CLI。"""
    env_file = REPO_ROOT / ".env"
    if env_file.is_file():
        load_dotenv(env_file, override=True)

    from src.cli.main import app

    app()
    return 0


if __name__ == "__main__":
    sys.exit(main())
