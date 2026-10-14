# Phase 3/6 BUILD — 总结（sprint-20261014-79）

## 目标
按 specification.yaml（REQ-1~REQ-6）修复改进建议生成逻辑：去除根因文本关键词优先错配，
改由确定性证据驱动；修正冻结错配的契约测试；修复 SQL 解析器 ALTER ADD INDEX 误归。

## 交付物（代码）

### 1. `src/analysis/improvement_recommender.py`
- **`_categorize_root_cause` 重写为「已修正的逐根因关键词兜底」**：
  - 优先级翻转为 `性能/数据库 > 违规 > 设计 > 代码 > 测试 > 运维 > 需求`（原性能/数据库类排**最后**，是错配主因）。
  - 从需求类关键词移除"遗漏/缺失/不明确"泛化词（原致"设计遗漏/测试遗漏"错归需求类）。
- **新增 `evidence_override_category(rec)`**（DR-007）：仅**具体高信号**证据具整单覆盖权
  - `standard_matches`/`violations` 的 `database_design`/`sql` → 性能/数据库类
  - `standard_matches`/`violations` 的 `security` → 违规类
  - `sql_change_summary` 的 `create_index`/`drop_index` > 0 → 性能/数据库类
  - 宽泛 `java_coding` **不覆盖**（保护多因单粒度，DR-006/AC4）
  - 无任何 std/violation/sql 时，`labels` 环节作弱证据兜底
- **`recommend_measures` 新增 `evidence_category` 入参**；`_generate_measure_for_root_cause` 新增 `category_override`。
- **`regenerate_improvements(rec)` 重写**：类目 = 覆盖（若有）否则逐根因兜底；rule_ids 合并
  `standard_matches`+`violations` 去重；`actionable_improvements` 非空且校验通过 → 作措施措辞（LLM 主）。
- **新增 `_coalesce_llm_measure`**：抽取/校验 LLM 措施措辞（priority 非法单条跳过，不整体否决）。
- **`_build_db_measure_detail` 改按计数 > 0 判定**（DR-008，修零计数误报"脚本已含建索引"）。

### 2. `src/analysis/sql_change_analyzer.py`（REQ-5）
- `_CLASSIFY_RULES` 新增 `ALTER ... ADD [UNIQUE] INDEX/KEY → CREATE_INDEX`，
  置于 `ADD_CONSTRAINT` 之前（`ADD UNIQUE INDEX` → 索引；`ADD UNIQUE (col)` 仍落约束）。
- 删除"ALTER ADD INDEX 落 other"的旧注释与行为。

### 3. `src/analyzer/pipeline.py`（REQ-3）
- `_generate_improvements` 传入 `standard_matches`/`labels`/`violations`/`sql_change_summary`/`root_causes`，
  并从 `result.deep_root_causes.actionable_improvements` 取 LLM 措辞（缺省走证据模板）。

### 4. 测试（REQ-6）
- `tests/analysis/test_improvement_recommender.py`：
  - 冻结契约 `test_regenerates_from_current_cause_types` → 重写为
    `..._evidence_driven`（12028333 形态：DB 证据 + "设计遗漏" → 性能/数据库类）。
  - `test_no_merge_across_categories`：设计遗漏→设计类（原断言需求类）。
  - 新增 `TestEvidenceOverrideCategory`（含盲评后补的 SEC 前缀 3 例 + 多因 labels 门控 2 例）
    与 `TestLlmMeasureEnhancement`（3 例）。
- `tests/analysis/test_sql_change_analyzer.py`：新增 `TestAlterAddIndex`（5 例）。
- `tests/scripts/test_regenerate_improvements.py`：旧断言"强化代码审查 not in measure"（在证据驱动下
  默认代码类会命中该短语）→ 改为断言过时根因"数据问题"消失。

## 盲评（read-only subagent）与盲评后修复

盲评判 REQUEST_CHANGES，2 must-fix + 1 范围疑点，均已处置（详见 `.sprint-state/phase-outputs/blind-review-report.md`）：

- **Issue 1（已修）**：`evidence_override_category` 的 violations 分支读 `v["category"]`（生产恒无）→ 死代码。
  新增 `_violation_to_internal()` 按 `SEC-`/`SEC_` 规则前缀 → 违规类（显式 category 优先）。见 DR-009。
- **Issue 2（已修）**：labels 整单弱证据会压平多因单粒度。加 `multi_cause` 门控，多因单跳过 labels。见 DR-010。
- **Risk 1（范围裁定）**：REQ-4（持久化 deep_root_causes）**延后**（DR-011）——payload 键集受
  `tests/analyzer/test_analysis_payload.py` 锁定，非本 bug 必需，单列 follow-up。

## 关键实测（batch-20261013 重算，AC1/AC2/AC4 证据）

| 单号 | 旧类目 | 新类目 |
|---|---|---|
| 12028333 | 需求类 | **性能/数据库类** ✅ |
| 12032877 | 代码类 | 违规类（security 证据覆盖）|
| 12039738 | [性能/数据库类, 设计类, 测试类] | **[性能/数据库类, 设计类, 测试类]** ✅ 粒度保留 |
| 12061727 | [性能/数据库类, 代码类] | [性能/数据库类, 代码类] ✅ |

- 需求类计数 1 → **0**（AC4：需求类占比下降）。
- 12028333 措施落到 `mcc_offer_fulfill` 索引/SQL 访问路径，rule_ids 含 DB-00007/J000112/DB-00008（AC1）。
- 验证脚本：`.sprint-state/verify_batch.py`（断言式，可重跑）。

## 测试与门禁
- 受影响测试文件：**73 passed**（盲评前 68 + 盲评后新增 5）。
- 全量回归：2718 passed / 3 failed —— 3 failed（`test_version_consistency` ×2 +
  `test_dependency_hygiene::...self_check` ×1）**已在干净 master 上完全复现**，为环境性预存失败
  （system python 3.12 未 `pip install -e ".[dev]"`，无 dist-info / 版本元数据），**非本 sprint 回归**。
- `ruff check` + `ruff format --check`：全部通过。

## 设计精化记录
DR-006（多因单粒度保护）、DR-007（覆盖权边界）、DR-008（索引判定按计数）、
DR-009（violations SEC 前缀）、DR-010（多因单 labels 门控）、DR-011（REQ-4 延后）见 decisions.md。
