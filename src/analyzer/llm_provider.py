from typing import Any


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

    async def generate(self, system: str, user: str) -> str:
        """Generate text using OpenAI API.

        本地 LLM 模型偶发返回空响应（约 20% 概率），此处在返回空时
        自动重试，保证分析结果的完整性与正确性。
        """
        client = self._get_client()

        for attempt in range(3):
            try:
                response = await client.chat.completions.create(
                    model=self.model,
                    messages=[
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                    temperature=self.temperature,
                    max_tokens=self.max_tokens,
                )
                content = response.choices[0].message.content or ""
                # 空响应重试
                if content.strip():
                    return content
            except Exception:
                # 网络/限流等异常也重试
                if attempt == 2:
                    raise

        # 3 次尝试后仍为空，返回空字符串（调用方降级处理）
        return ""


def create_llm_provider(config: Any) -> OpenAILLMProvider | None:
    """Create an LLM provider based on configuration."""
    if not config.api_key:
        return None

    return OpenAILLMProvider(
        api_key=config.api_key,
        model=config.model,
        base_url=config.base_url,
        temperature=config.temperature,
        max_tokens=config.max_tokens,
    )
