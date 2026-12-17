import json
import os
import re
from collections.abc import Callable
from copy import deepcopy
from pathlib import Path
from typing import Any

import yaml

from src.config.models import AppConfig, LoggingConfig
from src.config.validator import ConfigValidator

# 仓库根：src/config/manager.py → parents[0]=src/config, [1]=src, [2]=仓库根。
# 用于摆脱"配置按 Path.cwd() 解析"的缺陷（改造方案 M5-3）：换个目录启动就静默丢配置。
REPO_ROOT = Path(__file__).resolve().parents[2]


def _first_existing(candidates: list[Path]) -> Path | None:
    """返回候选中第一个真实存在的文件，保持优先级顺序。"""
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _split_custom_paths(raw: str) -> list[str]:
    """把 `RULES_CUSTOM_PATH` 拆成路径列表（逗号或分号分隔，忽略空项）。

    单元素时容忍有/无尾分隔符——`RULES_CUSTOM_PATH=./data/rules/custom/` 这种
    以 `/` 结尾的写法极常见，绝不能靠 `split(",")` 的巧合。

    口径只此一份，且落在**配置层**：此前它住在 `src.rules.engine`，配置层为了
    拆一个环境变量值反向导入规则层（config → rules），与 rules → config 构成
    Gate 6 的循环依赖。拆项本来就是配置环境变量的活，搬回来即可断环。
    """
    return [item.strip() for item in re.split(r"[,;]", raw) if item.strip()]


def _parse_owner_list(value: str) -> list[str]:
    return [item.strip() for item in value.replace(";", ",").split(",") if item.strip()]


#: 目标字段不是标量的环境变量：必须显式拆分，不能走"int → float → str"的通路。
_SPECIAL_ENV_PARSERS: dict[str, Callable[[str], Any]] = {
    "RULES_CUSTOM_PATH": _split_custom_paths,
    "INTERNAL_MODEL_OWNERS": _parse_owner_list,
}


def _number_or_text(value: str) -> Any:
    """按 int → float → str 依次尝试（`"3.5"` 落到 float，`"abc"` 原样返回）。"""
    for caster in (int, float):
        try:
            return caster(value)
        except ValueError:
            continue
    return value


def _load_env_file() -> Path | None:
    """把 .env 注入进程环境，返回实际加载的文件路径（未找到 / 无 dotenv 时 None）。

    口径只此一份（改造方案 M5-3）：
    - 仓库根优先、cwd 次之。此前只看 `Path.cwd()`，从别处启动（容器、
      `scripts/` 下、IDE 工作目录）就静默丢配置。
    - `override=False`：真实进程环境**优先于** .env 文件。原来的 `override=True`
      会让一份陈旧 .env 反向压过显式导出的环境变量，与"环境变量是唯一事实源"相反。
    """
    try:
        from dotenv import load_dotenv
    except ImportError:
        return None  # python-dotenv 未安装，跳过

    env_file = _first_existing([REPO_ROOT / ".env", Path.cwd() / ".env"])
    if env_file is not None:
        load_dotenv(env_file, override=False)
    return env_file


def _resolve_path(
    config_path: Path | str | None,
    config_file: str | None,
    default_candidates: tuple[Path, ...],
    load_default_config: bool,
) -> Path | None:
    """确定配置文件路径的优先级：config_file > 显式 config_path > 默认候选。

    `config_file` 是历史参数名，与 `config_path` 同义但优先；
    显式传 `config_path=None` 且 `load_default_config` 为真是 M5-3 的
    默认配置文件兜底（此前恒为 None，令 DEFAULT_CONFIG_PATH 成为死常量）。

    两个类常量由调用方（`ConfigManager.__init__`）显式传入：路径判定本身是
    纯函数，读类状态这件事留在类里。
    """
    if config_file is not None:
        return Path(config_file)
    if config_path is None:
        if not load_default_config:
            return None
        return _first_existing(list(default_candidates))
    return Path(config_path) if isinstance(config_path, str) else config_path


def _seed_config(config: dict[str, Any] | None, defaults: dict[str, Any] | None) -> dict[str, Any]:
    """构造初始 `_config`：显式 config 优先；否则回落到 defaults 的拷贝。"""
    initial: dict[str, Any] = deepcopy(config) if config else {}
    if initial:
        return initial
    return deepcopy(defaults) if defaults else {}


def _should_merge_recursively(target: dict[str, Any], key: str, value: Any) -> bool:
    """键在两侧都存在且两侧都是 dict 时才需要递归。"""
    return key in target and isinstance(target[key], dict) and isinstance(value, dict)


def _deep_merge(target: dict[str, Any], source: dict[str, Any], overwrite: bool) -> None:
    """Deep merge source into target."""
    for key, value in source.items():
        if _should_merge_recursively(target, key, value):
            _deep_merge(target[key], value, overwrite)
        elif overwrite or key not in target:
            target[key] = deepcopy(value)


class ConfigValidationError(Exception):
    """Configuration validation error.

    刻意继承 `Exception` 而不是 `ValueError`：它携带的是"一整份待修清单"
    （见 `errors`），不是单条类型/取值错误。调用方要按清单渲染，
    所以捕获方必须显式列它——CLI 侧曾有 9 处 `except ValueError` 以为
    接住了配置错误，实际全部漏接，用户只看到 traceback。
    """

    def __init__(self, message: str, details: dict[str, Any] | None = None):
        self.message = message
        self.details = details or {}
        super().__init__(self._format_message())

    @property
    def errors(self) -> list[str]:
        """待修清单（逐项独立可读，供调用方逐行渲染）。"""
        raw = self.details.get("errors")
        return list(raw) if isinstance(raw, list) else []

    def _format_message(self) -> str:
        if self.errors:
            lines = "\n".join(f"  - {item}" for item in self.errors)
            return f"{self.message}\n{lines}"
        if self.details:
            return f"{self.message} (details: {self.details})"
        return self.message


class ConfigNotFoundError(Exception):
    """Configuration file not found error."""

    def __init__(self, path: str):
        self.path = path
        super().__init__(f"Configuration file not found: {path}")


class ConfigKeyError(Exception):
    """Configuration key not found error."""

    def __init__(self, key: str):
        self.key = key
        super().__init__(f"Configuration key not found: {key}")


class ConfigManager:
    # 默认配置文件候选：仓库根 config/config.yaml 优先，其次 cwd（兼容
    # 安装态/被 chdir 的场景）。此常量此前**全仓零读者**（改造方案 M5-3）：
    # 24 处 `ConfigManager()` 无参构造的 config_path 都是 None，仓库里那份
    # 策展好的 config/config.yaml（Delphi 复核开关、provider/model、
    # min_cluster_size 等）在没显式传 -c 时**完全不被读取**，静默退化成
    # "pydantic 默认值 + 环境变量"。现在由 __init__ 的兜底分支真正读它。
    DEFAULT_CONFIG_CANDIDATES: tuple[Path, ...] = (
        REPO_ROOT / "config" / "config.yaml",
        Path("config/config.yaml"),
    )
    DEFAULT_CONFIG_PATH: Path = REPO_ROOT / "config" / "config.yaml"
    LOAD_ENV_FILE: bool = True  # Tests set False to skip .env loading
    LOAD_DEFAULT_CONFIG: bool = True  # Tests set False to keep "无 yaml" 语义
    config_path: Path | None

    def __init__(
        self,
        config_path: Path | str | None = None,
        config_file: str | None = None,
        config: dict[str, Any] | None = None,
        defaults: dict[str, Any] | None = None,
    ):
        self.config_path = _resolve_path(
            config_path, config_file, self.DEFAULT_CONFIG_CANDIDATES, self.LOAD_DEFAULT_CONFIG
        )

        self._default_config = deepcopy(defaults) if defaults else {}
        self._config: dict[str, Any] = _seed_config(config, defaults)
        self._app_config: AppConfig | None = None

        # 有显式 config 时不读文件（显式入参优先于磁盘内容）
        if not config and self.config_path and self.config_path.exists():
            self.load_from_file(str(self.config_path))

    @property
    def config(self) -> dict[str, Any]:
        return self._config

    @property
    def config_file(self) -> str | None:
        return str(self.config_path) if self.config_path else None

    def load_from_file(self, path: str, merge: bool = False) -> None:
        """Load configuration from a file (YAML or JSON)."""
        file_path = Path(path)
        if not file_path.exists():
            raise ConfigNotFoundError(path)

        with file_path.open(encoding="utf-8") as f:
            if file_path.suffix.lower() == ".json":
                loaded_config = json.load(f)
            else:
                loaded_config = yaml.safe_load(f) or {}

        if merge:
            self.merge(loaded_config, overwrite=True)
        else:
            self._config = loaded_config

        self._app_config = None
        self.config_path = file_path

    def save_to_file(self, path: str) -> None:
        """Save configuration to a file (YAML or JSON)."""
        file_path = Path(path)
        file_path.parent.mkdir(parents=True, exist_ok=True)

        with file_path.open("w", encoding="utf-8") as f:
            if file_path.suffix.lower() == ".json":
                json.dump(self._config, f, indent=2, ensure_ascii=False)
            else:
                yaml.dump(self._config, f, default_flow_style=False, allow_unicode=True)

    def save(self) -> None:
        """Save configuration to the current config file."""
        if self.config_path:
            self.save_to_file(str(self.config_path))

    def get(self, key: str, default: Any = ...) -> Any:
        """Get a configuration value by dot-separated key."""
        parts = key.split(".")
        obj = self._config

        for part in parts:
            if isinstance(obj, dict) and part in obj:
                obj = obj[part]
            else:
                if default is ...:
                    raise ConfigKeyError(key)
                return default

        return obj

    def set(self, key: str, value: Any) -> None:
        """Set a configuration value by dot-separated key."""
        parts = key.split(".")
        obj = self._config

        for part in parts[:-1]:
            if part not in obj:
                obj[part] = {}
            obj = obj[part]

        obj[parts[-1]] = value
        self._app_config = None

    def merge(self, config: dict[str, Any], overwrite: bool = False) -> None:
        """Merge a configuration dictionary into the current configuration."""
        _deep_merge(self._config, config, overwrite)
        self._app_config = None

    def _ensure_loaded(self) -> None:
        """首次调用时把默认/指定的配置文件读进 `_config`（`load()` 与
        `load_logging_config()` 共用，避免"取整棵 vs 取一段"两条装载路径走岔）。"""
        if self.config_path and self.config_path.exists() and not self._config:
            self.load_from_file(str(self.config_path))

    def _validated_dict(self) -> dict[str, Any]:
        """取"文件 + 环境变量覆盖 + pydantic 默认值"之后的配置字典（校验视图，
        不回写 `self._config`）。

        铺默认值这一步不能省：`ConfigValidator` 看的是 dict，而 `cache.db_path`、
        `api.api_path_prefix` 这类字段的合法值来自 `AppConfig` 的字段默认值——
        不铺就会把"省略 db_path 的 sqlite 缓存配置"（仓库根 config/config.yaml
        正是如此）误判成非法。默认值只从 `AppConfig()` 取一份，不在校验器里
        重复硬编码，否则又是一处 fail_under 式的双写。
        """
        config_dict = AppConfig().model_dump()
        _deep_merge(config_dict, deepcopy(self._config), overwrite=True)
        self._apply_env_overrides(config_dict)
        return config_dict

    def validate(self) -> tuple[bool, list[str]]:
        """Validate the configuration.

        两层合并，口径与 `load()` 完全一致：
        1. `ConfigValidator` —— pydantic 表达不了的必填/跨字段一致性
        2. `AppConfig` 构造 —— 区间、枚举白名单、类型
        """
        config_dict = self._validated_dict()

        errors: list[str] = []
        is_valid, validator_errors = ConfigValidator().validate_dict(config_dict)
        if not is_valid:
            errors.extend(validator_errors)

        try:
            AppConfig(**config_dict)
        except Exception as e:
            errors.append(str(e))

        return len(errors) == 0, errors

    def reset(self) -> None:
        """Reset configuration to defaults or empty state."""
        if self._default_config:
            self._config = deepcopy(self._default_config)
        else:
            self._config = {}
        self._app_config = None

    def _get_app_config(self) -> AppConfig:
        """Get or create AppConfig instance from current config."""
        if self._app_config is None:
            self._app_config = AppConfig(**self._validated_dict())
        return self._app_config

    def _apply_env_overrides(self, config_dict: dict[str, Any]) -> None:
        """Apply environment variable overrides to config dict.

        Automatically loads .env file from project root if python-dotenv is available.
        Set ConfigManager.LOAD_ENV_FILE = False to skip this (e.g. in tests).
        """
        if self.LOAD_ENV_FILE:
            _load_env_file()

        env_prefix_map = {
            "API_BASE_URL": ("api", "base_url"),
            "API_TIMEOUT": ("api", "timeout"),
            "API_RETRY": ("api", "retry"),
            # #83：图片服务端点。空 = 回退 API_BASE_URL 的 origin；两者都空时图片链路
            # 不发请求并登记"未配置图片服务地址"降级（不再向示例域名发请求）。
            "RDEV_COS_ENDPOINT": ("api", "cos_endpoint"),
            # 内部平台令牌：`DEVCLOUD_ACCESS_TOKEN` 是平台文档里的名字，优先于历史名
            # `DEVCLOUD_TOKEN`（dict 后写覆盖前写）。两个都保留是因为旧部署/文档
            # 仍在用后者，静默失效会让"配了却仍被拒"重现。
            "DEVCLOUD_TOKEN": ("api", "api_key"),
            "DEVCLOUD_ACCESS_TOKEN": ("api", "api_key"),
            # 平台自带的 env 导出脚本用的是这个名字（`export DEVCLOUD_API_TOKEN=...`），
            # 与上面两个同义。少了它，用户"明明配了却仍被拒 401"——实测踩过。
            "DEVCLOUD_API_TOKEN": ("api", "api_key"),
            # 无 LLM_PROVIDER（#28）：LLMConfig.provider 已删——它从不被
            # create_llm_provider() 读，端点只由 LLM_BASE_URL 决定。留着这条映射
            # 会把值塞进一个不存在（或已删）的字段，反而让"配了不生效"继续。
            # 对照组 EMBEDDING_PROVIDER 是真分发，保留。
            "LLM_MODEL": ("llm", "model"),
            # #83：读图模型可配。空 = 内置默认（local-qwen3.8-27b），自检的
            # "视觉读图"席位读同一个值，配错模型能在 doctor 阶段被判"不可路由"。
            "VISION_MODEL": ("llm", "vision_model"),
            "LLM_API_KEY": ("llm", "api_key"),
            "LLM_TEMPERATURE": ("llm", "temperature"),
            "LLM_MAX_TOKENS": ("llm", "max_tokens"),
            "LLM_BASE_URL": ("llm", "base_url"),
            # #87：席位归属策略。REQUIRE_INTERNAL_MODEL=false 是**显式放行**外部渠道，
            # 入口会把这条放行事实写进产物 degradations。
            "REQUIRE_INTERNAL_MODEL": ("llm", "require_internal_model"),
            "INTERNAL_MODEL_OWNERS": ("llm", "internal_model_owners"),
            "EMBEDDING_PROVIDER": ("embedding", "provider"),
            "EMBEDDING_MODEL": ("embedding", "model"),
            "EMBEDDING_API_KEY": ("embedding", "api_key"),
            "EMBEDDING_BASE_URL": ("embedding", "base_url"),
            "EMBEDDING_BATCH_SIZE": ("embedding", "batch_size"),
            "CLUSTERING_ALGORITHM": ("clustering", "algorithm"),
            "CLUSTERING_MIN_CLUSTER_SIZE": ("clustering", "min_cluster_size"),
            "CLUSTERING_MIN_SAMPLES": ("clustering", "min_samples"),
            "CLUSTERING_METRIC": ("clustering", "metric"),
            "CACHE_ENABLED": ("cache", "enabled"),
            "CACHE_TTL": ("cache", "ttl"),
            "CACHE_STORAGE": ("cache", "storage"),
            "CACHE_DB_PATH": ("cache", "db_path"),
            "RULES_BUILTIN_ENABLED": ("rules", "builtin_enabled"),
            # #36：此前 `RULES_CUSTOM_PATH` 只在 .env.example 里被文档化，映射表**没有**
            # 这一项——即"写了看起来生效、实际不生效"的假配置。补上后两个 rules 旋钮
            # 都真被读；取值是逗号/分号分隔的路径列表（单路径同样合法）。
            "RULES_CUSTOM_PATH": ("rules", "custom_paths"),
            "OUTPUT_FORMAT": ("output", "format"),
            "OUTPUT_DIRECTORY": ("output", "directory"),
            "LOG_LEVEL": ("logging", "level"),
            "LOG_FORMAT": ("logging", "format"),
            "LOG_FILE": ("logging", "file"),
        }

        for env_key, (section, field) in env_prefix_map.items():
            env_value = os.environ.get(env_key)
            if env_value is not None:
                if section not in config_dict:
                    config_dict[section] = {}
                config_dict[section][field] = self._parse_env_value(env_key, env_value)

    def _parse_env_value(self, env_key: str, value: str) -> Any:
        """Parse environment variable value to appropriate type.

        `env_key` 参与判定：`RULES_CUSTOM_PATH` 的目标字段是 `list[str]`，若按
        "int → float → str" 的通用回落塞进一个裸串，pydantic 会在构造 `AppConfig`
        时抛 `list_type` —— 那不是"配置生效"，只是把错误推后。列表型旋钮在此显式
        按分隔符拆项（空项丢弃），口径见 `_split_custom_paths`。
        """
        special = _SPECIAL_ENV_PARSERS.get(env_key)
        if special is not None:
            return special(value)
        if value.lower() in ("true", "false"):
            return value.lower() == "true"
        return _number_or_text(value)

    def load(self, validate: bool = True) -> AppConfig:
        """Load and return AppConfig instance.

        `validate=True`（默认）走两层校验，任一不过即抛 `ConfigValidationError`
        并列出**全部**错误（不是只报第一条）：
        1. `ConfigValidator` —— pydantic 表达不了的必填项与跨字段一致性
           （缺 `DEVCLOUD_ACCESS_TOKEN`、有 `llm.api_key` 却无 `llm.base_url` 等）；
        2. `AppConfig` 构造 —— 区间、枚举白名单、类型。
        这是改造方案 M5-3 "把 validator 接进 `ConfigManager.load()`" 的落点：
        接进来之前 `load()` 只做第 2 层，第 1 层校验器是零引用的死代码，
        "配置面看起来有校验、实际不拦"。

        确实不需要访问内部平台的离线命令（`cache` / `config` 子命令、sample_data
        冒烟）**必须**显式传 `validate=False`，否则会被 api 段的无条件必填检查误伤。
        """
        self._ensure_loaded()

        if not validate:
            return self._get_app_config()

        is_valid, errors = self.validate()
        if not is_valid:
            raise ConfigValidationError("Configuration validation failed", {"errors": errors})

        try:
            return self._get_app_config()
        except Exception as e:  # 校验通过后仍失败 = 两层口径不一致，如实上报
            raise ConfigValidationError(
                "Configuration validation failed", {"errors": [str(e)]}
            ) from e

    def load_logging_config(self) -> LoggingConfig:
        """只取 `logging` 段，不构造整棵 `AppConfig`（#12：API 入口装配日志用）。

        为什么要有这个方法：日志装配必须经 `ConfigManager` 取值 —— 旁路成
        `os.getenv("LOG_FORMAT")` 就等于把"配置面必须真被读"劈成两套口径（M5-3 反例）。
        但装配日志不该为一件与日志无关的脏值（`LLM_TEMPERATURE=not-a-number`）拒绝起服务：
        `load()` 会构造整棵 `AppConfig`，任何一段的字段级脏值都在这儿抛，而 API 服务面的
        配置校验口径是 #27 要定的事，不由这里顺手决定。

        代价说清楚：本方法只保证 **logging 段自身**合法（含 `format` 白名单），其余段
        原样不校验。两条读法的 logging 段取值必须一致，由
        `tests/utils/test_logger.py` 的同源用例锁住。
        """
        self._ensure_loaded()
        return LoggingConfig(**dict(self._validated_dict().get("logging") or {}))

    @property
    def app_config(self) -> AppConfig:
        """Get AppConfig instance."""
        return self._get_app_config()

    def get_config(self) -> AppConfig:
        """Get AppConfig instance (alias for backward compatibility)."""
        return self.app_config

    @classmethod
    def load_env_for_entrypoint(cls) -> None:
        """为**不读 AppConfig 的进程入口**加载 .env（同 M5-3 口径，见 `_load_env_file`）。

        API 服务入口 `src.api.server.main()` 读的 `API_HOST` / `API_PORT` /
        `API_VALID_TOKENS` / `API_ALLOW_UNAUTHENTICATED` / `API_JOBS_DB_PATH` 不在
        `AppConfig` 里，而是直接 `os.getenv`（它们是服务自身的绑定/认证/限流参数）。
        `LOG_*` 曾也在这一组里旁路读取，#12 起改由 `AppConfig.logging` 承载——
        旁路读取正是"config.yaml 里的 logging 段永不被读"的成因。
        `.env.example` 把它们与 `DEVCLOUD_ACCESS_TOKEN` 文档化成同一份配置，但 dotenv 过去只在
        `_apply_env_overrides` 里触发——于是不走配置管理器的入口就静默忽略 .env，
        只有 CLI 命令才会吃到。仍受 `LOAD_ENV_FILE` 门控，测试据此与真实 .env 隔离。
        """
        if cls.LOAD_ENV_FILE:
            _load_env_file()
