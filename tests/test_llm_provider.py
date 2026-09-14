from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.analyzer.llm_provider import OpenAILLMProvider, create_llm_provider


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
