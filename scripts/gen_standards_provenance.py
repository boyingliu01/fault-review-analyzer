#!/usr/bin/env python3
"""生成/核对规范库的**出处清单** `data/standards/production/standards_provenance.json`（issue #63）。

## 要解决的是哪一个"不可复现"

入库的 `java_coding_standards.json` 有 **143** 条，而用 `scripts/parse_standards.py` 从
**唯一登记的输入** `docs/规范库内容.txt` 重跑只能得到 **132** 条。此前仓库里对这个事实的
防护只有"条数下界 135"（`tests/knowledge/standards_fixtures.py`），它有两个洞：

1. **下界盖不住成员**：135 只防"缩水成个位数"，143 与 132 之间的 11 条差、以及逐条内容差异，
   它一条都看不见；
2. **没人说清那 11 条是从哪来的**：于是"规范库是安全规则的下界"这句话无法审计。

本脚本把这两件事变成机器可判假的事实：逐条给出 provenance（可复现 / 字段漂移 / 仅在入库文件里 /
可由登记输入推出但入库没有），并为"仅在入库文件里"的每一条**强制要求一条登记理由**
——理由缺失即 `exit 1`，宁可让人停下登记，也不放一条说不清来源的规则进库。

## 口径（2026-10-06 实测，写死在下面的登记表里）

- 11 条差集中，8 条的 **id 字面串**出现在 `docs/公司在线规范库-Java编码规范.pdf` 的文本层里；
  但该 PDF 的提取文本**严重交错**（`4.1.1. J000128""` 这类），只有 id 可辨认，
  标题与正文无法逐字核对 ⇒ 只能说"id 对得上"，不能说"内容已核实"。
  更关键的是**该 PDF 未入库**（`git ls-files` 无），换一台机器就无从复核。
- 其余 3 条（`J000129`/`J000131`/`J000134`）在登记输入和两份本机 PDF 的提取文本里**都找不到**。
- 132 条交集里 **116** 条至少一个字段与重跑结果不一致（`content` 112 条、`title` 62 条）。
  本脚本逐条标注 `whitespace`（去掉全部空白就相等）与 `text`（去空白也不等），
  不再靠肉眼估"多半只是空格"——实测 `content` 差异里 **79 条是 text**，不是空格能解释的。
- **差异的成因有指纹**：8 条入库规则的标题/正文里带着 PDF 页脚串
  （"版权所有"/"科技股份有限公司"），而 `docs/规范库内容.txt` 里搜不到这两个串（实测 0 次）
  ⇒ 入库那份出自更早的"直接吃 PDF 文本层"的管道，**不是**当前 `parse_standards.py` 的产物。

## 用法

    python scripts/gen_standards_provenance.py --write     # 生成清单（登记表不全时拒绝写）
    python scripts/gen_standards_provenance.py --check     # 只读核对：清单与现实/与登记表一致即 exit 0
    python scripts/gen_standards_provenance.py --stability # 只读：解析与清单各跑两次必须逐字节相同（AC1）

## 清单里不许出现"本机事实"

Delphi 式自审（2026-10-06）：清单曾记录 `present_on_this_machine`（两份 PDF 在本机是否存在）。
它是**宿主状态**，不是仓库事实 ⇒ 入库那份清单在我机器上生成、在 fresh checkout 上必然不等
⇒ `--check` 会变成一条"依赖开发机恰好装着 PDF"的恒红/恒绿假门禁（本仓在 `NO_PROXY`、
`core.hooksPath` 上踩过同形坑）。现只记 `git_tracked`，"本机曾有"改为常量说明。

清单里**不写时间戳**：同一棵树重复生成必须逐字节相同，否则它自己就是一条会漂移的事实源。
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

# Windows 中文环境的默认 stdio 编码是 cp936；本脚本会打印 ✅/❌/emoji，
# 不切 UTF-8 会在打印处 UnicodeEncodeError（与用哪个 shell 无关）。
for _std_stream in (sys.stdout, sys.stderr):
    _reconfigure = getattr(_std_stream, "reconfigure", None)
    if _reconfigure is not None:
        _reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "standards-provenance-v1"
GENERATOR = "scripts/gen_standards_provenance.py"

#: 登记输入：**能重跑**的只有这些。清单里逐条 provenance 的判据全部由它们推出。
#: 第二条（2026-10-14 新增）是「公司在线规范库」的 markdown 原文目录，由
#: `scripts/fetch_standards_online.py` 从内部平台文档中心 API（bookId=299）拉取。
REGISTERED_INPUTS: tuple[str, ...] = (
    "docs/规范库内容.txt",
    "data/standards/online-source/docs",
)
#: 本机存在但**未入库**的来源：写在这里是为了让"为什么复核不了"也是清单里的一条事实。
UNREGISTERED_INPUTS: tuple[str, ...] = (
    "docs/公司在线规范库.pdf",
    "docs/公司在线规范库-Java编码规范.pdf",
)
#: 关于上面两份 PDF 的**常量**说明（不是当场探测，因此换机也逐字节相同）。
UNREGISTERED_NOTE = (
    "生成本清单的开发机上曾有这两份 PDF（2026-10-06 取证），但都不在 git 索引里"
    "⇒ 换机/fresh checkout 无法复核其内容"
)

STANDARDS_DIR = ROOT / "data" / "standards" / "production"
MANIFEST_RELPATH = "standards_provenance.json"
PARSE_SCRIPT = ROOT / "scripts" / "parse_standards.py"

#: 逐条比对的字段（`id` 本身是键，`examples` 两侧都是空列表故不比）。
DRIFT_FIELDS: tuple[str, ...] = ("category", "subcategory", "title", "content", "level")

#: 页脚噪声标记：入库文本里出现它们 = 那条规则是从 **PDF 文本层**取的
#: （`docs/规范库内容.txt` 里没有这些串，实测 0 次）。这是"入库那份不是当前管道产物"的指纹。
FOOTER_MARKERS: tuple[str, ...] = ("版权所有", "科技股份有限公司")

_ID_HIT_JAVA_PDF = "id 字面串出现在 docs/公司在线规范库-Java编码规范.pdf 的文本层"
_ID_MISS_ANY = "登记输入与两份本机 PDF 的提取文本里都找不到该 id"
_NOT_IN_REGISTERED = "不在登记输入 docs/规范库内容.txt 中（重跑恒得不含它）"

#: #66 处置标记（2026-10-09 裁定：降级登记）。这 3 条按 issue #66 三选一路径走了
#: 「降级登记」：不删数据、不改 MIN_RULES，但状态从"一句话说明"升级为正式
#: **unverified** 终局登记 —— 复核已到头（见 _UNVERIFIED_EVIDENCE），无源可考，
#: 消费方（规则引擎/报告）应将其视为未核实规则决定是否放行。
_UNVERIFIED_EVIDENCE = (
    "2026-10-09 pdftotext 复核收口：Java 版 PDF 文本层的 J0001xx 全集为 "
    "101-128/130/132/133/135/136（不含本条）；全库版文本层 J0001xx 最高只到 J000127；"
    "内容关键词（全量拷贝/内部配置文件、Spring Boot 启动时、Merge Request/算法复杂度）"
    "在两份提取文本与登记输入中零命中 ⇒ id 与内容在所有本机可得来源均不存在，来源不可考"
)

#: 结构化 unverified 面（#66 CI-02，PUSH9 R1 C）：消费方（规则引擎/报告）不应做
#: 字符串前缀匹配 —— 这里是唯一登记点，manifest 会在 files[name] 下展开同名键。
UNVERIFIED_IDS: frozenset[str] = frozenset({"J000129", "J000131", "J000134"})

#: **人工拟定**的规范文件（来源不是解析管道）：不做 reparse 比对，只登记出处声明。
#: #51 REQ-6（v0.8.0）起 database_design 规则由「内部平台开放API文档 + 人工拟定」入库，
#: 登记输入（docs/规范库内容.txt）复现不出它们——走 reparse 比对只会把整份文件
#: 判成 shipped_only。此处声明出处后按 hand_authored 语义生成清单条目。
HAND_AUTHORED_FILES: dict[str, str] = {
    "database_design_standards.json": (
        "内部平台开放API文档 + 人工拟定（#51 REQ-6，v0.8.0 入库）；"
        "每条规则的 applies_to 引用 sql_change_analyzer 的 SqlStatementCategory 枚举"
    ),
}

#: **在线规范库管道**产出的文件（2026-10-14 引入）。生成链路：
#: `bookId=299` 目录树 → `scripts/fetch_standards_online.py` 拉 markdown →
#: `scripts/parse_online_standards.py` 解析 → `data/standards/production/{file}`。
#: 与 `HAND_AUTHORED_FILES` 的区别：这些**能由登记输入复现**（输入 = online-source/docs/*.md），
#: 故按 `online_pipeline` 语义生成条目，附 `source` 出处声明与 `source_doc_ids`。
#: `ids_fn` 返回该文件应含的规则 id 集合——由 `--check` 当场重跑解析器核对，
#: 不符即判红（`collect_problems` 里的 online_pipeline 分支）。
_ONLINE_GENERATOR = "scripts/parse_online_standards.py"

ONLINE_PIPELINE_FILES: dict[str, dict[str, str]] = {
    "sql_development_standards.json": {
        "source": (
            "公司在线规范库（内部平台文档中心 API，bookId=299）→ SQL开发规范 "
            "MySQL/Oracle/QMDB/TimesTen 分册；原文 docId=4064/4061/4070/4067"
        ),
        "prefix": "SQL",
    },
    "database_ops_standards.json": {
        "source": (
            "公司在线规范库（bookId=299）→ 数据库运维规范 Oracle/QMDB/PHOENIX-HBASE 分册；"
            "原文 docId=4062/4342/47873"
        ),
        "prefix": "DBOPS",
    },
    "database_design_online_standards.json": {
        "source": "公司在线规范库（bookId=299）→ 数据库设计和开发规范(Redis分册)（建设中）；原文 docId=4075",
        "prefix": "DBDESIGN",
    },
    "java_runtime_standards.json": {
        "source": "公司在线规范库（bookId=299）→ Java虚拟机运维规范；原文 docId=4078",
        "prefix": "JVM",
    },
    "cpp_coding_standards.json": {
        "source": "公司在线规范库（bookId=299）→ C++编程规范；原文 docId=4081",
        "prefix": "CPP",
    },
    "ios_coding_standards.json": {
        "source": "公司在线规范库（bookId=299）→ iOS开发规范(Objective-C)；原文 docId=106581",
        "prefix": "IOS",
    },
    "android_coding_standards.json": {
        "source": "公司在线规范库（bookId=299）→ 安卓开发规范(Kotlin)（公开评审）；原文 docId=222705",
        "prefix": "KOTLIN",
    },
    "rn_coding_standards.json": {
        "source": "公司在线规范库（bookId=299）→ React-Native开发规范（公开评审）；原文 docId=222707",
        "prefix": "RN",
    },
    "react_coding_standards.json": {
        "source": "公司在线规范库（bookId=299）→ React开发规范；原文 docId=234140",
        "prefix": "REACT",
    },
    "vue_coding_standards.json": {
        "source": "公司在线规范库（bookId=299）→ Vue开发规范；原文 docId=261070",
        "prefix": "VUE",
    },
    "framework_dev_standards.json": {
        "source": "公司在线规范库（bookId=299）→ 框架开发规范（国际域）；原文 docId=287269",
        "prefix": "FRAMEWORK",
    },
    # —— 2026-12-02 补齐的在线家族（此前 DOC_MAP 只登记 16/59 篇，这些整批缺席）——
    "java_online_coding_standards.json": {
        "source": "公司在线规范库（bookId=299）→ Java语言编码规范（在线最新版）；原文 docId=119586",
        "prefix": "JAVA",
    },
    "python_coding_standards.json": {
        "source": "公司在线规范库（bookId=299）→ Python语言编码规范；原文 docId=20132",
        "prefix": "PYTHON",
    },
    "golang_coding_standards.json": {
        "source": "公司在线规范库（bookId=299）→ Golang语言编码规范；原文 docId=24257",
        "prefix": "GOLANG",
    },
    "es5_coding_standards.json": {
        "source": "公司在线规范库（bookId=299）→ JavaScript(ES5)语言编码规范；原文 docId=4083",
        "prefix": "ES5",
    },
    "es6_coding_standards.json": {
        "source": "公司在线规范库（bookId=299）→ JavaScript(ES6)语言编码规范；原文 docId=4084",
        "prefix": "ES6",
    },
    "database_design_online_all_standards.json": {
        "source": (
            "公司在线规范库（bookId=299）→ 数据库模型设计规范各分册；"
            "原文 docId=4060(Oracle)/4063(MySQL)/121314(PostgreSQL)/234132(ClickHouse)"
        ),
        "prefix": "DBDESIGN",
    },
    "elasticsearch_design_standards.json": {
        "source": "公司在线规范库（bookId=299）→ Elasticsearch设计规范；原文 docId=281219",
        "prefix": "ES-DESIGN",
    },
    "android_java_coding_standards.json": {
        "source": "公司在线规范库（bookId=299）→ 安卓开发规范（Java）；原文 docId=23632",
        "prefix": "ANDROID-JAVA",
    },
    "international_platform_standards.json": {
        "source": (
            "公司在线规范库（bookId=299）→ 国际域平台与接入规范；"
            "原文 docId=217530(ZDubbo)/236284(Timer)/239674(R9 DMS)/259160(ZMQ)/259603(调用链日志)"
        ),
        "prefix": "ZDUBBO",
    },
    "devops_online_standards.json": {
        "source": (
            "公司在线规范库（bookId=299）→ DevOps接入规范；"
            "原文 docId=261445(应用研发分册)/261446(应用运维分册)"
        ),
        "prefix": "DEVOPS-DEV",
    },
    "security_online_standards.json": {
        "source": (
            "公司在线规范库（bookId=299）→ 安全类规范（在线最新版）；"
            "原文 docId=53492(Java安全)/53491(WEB安全)/4082(C&C++安全)/4085(安全红线)/"
            "4086(设计安全)/4087(研发安全)/4088(交付运维安全)/4089(开源软件)/260696(第三方组件)"
        ),
        "prefix": "SEC-JAVA",
    },
}

#: **人工登记表**：入库有、但登记输入复现不出来的每一条，都必须在这里有一条理由。
#: 没登记就 `--write` 会被拒绝（fail-closed）——这正是 AC4 要的"哪些进了、哪些没进"的可审计面。
#: ⚠️ 表里只允许写**当场复核得出的事实**；复核不了的（如未入库 PDF 的正文）一律写明复核不了。
UNACCOUNTED_RULES: dict[str, dict[str, str]] = {
    "java_coding_standards.json": {
        "J00001601": f"{_NOT_IN_REGISTERED}；{_ID_HIT_JAVA_PDF}，"
        "但该 PDF 文本层严重交错、标题与正文无法逐字核对，且该 PDF 未入库（换机无法复核）",
        "J00007601": f"{_NOT_IN_REGISTERED}；{_ID_HIT_JAVA_PDF}，"
        "但该 PDF 文本层严重交错、标题与正文无法逐字核对，且该 PDF 未入库（换机无法复核）",
        "J000128": f"{_NOT_IN_REGISTERED}；{_ID_HIT_JAVA_PDF}，"
        "但该 PDF 文本层严重交错、标题与正文无法逐字核对，且该 PDF 未入库（换机无法复核）",
        "J000129": f"[unverified] {_NOT_IN_REGISTERED}；{_ID_MISS_ANY}（2026-10-06 首测）。"
        f"{_UNVERIFIED_EVIDENCE} ⇒ 处置：unverified（来源不可考，保留在库但不是已核实规则；"
        "如业务方后续提供原件可重新核实，见 issue #66）",
        "J000130": f"{_NOT_IN_REGISTERED}；{_ID_HIT_JAVA_PDF}，"
        "但该 PDF 文本层严重交错、标题与正文无法逐字核对，且该 PDF 未入库（换机无法复核）",
        "J000131": f"[unverified] {_NOT_IN_REGISTERED}；{_ID_MISS_ANY}（2026-10-06 首测）。"
        f"{_UNVERIFIED_EVIDENCE} ⇒ 处置：unverified（来源不可考，保留在库但不是已核实规则；"
        "如业务方后续提供原件可重新核实，见 issue #66）",
        "J000132": f"{_NOT_IN_REGISTERED}；{_ID_HIT_JAVA_PDF}，"
        "但该 PDF 文本层严重交错、标题与正文无法逐字核对，且该 PDF 未入库（换机无法复核）",
        "J000133": f"{_NOT_IN_REGISTERED}；{_ID_HIT_JAVA_PDF}，"
        "但该 PDF 文本层严重交错、标题与正文无法逐字核对，且该 PDF 未入库（换机无法复核）",
        "J000134": f"[unverified] {_NOT_IN_REGISTERED}；{_ID_MISS_ANY}（2026-10-06 首测）。"
        f"{_UNVERIFIED_EVIDENCE} ⇒ 处置：unverified（来源不可考，保留在库但不是已核实规则；"
        "如业务方后续提供原件可重新核实，见 issue #66）",
        "J000135": f"{_NOT_IN_REGISTERED}；{_ID_HIT_JAVA_PDF}，"
        "但该 PDF 文本层严重交错、标题与正文无法逐字核对，且该 PDF 未入库（换机无法复核）",
        "J000136": f"{_NOT_IN_REGISTERED}；{_ID_HIT_JAVA_PDF}，"
        "但该 PDF 文本层严重交错、标题与正文无法逐字核对，且该 PDF 未入库（换机无法复核）",
    },
    "security_standards.json": {},
}


def _sha256_dir(path: Path) -> str:
    """目录输入（在线规范库的 markdown 原文）的聚合哈希。

    对**排序后的 (相对路径, 内容哈希)** 汇总，保证"同一批文件换机逐字节同哈希"。
    缺了排序会随文件系统枚举顺序漂移。
    """
    agg = hashlib.sha256()
    for f in sorted(p for p in path.rglob("*") if p.is_file()):
        agg.update(f.relative_to(path).as_posix().encode("utf-8"))
        agg.update(b"\0")
        agg.update(f.read_bytes().replace(b"\r\n", b"\n"))
        agg.update(b"\0")
    return agg.hexdigest()


def _sha256(path: Path) -> str:
    # LF 归一：哈希标识"内容"而非"检出字节"。同一份 CRLF 文件在 Windows 检出是 CRLF、
    # 在 Linux 检出是 LF，裸 read_bytes 的哈希换机必不等（2026-10-06 CI 三版本实测）。
    if not path.exists():
        # 夹具树（`test_standards_provenance._FakeTree`）只造 java/security 两份，
        # 没有 online-source 目录。登记输入缺席时返回空串而不是抛 —— "存在性"由
        # `test_registered_input_is_tracked_and_hashed` 在真仓库上判，不由这里判，
        # 否则夹具树的红会盖住它真正要测的 java/security 形态。
        return ""
    if path.is_dir():
        return _sha256_dir(path)
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _git_tracked(rel: str, root: Path) -> bool:
    proc = subprocess.run(
        ["git", "ls-files", "--error-unmatch", "--", rel],
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode == 0


def _load_parse_script() -> Any:
    spec = importlib.util.spec_from_file_location("parse_standards_for_provenance", PARSE_SCRIPT)
    assert spec is not None and spec.loader is not None, f"无法加载 {PARSE_SCRIPT}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _online_reproduced() -> dict[str, set[str]]:
    """当场重跑 `parse_online_standards.py`，按文件名返回**应含**的规则 id 集合。

    这是 online_pipeline 文件的"可复现"判据：入库那份的 id 集合必须与之相等——
    少一条（静默缩水）或多一条（未登记）都判红。不依赖网络：输入是已入库的 markdown。
    """
    return _online_reproduced_at(ROOT / "data" / "standards" / "production")


def _load_module_at(script: Path, unique_name: str) -> Any:
    """按路径加载一个脚本模块（避免与已 import 的同名模块串味）。"""
    spec = importlib.util.spec_from_file_location(unique_name, script)
    assert spec is not None and spec.loader is not None, f"无法加载 {script}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _collect_family_ids(module: Any, src: Path, doc_id: str, meta: tuple[Any, ...]) -> set[str]:
    """解析一篇在线文档，返回它贡献的规则 id 集合（文件不存在则空集）。"""
    _fam, _fname, prefix, cat_name = meta
    fp = src / f"{doc_id}.md"
    if not fp.exists():
        return set()
    rules = module.parse_doc(doc_id, cat_name, fp.read_text(encoding="utf-8"), prefix)
    return {str(r["id"]) for r in rules}


def _online_reproduced_at(standards_dir: Path) -> dict[str, set[str]]:
    """按**给定规范目录**的兄弟位置定位 online-source（供 fake tree / 夹具调用）。

    规范目录形如 `<root>/data/standards/production`，其兄弟 `<root>/data/standards/online-source`
    才是输入。目录不存在时返回空 dict（夹具树没有该输入 ⇒ 不参与 online 复现核对），
    **不**抛异常——`_FakeTree` 只造 java/security 两份，不应被在线管道连判红。
    """
    src = standards_dir.parent / "online-source" / "docs"
    script = ROOT / _ONLINE_GENERATOR
    if not src.is_dir() or not script.is_file():
        return {}
    module = _load_module_at(script, "parse_online_for_provenance_at")
    families: dict[str, set[str]] = {}
    for doc_id, meta in module.DOC_MAP.items():
        fam = meta[0]
        ids = _collect_family_ids(module, src, doc_id, meta)
        # 产物名必须与解析器**写入时**同一来源（DOC_MAP 的第二个字段），
        # 不能按 `{fam}_standards.json` 拼：有 family 刻意写到别的文件名
        # （如 database_design 写成 _online_all_ 以避开同名的手工入库文件），
        # 拼错时这里会拿一个不存在的名字去比对，把整族判成"应含 0 条"。
        out_name = (
            module._output_name(fam) if hasattr(module, "_output_name") else f"{fam}_standards.json"
        )
        families.setdefault(out_name, set()).update(ids)
    return families


def _collapsed(text: str) -> str:
    """去掉**全部**空白后的形态（用来把"只是 PDF 换行/空格"与"真的不一致"分开）。"""
    return re.sub(r"\s+", "", text or "")


def _rule_drift(shipped: dict[str, Any], reparsed: dict[str, Any]) -> dict[str, str]:
    drift: dict[str, str] = {}
    for field in DRIFT_FIELDS:
        a, b = shipped.get(field), reparsed.get(field)
        if a == b:
            continue
        drift[field] = "whitespace" if _collapsed(str(a)) == _collapsed(str(b)) else "text"
    return drift


def _rules_by_id(path: Path) -> dict[str, dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return {str(rule["id"]): rule for rule in data.get("rules", [])}


def _footer_noise_ids(rules: dict[str, dict[str, Any]]) -> set[str]:
    """入库文本里带页脚串的规则 id（说明那份是从 PDF 文本层取的）。"""
    hit: set[str] = set()
    for rid, rule in rules.items():
        blob = f"{rule.get('title', '')}\n{rule.get('content', '')}"
        if any(marker in blob for marker in FOOTER_MARKERS):
            hit.add(rid)
    return hit


def _reproducible_two(parse: Any, lines: list[str]) -> dict[str, dict[str, dict[str, Any]]]:
    """从登记输入当场重跑两条 PDF 解析器，按文件名给出应有的规则表。"""
    return {
        "java_coding_standards.json": {
            str(r["id"]): r for r in parse.parse_java_standards(lines)["rules"]
        },
        "security_standards.json": {
            str(r["id"]): r for r in parse.parse_security_standards(lines)["rules"]
        },
    }


def _classify_ids_with(
    registry: dict[str, str],
    shipped: dict[str, dict[str, Any]],
    repro: dict[str, dict[str, Any]],
) -> tuple[list[str], dict[str, dict[str, str]], dict[str, str], list[str]]:
    """逐条比对入库与重跑结果，分成 (完全一致, 字段漂移, 有登记理由的仅入库, 无理由的)。"""
    identical: list[str] = []
    drift: dict[str, dict[str, str]] = {}
    shipped_only: dict[str, str] = {}
    missing_reasons: list[str] = []
    for rid, rule in shipped.items():
        if rid not in repro:
            reason = registry.get(rid)
            if reason:
                shipped_only[rid] = reason
            else:
                missing_reasons.append(rid)
            continue
        field_drift = _rule_drift(rule, repro[rid])
        if field_drift:
            drift[rid] = field_drift
        else:
            identical.append(rid)
    return identical, drift, shipped_only, missing_reasons


def _footer_block(shipped: dict[str, dict[str, Any]], source_text: str) -> dict[str, Any]:
    return {
        "markers": list(FOOTER_MARKERS),
        "shipped_ids": sorted(_footer_noise_ids(shipped)),
        "present_in_registered_input": any(marker in source_text for marker in FOOTER_MARKERS),
    }


def _pdf_pipeline_entry(
    name: str,
    shipped: dict[str, dict[str, Any]],
    repro: dict[str, dict[str, Any]],
    source_text: str,
) -> dict[str, Any]:
    """PDF 管道文件（java/security）的清单条目。

    `origin` 是**必填字段**：消费方（以及 Delphi 走查 TC-01 的对账）靠它把
    "2345 条 = 在线 2150 + 手工 12 + PDF 遗留 183" 拆开。此前本函数漏了这个字段，
    导致这两份文件在清单里没有来源分类，按 origin 汇总时落进 `unknown` ——
    账对不上，也就没人能判断 183 条从哪来。
    """
    registry = UNACCOUNTED_RULES.get(name, {})
    identical, drift, shipped_only, missing = _classify_ids_with(registry, shipped, repro)
    return {
        "origin": "pdf_pipeline",
        "source": (
            "旧 PDF 抽取管道（按 #63 无法换机复跑：源 PDF 未入库）；"
            "与在线库的同名规范不同源，新链路以 *_online_* 家族为准"
        ),
        "shipped_count": len(shipped),
        "reparse_count": len(repro),
        "identical_ids": sorted(identical),
        "drift": {k: drift[k] for k in sorted(drift)},
        "shipped_only": {k: shipped_only[k] for k in sorted(shipped_only)},
        # 结构化 unverified 面（#66 CI-02）：消费方按此列表判定"未核实规则"，
        # 不做说明字符串的前缀匹配。与 UNVERIFIED_IDS 的交集应等于
        # 说明带 [unverified] 前缀的集合（tests/knowledge 锁住这一致性）。
        "unverified_ids": sorted(set(shipped_only) & set(UNVERIFIED_IDS)),
        # 能从登记输入推出、入库却没有 ⇒ 规则被无声丢掉，比"多了"更危险。
        "reparse_only": sorted(set(repro) - set(shipped)),
        "missing_reasons": sorted(missing),
        "footer_noise": _footer_block(shipped, source_text),
    }


def _hand_authored_entry(source_decl: str, shipped: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """人工拟定文件（#51 REQ-6）的清单条目：不做 reparse 比对，只登记出处与条数。"""
    return {
        "origin": "hand_authored",
        "source": source_decl,
        "shipped_count": len(shipped),
        "identical_ids": [],
        "drift": {},
        "shipped_only": {},
        "unverified_ids": [],
        "reparse_only": [],
        "missing_reasons": [],
    }


def _online_pipeline_entry(
    name: str, decl: dict[str, str], shipped: dict[str, dict[str, Any]], repro_ids: set[str]
) -> dict[str, Any]:
    """在线规范库管道文件（2026-10-14）的清单条目。

    入库 id 集合必须等于当场重跑解析器的结果：`reparse_only` 是被无声丢掉的，
    `missing_reasons` 是解析器漂移或手工改动（应恒为空）。
    """
    return {
        "origin": "online_pipeline",
        "source": decl["source"],
        "generator": _ONLINE_GENERATOR,
        "registered_input": "data/standards/online-source/docs",
        "shipped_count": len(shipped),
        "reparse_count": len(repro_ids),
        "identical_ids": sorted(set(shipped) & repro_ids),
        "drift": {},
        "shipped_only": {},
        "unverified_ids": [],
        "reparse_only": sorted(repro_ids - set(shipped)),
        "missing_reasons": sorted(set(shipped) - repro_ids),
    }


def _manifest_header(root: Path, registered_inputs: tuple[str, ...]) -> dict[str, Any]:
    """清单的固定头：schema、生成器、登记/未登记输入、口径说明。"""
    return {
        "schema": SCHEMA,
        "generator": GENERATOR,
        "registered_inputs": [
            {
                "path": rel,
                "sha256": _sha256(root / rel),
                "git_tracked": _git_tracked(rel, root),
            }
            for rel in registered_inputs
        ],
        "unregistered_inputs": [
            {
                "note": UNREGISTERED_NOTE,
                "path": rel,
                "git_tracked": _git_tracked(rel, root),
            }
            for rel in UNREGISTERED_INPUTS
        ],
        "drift_field_kinds": list(DRIFT_FIELDS),
        "drift_kind_meaning": {
            "whitespace": "去掉全部空白后相等（PDF 硬换行/空格差异）",
            "text": "去掉空白也不相等：真的不一致，需人工核对",
        },
        "footer_noise_meaning": (
            "shipped_ids 的标题/正文含 PDF 页脚串，而登记输入里搜不到这些串"
            "⇒ 入库那份出自更早的『直接吃 PDF 文本层』的管道，不是当前 parse_standards.py 的产物"
        ),
        "limits": [
            "provenance 只由 registered_inputs 推出；unregistered_inputs 里的 PDF 未入库，"
            "换机无法复核，故其命中标注为『仅 id 可辨认』而非『内容已核实』。",
            "本清单不证明 143 条**完整**覆盖源文档（源 PDF 未入库、文本层交错），"
            "只证明每条入库规则的出处状态都可判假。",
        ],
    }


def _pdf_pipeline_files(
    standards_dir: Path, reproducible: dict[str, dict[str, dict[str, Any]]], source_text: str
) -> dict[str, Any]:
    """两条 PDF 解析器对应的文件条目（入库缺失即抛：它们的"必须在场"是本清单的前提）。"""
    files: dict[str, Any] = {}
    for name, repro in sorted(reproducible.items()):
        shipped_path = standards_dir / name
        if not shipped_path.is_file():
            msg = f"入库规范缺失：{shipped_path}"
            raise FileNotFoundError(msg)
        files[name] = _pdf_pipeline_entry(name, _rules_by_id(shipped_path), repro, source_text)
    return files


def _hand_authored_files(standards_dir: Path) -> dict[str, Any]:
    """人工拟定文件（#51 REQ-6）：文件缺席时跳过（其"必须在场"由 tests/knowledge 的
    跟踪面测试锁，不由清单锁）。"""
    return {
        name: _hand_authored_entry(decl, _rules_by_id(standards_dir / name))
        for name, decl in sorted(HAND_AUTHORED_FILES.items())
        if (standards_dir / name).is_file()
    }


def _online_pipeline_files(standards_dir: Path) -> dict[str, Any]:
    """在线规范库管道文件：用 `standards_dir` 的兄弟位置定位输入 ⇒ 夹具树自然跳过。"""
    online_repro = _online_reproduced_at(standards_dir)
    return {
        name: _online_pipeline_entry(
            name, decl, _rules_by_id(standards_dir / name), online_repro.get(name, set())
        )
        for name, decl in sorted(ONLINE_PIPELINE_FILES.items())
        if (standards_dir / name).is_file()
    }


def build_manifest(
    root: Path, standards_dir: Path, registered_inputs: tuple[str, ...]
) -> dict[str, Any]:
    parse = _load_parse_script()
    source = root / registered_inputs[0]
    if not source.is_file():
        msg = f"登记输入缺失：{source}"
        raise FileNotFoundError(msg)
    source_text = source.read_text(encoding="utf-8")

    files = {
        **_pdf_pipeline_files(
            standards_dir, _reproducible_two(parse, source_text.splitlines()), source_text
        ),
        **_hand_authored_files(standards_dir),
        **_online_pipeline_files(standards_dir),
    }

    return {**_manifest_header(root, registered_inputs), "files": files}


def serialize(manifest: dict[str, Any]) -> str:
    """确定性序列化：无时间戳、键排序，同一棵树重复生成必须逐字节相同。"""
    return json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def collect_problems(manifest: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    for name, entry in sorted(manifest["files"].items()):
        for rid in entry["missing_reasons"]:
            if entry.get("origin") == "online_pipeline":
                problems.append(
                    f"{name}: 规则 {rid} 在入库文件里、却不在在线解析器重跑结果里 "
                    f"⇒ 解析器漂移或手工改动；重跑 python {_ONLINE_GENERATOR} 后重新提交"
                )
                continue
            problems.append(
                f"{name}: 规则 {rid} 在入库文件里、却不在登记输入的重跑结果里，"
                f"且 {GENERATOR} 的 UNACCOUNTED_RULES 没有它的理由 ⇒ "
                "先复核来源并登记理由（复核不了就写『来源未定位』），再 --write"
            )
        for rid in entry["reparse_only"]:
            problems.append(
                f"{name}: 规则 {rid} 能由登记输入复现，入库文件里却没有 ⇒ 规则被无声丢掉"
            )
    return problems


def _parse_once(source: Path) -> dict[str, str] | None:
    """真跑一遍 `parse_standards.py` 的 CLI，返回 {文件名: 哈希}；失败打印并返回 None。"""
    with tempfile.TemporaryDirectory(prefix="standards-stability-") as td:
        proc = subprocess.run(
            [sys.executable, str(PARSE_SCRIPT), "--input", str(source), "--output-dir", td],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode != 0:
            print(f"❌ 解析脚本退出码 {proc.returncode}：{proc.stderr[-500:]}")
            return None
        produced = sorted(Path(td).glob("*.json"))
        if not produced:
            print(f"❌ 解析脚本 exit 0 却没写出任何 JSON（空产物伪装成成功）：{proc.stdout[-300:]}")
            return None
        return {p.name: _sha256(p) for p in produced}


def _first_divergence(first: dict[str, str], second: dict[str, str]) -> list[str]:
    """两遍产物中哈希不同的文件名（排好序，便于人读）。"""
    return sorted(name for name in first if first[name] != second.get(name))


def _check_parse_stability(source: Path) -> dict[str, str] | None:
    """第 ① 层：解析脚本跑两遍，产物哈希必须相同。返回第一遍的哈希表，失败返回 None。"""
    first = _parse_once(source)
    second = _parse_once(source)
    if first is None or second is None:
        return None
    if first != second:
        print(f"❌ 同一输入重跑两次产物不同：{_first_divergence(first, second)}")
        return None
    return first


def _manifest_stable(repo_root: Path, standards_dir: Path) -> int | None:
    """第 ② 层：清单跑两遍必须一致。返回清单字节数，不一致返回 None。"""
    try:
        manifests = [
            serialize(build_manifest(repo_root, standards_dir, REGISTERED_INPUTS)) for _ in range(2)
        ]
    except FileNotFoundError as exc:
        print(f"❌ {exc}")
        return None
    if manifests[0] != manifests[1]:
        print("❌ 出处清单重跑两次不一致 ⇒ 清单里混进了非确定性内容（时间戳/宿主状态）")
        return None
    return len(manifests[0])


def run_stability(repo_root: Path, standards_dir: Path) -> int:
    """AC1 的可重跑判据：**同一输入跑两次必须逐字节相同**。

    分两层各跑两次（都在临时目录里，绝不写 production）：
    ① 真跑 `parse_standards.py` 的 CLI 两遍 —— 覆盖 `main()` 的序列化口径，
       而不只是覆盖解析函数；
    ② 本脚本的 `build_manifest() + serialize()` 两遍 —— 清单自己若带时间戳或依赖
       宿主状态，它就是一条会漂移的事实源。
    任一层两次结果不同即 exit 1 并点名差在哪个文件。
    """
    source = repo_root / REGISTERED_INPUTS[0]
    if not source.is_file():
        print(f"❌ 登记输入缺失：{source}")
        return 1
    digests = _check_parse_stability(source)
    if digests is None:
        return 1

    manifest_size = _manifest_stable(repo_root, standards_dir)
    if manifest_size is None:
        return 1

    print(
        f"✅ 重跑两次逐字节相同：解析产物 {len(digests)} 份 "
        f"({', '.join(sorted(digests))}) + 清单 {manifest_size} 字节"
    )
    print(
        "   注：这只证明**确定性**，不证明入库的 143 条能由登记输入复现——"
        "后者看 --check 的 shipped/reparse 两栏"
    )
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="生成/核对规范库出处清单（issue #63）")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="只读核对，不一致即 exit 1")
    mode.add_argument("--write", action="store_true", help="生成清单（登记表不全时拒绝写）")
    mode.add_argument(
        "--stability",
        action="store_true",
        help="只读：解析与清单各跑两次，必须逐字节相同（AC1）",
    )
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    parser.add_argument("--standards-dir", type=Path, default=STANDARDS_DIR)
    parser.add_argument("--manifest", type=Path, default=STANDARDS_DIR / MANIFEST_RELPATH)
    return parser


def _print_counts(manifest: dict[str, Any]) -> None:
    """按文件打印"入库 / 可复现 / 漂移 / 仅入库"四栏。"""
    for name, entry in manifest["files"].items():
        print(
            f"{name}: 入库 {entry['shipped_count']} / "
            f"登记输入可复现 {entry.get('reparse_count', 0)} / "
            f"字段漂移 {len(entry['drift'])} / 仅入库 {len(entry['shipped_only'])}"
        )


def _check_written(manifest_path: Path, payload: str) -> int:
    """`--check`：入库那份必须与当下重生成的逐字节相同。"""
    if not manifest_path.is_file():
        print(f"❌ 清单缺失：{manifest_path}（跑 --write 生成并入库）")
        return 1
    if manifest_path.read_text(encoding="utf-8") == payload:
        print(f"✅ 出处清单与现实一致（{manifest_path}）")
        return 0
    print(f"❌ 清单与现状不一致：{manifest_path}")
    print(
        "   入库规范、登记输入或登记表任一处变过 ⇒ 重跑 "
        f"python {GENERATOR} --write 并把结果一并提交"
    )
    return 1


def _load_or_report(repo_root: Path, standards_dir: Path) -> dict[str, Any] | None:
    """构建清单；缺输入/缺入库规范时判红并返回 None（不是 traceback）。"""
    try:
        return build_manifest(repo_root, standards_dir, REGISTERED_INPUTS)
    except FileNotFoundError as exc:
        # 缺输入/缺入库规范是"复核做不了"，判红并点名缺什么。
        print(f"❌ {exc}")
        return None


def _report_problems(problems: list[str]) -> int:
    """有问题就逐条点名并判红。"""
    print("❌ 出处清单不合格：")
    for line in problems:
        print(f"   - {line}")
    return 1


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.stability:
        return run_stability(args.repo_root, args.standards_dir)

    manifest = _load_or_report(args.repo_root, args.standards_dir)
    if manifest is None:
        return 1
    problems = collect_problems(manifest)
    payload = serialize(manifest)
    _print_counts(manifest)

    if problems:
        return _report_problems(problems)
    if args.check:
        return _check_written(args.manifest, payload)

    args.manifest.write_text(payload, encoding="utf-8")
    print(f"✅ 已写出 {args.manifest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
