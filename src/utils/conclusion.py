"""R5 结论模板：`publish` 与 `api` 共用的确定性渲染，无时间戳、无模型自评。"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

FIRST_LINE = "【本结论由 AI 生成，仅供复盘参考，最终以人工复盘结论为准】"
MAX_CONCLUSION_CHARS = 8000
TRUNCATION_SUFFIX = "…（已截断）"
EVIDENCE_MAX_CHARS = 300
MAX_ITEMS = 5

_WS_RE = re.compile(r"\s+")
_SPACE_CATEGORIES = frozenset({"Cc", "Cf"})


class PublishError(Exception):
    """publish 链路的可预期失败基类（不携带密钥/正文）。"""


class EmptyConclusionError(PublishError):
    """根因/改进/复核均为空，无法生成可回写结论。"""


@dataclass(frozen=True)
class RenderedConclusion:
    # 正文不得进 repr：与 PublishResult.conclusion 同一条泄露面。
    text: str = field(repr=False)
    original_chars: int
    truncated: bool


def _is_scalar(value: Any) -> bool:
    return value is not None and not isinstance(value, (dict, list, tuple, set))


def _clean_char(ch: str) -> str:
    category = unicodedata.category(ch)
    if category == "Cs":
        # 非合法 Unicode 标量：保留会让 encode("utf-8") 抛 UnicodeEncodeError。
        return ""
    return " " if category in _SPACE_CATEGORIES else ch


def clean_text(value: Any) -> str:
    """标量清洗：`None`/结构型按空；Cc/Cf → 空格、Cs（孤立代理项）删除，空白折叠并 strip。"""
    if not _is_scalar(value):
        return ""
    text = "".join(_clean_char(ch) for ch in str(value))
    return _WS_RE.sub(" ", text).strip()


def _clean_evidence(items: Iterable[Any]) -> str:
    cleaned = [clean_text(item) for item in items if isinstance(item, str)]
    return "；".join(part for part in cleaned if part)[:EVIDENCE_MAX_CHARS]


def _evidence_from(value: Any) -> str:
    if isinstance(value, str):
        return _clean_evidence([value])
    if isinstance(value, list):
        return _clean_evidence(value)
    return ""


def _root_cause_block(item: Any) -> list[str]:
    """单条根因的行（描述为空/项不是对象 ⇒ 无行）。"""
    if not isinstance(item, dict):
        return []
    description = clean_text(item.get("description"))
    if not description:
        return []
    cause_type = clean_text(item.get("cause_type"))
    head = f"- {cause_type}：{description}" if cause_type else f"- {description}"
    evidence = _evidence_from(item.get("evidence"))
    return [head, f"  （证据：{evidence}）"] if evidence else [head]


def _improvement_block(item: Any) -> list[str]:
    if not isinstance(item, dict):
        return []
    measure = clean_text(item.get("measure"))
    if not measure:
        return []
    priority = clean_text(item.get("priority"))
    return [f"- [{priority}] {measure}" if priority else f"- {measure}"]


def _lines_from(items: Any, block_of: Callable[[Any], list[str]]) -> list[str]:
    """按顺序取前 `MAX_ITEMS` 条**有效**项（不合格项不占名额）。"""
    if not isinstance(items, list):
        return []
    lines: list[str] = []
    emitted = 0
    for item in items:
        if emitted >= MAX_ITEMS:
            break
        block = block_of(item)
        if block:
            lines.extend(block)
            emitted += 1
    return lines


def _root_cause_lines(payload: dict[str, Any]) -> list[str]:
    return _lines_from(payload.get("root_causes"), _root_cause_block)


def _improvement_lines(payload: dict[str, Any]) -> list[str]:
    return _lines_from(payload.get("improvements"), _improvement_block)


def _verdict(payload: dict[str, Any]) -> str:
    review = payload.get("conclusion_review")
    if not isinstance(review, dict):
        return ""
    value = review.get("verdict")
    return clean_text(value) if isinstance(value, str) else ""


def _section(title: str, block: list[str]) -> list[str]:
    return [title, *block] if block else []


def _rendered(text: str, suffix: str = "") -> RenderedConclusion:
    full = f"{text}{suffix}"
    original_chars = len(full)
    if original_chars <= MAX_CONCLUSION_CHARS:
        return RenderedConclusion(text=full, original_chars=original_chars, truncated=False)
    max_suffix = MAX_CONCLUSION_CHARS - len(TRUNCATION_SUFFIX)
    if len(suffix) > max_suffix:
        suffix = ""
    room = max_suffix - len(suffix)
    cut = text[:room] + TRUNCATION_SUFFIX + suffix
    return RenderedConclusion(text=cut, original_chars=original_chars, truncated=True)


def _is_allowed_report_url(url: str) -> bool:
    """只接受 http(s) 或单斜杠站内绝对路径，拒绝协议相对的 `//host`。"""
    if url.startswith(("http://", "https://")):
        return True
    return url.startswith("/") and not url.startswith("//")


def _report_link_line(report_url: str) -> str:
    """详细复盘报告链接行：URL 清洗为单行且只收 http(s) 或站内绝对路径。"""
    url = clean_text(report_url)
    if not url or not _is_allowed_report_url(url):
        return ""
    return f"详细复盘报告：{url}"


def render_conclusion(payload: dict[str, Any], *, report_url: str = "") -> RenderedConclusion:
    """按 R5 模板渲染；正文（首行之外）为空即 `EmptyConclusionError`。

    `report_url` 非空时在正文末尾追加一行「详细复盘报告：<URL>」，
    让研发云里的摘要版结论能跳转到完整复盘报告（HTML）。空串表示不附带链接。
    """
    lines = [FIRST_LINE]
    lines += _section("根因：", _root_cause_lines(payload))
    lines += _section("改进建议：", _improvement_lines(payload))
    verdict = _verdict(payload)
    if verdict:
        lines.append(f"复核：{verdict}")
    link = _report_link_line(report_url)
    suffix = f"\n{link}" if link else ""

    if not "\n".join(lines[1:]).strip():
        raise EmptyConclusionError("本次分析没有可写入的结论（根因/改进建议/复核均为空）")

    return _rendered("\n".join(lines), suffix)
