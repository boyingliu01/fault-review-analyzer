"""分析路由"""

import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from loguru import logger

from src.analyzer.pipeline import AnalysisPipeline, PipelineConfig, PipelineResult
from src.api.dependencies import get_cloud_config_manager, get_config_manager
from src.api.server_models import (
    BatchAnalyzeRequest,
    BatchAnalyzeResponse,
    ErrorResponse,
    SingleAnalyzeRequest,
    SingleAnalyzeResponse,
)
from src.config.manager import ConfigManager

router = APIRouter()


def _failed_response(task_id: str, error: str) -> SingleAnalyzeResponse:
    return SingleAnalyzeResponse(task_id=task_id, status="failed", error=error)


def _completed_response(task_id: str, pipeline_result: PipelineResult) -> SingleAnalyzeResponse:
    return SingleAnalyzeResponse(
        task_id=task_id,
        status="completed",
        error="",
        labels=pipeline_result.labels or [],
        root_causes=pipeline_result.root_causes or [],
        deep_root_causes=pipeline_result.deep_root_causes or {},
        violations=pipeline_result.violations or [],
        suggestions=[],  # 目前没有单独的建议字段
        report=pipeline_result.report,
        analysis_time=0.0,  # 暂时不计算时间
        cached=True,
    )


def convert_pipeline_result_to_response(
    task_id: str, pipeline_result: PipelineResult
) -> SingleAnalyzeResponse:
    """
    将 PipelineResult 转换为 API 响应格式

    Args:
        task_id: 任务ID
        pipeline_result: 流水线结果

    Returns:
        SingleAnalyzeResponse: API 响应
    """
    if pipeline_result.error:
        return _failed_response(task_id, pipeline_result.error)
    return _completed_response(task_id, pipeline_result)


@router.post(
    "/analyze",
    response_model=SingleAnalyzeResponse,
    responses={
        400: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
    tags=["Analysis"],
)
async def analyze_task(
    request: SingleAnalyzeRequest,
    config_manager: ConfigManager = Depends(get_cloud_config_manager),
) -> Any:
    """
    分析单个任务

    #27 端点分级：本端点真的会访问内部平台（拉故障单）并可能触发 LLM，因此用
    `get_cloud_config_manager`——配置不完整时返回 503 并写明缺哪个环境变量，
    而不是等下游某处用到 `api.api_key` 时炸出个难懂的错误。

    Args:
        request: 分析请求
        config_manager: 配置管理器（已 fail-closed 校验）

    Returns:
        SingleAnalyzeResponse: 分析结果
    """
    task_id = str(request.task_id)

    try:
        logger.info(f"Starting analysis for task: {task_id}")
        start_time = time.time()

        # 创建流水线配置
        pipeline_config = PipelineConfig(
            use_cache=request.options.use_cache,
            use_llm=request.options.use_llm,
            generate_labels=request.options.generate_labels,
            analyze_root_cause=request.options.analyze_root_cause,
            analyze_root_cause_deep=request.options.analyze_root_cause_deep,
            check_rules=request.options.check_rules,
            generate_report=request.options.generate_report,
        )

        # 执行分析
        async with AnalysisPipeline(config_manager, pipeline_config) as pipeline:
            result = await pipeline.run_single(int(task_id))

        analysis_time = time.time() - start_time
        logger.info(f"Analysis completed for task {task_id} in {analysis_time:.2f}s")

        response = convert_pipeline_result_to_response(task_id, result)
        response.analysis_time = analysis_time

        return response

    except Exception as error:
        logger.bind(task_id=task_id, exception_type=type(error).__name__).error(
            "Task analysis failed"
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "error": "AnalysisFailed",
                "message": "Analysis failed due to an internal error",
                "detail": {},
            },
        ) from error


@router.post(
    "/analyze/batch",
    response_model=BatchAnalyzeResponse,
    responses={
        400: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
    tags=["Analysis"],
)
async def analyze_batch(
    request: BatchAnalyzeRequest,
    config_manager: ConfigManager = Depends(get_cloud_config_manager),
) -> Any:
    """
    批量分析任务

    #27 端点分级：与 `/analyze` 同类（访问内部平台 + LLM），同样 fail-closed。

    Args:
        request: 批量分析请求
        config_manager: 配置管理器（已 fail-closed 校验）

    Returns:
        BatchAnalyzeResponse: 分析结果
    """
    task_ids = request.task_ids
    logger.info(f"Starting batch analysis for tasks: {task_ids}")
    start_time = time.time()

    try:
        # 创建流水线配置
        pipeline_config = PipelineConfig(
            use_cache=request.options.use_cache,
            use_llm=request.options.use_llm,
            generate_labels=request.options.generate_labels,
            analyze_root_cause=request.options.analyze_root_cause,
            analyze_root_cause_deep=request.options.analyze_root_cause_deep,
            check_rules=request.options.check_rules,
            generate_report=request.options.generate_report,
        )

        # 执行批量分析
        async with AnalysisPipeline(config_manager, pipeline_config) as pipeline:
            results = await pipeline.run_batch(task_ids)

        analysis_time = time.time() - start_time
        logger.info(f"Batch analysis completed for {len(results)} tasks in {analysis_time:.2f}s")

        # 转换结果格式
        responses = []
        completed = 0
        failed = 0

        for i, result in enumerate(results):
            task_id = str(task_ids[i])
            response = convert_pipeline_result_to_response(task_id, result)
            responses.append(response)
            if response.status == "completed":
                completed += 1
            else:
                failed += 1

        return BatchAnalyzeResponse(
            total_requested=len(task_ids),
            total_completed=completed,
            total_failed=failed,
            results=responses,
            analysis_time=analysis_time,
        )

    except Exception as error:
        logger.bind(task_ids=task_ids, exception_type=type(error).__name__).error(
            "Batch analysis failed"
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "error": "BatchAnalysisFailed",
                "message": "Batch analysis failed due to an internal error",
                "detail": {},
            },
        ) from error


def _http_error(code: int, error: str, message: str) -> HTTPException:
    """统一信封的 HTTPException（{error, message, detail}）。"""
    return HTTPException(
        status_code=code,
        detail={"error": error, "message": message, "detail": {}},
    )


def _invalid_task_id() -> HTTPException:
    return _http_error(status.HTTP_400_BAD_REQUEST, "InvalidTaskId", "Invalid task ID format")


def _result_error(task_id: str, error: str) -> HTTPException:
    """把 pipeline 的 error 文本判成 404（查不到单）或 500（其它）。"""
    if "not found" in error.lower():
        return _http_error(status.HTTP_404_NOT_FOUND, "TaskNotFound", f"Task {task_id} not found")
    return _http_error(
        status.HTTP_500_INTERNAL_SERVER_ERROR,
        "AnalysisFailed",
        "Analysis failed due to an internal error",
    )


def _result_lookup_config() -> PipelineConfig:
    """取结果用的配置：只读缓存，绝不触发 LLM / 规则 / 报告等有副作用的步骤。"""
    return PipelineConfig(
        use_cache=True,
        use_llm=False,  # 获取结果不触发新的 LLM 分析
        generate_labels=False,
        analyze_root_cause=False,
        analyze_root_cause_deep=False,
        check_rules=False,
        match_standards=False,
        generate_report=False,
    )


async def _load_result(task_id: str, config_manager: ConfigManager) -> SingleAnalyzeResponse:
    """只读缓存取回已存在的分析结果；结果带 error 时翻成对应 HTTP 错误。"""
    if not task_id.isdigit():
        raise _invalid_task_id()

    logger.info(f"Fetching analysis result for task: {task_id}")

    async with AnalysisPipeline(config_manager, _result_lookup_config()) as pipeline:
        result = await pipeline.run_single(int(task_id))

    if result.error:
        raise _result_error(task_id, result.error)

    return convert_pipeline_result_to_response(task_id, result)


@router.get(
    "/tasks/{task_id}/result",
    response_model=SingleAnalyzeResponse,
    responses={
        400: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
    tags=["Analysis"],
)
async def get_task_result(
    task_id: str,
    config_manager: ConfigManager = Depends(get_config_manager),
) -> Any:
    """
    获取任务分析结果

    Args:
        task_id: 任务ID
        config_manager: 配置管理器

    Returns:
        SingleAnalyzeResponse: 分析结果
    """
    try:
        return await _load_result(task_id, config_manager)
    except HTTPException:
        raise
    except ValueError as e:
        logger.error(f"Invalid task ID {task_id}: {str(e)}")
        raise _invalid_task_id() from e
    except Exception as error:
        logger.bind(task_id=task_id, exception_type=type(error).__name__).error(
            "Task result fetch failed"
        )
        raise _http_error(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "ResultFetchFailed",
            "Failed to fetch analysis result due to an internal error",
        ) from error
