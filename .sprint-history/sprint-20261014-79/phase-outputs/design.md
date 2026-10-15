# Phase 2/6: DESIGN (设计) — 头脑风暴 + 设计文档

> Sprint: sprint-20261014-79
> Issue: 改进建议由根因文本关键词匹配生成，丢弃 LLM 证据化改进项
> 用户硬约束：**头脑风暴环节不可跳过，需仔细考虑**。

---

## 0. 已查清的事实（代码实证，非假设）

1. **分类器 bug**（`improvement_recommender.py:311-340`）：`_categorize_root_cause` 对 `root_causes[].cause_type` 做 7 层 `if/elif` 子串匹配，顺序固定：
   `违规 → 需求 → 设计 → 代码 → 测试 → 运维 → 性能/数据库 → 默认代码`。
   - `demand_keywords=["需求","遗漏","缺失","不明确"]`（位置 2）
   - `test_keywords` 也含 `"遗漏"`（位置 5）→ 需求类抢先
   - `perf_db_keywords=["性能","数据库","SQL","索引","全表扫描","慢查询"]`（倒数第 2）
   ⇒ "设计遗漏""测试遗漏""SQL性能" 全被截胡到**需求类**。
2. **LLM 改进项被丢弃**：`RootCauseAnalyzer.analyze()` 已把 LLM 的 `actionable_improvements` 解析进 `RootCauseAnalysisResult.actionable_improvements`（`analyzer.py:214`），pipeline 的 `result.deep_root_causes = await self._analyze_root_cause_deep(...)`（`pipeline.py:961`）存的是 `asdict(RootCauseAnalysisResult)`（`handlers/analyze.py:330`），**本应含 actionable_improvements 与 deep_root_causes[].layer**。但 `_generate_improvements`（`pipeline.py:1243`）完全不读它，只调 `regenerate_improvements(root_causes/violations/sql_change_summary)`（`pipeline.py:1252`），根因文本关键词查表覆盖。
3. **致命约束（决定方案选型）**：实测 `output/batch-20261013/*/review_*.json`：
   - `deep_root_causes` 字段在 6/6 单里是 `{}` 或不存在；`problem_category` 顶层为 `None`；`actionable_improvements` / `layer` **均未持久化**。
   - 持久化可用的确定性信号只有：`standard_matches[].category`（`database_design`/`java_coding`/`security`）、`labels[].name`（环节：编码/设计/运维/测试/需求…）、`sql_change_summary`、`violations[].category`。
   - 以 12028333 为例：`standard_matches`=database_design×2 + java_coding，`labels`=编码/设计/运维环节（**无需求环节**）→ 正确类目应是**性能/数据库类**，与"需求类"结论直接矛盾。
4. **SQL 解析器 bug**（`sql_change_analyzer.py:69`）：`ALTER ... ADD INDEX/KEY` 显式落到 `other`，导致 #73 的 DB 强化逻辑（`_build_db_measure_detail` 只认 category_counts 里的 INDEX/CONSTRAINT）拿不到索引信号。
5. **契约测试冻结错配**（`test_improvement_recommender.py:331`）：断言"设计遗漏、测试遗漏 → 建立需求评审checklist和评审机制"为正确行为。

---

## 1. 头脑风暴：四种方案及其权衡

### 方案 A — 纯 LLM 驱动（actionable_improvements 唯一来源）
- ✅ 最贴合"让 LLM 得出改进措施"字面意图；语义丰富、可引用具体表/索引/规范。
- ❌ **离线重算必崩**：181 单的 `review_*.json` 未持久化 `actionable_improvements`，`regenerate_improvements`/`rerun_*` 跑一遍会全空（破坏"全仓唯一一份 improvements 组装口径"）。
- ❌ 需改 schema + 迁移 181 文件持久化 LLM 输出；非确定性（每次 LLM 结果漂移），复盘报告类目分布不稳，回归测试难写。
- ❌ 可靠性未知：LLM 是否稳定填满 `actionableImprovements` 无保证，空则整单无建议。

### 方案 B — 证据驱动确定性分类（移除根因文本关键词扫描）
类目由确定性信号级联推导，**彻底不再对 root_causes 自由文本做关键词匹配**：
1. `standard_matches[].category`：`database_design`→性能/数据库类；`java_coding`→代码类；`security`→违规类
2. `sql_change_summary` 含 DB 操作（建/改表、索引）→ 性能/数据库类（并注入具体表/索引细节）
3. `labels[].name`（环节）：设计环节→设计类；编码环节→代码类；运维环节→运维类；测试环节→测试类；需求环节→需求类
4. `violations[].category`：同上映射
5. 兜底 DEFAULT_CATEGORY（代码类）
- ✅ **确定性、可复现、离线可用**（所有信号均持久化）；12028333 直接归 DB 类，且不依赖 root_cause 文本。
- ✅ 类目来自 **LLM 匹配出的规范证据（standard_matches）+ 结构化 labels**，即"改进由 LLM 分析驱动、而非根因关键词匹配"的本质诉求已满足。
- ✅ 修复范围可控，单 PR 可闭环，契约测试可改为断言证据驱动。
- ⚠️ 措施文本仍是模板级（非 LLM 自由措辞）；但可由 #73 的 DB 细节 + 规范条款补足具体性。

### 方案 C — 混合（issue 原文推荐）：LLM 主 + 证据兜底 + 一致性校验
- 在线用 actionable_improvements 作主来源，离线/缺省走证据路径；类目与 standard_matches 冲突时告警回退。
- ❌ 与 A 同样受"离线 181 单无 LLM 输出"约束 → 离线实际仍走证据路径，等于 B 的离线行为；在线才享 LLM 文本。复杂度却翻倍（双路径维护）。
- ✅ 在线体验最佳，但背离"离线可复现"的工程纪律。

### 方案 D（推荐合成）—— 证据确权类目 + LLM 措辞增强
- **类目权威 = 证据**（同方案 B 级联），**措施文本 = 在线有 actionable_improvements 时取其措辞，否则用证据驱动的模板**。
- 这把"不应由根因关键词匹配推导改进"与"应让 LLM 产出改进"两个诉求同时落地：
  - 根因自由文本的关键词扫描**彻底删除** → 错配根因消除；
  - 类目由 LLM 匹配出的规范证据/结构化 labels 决定 → 不出现"DB 证据却归需求类"的自相矛盾；
  - 在线仍消费 LLM 的 actionable_improvements 文本（不丢弃）。
- 离线 181 重算：无 LLM 文本 → 走证据模板（确定性、正确），与在线体验差异仅在措辞丰富度，类目一致。

**结论：A 因离线约束不可行；C 在线才优于 B 却付出双倍复杂度；D = B 的离线正确性 + 在线 LLM 增强。本设计采用 D 作为工程落地形态，核心骨架是 B（证据驱动），LLM 措辞为可关闭的增强项。**

---

## 2. 落地设计（采用方案 D / 骨架 B）

### 2.1 分类逻辑重写
- 删除 `_categorize_root_cause`（根因文本 if/elif 扫描）。
- 新增 `_categorize_from_evidence(rec)`：`rec` 含 `standard_matches` / `labels` / `sql_change_summary` / `violations`。级联：
  1. 任一 `standard_matches.category == "database_design"` 或 `sql_change_summary` 含 DB 类别（create_index/add_column/alter_type…）→ `性能/数据库类`
  2. `labels[].name` 含"设计环节"且无更强信号 → `设计类`；"编码环节"→`代码类`；"运维环节"→`运维类`；"测试环节"→`测试类`；"需求环节"→`需求类`
  3. `violations[].category` 映射（java_coding→代码类，security→违规类，database_design→DB类）
  4. 兜底 `DEFAULT_CATEGORY`（代码类）
  - 级联优先级：DB 证据 > 环节标签 > 违规类别 > 兜底（DB 权重最高，因 12028333 正是 DB 证据被淹没）。
- `root_causes[].cause_type` 仅作为改进项里**人读 root_cause 标签**，不再参与类目判定。

### 2.2 regenerate_improvements 扩展
- 新增入参 `standard_matches`、`labels`（缺省兼容旧调用）。
- 内部用 `_categorize_from_evidence` 替代旧 `_categorize_root_cause`。
- 保留"证据不足"过滤、violation→rule_id 关联、top_n=5、空返回宁缺毋滥。

### 2.3 pipeline._generate_improvements 改造
- 调用 `regenerate_improvements` 时传入 `result.standard_matches`、`result.labels`、`result.violations`、`result.sql_change_summary`、`result.root_causes`。
- 在线增强（可选、可开关）：若 `result.deep_root_causes` 含非空 `actionable_improvements` 且校验通过（action 非空、priority ∈ {高/中/低}），用其措辞覆盖措施文本，类目仍以证据为准、rule_ids 以 standard_matches 为准。

### 2.4 sql_change_analyzer 修复
- `ALTER ... ADD INDEX/KEY` → `CREATE_INDEX`（`_CLASSIFY_RULES` 增一条；同步 `_build_db_measure_detail` 已认 category_counts 的 INDEX）。

### 2.5 契约测试修正
- `test_improvement_recommender.py:331`：`"设计遗漏、测试遗漏"` 不再断言需求类，改为断言证据驱动下的类目（设计/测试/或 DB，按传入信号）——具体断言随新逻辑定。
- 新增：`test_categorize_from_evidence` 系列（DB 证据→DB类、设计环节标签→设计类、需求环节→需求类、无信号→兜底）。

### 2.6 验收（对齐 issue 第 6 节）
1. 12028333 类目 = 性能/数据库类；措施落到 mcc_offer_fulfill 索引/SQL 访问路径；rule_ids 含 DB-00007/J000112/DB-00008。
2. "设计遗漏/测试遗漏/SQL性能/缺索引"根因不再归需求类。
3. standard_matches 含 database_design 时类目不得为需求类（自洽约束）。
4. 181 单重算：需求类占比显著下降、DB/设计/测试归位。
5. 在线 actionable_improvements 在 improvements[] 中可见（不丢弃）。

---

## 3. 风险与开放问题（待用户拍板）
- R1：离线 181 单无 LLM 文本，按设计走证据模板——是否符合"让 LLM 产出改进"预期？（设计已说明：类目由 LLM 匹配证据驱动，文本在线增强；离线确定性优先。）
- R2：在线 LLM 措辞增强是否纳入本 sprint，还是严格仅证据驱动（更小风险）？
- R3：是否把"紧急止血（关键词修复+契约测试+SQL解析）"作为独立先行 PR，还是与证据驱动整体合一 PR？

## 4. 决策记录占位（见 decisions.md / AskUserQuestion 结果）
