"""报告路由"""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from loguru import logger

from src.analyzer.pipeline import AnalysisPipeline, PipelineConfig
from src.api.dependencies import get_config_manager
from src.api.server_models import ErrorResponse, ReportResponse
from src.config.manager import ConfigManager
from src.core.report_models import ReportFormat

router = APIRouter()


_VALID_FORMATS = ["html", "markdown", "json"]


def _bad_format(format: str) -> HTTPException:
    """400：不支持的报告格式。"""
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail={
            "error": "InvalidFormat",
            "message": f"Invalid format. Supported formats: {_VALID_FORMATS}",
            "detail": {},
        },
    )


def _pipeline_config(format: str, use_cache: bool) -> PipelineConfig:
    """生成报告用的流水线配置（只开 report 段，不重跑 LLM 分析）。"""
    return PipelineConfig(
        use_cache=use_cache,
        use_llm=False,  # 生成报告不需要 LLM 重新分析
        generate_labels=False,
        analyze_root_cause=False,
        analyze_root_cause_deep=False,
        check_rules=False,
        match_standards=False,
        generate_report=True,
        report_format=ReportFormat(format),
    )


def _error_from_pipeline(error: str, task_id: str) -> HTTPException:
    """把 `PipelineResult.error` 映射成 HTTP 异常（404 找不到 / 500 其他失败）。"""
    if "not found" not in error.lower():
        logger.error(
            f"Report generation failed for task {task_id}: error_type=ReportGenerationFailed"
        )
        return HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "error": "ReportGenerationFailed",
                "message": "An internal error occurred",
                "detail": {},
            },
        )
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail={
            "error": "TaskNotFound",
            "message": f"Task {task_id} not found",
            "detail": {},
        },
    )


async def _run_report_pipeline(
    task_id: str, format: str, use_cache: bool, config_manager: ConfigManager
) -> Any:
    """跑一次只生成报告的流水线，返回 `PipelineResult`。"""
    pipeline_config = _pipeline_config(format, use_cache)
    async with AnalysisPipeline(config_manager, pipeline_config) as pipeline:
        return await pipeline.run_single(int(task_id))


async def _build_report_response(
    task_id: str, format: str, use_cache: bool, config_manager: ConfigManager
) -> ReportResponse:
    """校验格式 + 跑流水线 + 组装响应（异常交给调用方翻译）。"""
    logger.info(f"Fetching report for task: {task_id}")
    if format not in _VALID_FORMATS:
        raise _bad_format(format)
    result = await _run_report_pipeline(task_id, format, use_cache, config_manager)
    if result.error:
        raise _error_from_pipeline(result.error, task_id)
    return ReportResponse(task_id=task_id, report_format=format, content=result.report)


def _invalid_task_id(task_id: str, exc: ValueError) -> HTTPException:
    """400：task_id 不是有效的整数。"""
    logger.error(f"Invalid task ID {task_id}: {str(exc)}")
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail={
            "error": "InvalidTaskId",
            "message": "Invalid task ID format",
            "detail": {},
        },
    )


def _fetch_failed(task_id: str, exc: Exception) -> HTTPException:
    """500：报告获取过程中的任何其他异常。"""
    logger.error(f"Error fetching report for task {task_id}: exception_type={type(exc).__name__}")
    return HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail={
            "error": "ReportFetchFailed",
            "message": "An internal error occurred",
            "detail": {},
        },
    )


@router.get(
    "/reports/{task_id}",
    response_model=ReportResponse,
    responses={
        404: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
    tags=["Reports"],
)
async def get_report(
    task_id: str,
    format: str = Query("html", description="报告格式: html/markdown/json"),
    use_cache: bool = Query(True, description="是否使用缓存"),
    config_manager: ConfigManager = Depends(get_config_manager),
) -> Any:
    """
    获取任务分析报告

    Args:
        task_id: 任务ID
        format: 报告格式
        use_cache: 是否使用缓存
        config_manager: 配置管理器

    Returns:
        ReportResponse: 报告响应
    """
    try:
        return await _build_report_response(task_id, format, use_cache, config_manager)
    except HTTPException:
        raise
    except ValueError as e:
        raise _invalid_task_id(task_id, e) from e
    except Exception as e:
        raise _fetch_failed(task_id, e) from e
