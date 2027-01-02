"""LLM JSON 响应解析辅助。"""

from __future__ import annotations


def strip_code_fence(response: str) -> str:
    """剥掉 markdown 代码围栏，返回内部正文（不解析 JSON）。"""
    text = response.strip()
    if not text.startswith("```"):
        return text
    text = _remove_opening_fence(text)
    text = _remove_closing_fence(text)
    return text.strip()


def _remove_opening_fence(text: str) -> str:
    if "\n" not in text:
        return _strip_single_line_opening(text[3:])
    first, rest = text.split("\n", 1)
    for marker in ("{", "["):
        index = first.find(marker)
        if index >= 0:
            return first[index:] + "\n" + rest
    return rest


def _strip_single_line_opening(inner: str) -> str:
    for marker in ("{", "["):
        index = inner.find(marker)
        if index >= 0:
            return inner[index:]
    parts = inner.split(None, 1)
    if len(parts) == 2:
        return parts[1]
    return inner


def _remove_closing_fence(text: str) -> str:
    stripped = text.rstrip()
    if stripped.endswith("```"):
        return stripped[:-3]
    return text
