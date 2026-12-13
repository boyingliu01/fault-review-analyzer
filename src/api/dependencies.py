"""API 依赖注入。

## 配置校验的分级口径（#27）

M5-3 把 fail-closed 接到了 CLI（`ConfigManager.load()` 默认 `validate=True`），
但 API 服务面一直是缺口：本模块的 `get_config_manager()` 只 `return ConfigManager()`，
从不 `load()`；路由与 `_create_pipeline` 都只用 `manager.get_config()`（走 pydantic
构造，**不经** `ConfigValidator`）。后果是缺 `DEVCLOUD_ACCESS_TOKEN` 时服务照常起来，
问题要到首个请求真正用到 `api.api_key` 才以某个下游异常的形状暴露出来。

⚠️ **缺口的性质是"错误暴露太晚 + 各入口口径不一致"，不是数据外泄**：外送公网那条
硬不变量由 `src/analyzer/llm_provider.py::OpenAILLMProvider.__init__` 在构造点拦住，
任何入口都吃到，与配置校验无关。

## 为什么不校验整个进程（两种被明确否掉的方案）

① **在 `lifespan()` 里一刀切校验**：`create_app()` 同时是 30+ 个 API 测试的直接入口
   （`with TestClient(app)` 会跑 lifespan），一刀切会要求测试环境伪装整套内部平台凭据；
② **在 `get_config_manager()` 里每请求 `load()`**：只读端点被误伤，且失败形态是
   HTTP 500 而不是"拒绝启动"。

## 实际口径：端点分级

按"这个端点**要不要碰内部平台/LLM**"分成两档（语义上就不该要求云凭据的端点不校验）：

- **只读缓存类**（`/health`、`/clusters` 查询、`/clusters/{id}`、`/reports/{id}`、
  `/tasks/{id}/result`）→ `get_config_manager()`，`load(validate=False)`。
  这些端点读的是本地缓存与已有结果，无云凭据也该可用。
- **真访问内部平台 / 触发 LLM 的**（`/analyze`、`/analyze/batch`、`POST /clusters`(跑聚类)、
  job worker 的 pipeline 工厂）→ `get_cloud_config_manager()`：**懒校验 + 结果缓存**，
  配置不合格时抛 `HTTPException(503)`，并把**缺哪个环境变量**写进响应体。

另外 `create_app(validate_config=True)` 提供"启动即拒绝"的部署声明：`main()` 传
`True`（生产进程确实要云凭据），测试与只读部署保持默认 `False`。这让"这个进程要不要
云凭据"成为显式声明而非隐式默认——两者都是"要么拒绝启动，要么首个请求给可理解的
4xx/5xx 并写明缺哪个变量"这一 AC 的合法实现，取决于部署意图。
"""

from collections.abc import AsyncGenerator
from typing import NoReturn

from fastapi import HTTPException, status
from loguru import logger

from src.analyzer.pipeline import AnalysisPipeline, PipelineConfig
from src.config.manager import ConfigManager, ConfigValidationError

#: 缺云凭据时响应体里的错误码——调用方可据此区分"服务没配好"与"这次分析失败"。
CLOUD_CONFIG_ERROR = "CloudConfigInvalid"


def get_config_manager() -> ConfigManager:
    """获取配置管理器（**只读端点**用，不做 fail-closed 校验）。

    `validate=False` 是刻意的：`/health`、`/clusters`、`/reports` 语义上都不该要求
    内部平台凭据（它们读本地缓存与已落盘结果）。这里**不能**改成 `load()`——那会把
    缺 `DEVCLOUD_ACCESS_TOKEN` 的服务变成"连健康检查都 500"，且失败形态是 500 而不是
    拒绝启动，正是 #27 明确否掉的方案 ②。

    需要云凭据的端点请改用 `get_cloud_config_manager()`。

    返回的是 **manager**（不是 `load()` 的 `AppConfig` 返回值）：路由签名收的是
    `ConfigManager` 并调 `.get_config()`，两者不能混——首版实现曾直接
    `return ConfigManager().load(validate=False)`，那会让所有只读端点挂在
    `AppConfig` 没有 `.get_config()` 上。
    """
    manager = ConfigManager()
    manager.load(validate=False)
    return manager


def get_cloud_config_manager() -> ConfigManager:
    """获取配置管理器（**访问内部平台 / 触发 LLM 的端点**用，fail-closed）。

    与 `get_config_manager()` 的差别只有一条：这里真的校验。不合格时抛 503 并把
    待修清单与**缺失的环境变量名**一并返回，而不是让问题拖到下游某个字段被用到时
    以难以理解的异常形状暴露。

    为什么是 503 而不是 500：这是"服务端自身未正确配置"（配置问题），语义上属
    `SERVICE_UNAVAILABLE`（暂时不可用，配好即恢复），与"这次分析失败"（500）区分开，
    调用方/监控可以据此分别处置。

    为什么是懒校验（在请求期而非进程启动期）：见模块 docstring —— 启动期一刀切会
    要求 30+ 个 API 测试伪装整套云凭据。`create_app(validate_config=True)` 为确实
    想"启动即拒绝"的部署提供同口径的提前检查。
    """
    manager = ConfigManager()
    try:
        manager.load()
    except ConfigValidationError as error:
        return _reject_cloud_config(error.errors)
    except ValueError as error:  # pydantic 直抛（字段级脏值）
        return _reject_cloud_config([str(error)])
    return manager


def _reject_cloud_config(errors: list[str]) -> NoReturn:
    """把配置校验失败渲染成可理解的 503（含缺失的环境变量名）。

    标注 `NoReturn` 而不是 `Any`：它**总是**抛异常。写成 `Any` 会让调用处的
    `return _reject_cloud_config(...)` 被 mypy 判成 `Returning Any`（本文件实测
    2 处），也给读者留下"它可能正常返回"的错误印象。
    """
    required_env = _required_env_from_errors(errors)
    logger.bind(required_env=required_env, error_count=len(errors)).error(
        "Cloud config invalid; refusing analysis endpoint"
    )
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail={
            "error": CLOUD_CONFIG_ERROR,
            "message": (
                "服务端配置不完整，已拒绝执行需要内部平台凭据的操作。"
                "请补齐配置后重试（只读端点如 /health、/clusters 不受影响）。"
            ),
            "required_env": required_env,
            "errors": errors,
        },
    )


#: 校验错误文本 → 该错误对应的环境变量名。用于把"缺什么"直接告诉调用方/运维，
#: 而不是让人从一句 "API key is required" 去猜是哪个变量。
_ERROR_TO_ENV: tuple[tuple[str, str], ...] = (
    ("API key is required", "DEVCLOUD_ACCESS_TOKEN"),
    ("API base URL is required", "API_BASE_URL"),
    ("API path prefix is required", "API_PATH_PREFIX"),
    ("LLM base URL is required", "LLM_BASE_URL"),
    ("LLM model is required", "LLM_MODEL"),
    ("Embedding model is required", "EMBEDDING_MODEL"),
)


def _required_env_from_errors(errors: list[str]) -> list[str]:
    """从校验错误清单里反查缺失的环境变量名（保序、去重）。"""
    found: list[str] = []
    for error in errors:
        for needle, env_name in _ERROR_TO_ENV:
            if needle in error and env_name not in found:
                found.append(env_name)
    return found


async def get_pipeline(
    config_manager: ConfigManager,
    pipeline_config: PipelineConfig | None = None,
) -> AsyncGenerator[AnalysisPipeline, None]:
    """
    获取分析流水线

    Args:
        config_manager: 配置管理器
        pipeline_config: 流水线配置

    Yields:
        AnalysisPipeline: 分析流水线实例
    """
    pipeline = AnalysisPipeline(config_manager, pipeline_config)
    try:
        yield pipeline
    finally:
        await pipeline.close()
