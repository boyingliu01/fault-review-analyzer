# Sprint Decisions (sprint-20261014-79)

## Decision DR-001
- **Phase**: 1/6 PREP
- **Question**: 规模评估与隔离方式
- **Options**: lightweight / standard / complex
- **Choice**: **complex**
- **Rationale**: 改动涉及改进措施生成核心路径（improvement_recommender / pipeline / analyzer / sql_change_analyzer）+ 冻结契约测试，且影响全部 181 单 improvements 输出，需回归重算；用户明确要求完整 sprint + 不可跳过头脑风暴。master 为保护分支，已建 worktree 隔离。
- **Timestamp**: 2026-10-14T11:54+08:00

## Decision DR-002
- **Phase**: 2/6 DESIGN（架构选型，用户裁定）
- **Question**: 改进建议「类目 + 措施」由什么驱动？
- **Options**:
  - A) 证据驱动确定性分类（standard_matches/labels/sql_change_summary/violations 级联，删除根因文本关键词扫描）
  - B) 纯 LLM 驱动（actionable_improvements 唯一来源）
  - C) 混合（LLM 主 + 证据兜底）
- **Choice**: **C 混合（LLM 主 + 证据兜底）**
- **Rationale**: 用户原始诉求"让 LLM 得出改进措施、而非根因关键词匹配"。但 181 单 review_*.json 未持久化 actionable_improvements/layer（仅在线瞬态存在），纯 LLM 会令离线重算全空且非确定。混合方案：①类目由证据确权（standard_matches.category / labels 环节 / sql_change_summary / violations），彻底消除"DB 证据却归需求类"自相矛盾；②措施文本在线消费 LLM actionable_improvements，缺省/离线走证据模板兜底；③一致性校验：LLM 类目与证据冲突时回退证据类目并告警。这样既让 LLM 产出改进、又保证离线可复现与自洽。
- **Timestamp**: 2026-10-14T12:10+08:00

## Decision DR-003
- **Phase**: 2/6 DESIGN（LLM 增强范围，用户裁定）
- **Question**: 在线是否消费 LLM actionable_improvements 作为措施措辞增强？
- **Options**: 纳入本 sprint / 严格仅证据驱动留待后续
- **Choice**: **纳入本 sprint**
- **Rationale**: 用户要求 LLM 主驱动，故在线（pipeline 实时跑）若有 actionable_improvements 且校验通过（action 非空、priority∈{高/中/低}）即用其措辞覆盖措施文本，类目仍以证据为准、rule_ids 以 standard_matches 为准。注意：本沙箱无 DEVCLOAD_TOKEN，该路径以单测注入假 deep_root_causes 验证映射，live 质量需用户环境实跑确认。
- **Timestamp**: 2026-10-14T12:10+08:00

## Decision DR-004
- **Phase**: 2/6 DESIGN（提交方式，用户裁定）
- **Question**: 本次修复的提交组织
- **Options**: 整体合一 PR / 拆「紧急止血」先行 PR
- **Choice**: **整体合一 PR**
- **Rationale**: 证据驱动分类 + SQL 解析修复 + 契约测试修正 + LLM 措辞增强 + 181 单重算核对，单 PR 闭环，review 聚焦。
- **Timestamp**: 2026-10-14T12:10+08:00

## Decision DR-005
- **Phase**: 2/6 DESIGN（评审纪律替代说明）
- **Question**: R1 需求评审 / R2 delphi 三模型共识在本环境如何执行？
- **Options**: 真实 3-model delphi（环境不支持）/ 本地 self-review + 用户 AskUserQuestion 裁定
- **Choice**: **本地 self-review（深度代码实证）+ 用户裁定（AskUserQuestion 已记录 DR-002/003/004）**
- **Rationale**: 本沙箱无 3 模型 delphi 能力、gh 未认证。以"读真实代码 + 实跑 12028333 数据"替代 R1 实证；用户通过 AskUserQuestion 的三项裁定即 R2 共识（≥90% 等效）。明确标注此为环境降级，非设计缺陷。
- **Timestamp**: 2026-10-14T12:10+08:00

## Decision DR-006
- **Phase**: 3/6 BUILD（设计精化，实测驱动）
- **Question**: 类目应由"整单单一证据类目"还是"逐根因分类 + 强证据覆盖"决定？
- **Options**: A) 整单单一证据类目（全部根因共享一类）；B) 逐根因关键词分类 + 具体强证据整单覆盖
- **Choice**: **B（逐根因 + 强证据覆盖）**
- **Rationale**: 实测 batch-20261013 发现方案 A 把多因单压成单一类——12039738 根因[性能问题/设计缺陷/测试不足] 被压成单一"性能/数据库类"，丢失设计/测试维度，违反 AC4"DB/设计/测试归位"。方案 B 保留逐根因粒度（12039738 → [性能/数据库类, 设计类, 测试类]，与旧一致且更自洽），同时用具体强证据修复错配。
- **Timestamp**: 2026-10-14T13:40+08:00

## Decision DR-007
- **Phase**: 3/6 BUILD（覆盖权边界）
- **Question**: 哪些证据具"整单覆盖权"？
- **Options**: 全部证据 / 仅具体高信号证据（database_design/sql/security + sql 索引）/ 仅 database_design
- **Choice**: **仅具体高信号证据：database_design/sql → 性能/数据库类，security → 违规类，sql 建/删索引 → 性能/数据库类；宽泛 java_coding 不覆盖**
- **Rationale**: database_design 是导致 issue 错配的最强具体信号（12028333 → DB，修复"DB 证据却归需求类"）。java_coding 几乎每单都有（宽泛），若覆盖会把多因单压成单类（同 DR-006 问题）。security→违规类按 spec REQ-1 保留。无任何 std/violation/sql 时，labels 环节作弱证据兜底。root_causes 自由文本仅经**已修正的关键词兜底**参与逐根因分类（不再有"需求类在性能类之前""遗漏/缺失泛化词"的旧病灶）。
- **Timestamp**: 2026-10-14T13:42+08:00

## Decision DR-008
- **Phase**: 3/6 BUILD
- **Question**: `_build_db_measure_detail` 判"含索引/约束动作"的判据？
- **Options**: 看 category_counts 的**键**是否存在 / 看**计数 > 0**
- **Choice**: **计数 > 0**
- **Rationale**: category_counts 恒含全部 11 个键（值多为 0），旧实现只看键存在 → 零计数也误报"脚本已含建索引/约束变更"。REQ-5 使 ALTER ADD INDEX 正确归 create_index 后，改按计数>0 判定才准确（12028333 存储数据 create_index=0 → 走表名提示分支，更诚实）。
- **Timestamp**: 2026-10-14T13:45+08:00

## Decision DR-009
- **Phase**: 3/6 BUILD（盲评 Issue 1 处置）
- **Question**: `evidence_override_category` 的 violations 分支持续读 `v["category"]`（生产恒 None）——删除还是实现？
- **Choice**: **实现**：新增 `_violation_to_internal()`，按规则 ID 确定性前缀推导（`SEC-`/`SEC_` → 违规类；`DB-`/`DB_` → 性能/数据库类），显式 category 仍优先
- **Rationale**: 生产 violations（code_analysis/report）只写 rule_id/rule_name/severity/message/evidence，无 category ⇒ 旧分支死代码，spec REQ-1 声称的"violations 的 security → 违规类"从未生效。安全规则 ID 有稳定 `SEC-J000xx` 约定（violation_detector.py 实锤），按前缀推导既让承诺可兑现，又不引启发式臆测。补 4 条单测锁定。
- **Timestamp**: 2026-10-14T14:46+08:00

## Decision DR-010
- **Phase**: 3/6 BUILD（盲评 Issue 2 处置）
- **Question**: labels 整单弱证据覆盖是否对多因单生效？
- **Choice**: **多因单不套用**：`evidence_override_category(rec, *, multi_cause=False)`，`multi_cause=True` 时跳过 labels 弱证据 → 逐根因兜底
- **Rationale**: labels（如"编码环节"）是**整单级**标签，无法对应到具体根因；对多因单套用会把 [性能/设计/测试] 压成单一代码类，直接违 DR-006/AC4 的粒度保护。仅保留单因单使用（无粒度风险）。补 2 条单测。
- **Timestamp**: 2026-10-14T14:47+08:00

## Decision DR-011
- **Phase**: 3/6 BUILD（盲评 Risk 1：REQ-4 范围裁定）
- **Question**: spec REQ-4（持久化 `deep_root_causes` 使离线重算走 LLM 主路径）本 sprint 交付还是延后？
- **Choice**: **延后（deferred）**
- **Rationale**: ① 非本 bug（改进建议错配/丢弃 LLM 项）修复所必需——在线路径已由 REQ-3 消费 LLM 措辞，离线由 REQ-2 证据兜底；② 实现需把 `deep_root_causes` 加入 `_ANALYSIS_PAYLOAD_RESULT_FIELDS`，而 `tests/analyzer/test_analysis_payload.py` 锁定 payload 键集 **==** `_ANALYSIS_FIELDS` 读/渲染契约，会连带扩散到渲染链与契约测试——正是本 sprint 刻意回避的敏感面；③ 单列 follow-up sprint，避免扩大爆破半径。REQ-4 已在 specification.yaml 标 `status: deferred`。
- **Timestamp**: 2026-10-14T14:48+08:00

