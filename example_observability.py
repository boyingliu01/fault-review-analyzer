"""可观测性功能使用示例"""

from loguru import logger

from src.utils.logger import setup_logging, use_correlation_id, use_log_fields
from src.utils.metrics import MetricsCollector, get_metrics_collector


def example_logger() -> None:
    """结构化日志使用示例（DEV console / PROD JSON 两态 + 全链路 correlation_id）"""
    print("=== 结构化日志使用示例 ===")

    # DEV 形态：彩色单行，固定带 correlation_id 列
    setup_logging(level="INFO", log_format="console")

    # 绑定一次执行的 correlation_id：块内**任意模块**的裸 logger.info 都自动带上它，
    # 不需要沿调用链传 logger 对象，也不需要逐条手写 correlation_id=...
    with use_correlation_id() as correlation_id:
        logger.bind(endpoint="/api/tasks", method="GET").info(
            "Request received", task_id="12345"
        )
        # 同一执行里的后续步骤：外层已绑定，再进 with 是继承而不是另起一段
        with use_correlation_id():
            logger.info("Clustering completed", cluster_count=5, task_count=100)

    print(f"本次执行的 correlation_id: {correlation_id}")

    # PROD 形态：每行一条 JSON（loguru 原生 serialize，异常保留完整 traceback）
    # 生产里由进程入口按 AppConfig.logging / LOG_FORMAT 装配一次，这里只是演示切换
    setup_logging(level="INFO", log_format="json")
    with use_log_fields(task_id="12345"), use_correlation_id():
        logger.info("machine readable line")


def example_metrics() -> None:
    """性能指标使用示例"""
    print("\n=== 性能指标使用示例 ===")

    # 获取指标收集器
    metrics = MetricsCollector(namespace="fault_analyzer")

    # 模拟 API 请求处理
    # 1. 活跃请求数
    metrics.gauge("api_requests_active").inc()

    # 2. API 调用计数
    metrics.counter("api_requests_total", labels={"endpoint": "/tasks", "method": "GET"}).inc()
    metrics.counter("api_requests_total", labels={"endpoint": "/tasks", "method": "GET"}).inc()

    # 3. 响应时间直方图
    metrics.histogram("api_response_duration", labels={"endpoint": "/tasks"}).observe(0.123)
    metrics.histogram("api_response_duration", labels={"endpoint": "/tasks"}).observe(0.087)
    metrics.histogram("api_response_duration", labels={"endpoint": "/tasks"}).observe(0.156)

    # 减少活跃请求数
    metrics.gauge("api_requests_active").dec()

    # 导出 Prometheus 格式
    prometheus_data = metrics.export_prometheus()
    print("Prometheus 格式指标:")
    print("-" * 60)
    print(prometheus_data)
    print("-" * 60)


def example_global_metrics() -> None:
    """全局指标收集器示例"""
    print("\n=== 全局指标收集器示例 ===")

    # 使用全局指标收集器
    metrics = get_metrics_collector()

    # 记录一些指标
    metrics.counter("analysis_runs_total").inc()
    metrics.histogram("analysis_duration_seconds").observe(2.345)

    # 导出
    print(get_metrics_collector().export_prometheus())


if __name__ == "__main__":
    example_logger()
    example_metrics()
    example_global_metrics()
