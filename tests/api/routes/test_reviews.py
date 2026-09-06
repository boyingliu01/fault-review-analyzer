"""reviews 端点族测试（S3: 受理/状态/取消/结果/文件下载）。

现有 /analyze、/analyze/batch、/tasks/{id}/result 契约零改动——本文件只测新增端点。
"""

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from starlette.applications import Starlette

from src.analyzer.pipeline import PipelineResult
from src.api.job_store import compute_options_digest
from src.api.routes import reviews as reviews_routes
from src.api.server import create_app
from src.api.server_models import ReviewJobOptions


class _FakePipeline:
    """可控 fake：gate 阻塞在途单，支撑 cancel/幂等时序断言。"""

    def __init__(self, gate: asyncio.Event | None = None) -> None:
        self.gate = gate
        self.calls: list[int] = []
        self.close_calls = 0

    async def run_single(
        self, task_id: int, *, incident_context: dict[str, Any] | None = None
    ) -> PipelineResult:
        self.calls.append(task_id)
        if self.gate is not None:
            await self.gate.wait()
        result = PipelineResult(task_id=task_id)
        result.report = f"# report {task_id}"
        result.labels = [{"label": "内存泄漏"}]
        result.root_causes = [{"cause": "unclosed"}]
        return result

    async def close(self) -> None:
        self.close_calls += 1


class _FakeFactory:
    def __init__(self, gate: asyncio.Event | None = None) -> None:
        self.gate = gate
        self.pipelines: list[_FakePipeline] = []

    def __call__(self, options: dict[str, Any] | None = None) -> _FakePipeline:
        pipeline = _FakePipeline(gate=self.gate)
        self.pipelines.append(pipeline)
        return pipeline


def _make_client(
    tmp_path: Path,
    factory: _FakeFactory,
    *,
    enable_worker: bool = True,
    **extra: Any,
) -> TestClient:
    app = create_app(
        valid_tokens=None,
        allow_unauthenticated=True,
        job_store_db_path=tmp_path / "jobs.db",
        enable_job_worker=enable_worker,
        job_pipeline_factory=factory,
        **extra,
    )
    return TestClient(app)


def _create_job(client: TestClient, payload: dict[str, Any]) -> dict[str, Any]:
    response = client.post("/api/v1/reviews/jobs", json=payload)
    assert response.status_code == 202, response.text
    return dict(response.json())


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


class TestCreateJobEndpoint:
    def test_create_returns_202_with_job_id(self, tmp_path: Path) -> None:
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            data = _create_job(client, {"task_ids": ["12345"]})
        assert data["created"] is True
        assert data["status"] == "pending"
        assert data["total"] == 1
        assert len(data["job_id"]) == 32

    def test_create_accepts_int_task_ids(self, tmp_path: Path) -> None:
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            data = _create_job(client, {"task_ids": [100, 200]})
        assert data["total"] == 2

    def test_create_invalid_task_id_returns_400(self, tmp_path: Path) -> None:
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            response = client.post("/api/v1/reviews/jobs", json={"task_ids": ["abc"]})
        assert response.status_code == 400
        assert response.json()["detail"]["error"] == "InvalidTaskId"

    def test_create_empty_task_ids_returns_422(self, tmp_path: Path) -> None:
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            response = client.post("/api/v1/reviews/jobs", json={"task_ids": []})
        assert response.status_code == 422

    def test_create_over_batch_limit_returns_422(self, tmp_path: Path) -> None:
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            response = client.post(
                "/api/v1/reviews/jobs", json={"task_ids": [str(i) for i in range(1001)]}
            )
        assert response.status_code == 422

    def test_create_invalid_callback_url_returns_400(self, tmp_path: Path) -> None:
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            response = client.post(
                "/api/v1/reviews/jobs",
                json={"task_ids": ["1"], "callback_url": "http://127.0.0.1/cb"},
            )
        assert response.status_code == 400

    def test_idempotent_duplicate_returns_same_job_id(self, tmp_path: Path) -> None:
        """AC-1.1: 同幂等键进行中重复受理返回既有 job_id。"""
        gate = asyncio.Event()
        factory = _FakeFactory(gate=gate)
        client = _make_client(tmp_path, factory)
        with client:
            first = _create_job(client, {"task_ids": ["7", "8"]})
            second = _create_job(client, {"task_ids": ["8", "7"]})
            gate.set()
            _drain(client)
        assert first["job_id"] == second["job_id"]
        assert first["created"] is True
        assert second["created"] is False

    def test_job_infra_not_configured_returns_503(self) -> None:
        """默认 create_app（不传 db_path）：reviews 端点明确 503，不影响既有端点。"""
        app = create_app(valid_tokens=None, allow_unauthenticated=True)
        client = TestClient(app)
        with client:
            response = client.post("/api/v1/reviews/jobs", json={"task_ids": ["1"]})
        assert response.status_code == 503

    def test_conclusion_mode_forwarded_to_store(self, tmp_path: Path) -> None:
        gate = asyncio.Event()
        factory = _FakeFactory(gate=gate)
        client = _make_client(tmp_path, factory)
        with client:
            data = _create_job(client, {"task_ids": ["1"], "conclusion_mode": "reuse"})
            gate.set()
            _drain(client)
            job = _starlette_app(client).state.job_store.get_job(data["job_id"])
        assert job is not None
        assert job.conclusion_mode == "reuse"


class TestJobStatusEndpoint:
    def test_status_with_two_layer_progress(self, tmp_path: Path) -> None:
        """AC-1.2: job 级 total/done + task 级 counts。"""
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            data = _create_job(client, {"task_ids": ["1", "2", "3"]})
            _drain(client)
            response = client.get(f"/api/v1/reviews/jobs/{data['job_id']}")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "completed"
        assert body["total"] == 3
        assert body["done"] == 3
        assert body["task_counts"] == {"completed": 3}

    def test_status_unknown_job_404(self, tmp_path: Path) -> None:
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            response = client.get("/api/v1/reviews/jobs/missing")
        assert response.status_code == 404


class TestListJobsEndpoint:
    def test_list_with_filter_and_pagination(self, tmp_path: Path) -> None:
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            _create_job(client, {"task_ids": ["1"]})
            _create_job(client, {"task_ids": ["2"]})
            _create_job(client, {"task_ids": ["3"]})
            _drain(client)
            response = client.get("/api/v1/reviews/jobs?page=1&page_size=2")
        assert response.status_code == 200
        body = response.json()
        assert body["total"] == 3
        assert len(body["jobs"]) == 2
        assert body["page"] == 1
        assert body["page_size"] == 2


class TestCancelEndpoint:
    def test_cancel_finalizes_cancelled(self, tmp_path: Path) -> None:
        """AC-1.3: cancel 后未领取单 skipped，job 终态 cancelled。"""
        gate = asyncio.Event()
        factory = _FakeFactory(gate=gate)
        client = _make_client(tmp_path, factory, job_max_concurrency=1)
        with client:
            data = _create_job(client, {"task_ids": ["1", "2", "3", "4"]})
            # 等 worker 领取第一单进入在途（gate 阻塞）
            for _ in range(50):
                tasks = _starlette_app(client).state.job_store.get_job_tasks(data["job_id"])
                if any(t.status == "running" for t in tasks):
                    break
                _portal_call(client, asyncio.sleep, 0.01)
            response = client.post(f"/api/v1/reviews/jobs/{data['job_id']}/cancel")
            assert response.status_code == 202
            gate.set()
            _drain(client)
            status_response = client.get(f"/api/v1/reviews/jobs/{data['job_id']}")
        body = status_response.json()
        assert body["status"] == "cancelled"
        assert body["task_counts"].get("skipped") == 3
        assert body["task_counts"].get("completed") == 1

    def test_cancel_without_worker_finalizes_cancelled(self, tmp_path: Path) -> None:
        """blind-review M7: runner=None（本实例无执行权）时 skip 后直接落 cancelled 终态。"""
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory, enable_worker=False)
        with client:
            data = _create_job(client, {"task_ids": ["1", "2"]})
            response = client.post(f"/api/v1/reviews/jobs/{data['job_id']}/cancel")
            assert response.status_code == 202
            status_payload = client.get(f"/api/v1/reviews/jobs/{data['job_id']}").json()
        assert status_payload["status"] == "cancelled"
        assert status_payload["task_counts"] == {"skipped": 2}

    def test_cancel_unknown_job_404(self, tmp_path: Path) -> None:
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            response = client.post("/api/v1/reviews/jobs/missing/cancel")
        assert response.status_code == 404


class TestResultEndpoint:
    def test_result_available_after_terminal(self, tmp_path: Path) -> None:
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            data = _create_job(client, {"task_ids": ["11", "22"]})
            _drain(client)
            response = client.get(f"/api/v1/reviews/jobs/{data['job_id']}/result")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "completed"
        assert len(body["tasks"]) == 2
        first = body["tasks"][0]
        assert first["status"] == "completed"
        assert first["result_summary"]["labels_count"] == 1

    def test_result_not_ready_returns_409(self, tmp_path: Path) -> None:
        gate = asyncio.Event()
        factory = _FakeFactory(gate=gate)
        client = _make_client(tmp_path, factory)
        with client:
            data = _create_job(client, {"task_ids": ["1"]})
            response = client.get(f"/api/v1/reviews/jobs/{data['job_id']}/result")
            gate.set()
            _drain(client)
        assert response.status_code == 409

    def test_result_unknown_job_404(self, tmp_path: Path) -> None:
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            response = client.get("/api/v1/reviews/jobs/missing/result")
        assert response.status_code == 404


class TestFilesEndpoint:
    def test_path_traversal_blocked(self, tmp_path: Path) -> None:
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            data = _create_job(client, {"task_ids": ["1"]})
            _drain(client)
            response = client.get(
                f"/api/v1/reviews/jobs/{data['job_id']}/files/..%2F..%2Fsecret.txt"
            )
            assert response.status_code in (400, 404)
            response2 = client.get(
                f"/api/v1/reviews/jobs/{data['job_id']}/files/%2e%2e%2f%2e%2e%2fsecret.txt"
            )
            assert response2.status_code in (400, 404)

    def test_malformed_job_id_rejected(self, tmp_path: Path) -> None:
        """blind-review Critical #1: 非 32hex job_id 强拒 400（Windows 反斜杠穿越向量）。"""
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            # %5C 解码为反斜杠：路由 {job_id} 匹配放行后可构造相对路径穿越
            traversal = client.get("/api/v1/reviews/jobs/..%5C..%5Csecret/files/summary.json")
            not_hex = client.get("/api/v1/reviews/jobs/zz-not-a-hex-id/files/summary.json")
        assert traversal.status_code == 400
        assert traversal.json()["detail"]["error"] == "InvalidJobId"
        assert not_hex.status_code == 400

    def test_terminal_export_served_and_unknown_file_404(self, tmp_path: Path) -> None:
        """S8 终态导出后 files 端点返回已导出文件；未知文件名仍 404。"""
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            data = _create_job(client, {"task_ids": ["1"]})
            _drain(client)
            response = client.get(f"/api/v1/reviews/jobs/{data['job_id']}/files/summary.json")
            assert response.status_code == 200
            unknown = client.get(
                f"/api/v1/reviews/jobs/{data['job_id']}/files/definitely-missing.txt"
            )
        assert unknown.status_code == 404


class TestLegacyContractUnchanged:
    def test_analyze_endpoints_still_registered(self, tmp_path: Path) -> None:
        """回归保护：reviews 引入后现有 /analyze 契约仍注册。"""
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            response = client.post("/analyze", json={"task_id": "1", "options": {"use_llm": False}})
        # /analyze 走真实 pipeline（会失败于无 API 配置），但必须是 200/5xx 而非 404
        assert response.status_code != 404


def _default_options_digest() -> str:
    return compute_options_digest(ReviewJobOptions().model_dump())


class TestReuseMode:
    """S4: conclusion_mode=reuse 受理命中流程（M1: digest 一致才命中）。"""

    def test_reuse_hit_completes_without_pipeline(self, tmp_path: Path) -> None:
        """命中单直接 completed（source=reused）：零 pipeline 创建 = 零 LLM 调用。"""
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            store = _starlette_app(client).state.job_store
            store.save_conclusion(
                101,
                _default_options_digest(),
                {
                    "labels": [{"label": "内存泄漏"}],
                    "root_causes": [{"cause": "x"}],
                    "report": "# old",
                },
            )
            data = _create_job(client, {"task_ids": ["101"], "conclusion_mode": "reuse"})
            _drain(client)
            result = client.get(f"/api/v1/reviews/jobs/{data['job_id']}/result").json()
            status = client.get(f"/api/v1/reviews/jobs/{data['job_id']}").json()
        assert factory.pipelines == []
        assert status["status"] == "completed"
        task = result["tasks"][0]
        assert task["status"] == "completed"
        assert task["conclusion_source"] == "reused"
        assert task["result_summary"]["conclusion_quality"] == "full"
        assert task["result_summary"]["concluded_at"]

    def test_reuse_miss_runs_normally(self, tmp_path: Path) -> None:
        """无结论单正常入队执行，source=fresh。"""
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            data = _create_job(client, {"task_ids": ["201"], "conclusion_mode": "reuse"})
            _drain(client)
            result = client.get(f"/api/v1/reviews/jobs/{data['job_id']}/result").json()
        assert factory.pipelines[0].calls == [201]
        assert result["tasks"][0]["conclusion_source"] == "fresh"

    def test_reuse_digest_mismatch_recomputes(self, tmp_path: Path) -> None:
        """M1: options_digest 不一致视为未命中——宁重算不误用降配结论。"""
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            store = _starlette_app(client).state.job_store
            store.save_conclusion(301, "different-digest", {"report": "# old"})
            data = _create_job(client, {"task_ids": ["301"], "conclusion_mode": "reuse"})
            _drain(client)
            result = client.get(f"/api/v1/reviews/jobs/{data['job_id']}/result").json()
        assert factory.pipelines[0].calls == [301]
        assert result["tasks"][0]["conclusion_source"] == "fresh"

    def test_force_mode_ignores_existing_conclusion(self, tmp_path: Path) -> None:
        """force（默认）无视已有结论强制重算并覆盖。"""
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            store = _starlette_app(client).state.job_store
            store.save_conclusion(401, _default_options_digest(), {"report": "# old"})
            data = _create_job(client, {"task_ids": ["401"]})
            _drain(client)
            result = client.get(f"/api/v1/reviews/jobs/{data['job_id']}/result").json()
        assert factory.pipelines[0].calls == [401]
        assert result["tasks"][0]["conclusion_source"] == "fresh"

    def test_reuse_partial_hit_mixed_sources(self, tmp_path: Path) -> None:
        """部分命中：命中单 reused + 未命中单 fresh，job 仍 completed。"""
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            store = _starlette_app(client).state.job_store
            store.save_conclusion(
                501,
                _default_options_digest(),
                {"labels": [], "root_causes": [{"cause": "x"}]},
            )
            data = _create_job(client, {"task_ids": ["501", "502"], "conclusion_mode": "reuse"})
            _drain(client)
            result = client.get(f"/api/v1/reviews/jobs/{data['job_id']}/result").json()
            status = client.get(f"/api/v1/reviews/jobs/{data['job_id']}").json()
        assert status["status"] == "completed"
        by_id = {task["task_id"]: task for task in result["tasks"]}
        assert by_id[501]["conclusion_source"] == "reused"
        assert by_id[502]["conclusion_source"] == "fresh"


def _xlsx_bytes(sheets: dict[str, list[list[Any]]]) -> bytes:
    """构造内存 xlsx 字节（upload 测试用）。"""
    import io

    from openpyxl import Workbook

    wb = Workbook()
    wb.remove(wb.active)
    for name, matrix in sheets.items():
        ws = wb.create_sheet(title=name)
        for row in matrix:
            ws.append(row)
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


_XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _upload(client: TestClient, sheets: dict[str, list[list[Any]]], **data: str) -> Any:
    files = {"file": ("upload.xlsx", _xlsx_bytes(sheets), _XLSX_MIME)}
    return client.post("/api/v1/reviews/jobs/upload", files=files, data=data)


class TestUploadEndpoint:
    """S5: POST /reviews/jobs/upload（场景二/三受理, REQ-4）。"""

    def test_upload_template_a_creates_job(self, tmp_path: Path) -> None:
        """AC-4.1: 简单单号表上传创建 job 并解析单号。"""
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            response = _upload(
                client,
                {"Sheet1": [["缺陷单号"], [1101], [1102]]},
                batch_name="九月例行",
            )
        assert response.status_code == 202, response.text
        body = response.json()
        assert body["total"] == 2
        assert body["created"] is True
        assert body["detected_template"] == "A"

    def test_upload_edo_creates_job_with_incident_meta(self, tmp_path: Path) -> None:
        """AC-4.1: eDo 文件上传创建 job 且 incident_meta 透传存储（S6 注入消费）。"""
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            response = _upload(
                client,
                {
                    "defect-20260901": [
                        ["urId", "Issue No", "Title"],
                        [1201, "defect-1", "服务崩溃"],
                        [1202, "defect-2", "页面白屏"],
                    ]
                },
                conclusion_mode="force",
            )
            store = _starlette_app(client).state.job_store
            job = store.get_job(response.json()["job_id"])
        assert response.status_code == 202, response.text
        body = response.json()
        assert body["detected_template"] == "B"
        assert job is not None
        assert job.incident_meta == {
            1201: {"issue_no": "defect-1", "title": "服务崩溃"},
            1202: {"issue_no": "defect-2", "title": "页面白屏"},
        }

    def test_upload_executes_to_completion(self, tmp_path: Path) -> None:
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            response = _upload(client, {"Sheet1": [["缺陷单号"], [1301]]})
            _drain(client)
            status = client.get(f"/api/v1/reviews/jobs/{response.json()['job_id']}").json()
        assert status["status"] == "completed"

    def test_upload_non_xlsx_rejected_400(self, tmp_path: Path) -> None:
        """AC-4.2: 非 .xlsx 文件类型 → 400。"""
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            response = client.post(
                "/api/v1/reviews/jobs/upload",
                files={"file": ("old.xls", b"fake", "application/vnd.ms-excel")},
            )
        assert response.status_code == 400

    def test_upload_oversized_rejected_413(self, tmp_path: Path, monkeypatch: Any) -> None:
        """AC-4.2: 超大文件 → 413（上限注入化便于测试）。"""
        from src.api.routes import reviews as reviews_module

        monkeypatch.setattr(reviews_module, "_MAX_UPLOAD_BYTES", 64)
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            response = _upload(client, {"Sheet1": [["缺陷单号"], [1401]]})
        assert response.status_code == 413

    def test_upload_too_many_tasks_rejected_422(self, tmp_path: Path) -> None:
        """AC-4.2/§2.2: 有效单号 >1000 → 422（与 batch 上限一致）。"""
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            response = _upload(
                client,
                {"Sheet1": [["缺陷单号"]] + [[i] for i in range(1, 1003)]},
            )
        assert response.status_code == 422

    def test_upload_no_valid_ids_rejected_422(self, tmp_path: Path) -> None:
        """AC-3.3/4.2: 整文件无有效单号 → 422。"""
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            response = _upload(
                client,
                {"defect-1": [["urId", "Issue No"], ["x", "defect-9"]]},
            )
        assert response.status_code == 422

    def test_upload_unrecognized_format_rejected_422(self, tmp_path: Path) -> None:
        """AC-4.2: 无法识别格式 → 422。"""
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            response = _upload(client, {"Sheet1": [["名称", "价格"], ["x", 1]]})
        assert response.status_code == 422


class TestCancelFallback:
    """delphi R1-B1：runner 拒收（job 无活跃 supervisor）时路由兜底直接落终态。"""

    def test_cancel_rejected_by_runner_falls_back_to_cancelled(self, tmp_path: Path) -> None:
        """预插 job 不经受理（无 supervisor）→ cancel 端点 fallback skip + cancelled。"""
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory, enable_worker=True)
        with client:
            store = _starlette_app(client).state.job_store
            job, _ = store.create_or_get([1, 2, 3], "force", {}, "d", None, None)
            response = client.post(f"/api/v1/reviews/jobs/{job.job_id}/cancel")
            assert response.status_code == 202
            loaded = store.get_job(job.job_id)
            assert loaded is not None
            assert loaded.status == "cancelled"
            assert store.get_task_counts(job.job_id) == {"skipped": 3}


class TestUploadGuard:
    """delphi R1-C2：上传读取防御（Content-Length 预检 413 + 空文件 400）。"""

    def test_content_length_precheck_returns_413(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """预检按声明长度拒绝，超限请求体不进入内存。"""
        monkeypatch.setattr(reviews_routes, "_MAX_UPLOAD_BYTES", 10)
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            response = _upload(client, {"Sheet1": [["缺陷单号"], [1301]]})
        assert response.status_code == 413
        assert response.json()["detail"]["error"] == "FileTooLarge"

    def test_empty_upload_returns_400(self, tmp_path: Path) -> None:
        factory = _FakeFactory()
        client = _make_client(tmp_path, factory)
        with client:
            response = client.post(
                "/api/v1/reviews/jobs/upload",
                files={"file": ("empty.xlsx", b"", _XLSX_MIME)},
            )
        assert response.status_code == 400
        assert response.json()["detail"]["error"] == "EmptyFile"
