import json
import sqlite3
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from src.cache.models import CacheStatus

#: 两张同构表（#67 方案 A）：原始工单 `cache` 与分析产物 `analysis`。
#: 读/写路径此前各写一遍同样的 SQL 与过期口径，这里各收敛成一份。
_SELECT_CACHE = "SELECT * FROM cache WHERE task_id = ?"
_SELECT_ANALYSIS = "SELECT * FROM analysis WHERE task_id = ?"
_DELETE_EXPIRED_CACHE = "DELETE FROM cache WHERE task_id = ? AND expires_at = ?"
_DELETE_EXPIRED_ANALYSIS = "DELETE FROM analysis WHERE task_id = ? AND expires_at = ?"
_INSERT_CACHE = (
    "INSERT OR REPLACE INTO cache (task_id, data, created_at, expires_at) VALUES (?, ?, ?, ?)"
)
_INSERT_ANALYSIS = (
    "INSERT OR REPLACE INTO analysis (task_id, data, created_at, expires_at) VALUES (?, ?, ?, ?)"
)


def _read_live_row(
    connection: sqlite3.Connection,
    select_sql: str,
    delete_expired_sql: str,
    task_id: int,
) -> dict[str, Any] | None:
    """按 task_id 读一行并做**惰性过期**（cache 与 analysis 同一口径）。

    过期行当场删除而不是读出来再丢：`get_task` 与 `load_analysis` 此前各写一遍
    这段逻辑（含 `json.loads` 归一），改一处漏一处就是两套过期口径。
    """
    row = connection.execute(select_sql, (task_id,)).fetchone()
    if row is None:
        return None
    expires_at = datetime.fromisoformat(row["expires_at"])
    if datetime.now() > expires_at:
        connection.execute(delete_expired_sql, (task_id, row["expires_at"]))
        return None
    data = json.loads(row["data"])
    return data if isinstance(data, dict) else None


def _write_row(
    connection: sqlite3.Connection,
    insert_sql: str,
    task_id: int,
    payload: dict[str, Any],
    created_at: datetime,
    expires_at: datetime,
) -> None:
    """写一行（两表同构：同一组四列、同一套时间戳格式）。"""
    connection.execute(
        insert_sql,
        (
            task_id,
            json.dumps(payload, ensure_ascii=False),
            created_at.isoformat(),
            expires_at.isoformat(),
        ),
    )


class CacheManager:
    def __init__(self, db_path: Path | str, ttl: int = 86400):
        self.db_path = Path(db_path)
        self.ttl = ttl
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._closed = False
        with self._lock:
            self._connection = sqlite3.connect(
                self.db_path,
                check_same_thread=False,
                timeout=5.0,
            )
            self._connection.row_factory = sqlite3.Row
        self._init_db()
        # 注意：构造时不得执行 cleanup_expired() 等删除操作。
        # 该副作用曾导致全量 pytest 期间实例化指向真实库
        # （默认 db_path=./data/cache/cache.db）的 CacheManager 时，
        # 已过期的 194 条 task 数据被全部物理删除（900001 复盘数据事故）。
        # 过期判断由 get_task/get_all_tasks 惰性完成；物理清理只通过
        # 显式调用 invalidate/cleanup_expired 执行。

    def _init_db(self) -> None:
        with self._lock:
            self._connection.execute("PRAGMA busy_timeout = 5000")
            self._connection.execute("PRAGMA journal_mode=WAL")
            # WAL 下同步模式留给宿主默认值（FULL）时，每次 save_task 的隐式事务都要
            # fsync 一次；Windows + Defender 实测 100 次写入 3.4s（NORMAL 下 0.005s）。
            # 缓存内容都可从内部平台重新拉取，掉电丢最后几条事务可接受；NORMAL 在 WAL
            # 下仍保证库不被写坏，因此这里只降持久性、不降一致性。
            self._connection.execute("PRAGMA synchronous=NORMAL")
            self._connection.execute(
                """
                CREATE TABLE IF NOT EXISTS cache (
                    task_id INTEGER PRIMARY KEY,
                    data TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                )
            """
            )
            self._connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_expires_at ON cache(expires_at)
            """
            )
            # #67 方案 A（DR-001）：分析产物独立表——与原始工单（cache 表）分存，
            # 不把分析键混进 TaskInfo 记录（那会让 fetch 的命中判据和复用/指纹面一起改味）。
            # 读侧契约 = report 命令的 _ANALYSIS_FIELDS（src/cli/commands/report.py）。
            self._connection.execute(
                """
                CREATE TABLE IF NOT EXISTS analysis (
                    task_id INTEGER PRIMARY KEY,
                    data TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                )
            """
            )
            self._connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_analysis_expires_at
                ON analysis(expires_at)
            """
            )
            self._connection.commit()

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._connection.close()
                self._closed = True

    def __enter__(self) -> "CacheManager":
        return self

    def __exit__(self, exc_type: object, exc_value: object, traceback: object) -> None:
        self.close()

    def get_task(self, task_id: int) -> dict[str, Any] | None:
        with self._lock, self._connection:
            return _read_live_row(self._connection, _SELECT_CACHE, _DELETE_EXPIRED_CACHE, task_id)

    #: `load_task` 与 `get_task` 是同一实现（`test_load_task_alias` 锁的就是这条），
    #: 这里直接给别名，不再留一份只做转发的方法体。
    load_task = get_task

    def save_task(self, task_id: int, data: dict[str, Any]) -> None:
        now = datetime.now()
        expires_at = now + timedelta(seconds=self.ttl)

        # 连接上下文管理器保证成功时 commit、异常时 rollback，避免事务残留在共享连接上
        with self._lock, self._connection:
            _write_row(self._connection, _INSERT_CACHE, task_id, data, now, expires_at)

    def save_analysis(self, task_id: int, analysis: dict[str, Any]) -> None:
        """保存分析产物（#67 方案 A）。参数校验 fail-fast：写侧 bug 当场炸，不静默入库。"""
        if not isinstance(task_id, int) or isinstance(task_id, bool) or task_id <= 0:
            raise TypeError(f"task_id 必须是正整数，得到 {task_id!r}")
        if not isinstance(analysis, dict):
            raise TypeError(f"analysis 必须是 dict，得到 {type(analysis).__name__}")
        now = datetime.now()
        expires_at = now + timedelta(seconds=self.ttl)
        with self._lock, self._connection:
            _write_row(self._connection, _INSERT_ANALYSIS, task_id, analysis, now, expires_at)

    def load_analysis(self, task_id: int) -> dict[str, Any] | None:
        """读取分析产物；惰性过期（与 get_task 同模式：过期行当场删除）。"""
        with self._lock, self._connection:
            return _read_live_row(
                self._connection, _SELECT_ANALYSIS, _DELETE_EXPIRED_ANALYSIS, task_id
            )

    def invalidate(self, task_id: int | None = None) -> None:
        with self._lock, self._connection:
            if task_id is not None:
                self._connection.execute("DELETE FROM cache WHERE task_id = ?", (task_id,))
                # #67：原始工单失效 ⇒ 其分析产物同失效（生命周期绑定）
                self._connection.execute("DELETE FROM analysis WHERE task_id = ?", (task_id,))
            else:
                self._connection.execute("DELETE FROM cache")
                self._connection.execute("DELETE FROM analysis")

    #: 同上：`invalidate_all()` ≡ `invalidate(None)`，别名即可。
    invalidate_all = invalidate

    def get_status(self, task_id: int) -> CacheStatus:
        with self._lock:
            cursor = self._connection.execute(
                "SELECT expires_at FROM cache WHERE task_id = ?",
                (task_id,),
            )
            row = cursor.fetchone()

            if row is None:
                return CacheStatus.NOT_EXISTS

            expires_at = datetime.fromisoformat(row["expires_at"])
            if datetime.now() > expires_at:
                return CacheStatus.EXPIRED

            return CacheStatus.VALID

    def get_index(self) -> list[dict[str, Any]]:
        with self._lock:
            cursor = self._connection.execute("SELECT task_id, created_at, expires_at FROM cache")
            rows = cursor.fetchall()

            return [
                {
                    "task_id": row["task_id"],
                    "created_at": row["created_at"],
                    "expires_at": row["expires_at"],
                }
                for row in rows
            ]

    def get_stats(self) -> dict[str, Any]:
        with self._lock:
            cursor = self._connection.execute("SELECT COUNT(*) FROM cache")
            total = cursor.fetchone()[0]

            now = datetime.now().isoformat()
            cursor = self._connection.execute(
                "SELECT COUNT(*) FROM cache WHERE expires_at > ?",
                (now,),
            )
            valid = cursor.fetchone()[0]

            stats = {
                "total_entries": total,
                "valid_entries": valid,
                "expired_entries": total - valid,
            }
        self.cleanup_expired()
        return stats

    def get_all_tasks(self) -> list[dict[str, Any]]:
        with self._lock:
            cursor = self._connection.execute("SELECT * FROM cache")
            rows = cursor.fetchall()

            result = []
            now = datetime.now()
            for row in rows:
                expires_at = datetime.fromisoformat(row["expires_at"])
                if now <= expires_at:
                    data = json.loads(row["data"])
                    result.append(data)

        self.cleanup_expired()
        return result

    def cleanup_expired(self) -> int:
        now = datetime.now().isoformat()
        with self._lock, self._connection:
            cursor = self._connection.execute(
                "DELETE FROM cache WHERE expires_at < ?",
                (now,),
            )
            removed = cursor.rowcount
            cursor = self._connection.execute(
                "DELETE FROM analysis WHERE expires_at < ?",
                (now,),
            )
            removed += cursor.rowcount
            # #67 孤儿 GC（R1-C CI-01 生命周期强绑定）：分析行的存在以对应工单行
            # 的存在为前提——工单行已被过期清理/手动失效时，残留的分析产物在本轮
            # 一并删除。NOT IN 子查询在 TTL 数据量级（万行以下）成本可忽略。
            cursor = self._connection.execute(
                """
                DELETE FROM analysis
                WHERE task_id NOT IN (SELECT task_id FROM cache)
                """
            )
            removed += cursor.rowcount
            return removed
