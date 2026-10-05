"""
安全模块

提供 Prompt 注入防护。

⚠️ 本面原有 `InputValidator`（taskNo/token 格式校验）与 `TokenManager`（token 到期与轮换
提醒）两个子模块，issue #60 实测它们在 `src/` 内**零读者**（只被本文件的 re-export 维持
"看起来是能力"的外观）而删除。两者的规则都没有对着研发云的真实格式核实过
（`7-10 位数字`、`10-200 字符` 是写死的猜测；`TokenManager` 要的"token 创建时间"本仓
从不记录——token 走 `.env`/环境变量，没有落盘时间戳），因此**接不上任何真实调用方**，
而不是"暂时没人调"。将来要做凭据生命周期提醒时，先解决"时间从哪来"再重建。
"""

from .prompt_guard import (
    PromptGuard,
    clean_text,
    detect_injection,
    guard,
    validate,
)

__all__ = [
    "PromptGuard",
    "detect_injection",
    "clean_text",
    "validate",
    "guard",
]
