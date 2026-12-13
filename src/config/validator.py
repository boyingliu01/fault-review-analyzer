"""Configuration validator module.

职责边界（2026-09-14 接入 `ConfigManager.load()` 时明确，改造方案 M5-3）：

- **数值区间与枚举白名单由 `src/config/models.py` 负责**——`Field(ge=/le=)` 与
  `field_validator` 已覆盖 timeout/retry/temperature/max_tokens/batch_size/ttl/
  provider/algorithm/metric/storage/format/logging level。本模块**不重复实现**，
  否则同一约束两处口径会漂移（这正是此前 `fail_under` 双写的教训）。
- 本模块只管 pydantic **表达不了**的两类约束：
  1. **必填非空**——凭据与 URL 的默认值是空串，pydantic 允许通过，缺陷要等到运行期
     发请求才暴露（M5-1 "缺 key 静默假成功" 那一类）；
  2. **跨字段一致性**——配了 `api_key` 却没配 `base_url` 会静默回落公网 OpenAI，
     与 `src/analyzer/llm_provider.py` 的 fail-closed 同源，提前到配置期拦截。
- **按"能力是否启用"分段生效**：LLM 与 embedding 向量通道都是可选能力（`api_key`
  留空 = 显式不使用，pipeline 侧 `if emb_config.api_key` 同口径）。若不分级就把
  可选能力校验成硬要求，`load()` 会把"纯规则模式/离线模式"判成配置非法——这也是
  本校验器过去一直没被接进 `load()` 的真实原因。
- 🔴 **本模块不打任何日志**（#35）。校验失败**只**经返回的 `errors` 列表上抛，
  由 `ConfigValidationError.errors` 交给渲染层（CLI 的 `load_config_or_exit` 逐行
  彩色打印）。

为什么"不打日志"是正确的选择，而不是省事：`ConfigManager.load()` 的调用点在
`src/cli/config_entry.py` 里**排在 `setup_logging()` 之前**——而且这个顺序不能改，
它是 #12 的有意选择（日志装配必须看见 `-c` 指定的那份配置，否则 `-c 别的配置`
跑分析时仍按默认级别输出）。两个约束同时成立时，"校验期间的日志"必然落在装配之前，
于是它不受 `LOG_LEVEL` / `LOG_FORMAT` 约束：生产配了 JSON 形态，那几条仍是彩色
console 行。校验器自己闭嘴，这个矛盾就不存在了——错误信息一个字都没少，只是改走
`errors` 这条本来就存在、且渲染得更完整的通路（逐项清单 vs 一句
`failed with N errors` 的计数）。判据见
`tests/config/test_validator_silence.py`。
"""

from __future__ import annotations

from typing import Any


def _blank(value: Any) -> bool:
    """空值判定：None / 空串 / 纯空白都算未配置。"""
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    return False


class ConfigValidator:
    """Validates application configuration from raw dict data."""

    def validate_dict(self, config_dict: dict[str, Any]) -> tuple[bool, list[str]]:
        """Validate the complete configuration from a dictionary.

        本方法**不写日志**（#35）：配置错误一律经返回值传给调用方，由
        `ConfigValidationError.errors` 交给渲染层。见模块 docstring 说明。

        Args:
            config_dict: Configuration dictionary to validate

        Returns:
            tuple[bool, list[str]]: (is_valid, errors)
        """
        errors: list[str] = []

        errors.extend(self._validate_api_config_dict(config_dict.get("api") or {}))
        errors.extend(self._validate_llm_config_dict(config_dict.get("llm") or {}))
        errors.extend(self._validate_embedding_config_dict(config_dict.get("embedding") or {}))
        errors.extend(self._validate_cache_config_dict(config_dict.get("cache") or {}))

        return len(errors) == 0, errors

    def _require_prefixed(
        self,
        value: Any,
        *,
        blank_msg: str,
        prefix: tuple[str, ...],
        prefix_msg: str,
    ) -> list[str]:
        """ "必填 + 必须以给定前缀之一开头"的通用检查，返回错误列表（空表示通过）。"""
        if _blank(value):
            return [blank_msg]
        if not str(value).startswith(prefix):
            return [prefix_msg]
        return []

    def _validate_api_config_dict(self, api_config: dict[str, Any]) -> list[str]:
        """Validate API configuration from dict.

        API 段**无条件强制**：拉不到故障数据时，下游所有分析都是空的，没有
        "合法的未配置状态"。
        Args:
            api_config: API configuration dictionary

        Returns:
            List of validation errors
        """
        errors: list[str] = []

        errors.extend(
            self._require_prefixed(
                api_config.get("base_url", ""),
                blank_msg=(
                    "API base URL is required "
                    "(设置 API_BASE_URL 环境变量或 config.yaml 的 api.base_url)"
                ),
                prefix=("http://", "https://"),
                prefix_msg="API base URL must start with http:// or https://",
            )
        )

        if _blank(api_config.get("api_key", "")):
            errors.append(
                "API key is required (设置 DEVCLOUD_ACCESS_TOKEN 环境变量，"
                "兼容旧名 DEVCLOUD_TOKEN；不配则无法访问内部平台)"
            )

        errors.extend(
            self._require_prefixed(
                api_config.get("api_path_prefix", ""),
                blank_msg="API path prefix is required",
                prefix=("/",),
                prefix_msg="API path prefix must start with /",
            )
        )

        # timeout / retry 的区间约束由 models.APIConfig 的 Field(ge=/le=) 保证
        return errors

    def _validate_llm_config_dict(self, llm_config: dict[str, Any]) -> list[str]:
        """Validate LLM configuration from dict.

        LLM 是可选能力：`api_key` 留空即"显式不使用 LLM"（降级为纯规则模式），
        属合法配置，不得报错。启用后才检查 model 与 base_url。
        Args:
            llm_config: LLM configuration dictionary

        Returns:
            List of validation errors
        """
        if _blank(llm_config.get("api_key", "")):
            return []

        errors: list[str] = []

        if _blank(llm_config.get("model", "")):
            errors.append("LLM model is required when llm.api_key is set")

        base_url = llm_config.get("base_url", "")
        if _blank(base_url):
            # 与 llm_provider.py 的 fail-closed 同源：有 key 无 base_url 会静默回落
            # 公网 OpenAI，把内部生产故障载荷（客户名/内部 ID/源码 diff/截图 OCR）送出去。
            errors.append(
                "LLM base URL is required when llm.api_key is set "
                "(拒绝静默回落公网 OpenAI；不使用 LLM 请清空 llm.api_key)"
            )
        elif not base_url.startswith(("http://", "https://")):
            errors.append("LLM base URL must start with http:// or https://")

        # temperature / max_tokens 区间由 models.LLMConfig 保证
        return errors

    def _validate_embedding_config_dict(self, embedding_config: dict[str, Any]) -> list[str]:
        """Validate embedding configuration from dict.

        向量通道是可选能力，启用条件与 pipeline 一致：`api_key` 非空（远程
        embedding）**或** `provider == "local"`（本地 sentence-transformers）。
        两者都不满足 = 规范匹配退化为关键词 + LLM，属合法配置。
        Args:
            embedding_config: Embedding configuration dictionary

        Returns:
            List of validation errors
        """
        provider = embedding_config.get("provider", "openai")
        uses_vector_channel = provider == "local" or not _blank(embedding_config.get("api_key", ""))
        if not uses_vector_channel:
            return []

        errors: list[str] = []

        if _blank(embedding_config.get("model", "")):
            errors.append("Embedding model is required when the vector channel is enabled")

        # 与 API 段不同：base_url 是**可选项**，只在填了之后才校验前缀
        base_url = embedding_config.get("base_url", "")
        if self._has_bad_prefix(base_url, ("http://", "https://")):
            errors.append("Embedding base URL must start with http:// or https://")

        # provider 白名单 / batch_size 区间由 models.EmbeddingConfig 保证
        return errors

    def _has_bad_prefix(self, value: Any, prefix: tuple[str, ...]) -> bool:
        """ "有值但不以给定前缀开头"——给可选字段用（空值视为合法）。"""
        return not _blank(value) and not str(value).startswith(prefix)

    def _validate_cache_config_dict(self, cache_config: dict[str, Any]) -> list[str]:
        """Validate cache configuration from dict.

        仅缓存启用时需要落盘路径；`enabled=false` 或 `storage=memory` 无需 db_path。
        Args:
            cache_config: Cache configuration dictionary

        Returns:
            List of validation errors
        """
        if not cache_config.get("enabled", True):
            return []

        errors: list[str] = []

        storage = cache_config.get("storage", "sqlite")
        if storage in ("sqlite", "file") and _blank(cache_config.get("db_path", "")):
            errors.append("Cache database path is required for sqlite or file storage")

        # storage 白名单 / ttl 区间由 models.CacheConfig 保证
        return errors
