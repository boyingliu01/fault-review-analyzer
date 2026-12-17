"""Tests for ConfigValidator.

校验分两层，本文件只覆盖第一层（`ConfigValidator`）的职责：
pydantic 表达不了的**必填非空**与**跨字段一致性**。数值区间 / 枚举白名单属
`src/config/models.py`，这里用 `TestRangeChecksDelegateToPydantic` 一组契约
测试**钉死它不归本模块管**——防止有人把区间检查再加回校验器，形成第二处
`fail_under` 式双写（同一约束两处口径必然漂移）。
"""

from typing import Any

import pytest
from pydantic import ValidationError

from src.config.models import AppConfig
from src.config.validator import ConfigValidator

# 一份"能力全开"的合法 api 段，各用例在其上做单点破坏，
# 免得每个用例都要重复补齐无条件必填的三个字段而掩盖真正的测试点。
VALID_API: dict[str, Any] = {
    "base_url": "https://api.example.com",
    "api_key": "valid-api-key",
    "api_path_prefix": "/portal/ai-gateway/devspace/rpc/v3/work-item",
}


def _config(**sections: dict[str, Any]) -> dict[str, Any]:
    """拼一份配置 dict：api 段合法，LLM/向量通道未启用、缓存关闭。

    baseline 刻意取"只配了内部平台凭据"这一最小合法形态，让每个用例只破坏自己
    关心的那一处，不被 `cache.db_path` 之类的必填项干扰——那是 ConfigValidator
    看原始 dict、看不到 AppConfig 默认值的固有限制（生产侧由
    `ConfigManager._validated_dict()` 铺默认值消除，见 test_config.py）。
    """
    baseline: dict[str, Any] = {
        "api": dict(VALID_API),
        "llm": {},
        "embedding": {},
        "cache": {"enabled": False},
    }
    baseline.update(sections)
    return baseline


class TestConfigValidator:
    """整体形态与 api 段：必填非空 + URL/前缀格式的无条件强制。"""

    @pytest.fixture
    def validator(self):
        """Create a ConfigValidator instance."""
        return ConfigValidator()

    # ------------------------------------------------------------------
    # 整体
    # ------------------------------------------------------------------
    def test_validate_valid_config(self, validator):
        """全能力开启的完整配置应当零错误。"""
        config = {
            "api": VALID_API,
            "llm": {
                "provider": "volcengine",
                "model": "doubao-seed-1-8",
                "api_key": "valid-llm-key",
                "temperature": 0.1,
                "max_tokens": 4096,
                "base_url": "https://ark.example.com/api/v3",
            },
            "embedding": {
                "provider": "volcengine",
                "model": "doubao-embedding-vision",
                "api_key": "valid-embedding-key",
                "base_url": "https://ark.example.com/api/v3",
                "batch_size": 100,
            },
            "cache": {
                "enabled": True,
                "ttl": 86400,
                "storage": "sqlite",
                "db_path": "./data/cache/cache.db",
            },
        }
        is_valid, errors = validator.validate_dict(config)
        assert is_valid is True
        assert errors == []

    def test_minimal_offline_config_is_valid(self, validator):
        """只用规则引擎的最小配置：有内部平台凭据、不启用 LLM 与向量通道。

        这是"纯规则模式/离线模式"的合法形态。校验器若把可选能力当硬要求，
        这条就会挂——也正是它过去一直没被接进 load() 的原因。
        """
        config = {
            "api": VALID_API,
            "llm": {"api_key": ""},
            "embedding": {"api_key": ""},
            "cache": {"enabled": False},
        }
        is_valid, errors = validator.validate_dict(config)
        assert is_valid is True, errors

    # ------------------------------------------------------------------
    # api 段：无条件强制
    # ------------------------------------------------------------------
    def test_validate_empty_api_config(self, validator):
        """空 api 段应一次性报全三个必填项。"""
        config: dict[str, Any] = {"api": {}}
        is_valid, errors = validator.validate_dict(config)
        assert is_valid is False
        assert any("API base URL is required" in err for err in errors)
        assert any("API key is required" in err for err in errors)
        assert any("API path prefix is required" in err for err in errors)

    @pytest.mark.parametrize("bad_value", ["", "   ", None])
    def test_api_key_blank_variants_rejected(self, validator, bad_value):
        """None / 空串 / 纯空白都算未配置（.env 里写 `DEVCLOUD_TOKEN=` 就是这种）。"""
        config = _config()
        config["api"]["api_key"] = bad_value
        is_valid, errors = validator.validate_dict(config)
        assert is_valid is False
        assert any("API key is required" in err for err in errors)

    def test_validate_invalid_api_url(self, validator):
        config = _config()
        config["api"]["base_url"] = "not-a-valid-url"
        is_valid, errors = validator.validate_dict(config)
        assert is_valid is False
        assert any("API base URL must start with" in err for err in errors)

    def test_validate_invalid_api_path_prefix(self, validator):
        config = _config()
        config["api"]["api_path_prefix"] = "invalid/no-leading-slash"
        is_valid, errors = validator.validate_dict(config)
        assert is_valid is False
        assert any("API path prefix must start with" in err for err in errors)


class TestConfigValidatorOptionalChannels:
    """llm / embedding 段：可选能力按"是否启用"分段校验。"""

    @pytest.fixture
    def validator(self):
        """Create a ConfigValidator instance."""
        return ConfigValidator()

    # ------------------------------------------------------------------
    # llm 段：可选能力
    # ------------------------------------------------------------------
    def test_llm_disabled_ignores_everything(self, validator):
        """api_key 留空 = 显式不使用 LLM，段内其他值再怎么离谱都不报错。"""
        config = _config(llm={"api_key": "", "model": "", "base_url": "garbage"})
        is_valid, errors = validator.validate_dict(config)
        assert is_valid is True, errors

    def test_validate_llm_missing_fields(self, validator):
        """启用 LLM 后 model 必填。"""
        config = _config(llm={"provider": "any-custom-name", "api_key": "k"})
        is_valid, errors = validator.validate_dict(config)
        assert is_valid is False
        assert any("LLM model is required" in err for err in errors)

    def test_llm_key_without_base_url_is_rejected(self, validator):
        """有 key 无 base_url 会静默回落公网 OpenAI —— 必须拦。

        泄漏面是内部生产故障载荷（真实客户名 / 内部用户 ID / 源码 diff /
        截图 OCR），与 src/analyzer/llm_provider.py 的 fail-closed 同源。
        """
        config = _config(llm={"provider": "volcengine", "model": "m", "api_key": "k"})
        is_valid, errors = validator.validate_dict(config)
        assert is_valid is False
        assert any("LLM base URL is required" in err for err in errors)

    def test_validate_invalid_llm_base_url(self, validator):
        config = _config(
            llm={"provider": "openai", "model": "gpt-4", "api_key": "k", "base_url": "ftp://x"}
        )
        is_valid, errors = validator.validate_dict(config)
        assert is_valid is False
        assert any("LLM base URL must start with" in err for err in errors)

    def test_llm_provider_field_is_gone(self, validator):
        """#28：`llm.provider` 已从 `LLMConfig` 删除，校验器自然也不再管它。

        原先本位置是 `test_llm_provider_name_is_free_form`——它断言"provider 不参与
        必填检查、非白名单值归 models 层"。那条用例的存在前提就是字段还在；字段既已
        删除（A/B 二选一里选了 B），留着它会让人以为还有个 provider 需要校验。

        反向锁：配置里再写 `llm.provider` 也不该报错（pydantic 默认 ignore extra，
        手改文档残留不会把服务拦在门外），但它**不产生任何行为**——这正是删除的理由。
        """
        from src.config.models import LLMConfig

        assert not hasattr(LLMConfig(), "provider")

        config = _config(
            llm={
                "provider": "totally-unknown-vendor",  # 残留字段：被静默忽略
                "model": "m",
                "api_key": "k",
                "base_url": "https://internal.example.com/v1",
            }
        )
        llm_errors = validator._validate_llm_config_dict(config["llm"])
        assert llm_errors == []

    # ------------------------------------------------------------------
    # embedding 段：可选能力
    # ------------------------------------------------------------------
    def test_embedding_channel_disabled_is_valid(self, validator):
        """provider 非 local 且 api_key 为空 = 不走向量通道，合法。"""
        config = _config(embedding={"provider": "openai", "model": "", "api_key": ""})
        is_valid, errors = validator.validate_dict(config)
        assert is_valid is True, errors

    def test_local_embedding_no_api_key(self, validator):
        """local provider 不需要 api_key（本地跑 sentence-transformers）。"""
        config = {"provider": "local", "model": "local-model", "batch_size": 100}
        embedding_errors = validator._validate_embedding_config_dict(config)
        assert not any("Embedding" in err for err in embedding_errors)

    def test_local_embedding_requires_model(self, validator):
        """local 也算启用向量通道，model 必填。"""
        config = _config(embedding={"provider": "local", "model": ""})
        is_valid, errors = validator.validate_dict(config)
        assert is_valid is False
        assert any("Embedding model is required" in err for err in errors)

    def test_remote_embedding_requires_model(self, validator):
        config = _config(embedding={"provider": "volcengine", "model": "", "api_key": "k"})
        is_valid, errors = validator.validate_dict(config)
        assert is_valid is False
        assert any("Embedding model is required" in err for err in errors)

    def test_validate_invalid_embedding_base_url(self, validator):
        config = _config(
            embedding={
                "provider": "volcengine",
                "model": "m",
                "api_key": "k",
                "base_url": "not-a-valid-url",
            }
        )
        is_valid, errors = validator.validate_dict(config)
        assert is_valid is False
        assert any("Embedding base URL must start with" in err for err in errors)

    def test_embedding_base_url_optional(self, validator):
        """base_url 留空 = 走 provider SDK 默认端点，与 LLM 不同，不强制。"""
        config = _config(embedding={"provider": "volcengine", "model": "m", "api_key": "k"})
        embedding_errors = validator._validate_embedding_config_dict(config["embedding"])
        assert embedding_errors == []


class TestConfigValidatorCacheAndErrors:
    """cache 段必填项 + 多错误一次性上报。"""

    @pytest.fixture
    def validator(self):
        """Create a ConfigValidator instance."""
        return ConfigValidator()

    # ------------------------------------------------------------------
    # cache 段
    # ------------------------------------------------------------------
    def test_disabled_cache_needs_nothing(self, validator):
        config = _config(embedding={}, llm={}, cache={"enabled": False, "storage": "sqlite"})
        cache_errors = validator._validate_cache_config_dict(config["cache"])
        assert cache_errors == []

    def test_validate_missing_cache_db_path(self, validator):
        config = _config(cache={"storage": "sqlite", "db_path": ""})
        cache_errors = validator._validate_cache_config_dict(config["cache"])
        assert any("Cache database path is required" in err for err in cache_errors)

    def test_validate_memory_cache_no_db_path(self, validator):
        config = _config(cache={"storage": "memory", "db_path": ""})
        cache_errors = validator._validate_cache_config_dict(config["cache"])
        assert not any("Cache database path is required" in err for err in cache_errors)

    # ------------------------------------------------------------------
    # 多错误一次性上报
    # ------------------------------------------------------------------
    def test_validate_multiple_errors(self, validator):
        """一次报全，不是只报第一条——反复试错式配系统是纯浪费。"""
        config = _config(
            llm={"api_key": "k", "model": "m"},
            embedding={"api_key": "k"},
            cache={"enabled": True},
        )
        config["api"] = {"base_url": "https://api.example.com"}
        is_valid, errors = validator.validate_dict(config)
        assert is_valid is False
        # api 缺 key/前缀 + llm 缺 base_url + cache 缺 db_path
        assert len(errors) >= 4, errors

    def test_disabled_cache_needs_nothing_when_path_missing(self, validator):
        config = _config(cache={"enabled": False, "storage": "sqlite", "db_path": ""})
        is_valid, errors = validator.validate_dict(config)
        assert is_valid is True, errors


class TestRangeChecksDelegateToPydantic:
    """契约测试：区间 / 枚举白名单**不**由 ConfigValidator 负责。

    每条都同时断言两件事：校验器闭嘴、pydantic 报错。只有第二层在管，
    才不会出现"改了 models 忘了 validator"的漂移。
    """

    @pytest.fixture
    def validator(self):
        return ConfigValidator()

    @pytest.mark.parametrize(
        "section,field,bad_value",
        [
            ("api", "timeout", -1),
            ("api", "retry", -2),
            ("llm", "temperature", 1.5),
            ("llm", "max_tokens", -1),
            ("embedding", "batch_size", 0),
            ("embedding", "provider", "invalid-provider"),
            ("cache", "ttl", -100),
            ("cache", "storage", "invalid-storage"),
        ],
    )
    def test_validator_stays_silent_on_ranges(self, validator, section, field, bad_value):
        """越界/非法枚举值，ConfigValidator 一律不加意见。"""
        config = _config()
        config[section][field] = bad_value
        _is_valid, errors = validator.validate_dict(config)
        assert errors == [], f"{section}.{field} 的区间/枚举不该由 validator 报: {errors}"

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"api": {"timeout": -1}},
            {"api": {"retry": -2}},
            {"llm": {"temperature": 1.5}},
            {"llm": {"max_tokens": -1}},
            {"embedding": {"batch_size": 0}},
            {"embedding": {"provider": "invalid-provider"}},
            {"cache": {"ttl": -100}},
            {"cache": {"storage": "invalid-storage"}},
        ],
    )
    def test_pydantic_is_the_one_that_rejects(self, kwargs):
        """而 AppConfig 确实会拒掉——证明约束没丢，只是换了地方。"""
        with pytest.raises(ValidationError):
            AppConfig(**kwargs)
