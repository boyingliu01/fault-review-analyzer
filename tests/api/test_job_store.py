"""JobStore 单元测试（S1: SQLite 任务存储 + 幂等索引 + 预插）。

约束（design.md §4.5）：使用真实 SQLite + tmp_path，严禁连接真实 data/jobs.db。
"""

import sqlite3
from pathlib import Path
from typing import Any

import pytest

from src.api.job_store import JobStore, compute_idempotency_key


@pytest.fixture
def store(tmp_path: Path) -> JobStore:
    return JobStore(db_path=tmp_path / "jobs.db")


@pytest.fixture
def sample_options() -> dict[str, Any]:
    return {"use_llm": True, "generate_labels": True, "analyze_root_cause_deep": True}


class TestIdempotencyKey:
    """幂等键计算（design.md §2.5）：sorted unique task_ids canonical JSON + mode + digest。"""

    def test_deterministic_and_order_insensitive(self) -> None:
        key1 = compute_idempotency_key([1, 2, 3], "force", "digest-a")
        key2 = compute_idempotency_key([3, 1, 2], "force", "digest-a")
        assert key1 == key2
        assert len(key1) == 64

    def test_duplicate_ids_ignored(self) -> None:
        key1 = compute_idempotency_key([1, 1, 2], "force", "d")
        key2 = compute_idempotency_key([1, 2], "force", "d")
        assert key1 == key2

    def test_mode_and_digest_participate(self) -> None:
        force_key = compute_idempotency_key([1], "force", "d")
        reuse_key = compute_idempotency_key([1], "reuse", "d")
        other_digest = compute_idempotency_key([1], "force", "other")
        assert force_key != reuse_key
        assert force_key != other_digest


class TestCreateOrGet:
    def test_create_returns_pending_job_with_preinserted_tasks(
        self, store: JobStore, sample_options: dict[str, Any]
    ) -> None:
        """m1: 受理事务内预插全部 job_tasks 行（status=pending），恢复逻辑依赖完整单列表。"""
        job, created = store.create_or_get(
            task_ids=[101, 102, 103],
            conclusion_mode="force",
            options=sample_options,
            options_digest="digest-x",
            callback_url=None,
            batch_name="b1",
        )
        assert created is True
        assert job.status == "pending"
        assert job.total == 3
        assert job.done == 0
        assert job.batch_name == "b1"
        tasks = store.get_job_tasks(job.job_id)
        assert [(t.task_id, t.status) for t in tasks] == [
            (101, "pending"),
            (102, "pending"),
            (103, "pending"),
        ]

    def test_duplicate_active_key_returns_existing_job(
        self, store: JobStore, sample_options: dict[str, Any]
    ) -> None:
        """AC-1.1: 同幂等键进行中重复受理返回既有 job_id（部分唯一索引原子保证）。"""
        job1, created1 = store.create_or_get(
            [1, 2], "force", sample_options, "digest-x", None, None
        )
        job2, created2 = store.create_or_get(
            [2, 1], "force", sample_options, "digest-x", None, None
        )
        assert created1 is True
        assert created2 is False
        assert job1.job_id == job2.job_id

    def test_terminal_job_does_not_block_new_job_with_same_key(
        self, store: JobStore, sample_options: dict[str, Any]
    ) -> None:
        """部分唯一索引语义：终态 job 不占用幂等键，可重新受理。"""
        job1, _ = store.create_or_get([1], "force", sample_options, "d", None, None)
        store.update_job_status(job1.job_id, "completed")
        job2, created = store.create_or_get([1], "force", sample_options, "d", None, None)
        assert created is True
        assert job2.job_id != job1.job_id

    def test_different_mode_creates_new_job(
        self, store: JobStore, sample_options: dict[str, Any]
    ) -> None:
        store.create_or_get([1], "force", sample_options, "d", None, None)
        _, created = store.create_or_get([1], "reuse", sample_options, "d", None, None)
        assert created is True

    def test_empty_task_ids_rejected(self, store: JobStore, sample_options: dict[str, Any]) -> None:
        with pytest.raises(ValueError, match="task_ids"):
            store.create_or_get([], "force", sample_options, "d", None, None)

    def test_shared_db_second_instance_enforces_unique_index(
        self, tmp_path: Path, sample_options: dict[str, Any]
    ) -> None:
        """模拟双进程：独立 JobStore 实例共享同一 db，唯一索引约束仍生效。"""
        db_path = tmp_path / "shared.db"
        store_a = JobStore(db_path=db_path)
        store_b = JobStore(db_path=db_path)
        try:
            store_a.create_or_get([1, 2], "force", sample_options, "d", None, None)
            _, created = store_b.create_or_get([2, 1], "force", sample_options, "d", None, None)
            assert created is False
        finally:
            store_a.close()
            store_b.close()


class TestJobRoundtrip:
    def test_get_job_roundtrip(self, store: JobStore, sample_options: dict[str, Any]) -> None:
        job, _ = store.create_or_get(
            [7], "reuse", sample_options, "dg", "http://cb.example", "batch-1"
        )
        loaded = store.get_job(job.job_id)
        assert loaded is not None
        assert loaded.options == sample_options
        assert loaded.callback_url == "http://cb.example"
        assert loaded.callback_state == "pending"
        assert loaded.batch_name == "batch-1"
        assert loaded.conclusion_mode == "reuse"
        assert loaded.options_digest == "dg"
        assert loaded.created_at
        assert loaded.updated_at

    def test_missing_job_returns_none(self, store: JobStore) -> None:
        assert store.get_job("nonexistent") is None

    def test_update_job_status_and_callback_state(
        self, store: JobStore, sample_options: dict[str, Any]
    ) -> None:
        job, _ = store.create_or_get([1], "force", sample_options, "d", "http://cb", None)
        store.update_job_status(job.job_id, "running")
        store.update_callback_state(job.job_id, "delivered")
        loaded = store.get_job(job.job_id)
        assert loaded is not None
        assert loaded.status == "running"
        assert loaded.callback_state == "delivered"

    def test_invalid_job_status_rejected(
        self, store: JobStore, sample_options: dict[str, Any]
    ) -> None:
        job, _ = store.create_or_get([1], "force", sample_options, "d", None, None)
        with pytest.raises(ValueError, match="status"):
            store.update_job_status(job.job_id, "bogus")


class TestProgress:
    def test_update_task_updates_done_counter(
        self, store: JobStore, sample_options: dict[str, Any]
    ) -> None:
        """AC-1.2: 两层进度——job.done 汇总 + task 状态计数。"""
        job, _ = store.create_or_get([1, 2], "force", sample_options, "d", None, None)
        store.update_job_task(
            job.job_id, 1, status="completed", result_summary={"labels": ["内存泄漏"]}
        )
        loaded = store.get_job(job.job_id)
        assert loaded is not None
        assert loaded.done == 1
        counts = store.get_task_counts(job.job_id)
        assert counts == {"pending": 1, "completed": 1}

    def test_failed_and_skipped_count_as_done(
        self, store: JobStore, sample_options: dict[str, Any]
    ) -> None:
        job, _ = store.create_or_get([1, 2, 3], "force", sample_options, "d", None, None)
        store.update_job_task(job.job_id, 1, status="failed", error="boom")
        store.update_job_task(job.job_id, 2, status="skipped")
        loaded = store.get_job(job.job_id)
        assert loaded is not None
        assert loaded.done == 2

    def test_task_result_summary_roundtrip(
        self, store: JobStore, sample_options: dict[str, Any]
    ) -> None:
        job, _ = store.create_or_get([9], "force", sample_options, "d", None, None)
        store.update_job_task(
            job.job_id,
            9,
            status="completed",
            result_summary={"root_causes": [{"type": "code"}]},
            conclusion_source="fresh",
        )
        tasks = store.get_job_tasks(job.job_id)
        assert len(tasks) == 1
        assert tasks[0].result_summary == {"root_causes": [{"type": "code"}]}
        assert tasks[0].conclusion_source == "fresh"
        assert tasks[0].error is None

    def test_running_task_not_counted_as_done(
        self, store: JobStore, sample_options: dict[str, Any]
    ) -> None:
        job, _ = store.create_or_get([1], "force", sample_options, "d", None, None)
        store.update_job_task(job.job_id, 1, status="running")
        loaded = store.get_job(job.job_id)
        assert loaded is not None
        assert loaded.done == 0


class TestRecoveryAndCancel:
    def test_reset_unfinished_tasks(self, store: JobStore, sample_options: dict[str, Any]) -> None:
        """M8 恢复：running→pending 重置，返回全部非终态单（含原 pending），已完成保留。"""
        job, _ = store.create_or_get([1, 2, 3], "force", sample_options, "d", None, None)
        store.update_job_task(job.job_id, 1, status="completed")
        store.update_job_task(job.job_id, 2, status="running")
        ids = store.reset_unfinished_tasks(job.job_id)
        assert ids == [2, 3]
        counts = store.get_task_counts(job.job_id)
        assert counts == {"pending": 2, "completed": 1}

    def test_skip_unstarted_tasks(self, store: JobStore, sample_options: dict[str, Any]) -> None:
        """AC-1.3 cancel：未领取（pending）单置 skipped；在途（running）单不受影响。"""
        job, _ = store.create_or_get([1, 2, 3], "force", sample_options, "d", None, None)
        store.update_job_task(job.job_id, 1, status="running")
        skipped = store.skip_unstarted_tasks(job.job_id)
        assert skipped == 2
        tasks = {t.task_id: t.status for t in store.get_job_tasks(job.job_id)}
        assert tasks == {1: "running", 2: "skipped", 3: "skipped"}


class TestListJobs:
    def test_filter_and_paginate(self, store: JobStore, sample_options: dict[str, Any]) -> None:
        for i in range(5):
            job, _ = store.create_or_get([i], "force", sample_options, f"d{i}", None, None)
            if i < 2:
                store.update_job_status(job.job_id, "completed")
        completed, total_completed = store.list_jobs(status="completed", page=1, page_size=20)
        assert total_completed == 2
        assert all(j.status == "completed" for j in completed)
        all_jobs, total_all = store.list_jobs(page=1, page_size=3)
        assert total_all == 5
        assert len(all_jobs) == 3
        page2, _ = store.list_jobs(page=2, page_size=3)
        assert len(page2) == 2

    def test_list_sorted_by_created_desc(
        self, store: JobStore, sample_options: dict[str, Any]
    ) -> None:
        first, _ = store.create_or_get([1], "force", sample_options, "d1", None, None)
        second, _ = store.create_or_get([2], "force", sample_options, "d2", None, None)
        jobs, _ = store.list_jobs(page=1, page_size=20)
        assert [j.job_id for j in jobs] == [second.job_id, first.job_id]


class TestLifecycle:
    def test_operations_after_close_raise(self, store: JobStore) -> None:
        store.close()
        with pytest.raises(RuntimeError, match="closed"):
            store.get_job("x")

    def test_nested_data_dir_created(self, tmp_path: Path) -> None:
        """data/ 可能被 .gitignore 排除而缺失：mkdir(parents=True)（design.md §4.2）。"""
        db_path = tmp_path / "nested" / "dir" / "jobs.db"
        store = JobStore(db_path=db_path)
        try:
            assert db_path.exists()
        finally:
            store.close()

    def test_wal_mode_enabled(self, store: JobStore) -> None:
        mode = store._connection.execute("PRAGMA journal_mode").fetchone()[0]
        assert str(mode).lower() == "wal"


class TestSchemaIntegrity:
    def test_partial_unique_index_exists(self, store: JobStore) -> None:
        """M1r: 幂等原子性由部分唯一索引保证——校验索引存在且谓词正确。"""
        rows = store._connection.execute("PRAGMA index_list('jobs')").fetchall()
        indexes = {row[1]: row for row in rows}
        assert "uq_jobs_idem" in indexes
        index_info = store._connection.execute(
            "SELECT sql FROM sqlite_master WHERE name = 'uq_jobs_idem'"
        ).fetchone()
        assert index_info is not None
        assert "WHERE" in str(index_info[0])
        assert "pending" in str(index_info[0]) and "running" in str(index_info[0])

    def test_direct_insert_conflict_on_duplicate_active_key(
        self, store: JobStore, sample_options: dict[str, Any]
    ) -> None:
        """绕过 create_or_get 直插同键活动行必须被唯一索引拒绝（原子性保证的根基）。"""
        store.create_or_get([1], "force", sample_options, "d", None, None)
        with pytest.raises(sqlite3.IntegrityError):
            store._connection.execute(
                "INSERT INTO jobs (job_id, idempotency_key, status, total, done, options_json,"
                " options_digest, conclusion_mode, callback_url, callback_state, batch_name,"
                " created_at, updated_at)"
                " VALUES ('fake', (SELECT idempotency_key FROM jobs LIMIT 1), 'pending', 1, 0,"
                " '{}', 'd', 'force', NULL, 'pending', NULL, '2026-01-01', '2026-01-01')"
            )


class TestConclusions:
    """S4: conclusions 表（task_id 主键 + 单版本覆盖）。"""

    def test_save_and_get_roundtrip(self, store: JobStore) -> None:
        store.save_conclusion(101, "digest-a", {"report": "# r", "labels": ["内存泄漏"]})
        conclusion = store.get_conclusion(101)
        assert conclusion is not None
        assert conclusion["task_id"] == 101
        assert conclusion["options_digest"] == "digest-a"
        assert conclusion["concluded_at"]
        assert conclusion["result_json"]["labels"] == ["内存泄漏"]

    def test_missing_conclusion_returns_none(self, store: JobStore) -> None:
        assert store.get_conclusion(999) is None

    def test_overwrite_keeps_single_version(self, store: JobStore) -> None:
        """覆盖式写（单版本，design.md §4.7）：同单重复盘仅保留最新结论。"""
        store.save_conclusion(7, "d1", {"report": "# v1"})
        store.save_conclusion(7, "d2", {"report": "# v2"})
        conclusion = store.get_conclusion(7)
        assert conclusion is not None
        assert conclusion["options_digest"] == "d2"
        assert conclusion["result_json"]["report"] == "# v2"

    def test_persists_across_reopen(self, tmp_path: Path) -> None:
        """结论持久化跨实例生效（reuse 在后续受理中读取）。"""
        db_path = tmp_path / "persist.db"
        store_a = JobStore(db_path=db_path)
        store_a.save_conclusion(5, "d", {"report": "# r"})
        store_a.close()
        store_b = JobStore(db_path=db_path)
        try:
            assert store_b.get_conclusion(5) is not None
        finally:
            store_b.close()


class TestStatusGuardAndFailures:
    """delphi R1-A3/A4：终态写入守卫 + worker 崩溃兜底。"""

    def test_guard_blocks_terminal_override(
        self, store: JobStore, sample_options: dict[str, Any]
    ) -> None:
        job, _ = store.create_or_get([1], "force", sample_options, "d", None, None)
        store.update_job_status(job.job_id, "completed")
        store.update_job_status(job.job_id, "running", allow_terminal_override=False)
        loaded = store.get_job(job.job_id)
        assert loaded is not None
        assert loaded.status == "completed"

    def test_default_update_allows_override(
        self, store: JobStore, sample_options: dict[str, Any]
    ) -> None:
        job, _ = store.create_or_get([1], "force", sample_options, "d", None, None)
        store.update_job_status(job.job_id, "completed")
        store.update_job_status(job.job_id, "running")
        loaded = store.get_job(job.job_id)
        assert loaded is not None
        assert loaded.status == "running"

    def test_fail_unfinished_tasks_marks_pending_and_running(
        self, store: JobStore, sample_options: dict[str, Any]
    ) -> None:
        job, _ = store.create_or_get([1, 2, 3], "force", sample_options, "d", None, None)
        store.update_job_task(job.job_id, 1, status="completed")
        store.update_job_task(job.job_id, 2, status="running")
        failed = store.fail_unfinished_tasks(job.job_id, "worker crashed")
        assert failed == 2
        counts = store.get_task_counts(job.job_id)
        assert counts == {"completed": 1, "failed": 2}
        loaded = store.get_job(job.job_id)
        assert loaded is not None
        assert loaded.done == 3


class TestClaimTask:
    """delphi R2-B1（Major-b）：CAS 领取仅 pending → running，防跨实例复活已取消单。"""

    def test_claim_pending_task_succeeds(
        self, store: JobStore, sample_options: dict[str, Any]
    ) -> None:
        job, _ = store.create_or_get([101], "force", sample_options, "d", None, None)
        assert store.claim_task(job.job_id, 101) is True
        counts = store.get_task_counts(job.job_id)
        assert counts == {"running": 1}

    def test_claim_skipped_task_rejected(
        self, store: JobStore, sample_options: dict[str, Any]
    ) -> None:
        """跨实例 cancel fallback 已置 skipped 的单，执行实例 worker 不得复活。"""
        job, _ = store.create_or_get([201, 202], "force", sample_options, "d", None, None)
        store.skip_unstarted_tasks(job.job_id)
        assert store.claim_task(job.job_id, 201) is False
        counts = store.get_task_counts(job.job_id)
        assert counts == {"skipped": 2}

    def test_claim_unknown_task_rejected(self, store: JobStore) -> None:
        assert store.claim_task("no-such-job", 999) is False
