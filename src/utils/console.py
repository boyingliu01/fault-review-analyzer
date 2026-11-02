"""控制台标准流编码。

Windows 中文环境的 Python 默认把 stdout/stderr 编码成 cp936（由 locale 决定，
**与用哪个 shell 无关**）。故障标题、模型输出或文件路径里一旦出现 emoji/GBK 外
字符，`print` 会抛 `UnicodeEncodeError` 并中断整条命令——即使分析本身已经成功。

入口处把两条标准流切到 UTF-8，并用 `errors="replace"` 兜底：编码问题最多让某个
字符显示成 `?`，不再让命令失败。管道/重定向场景同样适用。
"""

from __future__ import annotations

import sys


def configure_utf8_stdio() -> None:
    """尽力把 sys.stdout/stderr 切到 UTF-8；不可重配的流（如 StringIO）跳过。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            # 已关闭或不支持文本重配的流：保持原样，不让收尾动作反过来弄崩入口。
            continue
