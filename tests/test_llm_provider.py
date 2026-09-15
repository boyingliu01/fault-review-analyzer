from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from loguru import logger

from src.analyzer.llm_provider import OpenAILLMProvider, create_llm_provider
from src.core.exceptions import LLMError


class TestOpenAILLMProvider:
    def test_init(self):
        provider = OpenAILLMProvider(
            api_key="test-key",
            model="gpt-4",
            base_url="https://test.internal/v1",
            temperature=0.7,
            max_tokens=4096,
        )

        assert provider.api_key == "test-key"
        assert provider.model == "gpt-4"
        assert provider.temperature == 0.7
        assert provider.max_tokens == 4096

    def test_init_with_base_url(self):
        provider = OpenAILLMProvider(
            api_key="test-key",
            base_url="https://custom.api.com/v1",
        )

        assert provider.base_url == "https://custom.api.com/v1"

    def test_init_fail_closed_without_base_url(self):
        """api_key 非空但 base_url 为空时 fail-closed 拒绝启动（不再回落公网 OpenAI）。"""
        with pytest.raises(ValueError, match="base_url"):
            OpenAILLMProvider(api_key="test-key")

    def test_init_empty_api_key_allows_empty_base_url(self):
        """api_key 为空（LLM 禁用）时不触发 fail-closed，base_url 保持为空。"""
        provider = OpenAILLMProvider(api_key="")
        assert provider.base_url == ""

    @pytest.mark.asyncio
    async def test_generate(self):
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = "Generated text"

        with patch("openai.AsyncOpenAI") as mock_client:
            mock_client.return_value.chat.completions.create = AsyncMock(return_value=mock_response)

            provider = OpenAILLMProvider(api_key="test-key", base_url="https://test.internal/v1")
            result = await provider.generate("System prompt", "User prompt")

            assert result == "Generated text"

    @pytest.mark.asyncio
    async def test_generate_empty_response(self):
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = None

        with patch("openai.AsyncOpenAI") as mock_client:
            mock_client.return_value.chat.completions.create = AsyncMock(return_value=mock_response)

            provider = OpenAILLMProvider(api_key="test-key", base_url="https://test.internal/v1")
            result = await provider.generate("System prompt", "User prompt")

            assert result == ""

    @pytest.mark.asyncio
    async def test_close_releases_client_once(self):
        provider = OpenAILLMProvider(api_key="test-key", base_url="https://test.internal/v1")
        mock_client = MagicMock()
        mock_client.close = AsyncMock()
        provider._client = mock_client

        await provider.close()
        await provider.close()

        mock_client.close.assert_awaited_once()
        assert provider._client is None


class TestGenerateFailureSemantics:
    """#9：通道失败必须类型化、可重试性要按异常判定，不能一律重试三次。"""

    @staticmethod
    def _provider_with(create: AsyncMock) -> OpenAILLMProvider:
        provider = OpenAILLMProvider(api_key="test-key", base_url="https://test.internal/v1")
        client = MagicMock()
        client.chat.completions.create = create
        provider._client = client
        return provider

    @staticmethod
    def _response(content: str | None) -> MagicMock:
        choice = MagicMock()
        choice.message.content = content
        response = MagicMock()
        response.choices = [choice]
        return response

    @pytest.mark.asyncio
    async def test_transport_error_is_retried_then_wrapped(self) -> None:
        """可重试故障：试满 3 次，且以 LLMError 上抛（保留 __cause__）。"""
        import httpx

        create = AsyncMock(side_effect=httpx.ConnectError("connection refused"))
        provider = self._provider_with(create)

        with pytest.raises(LLMError) as exc_info:
            await provider.generate("s", "u")

        assert create.await_count == 3
        assert isinstance(exc_info.value.__cause__, httpx.ConnectError)
        assert exc_info.value.error_code == "LLM_000"
        assert exc_info.value.context["retryable"] is True
        assert exc_info.value.context["attempts"] == 3

    @pytest.mark.asyncio
    async def test_non_retryable_error_fails_fast_without_retrying(self) -> None:
        """鉴权/请求非法/代码缺陷重试永远不会有不同结果：立即上抛，不烧 3 次配额。"""
        create = AsyncMock(side_effect=ValueError("bad request shape"))
        provider = self._provider_with(create)

        with pytest.raises(LLMError) as exc_info:
            await provider.generate("s", "u")

        assert create.await_count == 1
        assert exc_info.value.context["retryable"] is False
        assert exc_info.value.context["exception_type"] == "ValueError"
        assert exc_info.value.context["model"] == "gpt-4"

    @pytest.mark.asyncio
    async def test_success_on_second_attempt(self) -> None:
        """一次可重试故障后成功：不该把成功请求报成失败。"""
        import httpx

        create = AsyncMock(side_effect=[httpx.ReadTimeout("slow"), self._response("  结果  ")])
        provider = self._provider_with(create)

        assert await provider.generate("s", "u") == "  结果  "
        assert create.await_count == 2

    @pytest.mark.asyncio
    async def test_repeated_empty_response_degrades_with_warning(self) -> None:
        """空响应不是异常：重试后仍空才降级，但必须留下告警（原实现零日志）。"""
        log_messages: list[str] = []
        sink_id = logger.add(log_messages.append, format="{message}")
        try:
            provider = self._provider_with(AsyncMock(return_value=self._response("   ")))
            assert await provider.generate("s", "u") == ""
        finally:
            logger.remove(sink_id)

        assert any("空响应" in message for message in log_messages)

    @pytest.mark.asyncio
    async def test_malformed_response_treated_as_empty(self) -> None:
        """choices 为空是畸形响应，等同空响应走重试；不该被当成"网络故障"再抛。"""
        response = MagicMock()
        response.choices = []
        provider = self._provider_with(AsyncMock(return_value=response))

        assert await provider.generate("s", "u") == ""

    @pytest.mark.asyncio
    async def test_error_message_has_no_request_payload(self) -> None:
        """LLMError 的消息与 context 不含 prompt/响应正文（对外掩蔽的同一判据）。"""
        create = AsyncMock(side_effect=[RuntimeError("SECRET-IN-LLM-ERROR")] * 3)
        provider = self._provider_with(create)

        with pytest.raises(LLMError) as exc_info:
            await provider.generate("system prompt text", "user prompt text")

        assert "SECRET-IN-LLM-ERROR" not in str(exc_info.value)
        assert "prompt text" not in str(exc_info.value.context)


class TestCreateLLMProvider:
    def test_create_provider_with_api_key(self):
        config = MagicMock()
        config.api_key = "test-key"
        config.model = "gpt-4"
        config.base_url = "https://test.internal/v1"
        config.temperature = 0.7
        config.max_tokens = 4096

        provider = create_llm_provider(config)

        assert provider is not None
        assert provider.api_key == "test-key"
        assert provider.base_url == "https://test.internal/v1"

    def test_create_provider_fail_closed_without_base_url(self):
        """api_key 非空但 base_url 空 → fail-closed 抛错，杜绝静默走公网 OpenAI。"""
        config = MagicMock()
        config.api_key = "test-key"
        config.model = "gpt-4"
        config.base_url = ""
        config.temperature = 0.1
        config.max_tokens = 4096

        with pytest.raises(ValueError, match="base_url"):
            create_llm_provider(config)

    def test_create_provider_without_api_key(self):
        config = MagicMock()
        config.api_key = ""
        config.model = "gpt-4"
        config.base_url = ""
        config.temperature = 0.7
        config.max_tokens = 4096

        provider = create_llm_provider(config)

        assert provider is None
