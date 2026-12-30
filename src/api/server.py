"""FastAPI 服务 - 故障复盘分析 API 服务器"""

import inspect
import os
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Final

import httpx
from fastapi import FastAPI, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from loguru import logger

from src.api import job_store
from src.api.job_notifier import CallbackNotifier
from src.api.job_runner import JOB_OUTPUT_ROOT, FinalizeCallback, JobRunner, PipelineLike
from src.api.job_store import Job, JobStore
from src.api.middleware import RateLimiter, TokenValidator, setup_middleware
from src.api.routes import analyze, clusters, feedback, health, reports, reviews
from src.api.worker_lease import WorkerLease
from src.utils.report_url import review_report_url

_DEFAULT_CORS_METHODS: Final = ("GET", "POST", "OPTIONS")
_DEFAULT_CORS_HEADERS: Final = ("Content-Type", "X-API-Token")
_API_DOCS_PATHS: Final = frozenset(("/docs", "/redoc", "/openapi.json"))
_DEFAULT_JOBS_DB_PATH: Final = Path("./data/jobs.db")
_RECOVERY_PAGE_SIZE: Final = 10000


def _callback_payload(
    job_id: str, job_status: str, total: int, done: int, report_url: str = ""
) -> dict[str, Any]:
    """回调统一 payload（design §4.4：仅汇总，不携带任务明细）。"""
    payload: dict[str, Any] = {
        "job_id": job_id,
        "status": job_status,
        "total": total,
        "done": done,
        "result_url": f"/api/v1/reviews/jobs/{job_id}/result",
    }
    if report_url:
        payload["report_url"] = report_url
    return payload


def _report_url_for_job(store: JobStore, job: Job) -> str:
    """单任务 job 附带详细复盘报告 URL；多任务不附带（避免误指）。"""
    if job.total != 1:
        return ""
    tasks = store.get_job_tasks(job.job_id)
    if len(tasks) != 1:
        return ""
    return review_report_url(tasks[0].task_id)


def _make_callback_dispatcher(store: JobStore, notifier: CallbackNotifier) -> FinalizeCallback:
    """终态回调派发（S8 接线）：finalize 后 fire-and-forget 派发汇总回调（design §4.4）。"""

    def dispatch(job_id: str) -> None:
        job = store.get_job(job_id)
        if job is None or job.callback_url is None:
            return
        notifier.dispatch(
            job_id,
            _callback_payload(
                job_id,
                job.status,
                job.total,
                job.done,
                report_url=_report_url_for_job(store, job),
            ),
        )

    return dispatch


async def _paginate_job_ids(store: JobStore, status: str) -> list[Job]:
    """把某一状态的 job 全部分页收集齐再返回。

    delphi R1-C：先收集全部再执行——pending submit 会把 job 置 running，
    边扫边提交会改变列表导致漏页。
    """
    collected: list[Job] = []
    page = 1
    while True:
        jobs, total = store.list_jobs(status=status, page=page, page_size=_RECOVERY_PAGE_SIZE)
        collected.extend(jobs)
        if not jobs or page * _RECOVERY_PAGE_SIZE >= total:
            break
        page += 1
    return collected


def _callback_undelivered(job: Job) -> bool:
    """回调未送达且需要重发：有 callback_url 且状态不是 delivered/give_up。"""
    if job.callback_url is None:
        return False
    return job.callback_state not in (
        job_store.CALLBACK_DELIVERED,
        job_store.CALLBACK_GIVE_UP,
    )


async def _resume_running_jobs(store: JobStore, runner: JobRunner) -> None:
    """M8.2 断点续跑：重置未完成任务后重新提交（完成单保留）。"""
    for job in await _paginate_job_ids(store, job_store.JOB_RUNNING):
        store.reset_unfinished_tasks(job.job_id)
        await runner.submit(job.job_id)


async def _resubmit_pending_jobs(store: JobStore, runner: JobRunner) -> None:
    """M8.1 pending 重入队。"""
    for job in await _paginate_job_ids(store, job_store.JOB_PENDING):
        await runner.submit(job.job_id)


async def _redispatch_undelivered_callbacks(store: JobStore, notifier: CallbackNotifier) -> None:
    """M8.4 终态回调未送达则重发（fire-and-forget，启动路径不阻塞等待网络重试）。"""
    for status_name in sorted(job_store.JOB_TERMINAL_STATUSES):
        for job in await _paginate_job_ids(store, status_name):
            if not _callback_undelivered(job):
                continue
            notifier.dispatch(
                job.job_id,
                _callback_payload(
                    job.job_id,
                    job.status,
                    job.total,
                    job.done,
                    report_url=_report_url_for_job(store, job),
                ),
            )


async def _recover_jobs(
    store: JobStore, runner: JobRunner, notifier: CallbackNotifier | None
) -> None:
    """lifespan 启动恢复（design §4.3 M8）：仅租约持有者调用，无删除副作用。

    M8.2 running 断点续跑（完成单保留）/ M8.1 pending 重入队 /
    M8.3 全终态补 finalize 导出（submit 对空 pending 集自动 finalize）/
    M8.4 终态回调未送达（callback_state != delivered/give_up）则重发。

    顺序固定先 RUNNING 后 PENDING：pending submit 会把 job 置 running，
    若先扫 pending 会被 running 扫描重复入队（每单跑两遍）。
    """
    await _resume_running_jobs(store, runner)
    await _resubmit_pending_jobs(store, runner)
    if notifier is None:
        return
    await _redispatch_undelivered_callbacks(store, notifier)


def _default_review_pipeline_factory(options: dict[str, Any] | None = None) -> PipelineLike:
    """生产用 pipeline 工厂：每 job 独立实例（design.md §4.1 M5），完整复盘默认配置。

    delphi R1-A1：受理 options 的 8 开关映射到 PipelineConfig 同名字段
    （design §2.4"调用方可显式降配"契约）；未知键忽略，未提供键取完整复盘默认。

    #27 端点分级：本工厂是 **job worker 的执行体**——它真的会拉内部平台并跑 LLM，
    所以取配置时走 `get_cloud_config_manager()`（fail-closed）。配置不完整时抛
    `HTTPException(503)`；`JobRunner` 逐 job 捕获异常并落成 job 的失败原因，
    因此不会拖垮 worker 循环。
    """
    from dataclasses import fields

    from src.analyzer.pipeline import AnalysisPipeline, PipelineConfig
    from src.api.dependencies import get_cloud_config_manager

    config_kwargs: dict[str, Any] = {}
    if options:
        known_fields = {field.name for field in fields(PipelineConfig)}
        config_kwargs = {key: value for key, value in options.items() if key in known_fields}
    pipeline_config = PipelineConfig(
        use_cache=True,
        use_llm=True,
        generate_labels=True,
        analyze_root_cause=True,
        analyze_root_cause_deep=True,
        check_rules=True,
        generate_report=True,
        **config_kwargs,
    )
    return AnalysisPipeline(get_cloud_config_manager(), pipeline_config)


def parse_environment_list(name: str, default: tuple[str, ...] = ()) -> tuple[str, ...]:
    """Parse a comma-separated environment variable into non-empty values."""
    value = os.getenv(name)
    if value is None:
        return default
    return tuple(item for raw_item in value.split(",") if (item := raw_item.strip()))


def parse_environment_bool(name: str, default: bool = False) -> bool:
    """Parse an environment variable that accepts only true or false."""
    value = os.getenv(name)
    if value is None:
        return default
    if value == "true":
        return True
    if value == "false":
        return False
    raise ValueError(f"{name} must be 'true' or 'false'")


def _validate_config_or_refuse_startup() -> None:
    """#27：部署声明的 fail-closed 校验（`create_app(validate_config=True)`）。

    只影响确实声明"本进程需要内部平台凭据"的部署；默认 False 时这一整段跳过，
    需要云凭据的端点各自在请求期返回 503（见 dependencies.get_cloud_config_manager）。
    在启动期就把问题拦下来的价值：配置错的服务**起不来**，而不是起来了、
    每个 /analyze 请求都失败——后者在容器编排里看起来是"健康但全错"。
    """
    from src.config.manager import ConfigManager, ConfigValidationError

    try:
        ConfigManager().load()
    except ConfigValidationError as error:
        from src.api.dependencies import _required_env_from_errors

        missing = _required_env_from_errors(error.errors)
        detail = "；".join(error.errors) or str(error)
        raise RuntimeError(
            "拒绝启动：本进程声明需要内部平台凭据（validate_config=True），"
            f"但配置校验未通过。缺失的环境变量: {missing or '(见下列清单)'}。"
            f"待修清单: {detail}"
        ) from error


def _acquire_worker_lease(
    app: FastAPI, store: JobStore, runner: JobRunner
) -> tuple[WorkerLease, bool]:
    """S8：抢 job worker 文件锁租约，返回 `(lease, worker_enabled)`。

    未抢到租约时另一进程持有执行权，本进程禁用执行器（任务停留 pending）。
    """
    lock_path = getattr(app.state, "job_worker_lock_path", None)
    if lock_path is None:
        lock_path = store.db_path.parent / "jobs-worker.lock"
    lease = WorkerLease(Path(lock_path))
    enabled = lease.acquire()
    if not enabled:
        app.state.job_runner = None
    return lease, enabled


async def _shutdown_once(label: str, fn: Callable[[], Any]) -> None:
    """执行一项清理，失败只记日志不抛出（逐项隔离失败，delphi R1-B5）。"""
    try:
        result = fn()
        if inspect.isawaitable(result):
            await result
    except Exception as error:
        logger.bind(exception_type=type(error).__name__).error(f"{label} failed")


async def _shutdown_resources(app: FastAPI, lease: WorkerLease | None) -> None:
    """关闭事件：逐项清理，任一失败不阻断后续。

    shutdown 超时后未完成单保持 pending/running，由下次启动恢复接管（M8）。
    """
    runner = getattr(app.state, "job_runner", None)
    notifier = getattr(app.state, "job_notifier", None)
    store = getattr(app.state, "job_store", None)
    if runner is not None:
        await _shutdown_once("JobRunner shutdown", runner.shutdown)
    if notifier is not None:
        await _shutdown_once("Callback notifier close", notifier.aclose)
    if store is not None:
        await _shutdown_once("Job store close", store.close)
    if lease is not None:
        await _shutdown_once("Worker lease release", lease.release)


async def _start_job_worker(app: FastAPI) -> WorkerLease | None:
    """S8 启动：抢锁 → enable 判定 → 恢复（design §4.3/§10）。返回租约供关闭时释放。"""
    store: JobStore | None = getattr(app.state, "job_store", None)
    runner: JobRunner | None = getattr(app.state, "job_runner", None)
    if store is None or runner is None:
        app.state.job_worker_enabled = False
        app.state.job_worker_lease = "disabled"
        return None

    lease, worker_enabled = _acquire_worker_lease(app, store, runner)
    app.state.job_worker_enabled = worker_enabled
    app.state.job_worker_lease = lease.state
    if not worker_enabled:
        return lease
    try:
        await _recover_jobs(store, runner, getattr(app.state, "job_notifier", None))
    except Exception as error:
        logger.bind(exception_type=type(error).__name__).error("Job recovery failed")
    return lease


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """
    FastAPI 生命周期管理

    Args:
        app: FastAPI 应用实例
    """
    # 启动事件
    logger.info("Starting Fault Review Analyzer API Server...")

    if getattr(app.state, "validate_config_on_startup", False):
        _validate_config_or_refuse_startup()

    lease = await _start_job_worker(app)

    yield

    # 关闭事件
    logger.info("Shutting down Fault Review Analyzer API Server...")
    await _shutdown_resources(app, lease)


def _setup_job_infrastructure(
    app: FastAPI,
    job_store_db_path: Path | str,
    job_output_root: Path | str | None,
    enable_job_worker: bool,
    job_pipeline_factory: Callable[[dict[str, Any]], PipelineLike] | None,
    job_max_concurrency: int,
) -> None:
    """job 基础设施：store / notifier / 输出根目录 /（可选）worker。

    显式传 db_path 才初始化（测试默认不触真实 data/jobs.db）。
    """
    job_store_instance = JobStore(db_path=Path(job_store_db_path))
    app.state.job_store = job_store_instance
    notifier = CallbackNotifier(
        store=job_store_instance,
        # 企业网络中避免系统代理干扰内网回调目标（同 client.py:70/97 惯例）；
        # 实测依据：NO_PROXY 含畸形 token `[::1]` 时 httpx.get_environment_proxies()
        # 产出畸形键 `all://*[::1]`，构造期即抛 InvalidURL: Invalid port: ':1]'，
        # 使 create_app() 整体不可用（2026-10-01 实测 httpx 0.28.1）。
        client=httpx.AsyncClient(trust_env=False),
        # 与受理校验同源（delphi R1-C3）：app.state.callback_url_whitelist
        whitelist=app.state.callback_url_whitelist,
    )
    app.state.job_notifier = notifier
    # 输出根目录与下载端点同源（reviews.py 读 app.state.job_output_root）
    resolved_output_root = Path(job_output_root) if job_output_root is not None else JOB_OUTPUT_ROOT
    app.state.job_output_root = resolved_output_root
    if not enable_job_worker:
        return
    app.state.job_runner = JobRunner(
        store=job_store_instance,
        pipeline_factory=job_pipeline_factory or _default_review_pipeline_factory,
        job_max_concurrency=job_max_concurrency,
        on_finalize=_make_callback_dispatcher(job_store_instance, notifier),
        output_root=resolved_output_root,
    )


def _initial_state(
    app: FastAPI,
    *,
    job_worker_lock_path: Path | str | None,
    validate_config: bool,
    callback_url_whitelist: Sequence[str] | None,
) -> None:
    """把部署声明透传到 `app.state`（lifespan 与各端点都从 state 读）。

    存成 state 而不是闭包捕获，便于测试直接断言该声明的取值。
    """
    # S8: 锁路径透传给 lifespan（None → 与 jobs.db 同目录，design §10）
    app.state.job_worker_lock_path = (
        Path(job_worker_lock_path) if job_worker_lock_path is not None else None
    )
    # #27：把"本进程要不要云凭据"的部署声明透传给 lifespan（那里做启动期校验）
    app.state.validate_config_on_startup = validate_config
    # 回调白名单（delphi R1-C3）：受理校验与 notifier 共用同一白名单来源
    app.state.callback_url_whitelist = (
        frozenset(callback_url_whitelist) if callback_url_whitelist else frozenset()
    )


def _add_cors_middleware(
    app: FastAPI,
    allowed_origins: Sequence[str] | None,
    allowed_methods: Sequence[str] | None,
    allowed_headers: Sequence[str] | None,
) -> None:
    """注册 CORS 中间件（allow_credentials 只在来源显式且不含 * 时开启）。"""
    cors_origins = tuple(allowed_origins) if allowed_origins is not None else ()
    cors_methods = tuple(allowed_methods) if allowed_methods is not None else _DEFAULT_CORS_METHODS
    cors_headers = tuple(allowed_headers) if allowed_headers is not None else _DEFAULT_CORS_HEADERS
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=bool(cors_origins) and "*" not in cors_origins,
        allow_methods=cors_methods,
        allow_headers=cors_headers,
    )


def _hide_disabled_docs(app: FastAPI) -> None:
    """api_docs_enabled=False 时把文档路径统一回 404（不暴露"有但被关"的差异）。"""

    @app.middleware("http")
    async def hide_disabled_docs(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        if request.url.path in _API_DOCS_PATHS:
            return JSONResponse(
                status_code=status.HTTP_404_NOT_FOUND,
                content={"detail": "Not Found"},
            )
        return await call_next(request)


_OPENAPI_TAGS: list[dict[str, str]] = [
    {"name": "Health", "description": "健康检查接口"},
    {"name": "Analysis", "description": "任务分析接口"},
    {"name": "Clusters", "description": "聚类管理接口"},
    {"name": "Reports", "description": "报告获取接口"},
    {"name": "Feedback", "description": "反馈管理接口"},
    {"name": "Reviews", "description": "异步复盘任务接口（受理/进度/取消/结果/输出物）"},
]


def _build_app(api_docs_enabled: bool) -> FastAPI:
    """构造 FastAPI 实例；文档三个路径要么全开要么全关。"""
    return FastAPI(
        title="Fault Review Analyzer API",
        description="AI驱动的故障复盘分析工具 API 服务",
        version="0.1.0",
        docs_url="/docs" if api_docs_enabled else None,
        redoc_url="/redoc" if api_docs_enabled else None,
        openapi_url="/openapi.json" if api_docs_enabled else None,
        openapi_tags=_OPENAPI_TAGS,
        lifespan=lifespan,
    )


def create_app(
    valid_tokens: set[str] | None = None,
    rate_limit_requests: int = 60,
    allow_unauthenticated: bool = False,
    allowed_origins: Sequence[str] | None = None,
    allowed_methods: Sequence[str] | None = None,
    allowed_headers: Sequence[str] | None = None,
    api_docs_enabled: bool = False,
    job_store_db_path: Path | str | None = None,
    enable_job_worker: bool = False,
    job_pipeline_factory: Callable[[dict[str, Any]], PipelineLike] | None = None,
    job_max_concurrency: int = 10,
    callback_url_whitelist: Sequence[str] | None = None,
    job_worker_lock_path: Path | str | None = None,
    job_output_root: Path | str | None = None,
    validate_config: bool = False,
) -> FastAPI:
    """
    创建 FastAPI 应用

    Args:
        valid_tokens: 有效的 API Token 集合
        rate_limit_requests: 每分钟请求限制数
        allow_unauthenticated: 是否显式允许无认证访问
        allowed_origins: 允许跨域访问的显式来源
        allowed_methods: 允许跨域访问的 HTTP 方法
        allowed_headers: 允许跨域访问的请求头
        api_docs_enabled: 是否启用 API 文档端点
        job_store_db_path: 异步任务库路径；None = 不初始化 job 基础设施（reviews 端点 503）。
            测试必须注入 tmp_path，严禁默认连接真实 data/jobs.db
        enable_job_worker: 本进程是否执行任务（S8 文件锁租约生效后由租约持有者开启）
        job_pipeline_factory: pipeline 工厂（测试注入 fake）
        job_max_concurrency: 全局并发上限（Semaphore）
        callback_url_whitelist: 回调 URL 白名单（host 或 host:port）
        job_worker_lock_path: 文件锁租约路径（S8）；None = 与 jobs.db 同目录的
            jobs-worker.lock（生产 = data/jobs-worker.lock，design §10）
        job_output_root: 终态导出根目录（S8）；None = output/jobs（design §6）
        validate_config: **部署声明**——本进程是否需要内部平台凭据（#27）。True 时在
            启动阶段（lifespan）fail-closed 校验 `api` 段，不合格直接拒绝启动并列出
            待修清单；False（默认）不在启动期校验，需要云凭据的端点各自在请求期
            fail-closed（503 + 缺失的环境变量名）。

            默认 False 是刻意的：`create_app()` 同时是 30+ 个 API 测试的直接入口
            （`with TestClient(app)` 会跑 lifespan），默认 True 会要求测试环境伪装
            整套内部平台凭据。`main()` 生产入口传 True，让"要不要云凭据"成为显式
            声明而非隐式默认。只读部署（例如只提供 /clusters、/reports 的服务）
            保持 False 即可正常启动。

    Returns:
        FastAPI: 配置好的 FastAPI 应用实例
    """
    app = _build_app(api_docs_enabled)

    # 认证和速率限制中间件
    token_validator = TokenValidator(valid_tokens, allow_unauthenticated)
    rate_limiter = RateLimiter(requests_per_minute=rate_limit_requests)
    setup_middleware(app, token_validator, rate_limiter, allow_unauthenticated)

    if not api_docs_enabled:
        _hide_disabled_docs(app)

    _initial_state(
        app,
        job_worker_lock_path=job_worker_lock_path,
        validate_config=validate_config,
        callback_url_whitelist=callback_url_whitelist,
    )

    # job 基础设施：显式传 db_path 才初始化（测试默认不触真实 data/jobs.db）
    if job_store_db_path is not None:
        _setup_job_infrastructure(
            app,
            job_store_db_path,
            job_output_root,
            enable_job_worker,
            job_pipeline_factory,
            job_max_concurrency,
        )

    # CORS 中间件
    _add_cors_middleware(app, allowed_origins, allowed_methods, allowed_headers)

    # 注册路由 - 同时提供 /api/v1 版本化路径与根路径（向后兼容）
    _api_v1_prefix = "/api/v1"

    # 健康检查（含 /ready）
    app.include_router(health.router, prefix="")
    app.include_router(health.router, prefix=_api_v1_prefix)

    # 分析
    app.include_router(analyze.router, prefix="")
    app.include_router(analyze.router, prefix=_api_v1_prefix)

    # 聚类
    app.include_router(clusters.router, prefix="")
    app.include_router(clusters.router, prefix=_api_v1_prefix)

    # 报告
    app.include_router(reports.router, prefix="")
    app.include_router(reports.router, prefix=_api_v1_prefix)

    # 反馈
    app.include_router(feedback.router, prefix="")
    app.include_router(feedback.router, prefix=_api_v1_prefix)

    # 异步复盘任务（reviews）
    app.include_router(reviews.router, prefix="")
    app.include_router(reviews.router, prefix=_api_v1_prefix)

    @app.get("/", tags=["Root"])
    async def root() -> dict[str, str]:
        """根路径"""
        response = {
            "message": "Welcome to Fault Review Analyzer API",
            "health": "/health",
        }
        if api_docs_enabled:
            response["docs"] = "/docs"
        return response

    return app


def main() -> None:
    """
    启动服务器的主函数

    使用方式:
        python -m src.api.server
    """
    import uvicorn

    from src.config.manager import ConfigManager
    from src.utils.console import configure_utf8_stdio
    from src.utils.logger import setup_logging

    # 启动横幅与访问日志都可能带中文/emoji；中文 Windows 的 cp936 会让 print 直接崩。
    configure_utf8_stdio()

    # M5-3：先把 .env 注入进程环境，再读下面这组 API_* 开关。
    # 它们不在 AppConfig 里（是服务自身的绑定/认证/限流参数），而写这条注释时本入口根本不构造
    # ConfigManager —— dotenv 只在 ConfigManager 覆盖环境变量时触发，结果 `python -m src.api.server`
    # 会静默忽略 .env.example 里文档化的整组配置。（#12 之后本入口会为 logging 段构造一次，但 API_*
    # 这组仍按 env 直读，所以这次显式引导不能省。）
    ConfigManager.load_env_for_entrypoint()

    # #12：日志形态/级别/文件取自配置的 logging 段（仓库根 config.yaml + LOG_* env 覆盖）。
    # 原先这里是 `os.getenv("LOG_LEVEL")` 旁路且从不传 json_format —— 于是 config.yaml 的
    # logging 段永不被读、AC 要的"生产 JSON"从未生效。
    # 用 `load_logging_config()` 而不是 `load().logging`：后者会构造整棵 AppConfig，
    # 一个与日志无关的脏值（`LLM_TEMPERATURE=abc`）就会让这个入口起不来——服务面的配置校验
    # 口径属 #27，不由日志装配顺手决定（`tests/config/test_default_config_sources.py` 锁着这条）。
    logging_cfg = ConfigManager().load_logging_config()
    setup_logging(
        level=logging_cfg.level,
        log_format=logging_cfg.format,
        log_file=logging_cfg.file,
    )

    # 从环境变量获取配置
    host = os.getenv("API_HOST", "0.0.0.0")
    port = int(os.getenv("API_PORT", "8000"))
    valid_tokens_env = os.getenv("API_VALID_TOKENS", "")
    rate_limit = int(os.getenv("API_RATE_LIMIT", "60"))
    allow_unauthenticated = parse_environment_bool("API_ALLOW_UNAUTHENTICATED")
    api_docs_enabled = parse_environment_bool("API_DOCS_ENABLED")
    allowed_origins = parse_environment_list("API_CORS_ORIGINS")
    allowed_methods = parse_environment_list("API_CORS_METHODS", _DEFAULT_CORS_METHODS)
    allowed_headers = parse_environment_list("API_CORS_HEADERS", _DEFAULT_CORS_HEADERS)

    # 解析有效 tokens
    valid_tokens = None
    if valid_tokens_env:
        valid_tokens = {token.strip() for token in valid_tokens_env.split(",")}

    # 创建应用
    app = create_app(
        valid_tokens=valid_tokens,
        rate_limit_requests=rate_limit,
        allow_unauthenticated=allow_unauthenticated,
        api_docs_enabled=api_docs_enabled,
        allowed_origins=allowed_origins,
        allowed_methods=allowed_methods,
        allowed_headers=allowed_headers,
        job_store_db_path=Path(os.getenv("API_JOBS_DB_PATH", str(_DEFAULT_JOBS_DB_PATH))),
        enable_job_worker=parse_environment_bool("API_ENABLE_JOB_WORKER"),
        job_max_concurrency=int(os.getenv("API_JOB_MAX_CONCURRENCY", "10")),
        callback_url_whitelist=parse_environment_list("API_CALLBACK_WHITELIST"),
        job_output_root=os.getenv("API_JOB_OUTPUT_ROOT") or None,
        # #27：生产入口显式声明"本进程需要内部平台凭据"，于是缺 DEVCLOUD_ACCESS_TOKEN 时
        # 服务**拒绝启动**（而不是起来了、每个 /analyze 都失败）。只读部署可以
        # 自己调 create_app(validate_config=False) 起一个不要求云凭据的实例。
        validate_config=True,
    )

    # 启动服务器
    logger.info(f"Starting server on {host}:{port}")
    uvicorn.run(
        app,
        host=host,
        port=port,
        log_level="info",
        # delphi R2 minor：接线 .env.example 已声明的 API_ACCESS_LOG（原硬编码 False）
        access_log=parse_environment_bool("API_ACCESS_LOG"),
    )


if __name__ == "__main__":
    main()
