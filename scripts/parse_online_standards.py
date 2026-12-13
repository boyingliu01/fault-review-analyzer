#!/usr/bin/env python3
"""解析「公司在线规范库」拉取的 markdown，生成结构化 *_standards.json。

数据来源：内部平台文档中心 API（bookId=299，公司在线规范库），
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
    # ======================================================================
    # 2026-12-02 补齐：此前 DOC_MAP 只登记 16/59 篇，其余 43 篇**从未进入在线
    # 解析管道**。其中 Java 语言编码规范、Python/Golang/ES5/ES6、全部 6 篇安全
    # 规范等只存在于旧 PDF 管道产物里（#63 已证实那份与在线源不一致），等于用
    # 过期判据做召回。下面按规范域成组补齐，前缀保持唯一（id = prefix-seq）。
    # ======================================================================
    # —— Java 语言（在线最新版；旧 PDF 产物 java_coding_standards.json 保留不动）——
    119586: ("java_online_coding", "java_online_coding_standards.json", "JAVA", "Java语言编码规范"),
    # —— 语言族（Python / Golang / JS）——
    20132: ("python_coding", "python_coding_standards.json", "PYTHON", "Python语言编码规范"),
    24257: ("golang_coding", "golang_coding_standards.json", "GOLANG", "Golang语言编码规范"),
    4083: ("es5_coding", "es5_coding_standards.json", "ES5", "JavaScript(ES5)语言编码规范"),
    4084: ("es6_coding", "es6_coding_standards.json", "ES6", "JavaScript(ES6)语言编码规范"),
    # —— 数据库：设计分册（各库的模型/设计规范）——
    # ⚠️ 产物名**不能**叫 database_design_standards.json：那是 12 条 `hand_authored`
    # 运营层规范（#51 REQ-6），由 tests/knowledge/test_database_standards.py 锁定
    # DB- 前缀与 applies_to 枚举，与本在线链路无关。写入同名会静默覆盖它。
    4060: (
        "database_design_online_all",
        "database_design_online_all_standards.json",
        "DBDESIGN-ORACLE",
        "数据库模型设计规范(Oracle分册)",
    ),
    4063: (
        "database_design_online_all",
        "database_design_online_all_standards.json",
        "DBDESIGN-MYSQL",
        "数据库模型设计规范(MySQL分册)",
    ),
    121314: (
        "database_design_online_all",
        "database_design_online_all_standards.json",
        "DBDESIGN-PG",
        "数据库模型设计规范(PostgreSQL分册)",
    ),
    234132: (
        "database_design_online_all",
        "database_design_online_all_standards.json",
        "DBDESIGN-CH",
        "(公开评审)数据库模型设计规范(ClickHouse分册)",
    ),
    # —— 数据库：SQL / 运维的其余分册 ——
    4065: (
        "database_ops",
        "database_ops_standards.json",
        "DBOPS-MYSQL",
        "数据库运维和安全规范(MySQL分册)",
    ),
    4068: (
        "database_ops",
        "database_ops_standards.json",
        "DBOPS-TIMESTEN",
        "数据库运维规范(TimesTen分册)",
    ),
    121312: (
        "database_ops",
        "database_ops_standards.json",
        "DBOPS-PG",
        "数据库运维规范(PostgreSQL分册)",
    ),
    121316: (
        "sql_development",
        "sql_development_standards.json",
        "SQL-PG",
        "SQL开发规范(PostgreSQL分册)",
    ),
    4076: (
        "database_ops",
        "database_ops_standards.json",
        "DBOPS-REDIS",
        "数据库运维规范(Redis分册)",
    ),
    281219: (
        "elasticsearch_design",
        "elasticsearch_design_standards.json",
        "ES-DESIGN",
        "Elasticsearch设计规范",
    ),
    # —— 移动端（Java 版安卓；Kotlin/Swift/RN 见上）——
    23632: (
        "android_java_coding",
        "android_java_coding_standards.json",
        "ANDROID-JAVA",
        "安卓开发规范（Java）",
    ),
    # —— 国际域平台与接入 ——
    217530: (
        "international_platform",
        "international_platform_standards.json",
        "ZDUBBO",
        "ZDubbo开发规范（国际域）",
    ),
    236284: (
        "international_platform",
        "international_platform_standards.json",
        "TIMER",
        "ExampleProduct V8 Timer 产品开发规范（国际域）",
    ),
    239674: (
        "international_platform",
        "international_platform_standards.json",
        "DMS",
        "ExampleProduct  R9 DMS 产品开发规范（国际域）",
    ),
    259160: (
        "international_platform",
        "international_platform_standards.json",
        "ZMQ",
        "ZMQ 产品开发规范（国际域）",
    ),
    259603: (
        "international_platform",
        "international_platform_standards.json",
        "TRACELOG",
        "调用链日志接入和配置规范（国际域）",
    ),
    261445: (
        "devops_online",
        "devops_online_standards.json",
        "DEVOPS-DEV",
        "DevOps接入规范-ZCM应用研发分册",
    ),
    261446: (
        "devops_online",
        "devops_online_standards.json",
        "DEVOPS-OPS",
        "DevOps接入规范-ZCM应用运维规范分册",
    ),
    # —— 配置管理 ——
    # 三篇（发布项标识 107411 / Java 框架版本 102066 / 国内域 136592）实测均为
    # **流程性文档，零条带等级条款**（`grep -c '【强制|推荐|建议|参考|禁止】'` = 0），
    # 登记进来只会产出一个空库并让召回端多一个噪声家族，故不映射。
    # —— 安全（在线最新版；旧 PDF 产物 security_standards.json 保留不动）——
    53492: ("security_online", "security_online_standards.json", "SEC-JAVA", "Java编码规范-安全篇"),
    53491: ("security_online", "security_online_standards.json", "SEC-WEB", "WEB应用安全开发规范"),
    4082: ("security_online", "security_online_standards.json", "SEC-CPP", "C/C++编码规范-安全篇"),
    4085: (
        "security_online",
        "security_online_standards.json",
        "SEC-REDLINE",
        "产品安全红线管理规定",
    ),
    4086: ("security_online", "security_online_standards.json", "SEC-DESIGN", "产品设计安全规范"),
    4087: ("security_online", "security_online_standards.json", "SEC-DEV", "产品研发安全规范"),
    4088: ("security_online", "security_online_standards.json", "SEC-OPS", "交付运维安全规范"),
    4089: ("security_online", "security_online_standards.json", "SEC-OSS", "开源软件管理规范"),
    260696: (
        "security_online",
        "security_online_standards.json",
        "SEC-3P",
        "第三方软件（组件）管理规范",
    ),
}

FAMILY_META = {
    "sql_development": {
        "name": "SQL开发规范（公司在线规范库）",
        "description": (
            "公司在线规范库 SQL 开发规范各数据库分册（MySQL/Oracle/QMDB/TimesTen），"
            "涵盖 SQL 书写、索引规约、SQL 规约（空值、事务、分页、隐式转换等）。"
            "结构变更类 DDL 规范见 database_design 类目。"
        ),
    },
    "database_ops": {
        "name": "数据库运维规范（公司在线规范库）",
        "description": "公司在线规范库数据库运维规范（Oracle/QMDB/PHOENIX-HBASE 分册）。",
    },
    "database_design_online": {
        "name": "数据库设计和开发规范（公司在线规范库·Redis 分册，建设中）",
        "description": "公司在线规范库 Redis 分册设计和开发规范（原文标注「建设中」）。",
    },
    "java_runtime": {
        "name": "Java虚拟机运维规范（公司在线规范库）",
        "description": "公司在线规范库 Java 虚拟机运维规范。",
    },
    "cpp_coding": {
        "name": "C++编程规范（公司在线规范库）",
        "description": "公司在线规范库 C++ 编程规范（原则/规则）。",
    },
    "ios_coding": {
        "name": "iOS开发规范（公司在线规范库）",
        "description": "公司在线规范库 iOS(Objective-C) 开发规范。",
    },
    "android_coding": {
        "name": "安卓开发规范（Kotlin，公司在线规范库·公开评审）",
        "description": "公司在线规范库安卓(Kotlin)开发规范（原文标注「公开评审」）。",
    },
    "rn_coding": {
        "name": "React-Native开发规范（公司在线规范库·公开评审）",
        "description": "公司在线规范库 React-Native 开发规范（原文标注「公开评审」）。",
    },
    "react_coding": {
        "name": "React开发规范（公司在线规范库）",
        "description": "公司在线规范库 React 开发规范。",
    },
    "vue_coding": {
        "name": "Vue开发规范（公司在线规范库）",
        "description": "公司在线规范库 Vue 开发规范。",
    },
    "framework_dev": {
        "name": "框架开发规范（公司在线规范库·国际域）",
        "description": "公司在线规范库框架开发规范（国际域）。",
    },
    # —— 2026-12-02 补齐的家族（见 DOC_MAP 注释）——
    "java_online_coding": {
        "name": "Java语言编码规范（公司在线规范库·在线最新版）",
        "description": (
            "公司在线规范库 Java 语言编码规范正文的在线解析结果。"
            "与旧 PDF 管道产出的 java_coding_standards.json 并存：后者是历史产物，"
            "字段与条目数与之不同（见 #63/#90），新链路以本家族为准。"
        ),
    },
    "python_coding": {
        "name": "Python语言编码规范（公司在线规范库）",
        "description": "公司在线规范库 Python 语言编码规范。",
    },
    "golang_coding": {
        "name": "Golang语言编码规范（公司在线规范库）",
        "description": "公司在线规范库 Golang 语言编码规范。",
    },
    "es5_coding": {
        "name": "JavaScript(ES5)语言编码规范（公司在线规范库）",
        "description": "公司在线规范库 JavaScript ES5 语言编码规范。",
    },
    "es6_coding": {
        "name": "JavaScript(ES6)语言编码规范（公司在线规范库）",
        "description": "公司在线规范库 JavaScript ES6 语言编码规范。",
    },
    "database_design_online_all": {
        "name": "数据库模型设计规范（公司在线规范库·各库分册）",
        "description": (
            "公司在线规范库数据库模型设计规范各分册（Oracle/MySQL/PostgreSQL/ClickHouse），"
            "涵盖命名、类型、主键索引、范式与反范式、分区等结构设计约定。"
        ),
    },
    "elasticsearch_design": {
        "name": "Elasticsearch设计规范（公司在线规范库）",
        "description": "公司在线规范库 Elasticsearch 设计规范。",
    },
    "android_java_coding": {
        "name": "安卓开发规范（Java，公司在线规范库）",
        "description": "公司在线规范库安卓(Java)开发规范。与 Kotlin 版 android_coding 并列。",
    },
    "international_platform": {
        "name": "国际域平台与接入规范（公司在线规范库）",
        "description": (
            "公司在线规范库国际域平台类规范合集：ZDubbo / Timer / R9 DMS / ZMQ / 调用链日志接入。"
            "同族多分册共用一个产物文件，靠 id 前缀区分来源分册。"
        ),
    },
    "devops_online": {
        "name": "DevOps接入规范（公司在线规范库）",
        "description": "公司在线规范库 DevOps 接入规范（ZCM 应用研发 / 应用运维分册）。",
    },
    "config_mgmt": {
        "name": "配置管理规范（公司在线规范库）",
        "description": "公司在线规范库配置管理类规范（国内域/国际域发布项标识、Java 后台框架版本发布）。",
    },
    "security_online": {
        "name": "安全规范（公司在线规范库·在线最新版）",
        "description": (
            "公司在线规范库安全类规范正文的在线解析结果：Java/WEB/C++ 安全编码篇、"
            "产品安全红线、设计/研发/交付运维安全、开源与第三方组件管理。"
            "与旧 PDF 管道产出的 security_standards.json 并存，新链路以本家族为准。"
        ),
    },
}


def _strip_md(text: str) -> str:
    """去除 markdown 强调/HTML 标签，压平空白。"""
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("**", "").replace("*", "").replace("`", "")
    return re.sub(r"\s+", " ", text).strip()


#: LaTeX 着色标记：`$\color{#ff0000}强制$` / `$\color{008000}推荐$`。
#: 文档站用它在正文里标红/标绿，等级词被包在 `$` 与 `\color{...}` 之间。
_LATEX_COLOR_RE = re.compile(r"\$?\s*\\color\{[^}]*\}\s*")


def _strip_level_markup(inside: str) -> str:
    """把 `【】` 里的渲染装饰剥掉，只留等级词本身。

    覆盖两种在线库里真实出现的写法（见 `_explicit_level` 的注释）：
    ① LaTeX 着色 `$\\color{#ff0000}强制$` → `强制`；② 加粗 `**强制**` → `强制`。
    """
    return _strip_md(_LATEX_COLOR_RE.sub("", inside).replace("$", ""))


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
    r"""`【()】` 里就是等级词（SQL/C++ 类）时的 (lvl, title, code_seq)。

    在线库同一含义的等级标记有多种写法：除了裸 `强制`，还有被 LaTeX 着色包起来的
    `$\color{#ff0000}强制$`（PostgreSQL 运维分册 29 处）与加粗的 `**强制**`
    （ZMQ 开发规范 14 处）。早期只做精确相等比较，这些写法全部落进"编号型"分支，
    最终被当成无等级内容丢弃 —— 实测 43 条真实规范条款因此从未入库（#90）。
    判等前先剥掉渲染标记，语义不变、判定口径统一。
    """
    word = _strip_level_markup(inside)
    if word not in LEVEL_WORDS:
        return None
    return word, re.sub(r"^[：:]\s*", "", after).strip(), ""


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

#: 段落式规则正文的最短长度。`【强制】` 单独成行、或只剩几个标点的行不是条款，
#: 收进来只会把目录标题污染成规则。
_MIN_PARA_BODY = 4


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


#: 说明段的起始标记。在线库里同一语义有五种写法（实测全库 423 条含说明段）：
#:   `说明：…` / `说明 …` / `重点说明：…` / `巡检说明: …` / `> 说明：…`（引用块内）
#: 必须以「（重点|巡检）?说明」开头，且后面紧跟冒号或空白——否则会把正文里
#: 偶然出现的"说明"两字（如"无说明段的普通规则"里的"无"+说明）误判成段首。
#: 允许前面有 markdown 强调标记（`**说明：**` 是全库实测存在的第 5 种写法）。
#: 段首必须是词边界：`说明` 之前不能紧贴汉字。否则 `备注说明：` 会被切在"备注"
#: 之后，把"备注"误当正文——实测该形态存在于 J000124 的 `**说明：**`。
_EXPLAIN_RE = re.compile(r"(?<![\u4e00-\u9fff])(?:重点|巡检)?说明(?=\s|[:：])")

#: 疑似说明段段首但未被 `_EXPLAIN_RE` 覆盖的形态（如未来的 `备注说明：`）。
#: 命中即打印告警——**静默漏切**会让说明段悄悄留在正文里，
#: 而下游靠"有没有 description"判断是否可执行判据（Delphi 走查 TC-03）。
_UNMATCHED_EXPLAIN_RE = re.compile(r"(?:^|[\s。；;])[^\s：:，。]{2,4}说明\s*[:：]")

#: 未匹配告警去重用的集合（同一篇文档里相同形态只报一次）。
_WARNED_UNMATCHED: set[str] = set()


def _warn_unmatched_explain(content: str) -> None:
    """疑似说明段段首却没被覆盖 ⇒ 打一次告警，便于发现新的排版变体。"""
    hit = _UNMATCHED_EXPLAIN_RE.search(content)
    if not hit:
        return
    marker = hit.group(0).strip()
    if marker in _WARNED_UNMATCHED:
        return
    _WARNED_UNMATCHED.add(marker)
    print(
        f"[WARN] 未识别的说明段段首「{marker}」——该条说明段未切出，"
        f"若这是新的排版变体，请把它加进 _EXPLAIN_RE（#90）",
        file=sys.stderr,
    )


def split_three_segments(content: str) -> tuple[str, str]:
    """把正文切成 (正文, 说明段)，实现 #90 要求的三段切分。

    三段指 **标题 / 正文 / 说明**。标题本来就是 `title` 字段；此前「说明」段一直
    混在 `content` 里，导致 LLM 精排与 HTML 报告能判断"该加锁"，却给不出
    "该加哪种锁、重试几次"这类**可执行判据**（J000020 的说明段正是选型依据）。

    只切一次：说明段之后的内容整体归入说明（它通常包含案例、反例、巡检建议），
    再往下切会破坏语义。找不到标记时说明段为空串，正文原样返回。
    """
    # 先剥掉 markdown 强调标记再找段首：`**说明：**` 是实测存在的第 5 种写法。
    plain = re.sub(r"\*\*|__", "", content)
    m = _EXPLAIN_RE.search(plain)
    if not m:
        _warn_unmatched_explain(content)
        return content.strip(), ""
    if m.start() == 0:
        # 整条就是说明段（全库 420 条：PHOENIX/ES 等分册把巡检建议写在段首）。
        # 仍切出来 —— 但正文不能留空，否则下游按 content 做召回的那一侧会丢内容。
        # 裁定：说明段独立成字段，`content` 保留同一段文本作为兜底。
        whole = content.strip()
        return whole, whole
    return content[: m.start()].strip(), content[m.start() :].strip()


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
    body, explain = split_three_segments(content)
    return {
        "id": rid,
        "category": name,
        "subcategory": subcat,
        "title": title,
        "content": body[:800],
        # 三段切分（#90）：说明段独立成字段。
        #
        # ⚠️ 字段契约（Delphi 走查 TC-02/FC-02 要求写明）：
        #   · `content` 是**唯一**用于召回的正文（`StandardsMatcher._rule_to_document`
        #     只拼 `title` + `content`），`description` **不参与**召回打分；
        #   · 对"整条即说明"的规则（全库 382 条），两者取同一段文本——
        #     这是**有意的兜底**，不是重复：`content` 为空会让按正文召回的一侧丢内容。
        #   · 因此下游若要拼接两者，必须先判等（`if description != content`），
        #     否则同一段文字会被计入两次。该约束由
        #     `tests/knowledge/test_parse_online_three_segments.py` 的
        #     `test_content_is_the_only_recall_field` 锁定。
        "description": explain[:800],
        "level": _LEVEL_NORMALIZE.get(level, "推荐"),
        # 契约：id 必须等于 code（见 test_ids_unique_and_match_code）。
        "code": rid,
        # 原文规则号（如"规则2-1"），仅供人工追溯，不是契约字段。
        "code_seq": code_seq or rid,
        "examples": [],
        "source_doc_id": doc_id,
        "source_book_id": 299,
    }


#: 锚点式条款：`- [2.1](2.1) <a name="2.1"></a>使用 4 个空格作为缩进…`。
#: JavaScript(ES5/ES6) 两篇整篇采用这种排版：目录序号 + 锚点 + 条款正文，
#: 等级靠正文措辞推断（`_infer_level`）。全库实测 270 条。
_ANCHOR_RULE_RE = re.compile(r"^-\s*\[(\d+(?:\.\d+)+)\]\([^)]*\)\s*<a name=\"[^\"]*\"></a>\s*(.+)$")


def _rule_from_anchor(raw_line: str, level: int, section_stack: dict[int, str]) -> tuple | None:
    """锚点式条款行 → (title, content, lvl, subcat, code_seq)；不匹配返回 None。"""
    m = _ANCHOR_RULE_RE.match(raw_line.strip())
    if not m:
        return None
    body = _strip_md(m.group(2))
    if len(body) < _MIN_PARA_BODY:
        return None
    return body[:120], body, _infer_level(body), _subcategory(section_stack, level, ""), m.group(1)


#: 条款式标题：标题正文本身就是条款（如 `### 禁止产品中存在后门`）。
#: 安全红线、DevOps 接入这类文档不给条款编等级标记，而是用祈使句做标题；
#: 全库实测 32 条，涉及 8 篇。这类标题一律按"强制"入库 —— 祈使句是硬性要求。
_IMPERATIVE_RE = re.compile(r"^(禁止|严禁|必须|不得|不可)")


def _imperative_heading(
    htext: str,
    level: int,
    section_stack: dict[int, str],
    lines: list[str],
    i: int,
) -> tuple[str, str, str, str, str] | None:
    """祈使句式标题 → (title, content, "强制", subcat, "")；非祈使句返回 None。

    只认**标题正文以祈使动词开头**这一种形态。`### 实施要求`/`### 处罚要求`
    这类普通章节标题不匹配，仍走 section_stack。
    """
    title = _strip_md(htext)
    if not _IMPERATIVE_RE.match(title):
        return None
    content = " ".join(_content_lines(lines, i)).strip() or title
    return title, content, "强制", _subcategory(section_stack, level, ""), ""


def _rule_from_heading(
    m: re.Match[str],
    htext: str,
    level: int,
    section_stack: dict[int, str],
    name: str,
    lines: list[str],
    i: int,
) -> tuple[str, str, str, str, str] | None:
    """把一个规则标题转成 (title, content, level_word, subcat, code_seq)。

    两种标题都算规则：① 含 `【】` 等级/编号标记的（主流）；② 祈使句式标题
    （`### 禁止…` / `### 必须…`，见 `_IMPERATIVE_RE`）。

    返回 None 表示这不是规则标题（普通章节标题），调用方只更新 section_stack。
    """
    bm = BRACKET_RE.search(htext)
    if not bm:
        return _imperative_heading(htext, level, section_stack, lines, i)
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


#: 段落式规则里等级标记之前的合法前缀：序号（`1)`/`1）`/`1.`/`1、`）、项目符号、
#: 加粗/斜体的 `*`，以及 `<font …>` 这类行内 HTML。在线库五种写法都真实出现过：
#:   `【强制】…`（行首）、`1) 【强制】…`（Python/安卓）、`<font style=…>【强制】…</font>`
#:   （ClickHouse）、`***【强制】*** …`（Java 编码规范）、`【$\color{…}强制$】…`。
_PARA_PREFIX_RE = re.compile(r"^(?:[\d]+[).、]\s*|[-*+•]\s*|[*_]{1,3}\s*|<font[^>]*>\s*)*")


def _is_non_rule_line(stripped: str) -> bool:
    """明显不是条款正文的行：空行、标题、表格、引用、图片。"""
    return not stripped or stripped.startswith(("#", "|", ">", "!"))


def _deepest_subcategory(section_stack: dict[int, str], name: str) -> str:
    """取"最近一级章节名"作为 subcategory（非标题行用）。

    `_subcategory` 的判据是 `lv < level`，所以非标题行要传"比当前最深层再深一级"，
    否则会取不到任何章节、退化成文档名。
    """
    return _subcategory(section_stack, max(section_stack) + 1 if section_stack else 1, name)


def _rule_from_paragraph(
    raw_line: str,
    section_stack: dict[int, str],
    name: str,
) -> tuple[str, str, str, str, str] | None:
    r"""正文段落式规则 `[前缀]【等级】正文…` 的 (title, content, lvl, subcat, code_seq)。

    在线库里等级标记并不总在标题行：大量条款**只在正文段落开头**标等级
    （`【$\color{#ff0000}强制$】禁止在业务高峰期…`）。`parse_doc` 原先只看标题行，
    这类条款整批漏掉（#90 实测 43 条）。

    判据从严，避免把 `【例外】…`/`【人工检查】…`/`【红线详解】：…` 这类
    **条款内的补充说明**误收成新规则：`】` 里的内容剥掉渲染标记后必须**恰好**是等级词。
    等级标记后必须还有正文（`【强制】` 单独成行不算一条规则）。
    """
    stripped = raw_line.strip()
    if _is_non_rule_line(stripped):
        return None
    # 剥掉序号/项目符号/加粗/font 前缀后，`【` 必须在开头。
    bm = BRACKET_RE.match(_PARA_PREFIX_RE.sub("", stripped))
    if not bm:
        return None
    lvl = _strip_level_markup(bm.group(1))
    if lvl not in LEVEL_WORDS:
        return None
    body = _strip_md(_PARA_PREFIX_RE.sub("", stripped)[bm.end() :])
    if len(body) < _MIN_PARA_BODY:
        return None
    return body[:120], body, lvl, _deepest_subcategory(section_stack, name), ""


#: 一种排版下的单条规则：(title, content, lvl, subcat, code_seq)。
_ParsedRule = tuple[str, str, str, str, str]


def _parsed_from_body_line(
    raw_line: str, section_stack: dict[int, str], name: str
) -> _ParsedRule | None:
    """非标题行的规则：正文段落式，或锚点式（ES5/ES6 整篇采用后者）。"""
    para = _rule_from_paragraph(raw_line, section_stack, name)
    if para is not None:
        return para
    return _rule_from_anchor(raw_line, _stack_depth(section_stack), section_stack)


def _stack_depth(section_stack: dict[int, str]) -> int:
    """ "比当前最深层章节再深一级"的层级，供非标题行查 subcategory。"""
    return max(section_stack) + 1 if section_stack else 1


def _parsed_from_heading(
    m: re.Match[str],
    raw_line: str,
    section_stack: dict[int, str],
    name: str,
    lines: list[str],
    i: int,
) -> _ParsedRule | None:
    """标题行的规则；普通章节标题只是更新 section_stack，返回 None。"""
    level = len(m.group(1))
    htext = m.group(2).strip()
    parsed = _rule_from_heading(m, htext, level, section_stack, name, lines, i)
    if parsed is None:
        _push_section(section_stack, level, htext)
    return parsed


def parse_doc(doc_id: int, name: str, text: str, prefix: str) -> list[dict]:
    """解析单篇 markdown，返回规则列表（标题式 + 正文段落式 + 锚点式三种排版）。"""
    lines = text.splitlines()
    rules: list[dict] = []
    # 记录各级最近的非规则标题，用于推断 subcategory
    section_stack: dict[int, str] = {}

    for i, raw_line in enumerate(lines):
        m = HEADING_RE.match(raw_line.rstrip().strip())
        parsed = (
            _parsed_from_heading(m, raw_line, section_stack, name, lines, i)
            if m is not None
            else _parsed_from_body_line(raw_line, section_stack, name)
        )
        if parsed is None:
            continue
        title, content, lvl, subcat, code_seq = parsed
        seq = len(rules) + 1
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
        "source": "公司在线规范库（内部平台文档中心 API，bookId=299）",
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


def _output_name(fam: str) -> str:
    """该 family 的产物文件名，取自 DOC_MAP **登记的名字**而不是 `{fam}_standards.json`。

    早期这里按 family slug 拼文件名，DOC_MAP 的第二个字段（文件名）被丢弃，
    于是想把某个 family 写到别的文件（例如避开同名的手工入库文件）就不可能。
    现在以登记值为准，家族名与文件名可以不同；同一 family 的登记名不一致时
    以首个为准（构造上不应发生）。
    """
    for _fam, fname, _prefix, _cat in DOC_MAP.values():
        if _fam == fam:
            return fname
    return f"{fam}_standards.json"


def _write_families(families: dict[str, dict], out: Path) -> int:
    """按 family 落盘 JSON（规则按 id 排序），返回总规则数。"""
    total = 0
    for fam, doc in families.items():
        out_fp = out / _output_name(fam)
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
