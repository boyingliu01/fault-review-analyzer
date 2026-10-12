# Sprint 需求陈述（R1 Round 2 修订版）— #51 + #69

## 目标

数据库模型变更脚本成为单故障复盘链路的一等公民证据：取数（判据1）→ 确定性解析（判据2）→ 类目表达（判据3）→ 规范面最小落位（判据4）→ 红绿回归 fixture（判据5）；判据6（真实单复跑）降级为验收环境手动验证。同时移除 deprecated 别名 fault-review-single（#69），随本 sprint 发布 v0.8.0。

## Round 1 裁定（对 22 条 gap 的逐项回应）

### D1（裁定 arch-G1/tech-G7 blocker+major）：SQL 取数是独立辅助阶段，不并入 fetch

- 新增 `_run_aux_stage` 辅助阶段 **`sql_evidence`**（stage_status 新增第八键，四态语义与既有 aux 阶段一致）；**不并入 fetch**（fetch 保持 fail-fast 必需语义）。
- stage_status 七键锁面同步扩为八键：test_section_table_equals_payload_keys、SINGLE_PAYLOAD_KEYS、手册 §5.1 键表、ANALYSIS_FIELDS、_ANALYSIS_PAYLOAD_RESULT_FIELDS、HTML 徽标、stage_status 测试。
- 旧缓存兼容：读侧缺 `sql_evidence`/`sql_scripts` 字段时以确定性空值表达（沿用既有先例），不炸旧记录。

### D2（裁定 tech-G1 blocker）：取数契约补全（Round 3 已实证修复）

- 初版提取脚本解引用 depth 预算耗尽导致 3 处悬空 $ref；已修正（ref 链深度独立计数，上限 30）并重新生成：grep 断言 sqlContent/isRed/isRollBack/dbType/scripTypeName 共 15 处命中、悬空 $ref 为 0。BUILD 前再跑一次同款 grep 断言作为门禁。

### D3（裁定 arch-G3/tech-G2 major）：取数主体与回退链（Round 3 修订：三级）

- 单号解析顺序：**故障单号 → 引入单号（introduce_task_no 可解析时）→ 主从单关系解析**（`POST /devspace/rpc/v3/task/main-trunk-list`，以故障单号查关联单，取引入向单号后再查 /sql）。三级各自独立取数、逐级登记结果。
- 每次尝试与结果记录进 `sql_evidence` 产物的 **`probe_chain` 字段**（level/request/ outcome 可断言）；三级全空/失败 → degradations 记显式缺口 + 阶段 no_material/degraded，缺口标记贯通产物本体（#32/#49 同构）。
- AC-9 对 11844486 的通过条件：产物含脚本证据，**或**显式缺口声明且 `probe_chain` 完整记录三级尝试——动机与验收证物不再脱节。
- CLI 提供可选 `--sql-task-no` 覆盖参数：三级回退全空时允许人工指定单号重查（操作路径留档手册）。

### D4（裁定 arch-G5/tech-G3/G4 major）：判据2 拆两层

- **解析层（CI 可测）**：新模块 `src/analysis/sql_change_analyzer.py`，确定性正则识别语句类别枚举：{add_column, modify_column, alter_type, drop_column, create_index, drop_index, add_constraint, update_backfill, create_table, drop_table, other}；输入为脚本全文切分后的语句列表；回滚脚本（isRollback=Y）默认排除出"引入变更"分析、单独计数登记。**不判定"收窄方向"**（无旧 schema 基准，不可测）——类型/长度修改仅到语句类别级。
- **结论层（LLM 通道）**："是否存在与故障相关的模型变更"是 LLM 定性结论，CI 只锁 prompt 输入包含脚本原文与解析事实，不锁结论内容。
- **确定性产物字段**：解析层输出独立成 `sql_change_summary`（语句类别计数、涉及表/列、回滚脚本计数），进 analysis payload 与报告——不依赖 LLM 即可对外表达"该单有模型变更"。
- **AC-6 绿态的确定性来源（arch-G4 方案①）**：mock provider 按 prompt 内容铸造 `cause_type=database_model_change` 返回，fixture 断言 root_causes 类目命中——**该断言只验通道接线（脚本证据进了 prompt 且类目枚举已扩展），不验语义**；真实 LLM 的语义命中归 AC-9 手动验收。
- 方言范围：正则只覆盖 ANSI/MySQL/Oracle 常见 DDL 形态；复杂方言（存储过程等）归 other，不做语义全覆盖。

### D5（裁定 arch-G6 major）：类目轴归属

- 新增类目落在**根因轴 CAUSE_TYPES**（reasoning/generator.py），枚举值 `database_model_change`（"数据库模型变更"）；判据5 断言目标 = root_causes 的 cause_type 字段。
- VIOLATION_CATEGORIES 轴不动（违规轴本期不扩展）。

### D6（裁定 arch-G7/tech-G6 major）：判据4 production 数据契约

- 新增 `data/standards/production/database_design_standards.json`，**≥10 条**规则，rule ID 前缀与 core/models.py `database_design` 常量 ID 前缀一致（结构断言进 CI）；`standards_provenance.json` 记录来源；**wheel 打包含该文件的断言**进 CI（#48 联动收口）。
- `database_ops` 常量本期显式不动（保留为空承诺并在 CHANGELOG 注明），不做二选一拆除。

### D7（裁定 arch-G4/G8、feas-G1/G2 major）：验收分层

- **CI（pytest，零外部依赖）**：判据1 取数降级三态映射、判据2 DDL 解析 fixture、判据3 类目枚举与 Delphi 输入含脚本原文（mock provider）、判据4 结构断言、判据5 红-绿回归 fixture ×2（①无 Java 变更+仅 SQL；②Java 变更+SQL 共存，断言两类证据独立并列互不吞并）。
- **判据6 = 手动验收**：VERIFY 阶段人工执行（凭据与环境门控，DEVCLOUD_TOKEN 过期则降级为留档说明），产物快照留存 .sprint-state，不进 CI、不阻塞发布。

### D8（裁定 feas-G3/arch-G9 major）：#69 范围显式化

- 本 sprint 范围（可测 AC）：pyproject scripts 删别名、test_dependency_hygiene 删别名断言、手册 §1.3 提示块删除、CHANGELOG breaking 条目（与 extras 语义并列记录，版本 bump 0.8.0）。
- 组织性门槛（"确认无外部调用方 + 群通报"）为用户职责，不进 CI；外部 skill 消费方迁移提示由手册 §1.3 的 git 历史承担（v0.7.0 文档仍可查）。

### D9（裁定 tech-G8 minor）：鉴权边界

- client 新方法支持可选 `X-Operate-User-Code` 头（env `DEVCLOUD_OPERATE_USER_CODE` 注入）；手册注明"系统 Token 需该头、个人 Token 不需要"。

### D10（裁定 arch-G10 minor）：过期证据修正

- 需求证据表述修正：database_rules.yaml 已于 v0.5.0 删除；production 现有 security_standards.json + java_coding_standards.json，判据4 在此基础上新增。

## 验收标准（可测）

- AC-1：`client.get_task_sql(task_no)` 存在，单测（respx/mock transport）覆盖成功/空/超时/4xx 四态；可选操作人头注入可测。
- AC-2：PipelineResult 新增 `sql_scripts` 与 DDL 解析产物字段；写侧/读侧/徽标/键表锁面全绿；旧缓存缺字段读侧不炸。
- AC-3：`sql_evidence` 阶段三态映射可测（成功/no_material/异常 degraded+degradations 贯通产物）。
- AC-4：DDL 解析器对 ≥8 类语句类别的正/反例单测；回滚脚本排除逻辑可测。
- AC-5：CAUSE_TYPES 含 database_model_change 且 Delphi 结论复审输入含脚本原文（mock 断言）。
- AC-6：判据5 fixture ×2 红-绿（当前实现跑必红 → 实现后绿，绿后固定为回归）。
- AC-7：database_design production ≥10 条 + ID 前缀匹配 + provenance + wheel 打包含文件断言 + **加载器对齐断言**（StandardsManager 实际发现该文件、category 字段 == database_design、规则进入 StandardsMatcher 候选集）。
- AC-8：#69 四处移除 + 手册同步 + CHANGELOG breaking；CI 全绿（2633+ 条回归）。
- AC-9（手动）：11844486 复跑产物含脚本证据或显式缺口声明（环境允许时）。
