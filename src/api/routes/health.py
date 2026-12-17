"""健康检查路由"""

from fastapi import APIRouter, Request

from src.api.server_models import HealthResponse

router = APIRouter()


def _job_worker_state(request: Request) -> tuple[bool, str]:
    """job worker 可观测状态（S8）：lifespan 未运行/未配置时 disabled。"""
    enabled = bool(getattr(request.app.state, "job_worker_enabled", False))
    lease = str(getattr(request.app.state, "job_worker_lease", "disabled"))
    return enabled, lease


def _probe_response(request: Request, status: str) -> HealthResponse:
    """两个探针共用的响应组装：状态字串 + job worker 租约状态（S8）。"""
    enabled, lease = _job_worker_state(request)
    return HealthResponse(status=status, job_worker=enabled, job_worker_lease=lease)


@router.get("/health", response_model=HealthResponse, tags=["Health"])
def health_check(request: Request) -> HealthResponse:
    """
    健康检查接口

    返回服务状态信息，用于监控和负载均衡。

    Returns:
        HealthResponse: 健康检查响应（含 job worker 租约状态，S8）
    """
    return _probe_response(request, "healthy")


@router.get("/ready", response_model=HealthResponse, tags=["Health"])
def readiness_check(request: Request) -> HealthResponse:
    """
    就绪检查接口

    返回服务是否已就绪，用于容器编排和负载均衡的 readiness probe。

    Returns:
        HealthResponse: 就绪检查响应（含 job worker 租约状态，S8）
    """
    return _probe_response(request, "ready")
