from typing import Any

from loguru import logger

from src.core.exceptions import LLMError

# 单次请求的最大尝试次数（含首次）。本地模型偶发空响应，重试比直接降级更省一次分析。
_MAX_ATTEMPTS = 3


def _retryable_exceptions() -> tuple[type[BaseException], ...]:
    """可重试的传输类异常类型。

    只包含"再试一次可能成功"的故障：连接失败/超时（``APITimeoutError`` 是
    ``APIConnectionError`` 子类）、限流 429、网关 5xx、httpx 传输层错误。
    鉴权 401、请求非法 400、权限 403 一类重试永远不会有不同结果，
    必须立即上抛（原实现把它们一起静默重试 3 次）。
    """
    types: list[type[BaseException]] = []
    try:
        import openai

        types.extend([openai.APIConnectionError, openai.RateLimitError, openai.InternalServerError])
    except ImportError:  # pragma: no cover - openai 缺失时 _get_client 已先报错
        pass
    try:
        import httpx

        types.append(httpx.TransportError)
    except ImportError:  # pragma: no cover
        pass
    return tuple(types)


def _content_of(response: Any) -> str:
    """取 ``choices[0].message.content``，畸形响应归一为空串。

    原实现靠 ``except Exception`` 顺手吃掉 ``choices`` 为空时的 IndexError；
    这里显式表达"畸形响应等同空响应"——重试、仍空则降级，不当作通道故障。
    """
    choices = getattr(response, "choices", None) or []
    if not choices:
        return ""
    content = getattr(getattr(choices[0], "message", None), "content", None)
    return content if isinstance(content, str) else ""


class OpenAILLMProvider:
    """OpenAI LLM provider implementation."""

    def __init__(
        self,
        api_key: str,
        model: str = "gpt-4",
        base_url: str = "",
        temperature: float = 0.1,
        max_tokens: int = 4096,
    ):
        # fail-closed：设置了 api_key 却未显式指定 base_url 时拒绝启动。
        # 此前 base_url 缺省会回落到公网 https://api.openai.com/v1，使内部生产
        # 故障载荷（真实客户名/内部用户ID/源码diff/截图OCR）在无任何错误与日志
        # 的情况下被送往公网 LLM，且运行时无法察觉、事后不可撤回。
        if api_key and not base_url:
            raise ValueError(
                "LLM base_url 未配置：检测到 api_key 非空但 base_url 为空，已拒绝启动。"
                "为避免内部生产数据被静默送往公网 OpenAI，请显式设置 LLM_BASE_URL"
                "（内部网关/代理端点）；若要禁用 LLM 功能则清空 LLM_API_KEY。"
            )
        self.api_key = api_key
        self.model = model
        self.base_url = base_url
        self.temperature = temperature
        self.max_tokens = max_tokens
        self._client: Any = None

    def _get_client(self) -> Any:
        """Get or create the async HTTP client."""
        if self._client is None:
            try:
                import httpx
                from openai import AsyncOpenAI

                self._client = AsyncOpenAI(
                    api_key=self.api_key,
                    base_url=self.base_url,
                    http_client=httpx.AsyncClient(
                        # 企业网络中避免系统代理干扰内网域名（与 APIClient 同因，
                        # 案例：trust_env=True 时内网 LLM 代理 SSL UNEXPECTED_EOF）
                        trust_env=False,
                        timeout=600.0,
                    ),
                )
            except ImportError:
                raise ImportError(
                    "openai package is required for LLM features. Install with: pip install openai"
                ) from None
        return self._client

    async def close(self) -> None:
        """Close the owned OpenAI client, if it was initialized."""
        if self._client is not None:
            await self._client.close()
            self._client = None

    def _request_kwargs(self, system: str, user: str) -> dict[str, Any]:
        """一次请求的关键字参数（模型 / 消息 / 采样参数）。"""
        return {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }

    def _handle_call_error(
        self, error: Exception, attempt: int, retryable: tuple[type[BaseException], ...]
    ) -> None:
        """调用失败时决定"告警后继续重试"还是"类型化上抛"。"""
        if attempt < _MAX_ATTEMPTS and isinstance(error, retryable):
            logger.warning(
                "LLM 调用失败（{} 第 {}/{} 次，可重试）: {}",
                self.model,
                attempt,
                _MAX_ATTEMPTS,
                type(error).__name__,
            )
            return
        raise LLMError(
            f"LLM 调用失败: {type(error).__name__}",
            context={
                "model": self.model,
                "attempts": attempt,
                "exception_type": type(error).__name__,
                "retryable": isinstance(error, retryable),
            },
        ) from error

    async def generate(self, system: str, user: str) -> str:
        """Generate text using OpenAI API.

        本地 LLM 模型偶发返回空响应（约 20% 概率），此处在返回空时
        自动重试，保证分析结果的完整性与正确性。

        失败语义（#9）：
        - 可重试的传输类故障逐次重试，最后一次仍失败 → ``LLMError``（保留 ``__cause__``）；
        - 不可重试故障（鉴权/非法请求/代码缺陷）立即 ``LLMError``，不做无意义重试；
        - 连续空响应不算异常：告警后返回 ""，由调用方按"缺 LLM 证据"降级。
        """
        client = self._get_client()
        retryable = _retryable_exceptions()

        for attempt in range(1, _MAX_ATTEMPTS + 1):
            final = attempt == _MAX_ATTEMPTS
            try:
                response = await client.chat.completions.create(
                    **self._request_kwargs(system, user)
                )
            except Exception as e:  # noqa: BLE001 必须按类型判定可重试性；两条出路分别是"告警后重试"与"类型化上抛"，不吞栈
                self._handle_call_error(e, attempt, retryable)
                continue

            content = _content_of(response)
            if content.strip():
                return content
            if not final:
                logger.warning(
                    "LLM 返回空响应（{} 第 {}/{} 次），重试",
                    self.model,
                    attempt,
                    _MAX_ATTEMPTS,
                )

        logger.warning(
            "LLM 连续 {} 次返回空响应（{}），降级为空串由调用方按缺证据处理",
            _MAX_ATTEMPTS,
            self.model,
        )
        return ""


def create_llm_provider(config: Any) -> OpenAILLMProvider | None:
    """Create an LLM provider based on configuration.

    **只按 `api_key` 决定开关、按 `base_url` 决定端点**——不再看 `config.provider`。

    `LLMConfig.provider` 已在 #28 中删除：它从来没有被这里读过（一律走
    `OpenAILLMProvider`），保留只会让人以为"换个 provider 名就能换供应商"。
    当前所有目标模型都走 OpenAI 兼容网关，所以正确形状是删字段，而不是补一层
    只有一种实现的分发。将来真接非 OpenAI 兼容的供应商时，在此按 provider 分发
    并同时恢复 `LLMConfig.provider` 与其白名单。
    """
    if not config.api_key:
        return None

    return OpenAILLMProvider(
        api_key=config.api_key,
        model=config.model,
        base_url=config.base_url,
        temperature=config.temperature,
        max_tokens=config.max_tokens,
    )
