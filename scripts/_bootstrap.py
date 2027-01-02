"""脚本入口 bootstrap：把仓库根加入 sys.path 并配置 UTF-8 标准流。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.utils.console import configure_utf8_stdio  # noqa: E402

configure_utf8_stdio()
