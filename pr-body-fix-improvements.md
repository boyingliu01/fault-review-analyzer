## 修复内容

修复改进建议生成逻辑两个关联 bug：

1. **根因关键词错配**：`_categorize_root_cause` 的 `if/elif` 链中「需求类」排在「性能/数据库类」之前、且需求类含"遗漏/缺失/不明确"泛化词，导致 12028333（明显 SQL 性能问题）被错配为需求类、给出"需求评审 checklist"改进建议。
2. **丢弃 LLM 改进项**：`pipeline.py` 从不消费 LLM 生成的 `actionable_improvements`，LLM 分析结果被整体丢弃。

## 修复方案（DR-001~DR-011，见 `.sprint-state/decisions.md`）

- `improvement_recommender.py`：`_categorize_root_cause` 降级为「仅无证据时兜底」，优先级翻转为 性能/数据库 > 违规 > 设计 > 代码 > 测试 > 运维 > 需求，移除需求类泛化词；新增 `evidence_override_category()` 由确定性证据（standard_matches / violations / sql_change_summary）推导整单类目，宽泛 `java_coding` 不覆盖、多因单不套用 labels 弱证据（粒度保护 AC4）；`_violation_to_internal()` 按规则 ID 前缀推导违规/DB 类（修复 violations 覆盖分支死代码，DR-009）。
- `pipeline.py`：`regenerate_improvements` 接线 standard_matches / labels / actionable_improvements，在线消费 LLM 措辞、缺省/离线走证据模板兜底（DR-002/003）。
- `sql_change_analyzer.py`：`ALTER TABLE ... ADD [UNIQUE] INDEX/KEY` 归 create_index（此前落 other，导致 #73 DB 强化拿不到索引信号）。
- `_build_db_measure_detail` 改按计数>0 判定索引/约束（修零计数误报，DR-008）。

## 验证

- **真实数据重算（batch-20261013）**：12028333 → 性能/数据库类、措施落到 `mcc_offer_fulfill` 索引/SQL 访问路径、rule_ids 含 DB-00007/J000112/DB-00008（AC1）；需求类计数 1→0（AC2）；12039738 多因粒度保留（AC4）。
- **测试**：受影响面 970 passed；本 sprint 新增/改动测试 73 passed；全量 2718 passed（3 个环境性预存失败，非本 sprint 回归）。
- **门禁**：xp-gate check --all 9/10 passed（3 项为环境性预存：Gate 6 arch config、TS 工具缺失）。
- **盲评**：只读子 Agent REQUEST_CHANGES → 2 must-fix 已闭环（DR-009/010），REQ-4 延后（DR-011）。