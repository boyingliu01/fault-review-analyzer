# 盲评报告（Blind Review）— sprint-20261014-79 BUILD

- **执行方式**：只读子 Agent（Read/Grep/Glob + 只读 git），隔离审查 worktree 改动
- **审查范围**：`src/analysis/improvement_recommender.py`、`src/analysis/sql_change_analyzer.py`、
  `src/analyzer/pipeline.py` 及三个测试文件（`git diff`）
- **判定**：REQUEST_CHANGES（2 个 must-fix + 1 个范围疑点）

## 发现与处置

| # | 级别 | 发现 | 处置 |
|---|------|------|------|
| Issue 1 | Medium-High | `evidence_override_category` 的 `violations` 分支读 `v["category"]`，但生产 violations 无 `category` 键 ⇒ 死代码，spec REQ-1 声称的"violations 的 security → 违规类"从未生效 | **已修**：新增 `_violation_to_internal()`，按规则 ID 确定性前缀推导（`SEC-`/`SEC_` → 违规类，`DB-`/`DB_` → 性能/数据库类），显式 category 仍优先；补 4 条单测（SEC 命中、非 SEC 不覆盖、显式 category 优先）。见 DR-009 |
| Issue 2 | Medium | labels 弱证据一旦命中即作整单 `category_override`，对"仅有 labels 的多因单"会压平粒度（违 DR-006/AC4） | **已修**：`evidence_override_category(rec, *, multi_cause=False)`，多因单跳过 labels 弱证据 → 逐根因兜底；补 2 条单测。见 DR-010 |
| Risk 1 | — | spec REQ-4（持久化 `deep_root_causes` 使离线走 LLM 主路径）未交付 | **确认延后**：payload 键集受 `tests/analyzer/test_analysis_payload.py` 锁定 == `_ANALYSIS_FIELDS` 读/渲染契约，实现需扩敏感面，非本 bug 修复必需。记 DR-011，REQ-4 标 deferred |

## 已确认非缺陷（盲评复核结论）

- `_build_db_measure_detail` 的 count>0 判定：无回归（仅去除零计数误报，表名提示分支仍在）。
- SQL 正则 `\bADD\s+(?:UNIQUE\s+)?(?:INDEX|KEY)\b` 置于 ADD_CONSTRAINT 前：`ADD PRIMARY KEY`/`ADD CONSTRAINT`/`ADD UNIQUE (col)` 均不被误吞。
- pipeline 提取安全性：`result.deep_root_causes or {}` + `deep.get(...) or []`，空/缺失不抛异常。
- 顺带修正盲评 Suggestion 3/4/5：删除 `sql_change_analyzer.py` 陈旧注释、订正 `regenerate_improvements` docstring（"证据优先 + 关键词兜底"）、补 `recommend_measures` 的 `evidence_category` 参数说明。

## 复核后回归

- 受影响测试文件：**73 passed**（其中新增 5 条）。
- 真实数据重算（batch-20261013）：AC1/AC2/AC4 全绿（见 verification-events.jsonl）。
- ruff check + format：通过。
