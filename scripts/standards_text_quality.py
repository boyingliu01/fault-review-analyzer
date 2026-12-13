"""规范条款文本质量检查（issue #90）。

入库的 Java 规范来自 PDF 文本层抽取，抽取缺陷会在数据里留下三类**可机检**的
指纹（以 J000020 为实例）：

1. **页脚噪声**：`公司云计算科技股份有限公司 版权所有 第 25/121 ⻚` 被当成正文。
2. **异码位**：正常汉字被替换成 Kangxi 部首（U+2F00–U+2FDF，如 `⼀`/`⽤`）或
   CJK 部首补充区（U+2E80–U+2EFF，如 `⻚`）。
3. **标题截断**：字段边界切在词中间（`…要么在应` | `⽤层加锁…`），正文跟着
   进了 `content`，`title` 只剩半句。

本模块只**识别**、不修复：入库那 143 条是人工裁定过的快照（#63），自动改写会把
"哪些规则是残的"从可审计事实变成静默变更。修复单条数据须另附来源（#90 用仓库内
的 `data/standards/online-source/docs/119586.md`）。

之所以住在 `scripts/` 而不是 `src/`：它只在**入库期**被两个解析脚本调用，运行时不读。
放 `src/` 会被零读者扫描判红（`tests/test_zero_reader_assets.py` 的 A 类，上限 0）
——那不是漏配，是它本来就不是运行时能力；真要在运行时用，再把它接进
`StandardsManager` 并补 src 侧调用点。

已知盲区（不要把它当"没有缺陷"的证明）：
- 标题在词中间截断、而 `content` 恰以「说明：」开头时，第三类启发式看不见
  （J000014 即此形态）；
- 异码位只报告、不做库级归一（会把 139/143 条 Java 规则一起改掉，属另行裁定）。

用法（入库脚本在写盘前调用，发现即告警）：

    from standards_text_quality import format_report, summarize_findings

    report = format_report(summarize_findings(rules), "java_coding_standards.json")
    if report:
        print(report)
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

__all__ = [
    "FINDING_FOOTER",
    "FINDING_RADICAL",
    "FINDING_TRUNCATED_TITLE",
    "find_radical",
    "format_report",
    "has_footer_noise",
    "scan_rule",
    "summarize_findings",
    "title_looks_truncated",
]

FINDING_FOOTER = "footer_noise"
FINDING_RADICAL = "radical_codepoint"
FINDING_TRUNCATED_TITLE = "truncated_title"

#: 页脚版权串。与 `scripts/gen_standards_provenance.py` 的 FOOTER_MARKERS 同口径
#: （那份用于出处统计，本模块用于入库告警；任一侧新增标记须同步另一侧）。
FOOTER_MARKERS: tuple[str, ...] = ("版权所有", "科技股份有限公司")

#: `第 25/121 ⻚` 这一类页码串。
_PAGE_RE = re.compile(r"第\s*\d+\s*/\s*\d+\s*[页⻚]")

#: 标题以这些字符结尾时视为"句子已讲完"，不再怀疑被截断。
_TERMINAL_CHARS: tuple[str, ...] = (
    "。",
    "！",
    "？",
    "；",
    "：",
    "，",
    "、",
    ";",
    ":",
    ",",
    ".",
    "!",
    "?",
)

#: `content` 以这些串开头时说明它是独立段落（说明/示例/检查工具），不是标题的续行。
#: `检查方式` / `查询方法` 来自在线规范库的分册正文模板，`公司云` 是页脚串——
#: 缺了它们，干净 markdown 分册里"标题不写句号"的条目会被整批误报成截断
#: （实测 VUE 35/40、RN 42/48 全是这类假阳性）。
_CONTENT_PREFIXES: tuple[str, ...] = (
    "说明",
    "正例",
    "反例",
    "例外",
    "检查工具",
    "检查⼯具",
    "检查方式",
    "查询方法",
    "此规范",
    "故障警示",
    "公司云",
)

#: `content` 以 ASCII 字符开头（代码/链接/选项/列表标记）⇒ 另一个内容块，
#: 不可能是中文标题被 PDF 硬换行切出来的后半句。
_ASCII_START_RE = re.compile(r"^[\x00-\x7f]")

#: 每个告警类别最多列出的规则 id 数（其余只报总数）。
_LIST_LIMIT = 5


def _blob(rule: Mapping[str, Any]) -> str:
    """规则的可检查文本：标题 + 正文。"""
    return f"{rule.get('title', '')} {rule.get('content', '')}"


def has_footer_noise(text: str) -> bool:
    """文本里是否混入页脚版权行或页码串。"""
    if any(marker in text for marker in FOOTER_MARKERS):
        return True
    return bool(_PAGE_RE.search(text))


def find_radical(text: str) -> str:
    """返回文本中第一个异码位字符（Kangxi 部首 / CJK 部首补充区），没有则空串。

    例：`⼀`（U+2F00）、`⽤`（U+2F94）、`⻚`（U+2EDA）。
    """
    return next((ch for ch in text if "\u2e80" <= ch <= "\u2fdf"), "")


def _looks_complete(head: str, body: str) -> bool:
    """空/相同、句读结尾、ASCII 开头三种情形都说明"这句已经讲完了"，无需怀疑截断。"""
    if not head or not body or head == body:
        return True
    if head.endswith(_TERMINAL_CHARS):
        return True
    return bool(_ASCII_START_RE.match(body))


def title_looks_truncated(title: str, content: str) -> bool:
    """标题是否疑似被从词中间截断、正文跟着进了 `content`。

    判据（四条同时成立）：标题非空且不以句读结尾、正文非空且不以
    「说明/正例/…」等独立段落前缀开头、正文不以 ASCII 字符开头（代码/链接/
    选项块）、且正文不是"空正文回落为标题"的产物。
    """
    head = title.rstrip()
    body = content.strip()
    if _looks_complete(head, body):
        return False
    return not body.startswith(_CONTENT_PREFIXES)


def scan_rule(rule: Mapping[str, Any]) -> list[str]:
    """单条规则的告警类别列表（空列表 = 未发现可机检缺陷）。"""
    blob = _blob(rule)
    findings: list[str] = []
    if has_footer_noise(blob):
        findings.append(FINDING_FOOTER)
    if find_radical(blob):
        findings.append(FINDING_RADICAL)
    if title_looks_truncated(str(rule.get("title", "")), str(rule.get("content", ""))):
        findings.append(FINDING_TRUNCATED_TITLE)
    return findings


def summarize_findings(rules: Iterable[Mapping[str, Any]]) -> dict[str, list[str]]:
    """按类别汇总：类别 → 命中的规则 id 列表（保持入库顺序、去重）。"""
    summary: dict[str, list[str]] = {}
    seen: dict[str, set[str]] = {}
    for rule in rules:
        rule_id = str(rule.get("id", ""))
        for kind in scan_rule(rule):
            ids = summary.setdefault(kind, [])
            if rule_id not in seen.setdefault(kind, set()):
                seen[kind].add(rule_id)
                ids.append(rule_id)
    return summary


def _kind_line(kind: str, ids: list[str]) -> str:
    shown = ", ".join(ids[:_LIST_LIMIT])
    suffix = f" …（共 {len(ids)} 条）" if len(ids) > _LIST_LIMIT else ""
    return f"  - {kind}: {shown}{suffix}"


def format_report(summary: Mapping[str, list[str]], source: str) -> str:
    """把汇总渲染成告警文本；无发现时返回空串。"""
    if not summary:
        return ""
    # 不用 emoji：这两个入库脚本没有重配 stdout，Windows 默认 cp936 会直接
    # UnicodeEncodeError（`--stability` 在子进程里复跑解析脚本时当场炸过）。
    lines = [f"[WARN] 规范文本质量告警（{source}）："]
    for kind in (FINDING_FOOTER, FINDING_RADICAL, FINDING_TRUNCATED_TITLE):
        ids = summary.get(kind) or []
        if ids:
            lines.append(_kind_line(kind, ids))
    lines.append("  说明：这是入库前的指纹告警，不阻断写盘；逐条处置见 issue #90。")
    return "\n".join(lines)
