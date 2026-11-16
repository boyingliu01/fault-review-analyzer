#!/usr/bin/env python3
"""解析「浩鲸在线规范库」拉取的 markdown，生成结构化 *_standards.json。

数据来源：研发云文档中心 API（bookId=299，浩鲸在线规范库），
由 scripts/fetch_standards_online.py 落盘为 markdown。

在线版规范与旧 PDF 提取版的差异：
- 在线版标题层级干净（`### 【强制】标题` / `### 【J000000】强制：标题`），
  不再有 PDF 的 `===` 分页符与硬换行截断，故无需旧的拼接补丁。
- 规则标记有两种：①【等级】标题（SQL/C++ 类）；②【编号】等级：标题（Java 类）。

用法:
    python scripts/parse_online_standards.py
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SRC = PROJECT_ROOT / "data" / "standards" / "online-source" / "docs"
DEFAULT_OUT = PROJECT_ROOT / "data" / "standards" / "production"

sys.path.insert(0, str(PROJECT_ROOT))

# 入库期文本质量告警。它只服务这两个脚本，故不放在 src/（见模块 docstring）。
# 按 `scripts.` 绝对导入（同 build_delivery_tree 的既有写法）：mypy 也认这条路径。
from scripts.standards_text_quality import format_report, summarize_findings  # noqa: E402

#: 原文可能出现的"等级"字样。
LEVEL_WORDS = ("强制", "推荐", "参考", "建议", "禁止")

#: 入库 `level` 只允许这两个值（`tests/knowledge/test_standards_data_contract.py::VALID_LEVELS`）。
#: 原文的「建议/参考/禁止」按语义归一到二者之一：建议⇒推荐，禁止⇒强制，参考⇒推荐。
#: 不归一的话 `StandardsManager` 的 `get('level','推荐')` 兜底会把它静默降级成"推荐"，
#: 且契约测试直接判红。
_LEVEL_NORMALIZE = {"建议": "推荐", "参考": "推荐", "禁止": "强制", "强制": "强制", "推荐": "推荐"}

# 规则标题里 `【...】` 的内容
BRACKET_RE = re.compile(r"【\s*([^】]+?)\s*】")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")

# 源文档 docId -> (family_slug, 输出文件名, 规则ID前缀, 中文类别名, 一级章节名)
# 仅收录"正式发布且以【】明确标注规则"的分册；旧版/暂缺/草稿不收录。
DOC_MAP: dict[int, tuple[str, str, str, str]] = {
    # —— SQL 开发规范（各数据库分册）——
    4064: (
        "sql_development",
        "sql_development_standards.json",
        "SQL-MYSQL",
        "SQL开发规范(MySQL分册)",
    ),
    4061: (
        "sql_development",
        "sql_development_standards.json",
        "SQL-ORACLE",
        "SQL开发规范(Oracle分册)",
    ),
    4070: (
        "sql_development",
        "sql_development_standards.json",
        "SQL-QMDB",
        "SQL开发规范(QMDB分册)",
    ),
    4067: (
        "sql_development",
        "sql_development_standards.json",
        "SQL-TIMESTEN",
        "SQL开发规范(TimesTen分册)",
    ),
    # —— 数据库运维规范 ——
    4062: (
        "database_ops",
        "database_ops_standards.json",
        "DBOPS-ORACLE",
        "数据库运维规范(Oracle分册)",
    ),
    4342: ("database_ops", "database_ops_standards.json", "DBOPS-QMDB", "数据库运维规范(QMDB分册)"),
    47873: (
        "database_ops",
        "database_ops_standards.json",
        "DBOPS-PHOENIX",
        "数据库运维规范(PHOENIX/HBASE分册)",
    ),
    # —— 数据库设计/开发规范（Redis，建设中）——
    4075: (
        "database_design_online",
        "database_design_online_standards.json",
        "DBDESIGN-REDIS",
        "数据库设计和开发规范(Redis分册)",
    ),
    # —— Java 运行时 ——
    4078: ("java_runtime", "java_runtime_standards.json", "JVM", "Java虚拟机运维规范"),
    # —— C/C++ ——
    4081: ("cpp_coding", "cpp_coding_standards.json", "CPP", "C++编程规范"),
    # —— iOS 移动端 ——
    106581: ("ios_coding", "ios_coding_standards.json", "IOS", "iOS开发规范(Objective-C)"),
    # —— 移动端（公开评审）——
    222705: ("android_coding", "android_coding_standards.json", "KOTLIN", "安卓开发规范(Kotlin)"),
    222707: ("rn_coding", "rn_coding_standards.json", "RN", "React-Native开发规范"),
    # —— 前端 ——
    234140: ("react_coding", "react_coding_standards.json", "REACT", "React开发规范"),
    261070: ("vue_coding", "vue_coding_standards.json", "VUE", "Vue开发规范"),
    # —— 框架（国际域）——
    287269: ("framework_dev", "framework_dev_standards.json", "FRAMEWORK", "框架开发规范(国际域)"),
}

FAMILY_META = {
    "sql_development": {
        "name": "SQL开发规范（浩鲸在线规范库）",
        "description": (
            "浩鲸在线规范库 SQL 开发规范各数据库分册（MySQL/Oracle/QMDB/TimesTen），"
            "涵盖 SQL 书写、索引规约、SQL 规约（空值、事务、分页、隐式转换等）。"
            "结构变更类 DDL 规范见 database_design 类目。"
        ),
    },
    "database_ops": {
        "name": "数据库运维规范（浩鲸在线规范库）",
        "description": "浩鲸在线规范库数据库运维规范（Oracle/QMDB/PHOENIX-HBASE 分册）。",
    },
    "database_design_online": {
        "name": "数据库设计和开发规范（浩鲸在线规范库·Redis 分册，建设中）",
        "description": "浩鲸在线规范库 Redis 分册设计和开发规范（原文标注「建设中」）。",
    },
    "java_runtime": {
        "name": "Java虚拟机运维规范（浩鲸在线规范库）",
        "description": "浩鲸在线规范库 Java 虚拟机运维规范。",
    },
    "cpp_coding": {
        "name": "C++编程规范（浩鲸在线规范库）",
        "description": "浩鲸在线规范库 C++ 编程规范（原则/规则）。",
    },
    "ios_coding": {
        "name": "iOS开发规范（浩鲸在线规范库）",
        "description": "浩鲸在线规范库 iOS(Objective-C) 开发规范。",
    },
    "android_coding": {
        "name": "安卓开发规范（Kotlin，浩鲸在线规范库·公开评审）",
        "description": "浩鲸在线规范库安卓(Kotlin)开发规范（原文标注「公开评审」）。",
    },
    "rn_coding": {
        "name": "React-Native开发规范（浩鲸在线规范库·公开评审）",
        "description": "浩鲸在线规范库 React-Native 开发规范（原文标注「公开评审」）。",
    },
    "react_coding": {
        "name": "React开发规范（浩鲸在线规范库）",
        "description": "浩鲸在线规范库 React 开发规范。",
    },
    "vue_coding": {
        "name": "Vue开发规范（浩鲸在线规范库）",
        "description": "浩鲸在线规范库 Vue 开发规范。",
    },
    "framework_dev": {
        "name": "框架开发规范（浩鲸在线规范库·国际域）",
        "description": "浩鲸在线规范库框架开发规范（国际域）。",
    },
}


def _strip_md(text: str) -> str:
    """去除 markdown 强调/HTML 标签，压平空白。"""
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("**", "").replace("*", "").replace("`", "")
    return re.sub(r"\s+", " ", text).strip()


def _infer_level(text: str) -> str:
    """从标题文本推断等级（无显式【等级】时用）。"""
    if re.search(r"禁止|严禁|必须|不得|不可", text):
        return "强制"
    if re.search(r"建议|推荐|尽量|宜", text):
        return "推荐"
    if "参考" in text:
        return "参考"
    return "推荐"


def _push_section(section_stack: dict[int, str], level: int, htext: str) -> None:
    """登记普通章节标题，并**删掉比它更深**的旧层级（保持"最近的一级章节"语义）。"""
    section_stack[level] = _strip_md(re.sub(r"^\d+(\.\d+)*[、.\s]*", "", htext))
    for deeper in [k for k in section_stack if k > level]:
        del section_stack[deeper]


def _explicit_level(inside: str, after: str) -> tuple[str, str, str] | None:
    """`【()】` 里就是等级词（SQL/C++ 类）时的 (lvl, title, code_seq)。"""
    if inside not in LEVEL_WORDS:
        return None
    return inside, re.sub(r"^[：:]\s*", "", after).strip(), ""


def _numbered_level(inside: str, after: str) -> tuple[str, str, str]:
    """`【()】` 里是规则编号（Java 类）时的 (lvl, title, code_seq)。

    编号型有两种：后面紧跟 `强制：`/`推荐:` 这类显式等级（lvl 取它），
    或者完全没有等级字样（lvl 由标题文本推断）。
    """
    lm = re.search(r"(强制|推荐|参考|建议|禁止)\s*[：:]?\s*", after)
    if lm and lm.start() == 0:
        return lm.group(1), after[lm.end() :].strip(), inside
    return _infer_level(after), after, inside


def _rule_level(inside: str, after: str) -> tuple[str, str, str]:
    """判定规则等级与标题，返回 (lvl, title, code_seq)。

    两类标记按 `【】` 内容分派：内容是等级词走 `_explicit_level`，
    否则当作规则编号走 `_numbered_level`。原实现就是这个二分。
    """
    explicit = _explicit_level(inside, after)
    return explicit if explicit is not None else _numbered_level(inside, after)


def _subcategory(section_stack: dict[int, str], level: int, name: str) -> str:
    """比当前标题层级更浅、最近的一级章节名；找不到就用文档名。"""
    for lv in sorted(section_stack, reverse=True):
        if lv < level:
            return section_stack[lv]
    return name


_SKIP_PREFIXES = ("![", "```")


def _is_skippable(nxt: str) -> bool:
    """空行、图片行（`![`）、代码围栏（```` ``` ````）都不算说明文字。"""
    return not nxt or nxt.startswith(_SKIP_PREFIXES)


_MAX_CONTENT_PARTS = 3
_CONTENT_WINDOW = 30


def _body_line(nxt: str) -> str | None:
    """该行是否算一段说明文字：空行/图片/代码围栏/只剩强调符号都算"无内容"。"""
    return None if _is_skippable(nxt) else (_strip_md(nxt) or None)


def _content_lines(lines: list[str], start: int) -> list[str]:
    """规则标题后的说明文字：最多 3 段有效行，遇下一个标题即止。"""
    parts: list[str] = []
    for j in range(start + 1, min(start + _CONTENT_WINDOW, len(lines))):
        nxt = lines[j].strip()
        if HEADING_RE.match(nxt):
            break
        body = _body_line(nxt)
        if body is not None:
            parts.append(body)
        if len(parts) >= _MAX_CONTENT_PARTS:
            break
    return parts


def _rule_dict(
    doc_id: int,
    name: str,
    prefix: str,
    seq: int,
    title: str,
    content: str,
    level: str,
    subcat: str,
    code_seq: str,
) -> dict:
    """一条规则的全部字段（契约见函数内注释）。"""
    rid = f"{prefix}-{seq:04d}"
    return {
        "id": rid,
        "category": name,
        "subcategory": subcat,
        "title": title,
        "content": content[:800],
        "level": _LEVEL_NORMALIZE.get(level, "推荐"),
        # 契约：id 必须等于 code（见 test_ids_unique_and_match_code）。
        "code": rid,
        # 原文规则号（如"规则2-1"），仅供人工追溯，不是契约字段。
        "code_seq": code_seq or rid,
        "examples": [],
        "source_doc_id": doc_id,
        "source_book_id": 299,
    }


def _rule_from_heading(
    m: re.Match[str],
    htext: str,
    level: int,
    section_stack: dict[int, str],
    name: str,
    lines: list[str],
    i: int,
) -> tuple[str, str, str, str, str] | None:
    """把一个命中 `【】` 的标题转成 (title, content, level_word, subcat, code_seq)。

    返回 None 表示这不是规则标题（普通章节标题），调用方只更新 section_stack。
    """
    bm = BRACKET_RE.search(htext)
    if not bm:
        return None
    # `after` 是】之后的部分（去 markdown 强调后）。
    # 保留原文的规则号（C++ 的"规则2-1"、Java 的 J000000），但**不能**直接当
    # 入库 `code`：契约要求 `id == code`。原文编号只用于人工追溯，进 code_seq。
    after = _strip_md(htext[bm.end() :])
    lvl, title, code_seq = _rule_level(bm.group(1), after)
    content = " ".join(_content_lines(lines, i)).strip() or title
    return (
        (title or _strip_md(htext)),
        content,
        lvl,
        _subcategory(section_stack, level, name),
        code_seq,
    )


def parse_doc(doc_id: int, name: str, text: str, prefix: str) -> list[dict]:
    """解析单篇 markdown，返回规则列表。"""
    lines = text.splitlines()
    rules: list[dict] = []
    # 记录各级最近的非规则标题，用于推断 subcategory
    section_stack: dict[int, str] = {}
    seq = 0

    for i, raw_line in enumerate(lines):
        m = HEADING_RE.match(raw_line.rstrip().strip())
        if not m:
            continue
        level = len(m.group(1))
        htext = m.group(2).strip()
        parsed = _rule_from_heading(m, htext, level, section_stack, name, lines, i)
        if parsed is None:
            # 普通章节标题：更新 section_stack（供后续规则取 subcategory）
            _push_section(section_stack, level, htext)
            continue
        title, content, lvl, subcat, code_seq = parsed
        seq += 1
        rules.append(_rule_dict(doc_id, name, prefix, seq, title, content, lvl, subcat, code_seq))
    return rules


def _family_doc(fam: str) -> dict:
    """一个新 family 的空文档骨架（元信息缺失时用 family slug 兜底）。"""
    meta = FAMILY_META.get(fam, {})
    return {
        "version": "1.0",
        "category": fam,
        "name": meta.get("name", fam),
        "description": meta.get("description", ""),
        "source": "浩鲸在线规范库（研发云文档中心 API，bookId=299）",
        "rules": [],
    }


def _ingest_docs(src: Path) -> dict[str, dict]:
    """遍历 DOC_MAP，把每篇 markdown 的规则并进对应 family。"""
    families: dict[str, dict] = {}
    for doc_id, (fam, _fname, prefix, cat_name) in DOC_MAP.items():
        fp = src / f"{doc_id}.md"
        if not fp.exists():
            print(f"[skip] {doc_id} 源文件缺失")
            continue
        rules = parse_doc(doc_id, cat_name, fp.read_text(encoding="utf-8"), prefix)
        families.setdefault(fam, _family_doc(fam))["rules"].extend(rules)
        print(f"[ok] {doc_id:7} {cat_name:28} {len(rules):4} 条")
    return families


def _write_families(families: dict[str, dict], out: Path) -> int:
    """按 family 落盘 JSON（规则按 id 排序），返回总规则数。"""
    total = 0
    for fam, doc in families.items():
        out_fp = out / f"{fam}_standards.json"
        doc["rules"].sort(key=lambda r: r["id"])
        out_fp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
        total += len(doc["rules"])
        print(f"→ {out_fp.name}: {len(doc['rules'])} 条  (category={fam})")
    return total


def main() -> None:
    parser = argparse.ArgumentParser(description="解析在线规范库 markdown → 结构化 JSON")
    parser.add_argument("--src", type=Path, default=DEFAULT_SRC, help="markdown 源目录")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="JSON 输出目录")
    args = parser.parse_args()

    if not args.src.exists():
        print(f"错误: 源目录不存在: {args.src}")
        return

    families: dict[str, dict] = {}
    args.out.mkdir(parents=True, exist_ok=True)
    families = _ingest_docs(args.src)
    for fam, doc in families.items():
        report = format_report(summarize_findings(doc["rules"]), f"{fam}_standards.json")
        if report:
            print(report)
    total = _write_families(families, args.out)
    print(f"\n合计 {total} 条规则，输出到 {args.out}")


if __name__ == "__main__":
    main()
