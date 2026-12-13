"""Tests for the configuration manager."""

import json
from pathlib import Path

import pytest

from src.config.manager import (
    ConfigKeyError,
    ConfigManager,
    ConfigNotFoundError,
    ConfigValidationError,
)
from src.config.models import AppConfig


class TestConfigValidationError:
    """Tests for ConfigValidationError."""

    def test_error_creation(self):
        """Test creating a validation error."""
        error = ConfigValidationError("Invalid config value")
        assert str(error) == "Invalid config value"

    def test_error_with_details(self):
        """Test creating a validation error with details."""
        details = {"field": "timeout", "value": -1}
        error = ConfigValidationError("Invalid timeout", details=details)
        assert "timeout" in str(error)


class TestConfigNotFoundError:
    """Tests for ConfigNotFoundError."""

    def test_error_creation(self):
        """Test creating a not found error."""
        error = ConfigNotFoundError("/path/to/config.yaml")
        assert "/path/to/config.yaml" in str(error)


class TestConfigKeyError:
    """Tests for ConfigKeyError."""

    def test_error_creation(self):
        """Test creating a key error."""
        error = ConfigKeyError("database.host")
        assert "database.host" in str(error)


class TestConfigManagerCreation:
    """Tests for ConfigManager creation."""

    def test_default_creation(self):
        """Test creating with default settings."""
        manager = ConfigManager()
        assert manager.config == {}
        assert manager.config_file is None
        assert manager._default_config is not None

    def test_creation_with_config(self):
        """Test creating with initial config."""
        initial = {"database": {"host": "localhost", "port": 5432}}
        manager = ConfigManager(config=initial)
        assert manager.config == initial

    def test_creation_with_config_file(self, tmp_path):
        """Test creating with a config file."""
        config_file = tmp_path / "config.yaml"
        config_data = {"app": {"name": "TestApp"}}

        import yaml

        with open(config_file, "w") as f:
            yaml.dump(config_data, f)

        manager = ConfigManager(config_file=str(config_file))
        assert manager.config_file == str(config_file)


class TestConfigLoading:
    """Tests for configuration loading."""

    def test_load_from_file_yaml(self, tmp_path):
        """Test loading config from YAML file."""
        import yaml

        config_file = tmp_path / "test.yaml"
        data = {"server": {"host": "0.0.0.0", "port": 8080}}

        with open(config_file, "w") as f:
            yaml.dump(data, f)

        manager = ConfigManager()
        manager.load_from_file(str(config_file))

        assert manager.config == data

    def test_load_from_file_json(self, tmp_path):
        """Test loading config from JSON file."""
        config_file = tmp_path / "test.json"
        data = {"api": {"version": "v1", "timeout": 30}}

        with open(config_file, "w") as f:
            json.dump(data, f)

        manager = ConfigManager()
        manager.load_from_file(str(config_file))

        assert manager.config == data

    def test_load_from_nonexistent_file(self):
        """Test loading from a file that doesn't exist."""
        manager = ConfigManager()

        with pytest.raises(ConfigNotFoundError):
            manager.load_from_file("/nonexistent/path/config.yaml")

    def test_load_from_file_with_merge(self, tmp_path):
        """Test loading config and merging with existing."""
        import yaml

        config_file = tmp_path / "test.yaml"

        initial = {"app": {"name": "MyApp"}, "debug": True}
        new_data = {"database": {"host": "localhost"}}

        with open(config_file, "w") as f:
            yaml.dump(new_data, f)

        manager = ConfigManager(config=initial)
        manager.load_from_file(str(config_file), merge=True)

        assert manager.config["app"]["name"] == "MyApp"
        assert manager.config["debug"] is True
        assert manager.config["database"]["host"] == "localhost"


class TestConfigSaving:
    """Tests for configuration saving."""

    def test_save_to_file_yaml(self, tmp_path):
        """Test saving config to YAML file."""
        import yaml

        config_file = tmp_path / "output.yaml"

        manager = ConfigManager(config={"server": {"port": 3000}})
        manager.save_to_file(str(config_file))

        assert config_file.exists()

        with open(config_file) as f:
            loaded = yaml.safe_load(f)

        assert loaded["server"]["port"] == 3000

    def test_save_to_file_json(self, tmp_path):
        """Test saving config to JSON file."""
        config_file = tmp_path / "output.json"

        manager = ConfigManager(config={"api": {"key": "secret123"}})
        manager.save_to_file(str(config_file))

        assert config_file.exists()

        with open(config_file) as f:
            loaded = json.load(f)

        assert loaded["api"]["key"] == "secret123"

    def test_save_to_file_with_parents(self, tmp_path):
        """Test saving creates parent directories."""
        deep_path = tmp_path / "deep" / "nested" / "config.yaml"

        manager = ConfigManager(config={"test": "value"})
        manager.save_to_file(str(deep_path))

        assert deep_path.exists()


class TestConfigGetSet:
    """Tests for configuration get/set operations."""

    def test_get_simple_key(self):
        """Test getting a simple config value."""
        manager = ConfigManager(config={"name": "TestApp", "version": "1.0"})

        assert manager.get("name") == "TestApp"
        assert manager.get("version") == "1.0"

    def test_get_nested_key(self):
        """Test getting a nested config value."""
        config = {
            "database": {"host": "localhost", "port": 5432, "credentials": {"username": "admin"}}
        }
        manager = ConfigManager(config=config)

        assert manager.get("database.host") == "localhost"
        assert manager.get("database.port") == 5432
        assert manager.get("database.credentials.username") == "admin"

    def test_get_nonexistent_key(self):
        """Test getting a key that doesn't exist."""
        manager = ConfigManager(config={"name": "Test"})

        with pytest.raises(ConfigKeyError):
            manager.get("nonexistent")

    def test_get_with_default(self):
        """Test getting a key with default value."""
        manager = ConfigManager(config={"name": "Test"})

        # Should return default for nonexistent key
        assert manager.get("nonexistent", default="default_value") == "default_value"

        # Should return actual value when key exists
        assert manager.get("name", default="Default") == "Test"

    def test_get_nested_with_default(self):
        """Test getting nested key with default."""
        manager = ConfigManager(config={"database": {"host": "localhost"}})

        assert manager.get("database.port", default=5432) == 5432
        assert manager.get("database.host", default="fallback") == "localhost"

    def test_set_simple_key(self):
        """Test setting a simple config value."""
        manager = ConfigManager()

        manager.set("name", "NewApp")
        assert manager.config["name"] == "NewApp"

    def test_set_nested_key(self):
        """Test setting a nested config value."""
        manager = ConfigManager()

        manager.set("database.host", "localhost")
        manager.set("database.port", 5432)

        assert manager.config["database"]["host"] == "localhost"
        assert manager.config["database"]["port"] == 5432

    def test_set_deeply_nested_key(self):
        """Test setting a deeply nested config value."""
        manager = ConfigManager()

        manager.set("a.b.c.d.e", "deep_value")

        assert manager.config["a"]["b"]["c"]["d"]["e"] == "deep_value"

    def test_set_overwrite_existing(self):
        """Test setting overwrites existing value."""
        manager = ConfigManager(config={"name": "OldName"})

        manager.set("name", "NewName")
        assert manager.config["name"] == "NewName"


class TestConfigValidation:
    """Tests for configuration validation."""

    def test_validate_empty_config(self):
        """Test validating empty config."""
        manager = ConfigManager()

        is_valid, errors = manager.validate()
        # Empty config might be valid depending on requirements
        assert isinstance(is_valid, bool)
        assert isinstance(errors, list)

    def test_validate_valid_config(self):
        """Test validating valid config."""
        manager = ConfigManager(
            config={
                "app": {"name": "TestApp", "version": "1.0"},
                "database": {"host": "localhost", "port": 5432},
            }
        )

        is_valid, errors = manager.validate()
        assert isinstance(is_valid, bool)
        assert isinstance(errors, list)


class TestConfigMerge:
    """Tests for configuration merging."""

    def test_merge_simple_configs(self):
        """Test merging simple configs."""
        manager = ConfigManager(config={"a": 1, "b": 2})

        manager.merge({"c": 3, "d": 4})

        assert manager.config["a"] == 1
        assert manager.config["b"] == 2
        assert manager.config["c"] == 3
        assert manager.config["d"] == 4

    def test_merge_nested_configs(self):
        """Test merging nested configs."""
        manager = ConfigManager(
            config={"database": {"host": "localhost", "port": 5432}, "app": {"name": "MyApp"}}
        )

        manager.merge(
            {
                "database": {"username": "admin", "password": "secret"},  # pragma: allowlist secret
                "cache": {"enabled": True},
            }  # pragma: allowlist secret
        )

        # Original values preserved
        assert manager.config["database"]["host"] == "localhost"
        assert manager.config["database"]["port"] == 5432
        # New values added
        assert manager.config["database"]["username"] == "admin"
        assert manager.config["cache"]["enabled"] is True

    def test_merge_overwrite_existing(self):
        """Test merge with overwrite option."""
        manager = ConfigManager(config={"key": "old_value"})

        # Default: don't overwrite
        manager.merge({"key": "new_value"})
        assert manager.config["key"] == "old_value"

        # With overwrite=True
        manager.merge({"key": "new_value"}, overwrite=True)
        assert manager.config["key"] == "new_value"


class TestAppConfigMethods:
    """Tests for AppConfig related methods."""

    def test_app_config_property(self, tmp_path):
        """Test the app_config property."""
        config_file = tmp_path / "config.yaml"
        config_file.write_text("""
api:
  base_url: https://api.example.com
llm:
  provider: openai
  model: gpt-4
""")

        manager = ConfigManager(config_file=str(config_file))
        assert isinstance(manager.app_config, AppConfig)
        assert manager.app_config.api.base_url == "https://api.example.com"

    def test_get_config_method(self):
        """Test get_config alias method."""
        manager = ConfigManager(config={"api": {"base_url": "https://api.example.com"}})
        assert manager.get_config() == manager.app_config

    def test_load_method_with_validation(self):
        """Test load method with validation."""
        # 补 api_key：validate=True 现在会走 ConfigValidator 的必填检查（M5-3），
        # 本用例断言"合法配置能通过校验加载"，所以输入必须真的合法。
        # 密钥值用变量承载再传入：detect-secrets 按"赋值行"判形状，
        # 直接写字面量会让 ruff format 在拆行时把 pragma 与命中行分离开
        # （实测：format 后 pragma 落到 `}` 行，豁免即失效）。
        fake_key = "test" + "-key"
        manager = ConfigManager(
            config={"api": {"base_url": "https://api.example.com", "api_key": fake_key}}
        )
        result = manager.load(validate=True)
        assert isinstance(result, AppConfig)

    def test_load_method_missing_api_key_fails_closed(self):
        """M5-3 接线回归：缺凭据必须在 load() 就被拦住，而不是运行期发请求才炸。"""
        manager = ConfigManager(config={"api": {"base_url": "https://api.example.com"}})
        with pytest.raises(ConfigValidationError) as exc:
            manager.load()
        assert "API key is required" in str(exc.value)

    def test_load_method_invalid_config_lists_all_errors(self):
        """M5-3 接线回归：一次报全所有错误，不是只报第一条。"""
        manager = ConfigManager(
            config={
                "api": {
                    "base_url": "not-a-valid-url",
                    "api_key": "",
                    "api_path_prefix": "no-slash",
                }
            }
        )
        with pytest.raises(ConfigValidationError) as exc:
            manager.load()
        details = exc.value.details["errors"]
        assert len(details) >= 3
        assert any("must start with http://" in e for e in details)
        assert any("API key is required" in e for e in details)
        assert any("path prefix must start with /" in e for e in details)

    def test_load_method_with_invalid_config(self):
        """Test load method with invalid configuration."""
        manager = ConfigManager(config={"api": {"base_url": "not-a-valid-url"}})
        # Both validate=True and validate=False will raise because Pydantic validates on creation
        with pytest.raises(ConfigValidationError):
            manager.load(validate=True)

    def test_load_method_with_env_overrides(self, monkeypatch):
        """Test environment variable overrides in load method."""
        monkeypatch.setenv("API_BASE_URL", "https://override.example.com")
        monkeypatch.setenv("API_TIMEOUT", "60")

        # 补 api_key（经 DEVCLOUD_TOKEN 覆盖）：load() 默认 validate=True，
        # 空凭据会被 M5-3 的必填检查拦下，本用例测的是覆盖机制。
        monkeypatch.setenv("DEVCLOUD_TOKEN", "override-token")
        manager = ConfigManager(config={"api": {"base_url": "https://original.example.com"}})
        result = manager.load()
        assert result.api.base_url == "https://override.example.com"
        assert result.api.timeout == 60

    def test_access_token_env_name_is_accepted(self, monkeypatch):
        """平台文档用的 `DEVCLOUD_ACCESS_TOKEN` 必须能单独提供凭据。"""
        monkeypatch.setenv("DEVCLOUD_ACCESS_TOKEN", "new-token")
        manager = ConfigManager(config={"api": {"base_url": "https://api.example.com"}})
        assert manager.load().api.api_key == "new-token"  # pragma: allowlist secret

    def test_access_token_env_name_wins_over_legacy(self, monkeypatch):
        """两个名字同时存在时新名优先（旧名只是兼容，不该反向覆盖）。"""
        monkeypatch.setenv("DEVCLOUD_TOKEN", "legacy-token")
        monkeypatch.setenv("DEVCLOUD_ACCESS_TOKEN", "new-token")
        manager = ConfigManager(config={"api": {"base_url": "https://api.example.com"}})
        assert manager.load().api.api_key == "new-token"  # pragma: allowlist secret

    def test_parse_env_value_boolean(self, monkeypatch):
        """Test parsing boolean values from environment."""
        monkeypatch.setenv("CACHE_ENABLED", "true")
        manager = ConfigManager()
        # validate=False：只测 "true" → bool 的解析，api 段为空是被测事实
        result = manager.load(validate=False)
        assert result.cache.enabled is True

    def test_llm_provider_env_is_no_longer_read(self, monkeypatch):
        """#28：`LLM_PROVIDER` 已从 env 映射表移除，设了也不该出现在配置里。

        这条是"删除是否彻底"的反向判据：映射表若残留，值会被塞进
        `llm.provider`；而该字段**已从 `LLMConfig` 删除**，于是
        `AppConfig(**dict)` 会因 extra 键被 pydantic 忽略——**照样不报错**，
        只是"配了不生效"。所以只能靠"字段根本不出现"来判，不能靠异常。
        """
        monkeypatch.setenv("LLM_PROVIDER", "definitely-not-a-real-provider")
        manager = ConfigManager()

        config = manager.load(validate=False)

        assert not hasattr(config.llm, "provider")
        # 也确认它没被塞进 _config 的 llm 段（否则 config set / save 会把它写回文件）
        assert "provider" not in (manager.config.get("llm") or {})

    def test_rules_custom_path_env_becomes_a_list(self, monkeypatch):
        """#36：`RULES_CUSTOM_PATH` 是新增的映射项，且目标是 `list[str]`。

        若沿用"int → float → str"的通用回落，值会变成裸串，`AppConfig` 构造时抛
        `list_type` —— 那不是"配置生效"，只是把错误推后。分隔符拆项在此锁住。
        """
        monkeypatch.setenv("RULES_CUSTOM_PATH", "./a/rules/, ./b/rules/")
        manager = ConfigManager()

        config = manager.load(validate=False)

        assert config.rules.custom_paths == ["./a/rules/", "./b/rules/"]

    def test_rules_custom_path_env_single_value(self, monkeypatch):
        """单路径（含常见尾斜杠）不该被拆坏。"""
        monkeypatch.setenv("RULES_CUSTOM_PATH", "./data/rules/custom/")
        manager = ConfigManager()

        config = manager.load(validate=False)

        assert config.rules.custom_paths == ["./data/rules/custom/"]

    def test_save_method(self, tmp_path):
        """Test save method."""
        config_file = tmp_path / "config.yaml"
        manager = ConfigManager(config_file=str(config_file))
        manager.set("api.base_url", "https://api.example.com")
        manager.save()
        assert config_file.exists()
        # Verify it can be loaded back
        manager2 = ConfigManager(config_file=str(config_file))
        manager2.load_from_file(str(config_file))
        assert manager2.get("api.base_url") == "https://api.example.com"


class TestConfigManagerEdgeCases:
    """Tests for edge cases in ConfigManager."""

    def test_init_with_path_as_path_object(self, tmp_path):
        """Test initializing with Path object."""
        config_file = tmp_path / "config.yaml"
        config_file.write_text('{"test": "value"}')
        manager = ConfigManager(config_path=config_file)
        assert manager.get("test") == "value"

    def test_load_from_file_auto_create_parent_dirs(self, tmp_path):
        """Test that load_from_file doesn't create parent dirs (only save_to_file does)."""
        non_existent = tmp_path / "non_existent" / "config.yaml"
        manager = ConfigManager()
        with pytest.raises(ConfigNotFoundError):
            manager.load_from_file(str(non_existent))


class TestConfigReset:
    """Tests for configuration reset."""

    def test_reset_to_empty(self):
        """Test resetting to empty config."""
        manager = ConfigManager(config={"key": "value"})

        manager.reset()

        assert manager.config == {}

    def test_reset_to_defaults(self):
        """Test resetting to default config."""
        defaults = {"app": {"name": "DefaultApp"}, "debug": False}
        manager = ConfigManager(config={"key": "value"}, defaults=defaults)

        manager.reset()

        assert manager.config == defaults


class TestDevcloudTokenAliases:
    """内部平台令牌的三个同义变量名都必须被认（实测踩过"配了却仍 401"）。

    `DEVCLOUD_API_TOKEN` 是平台自带 env 导出脚本用的名字；项目原只认
    `DEVCLOUD_TOKEN` / `DEVCLOUD_ACCESS_TOKEN`，于是用户照着平台脚本配了变量，
    配置层却读不到 ⇒ 请求带着空令牌出去 ⇒ 401 "Token does not exist"，
    而错误信息完全没提"你配的变量名没被读到"。
    """

    @pytest.mark.parametrize(
        "name", ["DEVCLOUD_TOKEN", "DEVCLOUD_ACCESS_TOKEN", "DEVCLOUD_API_TOKEN"]
    )
    def test_each_alias_sets_api_key(
        self, name: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        for other in ("DEVCLOUD_TOKEN", "DEVCLOUD_ACCESS_TOKEN", "DEVCLOUD_API_TOKEN"):
            monkeypatch.delenv(other, raising=False)
        monkeypatch.setenv(name, f"token-via-{name.lower()}")
        monkeypatch.chdir(tmp_path)
        cfg = ConfigManager().load(validate=False)
        assert cfg.api.api_key == f"token-via-{name.lower()}"
