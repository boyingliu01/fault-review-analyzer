import os
from unittest.mock import patch

import pytest

from src.config.manager import ConfigManager, ConfigValidationError
from src.config.models import (
    APIConfig,
    CacheConfig,
    ClusteringConfig,
    EmbeddingConfig,
    LLMConfig,
    LoggingConfig,
    OutputConfig,
    RulesConfig,
)

_CONFIG_ENV_VARS = [
    "API_BASE_URL",
    "API_TIMEOUT",
    "API_RETRY",
    "DEVCLOUD_TOKEN",
    "DEVCLOUD_ACCESS_TOKEN",
    # 无 LLM_PROVIDER（#28）：LLMConfig.provider 已删。
    "LLM_MODEL",
    "LLM_API_KEY",
    "LLM_TEMPERATURE",
    "LLM_MAX_TOKENS",
    "LLM_BASE_URL",
    "EMBEDDING_PROVIDER",
    "EMBEDDING_MODEL",
    "EMBEDDING_API_KEY",
    "EMBEDDING_BASE_URL",
    "EMBEDDING_BATCH_SIZE",
    "CLUSTERING_ALGORITHM",
    "CLUSTERING_MIN_CLUSTER_SIZE",
    "CLUSTERING_MIN_SAMPLES",
    "CLUSTERING_METRIC",
    "CACHE_ENABLED",
    "CACHE_TTL",
    "CACHE_STORAGE",
    "CACHE_DB_PATH",
    "RULES_BUILTIN_ENABLED",
    "OUTPUT_FORMAT",
    "OUTPUT_DIRECTORY",
    "LOG_LEVEL",
    "LOG_FILE",
]


class TestConfigModels:
    def test_api_config_defaults(self):
        config = APIConfig()
        assert config.base_url == ""
        assert config.timeout == 30
        assert config.retry == 3

    def test_api_config_custom(self):
        config = APIConfig(
            base_url="https://api.example.com",
            timeout=60,
            retry=5,
        )
        assert config.base_url == "https://api.example.com"
        assert config.timeout == 60
        assert config.retry == 5

    def test_llm_config_defaults(self):
        config = LLMConfig()
        # 27b：2026-10-27 三模型端到端实测裁定（6/6 全正常、零静默缺口）
        assert config.model == "local-qwen3.8-27b"
        # 0.1 而非 0.2：与 AGENTS.md / .env.example / config.yaml / llm_provider.py
        # 对齐（见 models.LLMConfig.temperature 注释）
        assert config.temperature == 0.1
        assert config.max_tokens == 4096

    def test_llm_config_has_no_provider_field(self):
        """#28：provider 已删——它从不影响行为，留着就是"能骗人的配置面"。

        反向锁：`ConfigManager._apply_env_overrides` 也不该再读 `LLM_PROVIDER`
        （否则值会被塞进一个不存在的字段，或静默丢掉），见 `test_llm_provider_env_is_not_read`。
        """
        assert not hasattr(LLMConfig(), "provider")

    def test_llm_config_custom(self):
        # 温度取 0.1（< 建议上限 0.2）：本测试只验"自定义值被原样存储"，
        # 用高温度会触发 #62 的越界警告、给这条无关测试加噪声。
        # 越界警告本身由 tests/config/test_temperature_warning.py 专门锁。
        config = LLMConfig(
            model="qwen-max",
            temperature=0.1,
            max_tokens=8192,
        )
        assert config.model == "qwen-max"
        assert config.temperature == 0.1
        assert config.max_tokens == 8192

    def test_embedding_config_defaults(self):
        config = EmbeddingConfig()
        assert config.provider == "local"
        assert config.model == "local-bge-m3"

    def test_clustering_config_defaults(self):
        config = ClusteringConfig()
        assert config.algorithm == "hdbscan"
        assert config.min_cluster_size == 5
        assert config.min_samples == 3
        assert config.metric == "cosine"

    def test_cache_config_defaults(self):
        config = CacheConfig()
        assert config.enabled is True
        assert config.ttl == 86400
        assert config.storage == "sqlite"

    def test_rules_config_defaults(self):
        config = RulesConfig()
        assert config.builtin_enabled is True
        assert config.custom_paths == []

    def test_output_config_defaults(self):
        config = OutputConfig()
        assert config.format == "markdown"
        assert config.directory == "./output/"

    def test_logging_config_defaults(self):
        config = LoggingConfig()
        assert config.level == "INFO"


class TestConfigManager:
    # 自 M5-3 起 `load()` 默认 validate=True，会拦下空的 api.api_key，
    # 因此下面各用例的 yaml 都带上 `api_key: "test-key"`——它们测的是
    # yaml 读取 / set / get / save 机制，不是凭据校验。缺凭据的 fail-closed
    # 行为由 test_config_with_missing_api_key_fails_closed 专门覆盖。

    @pytest.fixture(autouse=True)
    def _isolate_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Clear all config-related env vars to prevent .env leakage into unit tests."""
        for var in _CONFIG_ENV_VARS:
            monkeypatch.delenv(var, raising=False)

    def test_load_config_from_yaml(self, temp_dir):
        config_file = temp_dir / "config.yaml"
        config_file.write_text(
            """
api:
  base_url: "https://api.example.com"
  api_key: "test-key"
  timeout: 60
llm:
  model: "qwen-max"
"""
        )
        manager = ConfigManager(config_path=config_file)
        config = manager.load()

        assert config.api.base_url == "https://api.example.com"
        assert config.api.timeout == 60
        assert config.llm.model == "qwen-max"

    def test_env_override_config(self, temp_dir):
        config_file = temp_dir / "config.yaml"
        config_file.write_text(
            """
api:
  base_url: "https://api.example.com"
  api_key: "test-key"
llm:
  api_key: "default-key"
  # 有 key 必须同时有 base_url，否则 M5-3 的跨字段检查会拦（防静默回落公网 OpenAI）
  base_url: "https://llm.example.com"
""",
            encoding="utf-8",
        )

        with patch.dict(
            os.environ,
            {
                "API_BASE_URL": "https://override.example.com",
                "LLM_API_KEY": "override-key",
            },
        ):
            manager = ConfigManager(config_path=config_file)
            config = manager.load()

            assert config.api.base_url == "https://override.example.com"
            assert config.llm.api_key == "override-key"

    def test_config_validation_invalid_timeout(self, temp_dir):
        config_file = temp_dir / "config.yaml"
        config_file.write_text(
            """
api:
  timeout: -1
"""
        )
        manager = ConfigManager(config_path=config_file)

        with pytest.raises(ConfigValidationError):
            manager.load()

    def test_config_validation_invalid_temperature(self, temp_dir):
        config_file = temp_dir / "config.yaml"
        config_file.write_text(
            """
llm:
  temperature: 2.0
"""
        )
        manager = ConfigManager(config_path=config_file)

        with pytest.raises(ConfigValidationError):
            manager.load()

    def test_get_config_value(self, temp_dir):
        config_file = temp_dir / "config.yaml"
        config_file.write_text(
            """
api:
  base_url: "https://api.example.com"
  api_key: "test-key"
llm:
  model: "gpt-4"
"""
        )
        manager = ConfigManager(config_path=config_file)
        manager.load()

        assert manager.get("llm.model") == "gpt-4"
        assert manager.get("nonexistent.key", "default") == "default"

    def test_set_config_value(self, temp_dir):
        config_file = temp_dir / "config.yaml"
        config_file.write_text(
            """
api:
  base_url: "https://api.example.com"
  api_key: "test-key"
llm:
  provider: "openai"
"""
        )
        manager = ConfigManager(config_path=config_file)
        manager.load()
        manager.set("llm.model", "gpt-3.5-turbo")

        assert manager.get("llm.model") == "gpt-3.5-turbo"

    def test_save_config(self, temp_dir):
        config_file = temp_dir / "config.yaml"
        config_file.write_text(
            """
api:
  base_url: "https://api.example.com"
  api_key: "test-key"
"""
        )
        manager = ConfigManager(config_path=config_file)
        manager.load()
        # 用 llm.model 而不是已删的 llm.provider（#28）——本用例测的是 save/load 往返
        manager.set("llm.model", "qwen-max")
        manager.save()

        manager2 = ConfigManager(config_path=config_file)
        config = manager2.load()
        assert config.llm.model == "qwen-max"

    def test_default_config_when_file_not_exists(self, temp_dir):
        nonexistent_file = temp_dir / "nonexistent.yaml"
        manager = ConfigManager(config_path=nonexistent_file)
        config = manager.load(validate=False)

        # 无 config.yaml 时落到 pydantic 默认值（2026-10-27 起为 27b）
        assert config.llm.model == "local-qwen3.8-27b"
        assert config.cache.enabled is True

    def test_config_property(self, temp_dir):
        config_file = temp_dir / "config.yaml"
        config_file.write_text(
            """
api:
  base_url: "https://api.example.com"
  api_key: "test-key"
"""
        )
        manager = ConfigManager(config_path=config_file)
        manager.load()  # Ensure config is loaded
        config_dict = manager.config
        assert config_dict["api"]["base_url"] == "https://api.example.com"

    def test_get_config_method(self, temp_dir):
        config_file = temp_dir / "config.yaml"
        config_file.write_text(
            """
api:
  base_url: "https://api.example.com"
"""
        )
        manager = ConfigManager(config_path=config_file)
        config = manager.get_config()
        assert config.api.base_url == "https://api.example.com"

    def test_config_with_missing_api_key_fails_closed(self, temp_dir):
        """空的 api.api_key 必须在 load() 就被拦下（改造方案 M5-3）。

        这条从前是 `test_config_with_missing_api_key_warning`——只打个 WARNING
        就放行，缺陷要等到运行期第一次发请求才暴露，且报错处离配置面很远。
        `ConfigValidator` 当时是全仓零引用的死代码，所以"看起来有校验"而实际不拦。
        """
        config_file = temp_dir / "config.yaml"
        config_file.write_text(
            """
api:
  base_url: "https://api.example.com"
  api_key: ""
"""
        )
        manager = ConfigManager(config_path=config_file)
        with pytest.raises(ConfigValidationError) as exc:
            manager.load()
        assert "API key is required" in str(exc.value)

    def test_config_offline_command_bypasses_credential_check(self, temp_dir):
        """validate=False 是离线命令（cache/config 子命令）的唯一出口，必须可用。"""
        config_file = temp_dir / "config.yaml"
        config_file.write_text(
            """
api:
  base_url: "https://api.example.com"
"""
        )
        manager = ConfigManager(config_path=config_file)
        config = manager.load(validate=False)
        assert config.api.base_url == "https://api.example.com"

    def test_set_nested_config_value(self, temp_dir):
        config_file = temp_dir / "config.yaml"
        config_file.write_text(
            """
api:
  base_url: "https://api.example.com"
  api_key: "test-key"
"""
        )
        manager = ConfigManager(config_path=config_file)
        manager.load()
        manager.set("cache.ttl", 3600)
        assert manager.get("cache.ttl") == 3600

    def test_load_config_with_all_sections(self, temp_dir):
        config_file = temp_dir / "config.yaml"
        config_file.write_text(
            """
api:
  base_url: "https://api.example.com"
  api_key: "test-key"
  timeout: 30
  retry: 3
llm:
  model: "gpt-4"
  api_key: "llm-key"
  base_url: "https://api.openai.com"
embedding:
  provider: "openai"
  model: "text-embedding-3-small"
clustering:
  algorithm: "hdbscan"
  min_cluster_size: 5
cache:
  enabled: true
  ttl: 86400
rules:
  builtin_enabled: true
output:
  format: "markdown"
  directory: "./output"
logging:
  level: "DEBUG"
"""
        )
        manager = ConfigManager(config_path=config_file)
        config = manager.load()

        assert config.api.base_url == "https://api.example.com"
        assert config.embedding.provider == "openai"
        assert config.clustering.algorithm == "hdbscan"
        assert config.cache.enabled is True
        assert config.rules.builtin_enabled is True
        assert config.output.format == "markdown"
        assert config.logging.level == "DEBUG"
