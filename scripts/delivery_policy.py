"""M1.1 交付构建策略（显式清单，入库可重放）。

口径来源：docs/研发云集成改造方案.md §1.1（两树分叉权威口径 A5/D126/M109）、§3-M1.1、
§6-8 收录裁定（2026-09-09：docs 保留改写、改名留存）。本文件是
scripts/build_delivery_tree.py 的唯一政策输入；改这里 = 改交付面，任何调整必须同步回写方案文档。

token 表的证据来源：master 树 ↔ internal-open-source（a0aedc7，单提交孤儿分支，树与
fix/pre-share-blockers@5f2b16b 完全相同）逐文件 diff 提取的一致性替换对。标注"无 oracle 证据"
的条目是分叉后主线新增内容里的真实单号，按 §1.1 口径分配空闲占位槽（90000001..39 中
oracle 未使用的 26/27）。
"""

from __future__ import annotations

from typing import TypedDict

# ---------------------------------------------------------------------------
# 排除面（M1.1-(a)）：来源 = D126（master 有、交付无）现算 106 条主动排除 + 防御性模式。
# D126 中其余 20 条是 §1.1 🚨 块的功能文件，MUST_INCLUDE（见文末），不得出现在这里。
# ---------------------------------------------------------------------------

# 目录级排除（前缀匹配；结尾通配由 build 脚本按"路径 == 目录或以其为前缀"解释）
EXCLUDE_DIRS: tuple[str, ...] = (
    ".sprint-state",  # 18 条：sprint 审计记录（含真实单号，§1.1-(a)）
    ".sprint-state-archive",  # 35 条：同上（sprint-20260826-62、sprint-20260902-77）
    ".speckit",  # 5 条：spec-kit 工作流产物
    ".archlint-cache",  # 2 条：架构索引缓存（含二进制）
    ".claude",  # 1 条：AI 工具本地配置
    "参赛材料",  # 5 条：参赛文档本体随文档库单独提交，不入代码包（含真实单号）
    # 复盘数据归档族见 EXCLUDE_PATTERNS 的"复盘数据归档*"：归档目录带日期后缀，
    # 目录前缀匹配的"== 或 startswith(目录+'/')"两种判定都吃不到它。
    # docs/研发云API 不在此处：§6-8 裁定其以 docs/task-api-specs/* 改名留存（RENAME_DIRS），
    # 若列进排除面会在改名前被吞掉。tripwire = 构建报告 rename 计数必须恰为 4。
    "review",  # ⚠️ 实物口径：交付树实际保留 review/ui-iteration-design.md（见 OVERRIDES/
    #    说明），此处排除的是清单 §1 的"内部评审截图"意图面；若 master 新增
    #    review/ 下二进制截图，按防御排除。现树仅 1 个 .md 文件，
    #    走 EXCLUDE_FILES 例外放行。
    "output",  # 防御：报告产物（主线未跟踪，fresh clone 不存在）
    "data/cache",  # 防御：缓存数据（同上）
    "htmlcov",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",  # 防御：构建产物
)

# 文件级排除（精确路径）
EXCLUDE_FILES: frozenset[str] = frozenset(
    {
        # A 类数据（脱敏清单 §1）
        "swagger.json",
        "生产环境api.txt",
        "task_11745664_analysis_data.json",
        "task_11745664_full_data.json",
        "task_11748712_full_data.json",
        "config/config.yaml",  # 含 api_key 键位（当前空串），A 类口径不入包
        # 曾在此列 "replacements.txt" 与 "故障单列表.xlsx"，2026-09-18 删除：两者
        # 被 .gitignore 排除、HEAD/a0aedc7/internal-open-source 三棵树的 ls-tree 都
        # 没有它们，而构建器只按 git 树遍历（build_delivery_tree.ls_tree/blob），
        # 从不看工作树 —— 这两条在任何构建源里都排除不了任何东西，是死账。
        # 它们之所以一直没暴露，是因为一致性锁当时按 `Path.exists()` 判：本机有这两个
        # gitignored 残留就绿，fresh checkout（CI）没有就红。锁的判据已改为 git 索引。
        "EOF",
        # 内部过程文档 / 工具链私有（脱敏清单 §1、§2）
        "CLAUDE.md",
        "AGENTS.md",  # ⚠️ 实物口径：交付树实际含 AGENTS.md（M 集）。本清单按
        #   脱敏清单 §2 裁定排除；若要改回"保留改写"需用户裁定并
        #   从此处置AGENTS.md；当前 T' 与实物在此处为有意差异。
        "EXECUTION_REPORT.md",
        "phase9_implementation_summary.md",
        "coverage.json",
        # 2026-10-03 移入 MAINLINE_DELETED：`.code-walkthrough-result.json` 原列此处，
        # 但它是**每次 push 重生成**的走查证据，早被 .gitignore:61 覆盖却仍在索引里
        # （`.gitignore` 从不让已跟踪文件脱管）。已 `git rm --cached`（保留工作区文件），
        # 于是它在 git 索引里**不存在** ⇒ 留在此面即违反本面"必须在 git 索引里"的锁，
        # CI 当场判红（`test_ledger_entries_point_at_existing_paths[EXCLUDE_FILES]`）。
        # 这正是上面 2026-09-18 那条教训的第三次复发：**本地绿、fresh checkout 红**。
        "docs/研发云集成改造方案.md",  # §1.1-(a) 显式排除（含真实单号与内网信息）
        # 根目录一次性脚本（脱敏清单 §2 B 类；多数含真实单号/内网地址）
        # ✅ #34 已清面（2026-10-02）：原列 18 个根目录脚本，现全部处置完毕
        # （16 删 + run_cli.py 收编进 scripts/），条目已移入 MAINLINE_DELETED。
        # ⚠️ 不要再往这里加根目录脚本：本面被锁"必须在 git 索引里"，而新脚本的
        # 正确去处是 scripts/ 并保持 lint 清洁（见 pyproject 的 exclude 锁）。
        # scripts/ 下内部运维脚本（实物口径：交付树不含）
        "scripts/apply_violation_review.py",
        "scripts/compare_ai_vs_manual_review.py",  # 默认源 E:\work 本机路径 + 真实单号
        "scripts/export_review_archive.py",  # 归档导出器，随文档库走
        # M1.2 起自排除：交付工程工具不随包。delivery_policy 含全量真实单号映射表
        # （"映射表不随包"口径，同 sanitize_output.py），build/verify 离开 policy 无独立意义
        "scripts/build_delivery_tree.py",
        "scripts/delivery_policy.py",
        "scripts/verify_delivery.py",
        # ⚠️ scripts/regenerate_improvements.py 不排除（有意差异 +1）：
        #    tests/scripts/test_regenerate_improvements.py 在 MUST_INCLUDE 里且
        #    `from scripts.regenerate_improvements import main`——oracle 漏带该脚本，
        #    fresh clone 的 pytest 在收集期即 ImportError。T' 修复此缺陷。
    }
)

# review/ 例外放行（实物口径：交付树含 review/ui-iteration-design.md）
EXCLUDE_FILE_EXCEPTIONS: frozenset[str] = frozenset(
    {
        "review/ui-iteration-design.md",
    }
)

# 防御性文件名模式（命中即排除；防未来误提交同类数据）
EXCLUDE_PATTERNS: tuple[str, ...] = (
    "task_117*.json",  # 真实客户故障数据
    "task_*.json",  # 同族（合成 fixture 应放 sample_data/）
    "复盘数据归档*",  # 归档说明.md 含真实单号（11820145/11843609/11955497）；
    # 归档目录带日期后缀，目录前缀判定吃不到，故用通配前缀
    ".env",  # 凭据（恒不入包；.env.example 不受影响）
    "*.xlsx",  # 真实单号清单等
    "*.zip",
    "*.db",
    "*.redb",
    "*.bin",
)

# ---------------------------------------------------------------------------
# 改名（M1.1-(a)，§6-8 裁定：保留 + 改名 + 改写）
# ---------------------------------------------------------------------------

# (src_dir, dst_dir)：目录前缀改名，文件名不变
RENAME_DIRS: tuple[tuple[str, str], ...] = (
    ("docs/研发云API/", "docs/task-api-specs/"),
    # token 表同时把正文里的 "浩鲸在线规范库.pdf" 改写为 "内部在线规范库.pdf"（仅文本引用，
    # PDF 本体从未入库）。
)

# ---------------------------------------------------------------------------
# 版本覆盖（源 = fix/pre-share-blockers@5f2b16b，其树与 a0aedc7 完全相同）。
# 仅限"自包含、与主线无调用耦合、且两侧内容确实不同"的文件：
#   - githooks/pre-commit        交付专属（master 从未入库），runbook 核对项要求 755
#   - scripts/resolve_cos_images.py   独立工具脚本，pre-share 结构性改写（master 未演进）
# 其余 pre-share 结构性改写（requirement_context API 重构、image_evidence.py、client.py、
# .env.example 编辑性差异等）一律**不覆盖**——T' 随主线现内容脱敏，差异进有意差异清单。
#
# ⚠️ 2026-09-17 移除 4 条（M2 落地时实测）：`.github/workflows/ci.yml`、`.gitleaks.toml`、
#    `githooks/gate-8.sh`、`.secrets.baseline`。前三条当时已是 **no-op**
#    （`git diff fix/pre-share-blockers HEAD -- <path>` 为空），第四条两侧内容确实不同。
#    no-op 的问题不是"当下无效"，而是它会**静默把交付物冻结在旧版**：一旦主线演进（CI 五 job
#    改造、M4 的 Gate 8 fail-closed 与 .gitleaks.toml 收紧），覆盖仍会取 pre-share 的旧内容，
#    而 pre-share 分支不会跟着主线走 —— 于是主线做的门禁改进永远进不了交付包，且无人报错。
#    现在由 build_delivery_tree 对 no-op override 直接 fail-closed 拦下，防同类冻结复发。
#    ci.yml 与 .secrets.baseline 由此成为 T' ↔ oracle 的真实差异，已登记进 INTENTIONAL_DIFF。
# ---------------------------------------------------------------------------

OVERRIDE_REF = "fix/pre-share-blockers"
OVERRIDE_FILES: frozenset[str] = frozenset(
    {
        "githooks/pre-commit",
        "scripts/resolve_cos_images.py",
        # ---- 2026-09-11 M1.1 parity 循环新增（交付侧独立演进、master 版本陈旧或冗余）----
        # test_api.py：交付版改为 env 注入（API_BASE_URL/DEVCLOUD_TOKEN），master 版硬编码占位端点。
        "scripts/test_api.py",
        # ui-iteration-design.md：交付版反映最终设计（RDEV_DETAIL_URL_TEMPLATE 长路径 + 示例客户
        # 占位）；master 版是早期迭代。EXCLUDE_FILE_EXCEPTIONS 放行 + 此处覆盖 = 取交付版。
        "review/ui-iteration-design.md",
    }
)

# ---------------------------------------------------------------------------
# 特殊变换
# ---------------------------------------------------------------------------


# docs/规范库内容.txt：§6-8 裁定"保留 + 改写"。改写 = 头部插行 + 按保留行段裁剪
# （相对 PINNED_BLOB 的 1-based 闭区间）+ 通用 token 改写。
# 推导方法（2026-09-11 重推导，替换早先 18 段的错误版本——旧版把 oracle 中
# "保留但 token 改写"的 18 行误判为删除）：difflib.SequenceMatcher(master 行, oracle 行)
# 的 equal+replace 段 = 保留（master 7008 行），insert 段 = 手工新增头部 3 行，
# delete 段 = 手工裁剪（2-606 行政前言、4453-5195 修订记录、8357-8361 尾部）。
# 自检：7008 keep + 3 insert = oracle 7011 行；8361 - 1353 删 = 7008。
# master blob 若演进（≠ PINNED_BLOB），构建立即失败并要求重新推导行段——这是刻意的，
# 防止把旧行段套在新内容上静默错裁。
class SpecLibraryTrim(TypedDict):
    path: str
    pinned_blob: str
    insert_prelude: tuple[str, ...]
    keep_ranges: list[tuple[int, int]]


SPEC_LIBRARY_TRIM: SpecLibraryTrim = {
    "path": "docs/规范库内容.txt",
    "pinned_blob": "41863c4dc294b105fa95ce476a699a64dfc0d7f3",
    # 手工新增、master 不存在的头部行（插在裁剪结果最前，按 \n 连接）
    "insert_prelude": (
        "# 内部 Java/安全编码规范提取文本",
        "# （原 PDF 前部认证体系行政章节——含学习群群号、负责人名单、HR 管理要求——",
        "#   已按信息保密要求整体移除；本文件仅保留编码规范技术正文。）",
    ),
    "keep_ranges": [
        (1, 1),
        (607, 4452),
        (5196, 8356),
    ],
}

# ---------------------------------------------------------------------------
# token 改写（M1.1-(b)）。顺序即优先级：DELETE_EXACT → REPLACE_EXACT（长键优先）→ 票号映射。
# ---------------------------------------------------------------------------

# 整段删除（替换为空串）：应用顺序即元组顺序——带"版权所有"的完整尾缀先删，
# 再删页脚里的裸公司名（java_coding_standards.json 3 处"第 N/121 ⻚ 浩鲸云计算…"，
# oracle 中公司名整段消失、前导空格一并删除；oracle 全树 0 命中）
DELETE_EXACT: tuple[str, ...] = (
    "浩鲸云计算科技股份有限公司 版权所有",
    " 浩鲸云计算科技股份有限公司",
)

# 精确替换（键按长度降序应用，避免子串先命中）
REPLACE_EXACT: dict[str, str] = {
    # 内网域名（证据：19 文件 30 处 dev、规范库 5 处 docs、runbook/lab 各 1 处）
    "dev.iwhalecloud.com": "your-rdev-platform.example.com",
    "docs.iwhalecloud.com": "docs-internal.example.com",
    "lab.iwhalecloud.com": "lab-internal.example.com",
    "dc.iwhalecloud.com": "dc-internal.example.com",  # 无 oracle 直接证据（所在段被裁剪），防御性
    # 裸词（大小写变体；域名字面量已被上一批消化）
    "iWhalecloud": "Internal",
    "WhaleCloud": "Internal",  # java.sh:56/160 "WhaleCloud Java Coding Standards"→oracle "Internal …"
    "IWHALECLOUD": "INTERNAL",
    "WHALECLOUD": "INTERNAL",  # master 4 处（java.sh 等），oracle 0 命中
    "iwhalecloud": "internal",
    # 独立 provider/网关名（CHANGELOG 自述"客户命名空间 token 泛化"之外的平台自指：
    # oracle validator.py:141 / models.py:59 / generator.py:128 均为 "internal"；java.sh 16 处同源）
    " whalecloud 网关": "内部网关",  # models.py:155 注释："指向 whalecloud 网关"→"指向内部网关"（含前导空格）
    "whalecloud": "internal",
    # 品牌短语（task-api-specs description/E2E_SETUP："研发云平台"必须先于"研发云"命中，
    # 否则产出"内部研发平台平台"双写）
    "研发云平台": "内部研发平台",
    # 客户命名空间 token 泛化（CHANGELOG.md:15 自述口径：ecare/uc/mcc/CEE/Dxp/Naire/DeepLink；
    # 证据 = engine.py / diff_utils.py / test_security001_regression.py / test_diff_utils.py
    # 逐 diff 位次配对。 mcc/CEE 等短词不设裸词规则——规范库与 generate_client_report.py 中
    # 的 mcc 原样保留，仅下列完整标识符被泛化）
    "ecare.user.pwd.expire-days": "app.user.pwd.expire-days",
    "ecare.mod-pwd.pwd-differ-previous-count": "app.mod-pwd.pwd-differ-previous-count",
    "webs.ecare.token.auto-kick-out": "webs.app.token.auto-kick-out",
    "uc.appSecret": "sys.appSecret",
    "getNaireToken": "getAuthToken",
    "questionNaireLanguage": "formLanguage",
    "mccContact": "dataContact",
    "CEEUserInfoManage": "AppUserInfoManager",
    "SdkDxpBaseModule": "SdkBaseModule",
    "src/deeplink/__tests__/DeepLink.test.js": "src/feature/__tests__/Feature.test.js",
    "__tests__/DeepLink.test.js": "__tests__/Feature.test.js",
    # 注意：不设裸词 DeepLink/deeplink——generate_client_report.py:147 的 "deeplink"
    # 关键字 oracle 原样保留，裸词规则会误伤。
    # 内部组织名（参考文档 3 文件 5 处："国际中心2025年…缺陷单.xlsx"→"内部单位2025年…"）
    "国际中心": "内部单位",
    # 公司名（java_coding_standards.json、README、规范库正文）
    "浩鲸在线规范库": "内部在线规范库",
    "浩鲸科技": "内部",
    "浩鲸": "内部",
    # 客户名（实测口径比脱敏清单 §4 窄：仅 Singtel 替换，GOMO/ZSmart 等产品线名原样保留）
    # 大写形态同源：oracle 全树 git grep -i singtel 零命中，手工脱敏同样清了 SINGTEL
    "SINGTEL": "CUSTOMER",
    "Singtel": "Customer",
    # 内部平台品牌名（oracle 全树 0 命中；证据：task-api-specs title/description、.env.example 注释）
    "云雀研发云": "内部研发平台",  # 品牌全称（规范库 3615），长键先于"研发云"
    "研发云": "内部研发平台",
}

# 文件级特例替换（在全局 REPLACE_EXACT 之前按源路径应用）：同一敏感面在个别文件里
# 被手工脱敏成了不同占位形态，全局规则无法兼顾。
FILE_REPLACE: dict[str, dict[str, str]] = {
    # docs/API.md 3 处 shell 示例：手工把 "your-token" 加了尖括号占位（API_SERVER_README.md
    # 的 your-token 原样保留，故不能设全局规则）
    "docs/API.md": {
        "X-API-Token: your-token": "X-API-Token: <your-token>",
    },
    # docs/TROUBLESHOOTING.md:186 "ping dev.iwhalecloud.com" → 手工改成描述性占位
    "docs/TROUBLESHOOTING.md": {
        "dev.iwhalecloud.com": "<你的内部研发平台域名>",
    },
    # QUALITY 报告里客户侧部门名（master 全树仅此 1 处）
    "docs/故障复盘分析系统/QUALITY_故障复盘分析系统.md": {
        '"研发中心"': '"内部部门"',
    },
    # parse_standards.py:30：交付版把 startswith 元组里的 "浩鲸云" 元素整个删除
    # （公司名删除后页头不再出现该前缀，元素已无用；全局规则只会把它改成"内部云"留下）
    "scripts/parse_standards.py": {
        ', "浩鲸云")': ")",
    },
    # docs/规范库内容.txt:1561 插件名：手工形态是"内部 Spotbugs 插件"（中文），
    # 而 java.sh 同词根走全局 WhaleCloud→Internal，故此短语必须文件级先行
    "docs/规范库内容.txt": {
        "WhaleCloud Spotbugs Plugin": "内部 Spotbugs 插件",
    },
}

# 真实单号 → 占位号（一致性映射；oracle 证据 = 逐 diff 位次配对，多数有 2+ 独立命中）。
# 空串值 = oracle 中该值被整行删除无替换证据，映射为删除。
TICKET_MAP: dict[str, str] = {
    "11543234": "90000001",
    "11733177": "90000002",
    "11745664": "90000003",
    "11746253": "90000004",
    "11747703": "90000005",
    "11748712": "90000006",
    "11748726": "90000007",
    "11748873": "90000008",
    "11749289": "90000009",
    "11750001": "90000010",
    "11750002": "90000011",
    "11750003": "90000012",
    "11750733": "90000013",
    "11751363": "90000014",
    "11751534": "90000015",
    "11757372": "90000016",
    "11757373": "90000017",
    "11758001": "90000018",
    "11796991": "90000020",
    "11797805": "90000021",
    "11797806": "90000022",
    "11807893": "90000023",
    "11832053": "90000024",
    "11843609": "90000025",
    "11857576": "90000029",
    "11862289": "90000030",
    "11875712": "90000033",
    "11937118": "90000034",
    "11955497": "90000035",
    "11964009": "90000036",
    "11964851": "90000037",
    # ---- 无 oracle 证据的新增分配（分叉后主线新增内容里的真实单号；空闲槽 26/27/28/31/32/38）----
    "11743724": "90000026",  # CHANGELOG.md、tests/test_data_flow_validation.py（§1.1 🚨 3 文件 7 处之一）
    "11820145": "90000027",  # CHANGELOG.md（改进措施置空案例单）
    # ---- 2026-10-10 #18/#68 UI 搜索功能（真实单号被用作 placeholder 示例文本；构建残扫当场拦下）----
    "11844486": "90000028",  # src/ui/streamlit_app.py（输入框示例/子串匹配注释）、
    # tests/ui/test_search_and_report.py（urId 夹具与非子串误伤断言）
    # ---- 2026-10-06 分发前校验补充（v0.5.0 的 #52 实测记录引用了单号本身，故障数据未入库）----
    "11802887": "90000038",  # 整文件假删除失真案例：src/api/client.py、src/analyzer/handlers/code_analysis.py、
    # tests/{analyzer/test_diff_provenance_reaches_product,analyzer/test_handlers_code_analysis,
    # api/test_diff_scope_and_fake_deletion}.py、docs/ROADMAP.md（共 7 处）
    # ---- 2026-09-11 M1.1 parity 循环补充（master 既有、早先映射表漏收）----
    "21537689": "90000039",  # 需求/任务号（8 位形态，票号正则扫不到）；test_requirement_context.py 5 处、
    # tests/analysis/root_cause/test_analyzer.py 2 处
    "52013490": "90000016",  # tests/ui/test_review_data.py 明细 URL urId（与 11757372 共用槽位，
    #   与 oracle 一致；前向映射无碍，逆向不唯一已在方案文档记明）
    "1757372": "9000016",  # test_requirement_context.py task_id（7 位数字段）；oracle = 9000016
}

# 合成号白名单（不是真实单号，原样保留）：master 既有测试/文档值
SYNTHETIC_TICKETS: frozenset[str] = frozenset({"11223344", "11999999"})

# 一个合成槽被多个真实号共用（逆向映射不唯一）——必须逐条显式声明。
# 判据来自 2026-10-06 走查批 E 的 F2：`TICKET_MAP` 此前**没有任何测试锁**，而它的
# 值空间是手工分配的，"撞号"与"无声明的槽位共用"都只会静默改变交付物内容。
# 由人工登记 ⇒ 新增共用要么写进这里（并在值旁注明与 oracle 的一致性依据），要么判红。
SHARED_SYNTHETIC_SLOTS: frozenset[str] = frozenset(
    {
        "90000016",  # 11757372（故障单号）与 52013490（明细 URL 的 urId）是同一张单，
        #   oracle 两处都用 90000016 ⇒ 共用保持与 oracle 一致（2026-09-11 parity 实测）
    }
)

# 残扫正则「真实单号」盖不到的 TICKET_MAP 键（形态不是 `11[0-9]{6}`）。
# 这些键**天然没有 fail-closed 兜底**：`scan_unknown_tickets` 与残扫都按 11 前缀找，
# 漏登记一个不会有任何报警——只能由这条声明把它们显式化。
# 判据测试按 `RESIDUAL_PATTERNS["真实单号"]` 现算集合，因此把正则放宽后本集合会
# 自动"该缩就缩"（不一致即红），不会变成第二份会腐烂的真相。
TICKET_KEYS_UNSCANNED: frozenset[str] = frozenset(
    {
        "21537689",  # 需求/任务号（8 位，非 11 前缀）
        "52013490",  # 明细 URL 的 urId（8 位，非 11 前缀）
        "1757372",  # task_id（7 位数字段，残扫的 8 位形态盖不到）
    }
)

# ---------------------------------------------------------------------------
# 残扫（fail-closed）：交付树任何文件命中即构建失败（白名单除外）。
# 口径 = §1.1 权威口径（票号形态 + 内网域 + 公司/品牌 + 客户名），不是关键词式的 gitleaks 口径。
# ---------------------------------------------------------------------------

RESIDUAL_PATTERNS: tuple[tuple[str, str], ...] = (  # (名称, 正则)
    ("真实单号", r"(?<![0-9])11[0-9]{6}(?![0-9])"),
    ("内网域名", r"(?i)iwhalecloud"),
    ("公司名", r"浩鲸"),
    ("客户名", r"(?i)singtel"),
    ("品牌名", r"研发云"),
)

# 残扫白名单：(路径, 模式名, 允许的值集合)。语义：该文件该模式下允许出现的字面值。
# sanitize_output.py / test_sanitize_output.py 的 11223344、11999999 为合成号（§1.1 口径允许残留）。
RESIDUAL_ALLOWLIST: tuple[tuple[str, str, frozenset[str]], ...] = (
    ("scripts/sanitize_output.py", "真实单号", SYNTHETIC_TICKETS),
    ("tests/scripts/test_sanitize_output.py", "真实单号", SYNTHETIC_TICKETS),
)

# ---------------------------------------------------------------------------
# 权限位与完整性
# ---------------------------------------------------------------------------

# runbook 核对项「hook 可执行位」：githooks 下所有 .sh 必须 755
EXEC_BIT_DIRS: tuple[str, ...] = ("githooks",)

# M1.2 完整性断言：§1.1 🚨 块 20 个功能文件（交付树不可缺，缺一即构建失败）
MUST_INCLUDE: frozenset[str] = frozenset(
    {
        # src/api/ 6 个模块（异步作业子系统）
        "src/api/job_store.py",
        "src/api/job_runner.py",
        "src/api/job_notifier.py",
        "src/api/worker_lease.py",
        "src/api/file_parsers.py",
        "src/api/routes/reviews.py",
        # tests/ 面：数量**现算不写死**（AGENTS.md 口径）——#34 删掉两份寄生测试后
        # 此处曾写死的"14 个"立刻成了错账，故改为不记数。
        "tests/api/test_file_parsers.py",
        "tests/api/test_job_notifier.py",
        "tests/api/test_job_runner.py",
        "tests/api/test_job_store.py",
        "tests/api/test_middleware_weighting.py",
        "tests/api/test_server_recovery.py",
        "tests/api/test_worker_lease.py",
        "tests/api/routes/test_reviews.py",
        "tests/analysis/root_cause/test_prompts.py",
        "tests/analyzer/test_incident_injection.py",
        "tests/report/test_batch_review_report.py",
        "tests/scripts/test_regenerate_improvements.py",
        # ⚠️ tests/test_data_flow_validation.py 与 tests/test_fetch_batch_live.py
        # 已于 #34（2026-10-02）随其依赖的根目录脚本一并删除——它们的全部断言都
        # import 那些脚本。已移入 MAINLINE_DELETED，不再是"必须包含"面。
        # 新增（#34）：收编的 CLI 启动器，交付树需要它才能按仓库根载入 .env。
        "scripts/run_cli.py",
    }
)

# ---------------------------------------------------------------------------
# M1.2 正式验收清单（口径二次改判 2026-09-11；2026-09-29 #41 重基线后升级为双向）。
# 断言由 scripts/verify_delivery.py 执行：A1 diff == INTENTIONAL_DIFF（双向，陈旧即 FAIL）；
# A2 o_only == ORACLE_ONLY_ALLOWED ∪ MAINLINE_DELETED（双向，同上）；
# A3 MUST_INCLUDE ∪ REINSTATE_FILES ⊆ T'；A4 残扫 = 构建器 fail-closed exit 0；
# A5 幂等同 tree hash；A6 交付树密钥基线自洽（staging 上跑 gen_secrets_baseline --check）。
# **计数一律现算、不写死**：构建源是 HEAD，每次交付相关提交都会改动若干未登记路径，
# 写死一个数字就是埋一条会腐烂的事实源（issue #41 的由来即本清单从 48 静默漂到 51+）。
# master 演进产生新差异时，先把该路径**连同理由**加进本清单并回写方案文档，再算验收通过；
# 反之清单条目回等/消失而未清理，A1/A2 会直接判红（2026-09-29 起，见 verify_delivery.py）。
# ---------------------------------------------------------------------------

# T' 与 oracle 两侧都在、blob 不等的允许面。
# 构成（2026-09-11 M1.2 首版 48）＝「交付侧结构性重构未回并主线」21 +「master 分叉后演进」27；
# 2026-09-17 M2 后 +3（51）；2026-09-29 #41 重基线：删陈旧 2 + 新增 61，清单结构如下——
#   · 61 条新增全部是「主线前进、交付清单没跟上」的正当演进（分叉点 145fbf0 之后批次提交），
#     裁定一律「T' 随包取主线新版」；理由实测自 `git log 145fbf0..HEAD -- <路径>`，
#     敏感面由构建器残扫兜底（重基线时残扫 0 命中）；
#   · 取 oracle 旧版反而是缺陷的典型：`scripts/gen_secrets_baseline.py`（旧版无 --check 门禁）、
#     `githooks/adapters/python.sh`（旧版硬编码假阈值 --cov-fail-under=79.9）。
INTENTIONAL_DIFF: frozenset[str] = frozenset(
    {
        # ---- 2026-09-17 M2/lint 新增（3）：这些路径原先被 OVERRIDE 或"与 oracle 恰好等值"
        #      遮住，主线演进后必须显式记账 ----
        # ci.yml：五 job 拆分 + security 改用 gen_secrets_baseline --check（pre-share 版的
        #   detect-secrets 步骤恒退出 0，是摆设）。随 M2 在主线演进，故取消覆盖、取主线版本。
        ".github/workflows/ci.yml",
        # .secrets.baseline：**由构建器在 T' 内容上重生成**（2026-09-29 #41 实测后落地）。
        #   主线副本与 pre-share 副本都不对：交付侧 token 改写会改变 finding 的哈希
        #   （同一条误报、不同占位文本，实测 4 处），任何现成副本都会让交付仓 CI 的
        #   security job 开盒即红。清单此条仍记"T' 与 oracle 内容不同"这一事实。
        ".secrets.baseline",
        # sanitize_output.py：仅 ruff format 重排（此前该文件不在 ruff 检查面内），内容语义不变。
        "scripts/sanitize_output.py",
        # ---- 交付侧结构性重构未回并主线（19；2026-09-29 #41 重基线从 21 删 2 条已回等：
        #      tests/analyzer/test_delphi_reviewer.py、test_review_base.py——主线版本已与
        #      oracle 内容一致，条目属陈旧记账，删除）——master 版自洽，强行取交付版会造
        #      调用方/被调方错配（config 治理 rank-1/3/7、URL 模板 env 化、e2e env 化）----
        "README.md",
        "config/config.yaml.example",
        "src/analyzer/image_evidence.py",
        "src/analyzer/llm_provider.py",
        "src/config/manager.py",
        "src/config/models.py",
        "src/ui/review_data.py",
        "src/ui/streamlit_app.py",
        "tests/analyzer/test_image_evidence.py",
        "tests/config/test_manager.py",
        "tests/conftest.py",
        "tests/e2e/conftest.py",
        "tests/e2e/fixtures/test_data.py",
        "tests/e2e/test_smoke.py",
        "tests/test_0_e2e.py",
        "tests/test_config.py",
        "tests/test_llm_provider.py",
        "tests/ui/test_review_data.py",
        "tests/ui/test_streamlit_app.py",
        # ---- master 分叉（145fbf0）后演进（27）——锁"规则能改写演进后内容"，
        #      不复现手工脱敏时的旧字节；敏感面由残扫兜底 ----
        ".env.example",
        ".gitignore",
        "CHANGELOG.md",
        "docs/release-runbook.md",
        "githooks/adapters/java.sh",
        "pyproject.toml",
        "scripts/rerun_conclusions.py",
        "src/analysis/improvement_recommender.py",
        "src/analysis/root_cause/analyzer.py",
        "src/analysis/root_cause/models.py",
        "src/analysis/root_cause/prompts.py",
        "src/analyzer/duplicate/reuser.py",
        "src/analyzer/pipeline.py",
        "src/analyzer/reasoning/generator.py",
        "src/api/middleware.py",
        "src/api/routes/health.py",
        "src/api/server.py",
        "src/api/server_models.py",
        "src/report/generator.py",
        "src/report/models.py",
        "tests/analysis/test_improvement_recommender.py",
        "tests/analyzer/duplicate/test_reuser.py",
        "tests/api/test_middleware.py",
        "tests/e2e/api/test_server_lifecycle.py",
        "tests/scripts/test_align_duplicate_conclusions.py",
        "tests/scripts/test_rerun_conclusions.py",
        "tests/scripts/test_sanitize_output.py",
        # ---- 2026-09-29 #41 重基线新增（61）：全部是「主线前进、交付清单没跟上」的正当演进
        #      （分叉点 145fbf0 之后的批次提交），裁定「T' 随包取主线新版」。每条尾注 =
        #      定性依据（批次主题；实测自 `git log 145fbf0..HEAD -- <路径>` 与逐块 diff）。
        #      敏感面由构建器残扫兜底（本次重基线残扫 0 命中）。----
        ".gitattributes",  # 909038e/d2e0ed9：锁 .secrets.baseline eol=lf，防平台漂移
        "code-review-checklist.md",  # fa2656c：覆盖率阈值改单一事实源（勿再传 --cov-fail-under）
        "docs/ARCHITECTURE.md",  # f519d73：#7 删除 PDFRuleParser，架构描述同步
        # 2026-10-10 销账：原登 `CONTRIBUTING.md`（开源准备自 docs/ 移至仓库根），误占本面——
        # 本面语义是"两侧同路径都在、blob 不同"，而 oracle a0aedc7 无根路径 CONTRIBUTING.md
        # （构建期 ledger 前提检查当场拦下）。根路径属 T' 新增（t_only，构建器自动带走、
        # 残扫兜底），旧路径 docs/CONTRIBUTING.md 已移入 MAINLINE_DELETED。
        "docs/DEPLOYMENT.md",  # f890294/23e418b：日志三项由两入口装配，文档随 #12 校正
        "docs/DEVELOPMENT.md",  # 9a152bb：日志用法随 #12/#14 收尾校正
        "docs/FUNCTIONAL_GAP_ANALYSIS.md",  # d1f491a：#17 收窄 G10 表述并指向 #38
        "docs/TROUBLESHOOTING.md",  # f890294/fa2656c：日志排障与覆盖率口径按实测改准
        "docs/observability_guide.md",  # f890294：#12 接线现状（指标面未接入产线的如实声明）
        "githooks/adapters/python.sh",  # fa2656c：删硬编码假阈值 79.9（取 oracle 旧版=带回假配置）
        "scripts/gen_sample_fixtures.py",  # 4c37c30：commits 补齐 CommitInfo 必填三件
        "scripts/gen_secrets_baseline.py",  # abefebe/d2e0ed9：新增 --check 门禁（取 oracle 旧版=门禁退回摆设）
        "scripts/rerun_improvements.py",  # d6313a3：改走 regenerate_improvements 单一口径
        "scripts/test_api_server.py",  # abefebe：冒烟去脆（不再枚举硬编码路由表）
        "src/analyzer/handlers/__init__.py",  # d6313a3/c8d2ed8/ab504dc：#13 收口②③④
        "src/analyzer/handlers/analyze.py",  # 7be7e7d/bbcf2ff：#9 异常交代 + #13 收口①
        "src/analyzer/handlers/fetch.py",  # bbcf2ff：#13 收口①（步骤实现只留一份）
        "src/analyzer/handlers/report.py",  # bbcf2ff：#13 收口①（ReportFormat 入口判定）
        "src/analyzer/introduce_diff.py",  # 7be7e7d：#9 blind except 逐个交代去处
        "src/analyzer/requirement_context.py",  # 7be7e7d：#9 同上（失败如实进 data_gaps）
        "src/analyzer/review/__init__.py",  # c8d2ed8：导出 build_violation_diff_content
        "src/analyzer/review/base.py",  # 9a152bb：normalize_evidence 迁出（收口重复实现）
        "src/analyzer/review/conclusion_reviewer.py",  # 9a152bb：import 跟随迁移
        "src/analyzer/review/delphi_reviewer.py",  # 9a152bb：同上
        "src/analyzer/review/material.py",  # c8d2ed8：violation diff 证据与违规域同源
        "src/api/routes/feedback.py",  # d1f491a：#17 修路由遮蔽 + asyncio 化
        "src/cli/commands/analyze.py",  # 23e418b/9a747b6：输出面补全 + 配置加载收口
        "src/cli/commands/cache.py",  # 9a747b6：load(validate=False)（纯本地命令不该要凭据）
        "src/cli/commands/config.py",  # 9a747b6：config set 拒绝写 *_api_key
        "src/cli/commands/fetch.py",  # 9a747b6：load_config_or_exit 统一入口
        "src/cli/commands/report.py",  # 23e418b/9a747b6：--format 入口判定 + 单故障三格式
        "src/clustering/analyzer.py",  # 4c37c30：hdbscan 走 import_optional
        "src/config/validator.py",  # 9a747b6：必填/跨字段校验接进 load（区间归 pydantic）
        "src/core/exceptions.py",  # 7be7e7d：#9 异常体系唯一事实源（不建第二份）
        "src/embedding/generator.py",  # 4c37c30：sentence_transformers 走 import_optional
        "src/feedback/recurrence_detector.py",  # d1f491a：#17 事件循环阻塞修复
        "src/knowledge/manager.py",  # 4c37c30：STANDARDS_DATA_DIR / data_dir 只读属性
        "src/report/__init__.py",  # 23e418b：导出 REPORT_FILE_EXTENSIONS 等公开面
        "src/report/templates/batch.md.j2",  # 23e418b：overall_summary 段
        "src/report/templates/cluster.md.j2",  # 23e418b：成员故障单表
        "src/report/templates/single.md.j2",  # 4c37c30/23e418b：代码变更分析等段
        "src/utils/__init__.py",  # f890294/f7faf2d：日志装配 API 改名（setup_logger→setup_logging）
        "src/utils/helpers.py",  # 9a152bb：normalize_evidence 迁入（utils 层单一实现）
        "src/utils/logger.py",  # f890294/9a152bb：#12 重写（contextvar + 单一装配入口）
        "src/visualization/cluster_scatter.py",  # 4c37c30：umap 走 import_optional
        "tests/__snapshots__/test_snapshots.ambr",  # 4c37c30/9a152bb/23e418b：快照随报告面更新
        "tests/analyzer/test_handlers.py",  # bbcf2ff：删 PipelineOrchestrator 用例（实现已删）
        "tests/analyzer/test_material_parity.py",  # c8d2ed8：+第 5 条同源断言
        "tests/analyzer/test_pipeline_refactored.py",  # f890294：correlation_id 贯穿断言
        "tests/api/routes/test_feedback.py",  # d1f491a：端点可达性回归（防再遮蔽）
        "tests/config/test_validator.py",  # 9a747b6：区间检查委派 pydantic 的契约测试
        "tests/e2e/cli/test_cli_workflow.py",  # 9a747b6：config set 落盘与回显用例
        "tests/feedback/test_gap_fixes_g10_g13.py",  # d1f491a：复发检测用例
        "tests/test_exceptions.py",  # 7be7e7d：LLMError 语义用例
        "tests/test_report_generator.py",  # 23e418b：改走公开入口 generate_single
        "tests/test_report_generator_enhanced.py",  # 23e418b：ReportType 导入面
        "tests/test_snapshots.py",  # 9a152bb/d1f491a：快照测试重写
        "tests/test_utils.py",  # f890294：删日志旧用例（迁往 tests/utils/test_logger.py）
        "tests/utils/test_logger.py",  # f890294/9a152bb/97816a8：logger 契约测试重写
        # ---- 2026-10-06 分发前重基线（a0aedc7 之后 master 一个月演进；A1 实测清单外 40 条）----
        # 裁定同 2026-09-29 #41 重基线：T' 随包取主线新版，敏感面由构建器残扫兜底
        # （重基线时残扫 0 命中）。逐路径对应批次实测自 git log。
        # 密钥门禁线（#40/#45/M4）：allowlist 收紧 + gitleaks --staged 旗标修复。
        ".gitleaks.toml",
        "githooks/gate-8.sh",
        # sprint-gate 平台路径修复（pathsep 劈碎夹具，838aca6）。
        "githooks/sprint-gate.sh",
        # scripts 演进（#63 规范库重解析 / #52 diff 口径实测）。
        "scripts/analyze_faults_v2.py",
        "scripts/extract_product_line_map.py",
        "scripts/parse_standards.py",
        "scripts/test_llm.py",
        # src/ 演进（#27 端点分级校验、#28 llm.provider 删除、#36 规则装载接线、
        # #62 温度警告、#64 报告缺件修复、#60 atomic_io 接线保留）。
        "src/__init__.py",
        "src/analysis/__init__.py",
        "src/analysis/standards_matcher.py",
        "src/api/__init__.py",
        "src/api/client.py",
        "src/api/dependencies.py",
        "src/api/models.py",
        "src/api/routes/analyze.py",
        "src/api/routes/clusters.py",
        "src/cli/main.py",
        "src/core/models.py",
        "src/feedback/__init__.py",
        "src/feedback/models.py",
        "src/rules/engine.py",
        "src/rules/models.py",
        "src/utils/atomic_io.py",
        # tests/ 演进（对应上面各批次的锁面测试）。
        "tests/api/routes/test_analyze.py",
        "tests/api/test_gap_fixes.py",
        "tests/api/test_server.py",
        "tests/clustering/test_analyzer_extended.py",
        "tests/e2e/api/test_user_workflows.py",
        "tests/e2e/run_e2e_tests.py",
        "tests/embedding/test_generator_extended.py",
        "tests/integration/test_clustering_real_data.py",
        "tests/report/test_generator.py",
        "tests/rules/test_engine.py",
        "tests/test_api_client.py",
        "tests/test_clustering.py",
        # 2026-10-10 销账：`tests/integration/test_sprint_gate.py`（子进程型测试按金字塔
        # 规范归位接口层后的主线**新**路径）不占本面——oracle 无此路径，属 t_only；
        # 旧路径 tests/test_sprint_gate.py 已移入 MAINLINE_DELETED。
        "tests/utils/test_atomic_io.py",
        # #59 e2e 验收的环境文档。
        "tests/e2e/E2E_SETUP.md",
        # ---- 2026-10-08 #65 零读者清面（A1 实测清单外 2 条）----
        # 两条都是"簇删了、包门面还写着簇的事"：`src/rules/__init__.py` 的 docstring 记下
        # engine_enhanced 三件套为何退场，`tests/analysis/conftest.py` 删掉了唯一读者是
        # fixture 的 `root_cause_validator`（连带 `mock_llm_provider`）。内容与 oracle 不同，
        # 取主线版（同上方裁定：T' 随包取主线新版，敏感面由构建器残扫兜底）。
        "src/rules/__init__.py",
        "tests/analysis/conftest.py",
        # 2026-10-12 A1 重基线（#67/#68 批次）：verify A1 实测 7 条清单外 blob 不等，
        # 全部为分叉后主线演进的正当差异（裁定 T' 随包取主线新版，残扫 A4 零命中兜底）：
        "src/cache/manager.py",  # 00da6e5 #67 产物落库
        "src/cli/commands/__init__.py",  # 220473f #17 复发通知 CLI
        "scripts/generate_alignment_report.py",  # 3a1eb2a #68 非 UI sprint 适配
        "tests/cache/test_manager_task22.py",  # 9a4ca7e 金字塔测试批次
        "tests/e2e/cli/test_user_workflows.py",
        "tests/test_cache.py",
        "tests/utils/test_circuit_breaker.py",
    }
)

# oracle 有而 T' 无的允许面（M1.1 实测 4）。超出即"交付丢了手工脱敏保住的文件"。
# 与 MAINLINE_DELETED 的区别是**原因**：这里全是"T' 侧主动不放行"（排除面/主线从未有），
# 而 MAINLINE_DELETED 是"主线已删除"。两者合集才是 A2 的完整允许面。
ORACLE_ONLY_ALLOWED: frozenset[str] = frozenset(
    {
        "AGENTS.md",  # 按脱敏清单 §2 裁定排除（见 EXCLUDE_FILES 注）
        "review/code-walkthrough.md",  # master 无此路径（oracle 侧内部评审文档）
        "review/code_review.md",  # 同上
        "sample_data/cache.db",  # EXCLUDE_PATTERNS *.db 防御排除
    }
)

# 主线已删除的路径（oracle 有、master@HEAD 已无 → T' 自然也不会有）。
# ⚠️ 语义与排除面严格区分：排除面描述的是"存在但主动不放行"（EXCLUDE_FILES 的条目被
# `test_ledger_entries_point_at_existing_paths` 锁"必须在 git 索引里"），而这些路径在索引里
# 已不存在，写进 EXCLUDE_FILES 会直接判红。登记在这里才能让"交付丢了手工脱敏保住的文件"
# （A2 本义）与"主线主动删死代码"机器可辨。
# 2026-09-29 #41 重基线登记（工程债清理批次实测，逐条依据 git log 145fbf0..HEAD）。
MAINLINE_DELETED: frozenset[str] = frozenset(
    {
        # 2026-10-06 分发前重基线销账：以下 22 条原登记于此（#34 的 18 个根目录一次性
        # 脚本 + 2 个寄生测试 + `.code-walkthrough-result.json`，处置史见 output/issue-34-acceptance.md
        # 与各面注释），但 A2 双向核对判它们陈旧——当前 oracle a0aedc7（单次提交历史）
        # 根本不含这些路径，"oracle 有、主线已无"不成立（两侧都无），留在账上
        # 只会让下次核对多一堆看不出原因的假差异。逐条依据：
        # `git ls-tree -r a0aedc7` 对本面做集合差。
        "src/analyzer/orchestrator.py",  # bbcf2ff：#13 收口①删除死实现（handlers 步骤化取代）
        "src/rules/pdf_parser.py",  # f519d73：#7 删除 PDFRuleParser（无调用方）
        "tests/test_logger_enhanced.py",  # f890294：#12 随 logger 重写删旧用例（契约迁往 tests/utils/test_logger.py）
        "tests/test_pdf_parser.py",  # f519d73：与实现同批删除
        # 2026-10-03 规则装载面清账（#36）：内置规则唯一事实源改回
        # `src/rules/engine.py::BUILTIN_RULES` 常量，下列三份零读者 YAML 随批删除。
        # ⚠️ 它们此前登记在 INTENTIONAL_DIFF（"如实注明现不会被自动加载"），
        # 但那份清单的语义是"两边都存在、T' 侧主动取不同内容"——文件已删，
        # 留在那里就是 AGENTS.md 点名的"陈旧记账"（清单条目回等/消失须判红），
        # 故按 docstring 口径移入 MAINLINE_DELETED。
        "src/rules/custom/example_custom_rules.yaml",  # #36 删（承诺自动加载但从不生效）
        "src/rules/builtin/java_rules.yaml",  # #36 删（9 条已并入 BUILTIN_RULES 常量）
        "src/rules/builtin/database_rules.yaml",  # #36 删（同上）
        # #36 的同批残留：YAML 删完后这两个目录只剩一行 docstring 的 `__init__.py`，
        # 于是"内置规范住在 src/rules/builtin/"这个形状在目录树上继续成立，而事实源是
        # `engine.py::BUILTIN_RULES`。扫描器按设计排除 `__init__.py`（re-export 不算读者，
        # 空包也就无人查），所以这条只能靠手工核——#65 清面时逐目录 `ls` 才看见。
        "src/rules/builtin/__init__.py",  # #65 删（空包壳，无任何 import 引用）
        "src/rules/custom/__init__.py",  # #65 删（同上；外部规则目录实为 data/rules/custom/）
        # 2026-10-02 零读者资产清面（#33/#39/#34）：
        # ⚠️ 这些原本登记在 EXCLUDE_FILES（"存在但不放行"），现文件已从主线删除 ⇒
        # 按上一条同源教训移入 MAINLINE_DELETED——留在排除面就是"陈旧记账"，
        # 且 EXCLUDE_FILES 被锁"必须在 git 索引里"，主线删除后会直接判红。
        "src/utils/metrics.py",  # #33 删（MetricsCollector 全族零读者，无 collector）
        "src/feedback/trigger.py",  # #39 删（RetrainingTrigger 零读者，无重训触发入口）
        "tests/utils/test_metrics.py",  # #33 与实现同批删除
        "tests/feedback/test_retraining_trigger.py",  # #39 与实现同批删除
        # 2026-10-06 零读者模块清面（#60）：6 条账全部销掉，5 个模块删除、1 个
        # （src/utils/atomic_io.py）**接线保留**，故不在此列。原登记在 INTENTIONAL_DIFF
        # 的 `src/analysis/clustering.py` 随删除迁入本面——留在 INTENTIONAL_DIFF 就是
        # "清单条目消失而未清理"，A1 会当场判红（2026-09-29 #41 起双向）。
        # ⚠️ 逐条对应测试同批删除（#33/#39 同口径），否则 fresh checkout 上
        # `pytest tests/` 会因 import 不存在的模块而集合期崩。
        "src/analysis/clustering.py",  # #60 删（与 src/clustering/analyzer.py 重复实现，src/ 零读者）
        "src/analysis/explainability.py",  # #60 删（SHAP 归因无入口可达，shap/matplotlib 从未安装）
        "src/visualization/charts.py",  # #60 删（9 符号零读者；报告侧另有在用的 chart 数据面）
        "src/security/input_validator.py",  # #60 删（规则未对研发云真实格式核实，无调用方）
        "src/security/token_manager.py",  # #60 删（需要本仓从不记录的 token 创建时间）
        "tests/analysis/test_clustering.py",  # #60 与实现同批删除
        "tests/analysis/test_explainability.py",  # #60 同上
        # tests/analysis/test_explainability_optional_deps.py 同批删除，但 2026-10-06
        # 重基线销账：oracle a0aedc7 不含该路径（两侧都无，非"主线删了 oracle 还留着"）。
        "tests/visualization/test_charts.py",  # #60 同上
        "tests/security/test_input_validator.py",  # #60 同上
        "tests/security/test_token_manager.py",  # #60 同上
        # 2026-10-08 零读者清面（#65）：扫描器的读者判定从"名字 token 撞上了"改成
        # "可归因证据（import 语句 / 唯一定义面 / 进程入口）"后，实测暴露 5 簇从未被
        # src/ 使用的实现——它们过去靠 `validate`/`get`/`language`/`check`/`analyze`
        # 这类全仓高频名维持"有人用"的外观。处置口径按 #60 先例（用户裁定：全删），
        # 重启条件写在 docs/ROADMAP.md（根因验证器见 §1，统计图表与归因见 §9）；
        # `[rules-watch]` extra 与 watchdog 的 mypy override 同批退场（与 `[explain]`
        # 同因：为不存在的调用点声明依赖）。
        # ⚠️ tests/analysis/test_watchdog_extra_hint.py 同批删除但**不登记**——oracle
        # a0aedc7 不含该路径（两侧都无），登记进本面会被 A2 双向核对判陈旧。
        "src/analysis/enhanced_llm_analyzer.py",  # #65 删（在产 LLM 链路是 src/analyzer/）
        "src/i18n/__init__.py",  # #65 删（国际化整包从未接线）
        "src/i18n/manager.py",  # #65 同上
        "src/i18n/translations.py",  # #65 同上（唯一"读者"是 manager 自己）
        "src/rules/engine_enhanced.py",  # #65 删（增强规则引擎不在产链，见 ARCHITECTURE §规则）
        "src/rules/advanced_models.py",  # #65 同上（唯一读者是 engine_enhanced，簇内互相顶命）
        "src/rules/condition_evaluator.py",  # #65 同上
        "src/security/__init__.py",  # #65 删（整包只剩 prompt_guard 的 re-export）
        "src/security/prompt_guard.py",  # #65 删（注入正则未对研发云真实载荷标定，无调用方）
        # 第 5 簇：`RootCauseValidator` 的唯一读者是 tests/analysis/conftest.py 的 fixture，
        # 在产的建议生成是 `src/analysis/improvement_recommender.py`（经
        # `src/analyzer/pipeline.py` 接线）。它与 `src/core/models.py` 里同批删掉的
        # `RootCauseValidation` / `LLMAnalysisResult` 一起，是 v4 设计稿从未接线的三件套。
        "src/analysis/root_cause_validator.py",
        "tests/analysis/test_enhanced_llm_analyzer.py",  # #65 与实现同批删除
        "tests/analysis/test_root_cause_validator.py",  # #65 同上
        "tests/i18n/test_i18n.py",  # #65 同上
        "tests/rules/test_advanced_rules.py",  # #65 同上
        "tests/rules/test_condition_evaluator.py",  # #65 同上
        "tests/security/test_prompt_guard.py",  # #65 同上
        # #34：18 个根目录一次性脚本的逐条处置（判据见 output/issue-34-acceptance.md）。
        # 16 个删除，1 个（run_cli.py）收编进 scripts/run_cli.py（新路径在 MUST_INCLUDE）。
        # ⚠️ 2026-10-06 分发前重基线销账：这 18 条 + 下方 2 个寄生测试原登记在本面，
        # 但 A2 双向核对判陈旧——oracle a0aedc7（单次提交历史）从未含它们，
        # "oracle 有、主线已无"不成立；处置史以 output/issue-34-acceptance.md 与
        # git log（37353cc/4adf590）为准，不再占用比对面。
        # 2026-10-10 移动类补账：开源准备把 CONTRIBUTING.md 自 docs/ 移至仓库根、
        # 子进程型测试 test_sprint_gate.py 迁入 tests/integration/（金字塔规范归位）。
        # 主线索引已只剩新路径（实测 git ls-files，满足本面"不在索引"反向锁），
        # 旧路径按本面语义补登，对应 A2 的 o_only 差异；新路径为 t_only，无需登记。
        "docs/CONTRIBUTING.md",
        "tests/test_sprint_gate.py",
    }
)

# oracle 缺陷的刻意补齐（T' 必须含，oracle 没有）：漏带 regenerate 会让 fresh clone 的
# pytest 在收集期 ImportError（tests/scripts/test_regenerate_improvements.py 依赖它）。
REINSTATE_FILES: frozenset[str] = frozenset({"scripts/regenerate_improvements.py"})
