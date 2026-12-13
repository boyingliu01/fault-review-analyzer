"""API 认证中间件"""

import time
from collections import defaultdict, deque
from collections.abc import Callable
from typing import Any, Final

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse
from loguru import logger

from src.utils.logger import use_correlation_id

_CLEANUP_BATCH_SIZE: Final = 64
# 加权记账单位（design §4.6: weight × 5 整数记账——GET 每次 +1，POST/UPLOAD 每次 +5，
# 阈值 = requests_per_minute × 5 ≈ 60 POST/min；remaining 头按 ÷5 取整返回等效 POST 数）
_WEIGHT_UNIT: Final = 5
_GET_WEIGHT: Final = 1
#: 免认证路径（健康检查与根路径）：探活与文档入口不该被 token 拦下。
_AUTH_EXEMPT_PATHS: Final = frozenset({"/health", "/"})
#: 回写给调用方的关联 id 头。常量而非字面量：调用方（与测试）要引用同一个名字，
#: 否则"响应里那个 id 和日志里那个 id 是不是同一个"就得靠两处字符串碰巧相等。
CORRELATION_ID_HEADER: Final = "X-Correlation-ID"


class RateLimiter:
    """加权速率限制器

    内部按权重整数记账：GET 每次 +1，POST/UPLOAD 每次 +5（_WEIGHT_UNIT），
    阈值 = requests_per_minute × _WEIGHT_UNIT（默认 60 配额 → 300 记账）。
    remaining 返回值与 X-RateLimit-Remaining 头按 ÷5 取整，语义为等效 POST 剩余数；
    X-RateLimit-Limit 头固定返回等效 POST 配额（requests_per_minute）。
    单参数调用默认 POST 权重，向后兼容原有配额语义。
    """

    def __init__(self, requests_per_minute: int = 60) -> None:
        self.requests_per_minute = requests_per_minute
        self.requests: dict[str, list[tuple[float, int]]] = defaultdict(list)
        self._threshold = requests_per_minute * _WEIGHT_UNIT
        self._cleanup_queue: deque[str] = deque()
        self._queued_identifiers: set[str] = set()
        self._cleanup_remaining = 0
        self._next_cleanup_at = time.time() + 60

    def _cleanup_expired(self, one_minute_ago: float, now: float) -> None:
        """按 `_CLEANUP_BATCH_SIZE` 分批清理过期标识符（每 60 秒一轮）。"""
        if now >= self._next_cleanup_at:
            self._cleanup_remaining = len(self._cleanup_queue)
            self._next_cleanup_at = now + 60

        identifiers_to_check = min(_CLEANUP_BATCH_SIZE, self._cleanup_remaining)
        for _ in range(identifiers_to_check):
            stored_identifier = self._cleanup_queue.popleft()
            self._queued_identifiers.remove(stored_identifier)
            self._cleanup_remaining -= 1
            entries = self.requests.get(stored_identifier)
            if entries is not None:
                self._requeue_if_active(stored_identifier, entries, one_minute_ago)

    def _requeue_if_active(
        self, identifier: str, entries: list[tuple[float, int]], one_minute_ago: float
    ) -> None:
        """清理后仍有活跃记录则重新入队，否则删掉该标识符。"""
        active_entries = [
            (timestamp, entry_weight)
            for timestamp, entry_weight in entries
            if timestamp > one_minute_ago
        ]
        if not active_entries:
            del self.requests[identifier]
            return
        self.requests[identifier] = active_entries
        self._cleanup_queue.append(identifier)
        self._queued_identifiers.add(identifier)

    def _enqueue(self, identifier: str) -> None:
        """把标识符加入清理队列（已在队列里则不重复加）。"""
        if identifier in self._queued_identifiers:
            return
        self._cleanup_queue.append(identifier)
        self._queued_identifiers.add(identifier)

    def is_allowed(self, identifier: str, weight: int = _WEIGHT_UNIT) -> tuple[bool, int]:
        """
        检查请求是否允许

        Args:
            identifier: 标识符（token 或 IP）
            weight: 本次请求记账权重（GET=1，POST/UPLOAD=5）

        Returns:
            (是否允许, 剩余等效 POST 请求数)
        """
        now = time.time()
        one_minute_ago = now - 60
        self._cleanup_expired(one_minute_ago, now)

        # 清理一分钟前的记录
        entries = [
            (timestamp, entry_weight)
            for timestamp, entry_weight in self.requests[identifier]
            if timestamp > one_minute_ago
        ]

        # 检查是否超限（按一分钟窗口内加权记账总量）
        current_weight = sum(entry_weight for _, entry_weight in entries)
        if current_weight >= self._threshold:
            self.requests[identifier] = entries
            return False, 0

        # 记录当前请求
        entries.append((now, weight))
        self.requests[identifier] = entries
        self._enqueue(identifier)
        remaining = max(0, self._threshold - current_weight - weight) // _WEIGHT_UNIT
        return True, remaining


class TokenValidator:
    """Token 验证器"""

    def __init__(
        self,
        valid_tokens: set[str] | None = None,
        allow_unauthenticated: bool = False,
    ) -> None:
        self.valid_tokens = valid_tokens or set()
        self.allow_unauthenticated = allow_unauthenticated

    def is_valid(self, token: str) -> bool:
        """验证 token 是否有效"""
        return self.allow_unauthenticated or token in self.valid_tokens


def setup_middleware(
    app: FastAPI,
    token_validator: TokenValidator | None = None,
    rate_limiter: RateLimiter | None = None,
    allow_unauthenticated: bool = False,
) -> None:
    """
    设置中间件

    Args:
        app: FastAPI 应用实例
        token_validator: Token 验证器
        rate_limiter: 速率限制器
        allow_unauthenticated: 是否显式允许无认证访问
    """
    if token_validator is None:
        token_validator = TokenValidator()

    if rate_limiter is None:
        rate_limiter = RateLimiter()

    def _error_response(
        status_code: int, error: str, message: str, detail: dict[str, Any] | None = None
    ) -> JSONResponse:
        """统一的错误响应体（error/message/detail/timestamp 四字段）。"""
        return JSONResponse(
            status_code=status_code,
            content={
                "error": error,
                "message": message,
                "detail": detail if detail is not None else {},
                "timestamp": time.time(),
            },
        )

    def _auth_rejection(token: str | None, path: str) -> JSONResponse | None:
        """认证驳回响应；通过时返回 None。

        缺 token 与 token 无效是两条不同口径（401 / 403），且
        `allow_unauthenticated` 只放行"缺 token"那一种。
        """
        if not token and not allow_unauthenticated:
            logger.warning(f"Missing API token for request: {path}")
            return _error_response(
                status.HTTP_401_UNAUTHORIZED, "Unauthorized", "Missing API token"
            )
        if token and not token_validator.is_valid(token):
            logger.warning(f"Invalid API token for request: {path}")
            return _error_response(status.HTTP_403_FORBIDDEN, "Forbidden", "Invalid API token")
        return None

    def _request_identifier(request: Request, token: str | None) -> str:
        """记账标识符：优先 token，其次客户端 IP，都没有时 "unknown"。"""
        return token or request.client.host if request.client else "unknown"

    @app.middleware("http")
    async def auth_middleware(request: Request, call_next: Callable) -> Any:
        """认证中间件"""
        # 跳过健康检查和根路径的认证
        if request.url.path in _AUTH_EXEMPT_PATHS:
            return await call_next(request)

        # 从 Header 获取 Token
        token = request.headers.get("X-API-Token")
        rejection = _auth_rejection(token, request.url.path)
        if rejection is not None:
            return rejection

        # 速率限制（design §4.6: GET 记账 +1，POST/UPLOAD 记账 +5）
        weight = _GET_WEIGHT if request.method == "GET" else _WEIGHT_UNIT
        allowed, remaining = rate_limiter.is_allowed(
            _request_identifier(request, token), weight=weight
        )
        if not allowed:
            logger.warning(f"Rate limit exceeded for request: {request.url.path}")
            return _error_response(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "Too Many Requests",
                "Rate limit exceeded",
                {"retry_after": 60},
            )

        # 继续处理请求
        response = await call_next(request)

        # 添加速率限制头
        response.headers["X-RateLimit-Limit"] = str(rate_limiter.requests_per_minute)
        response.headers["X-RateLimit-Remaining"] = str(remaining)

        return response

    @app.middleware("http")
    async def logging_middleware(request: Request, call_next: Callable) -> Any:
        """日志中间件：一次请求一个 correlation_id，并把 id 回写给调用方。

        本中间件注册在 `auth_middleware` 之后，Starlette 里后注册的在外层——因此它包住了
        鉴权/限流的早退分支，那些 401/403/429 的 warning 日志也归到同一个 id 下。
        """
        start_time = time.time()

        # 不采纳调用方自带的 id：接受任意输入等于给日志开一个注入口，而"跨服务串同一条链路"
        # 是分布式追踪的范畴（要采样、要传播规范），另事。
        with use_correlation_id() as cid:
            # 记录请求
            logger.info(
                f"Request: {request.method} {request.url.path} "
                f"from {request.client.host if request.client else 'unknown'}"
            )

            try:
                response = await call_next(request)
                process_time = (time.time() - start_time) * 1000

                # 记录响应
                logger.info(
                    f"Response: {response.status_code} for {request.method} {request.url.path} "
                    f"in {process_time:.2f}ms"
                )

                response.headers[CORRELATION_ID_HEADER] = cid
                return response

            except Exception as e:
                process_time = (time.time() - start_time) * 1000
                logger.error(
                    f"Error processing {request.method} {request.url.path}: {str(e)} "
                    f"in {process_time:.2f}ms"
                )
                raise
