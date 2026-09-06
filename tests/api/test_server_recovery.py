"""S8: lifespan 恢复三态 + health 暴露 + 终态导出测试（design §4.3/§6/§10）。

恢复顺序固定：抢锁（jobs-worker.lock）→ enable 判定 → 恢复三态（M8）：
pending 重入队 / running 断点续跑（完成单保留）/ 全终态补导出 + 回调重发。
恢复仅由租约持有者执行，无删除副作用。health 上报 job_worker + job_worker_lease。
终态导出三件套（summary.json / batch_report.md+.html / batch_summary.xlsx）落盘
output/jobs/{job_id}/，临时文件 + os.replace 原子替换（m8）。

锁文件默认与 jobs.db 同目录：生产 = data/jobs-worker.lock（design §10），
测试注入 tmp db 时锁随 tmp 目录，严禁触碰真实 data/。
"""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from fastapi.testclient import TestClient
from openpyxl import Workbook
from starlette.applications import Starlette

from src.analyzer.pipeline import PipelineResult
from src.api.job_store import JobStore, compute_options_digest
from src.api.server import create_app
from src.api.worker_lease import WorkerLease


class _FakePipeline:
    """记录 run_single 调用序（恢复断言：仅未完成单重跑）。"""

    def __init__(self) -> None:
        self.calls: list[int] = []

    async def run_single(
        self, task_id: int, *, incident_context: dict[str, Any] | None = None
    ) -> PipelineResult:
        self.calls.append(task_id)
        result = PipelineResult(task_id=task_id)
        result.report = f"# report {task_id}"
        result.labels = [{"label": "内存泄漏"}]
        result.root_causes = [{"cause": "unclosed"}]
        return result

    async def close(self) -> None:
        return None


class _FakeFactory:
    def __init__(self) -> None:
        self.pipelines: list[_FakePipeline] = []

    def __call__(self, options: dict[str, Any] | None = None) -> _FakePipeline:
        pipeline = _FakePipeline()
        self.pipelines.append(pipeline)
        return pipeline

    @property
    def calls(self) -> list[int]:
        return [task_id for pipeline in self.pipelines for task_id in pipeline.calls]


class _RecordingNotifier:
    """恢复重发断言替身（M8.4）。"""

    def __init__(self) -> None:
        self.notify_calls: list[tuple[str, dict[str, Any]]] = []

    async def notify(self, job_id: str, payload: dict[str, Any]) -> bool:
        self.notify_calls.append((job_id, payload))
        return True

    def dispatch(self, job_id: str, payload: dict[str, Any]) -> None:
        self.notify_calls.append((job_id, payload))

    async def aclose(self) -> None:
        """对齐 CallbackNotifier.aclose（blind-review M3: lifespan 关闭调用）。"""
        return None


def _seed_store(tmp_path: Path) -> JobStore:
    return JobStore(db_path=tmp_path / "jobs.db")


def _seed_job(
    store: JobStore,
    task_ids: list[int],
    *,
    callback_url: str | None = None,
    incident_meta: dict[int, dict[str, Any]] | None = None,
) -> str:
    job, _created = store.create_or_get(
        task_ids=task_ids,
        conclusion_mode="force",
        options={},
        options_digest=compute_options_digest({}),
        callback_url=callback_url,
        batch_name=None,
        incident_meta=incident_meta,
    )
    return job.job_id


def _make_client(
    tmp_path: Path,
    factory: _FakeFactory,
    *,
    enable_worker: bool = True,
    lock_path: Path | None = None,
    output_root: Path | None = None,
    db_path: Path | None = None,
) -> TestClient:
    app = create_app(
        valid_tokens=None,
        allow_unauthenticated=True,
        job_store_db_path=db_path if db_path is not None else tmp_path / "jobs.db",
        enable_job_worker=enable_worker,
        job_pipeline_factory=factory,
        job_worker_lock_path=lock_path,
        job_output_root=output_root,
    )
    return TestClient(app)


def _starlette_app(client: TestClient) -> Starlette:
    """TestClient.app 静态标注为 ASGI callable，运行时实为 Starlette 实例。"""
    return cast("Starlette", client.app)


def _portal_call(client: TestClient, func: Callable[..., Any], *args: Any) -> Any:
    """portal 仅在 client lifespan 内非 None；函数式转发绕开 Optional 联合。"""
    portal = client.portal
    assert portal is not None, "TestClient lifespan not active"
    return portal.call(func, *args)


def _drain(client: TestClient) -> None:
    runner = getattr(_starlette_app(client).state, "job_runner", None)
    if runner is not None:
        _portal_call(client, runner.drain)


class TestHealthExposure:
    """health 暴露 job_worker + job_worker_lease（AC-6.2 可观测）。"""

    def test_reports_disabled_without_job_infra(self) -> None:
        app = create_app(allow_unauthenticated=True)
        with TestClient(app) as client:
            payload = client.get("/health").json()
        assert payload["job_worker"] is False
        assert payload["job_worker_lease"] == "disabled"

    def test_reports_held_when_worker_acquires_lease(self, tmp_path: Path) -> None:
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory, lock_path=tmp_path / "jobs-worker.lock")
        with client:
            payload = client.get("/health").json()
        assert payload["job_worker"] is True
        assert payload["job_worker_lease"] == "held"

    def test_reports_released_and_disables_worker_when_lease_taken(self, tmp_path: Path) -> None:
        lock_path = tmp_path / "jobs-worker.lock"
        holder = WorkerLease(lock_path)
        assert holder.acquire() is True
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory, lock_path=lock_path)
        with client:
            payload = client.get("/health").json()
            response = client.post("/api/v1/reviews/jobs", json={"task_ids": ["101"]})
            assert response.status_code == 202
            job_id = response.json()["job_id"]
            status_payload = client.get(f"/api/v1/reviews/jobs/{job_id}").json()
        holder.release()

        assert payload["job_worker"] is False
        assert payload["job_worker_lease"] == "released"
        # 未抢到租约 → enable_job_worker=False：任务停留 pending，不执行
        assert status_payload["status"] == "pending"
        assert factory.calls == []


class TestRecoveryOnStartup:
    """恢复三态（M8）：仅租约持有者执行，无删除副作用。"""

    def test_pending_job_requeued_and_completed(self, tmp_path: Path) -> None:
        store = _seed_store(tmp_path)
        job_id = _seed_job(store, [1, 2])
        store.close()

        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            _drain(client)
            status_payload = client.get(f"/api/v1/reviews/jobs/{job_id}").json()

        assert status_payload["status"] == "completed"
        assert sorted(factory.calls) == [1, 2]

    def test_running_job_resets_unfinished_and_keeps_completed(self, tmp_path: Path) -> None:
        store = _seed_store(tmp_path)
        job_id = _seed_job(store, [1, 2, 3])
        store.update_job_status(job_id, "running")
        store.update_job_task(
            job_id,
            1,
            status="completed",
            result_summary={"labels_count": 1},
            conclusion_source="fresh",
        )
        store.update_job_task(job_id, 3, status="running")
        store.close()

        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            _drain(client)
            status_payload = client.get(f"/api/v1/reviews/jobs/{job_id}").json()

        # 已完成单保留不重跑；running/pending 重置重跑（M8.2）
        assert sorted(factory.calls) == [2, 3]
        assert status_payload["status"] == "completed"
        assert status_payload["task_counts"]["completed"] == 3

    def test_all_terminal_running_job_finalizes_without_rerun(self, tmp_path: Path) -> None:
        """M8.3: 崩溃于终态导出前——补 finalize + 导出，不重跑任何单。"""
        output_root = tmp_path / "output"
        store = _seed_store(tmp_path)
        job_id = _seed_job(store, [1, 2])
        store.update_job_status(job_id, "running")
        for task_id in (1, 2):
            store.update_job_task(
                job_id,
                task_id,
                status="completed",
                result_summary={"labels_count": 1},
                conclusion_source="fresh",
            )
        store.close()

        factory = _FakeFactory()
        client = _make_client(tmp_path, factory, output_root=output_root)
        with client:
            _drain(client)
            status_payload = client.get(f"/api/v1/reviews/jobs/{job_id}").json()

        assert status_payload["status"] == "completed"
        assert factory.calls == []
        # 补执行的终态导出（M8.3 + m8）
        assert (output_root / job_id / "summary.json").is_file()

    def test_undelivered_callback_resent_on_recovery(self, tmp_path: Path) -> None:
        """M8.4: 终态且 callback_state != delivered → 恢复时重发回调。"""
        store = _seed_store(tmp_path)
        job_id = _seed_job(store, [1], callback_url="https://callback.example.com/hook")
        store.update_job_status(job_id, "completed")
        store.update_callback_state(job_id, "failed")
        store.close()

        factory = _FakeFactory()
        app = create_app(
            valid_tokens=None,
            allow_unauthenticated=True,
            job_store_db_path=tmp_path / "jobs.db",
            enable_job_worker=True,
            job_pipeline_factory=factory,
            job_worker_lock_path=tmp_path / "jobs-worker.lock",
        )
        notifier = _RecordingNotifier()
        app.state.job_notifier = notifier  # type: ignore[assignment]
        with TestClient(app) as client:
            _drain(client)

        assert len(notifier.notify_calls) == 1
        resent_job_id, payload = notifier.notify_calls[0]
        assert resent_job_id == job_id
        assert payload["status"] == "completed"
        assert payload["total"] == 1
        assert payload["result_url"].endswith(f"/reviews/jobs/{job_id}/result")

    def test_delivered_callback_not_resent(self, tmp_path: Path) -> None:
        store = _seed_store(tmp_path)
        job_id = _seed_job(store, [1], callback_url="https://callback.example.com/hook")
        store.update_job_status(job_id, "completed")
        store.update_callback_state(job_id, "delivered")
        store.close()

        factory = _FakeFactory()
        app = create_app(
            valid_tokens=None,
            allow_unauthenticated=True,
            job_store_db_path=tmp_path / "jobs.db",
            enable_job_worker=True,
            job_pipeline_factory=factory,
            job_worker_lock_path=tmp_path / "jobs-worker.lock",
        )
        notifier = _RecordingNotifier()
        app.state.job_notifier = notifier  # type: ignore[assignment]
        with TestClient(app) as client:
            _drain(client)

        assert notifier.notify_calls == []


class TestTerminalExports:
    """终态导出三件套（AC-7.1）：summary.json + batch_report.md/.html + batch_summary.xlsx。"""

    _EXPECTED_FILES = ("summary.json", "batch_report.md", "batch_report.html", "batch_summary.xlsx")

    def test_finalize_writes_all_output_files(self, tmp_path: Path) -> None:
        output_root = tmp_path / "output"
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory, output_root=output_root)
        with client:
            job_id = client.post("/api/v1/reviews/jobs", json={"task_ids": ["101"]}).json()[
                "job_id"
            ]
            _drain(client)

        job_dir = output_root / job_id
        for name in self._EXPECTED_FILES:
            assert (job_dir / name).is_file(), f"missing output file: {name}"

    def test_summary_json_contents(self, tmp_path: Path) -> None:
        output_root = tmp_path / "output"
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory, output_root=output_root)
        with client:
            job_id = client.post("/api/v1/reviews/jobs", json={"task_ids": ["101"]}).json()[
                "job_id"
            ]
            _drain(client)

        summary = json.loads((output_root / job_id / "summary.json").read_text(encoding="utf-8"))
        assert summary["job_id"] == job_id
        assert summary["status"] == "completed"
        assert summary["totals"]["total"] == 1
        assert summary["totals"]["completed"] == 1
        assert summary["detected_template"] is None  # create 受理无模板信息
        assert summary["elapsed_seconds"] is not None
        (task_entry,) = summary["tasks"]
        assert task_entry["task_id"] == 101
        assert task_entry["status"] == "completed"
        assert task_entry["conclusion_quality"] == "full"
        assert task_entry["labels_summary"] == ["内存泄漏"]

    def test_upload_detected_template_recorded_in_summary(self, tmp_path: Path) -> None:
        """upload 受理记录模板类型（design §6: summary.json 含 detected_template）。"""
        output_root = tmp_path / "output"
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory, output_root=output_root)

        workbook = Workbook()
        sheet = workbook.active
        sheet["A1"] = "缺陷单号"  # type: ignore[union-attr]
        sheet["A2"] = 101  # type: ignore[union-attr]
        sheet["A3"] = 102  # type: ignore[union-attr]
        xlsx_bytes = _workbook_bytes(workbook)

        with client:
            response = client.post(
                "/api/v1/reviews/jobs/upload",
                files={"file": ("batch.xlsx", xlsx_bytes, "application/vnd.openxml")},
            )
            assert response.status_code == 202, response.text
            job_id = response.json()["job_id"]
            assert response.json()["detected_template"] == "A"
            _drain(client)

        summary = json.loads((output_root / job_id / "summary.json").read_text(encoding="utf-8"))
        assert summary["detected_template"] == "A"

    def test_human_conclusion_passthrough_annotated(self, tmp_path: Path) -> None:
        """AC-7.2: 人工结论列透传到输出物并标注"来自复盘文件"。"""
        output_root = tmp_path / "output"
        store = _seed_store(tmp_path)
        job_id = _seed_job(
            store,
            [101],
            incident_meta={101: {"issue_no": "defect-1", "extra": {"泄漏原因": "人工结论X"}}},
        )
        store.close()

        factory = _FakeFactory()
        client = _make_client(tmp_path, factory, output_root=output_root)
        with client:
            _drain(client)

        summary = json.loads((output_root / job_id / "summary.json").read_text(encoding="utf-8"))
        (task_entry,) = summary["tasks"]
        assert task_entry["incident_passthrough"]["泄漏原因"] == "人工结论X"

        markdown = (output_root / job_id / "batch_report.md").read_text(encoding="utf-8")
        assert "人工结论X" in markdown
        assert "来自复盘文件" in markdown

    def test_custom_output_root_served_via_files_endpoint(self, tmp_path: Path) -> None:
        """blind-review High #2: files 下载与导出同源（app.state 注入），自定义 output_root 可达。"""
        output_root = tmp_path / "custom-outputs"
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory, output_root=output_root)
        with client:
            job_id = client.post("/api/v1/reviews/jobs", json={"task_ids": ["201"]}).json()[
                "job_id"
            ]
            _drain(client)
            response = client.get(f"/api/v1/reviews/jobs/{job_id}/files/summary.json")
        assert response.status_code == 200
        payload = json.loads(response.content)
        assert payload["job_id"] == job_id


def _workbook_bytes(workbook: Workbook) -> bytes:
    import io

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
