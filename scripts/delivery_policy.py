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
    # ⚠️ 2026-10-25 起：主线的 参赛材料/ 仍整目录排除。但**已发布过的交付仓里**有一份
    #    脱敏后的 docs/参赛材料/（8 份），用户明确要求保留 ⇒ 由 CARRIED_FROM_REMOTE
    #    从 oracle ref 原样携带，不经主线。两者不冲突：排除面管"主线的新增不进包"，
    #    携带面管"已在包里的不能因重建而消失"。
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
        # 合成 fixture（#78）：`*.db` 模式排除的是真实缓存库，这一份是
        # `scripts/gen_sample_fixtures.py` 产出的假单号样本（900001+）。离线冒烟
        # `TestOfflineSmokeFixture` 依赖它——不随包，fresh checkout 固定 2 条红。
        "sample_data/cache.db",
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
    "*.db",  # 真实缓存库；合成样本 sample_data/cache.db 由 EXCLUDE_FILE_EXCEPTIONS 放行（#78）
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
    # 内容寻址的 git blob sha（40 位十六进制），不是凭据。
    # detect-secrets 的 HexHighEntropyString 会把它当高熵 hex —— 显式 allowlist，
    # 因为 gen_secrets_baseline 的"裸 hex 过滤"只在生成/核对侧生效，
    # 而 pre-commit 的 detect-secrets-hook 不认那层过滤（两边口径必须靠本注释对齐）。
    "pinned_blob": "41863c4dc294b105fa95ce476a699a64dfc0d7f3",  # pragma: allowlist secret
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
    # 否则产出"内部研发平台"双写）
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
    # ---- 2026-10-25 构建残扫补登（verify_delivery 实跑红：这些真实号早就在交付面内，
    #      但 TICKET_MAP 漏收 ⇒ 交付物里原样带真实单号。全部为"引用"而非故障数据，映射为占位号）----
    "11834534": "90000019",  # CHANGELOG.md（历史重构记录里作为"同xxx"示例引用的单号）
    "11874684": "90000031",  # CHANGELOG.md（脱敏补抓案例里被当作"第 182 个真实单号"举例）
    "11927203": "90000032",  # CHANGELOG.md（重复单对比被跳过的一对 (11927203, 11948713)）
    "11948713": "90000040",  # CHANGELOG.md（同上，同一对里的另一单）
    # 以下 6 条来自 data/standards/online-source/docs/*.md 的"规范来源：安全治理单/故障单xxx"引用
    "11537913": "90000041",  # docs/{106581,23632}.md —— gomo app 安全治理「Sensitive Information Included in Snapshots」
    "11546904": "90000042",  # docs/{106581,23632}.md —— gomo app 安全治理「Abuse of URL Schemes」
    "11547236": "90000043",  # docs/{106581,23632}.md —— gomo app 安全治理「Excessive Application Permissions」
    "11537910": "90000044",  # docs/23632.md —— gomo app 安全治理（设备日志敏感信息泄露 / No Tapjacking Protection）
    "11109465": "90000045",  # docs/{4083,4084}.md —— 产品安全治理 V9 数字签名 JS 加固
    "11511020": "90000046",  # docs/{4083,4084}.md —— 规范 18/26 章「PERF-001 防止前端重复提交」来源故障单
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
    # ---------------------------------------------------------------------
    # 2026-10-25｜参赛材料 8 份的显式豁免（用户裁定方案 ②：原样保留）。
    #
    # 裁定链：用户要求"保留参赛材料、不因重建而消失" → 但它们实测有 28 处残扫命中
    # （研发云 8 处、iwhalecloud 2 处、Singtel 1 处，其余为同值重复）→ 用户确认
    # ①"原样保留 + 豁免残扫"、②"Singtel 在 gitea 内部可见范围内可接受"。
    #
    # 为什么可以豁免（不是"看着无害就放行"）：
    #   1. 载体是 **gitea 内部开源仓**，仅公司内部可访问，不对外分发；
    #   2. 这些词在参赛材料里是**叙述性提及**（赛题页链接、脱敏清单自身在列举
    #      "哪些内容需要脱敏"、演示命令里的平台名），不是端点或凭据；
    #   3. `批次明细数据_181单_脱敏版.json`（数据本体）**0 命中**，真实故障数据面是干净的；
    #   4. 真实单号面 0 命中（已由 _scan_carried 的单号扫描单独验证）。
    #
    # ⚠️ 这不是把规则改松：allowlist 按 (路径, 规则名, 值) 三元组精确匹配，
    # 只对这 8 个路径生效，且只放行下列字面值。任何**新增**的敏感词仍会 fail-closed。
    # 新增/审视这批豁免时请对照 docs/研发云集成改造方案.md 的 D-R3。
    # ---------------------------------------------------------------------
    ("docs/参赛材料/AI复盘与产品线复盘结论对比分析报告.md", "品牌名", frozenset({"研发云"})),
    (
        "docs/参赛材料/参赛材料总清单.md",
        "内网域名",
        frozenset({"iwhalecloud"}),
    ),
    ("docs/参赛材料/参赛材料总清单.md", "品牌名", frozenset({"研发云"})),
    ("docs/参赛材料/参赛陈述文档.md", "品牌名", frozenset({"研发云"})),
    (
        "docs/参赛材料/核心代码提交包脱敏清单.md",
        "内网域名",
        frozenset({"iwhalecloud"}),
    ),
    ("docs/参赛材料/核心代码提交包脱敏清单.md", "品牌名", frozenset({"研发云"})),
    ("docs/参赛材料/核心代码提交包脱敏清单.md", "客户名", frozenset({"Singtel"})),
    ("docs/参赛材料/演示环境与数据说明.md", "品牌名", frozenset({"研发云"})),
    ("docs/参赛材料/视频提词稿.md", "品牌名", frozenset({"研发云"})),
    ("docs/参赛材料/视频简介脚本.md", "品牌名", frozenset({"研发云"})),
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
        # 合成冒烟样本（#78）：构建源里被 `*.db` 模式命中，靠 EXCLUDE_FILE_EXCEPTIONS
        # 放行。列进这里让"排除面又把它吞掉"变成 A3 红，而不是又一个静默缺失。
        "sample_data/cache.db",
    }
)

# ---------------------------------------------------------------------------
# 从 oracle 原样携带进交付树的文件（2026-10-25 新增，D-R3）。
#
# 解决的问题：有一类文件**只存在于已发布的交付仓、主线里没有**，重建交付树会让它们
# 无声消失。参赛材料正是这一类：主线的 参赛材料/ 是未脱敏原文（含真实单号），
# 而交付仓里的 docs/参赛材料/ 是脱敏版且路径不同（docs/ 前缀）。
#
# 为什么不能复用 OVERRIDE_FILES：
#   1. 它绑定单一 ref（OVERRIDE_REF = fix/pre-share-blockers），那 8 份不在该分支；
#   2. 它对 no-op override **fail-closed**（源与主树内容相同即报错），而本批 8 份里
#      有 4 份与主线同名文件内容相同 —— 用 override 会被自己的防冻结守卫拦下。
#   而"携带"的语义恰恰相反：**不看主线，只看 oracle**，主线有没有同内容都无所谓。
#
# 内容源 = CARRIED_REF 指向的树（即上一次已发布的交付树）。取 blob sha 原样携带，
# 不做任何改写 —— 这些文件**已经在交付仓里存在过**，再改写反而会引入新差异。
# 缺一个即构建失败（fail-closed）：携带面是"不许丢"，不是"有则带上"。
# ---------------------------------------------------------------------------

CARRIED_REF = "delivery-oracle-v0.10.13"

# ---------------------------------------------------------------------------
# 验收 ref 的**回落链**（issue #93 路线 2，2026-12-03）
#
# 背景：`fix/pre-share-blockers` 与 `delivery-oracle-v0.10.13` 在 origin 上零命中、
# 本地对象也已不存在（实测 `git ls-remote` 全量 ref 列表确认），A1–A6 因此长期无法执行
# —— "验收一直在缺判据的状态下推进"。issue 给了二选一，这里实现路线 2：
#
#   > refs 确不可恢复时，把上次已发布交付树的"路径 → blob sha"清单入库，
#   > 构建器在 ref 缺失时按清单从交付仓重建树。
#
# 实现上不另造清单，而是**回落**到 `INTERNAL_OPEN_SOURCE_REF`：它就是"上一次已发布的
# 交付仓"本身（runbook 第 2 步 `git branch -f internal-open-source`），实测已包含
# OVERRIDE_FILES 4/4 与 CARRIED_FROM_REMOTE 8/8，语义与外来的钉住快照一致，
# 且**不会**让携带源变成"我本地刚 build 还没推的东西"。
#
# 关键约束：**首选仍是原 ref**。只有它不可解析时才回落，并在 stderr 说明用了哪棵树、
# 为什么 —— 静默换源等于把"验收"变成"验了一个别的树"。
# ---------------------------------------------------------------------------

#: 回落源：上一次已发布的交付仓（单次提交历史）。
INTERNAL_OPEN_SOURCE_REF = "internal-open-source"

#: 可为空的回落候补：远端跟踪名（本地未建分支但已 fetch 时也能用）。
_INTERNAL_OPEN_SOURCE_ALIASES = ("internal-open-source", "origin/internal-open-source")


def ref_is_resolvable(ref: str) -> bool:
    """该 ref 能否解析成树对象（缺失只是一次非零退出，不抛异常）。"""
    import subprocess

    proc = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{tree}}"],
        capture_output=True,
        check=False,
    )
    return proc.returncode == 0


#: 本次进程中发生过回落的 (名称, 首选ref, 实际ref) —— 供验收侧判定"这棵树是不是原树"。
FALLBACKS_USED: list[tuple[str, str, str]] = []


def resolve_delivery_ref(name: str, preferred: str) -> str:
    """`preferred` 可解析就用它；否则回落到上次已发布的交付仓。

    ⚠️ 回落**确实会**让"忘推 ref"这种可修的操作失误看起来像通过
    （Delphi 走查 AR-01/TC-01/FC-01 三席一致指出）：A1–A6 会在另一棵树上判绿。
    stderr 不是门禁，所以本函数除了打印，还把回落记录进 `FALLBACKS_USED`，
    由 `verify_delivery.py` 在**结论行**上显式标出，供 CI/人判定。
    """
    import sys

    if ref_is_resolvable(preferred):
        return preferred
    for alias in _INTERNAL_OPEN_SOURCE_ALIASES:
        if ref_is_resolvable(alias):
            print(
                f"⚠️  {name}={preferred} 不可解析，按 #93 路线 2 回落到 {alias}"
                f"（上一次已发布的交付仓）。A1–A6 验收的是**这棵树**。",
                file=sys.stderr,
            )
            FALLBACKS_USED.append((name, preferred, alias))
            return alias
    return preferred


def reset_fallbacks() -> None:
    """清空回落记录（每个验收进程开始时调用一次，避免跨调用累积）。"""
    FALLBACKS_USED.clear()


CARRIED_FROM_REMOTE: frozenset[str] = frozenset(
    {
        # 8 份参赛材料（用户裁定 2026-10-25：保留，不因重建而消失）。
        # 内容为脱敏版：真实单号 0 命中（主线同名文件有命中，故只能取这一侧）。
        # 文件名同时随主线 RENAME_DIRS 的约定落入 docs/ 前缀，与已发布路径一致。
        "docs/参赛材料/AI复盘与产品线复盘结论对比分析报告.md",
        "docs/参赛材料/参赛材料总清单.md",
        "docs/参赛材料/参赛陈述文档.md",
        "docs/参赛材料/批次明细数据_181单_脱敏版.json",
        "docs/参赛材料/核心代码提交包脱敏清单.md",
        "docs/参赛材料/演示环境与数据说明.md",
        "docs/参赛材料/视频提词稿.md",
        "docs/参赛材料/视频简介脚本.md",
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
        # 2026-10-14 oracle 重基线：oracle（internal-open-source）保持 dd9e06c（tree
        # 0cb21b8，master@185863d 交付），本轮构建新 T'（tree f359942，master@5342aec）。
        # 旧 39 条相对 38937d0 登记，但当前 oracle 树是 0cb21b8，两侧皆无 → 销账。
        # 本面重登为实测差集（git diff-tree -r 0cb21b8 f359942，30 条，与 verify diff 一致）。
        # 裁定沿用：T' 随包取主线新版（master@5342aec），敏感面由构建器残扫兜底。
        # ---- 2026-10-27 技术债清理：测试代码 CCN 重构（17 条） ----
        # 起因：修好 CCN 看板（它曾因 `-C 5` 不产生 Warnings 区块而恒报 0）后，全仓实测
        # 38 个 CCN > 5 的函数，全部位于 tests/（生产代码 0 个）。按 xp-gate Gate 3 的
        # ≤5 要求，把这 38 个重构降到阈值内（把条件链/循环内多分支/推导式 if 移进有名字
        # 的辅助函数），**断言与期望值一字未改**，改动前后同为 2898 passed / 3 skipped。
        # 下列 17 条即重构过的测试文件，故 T' 相对 oracle(dd9e06c) blob 不等。
        # 裁定：T' 取主线新版（重构后的版本显然优于旧版）。
        # 敏感面已实测：这 17 个文件在 T' 里 `iwhalecloud|whalecloud|浩鲸|研发云|git-nj`
        # 零命中（2026-10-27 逐个 `git cat-file -p <tree>:<path>` 验证），非脱敏遗漏。
        # 另注：`tests/integration/test_sprint_gate.py` 也重构过，但它本就在下方清单内，
        # 不重复登记（frozenset 重复无意义，且会让"计数现算"失真）。
        # 2026-11-19 #90：装载层部首归一（`normalize_radicals`）改了本文件，
        # oracle（internal-open-source@210762a）里那份是旧实现 ⇒ T' 取主线新版。
        # ---- 2026-10-25 CCN 技术债清理工程（git log 1cbf917..5aea288，331→0 超标函数）----
        # 裁定：T' 随包取主线新版。理由：这些文件全部是行为等价重构（每个文件都有
        # 逐位一致的差分对跑证据，记录在各批次 CHANGELOG 段），交付物应当拿到新代码；
        # 敏感面由构建器残扫兜底（本轮残扫 0 命中，build_delivery_tree rc=0）。
        # 2026-10-26（D-R3 携带面）：新增 5 条测试锁，交付树随包取主线新版。
        # 裁定理据同上——「主线前进、交付清单没跟上」的是 oracle 旧版，取它是缺陷。
        # ---- 2026-10-30（v0.11.2 交付）：产物静默残缺修复 + 自检误报修复（2 条） ----
        # 起因：v0.11.1 之后的两笔修复改了这两个测试文件——`66859a8` / `c124a83`
        # 修「空标签 / 空根因不登记降级，产物静默残缺」，`bf1c223` 修 self-check 的
        # 两处静默误报（探测 URL 少 `/v1`、被系统代理劫持）。oracle 侧仍是它们的旧版。
        # 定性：与上方各条同型——oracle 落后于主线，取旧版是缺陷，T' 随包取主线新版。
        # 敏感面已实测：两者在本轮 T'（tree d8a7bbb）里对
        # `iw[h]alecloud|w[h]alecloud|浩[鲸]|研[发]云|(?<!\d)11\d{6}(?!\d)` 均 **0 命中**；
        # 且构建报告 `actions` 对这两条无任何动作（原样收录，非脱敏遗漏），
        # 构建器 fail-closed 残扫亦已放行（verify A4 ✓）。
        # ======================================================================
        # 2026-12-03 按实测重登（#93 路线 2 落地后 A1 首次真正执行）
        #
        # 此前 A1 长期处于"断言未执行"（缺 ref），清单 169 条停在 dd9e06c 时代。
        # 本轮 ref 回落链生效后，A1 实测 diff = 178 条，与清单差 112 增 / 103 删。
        # 差异性质已逐类核实，全部是**良性演进**：
        #   · data/ 61 条 —— 本轮在线规范库全量刷新（16/59 → 59/59 篇）
        #   · src/ tests/ scripts/ —— 代码演进与两轮重构
        #   · docs/ githooks/ .github/ CONTEXT.md —— 文档与门禁同步
        # 裁定：T' 随包取主线现行内容，敏感面由构建器残扫（A4）兜底；
        # A3 已实测 CARRIED ⊆ T'（8/8 参赛材料在内），脱敏面未丢。
        # ======================================================================
        # ---- 2026-12-03 三段切分（#90）后重登 ----
        # 规范库产物新增 `description` 字段（说明段独立），下列文件的 blob 随之变化。
        # ---- 2026-12-03 三段切分（#90）：产物新增 description 字段 ----
        # 下列 7 个规范库文件因此 blob 变化（其余库的说明段为 0 或已一致）。
        # ---- 2026-12-03 ROADMAP §1 可落地性判定 ----
        # 新增 improvement_validator 并接入 RootCauseAnalyzer._to_result，下列 3 个
        # 文件因此相对 oracle 变化（RDOM 文档同步 + 结果模型新增 improvement_review 字段）。
        # ---- 2026-12-04 深度根因进报告（v0.15.0）----
        # ReportHandler 透传新参数、single_render 字段清单补该字段、
        # 载荷映射测试 fixture 补该字段，下列 3 个文件因此相对 oracle 变化。
        # ---- 2026-12-04 接通 --format excel（v0.15.1）----
        # CLI 入口把 EXCEL 加进 _SINGLE_FORMATS，FUNCTIONAL_GAP_ANALYSIS 修正可达性陈述。
        # ---- 2026-12-08 Gate 8 优先用项目 venv 的 detect-secrets（52cc950）----
        # 修掉 PATH 上 1.5.55 与 pyproject 锁定 1.5.0 不一致导致的每次提交误拦。
        ".env.example",
        ".github/actions/setup-env/action.yml",
        ".github/workflows/ci.yml",
        ".gitignore",
        ".gitleaks.toml",
        ".secrets.baseline",
        "CHANGELOG.md",
        "CONTEXT.md",
        "README.md",
        "data/standards/online-source/docs/102066.md",
        "data/standards/online-source/docs/106581.md",
        "data/standards/online-source/docs/107411.md",
        "data/standards/online-source/docs/119586.md",
        "data/standards/online-source/docs/121312.md",
        "data/standards/online-source/docs/121314.md",
        "data/standards/online-source/docs/121316.md",
        "data/standards/online-source/docs/136592.md",
        "data/standards/online-source/docs/20132.md",
        "data/standards/online-source/docs/217530.md",
        "data/standards/online-source/docs/222703.md",
        "data/standards/online-source/docs/222705.md",
        "data/standards/online-source/docs/222707.md",
        "data/standards/online-source/docs/234140.md",
        "data/standards/online-source/docs/236284.md",
        "data/standards/online-source/docs/23632.md",
        "data/standards/online-source/docs/239674.md",
        "data/standards/online-source/docs/24257.md",
        "data/standards/online-source/docs/259160.md",
        "data/standards/online-source/docs/259603.md",
        "data/standards/online-source/docs/260696.md",
        "data/standards/online-source/docs/261070.md",
        "data/standards/online-source/docs/261445.md",
        "data/standards/online-source/docs/261446.md",
        "data/standards/online-source/docs/281219.md",
        "data/standards/online-source/docs/287269.md",
        "data/standards/online-source/docs/4059.md",
        "data/standards/online-source/docs/4060.md",
        "data/standards/online-source/docs/4061.md",
        "data/standards/online-source/docs/4062.md",
        "data/standards/online-source/docs/4063.md",
        "data/standards/online-source/docs/4064.md",
        "data/standards/online-source/docs/4065.md",
        "data/standards/online-source/docs/4067.md",
        "data/standards/online-source/docs/4068.md",
        "data/standards/online-source/docs/4070.md",
        "data/standards/online-source/docs/4073.md",
        "data/standards/online-source/docs/4075.md",
        "data/standards/online-source/docs/4076.md",
        "data/standards/online-source/docs/4077.md",
        "data/standards/online-source/docs/4078.md",
        "data/standards/online-source/docs/4081.md",
        "data/standards/online-source/docs/4082.md",
        "data/standards/online-source/docs/4083.md",
        "data/standards/online-source/docs/4084.md",
        "data/standards/online-source/docs/4085.md",
        "data/standards/online-source/docs/4086.md",
        "data/standards/online-source/docs/4087.md",
        "data/standards/online-source/docs/4088.md",
        "data/standards/online-source/docs/4089.md",
        "data/standards/online-source/docs/4342.md",
        "data/standards/online-source/docs/47873.md",
        "data/standards/online-source/docs/53491.md",
        "data/standards/online-source/docs/53492.md",
        "data/standards/online-source/docs/97681.md",
        "data/standards/online-source/docs_index.json",
        "data/standards/production/android_coding_standards.json",
        "data/standards/production/cpp_coding_standards.json",
        "data/standards/production/database_design_online_standards.json",
        "data/standards/production/database_ops_standards.json",
        "data/standards/production/framework_dev_standards.json",
        "data/standards/production/ios_coding_standards.json",
        "data/standards/production/java_coding_standards.json",
        "data/standards/production/java_runtime_standards.json",
        "data/standards/production/react_coding_standards.json",
        "data/standards/production/rn_coding_standards.json",
        "data/standards/production/sql_development_standards.json",
        "data/standards/production/standards_provenance.json",
        "data/standards/production/vue_coding_standards.json",
        "docs/DEPLOYMENT.md",
        "docs/DEVELOPMENT.md",
        "docs/FUNCTIONAL_GAP_ANALYSIS.md",
        "docs/ROADMAP.md",
        "docs/SKILL_DISTRIBUTION.md",
        "docs/TECH_DEBT_PLAN.md",
        "docs/TROUBLESHOOTING.md",
        "docs/delphi-model-drift-incident.md",
        "docs/故障复盘分析系统/MANUAL_VERIFICATION_CHECKLIST.md",
        "githooks/gate-3.sh",
        "githooks/gate-8.sh",
        "githooks/sprint-gate.sh",
        "pyproject.toml",
        "scripts/analyze_faults_v2.py",
        "scripts/ccn_debt_report.py",
        "scripts/check_alignment_evidence.py",
        "scripts/check_delphi_local_models.py",
        "scripts/check_secret_tool_consistency.py",
        "scripts/fetch_project_map.py",
        "scripts/fetch_standards_online.py",
        "scripts/gen_secrets_baseline.py",
        "scripts/gen_standards_provenance.py",
        "scripts/parse_online_standards.py",
        "scripts/parse_standards.py",
        "scripts/patch_xp_gate_hooks.py",
        "scripts/reanalyze_with_images.py",
        "scripts/run_cli.py",
        "scripts/scan_zero_reader_assets.py",
        "scripts/start_api_server.py",
        "scripts/strict_check.py",
        "scripts/sync_xp_gate.py",
        "scripts/test_api_server.py",
        "scripts/verify_ci_locally.py",
        "scripts/verify_smoke_offline.py",
        "skills/fault-review/SKILL.md",
        "skills/fault-review/使用说明.md",
        "skills/fault-review/安装指南.md",
        "src/analysis/improvement_recommender.py",
        "src/analysis/root_cause/analyzer.py",
        "src/analysis/root_cause/models.py",
        "src/analysis/sql_change_analyzer.py",
        "src/analysis/standards_matcher.py",
        "src/analysis/violation_detector.py",
        "src/analyzer/handlers/analyze.py",
        "src/analyzer/handlers/code_analysis.py",
        "src/analyzer/handlers/preprocess.py",
        "src/analyzer/handlers/report.py",
        "src/analyzer/image_evidence.py",
        "src/analyzer/introduce_diff.py",
        "src/analyzer/pipeline.py",
        "src/api/client.py",
        "src/api/dependencies.py",
        "src/api/server.py",
        "src/cache/manager.py",
        "src/cli/commands/config.py",
        "src/cli/commands/report.py",
        "src/cli/main.py",
        "src/cli/review_check.py",
        "src/cli/review_entry.py",
        "src/cli/skill_profile.yaml",
        "src/config/manager.py",
        "src/config/models.py",
        "src/config/validator.py",
        "src/knowledge/manager.py",
        "src/report/generator.py",
        "src/report/single_render.py",
        "src/report/templates/single.html.j2",
        "src/report/templates/single.md.j2",
        "tests/__snapshots__/test_snapshots.ambr",
        "tests/analysis/test_improvement_recommender.py",
        "tests/analysis/test_violation_detector_extended.py",
        "tests/analyzer/test_analysis_payload.py",
        "tests/analyzer/test_conclusion_reviewer.py",
        "tests/analyzer/test_degradation_honesty.py",
        "tests/analyzer/test_delphi_reviewer.py",
        "tests/analyzer/test_image_evidence.py",
        "tests/analyzer/test_incident_injection.py",
        "tests/analyzer/test_introduce_diff.py",
        "tests/analyzer/test_pipeline_delegation.py",
        "tests/analyzer/test_pipeline_refactored.py",
        "tests/analyzer/test_pipeline_stage_status.py",
        "tests/analyzer/test_refactor_fallbacks.py",
        "tests/api/routes/test_clusters.py",
        "tests/api/test_client_extended.py",
        "tests/api/test_config_gate.py",
        "tests/api/test_diff_scope_and_fake_deletion.py",
        "tests/cache/test_manager_task22.py",
        "tests/cli/test_review_check.py",
        "tests/config/test_manager.py",
        "tests/conftest.py",
        "tests/e2e/E2E_SETUP.md",
        "tests/e2e/conftest.py",
        "tests/e2e/fixtures/test_data.py",
        "tests/e2e/pipeline/test_business_rules.py",
        "tests/e2e/test_smoke.py",
        "tests/integration/test_sprint_gate.py",
        "tests/knowledge/conftest.py",
        "tests/knowledge/standards_fixtures.py",
        "tests/knowledge/test_standards_data_contract.py",
        "tests/knowledge/test_standards_matcher.py",
        "tests/knowledge/test_standards_provenance.py",
        "tests/report/test_output_surface.py",
        "tests/scripts/test_check_delphi_local_models.py",
        "tests/scripts/test_delivery_policy_consistency.py",
        "tests/scripts/test_gen_secrets_baseline_check.py",
        "tests/test_broad_except_hygiene.py",
        "tests/test_config.py",
        "tests/test_dependency_hygiene.py",
        "tests/test_gate8_secret_gate.py",
        "tests/test_gate_alignment_cli.py",
        "tests/test_gate_reason_contract.py",
        "tests/test_review_entry.py",
        "tests/test_skill_docs_sync.py",
        "tests/test_xp_gate_hook_contracts.py",
        "tests/test_zero_reader_assets.py",
        "tests/ui/test_cluster_scatter_wiring.py",
    }
)

# oracle 有而 T' 无的允许面（M1.1 实测 4）。超出即"交付丢了手工脱敏保住的文件"。
# 与 MAINLINE_DELETED 的区别是**原因**：这里全是"T' 侧主动不放行"（排除面/主线从未有），
# 而 MAINLINE_DELETED 是"主线已删除"。两者合集才是 A2 的完整允许面。
ORACLE_ONLY_ALLOWED: frozenset[str] = frozenset(
    {
        # 2026-10-14 oracle 重基线：旧 4 条（AGENTS.md、review/*、sample_data/cache.db）
        # 与新 oracle 0cb21b8 两侧皆无。本面暂空。
        # （.dev-workflow/config.yml 不在此面：它是"oracle 有、主线已删"，归
        #  MAINLINE_DELETED。2026-10-26 曾因拿错 oracle 指针而误判为"两侧皆无"，
        #  已恢复，经过见 MAINLINE_DELETED 的注释。）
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
        # 2026-10-14 oracle 重基线：旧 2 条（skills/fault-review-single/*）相对 38937d0
        # 登记，但当前 oracle（dd9e06c，tree 0cb21b8）已无 fault-review-single 旧路径，
        # 两侧皆无 → 销账。本轮 o_only 实测 1 条：.dev-workflow/config.yml（oracle 有、
        # master 已删——f32b57b 移除早期 dev-workflow 遗留配置，构建排除面不含它），
        # 归 MAINLINE_DELETED。其余以 git diff-tree -r 0cb21b8 f359942 实测差集重登。
        #
        # ⚠️ 2026-10-26 更正：本条曾被我误销账一次，已恢复。误判过程值得记下来 ——
        # 当时核查用的是 `git cat-file -e internal-open-source:.dev-workflow/config.yml`，
        # 而那一刻 internal-open-source 已被 runbook 第 2 步移到了我自己的产物
        # `dbfb4a9`（不含本路径），于是"两侧皆无"的结论是**拿错了 oracle**得出的。
        # 换回真正的基准 dd9e06c 后实测：
        #   `git ls-tree -r internal-open-source -- .dev-workflow/`
        #     → 100644 blob 8a5d3c8…  .dev-workflow/config.yml   ← oracle 确实有
        # 教训：**核账前先确认 oracle 指针指向谁**。这与 ORACLE_PINNED_REF 的引入同源
        # （见 build_delivery_tree 的注释）：可移动分支当基准会自指，也会骗人。
        #
        # ⚠️ 2026-12-03 销账（#93 路线 2 落地时实测）：本条的登记基准是 dd9e06c，
        # 而该对象**已不存在**（随分支删除被 GC）。当前 oracle 已是 v0.11.2
        # （`internal-open-source` = 210762a），实测两侧皆无：
        #   `git ls-tree -r origin/internal-open-source --name-only | grep dev-workflow` → 0
        #   `git ls-tree -r HEAD --name-only | grep dev-workflow`                      → 0
        # "oracle 有、主线已删"的前提不再成立 ⇒ 按本面自己的判据（两侧皆无即销账）移除。
        # 保留上述历史注释：下次有人想加回来时，先确认基准 oracle 是谁。
    }
)

# oracle 缺陷的刻意补齐（T' 必须含，oracle 没有）：漏带 regenerate 会让 fresh clone 的
# pytest 在收集期 ImportError（tests/scripts/test_regenerate_improvements.py 依赖它）。
REINSTATE_FILES: frozenset[str] = frozenset({"scripts/regenerate_improvements.py"})
