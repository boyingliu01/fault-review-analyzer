"""异步复盘任务路由（S3: /api/v1/reviews 端点族 + S4: reuse 受理命中）。

design.md §2.5/§4.7：
- POST   /reviews/jobs              受理（幂等：同键活动任务返回既有 job_id；
                                    conclusion_mode=reuse 时命中单直接置 completed）
- POST   /reviews/jobs/upload       Excel 文件受理（场景二/三：解析模板 A/B → job）
- GET    /reviews/jobs              分页列表
- GET    /reviews/jobs/{id}         状态 + 两层进度
- POST   /reviews/jobs/{id}/cancel  取消（未领取置 skipped，在途跑完）
- GET    /reviews/jobs/{id}/result  结果（仅终态）
- GET    /reviews/jobs/{id}/files/{name}  输出物下载（S8 提供文件）

job 基础设施未配置（create_app 未传 job_store_db_path）时返回 503。
"""

import asyncio
import json
import re
import tempfile
from pathlib import Path
from typing import Any

from fastapi import (
    APIRouter,
    File,
    Form,
    HTTPException,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse
from loguru import logger
from pydantic import ValidationError

from src.api import job_store
from src.api.file_parsers import (
    FileTooLargeError,
    UnrecognizedFormatError,
    parse_review_file,
)
from src.api.job_notifier import CallbackNotifier, validate_callback_url
from src.api.job_runner import JOB_OUTPUT_ROOT, JobRunner
from src.api.job_store import Job, JobStore, compute_options_digest
from src.api.server_models import (
    MAX_BATCH_TASK_IDS,
    CancelJobResponse,
    ErrorResponse,
    ReviewJobAcceptedResponse,
    ReviewJobCreateRequest,
    ReviewJobListResponse,
    ReviewJobOptions,
    ReviewJobResultResponse,
    ReviewJobStatusResponse,
    ReviewJobTaskResult,
)

router = APIRouter()

# job_id 生成口径为 uuid4().hex（32 位小写十六进制）——下载端点强校验，
# 防 Windows 反斜杠/盘符相对路径穿越（blind-review Critical #1）
_JOB_ID_RE = re.compile(r"^[0-9a-f]{32}$")

_NOT_CONFIGURED_DETAIL: dict[str, Any] = {
    "error": "JobInfraNotConfigured",
    "message": "Job infrastructure is not configured on this instance",
    "detail": {},
}

# S5 上传防御（design.md §2.2）：字节数超限 413；行/列超限与解析失败 422。
# _MAX_UPLOAD_BYTES 为模块级常量，测试可注入收紧阈值。
_MAX_UPLOAD_BYTES = 10 * 1024 * 1024
_MAX_UPLOAD_ROWS = 5000
_MAX_UPLOAD_COLS = 100
# delphi R1-C2：分块读取块大小（1MB）；列表页大小上限（防单页全表拉取）
_UPLOAD_CHUNK_SIZE = 1024 * 1024
_MAX_PAGE_SIZE = 100


def _get_infra(request: Request) -> tuple[JobStore, JobRunner | None, CallbackNotifier | None]:
    store: JobStore | None = getattr(request.app.state, "job_store", None)
    if store is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=_NOT_CONFIGURED_DETAIL
        )
    runner: JobRunner | None = getattr(request.app.state, "job_runner", None)
    notifier: CallbackNotifier | None = getattr(request.app.state, "job_notifier", None)
    return store, runner, notifier


def _normalize_task_ids(raw: list[str | int]) -> list[int]:
    """受理层 task_id 规范化：str → int，非数字 → 400（design.md §2.5）。"""
    normalized: list[int] = []
    for item in raw:
        if isinstance(item, bool):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error": "InvalidTaskId",
                    "message": "task id must be numeric, got a boolean",
                    "detail": {},
                },
            )
        text = str(item).strip()
        # isascii 防御 Unicode 数字（"²".isdigit() 为 True 但 int() 失败 → 500）
        if not (text.isascii() and text.isdigit()):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error": "InvalidTaskId",
                    "message": f"task id must be numeric, got: {text!r}",
                    "detail": {},
                },
            )
        normalized_value = int(text)
        # delphi R2 minor：SQLite INTEGER 上限 2^63-1，超界单号入库时
        # OverflowError → 500，受理层显式拦截为 400
        if normalized_value >= 2**63:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error": "InvalidTaskId",
                    "message": f"task id exceeds sqlite integer limit: {text!r}",
                    "detail": {},
                },
            )
        normalized.append(normalized_value)
    return normalized


def _status_payload(store: JobStore, job_id: str) -> dict[str, Any]:
    job = store.get_job(job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "error": "JobNotFound",
                "message": f"job {job_id} not found",
                "detail": {},
            },
        )
    return {
        "job_id": job.job_id,
        "status": job.status,
        "total": job.total,
        "done": job.done,
        "conclusion_mode": job.conclusion_mode,
        "batch_name": job.batch_name,
        "callback_state": job.callback_state,
        "task_counts": store.get_task_counts(job_id),
        "created_at": job.created_at,
        "updated_at": job.updated_at,
    }


def _reused_summary(conclusion: dict[str, Any]) -> dict[str, Any]:
    """reuse 命中单的 result_summary（回传统计不回传结论正文，防响应膨胀）。"""
    result_json = conclusion.get("result_json") or {}
    return {
        "labels_count": len(result_json.get("labels") or []),
        "root_causes_count": len(result_json.get("root_causes") or []),
        "has_deep_root_causes": bool(result_json.get("deep_root_causes")),
        "concluded_at": conclusion.get("concluded_at"),
        "conclusion_source": "reused",
        "conclusion_quality": "full",
    }


def _apply_reuse_hits(
    store: JobStore, job_id: str, task_ids: list[int], options_digest: str
) -> int:
    """M1: 结论命中（存在且 options_digest 一致）的单直接置 completed（source=reused）。

    不匹配视为未命中（宁重算不误用降配结论）。同步函数，由 to_thread 调度（design §4.7）。
    """
    reused = 0
    for task_id in task_ids:
        conclusion = store.get_conclusion(task_id)
        if conclusion is None or conclusion["options_digest"] != options_digest:
            continue
        store.update_job_task(
            job_id,
            task_id,
            status=job_store.TASK_COMPLETED,
            conclusion_source="reused",
            result_summary=_reused_summary(conclusion),
        )
        reused += 1
    return reused


async def _validate_callback_or_400(callback_url: str, whitelist: frozenset[str]) -> None:
    """回调 URL 校验，非法转 400（create/upload 共用）。DNS 解析放线程池防卡循环。

    delphi R1-C3：受理校验与 notifier 共用同一白名单来源（app.state），
    内网白名单配置下回调可达——否则内网 URL 受理即被拒，场景①不可用。
    """
    try:
        await asyncio.to_thread(validate_callback_url, callback_url, whitelist)
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "InvalidCallbackUrl",
                "message": str(error),
                "detail": {},
            },
        ) from error


async def _accept_job(
    store: JobStore,
    runner: JobRunner | None,
    *,
    task_ids: list[int],
    conclusion_mode: str,
    options: dict[str, Any],
    callback_url: str | None,
    batch_name: str | None,
    incident_meta: dict[int, dict[str, Any]] | None = None,
    detected_template: str | None = None,
) -> tuple[Job, bool]:
    """受理共用流程（create/upload 共用）：幂等受理 + reuse 命中 + 入队。"""
    options_digest = compute_options_digest(options)
    job, created = store.create_or_get(
        task_ids=task_ids,
        conclusion_mode=conclusion_mode,
        options=options,
        options_digest=options_digest,
        callback_url=callback_url,
        batch_name=batch_name,
        incident_meta=incident_meta,
        detected_template=detected_template,
    )
    if created:
        if conclusion_mode == "reuse":
            reused = await asyncio.to_thread(
                _apply_reuse_hits, store, job.job_id, task_ids, options_digest
            )
            logger.bind(job_id=job.job_id, reused=reused).info("Reuse pass applied")
        if runner is not None:
            await runner.submit(job.job_id)
    logger.bind(job_id=job.job_id, created=created).info("Review job accepted")
    return job, created


@router.post(
    "/reviews/jobs",
    response_model=ReviewJobAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses={400: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
    tags=["Reviews"],
)
async def create_review_job(payload: ReviewJobCreateRequest, request: Request) -> Any:
    """受理异步复盘任务（场景一异步模式 / 批量受理入口）。"""
    store, runner, _ = _get_infra(request)
    task_ids = _normalize_task_ids(payload.task_ids)

    if payload.callback_url is not None:
        whitelist: frozenset[str] = getattr(
            request.app.state, "callback_url_whitelist", frozenset()
        )
        await _validate_callback_or_400(payload.callback_url, whitelist)

    job, created = await _accept_job(
        store,
        runner,
        task_ids=task_ids,
        conclusion_mode=payload.conclusion_mode,
        options=payload.options.model_dump(),
        callback_url=payload.callback_url,
        batch_name=payload.batch_name,
    )
    return {
        "job_id": job.job_id,
        "status": job.status,
        "total": job.total,
        "created": created,
    }


@router.post(
    "/reviews/jobs/upload",
    response_model=ReviewJobAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        400: {"model": ErrorResponse},
        413: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
    tags=["Reviews"],
)
async def upload_review_file(
    request: Request,
    file: UploadFile = File(...),
    conclusion_mode: str = Form(default="force"),
    options: str | None = Form(default=None),
    callback_url: str | None = Form(default=None),
    batch_name: str | None = Form(default=None),
    column_mapping: str | None = Form(default=None),
) -> Any:
    """上传 Excel 复盘文件受理批量任务（场景二/三, design.md §2.2）。

    仅接受 .xlsx；字节数超限 413；行/列超限、无法识别、无有效单号转 422。
    模板 B 的 incident_meta 随 job 透传存储（S6 注入分析链路）。
    """
    store, runner, _ = _get_infra(request)
    filename = file.filename or ""
    if not filename.lower().endswith(".xlsx"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "UnsupportedFileType",
                "message": "only .xlsx files are accepted",
                "detail": {"filename": filename},
            },
        )
    if conclusion_mode not in ("force", "reuse"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "InvalidConclusionMode",
                "message": "conclusion_mode must be 'force' or 'reuse'",
                "detail": {},
            },
        )
    if callback_url is not None:
        whitelist: frozenset[str] = getattr(
            request.app.state, "callback_url_whitelist", frozenset()
        )
        await _validate_callback_or_400(callback_url, whitelist)

    mapping: dict[str, str] | None = None
    if column_mapping:
        try:
            loaded_mapping = json.loads(column_mapping)
        except json.JSONDecodeError as error:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error": "InvalidColumnMapping",
                    "message": "column_mapping must be a JSON object",
                    "detail": {},
                },
            ) from error
        if not isinstance(loaded_mapping, dict):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error": "InvalidColumnMapping",
                    "message": "column_mapping must be a JSON object",
                    "detail": {},
                },
            )
        mapping = loaded_mapping

    # delphi R1-C2：先按 Content-Length 预检（超限请求拒绝在读取之前），
    # 再分块读取边收边计数——原实现先 await file.read() 整读进内存后才校验，
    # 超限请求可耗尽内存（DoS）。multipart 开销使声明值略大于文件本身，
    # 预检按声明值保守拒绝，精确计数以分块累计为准。
    declared_size = request.headers.get("content-length")
    if (
        declared_size is not None
        and declared_size.isdigit()
        and int(declared_size) > _MAX_UPLOAD_BYTES
    ):
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail={
                "error": "FileTooLarge",
                "message": f"upload exceeds {_MAX_UPLOAD_BYTES} bytes",
                "detail": {"declared_bytes": int(declared_size)},
            },
        )

    chunks: list[bytes] = []
    received = 0
    while True:
        chunk = await file.read(_UPLOAD_CHUNK_SIZE)
        if not chunk:
            break
        received += len(chunk)
        if received > _MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail={
                    "error": "FileTooLarge",
                    "message": f"upload exceeds {_MAX_UPLOAD_BYTES} bytes",
                    "detail": {},
                },
            )
        chunks.append(chunk)
    data = b"".join(chunks)
    if not data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "EmptyFile",
                "message": "uploaded file is empty",
                "detail": {},
            },
        )

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir) / "upload.xlsx"
        tmp_path.write_bytes(data)
        try:
            parsed = await asyncio.to_thread(
                parse_review_file,
                tmp_path,
                max_rows=_MAX_UPLOAD_ROWS,
                max_cols=_MAX_UPLOAD_COLS,
                column_mapping=mapping,
            )
        except FileTooLargeError as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={
                    "error": "FileTooLarge",
                    "message": str(error),
                    "detail": {},
                },
            ) from error
        except UnrecognizedFormatError as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={
                    "error": "UnrecognizedFormat",
                    "message": str(error),
                    "detail": {},
                },
            ) from error

    if not parsed.task_ids:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "error": "NoValidTaskIds",
                "message": "no valid task IDs found in the uploaded file",
                "detail": {"skipped_rows": [row.row for row in parsed.skipped_rows]},
            },
        )
    if len(parsed.task_ids) > MAX_BATCH_TASK_IDS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "error": "TooManyTaskIds",
                "message": f"at most {MAX_BATCH_TASK_IDS} task IDs per upload",
                "detail": {"found": len(parsed.task_ids)},
            },
        )

    try:
        options_model = (
            ReviewJobOptions.model_validate_json(options) if options else ReviewJobOptions()
        )
    except ValidationError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "InvalidOptions",
                "message": "options must be a valid ReviewJobOptions JSON",
                "detail": {},
            },
        ) from error

    job, created = await _accept_job(
        store,
        runner,
        task_ids=parsed.task_ids,
        conclusion_mode=conclusion_mode,
        options=options_model.model_dump(),
        callback_url=callback_url,
        batch_name=batch_name,
        incident_meta=parsed.incident_meta,
        detected_template=parsed.template,
    )
    return {
        "job_id": job.job_id,
        "status": job.status,
        "total": job.total,
        "created": created,
        "detected_template": parsed.template,
        "skipped_rows_count": len(parsed.skipped_rows),
    }


@router.get(
    "/reviews/jobs",
    response_model=ReviewJobListResponse,
    responses={503: {"model": ErrorResponse}},
    tags=["Reviews"],
)
async def list_review_jobs(
    request: Request,
    status_filter: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> Any:
    """分页查询任务列表。"""
    store, _, _ = _get_infra(request)
    # delphi R1-C（13 项小修）：分页参数归一，page_size 上限防单页全表拉取
    page = max(page, 1)
    page_size = min(max(page_size, 1), _MAX_PAGE_SIZE)
    jobs, total = store.list_jobs(status=status_filter, page=page, page_size=page_size)
    return {
        "jobs": [
            {
                "job_id": job.job_id,
                "status": job.status,
                "total": job.total,
                "done": job.done,
                "conclusion_mode": job.conclusion_mode,
                "batch_name": job.batch_name,
                "callback_state": job.callback_state,
                "task_counts": {},
                "created_at": job.created_at,
                "updated_at": job.updated_at,
            }
            for job in jobs
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.get(
    "/reviews/jobs/{job_id}",
    response_model=ReviewJobStatusResponse,
    responses={404: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
    tags=["Reviews"],
)
async def get_review_job(job_id: str, request: Request) -> Any:
    """查询任务状态与两层进度。"""
    store, _, _ = _get_infra(request)
    return _status_payload(store, job_id)


@router.post(
    "/reviews/jobs/{job_id}/cancel",
    response_model=CancelJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses={404: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
    tags=["Reviews"],
)
async def cancel_review_job(job_id: str, request: Request) -> Any:
    """取消任务：未领取单置 skipped；在途单跑完按正常结果处理。"""
    store, runner, _ = _get_infra(request)
    if store.get_job(job_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "error": "JobNotFound",
                "message": f"job {job_id} not found",
                "detail": {},
            },
        )
    if runner is not None:
        accepted = await runner.cancel(job_id)
        if not accepted:
            # delphi R1-B1：runner 拒收（无活跃 supervisor——导出失败自愈残留
            # running / 另一实例执行中 / 已终态）时无人消费取消标志，直接落终态
            # 保证取消语义可达 cancelled（M7 同型兜底）；已终态时 skip 为 0 行
            # 且 update 带守卫，均为安全 no-op
            store.skip_unstarted_tasks(job_id)
            store.update_job_status(job_id, job_store.JOB_CANCELLED, allow_terminal_override=False)
    else:
        # 本实例未持有执行权（未抢到租约/enable=False）：无 supervisor 兜底 finalize，
        # skip 后直接落终态，保证取消语义可达 cancelled（blind-review M7）
        store.skip_unstarted_tasks(job_id)
        store.update_job_status(job_id, job_store.JOB_CANCELLED, allow_terminal_override=False)
    return {"job_id": job_id, "status": "cancelling"}


@router.get(
    "/reviews/jobs/{job_id}/result",
    response_model=ReviewJobResultResponse,
    responses={
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
    tags=["Reviews"],
)
async def get_review_job_result(job_id: str, request: Request) -> Any:
    """获取任务结果（仅终态可获取）。"""
    store, _, _ = _get_infra(request)
    job = store.get_job(job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "error": "JobNotFound",
                "message": f"job {job_id} not found",
                "detail": {},
            },
        )
    if job.status not in job_store.JOB_TERMINAL_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "error": "JobNotFinished",
                "message": f"job {job_id} is still {job.status}",
                "detail": {"status": job.status, "done": job.done, "total": job.total},
            },
        )
    tasks = [
        ReviewJobTaskResult(
            task_id=task.task_id,
            status=task.status,
            error=task.error,
            conclusion_source=task.conclusion_source,
            result_summary=task.result_summary or {},
        )
        for task in store.get_job_tasks(job_id)
    ]
    return {
        "job_id": job.job_id,
        "status": job.status,
        "batch_name": job.batch_name,
        "tasks": [task.model_dump() for task in tasks],
    }


@router.get(
    "/reviews/jobs/{job_id}/files/{name}",
    responses={
        404: {"model": ErrorResponse},
        400: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
    tags=["Reviews"],
)
async def download_job_file(job_id: str, name: str, request: Request) -> Response:
    """下载任务输出物（summary.json / batch_report.html / batch_summary.xlsx）。"""
    _get_infra(request)
    if not _JOB_ID_RE.fullmatch(job_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "InvalidJobId",
                "message": "malformed job id",
                "detail": {},
            },
        )
    if "/" in name or "\\" in name or ".." in name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "InvalidFileName",
                "message": "file name must not contain path separators",
                "detail": {},
            },
        )
    # 输出根目录与导出侧同源（app.state 注入），避免自定义 job_output_root 时 404
    output_root = getattr(request.app.state, "job_output_root", None)
    base = ((Path(output_root) if output_root else JOB_OUTPUT_ROOT) / job_id).resolve()
    target = (base / name).resolve()
    if base not in target.parents and target != base:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "InvalidFilePath",
                "message": "resolved path escapes job output directory",
                "detail": {},
            },
        )
    if not target.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "error": "FileNotFound",
                "message": f"file {name} not found for job {job_id}",
                "detail": {},
            },
        )
    return FileResponse(target, filename=name)
