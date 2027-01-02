"""SQLite 连接初始化（JobStore 与 CacheManager 共用）。"""

from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


def connect_sqlite(db_path: Path) -> sqlite3.Connection:
    """建目录、开单连接并设置 Row 工厂；调用方负责锁与 PRAGMA。"""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path, check_same_thread=False, timeout=5.0)
    connection.row_factory = sqlite3.Row
    return connection
