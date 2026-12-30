"""JobRunner 单元测试（S2: worker-pool 执行器 + cancel 三态 + 惰性实例）。

约束（design.md §4.1/§4.5）：
- worker-pool 语义：per-job Queue + N worker + 全局 Semaphore 限流
- cancel 三态归属：在途跑完 / 已领取未启动与未领取置 skipped
- 每 job 独立 pipeline 实例，惰性创建（m13），job 结束后 close
- mock pipeline 注入；不触发真实 LLM
"""

import asyncio
from pathlib import Path
from typing import Any

import pytest
from loguru import logger

from src.analyzer.pipeline import PipelineResult
from src.api.job_runner import JobRunner, PipelineLike
from src.api.job_store import JobStore
from src.utils.logger import current_correlation_id


def _ok_result(task_id: int, **extra: Any) -> PipelineResult:
    result = PipelineResult(task_id=task_id)
    result.report = f"# report {task_id}"
    result.labels = [{"label": "内存泄漏"}]
    result.root_causes = [{"cause": "unclosed resource"}]
    for key, value in extra.items():
        setattr(result, key, value)
    return result


def _fail_result(task_id: int) -> PipelineResult:
    result = PipelineResult(task_id=task_id)
    result.error = "llm silent failure"
    return result


class _SharedCounter:
    """跨 pipeline 实例的全局并发计数（验证 Semaphore 全局限流）。"""

    def __init__(self) -> None:
        self.inflight = 0
        self.peak = 0

    def enter(self) -> None:
        self.inflight += 1
        self.peak = max(self.peak, self.inflight)

    def exit(self) -> None:
        self.inflight -= 1


class FakePipeline:
    """可控 fake pipeline：按 task_id 返回预置结果，支持延迟与并发峰值统计。"""

    def __init__(
        self,
        results: dict[int, PipelineResult] | None = None,
        delay: float = 0.0,
        raise_for: set[int] | None = None,
        gate: asyncio.Event | None = None,
        shared_counter: _SharedCounter | None = None,
    ) -> None:
        self.results = results or {}
        self.delay = delay
        self.raise_for = raise_for or set()
        self.gate = gate
        self.shared_counter = shared_counter
        self.calls: list[int] = []
        self.incident_contexts: dict[int, dict[str, Any] | None] = {}
        self.close_calls = 0
        self.inflight = 0
        self.peak_inflight = 0

    def _enter_inflight(self) -> None:
        """登记一次在飞调用并刷新并发峰值（峰值统计是这个 fake 的存在意义之一）。"""
        self.inflight += 1
        self.peak_inflight = max(self.peak_inflight, self.inflight)

    def _leave_inflight(self) -> None:
        """退掉在飞计数；共享计数器只当它被显式传入时才联动。"""
        self.inflight -= 1
        if self.shared_counter is not None:
            self.shared_counter.exit()

    async def run_single(
        self, task_id: int, *, incident_context: dict[str, Any] | None = None
    ) -> PipelineResult:
        self.calls.append(task_id)
        self.incident_contexts[task_id] = incident_context
        self._enter_inflight()
        if self.shared_counter is not None:
            self.shared_counter.enter()
        try:
            await self._simulate_work(task_id)
            return self.results.get(task_id, _ok_result(task_id))
        finally:
            self._leave_inflight()

    async def _simulate_work(self, task_id: int) -> None:
        """可选的延迟 / 闸门 / 抛错开关，按 task_id 决定本次调用的"作业形态"。

        抽成 helper 是为了让 `run_single` 只保留"记账 → 干活 → 归还"的骨架：
        三条开关判断属于被控 fake 的可配置行为，不是调用约定本身。
        """
        if self.gate is not None:
            await self.gate.wait()
        if self.delay:
            await asyncio.sleep(self.delay)
        if task_id in self.raise_for:
            raise RuntimeError(f"boom {task_id}")

    async def close(self) -> None:
        self.close_calls += 1


@pytest.fixture
def store(tmp_path: Path) -> JobStore:
    return JobStore(db_path=tmp_path / "jobs.db")


def _make_job(
    store: JobStore,
    task_ids: list[int],
    options: dict[str, Any] | None = None,
    incident_meta: dict[int, dict[str, Any]] | None = None,
) -> Any:
    job, _ = store.create_or_get(
        task_ids=task_ids,
        conclusion_mode="force",
        options=options or {"use_llm": True},
        options_digest="digest",
        callback_url=None,
        batch_name=None,
        incident_meta=incident_meta,
    )
    return job


class TestBasicExecution:
    async def test_submit_runs_all_tasks_to_completed(
        self, store: JobStore, tmp_path: Path
    ) -> None:
        """AC-1.2: 全部单成功 → job 终态 completed，两层进度正确。"""
        job = _make_job(store, [1, 2, 3])
        runner = JobRunner(store=store, pipeline_factory=FakePipeline, job_max_concurrency=3)  # type: ignore[arg-type]
        try:
            await runner.submit(job.job_id)
            await runner.drain()
            loaded = store.get_job(job.job_id)
            assert loaded is not None
            assert loaded.status == "completed"
            assert loaded.done == 3
            counts = store.get_task_counts(job.job_id)
            assert counts == {"completed": 3}
        finally:
            await runner.shutdown()

    async def test_task_result_summary_recorded(self, store: JobStore) -> None:
        job = _make_job(store, [42])
        runner = JobRunner(store=store, pipeline_factory=FakePipeline)  # type: ignore[arg-type]
        try:
            await runner.submit(job.job_id)
            await runner.drain()
            tasks = store.get_job_tasks(job.job_id)
            assert len(tasks) == 1
            assert tasks[0].status == "completed"
            assert tasks[0].result_summary is not None
            assert tasks[0].result_summary["labels_count"] == 1
            assert tasks[0].result_summary["root_causes_count"] == 1
        finally:
            await runner.shutdown()

    async def test_pipeline_error_marks_failed_and_job_completed_with_errors(
        self, store: JobStore
    ) -> None:
        """单失败不中断 job；有成功有失败 → completed_with_errors。"""
        job = _make_job(store, [1, 2])
        results = {1: _ok_result(1), 2: _fail_result(2)}

        def factory(options: dict[str, Any] | None = None) -> PipelineLike:
            return FakePipeline(results=results)

        runner = JobRunner(store=store, pipeline_factory=factory)
        try:
            await runner.submit(job.job_id)
            await runner.drain()
            loaded = store.get_job(job.job_id)
            assert loaded is not None
            assert loaded.status == "completed_with_errors"
            counts = store.get_task_counts(job.job_id)
            assert counts == {"completed": 1, "failed": 1}
        finally:
            await runner.shutdown()

    async def test_pipeline_exception_marks_task_failed(self, store: JobStore) -> None:
        """run_single 意外抛异常（防御）：单置 failed，job 不崩。"""
        job = _make_job(store, [7])

        def factory(options: dict[str, Any] | None = None) -> PipelineLike:
            return FakePipeline(raise_for={7})

        runner = JobRunner(store=store, pipeline_factory=factory)
        try:
            await runner.submit(job.job_id)
            await runner.drain()
            tasks = store.get_job_tasks(job.job_id)
            assert tasks[0].status == "failed"
            # 安全掩蔽：意外异常不落原始消息，仅记异常类型（对齐 pipeline.py 掩蔽策略）
            assert tasks[0].error is not None and "RuntimeError" in tasks[0].error
            loaded = store.get_job(job.job_id)
            assert loaded is not None
            assert loaded.status == "failed"
        finally:
            await runner.shutdown()

    async def test_all_failed_job_terminal_failed(self, store: JobStore) -> None:
        job = _make_job(store, [1, 2])
        runner = JobRunner(
            store=store,
            pipeline_factory=lambda *_: FakePipeline(raise_for={1, 2}),  # type: ignore[arg-type]
        )
        try:
            await runner.submit(job.job_id)
            await runner.drain()
            loaded = store.get_job(job.job_id)
            assert loaded is not None
            assert loaded.status == "failed"
        finally:
            await runner.shutdown()


class TestConcurrency:
    async def test_semaphore_limits_global_parallelism(self, store: JobStore) -> None:
        """全局 Semaphore 跨 job 限流：全局同时 in-flight 峰值 ≤ job_max_concurrency。"""
        counter = _SharedCounter()

        def factory(options: dict[str, Any] | None = None) -> PipelineLike:
            return FakePipeline(delay=0.02, shared_counter=counter)

        job_a = _make_job(store, [1, 2, 3, 4, 5])
        job_b = _make_job(store, [6, 7, 8, 9, 10])
        runner = JobRunner(store=store, pipeline_factory=factory, job_max_concurrency=2)
        try:
            await asyncio.gather(runner.submit(job_a.job_id), runner.submit(job_b.job_id))
            await runner.drain()
            assert counter.peak <= 2
        finally:
            await runner.shutdown()

    async def test_workers_not_exceed_task_count(self, store: JobStore) -> None:
        """3 单任务不会创建 10 个 worker（worker 数 = min(concurrency, tasks)）。"""
        gate = asyncio.Event()
        pipeline = FakePipeline(gate=gate)
        job = _make_job(store, [1, 2, 3])
        runner = JobRunner(
            store=store,
            pipeline_factory=lambda *_: pipeline,  # type: ignore[arg-type]
            job_max_concurrency=10,
        )
        try:
            await runner.submit(job.job_id)
            await asyncio.sleep(0.05)
            assert pipeline.peak_inflight <= 3
            gate.set()
            await runner.drain()
        finally:
            await runner.shutdown()


class TestCancel:
    async def test_cancel_skips_unclaimed_and_finalizes_cancelled(self, store: JobStore) -> None:
        """AC-1.3: cancel 后未领取单置 skipped，job 终态 cancelled。"""
        gate = asyncio.Event()
        pipeline = FakePipeline(gate=gate)
        job = _make_job(store, [1, 2, 3, 4])
        runner = JobRunner(
            store=store,
            pipeline_factory=lambda *_: pipeline,  # type: ignore[arg-type]
            job_max_concurrency=1,
        )
        try:
            await runner.submit(job.job_id)
            await asyncio.sleep(0.05)  # task 1 已在途（gate 阻塞）
            cancelled = await runner.cancel(job.job_id)
            assert cancelled is True
            gate.set()
            await runner.drain()
            counts = store.get_task_counts(job.job_id)
            assert counts.get("skipped") == 3
            loaded = store.get_job(job.job_id)
            assert loaded is not None
            assert loaded.status == "cancelled"
            # 在途单跑完按正常结果处理
            assert counts.get("completed") == 1
        finally:
            await runner.shutdown()

    async def test_cancel_unknown_job_returns_false(self, store: JobStore) -> None:
        runner = JobRunner(store=store, pipeline_factory=FakePipeline)  # type: ignore[arg-type]
        try:
            assert await runner.cancel("nope") is False
        finally:
            await runner.shutdown()


class TestPipelineLifecycle:
    async def test_lazy_created_once_per_job(self, store: JobStore) -> None:
        """m13: 每 job 惰性创建且仅创建一个 pipeline 实例。"""
        created: list[FakePipeline] = []

        def factory(options: dict[str, Any] | None = None) -> PipelineLike:
            pipeline = FakePipeline()
            created.append(pipeline)
            return pipeline

        job = _make_job(store, [1, 2, 3])
        runner = JobRunner(store=store, pipeline_factory=factory, job_max_concurrency=3)
        try:
            await runner.submit(job.job_id)
            await runner.drain()
            assert len(created) == 1
        finally:
            await runner.shutdown()

    async def test_each_job_gets_own_pipeline_instance(self, store: JobStore) -> None:
        """M5: 不同 job 必须 pipeline 隔离。"""
        created: list[FakePipeline] = []

        def factory(options: dict[str, Any] | None = None) -> PipelineLike:
            pipeline = FakePipeline()
            created.append(pipeline)
            return pipeline

        job_a = _make_job(store, [1])
        job_b = _make_job(store, [2])
        runner = JobRunner(store=store, pipeline_factory=factory)
        try:
            await runner.submit(job_a.job_id)
            await runner.drain()
            await runner.submit(job_b.job_id)
            await runner.drain()
            assert len(created) == 2
            assert created[0] is not created[1]
        finally:
            await runner.shutdown()

    async def test_pipeline_closed_after_job_finalized(self, store: JobStore) -> None:
        pipeline = FakePipeline()
        job = _make_job(store, [1])
        runner = JobRunner(
            store=store,
            pipeline_factory=lambda *_: pipeline,  # type: ignore[arg-type]
        )
        try:
            await runner.submit(job.job_id)
            await runner.drain()
            assert pipeline.close_calls == 1
        finally:
            await runner.shutdown()

    async def test_no_pipeline_created_when_cancelled_immediately(self, store: JobStore) -> None:
        """取消语义：未领取单直接 skipped，不应触发 pipeline 创建。"""
        created: list[FakePipeline] = []

        def factory(options: dict[str, Any] | None = None) -> PipelineLike:
            pipeline = FakePipeline()
            created.append(pipeline)
            return pipeline

        job = _make_job(store, [1, 2])
        runner = JobRunner(store=store, pipeline_factory=factory, job_max_concurrency=2)
        try:
            await runner.cancel(job.job_id)
            assert created == []
        finally:
            await runner.shutdown()


class TestFinalizeHook:
    async def test_on_finalize_callback_receives_terminal_job(self, store: JobStore) -> None:
        finalized: list[str] = []
        job = _make_job(store, [1])
        runner = JobRunner(
            store=store,
            pipeline_factory=FakePipeline,  # type: ignore[arg-type]
            on_finalize=lambda job_id: finalized.append(job_id),
        )
        try:
            await runner.submit(job.job_id)
            await runner.drain()
            assert finalized == [job.job_id]
        finally:
            await runner.shutdown()


class TestResume:
    async def test_submit_only_enqueues_unfinished_tasks(self, store: JobStore) -> None:
        """M8 恢复：已完成单保留，仅未完成单重新入队。"""
        job = _make_job(store, [1, 2, 3])
        store.update_job_task(job.job_id, 1, status="completed", result_summary={"x": 1})
        store.update_job_task(job.job_id, 2, status="running")
        store.reset_unfinished_tasks(job.job_id)  # running → pending

        calls: list[int] = []

        class RecordingPipeline(FakePipeline):
            async def run_single(
                self, task_id: int, *, incident_context: dict[str, Any] | None = None
            ) -> PipelineResult:
                calls.append(task_id)
                return await super().run_single(task_id)

        runner = JobRunner(
            store=store,
            pipeline_factory=lambda *_: RecordingPipeline(),  # type: ignore[arg-type]
        )
        try:
            await runner.submit(job.job_id)
            await runner.drain()
            assert sorted(calls) == [2, 3]
            counts = store.get_task_counts(job.job_id)
            assert counts == {"completed": 3}
        finally:
            await runner.shutdown()


class TestConclusionPersistence:
    """S4: 质量闸（M6）+ conclusions 入库 + 2MB 降级（m3）。"""

    async def test_success_saves_conclusion_with_digest(
        self, store: JobStore, tmp_path: Path
    ) -> None:
        """通过质量闸的单写入 conclusions，携带 job 的 options_digest。"""
        job = _make_job(store, [1])
        runner = JobRunner(
            store=store,
            pipeline_factory=FakePipeline,  # type: ignore[arg-type]
            output_root=tmp_path / "out",
        )
        try:
            await runner.submit(job.job_id)
            await runner.drain()
        finally:
            await runner.shutdown()
        conclusion = store.get_conclusion(1)
        assert conclusion is not None
        assert conclusion["options_digest"] == "digest"
        assert conclusion["concluded_at"]
        payload = conclusion["result_json"]
        # 序列化字段完整清单（design.md §4.7 M2 修复）
        assert payload["report"] == "# report 1"
        assert payload["labels"] == [{"label": "内存泄漏"}]
        for name in (
            "root_causes",
            "deep_root_causes",
            "violations",
            "standard_matches",
            "improvements",
            "code_change_analysis",
            "delphi_review",
            "conclusion_review",
            "image_evidence",
            "cluster_id",
        ):
            assert name in payload

    async def test_failed_task_not_saved(self, store: JobStore) -> None:
        job = _make_job(store, [2])
        runner = JobRunner(
            store=store,
            pipeline_factory=lambda *_: FakePipeline(results={2: _fail_result(2)}),  # type: ignore[arg-type]
        )
        try:
            await runner.submit(job.job_id)
            await runner.drain()
        finally:
            await runner.shutdown()
        assert store.get_conclusion(2) is None

    async def test_empty_report_fails_gate_marks_empty(self, store: JobStore) -> None:
        """M6: LLM 静默失败的空结论不过闸——completed 但不入库，标 conclusion_quality=empty。"""
        empty = _ok_result(3)
        empty.report = ""
        job = _make_job(store, [3])
        runner = JobRunner(
            store=store,
            pipeline_factory=lambda *_: FakePipeline(results={3: empty}),  # type: ignore[arg-type]
        )
        try:
            await runner.submit(job.job_id)
            await runner.drain()
        finally:
            await runner.shutdown()
        assert store.get_conclusion(3) is None
        tasks = store.get_job_tasks(job.job_id)
        assert tasks[0].status == "completed"
        assert tasks[0].result_summary is not None
        assert tasks[0].result_summary["conclusion_quality"] == "empty"
        assert tasks[0].result_summary["conclusion_source"] == "fresh"

    async def test_no_root_cause_signal_fails_gate(self, store: JobStore) -> None:
        """report 非空但 root_causes 与深度根因均空 → 不过闸。"""
        shallow = _ok_result(4)
        shallow.root_causes = []
        job = _make_job(store, [4])
        runner = JobRunner(
            store=store,
            pipeline_factory=lambda *_: FakePipeline(results={4: shallow}),  # type: ignore[arg-type]
        )
        try:
            await runner.submit(job.job_id)
            await runner.drain()
        finally:
            await runner.shutdown()
        assert store.get_conclusion(4) is None
        tasks = store.get_job_tasks(job.job_id)
        assert tasks[0].result_summary is not None
        assert tasks[0].result_summary["conclusion_quality"] == "empty"

    async def test_deep_root_causes_only_passes_gate(self, store: JobStore) -> None:
        """m2: asdict 后的 dict 恒非空，深度判定取内部 deep_root_causes 列表（实际结构，测试固化）。"""
        deep_only = _ok_result(5)
        deep_only.root_causes = []
        deep_only.deep_root_causes = {
            "problem_category": "code",
            "deep_root_causes": [{"layer": "直接原因", "description": "x"}],
        }
        job = _make_job(store, [5])
        runner = JobRunner(
            store=store,
            pipeline_factory=lambda *_: FakePipeline(results={5: deep_only}),  # type: ignore[arg-type]
        )
        try:
            await runner.submit(job.job_id)
            await runner.drain()
        finally:
            await runner.shutdown()
        assert store.get_conclusion(5) is not None
        tasks = store.get_job_tasks(job.job_id)
        assert tasks[0].result_summary is not None
        assert tasks[0].result_summary["conclusion_quality"] == "full"

    async def test_summary_records_fresh_conclusion(self, store: JobStore) -> None:
        job = _make_job(store, [6])
        runner = JobRunner(store=store, pipeline_factory=FakePipeline)  # type: ignore[arg-type]
        try:
            await runner.submit(job.job_id)
            await runner.drain()
        finally:
            await runner.shutdown()
        summary = store.get_job_tasks(job.job_id)[0].result_summary
        assert summary is not None
        assert summary["conclusion_source"] == "fresh"
        assert summary["conclusion_quality"] == "full"

    async def test_oversized_conclusion_degraded_to_file(
        self, store: JobStore, tmp_path: Path
    ) -> None:
        """m3: >2MB 先同步落盘 report 再写 report_path，剔除正文与图片证据，标 truncated。"""
        huge_report = "x" * (2 * 1024 * 1024 + 128)
        huge = _ok_result(8, report=huge_report)
        huge.image_evidence = "evidence text"
        job = _make_job(store, [8])
        runner = JobRunner(
            store=store,
            pipeline_factory=lambda *_: FakePipeline(results={8: huge}),  # type: ignore[arg-type]
            output_root=tmp_path / "out",
        )
        try:
            await runner.submit(job.job_id)
            await runner.drain()
        finally:
            await runner.shutdown()
        payload = store.get_conclusion(8)
        assert payload is not None
        result_json = payload["result_json"]
        assert result_json["truncated"] is True
        assert "report" not in result_json
        assert "image_evidence" not in result_json
        report_path = Path(result_json["report_path"])
        assert report_path.is_file()
        assert report_path.read_text(encoding="utf-8") == huge_report

    async def test_force_rerun_overwrites_conclusion(self, store: JobStore) -> None:
        """force 重算覆盖旧结论（单版本语义，design.md §4.7）。"""
        counter = {"n": 0}

        def factory(options: dict[str, Any] | None = None) -> PipelineLike:
            counter["n"] += 1
            return FakePipeline(results={5: _ok_result(5, report=f"# v{counter['n']}")})  # type: ignore[return-value]

        job1, _ = store.create_or_get([5], "force", {"use_llm": True}, "d1", None, None)
        runner = JobRunner(store=store, pipeline_factory=factory)
        try:
            await runner.submit(job1.job_id)
            await runner.drain()
            job2, _ = store.create_or_get([5], "force", {"use_llm": True}, "d2", None, None)
            await runner.submit(job2.job_id)
            await runner.drain()
        finally:
            await runner.shutdown()
        conclusion = store.get_conclusion(5)
        assert conclusion is not None
        assert conclusion["options_digest"] == "d2"
        assert conclusion["result_json"]["report"] == "# v2"


class TestIncidentMeta:
    """S6: job.incident_meta 按单注入 run_single(incident_context=...)。"""

    async def test_incident_meta_passed_to_pipeline(self, store: JobStore) -> None:
        """上传复盘文件的 job：每单携带关联 Incident 信息执行。"""
        job = _make_job(store, [101], incident_meta={101: {"issue_no": "defect-1"}})
        pipeline = FakePipeline()
        runner = JobRunner(
            store=store,
            pipeline_factory=lambda *_: pipeline,  # type: ignore[arg-type]
        )
        try:
            await runner.submit(job.job_id)
            await runner.drain()
            assert pipeline.incident_contexts[101] == {"issue_no": "defect-1"}
        finally:
            await runner.shutdown()

    async def test_plain_job_passes_none(self, store: JobStore) -> None:
        """普通 job（无 incident_meta）：run_single 收到 None，行为不变。"""
        job = _make_job(store, [102])
        pipeline = FakePipeline()
        runner = JobRunner(
            store=store,
            pipeline_factory=lambda *_: pipeline,  # type: ignore[arg-type]
        )
        try:
            await runner.submit(job.job_id)
            await runner.drain()
            assert pipeline.incident_contexts[102] is None
        finally:
            await runner.shutdown()


class TestDelphiR1Fixes:
    """delphi R1 修复固化：shutdown 排水超时（A2/C）/ worker 崩溃兜底（A4/B3）/ options 传递（A1）。"""

    async def test_shutdown_timeout_cancels_supervisors(self, store: JobStore) -> None:
        """A2/C：drain 超时后取消 supervisor，job 保持 running 由重启恢复接管（M8）。"""
        gate = asyncio.Event()
        job = _make_job(store, [1, 2, 3])
        runner = JobRunner(
            store=store,
            pipeline_factory=lambda *_: FakePipeline(gate=gate),  # type: ignore[arg-type]
            job_max_concurrency=3,
        )
        try:
            await runner.submit(job.job_id)
            await asyncio.sleep(0.05)  # 任务进入 gate 阻塞
            await asyncio.wait_for(runner.shutdown(drain_timeout=0.05), timeout=2.0)
            loaded = store.get_job(job.job_id)
            assert loaded is not None
            assert loaded.status == "running"
        finally:
            gate.set()

    async def test_worker_crash_marks_remaining_failed(
        self, store: JobStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A4/B3：worker 崩溃时 supervisor 兜底把残留 pending/running 单置 failed。"""
        job = _make_job(store, [1, 2, 3])

        async def crashing_run_task(*args: Any, **kwargs: Any) -> None:
            raise RuntimeError("worker crashed")

        monkeypatch.setattr(JobRunner, "_run_task", crashing_run_task)
        runner = JobRunner(
            store=store,
            pipeline_factory=lambda *_: FakePipeline(),  # type: ignore[arg-type]
            job_max_concurrency=3,
        )
        try:
            await runner.submit(job.job_id)
            await runner.drain()
            counts = store.get_task_counts(job.job_id)
            assert counts.get("failed", 0) >= 1
            loaded = store.get_job(job.job_id)
            assert loaded is not None
            assert loaded.status == "failed"
        finally:
            await runner.shutdown()

    async def test_factory_receives_options(self, store: JobStore) -> None:
        """A1：受理 options 传入工厂（design §2.4 降配契约接线）。"""
        job, _ = store.create_or_get([1], "force", {"use_llm": False}, "d", None, None)
        received: list[dict[str, Any] | None] = []

        def factory(options: dict[str, Any] | None = None) -> PipelineLike:
            received.append(options)
            return FakePipeline()

        runner = JobRunner(store=store, pipeline_factory=factory)
        try:
            await runner.submit(job.job_id)
            await runner.drain()
            assert received == [{"use_llm": False}]
        finally:
            await runner.shutdown()

    async def test_export_failure_discards_supervisor(
        self, store: JobStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """R2-B1 Major-a：导出失败 finalize 早退后摘除 supervisor 标记并关闭
        pipeline，cancel 返回 False（路由 fallback 直接落终态），不再假 202 悬挂。"""
        job = _make_job(store, [1])
        pipeline = FakePipeline()
        runner = JobRunner(
            store=store,
            pipeline_factory=lambda *_: pipeline,  # type: ignore[arg-type]
        )

        def failing_export(*args: Any, **kwargs: Any) -> None:
            # to_thread 调用同步函数：在工作线程中抛出 RuntimeError 才能触发
            # _finalize_job 的导出失败分支
            raise RuntimeError("export boom")

        monkeypatch.setattr(runner, "_export_job_outputs", failing_export)
        try:
            await runner.submit(job.job_id)
            await runner.drain()
            assert job.job_id not in runner._supervisors
            assert await runner.cancel(job.job_id) is False
            loaded = store.get_job(job.job_id)
            assert loaded is not None
            assert loaded.status == "running"  # 留给重启恢复接管（M8）
        finally:
            await runner.shutdown()
        assert pipeline.close_calls == 1  # 导出失败路径同样回收 pipeline（R2 minor）

    async def test_submit_all_skipped_finalizes_cancelled(self, store: JobStore) -> None:
        """R2-B2 固化：全部单已 skipped（如 cancel-before-submit 后重复 submit）
        → 幂等 finalize cancelled，不误判 completed。"""
        job = _make_job(store, [1, 2])
        store.skip_unstarted_tasks(job.job_id)
        runner = JobRunner(
            store=store,
            pipeline_factory=lambda *_: FakePipeline(),  # type: ignore[arg-type]
        )
        try:
            await runner.submit(job.job_id)
            await runner.drain()
            loaded = store.get_job(job.job_id)
            assert loaded is not None
            assert loaded.status == "cancelled"
        finally:
            await runner.shutdown()


class TestCorrelationIdScope:
    """#12：异步作业的 correlation_id 就是 job_id。

    选 job_id 而不是另造一个 id：job_id 已经是这个作业的对外标识（状态端点、结果下载 URL
    都用它），日志再带一次同值字符串就能与 API 响应直接 join，不需要对照表。
    """

    async def test_every_task_of_a_job_logs_under_the_same_job_id(self, store: JobStore) -> None:
        job = _make_job(store, [1, 2])
        seen: list[str | None] = []

        class _CidRecordingPipeline(FakePipeline):
            async def run_single(
                self, task_id: int, *, incident_context: dict[str, Any] | None = None
            ) -> PipelineResult:
                seen.append(current_correlation_id())
                return await super().run_single(task_id, incident_context=incident_context)

        # 让第 2 单在 run_single 里抛：job_runner 自己那行 "Job task crashed" 就是必到的
        # 生产日志点——用它证明 cid 真进了日志（contextvar 里有值 ≠ patcher 把它注入了）。
        def factory(options: dict[str, Any] | None = None) -> PipelineLike:
            return _CidRecordingPipeline(raise_for={2})

        lines: list[str] = []
        sink_id = logger.add(
            lines.append, level="ERROR", format="{extra[correlation_id]}|{message}"
        )
        runner = JobRunner(store=store, pipeline_factory=factory, job_max_concurrency=2)
        try:
            await runner.submit(job.job_id)
            await runner.drain()
        finally:
            logger.remove(sink_id)
            await runner.shutdown()

        assert seen == [job.job_id, job.job_id]  # 并发两单同属一个作业
        crashed = [line for line in lines if "Job task crashed" in line]
        assert len(crashed) == 1
        assert crashed[0].split("|", 1)[0] == job.job_id

    async def test_two_jobs_do_not_share_a_correlation_id(self, store: JobStore) -> None:
        """串台检查：两个作业同时在跑时，各自的日志只能落在自己的 id 下。"""
        job_a = _make_job(store, [1])
        job_b = _make_job(store, [2])
        seen: dict[str, list[str | None]] = {"a": [], "b": []}

        def _pipeline(bucket: str) -> FakePipeline:
            class _Recording(FakePipeline):
                async def run_single(
                    self, task_id: int, *, incident_context: dict[str, Any] | None = None
                ) -> PipelineResult:
                    seen[bucket].append(current_correlation_id())
                    return await super().run_single(task_id, incident_context=incident_context)

            return _Recording()

        runners = [
            JobRunner(store=store, pipeline_factory=lambda *_: _pipeline("a")),  # type: ignore[arg-type,misc]
            JobRunner(store=store, pipeline_factory=lambda *_: _pipeline("b")),  # type: ignore[arg-type,misc]
        ]
        try:
            await runners[0].submit(job_a.job_id)
            await runners[1].submit(job_b.job_id)
            await runners[0].drain()
            await runners[1].drain()
        finally:
            for runner in runners:
                await runner.shutdown()

        assert seen["a"] == [job_a.job_id]
        assert seen["b"] == [job_b.job_id]


class TestReportLinkSummary:
    async def test_task_result_summary_carries_report_url_and_summary(
        self, store: JobStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("REPORT_URL_PREFIX", "https://review.example.com/reports")
        result = _ok_result(
            42, root_causes=[{"cause_type": "资源泄漏", "description": "连接未释放"}]
        )
        job = _make_job(store, [42])

        def factory(_options: dict[str, Any] | None = None) -> PipelineLike:
            return FakePipeline(results={42: result})

        runner = JobRunner(store=store, pipeline_factory=factory)
        try:
            await runner.submit(job.job_id)
            await runner.drain()
            summary = store.get_job_tasks(job.job_id)[0].result_summary
            assert summary is not None
            assert summary["report_url"] == "https://review.example.com/reports/review_42.html"
            assert "连接未释放" in summary["summary"]
        finally:
            await runner.shutdown()
