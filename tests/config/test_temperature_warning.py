"""#62：`temperature < 0.2` 从"文档承诺、代码不管"改为"越界发警告不阻断"（方案 B）。

## 背景

AGENTS.md / CLAUDE.md 都写"复盘分析类调用的 `LLM_TEMPERATURE` **必须** < 0.2"，但
`models.LLMConfig.temperature` 只卡 `ge=0.0, le=1.0` ⇒ 显式配 `0.7` 照样跑。这与已删的
`llm.provider`（#28）同族：**文档声称一个约束、代码不执行 = 能骗人的配置面**。

用户裁定选**方案 B**：保留 `[0,1]` 区间（不弄挂既有高温实验部署），但在 validator 里对
`>= 0.2` 发 `UserWarning`，把不一致变**可见**；文档口径同步降级为"建议"。

## 为什么用 warnings 而不是 loguru

#35 已定案"校验器不打日志"（`ConfigValidator` 零日志，且 `manager.load()` 跑在
`setup_logging()` **之前**，顺序不能改）。`warnings` 是与日志系统解耦的标准通道，
不受 `LOG_FORMAT` 约束，测试可用 `pytest.warns` 断言——不会重开 #35 那条矛盾。

## 双向锁（本文件的核心）

- **该红要红**：配 `0.7` ⇒ 必须发 WARNING（否则文档与代码又回到说谎状态）。
- **该绿要绿**：默认值 / `0.1` / `0.19` ⇒ 必须**不发**警告（否则正常路径被噪声淹没，
  警告会失去信号价值）。边界 `0.2` 本身按"≥ 即警告"处理（与 `< 0.2` 的文档口径一致）。
"""

from __future__ import annotations

import warnings
from contextlib import contextmanager
from typing import TYPE_CHECKING

import pytest

from src.config.models import (
    RECOMMENDED_MAX_TEMPERATURE,
    LLMConfig,
    ReviewerConfig,
)

if TYPE_CHECKING:
    from collections.abc import Iterator


@contextmanager
def no_warnings() -> Iterator[None]:
    """上下文内任何 warning 都升级为异常 ⇒ "静默"变成可判假的断言。"""
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        yield


class TestTemperatureWarning:
    """温度越界 ⇒ 发 UserWarning，但**不阻断**（方案 B 的两半都要锁）。"""

    def test_high_temperature_warns_but_does_not_raise(self) -> None:
        with pytest.warns(UserWarning, match="temperature=0.7"):
            cfg = LLMConfig(temperature=0.7)
        # 关键：警告之后对象仍构造成功——这是"不阻断"，区别于方案 A
        assert cfg.temperature == 0.7

    @pytest.mark.parametrize("value", [0.2, 0.5, 0.7, 1.0])
    def test_at_or_above_recommended_max_warns(self, value: float) -> None:
        with pytest.warns(UserWarning):
            LLMConfig(temperature=value)

    @pytest.mark.parametrize("value", [0.0, 0.1, 0.19])
    def test_below_recommended_max_is_silent(self, value: float) -> None:
        with no_warnings():
            cfg = LLMConfig(temperature=value)
        assert cfg.temperature == value

    def test_default_value_is_silent(self) -> None:
        """默认值 0.1 必须静默——否则每次不配 llm 段都刷警告，正常路径被噪声淹没。"""
        with no_warnings():
            cfg = LLMConfig()
        assert cfg.temperature == pytest.approx(0.1)

    def test_reviewer_temperature_also_warns(self) -> None:
        """评审专家同为复盘分析类调用，越界也要警告。"""
        with pytest.warns(UserWarning, match="review.experts"):
            ReviewerConfig(temperature=0.9)

    def test_reviewer_default_is_silent(self) -> None:
        with no_warnings():
            cfg = ReviewerConfig()
        assert cfg.temperature == pytest.approx(0.1)


class TestTemperatureRangeStillEnforced:
    """方案 B 保留了 `[0,1]` 硬区间——越界**报错**，不是警告。这条别和上面混。"""

    @pytest.mark.parametrize("value", [-0.1, 1.1, 2.0])
    def test_out_of_hard_range_still_raises(self, value: float) -> None:
        with pytest.raises(Exception, match="temperature"):
            LLMConfig(temperature=value)

    def test_recommended_max_is_documented_constant(self) -> None:
        """建议上限必须是可引用的常量，不能在两处硬编码漂移。"""
        assert RECOMMENDED_MAX_TEMPERATURE == pytest.approx(0.2)  # noqa: SIM300
