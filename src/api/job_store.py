"""SQLite 异步任务存储（S1）。

design.md §4.2：jobs / job_tasks 两表 + 受理幂等（部分唯一索引）+ 受理时预插全部单行。
模式参照 CacheManager（src/cache/manager.py）：单连接 + RLock + WAL + busy_timeout。

约束（m15）：RLock 临界区内仅做 DB 操作；JSON 序列化/反序列化一律在锁外完成。
"""

import hashlib
import json
import sqlite3
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

JOB_PENDING: str = "pending"
JOB_RUNNING: str = "running"
JOB_COMPLETED: str = "completed"
JOB_COMPLETED_WITH_ERRORS: str = "completed_with_errors"
JOB_FAILED: str = "failed"
JOB_CANCELLED: str = "cancelled"

JOB_ACTIVE_STATUSES: frozenset[str] = frozenset({JOB_PENDING, JOB_RUNNING})
JOB_TERMINAL_STATUSES: frozenset[str] = frozenset(
    {JOB_COMPLETED, JOB_COMPLETED_WITH_ERRORS, JOB_FAILED, JOB_CANCELLED}
)
JOB_ALL_STATUSES: frozenset[str] = JOB_ACTIVE_STATUSES | JOB_TERMINAL_STATUSES

TASK_PENDING: str = "pending"
TASK_RUNNING: str = "running"
TASK_COMPLETED: str = "completed"
TASK_FAILED: str = "failed"
TASK_SKIPPED: str = "skipped"

TASK_TERMINAL_STATUSES: frozenset[str] = frozenset({TASK_COMPLETED, TASK_FAILED, TASK_SKIPPED})

CALLBACK_PENDING: str = "pending"
CALLBACK_DELIVERED: str = "delivered"
CALLBACK_FAILED: str = "failed"
CALLBACK_GIVE_UP: str = "give_up"
CALLBACK_STATES: frozenset[str] = frozenset(
    {CALLBACK_PENDING, CALLBACK_DELIVERED, CALLBACK_FAILED, CALLBACK_GIVE_UP}
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def compute_idempotency_key(task_ids: list[int], conclusion_mode: str, options_digest: str) -> str:
    """受理幂等键（design.md §2.5）。

    sorted(unique task_ids) 经 canonical JSON(sort_keys, ensure_ascii=False)
    再拼接 conclusion_mode + options_digest 后 sha256。
    """
    canonical = json.dumps(sorted(set(task_ids)), sort_keys=True, ensure_ascii=False)
    payload = f"{canonical}|{conclusion_mode}|{options_digest}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def compute_options_digest(options: dict[str, Any]) -> str:
    """options 指纹（design.md §4.7 m7）：sha256(canonical JSON, sort_keys=True)。"""
    canonical = json.dumps(options, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass
class Job:
    """一条受理任务（job 级）。"""

    job_id: str
    status: str
    total: int
    done: int
    conclusion_mode: str
    options: dict[str, Any]
    options_digest: str
    callback_url: str | None
    callback_state: str
    batch_name: str | None
    idempotency_key: str
    created_at: str
    updated_at: str
    # S5: 模板 B incident_meta 透传（urId -> {issue_no/title/.../extra}），S6 注入分析链路
    incident_meta: dict[int, dict[str, Any]] = field(default_factory=dict)
    # S8: upload 受理记录解析识别的模板（A/B），汇入 summary.json（design §6）
    detected_template: str | None = None


@dataclass
class JobTask:
    """job 内单个故障单的执行状态（task 级）。"""

    job_id: str
    task_id: int
    status: str
    result_summary: dict[str, Any] | None
    error: str | None
    conclusion_source: str | None
    updated_at: str


class JobStore:
    """SQLite 任务存储。db_path 必须显式注入（测试禁连真实 data/jobs.db）。"""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        # data/ 可能被 .gitignore 排除而缺失（对齐 CacheManager，design.md §4.2）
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

    def _init_db(self) -> None:
        with self._lock:
            self._connection.execute("PRAGMA busy_timeout = 5000")
            self._connection.execute("PRAGMA journal_mode=WAL")
            self._connection.execute(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    idempotency_key TEXT NOT NULL,
                    status TEXT NOT NULL,
                    total INTEGER NOT NULL,
                    done INTEGER NOT NULL DEFAULT 0,
                    options_json TEXT NOT NULL,
                    options_digest TEXT NOT NULL,
                    conclusion_mode TEXT NOT NULL,
                    callback_url TEXT,
                    callback_state TEXT NOT NULL DEFAULT 'pending',
                    callback_attempts INTEGER NOT NULL DEFAULT 0,
                    batch_name TEXT,
                    incident_meta_json TEXT,
                    detected_template TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            self._connection.execute(
                """
                CREATE TABLE IF NOT EXISTS job_tasks (
                    job_id TEXT NOT NULL,
                    task_id INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    result_summary TEXT,
                    error TEXT,
                    conclusion_source TEXT,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (job_id, task_id)
                )
                """
            )
            # M1r: create-or-get 原子性由部分唯一索引保证——
            # 仅活动（pending/running）job 占用幂等键，终态不阻塞重新受理
            self._connection.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS uq_jobs_idem
                ON jobs(idempotency_key)
                WHERE status IN ('pending', 'running')
                """
            )
            self._connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_job_tasks_status ON job_tasks(job_id, status)"
            )
            # S4: 结论库（task_id 主键，单版本覆盖，design.md §4.7）
            self._connection.execute(
                """
                CREATE TABLE IF NOT EXISTS conclusions (
                    task_id INTEGER PRIMARY KEY,
                    concluded_at TEXT NOT NULL,
                    options_digest TEXT NOT NULL,
                    result_json TEXT NOT NULL
                )
                """
            )
            # S5: incident_meta 透传存储（增量迁移——S1-S4 建的库无此列）
            job_columns = {
                row["name"]
                for row in self._connection.execute("PRAGMA table_info(jobs)").fetchall()
            }
            if "incident_meta_json" not in job_columns:
                self._connection.execute("ALTER TABLE jobs ADD COLUMN incident_meta_json TEXT")
            if "detected_template" not in job_columns:
                self._connection.execute("ALTER TABLE jobs ADD COLUMN detected_template TEXT")
            if "callback_attempts" not in job_columns:
                self._connection.execute(
                    "ALTER TABLE jobs ADD COLUMN callback_attempts INTEGER NOT NULL DEFAULT 0"
                )
            self._connection.commit()

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("JobStore is closed")

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._connection.close()
                self._closed = True

    def __enter__(self) -> "JobStore":
        return self

    def __exit__(self, exc_type: object, exc_value: object, traceback: object) -> None:
        self.close()

    # ---------- 受理 ----------

    def _insert_job_and_tasks(
        self,
        job_id: str,
        row: tuple[Any, ...],
        normalized: list[int],
        now: str,
    ) -> None:
        """在同一事务内预插 job 行与全部 job_tasks 行（m1：恢复逻辑依赖完整单列表）。"""
        with self._connection:
            self._connection.execute(
                """
                INSERT INTO jobs (
                    job_id, idempotency_key, status, total, done, options_json,
                    options_digest, conclusion_mode, callback_url, callback_state,
                    batch_name, incident_meta_json, detected_template,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?)
                """,
                (job_id, *row, now, now),
            )
            self._connection.executemany(
                """
                INSERT INTO job_tasks (job_id, task_id, status, updated_at)
                VALUES (?, ?, 'pending', ?)
                """,
                [(job_id, task_id, now) for task_id in normalized],
            )

    @staticmethod
    def _incident_meta_json(incident_meta: dict[int, dict[str, Any]] | None) -> str | None:
        """incident 元数据序列化（锁外，m15）；空值不落 JSON。"""
        if not incident_meta:
            return None
        return json.dumps(incident_meta, sort_keys=True, ensure_ascii=False)

    def create_or_get(
        self,
        task_ids: list[int],
        conclusion_mode: str,
        options: dict[str, Any],
        options_digest: str,
        callback_url: str | None,
        batch_name: str | None,
        incident_meta: dict[int, dict[str, Any]] | None = None,
        detected_template: str | None = None,
    ) -> tuple[Job, bool]:
        """受理任务：create-or-get 单事务原子完成。

        返回 (job, created)。同幂等键存在活动 job 时返回既有 job（created=False）。
        受理事务内预插全部 job_tasks 行（m1：恢复逻辑依赖完整单列表）。
        """
        if not task_ids:
            raise ValueError("task_ids must not be empty")
        normalized = sorted({int(t) for t in task_ids})
        idempotency_key = compute_idempotency_key(normalized, conclusion_mode, options_digest)
        options_json = json.dumps(options, sort_keys=True, ensure_ascii=False)  # 锁外序列化
        now = _utc_now()
        job_id = uuid.uuid4().hex
        row = (
            idempotency_key,
            JOB_PENDING,
            len(normalized),
            options_json,
            options_digest,
            conclusion_mode,
            callback_url,
            batch_name,
            self._incident_meta_json(incident_meta),
            detected_template,
        )

        with self._lock:
            self._ensure_open()
            try:
                self._insert_job_and_tasks(job_id, row, normalized, now)
            except sqlite3.IntegrityError as conflict:
                # 唯一索引冲突 → 幂等命中：查回既有活动 job（仍在锁内，无 TOCTOU）
                return self._idempotent_hit(idempotency_key, conflict)

        job = self.get_job(job_id)
        if job is None:  # pragma: no cover - 同事务刚写入必然可读
            raise RuntimeError(f"job {job_id} disappeared immediately after insert")
        return job, True

    def _idempotent_hit(
        self, idempotency_key: str, conflict: sqlite3.IntegrityError
    ) -> tuple[Job, bool]:
        """幂等命中：返回既有活动 job；查不到说明并非幂等冲突，原样抛出冲突。

        `conflict` 必须显式传入：离开 except 块后没有"当前异常"，裸 raise 会变成
        `RuntimeError: No active exception to reraise`，把真实的完整性错误吞掉。
        """
        existing = self._get_active_by_key(idempotency_key)
        if existing is None:
            raise conflict
        return existing, False

    def _get_active_by_key(self, idempotency_key: str) -> Job | None:
        """按幂等键查活动 job。调用方须已持有锁。"""
        row = self._connection.execute(
            """
            SELECT * FROM jobs
            WHERE idempotency_key = ? AND status IN ('pending', 'running')
            """,
            (idempotency_key,),
        ).fetchone()
        if row is None:
            return None
        return self._row_to_job(row)

    # ---------- 查询 ----------

    def get_job(self, job_id: str) -> Job | None:
        with self._lock:
            self._ensure_open()
            row = self._connection.execute(
                "SELECT * FROM jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
        if row is None:
            return None
        # JSON 反序列化在锁外（m15）
        return self._row_to_job(row)

    def _page_query(self, status: str | None, offset: int, page_size: int) -> tuple[Any, list[Any]]:
        """按是否有 status 过滤，返回 (count 行, 明细行)。调用方须已持锁。"""
        if status is None:
            total_row = self._connection.execute("SELECT COUNT(*) FROM jobs").fetchone()
            rows = self._connection.execute(
                "SELECT * FROM jobs ORDER BY created_at DESC, job_id LIMIT ? OFFSET ?",
                (page_size, offset),
            ).fetchall()
            return total_row, rows
        total_row = self._connection.execute(
            "SELECT COUNT(*) FROM jobs WHERE status = ?", (status,)
        ).fetchone()
        rows = self._connection.execute(
            "SELECT * FROM jobs WHERE status = ? ORDER BY created_at DESC, job_id LIMIT ? OFFSET ?",
            (status, page_size, offset),
        ).fetchall()
        return total_row, rows

    def list_jobs(
        self, status: str | None = None, page: int = 1, page_size: int = 20
    ) -> tuple[list[Job], int]:
        """分页列表（created_at 倒序）。返回 (jobs, total)。"""
        page = max(page, 1)
        page_size = page_size if page_size >= 1 else 20
        with self._lock:
            self._ensure_open()
            total_row, rows = self._page_query(status, (page - 1) * page_size, page_size)
        total = int(total_row[0]) if total_row is not None else 0
        return [self._row_to_job(row) for row in rows], total

    def get_job_tasks(self, job_id: str) -> list[JobTask]:
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                "SELECT * FROM job_tasks WHERE job_id = ? ORDER BY task_id", (job_id,)
            ).fetchall()
        return [self._row_to_task(row) for row in rows]

    def get_task_counts(self, job_id: str) -> dict[str, int]:
        """task 级状态计数（两层进度的下层）。"""
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                "SELECT status, COUNT(*) FROM job_tasks WHERE job_id = ? GROUP BY status",
                (job_id,),
            ).fetchall()
        return {str(row[0]): int(row[1]) for row in rows}

    # ---------- 状态更新 ----------

    def update_job_status(
        self, job_id: str, status: str, *, allow_terminal_override: bool = True
    ) -> None:
        if status not in JOB_ALL_STATUSES:
            raise ValueError(f"invalid job status: {status}")
        with self._lock, self._connection:
            self._ensure_open()
            if not allow_terminal_override:
                # 终态守卫（delphi R1-A3/C）：多实例下非租约实例的 cancel 已落
                # cancelled，租约实例 supervisor 的 finalize 不得覆盖终态
                current = self._connection.execute(
                    "SELECT status FROM jobs WHERE job_id = ?", (job_id,)
                ).fetchone()
                if current is not None and current[0] in JOB_TERMINAL_STATUSES:
                    return
            self._connection.execute(
                "UPDATE jobs SET status = ?, updated_at = ? WHERE job_id = ?",
                (status, _utc_now(), job_id),
            )

    def update_callback_state(self, job_id: str, state: str) -> None:
        if state not in CALLBACK_STATES:
            raise ValueError(f"invalid callback state: {state}")
        with self._lock, self._connection:
            self._ensure_open()
            self._connection.execute(
                "UPDATE jobs SET callback_state = ?, updated_at = ? WHERE job_id = ?",
                (state, _utc_now(), job_id),
            )

    def record_callback_failure(self, job_id: str, *, max_attempts: int = 5) -> str:
        """回调重试耗尽登记：attempts+1，累计达上限置 give_up（design §4.4 m9）。

        delphi R1-B Critical：give_up 原先无写入点，恢复重发对 failed 无上限。
        返回最终 callback_state（failed 或 give_up）。
        """
        with self._lock, self._connection:
            self._ensure_open()
            self._connection.execute(
                "UPDATE jobs SET callback_attempts = callback_attempts + 1, updated_at = ?"
                " WHERE job_id = ?",
                (_utc_now(), job_id),
            )
            row = self._connection.execute(
                "SELECT callback_attempts FROM jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
        attempts = int(row[0]) if row is not None else 0
        if attempts >= max_attempts:
            self.update_callback_state(job_id, CALLBACK_GIVE_UP)
            return CALLBACK_GIVE_UP
        self.update_callback_state(job_id, CALLBACK_FAILED)
        return CALLBACK_FAILED

    def claim_task(self, job_id: str, task_id: int) -> bool:
        """CAS 领取单：仅 pending → running，返回是否领取成功。

        delphi R2-B1（Major-b）：跨实例 cancel fallback 已把单置 skipped 时，
        执行实例 worker 不得复活（原无条件 UPDATE 让已取消单跑完）。
        """
        now = _utc_now()
        with self._lock, self._connection:
            self._ensure_open()
            cursor = self._connection.execute(
                """
                UPDATE job_tasks SET status = 'running', updated_at = ?
                WHERE job_id = ? AND task_id = ? AND status = 'pending'
                """,
                (now, job_id, task_id),
            )
        return cursor.rowcount == 1

    def update_job_task(
        self,
        job_id: str,
        task_id: int,
        *,
        status: str,
        result_summary: dict[str, Any] | None = None,
        error: str | None = None,
        conclusion_source: str | None = None,
    ) -> None:
        summary_json = None  # 锁外序列化
        if result_summary is not None:
            summary_json = json.dumps(result_summary, ensure_ascii=False)
        now = _utc_now()
        with self._lock, self._connection:
            self._ensure_open()
            self._connection.execute(
                """
                UPDATE job_tasks
                SET status = ?, result_summary = ?, error = ?, conclusion_source = ?,
                    updated_at = ?
                WHERE job_id = ? AND task_id = ?
                """,
                (status, summary_json, error, conclusion_source, now, job_id, task_id),
            )
            if status in TASK_TERMINAL_STATUSES:
                # job 级进度同步刷新（终态单计入 done）
                self._connection.execute(
                    """
                    UPDATE jobs
                    SET done = (
                        SELECT COUNT(*) FROM job_tasks
                        WHERE job_id = ? AND status IN ('completed', 'failed', 'skipped')
                    ), updated_at = ?
                    WHERE job_id = ?
                    """,
                    (job_id, now, job_id),
                )

    # ---------- 结论持久化（S4, design.md §4.7）----------

    def save_conclusion(
        self, task_id: int, options_digest: str, result_json: dict[str, Any]
    ) -> None:
        """覆盖式写入单版本结论（force 重算覆盖旧结论）。"""
        result_text = json.dumps(result_json, ensure_ascii=False)  # 锁外序列化（m15）
        now = _utc_now()
        with self._lock, self._connection:
            self._ensure_open()
            self._connection.execute(
                """
                INSERT INTO conclusions (task_id, concluded_at, options_digest, result_json)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                    concluded_at = excluded.concluded_at,
                    options_digest = excluded.options_digest,
                    result_json = excluded.result_json
                """,
                (task_id, now, options_digest, result_text),
            )

    def get_conclusion(self, task_id: int) -> dict[str, Any] | None:
        """按单号取最近结论；无则 None。JSON 反序列化在锁外（m15）。"""
        with self._lock:
            self._ensure_open()
            row = self._connection.execute(
                "SELECT * FROM conclusions WHERE task_id = ?", (task_id,)
            ).fetchone()
        if row is None:
            return None
        result = json.loads(row["result_json"])
        return {
            "task_id": int(row["task_id"]),
            "concluded_at": str(row["concluded_at"]),
            "options_digest": str(row["options_digest"]),
            "result_json": result if isinstance(result, dict) else {},
        }

    # ---------- 恢复 / 取消（M8 / AC-1.3）----------

    def reset_unfinished_tasks(self, job_id: str) -> list[int]:
        """恢复：running → pending 重置；返回全部非终态单（重新入队清单）。

        只重置状态，无删除副作用（design.md §4.3）。
        """
        with self._lock, self._connection:
            self._ensure_open()
            self._connection.execute(
                """
                UPDATE job_tasks SET status = 'pending', error = NULL, updated_at = ?
                WHERE job_id = ? AND status = 'running'
                """,
                (_utc_now(), job_id),
            )
            rows = self._connection.execute(
                "SELECT task_id FROM job_tasks WHERE job_id = ? AND status = 'pending'"
                " ORDER BY task_id",
                (job_id,),
            ).fetchall()
        return [int(row[0]) for row in rows]

    def skip_unstarted_tasks(self, job_id: str) -> int:
        """取消：未领取（pending）单置 skipped；在途（running）单不受影响。返回跳过数。"""
        with self._lock, self._connection:
            self._ensure_open()
            cursor = self._connection.execute(
                """
                UPDATE job_tasks SET status = 'skipped', updated_at = ?
                WHERE job_id = ? AND status = 'pending'
                """,
                (_utc_now(), job_id),
            )
            skipped = cursor.rowcount
            self._connection.execute(
                """
                UPDATE jobs
                SET done = (
                    SELECT COUNT(*) FROM job_tasks
                    WHERE job_id = ? AND status IN ('completed', 'failed', 'skipped')
                ), updated_at = ?
                WHERE job_id = ?
                """,
                (job_id, _utc_now(), job_id),
            )
        return max(skipped, 0)

    def fail_unfinished_tasks(self, job_id: str, error: str) -> int:
        """worker 崩溃兜底：非终态（pending/running）单置 failed，返回数量。

        delphi R1-A4/B3：supervisor finalize 前调用，防止终态 job 遗留
        永久 pending 的残留单（totals 与 total 失真且静默）。
        """
        with self._lock, self._connection:
            self._ensure_open()
            cursor = self._connection.execute(
                """
                UPDATE job_tasks SET status = 'failed', error = ?, updated_at = ?
                WHERE job_id = ? AND status IN ('pending', 'running')
                """,
                (error, _utc_now(), job_id),
            )
            failed = cursor.rowcount
            self._connection.execute(
                """
                UPDATE jobs
                SET done = (
                    SELECT COUNT(*) FROM job_tasks
                    WHERE job_id = ? AND status IN ('completed', 'failed', 'skipped')
                ), updated_at = ?
                WHERE job_id = ?
                """,
                (job_id, _utc_now(), job_id),
            )
        return max(failed, 0)

    # ---------- 行映射（锁外 JSON 反序列化）----------

    def _row_to_job(self, row: sqlite3.Row) -> Job:
        options = json.loads(row["options_json"])
        raw_meta = json.loads(row["incident_meta_json"]) if row["incident_meta_json"] else {}
        # JSON 对象键一律为 str，写入口径是 int 单号，读取时转回（m15：锁外反序列化）
        incident_meta = (
            {int(key): value for key, value in raw_meta.items()}
            if isinstance(raw_meta, dict)
            else {}
        )
        return Job(
            job_id=str(row["job_id"]),
            status=str(row["status"]),
            total=int(row["total"]),
            done=int(row["done"]),
            conclusion_mode=str(row["conclusion_mode"]),
            options=options if isinstance(options, dict) else {},
            options_digest=str(row["options_digest"]),
            callback_url=row["callback_url"],
            callback_state=str(row["callback_state"]),
            batch_name=row["batch_name"],
            idempotency_key=str(row["idempotency_key"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
            incident_meta=incident_meta,
            detected_template=row["detected_template"],
        )

    def _row_to_task(self, row: sqlite3.Row) -> JobTask:
        summary = json.loads(row["result_summary"]) if row["result_summary"] is not None else None
        return JobTask(
            job_id=str(row["job_id"]),
            task_id=int(row["task_id"]),
            status=str(row["status"]),
            result_summary=summary if isinstance(summary, dict) else None,
            error=row["error"],
            conclusion_source=row["conclusion_source"],
            updated_at=str(row["updated_at"]),
        )
