"""正则命中的上下文窗口判断（规则引擎与违规检测器共用）。"""

from __future__ import annotations

import re

from loguru import logger


def context_in_window(
    pattern: str,
    context_pattern: str,
    code: str,
    flags: int,
    context_flags: int,
    window_lines: int = 60,
) -> bool:
    """主 pattern 每个命中行的 ±window_lines 行窗口内是否有 context 信号。

    用于避免跨方法/远距离的上下文误接到本行命中（#72）。

    `context_flags` 独立于 `flags`：规则引擎沿用 `rule.flags`，违规检测器固定
    `re.IGNORECASE`；两个调用点的既有语义不同，保留独立参数避免判定漂移。
    """
    lines = code.splitlines()
    try:
        matches = list(re.finditer(pattern, code, flags))
    except re.error as exc:
        logger.error("主 pattern 无法解析，规则按未命中处理: {}", exc)
        return False
    for match in matches:
        try:
            line_no = code.count("\n", 0, match.start())
            lo = max(0, line_no - window_lines)
            hi = min(len(lines), line_no + window_lines + 1)
            if re.search(context_pattern, "\n".join(lines[lo:hi]), context_flags):
                return True
        except re.error as exc:
            logger.warning("context pattern 无法解析，按未命中处理: {}", exc)
            return False
    return False
