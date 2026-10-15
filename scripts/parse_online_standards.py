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
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SRC = PROJECT_ROOT / "data" / "standards" / "online-source" / "docs"
DEFAULT_OUT = PROJECT_ROOT / "data" / "standards" / "production"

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


def parse_doc(doc_id: int, name: str, text: str, prefix: str) -> list[dict]:
    """解析单篇 markdown，返回规则列表。"""
    lines = text.splitlines()
    rules: list[dict] = []
    # 记录各级最近的非规则标题，用于推断 subcategory
    section_stack: dict[int, str] = {}
    seq = 0

    for i, raw_line in enumerate(lines):
        line = raw_line.rstrip()
        m = HEADING_RE.match(line.strip())
        if not m:
            continue
        level = len(m.group(1))
        htext = m.group(2).strip()
        bm = BRACKET_RE.search(htext)

        if not bm:
            # 普通章节标题：更新 section_stack（供后续规则取 subcategory）
            section_stack[level] = _strip_md(re.sub(r"^\d+(\.\d+)*[、.\s]*", "", htext))
            for deeper in [k for k in section_stack if k > level]:
                del section_stack[deeper]
            continue

        # 命中规则标题
        inside = bm.group(1)
        after = _strip_md(htext[bm.end() :])
        # 保留原文的规则号（C++ 的"规则2-1"、Java 的 J000000），但**不能**直接当
        # 入库 `code`：契约要求 `id == code`。原文编号只用于人工追溯，进 code_seq。
        code_seq = ""
        if inside in LEVEL_WORDS:
            lvl = inside
            title = re.sub(r"^[：:]\s*", "", after).strip()
        else:
            code_seq = inside
            lm = re.search(r"(强制|推荐|参考|建议|禁止)\s*[：:]?\s*", after)
            if lm and lm.start() == 0:
                lvl = lm.group(1)
                title = after[lm.end() :].strip()
            else:
                # 编号型（J000000 / 规则2-1 / 原则1-1）无显式等级
                lvl = _infer_level(after)
                title = after
        if not title:
            title = _strip_md(htext)

        # subcategory = 比当前标题层级更浅、最近的一级章节
        subcat = ""
        for lv in sorted(section_stack, reverse=True):
            if lv < level:
                subcat = section_stack[lv]
                break
        if not subcat:
            subcat = name

        # content = 规则标题后、下一个标题前的说明文字（前 3 段有效行）
        content_parts: list[str] = []
        for j in range(i + 1, min(i + 30, len(lines))):
            nxt = lines[j].strip()
            if HEADING_RE.match(nxt):
                break
            if not nxt or nxt.startswith("![") or nxt.startswith("```"):
                continue
            nxt_clean = _strip_md(nxt)
            if not nxt_clean:
                continue
            content_parts.append(nxt_clean)
            if len(content_parts) >= 3:
                break
        content = " ".join(content_parts).strip() or title

        seq += 1
        rid = f"{prefix}-{seq:04d}"
        rules.append(
            {
                "id": rid,
                "category": name,
                "subcategory": subcat,
                "title": title,
                "content": content[:800],
                "level": _LEVEL_NORMALIZE.get(lvl, "推荐"),
                # 契约：id 必须等于 code（见 test_ids_unique_and_match_code）。
                "code": rid,
                # 原文规则号（如"规则2-1"），仅供人工追溯，不是契约字段。
                "code_seq": code_seq or rid,
                "examples": [],
                "source_doc_id": doc_id,
                "source_book_id": 299,
            }
        )
    return rules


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

    for doc_id, (fam, _fname, prefix, cat_name) in DOC_MAP.items():
        fp = args.src / f"{doc_id}.md"
        if not fp.exists():
            print(f"[skip] {doc_id} 源文件缺失")
            continue
        text = fp.read_text(encoding="utf-8")
        rules = parse_doc(doc_id, cat_name, text, prefix)
        if fam not in families:
            meta = FAMILY_META.get(fam, {})
            families[fam] = {
                "version": "1.0",
                "category": fam,
                "name": meta.get("name", fam),
                "description": meta.get("description", ""),
                "source": "浩鲸在线规范库（研发云文档中心 API，bookId=299）",
                "rules": [],
            }
        families[fam]["rules"].extend(rules)
        print(f"[ok] {doc_id:7} {cat_name:28} {len(rules):4} 条")

    total = 0
    for fam, doc in families.items():
        out_fp = args.out / f"{fam}_standards.json"
        doc["rules"].sort(key=lambda r: r["id"])
        out_fp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
        total += len(doc["rules"])
        print(f"→ {out_fp.name}: {len(doc['rules'])} 条  (category={fam})")

    print(f"\n合计 {total} 条规则，输出到 {args.out}")


if __name__ == "__main__":
    main()
