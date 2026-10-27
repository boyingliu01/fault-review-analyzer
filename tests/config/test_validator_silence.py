"""#35：fail-closed 那一次运行里，"校验器不打日志"必须被钉住。

## 现象

CLI 命令在**配置校验失败**时，`src/cli/config_entry.py` 的
`manager.load(validate=validate)` 排在 `setup_logging(...)` **之前**，而校验失败走
`except` 分支 `raise typer.Exit(1)`——装配点根本没执行。于是校验期间发出的任何
日志都落在 loguru 的 import 期默认 handler 上：**不受 `LOG_LEVEL` / `LOG_FORMAT`
约束**。生产配了 JSON 形态，那几条仍是彩色 console 行。

## 为什么不能靠"把装配提前"解决

那个顺序是 #12 的有意选择：装配必须看见 `--config` 指定的那份配置，否则
`-c 别的配置` 跑分析时仍按默认级别输出（M5-3 判过的"配置面存在但不生效"）。
两个约束同时成立时，"校验期间的日志"必然落在装配之前。

## 所以处置是让校验器闭嘴（三候选择一）

`ConfigValidator.validate_dict()` 现在**零日志**，错误全部经返回的 `errors` 上抛，
由 `ConfigValidationError.errors` 交给 `config_entry` 的逐行彩色渲染——那条通路本来
就存在，而且比原来那句 `Configuration validation failed with N errors` 的**计数**
信息更全（逐项清单）。错误信息一个字都没少。

## 为什么这条测试是必要的（"不要在两种答案之间留沉默"）

上面那个顺序本身是**静默**的：谁都不会报错。只有一条测试能在有人往校验器里
加回 `logger.warning` 时立刻变红——否则它会安静地重新引入"形态不受控的日志"，
而且**只在配置出错的那次运行里出现**，平时回归全绿。
"""

from __future__ import annotations

from typing import Any

import pytest
from loguru import logger

from src.config.validator import ConfigValidator


class _CapturedLog:
    """收集 loguru 输出的 sink（list 语义，loguru 直接 append message）。"""

    def __init__(self) -> None:
        self.messages: list[str] = []

    def write(self, message: str) -> None:
        self.messages.append(message)

    def flush(self) -> None:  # pragma: no cover - loguru 不调用
        pass


@pytest.fixture
def captured() -> Any:
    """挂一个 sink 并保证拆掉——不拆会污染后续用例的 logger 状态。"""
    sink = _CapturedLog()
    handler_id = logger.add(sink, level="DEBUG", format="{message}")
    try:
        yield sink
    finally:
        logger.remove(handler_id)


def _invalid_config() -> dict[str, Any]:
    """一份必然报错的配置（缺 api 段三件套 + 有 llm key 无 base_url）。"""
    return {
        "api": {"base_url": "", "api_key": "", "api_path_prefix": ""},
        "llm": {"api_key": "k", "model": "m", "base_url": ""},
    }


class TestValidatorIsSilent:
    def test_failed_validation_writes_no_log(self, captured):
        """校验失败时校验器零日志——这是 #35 的核心判据。

        反向断言（`captured.messages == []`）比"不含某关键词"更硬：它同时挡住
        "换成另一句 warning"这种绕过。
        """
        is_valid, errors = ConfigValidator().validate_dict(_invalid_config())

        assert is_valid is False
        assert errors, "错误清单必须原样返回，信息不能随日志一起消失"
        assert captured.messages == [], (
            f"校验器不该打日志（它在 setup_logging 之前运行，形态不受控）：{captured.messages}"
        )

    def test_passing_validation_writes_no_log_either(self, captured):
        """通过时也不打——原实现有一条 `logger.debug("...passed")`，
        它在 `LOG_LEVEL=DEBUG` 的生产部署里会进 JSON 流，
        而它是整个调用里唯一一条"配置没问题"的噪声。"""
        config = {
            "api": {
                "base_url": "https://api.example.com",
                "api_key": "k",
                "api_path_prefix": "/x",
            },
            # cache 段启用且 storage=sqlite 时必须给 db_path，否则校验器会（正确地）
            # 报错——本用例要的是"通过时也不打日志"，不是"缓存配置可省略"。
            "cache": {"enabled": True, "storage": "sqlite", "db_path": "./data/cache.db"},
        }
        is_valid, errors = ConfigValidator().validate_dict(config)

        assert is_valid is True, errors
        assert errors == []
        assert captured.messages == []


class TestValidatorSourceHasNoLogger:
    """结构锁：`validator.py` 里不该再出现 loguru。

    行为锁（上面两条）只覆盖"这次没打"；这条覆盖"这个模块没有日志能力"——
    有人加回来一条 `logger.warning` 会在任何一条路径上立刻被抓住，
    而不是等某个特定配置组合触发。
    """

    def test_validator_source_has_no_logger_calls(self):
        """validator.py 的源码里不出现 logger（含注释外的一切代码行）。"""
        from pathlib import Path

        import src.config.validator as validator_module

        source = Path(validator_module.__file__).read_text(encoding="utf-8")
        offenders = _logger_offenders(source)
        assert offenders == [], f"validator.py 不应引用 logger：{offenders}"


def _is_code_line(line: str) -> bool:
    """是否非空且不是纯注释行（注释里提 logger 不构成日志能力）。"""
    if not line.strip():
        return False
    return not line.strip().startswith("#")


def _logger_offenders(source: str) -> list[str]:
    """源码里引用 logger 的代码行。

    两段过滤（非空、非注释）各带一次判断，抽成 helper 让用例主体只剩
    "取源码 → 断言无命中"，而不是先读一段筛选逻辑再读断言。
    """
    return [line for line in source.splitlines() if _is_code_line(line) and "logger" in line]


class TestErrorInformationSurvivesWithoutLogging:
    """ "不打日志"与"信息不丢"必须同时成立——否则就是拿可观测性换安静。"""

    def test_all_errors_still_reach_the_caller(self):
        is_valid, errors = ConfigValidator().validate_dict(_invalid_config())

        assert is_valid is False
        # 缺 base_url / 缺 api_key / 缺 api_path_prefix / llm 有 key 无 base_url
        assert len(errors) >= 4
        assert any("API key is required" in e for e in errors)
        assert any("LLM base URL is required" in e for e in errors)

    def test_load_wraps_them_into_config_validation_error(self, tmp_path):
        """`load()` 的 fail-closed 把清单装进 `ConfigValidationError.errors`——
        这是 `config_entry` 渲染的那份数据，也是"信息没随日志一起消失"的落点。"""
        from src.config.manager import ConfigManager, ConfigValidationError

        config_file = tmp_path / "config.yaml"
        config_file.write_text(
            "api:\n  base_url: ''\n  api_key: ''\n  api_path_prefix: ''\n",
            encoding="utf-8",
        )
        manager = ConfigManager(config_path=config_file)

        with pytest.raises(ConfigValidationError) as exc:
            manager.load()

        assert exc.value.errors
        assert any("API key is required" in e for e in exc.value.errors)
