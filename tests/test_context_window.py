"""`src.utils.context_window` 的窗口边界测试。"""

import re

from src.utils.context_window import context_in_window


def test_context_in_window_boundaries():
    code = "HashMap x;\n" + "\n" * 9 + "concurrent"
    assert context_in_window(r"HashMap", r"concurrent", code, 0, 0, window_lines=10)
    assert not context_in_window(r"HashMap", r"concurrent", code, 0, 0, window_lines=1)


def test_context_flags_are_observable():
    """context_flags 不是死参数：大小写策略会改变窗口内是否命中。"""
    code = "HashMap x;\nCONCURRENT"
    assert not context_in_window(r"HashMap", r"concurrent", code, 0, 0, window_lines=1)
    assert context_in_window(r"HashMap", r"concurrent", code, 0, re.IGNORECASE, window_lines=1)
