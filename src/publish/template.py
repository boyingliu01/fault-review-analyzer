"""兼容出口：结论模板已下沉到 ``src.utils.conclusion``，供 publish/api 共用。"""

from __future__ import annotations

from src.utils.conclusion import (
    EVIDENCE_MAX_CHARS,
    FIRST_LINE,
    MAX_CONCLUSION_CHARS,
    MAX_ITEMS,
    TRUNCATION_SUFFIX,
    EmptyConclusionError,
    RenderedConclusion,
    clean_text,
    render_conclusion,
)

__all__ = [
    "EVIDENCE_MAX_CHARS",
    "FIRST_LINE",
    "MAX_CONCLUSION_CHARS",
    "MAX_ITEMS",
    "TRUNCATION_SUFFIX",
    "EmptyConclusionError",
    "RenderedConclusion",
    "clean_text",
    "render_conclusion",
]
