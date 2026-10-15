# [BUG] 改进建议由根因文本关键词匹配生成，丢弃 LLM 已产出的证据化改进项，导致 SQL/性能/设计根因被错配为"需求评审 checklist"

> 严重级别：**High**
> 类型：逻辑缺陷 + 架构设计缺陷
> 影响面：所有单的 `improvements[]` 字段（复盘报告 / 聚类分析的改进类目分布均受影响）
> 关联历史：#73（性能/数据库类模板）仅修了"半截"；`tests/analysis/test_improvement_recommender.py:331` 把错配行为写死为契约

---

## 一、现象（实证：单号 12028333）

`output/batch-20261013/12028333/review_12028333.json` 是该单在另一会话跑出的真实复盘结论：

- **根因**：`root_causes[0].cause_type = "设计遗漏"`（描述：mcc_offer_fulfill 表遗漏了 (batch_id, id) 查询模式的索引设计 → 性能瓶颈）。该根经由 Delphi 复审 `confirmed`。
- **最终改进建议**：
  ```json
  {
    "root_cause": "设计遗漏",
    "measure": "建立需求评审checklist和评审机制",
    "category": "需求类",
    "priority": "high",
    "expected_impact": "预计减少60%的需求遗漏类故障（当前占比100.0%）"
  }
  ```

矛盾点（同一份文件内自相矛盾）：

1. 根因写的是"**设计**遗漏"，改进类目却是"**需求**类"，预期影响文案甚至把根因重标成"**需求**遗漏类故障"。
2. 该单 `standard_matches` 命中的是 **DB-00007（索引变更评估在线写入影响）、J000112（避免大表扫描）、DB-00008（大表加索引在线变更）**——全是数据库/索引类规范，程序自己都知道这是 DB 问题，却输出了"需求评审 checklist"。
3. `labels` 是 编码环节 / 设计环节 / 运维环节，**没有任何"需求环节"**，改进类目却归需求类。

**结论**：SQL 性能 / 索引设计根因，被错误地套上了"需求评审 checklist"式改进建议，且该建议与程序自身算出的结构化信号（规范匹配、标签、根因定性）直接冲突。

---

## 二、根因（两层）

### 层 1（表层）：`ImprovementRecommender` 关键词匹配器本身错配

`src/analysis/improvement_recommender.py` 的 `_categorize_root_cause`（行 311-340）对根因文本做 7 层 `if/elif` 子串匹配，**顺序固定、命中即停**：

```
违规类 → 需求类 → 设计类 → 代码类 → 测试类 → 运维类 → 性能/数据库类 → 默认代码类
```

- `demand_keywords = ["需求","遗漏","缺失","不明确"]`（行 314）排在**第 2 位**；
- `perf_db_keywords = ["性能","数据库","SQL","索引","全表扫描","慢查询"]`（行 321）排在**倒数第 2 位**；
- "遗漏"一词**同时**出现在 `demand_keywords`（位置 2）与 `test_keywords`（位置 5），优先级让需求类赢。

后果（用真实模块逻辑复刻验证，8 个用例 7 个错配）：

| 根因文本 | 被分到 |
|---|---|
| SQL全表扫描缺索引导致性能下降 | 性能/数据库类 ✓ |
| 需求场景下的高并发SQL未做索引优化 | **需求类** ✗ |
| 设计阶段未评估SQL执行计划，缺失分页机制 | **需求类** ✗ |
| 测试遗漏导致SQL性能问题未发现 | **需求类** ✗ |
| 设计缺失导致SQL查询无索引 | **需求类** ✗ |
| 用例设计遗漏，SQL慢查询未覆盖 | **需求类** ✗ |

只要根因文本出现"需求 / 遗漏 / 缺失 / 不明确"任一泛化词，就被钉在需求类，**后面的"性能/数据库"关键词（SQL/索引/全表扫描）根本轮不到出场**。而根因分析 prompt（`src/analysis/root_cause/prompts.py:98-104`）强制每单做"需求-测试传导链例行检查"并要求"需求未定义规则时归因到需求环节"，LLM 写 SQL 性能根因时会顺手写上"需求场景/需求不明确/某规则需求缺失"，恰好命中需求关键词 → 触发错配。

讽刺的是，同一 prompt 第 103 行明确要求改进措施"写成可验收的规则表述，**而非'加强需求评审'式空话**"——而"需求类"模板（`MEASURE_TEMPLATES["需求类"]["high"]["measure"]`）恰恰就是它警告过的空话。

### 层 2（深层，更关键）：pipeline 丢弃了 LLM 已产出的证据化改进项

根因分析 prompt **已经要求 LLM 直接输出改进措施**（`prompts.py:120` 的 `actionableImprovements`，含 `type/action/owner/priority`；`prompts.py:128` 的 `checklistRecommendations`）。`RootCauseAnalyzer.analyze()` 也已解析并存入 `RootCauseAnalysisResult.actionable_improvements`（`analyzer.py:214/222`）。

但 `.actionable_improvements` 在整个 `src` 中**没有任何消费点**（grep 全仓为空）。pipeline 的 `_generate_improvements`（`pipeline.py:1243-1255`）**完全不读 LLM 的改进项**，而是调用 `regenerate_improvements({root_causes, violations, sql_change_summary})`——也就是层 1 那个关键词匹配器——用它的输出覆盖 `result.improvements`。

> **也就是说：LLM 已经给出了证据化、语义正确的改进建议，pipeline 却把它扔掉，换成"对 LLM 根因文本做关键词查表"的产物。** 用户"是不是该让 LLM 分析得出改进措施、而不是用关键词匹配"的直觉，程序其实已经实现了前半句，只是后半句（接线落地）没做。

---

## 三、为什么这是严重 bug

1. **结论与自身证据冲突**：程序自己算出的 `standard_matches` / `labels` / `problem_category` 都指 DB/设计，改进却归需求类——复盘报告内出现自相矛盾，损害可信度。
2. **系统性错配**：不是单例。所有根因文本带"遗漏/缺失/不明确/需求"字样的设计/测试/性能单，都被错配到需求类（见第二节复刻验证）。
3. **被测试锁死**：`tests/analysis/test_improvement_recommender.py:331` 断言 `"设计遗漏、测试遗漏" → "建立需求评审checklist和评审机制"` 为正确行为，把错配固化为契约，改分类逻辑必须先改这个测试。
4. **#73 只修了半截**：#73 为性能/数据库类加了专门模板，但放在 `if/elif` 链**最后**，只要前面 6 类任一关键词命中就截胡——12028333 即证据。且 `sql_change_summary`（`src/analysis/improvement_recommender.py:277`）的 DB 强化逻辑仅在 `category == "性能/数据库类"` 时触发，根因先被需求类截走，这段强化永远到不了。
5. **连带缺陷（建议同批处理）**：12028333 的 `sql_change_summary.category_counts` 里 `create_index = 0`、仅 `other = 1`，但脚本明明是 `alter table mcc_offer_fulfill add index idx_mof_batch_id_id (batch_id, id);`。SQL 证据解析器把建索引误判为 `other`，导致 #73 的 DB 强化连"索引"信号都拿不到。

---

## 四、修复设计（需仔细设计，请评审）

核心原则：**改进措施应由 LLM 基于证据直接产出（或至少由结构化证据信号驱动），不再由根因文本的脆弱关键词匹配查表得出。**

### 方案 A — 端到端：直接采用 LLM 的 `actionableImprovements`

把 `RootCauseAnalysisResult.actionable_improvements` / `checklistRecommendations` 作为 `improvements[]` 的主来源，经结构化校验（字段完整、可落地的 `action`、合理的 `priority`）后落地。

- 优点：语义正确，能引用具体表/索引/规范，天然避免关键词错配；与用户主张一致。
- 风险：LLM 非确定性、可能漏给；需与现有 Delphi/结论复核纪律衔接（建议把"改进措施是否可回溯到证据"纳入复核项）。
- 缓解：模板从"查表"降级为 **LLM 提示词里的约束词表**（保证类目口径一致），而非匹配逻辑。

### 方案 B — 证据驱动：由结构化信号推导类目，而非根因文本

新增 `_categorize_from_evidence(rec)`，输入改为整单结构化信号：

- `standard_matches` 含 `database_design / 索引设计 / java_coding(SQL)` → 性能/数据库类；
- `problem_category == "需求问题"` → 需求类；
- `labels` 的"环节"标签（编码/设计/测试/运维）→ 对应类目；
- `sql_change_summary` 的索引/表操作 → 触发 DB 类措施的**具体表/索引细节**。

彻底移除对根因自由文本的 `if/elif` 匹配；LLM 根因文本仅作为人读解释。

- 优点：确定性、复用程序已算信号，可直接修掉 12028333（standard_matches 全 DB → DB 类）。

### 方案 C — 混合（推荐）

- **主来源**：方案 A 的 LLM `actionableImprovements`（语义质量）。
- **确定性兜底/校验**：方案 B 的结构化信号作为 fallback 与一致性校验——若 LLM 未给或校验不通过，用结构化信号生成；若 LLM 给的类目与 `standard_matches` 明显冲突（如 DB 规范却归需求类）则告警/回退。
- **证据锚点**：改进措施须能回溯到 `standard_matches.rule_id` / `sql_change_summary.tables` / 具体索引，杜绝空话（呼应 prompt 第 103 行纪律）。

---

## 五、建议落地阶段

- **Phase 1（紧急止血，低风险）**：修 `_categorize_root_cause` 优先级（性能/数据库类前移；"遗漏/缺失/不明确"不再泛化挂需求类，需求类改用"需求描述不清/需求确认/验收标准"等更严格匹配）；同步改 `test_improvement_recommender.py:331` 契约；用 `regenerate_improvements` 对 181 单重算核对影响面。
- **Phase 2（根治）**：pipeline `_generate_improvements` 改用 LLM 的 `actionable_improvements` + `checklistRecommendations` 作主来源，关键词匹配器降级为校验/fallback（方案 C）。
- **Phase 3（证据锚点）**：改进措施绑定 `standard_matches` / `sql_change_summary`，并修 `sql_change_analyzer.py` 把 `alter table ... add index` 正确归类为 `create_index`。

---

## 六、验收标准

1. 12028333 的改进类目应为 **性能/数据库类**（而非需求类），措施落到 `mcc_offer_fulfill` 表索引 / SQL 访问路径，且能回溯到 DB-00007 / J000112 / DB-00008 之一。
2. 任意"设计遗漏 / 测试遗漏 / SQL性能 / 缺索引"根因，不再被归类为需求类。
3. `standard_matches` 含数据库类规范时，改进类目不得为需求类（自洽性约束）。
4. 修复后契约测试不把"设计遗漏→需求评审"视为正确；181 单重算报告中"需求类"占比显著下降、DB/设计/测试类归位。
5. LLM 已产出的 `actionableImprovements` 在最终 `improvements[]` 中可见（不被丢弃）。
