"""R5 正文模板：确定性渲染，无时间戳、无模型自评。"""

from __future__ import annotations

import re
import unicodedata
from typing import TYPE_CHECKING, Any

from src.publish.models import EmptyConclusionError, RenderedConclusion

if TYPE_CHECKING:
    from collections.abc import Iterable

FIRST_LINE = "【本结论由 AI 生成，仅供复盘参考，最终以人工复盘结论为准】"
MAX_CONCLUSION_CHARS = 8000
TRUNCATION_SUFFIX = "…（已截断）"
EVIDENCE_MAX_CHARS = 300
MAX_ITEMS = 5

_WS_RE = re.compile(r"\s+")
_SPACE_CATEGORIES = frozenset({"Cc", "Cf"})


def clean_text(value: Any) -> str:
    """标量清洗：`None`/结构型按空；Cc/Cf → 空格、Cs（孤立代理项）删除，空白折叠并 strip。"""
    if value is None or isinstance(value, (dict, list, tuple, set)):
        return ""
    text = str(value)
    chars: list[str] = []
    for ch in text:
        category = unicodedata.category(ch)
        if category == "Cs":
            # 非合法 Unicode 标量：保留会让 text.encode("utf-8") 抛 UnicodeEncodeError。
            continue
        chars.append(" " if category in _SPACE_CATEGORIES else ch)
    return _WS_RE.sub(" ", "".join(chars)).strip()


def _clean_evidence(items: Iterable[Any]) -> str:
    cleaned = [clean_text(item) for item in items if isinstance(item, str)]
    return "；".join(part for part in cleaned if part)[:EVIDENCE_MAX_CHARS]


def _evidence_from(value: Any) -> str:
    if isinstance(value, str):
        return _clean_evidence([value])
    if isinstance(value, list):
        return _clean_evidence(value)
    return ""


def _root_cause_lines(payload: dict[str, Any]) -> list[str]:
    raw = payload.get("root_causes")
    if not isinstance(raw, list):
        return []
    lines: list[str] = []
    emitted = 0
    for item in raw:
        if emitted >= MAX_ITEMS:
            break
        if not isinstance(item, dict):
            continue
        description = clean_text(item.get("description"))
        if not description:
            continue
        cause_type = clean_text(item.get("cause_type"))
        lines.append(f"- {cause_type}：{description}" if cause_type else f"- {description}")
        evidence = _evidence_from(item.get("evidence"))
        if evidence:
            lines.append(f"  （证据：{evidence}）")
        emitted += 1
    return lines


def _improvement_lines(payload: dict[str, Any]) -> list[str]:
    raw = payload.get("improvements")
    if not isinstance(raw, list):
        return []
    lines: list[str] = []
    emitted = 0
    for item in raw:
        if emitted >= MAX_ITEMS:
            break
        if not isinstance(item, dict):
            continue
        measure = clean_text(item.get("measure"))
        if not measure:
            continue
        priority = clean_text(item.get("priority"))
        lines.append(f"- [{priority}] {measure}" if priority else f"- {measure}")
        emitted += 1
    return lines


def _verdict(payload: dict[str, Any]) -> str:
    review = payload.get("conclusion_review")
    if not isinstance(review, dict):
        return ""
    value = review.get("verdict")
    return clean_text(value) if isinstance(value, str) else ""


def render_conclusion(payload: dict[str, Any]) -> RenderedConclusion:
    """按 R5 模板渲染；正文（首行之外）为空即 `EmptyConclusionError`。"""
    lines = [FIRST_LINE]
    causes = _root_cause_lines(payload)
    if causes:
        lines.append("根因：")
        lines.extend(causes)
    improvements = _improvement_lines(payload)
    if improvements:
        lines.append("改进建议：")
        lines.extend(improvements)
    verdict = _verdict(payload)
    if verdict:
        lines.append(f"复核：{verdict}")

    if not "\n".join(lines[1:]).strip():
        raise EmptyConclusionError("本次分析没有可写入的结论（根因/改进建议/复核均为空）")

    text = "\n".join(lines)
    original_chars = len(text)
    if original_chars > MAX_CONCLUSION_CHARS:
        text = text[: MAX_CONCLUSION_CHARS - len(TRUNCATION_SUFFIX)] + TRUNCATION_SUFFIX
        return RenderedConclusion(text=text, original_chars=original_chars, truncated=True)
    return RenderedConclusion(text=text, original_chars=original_chars, truncated=False)
