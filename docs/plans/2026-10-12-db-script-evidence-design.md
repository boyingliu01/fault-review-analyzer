# 数据库模型变更脚本进链路 设计文档（#51 + #69，v0.8.0）

日期：2026-10-12 ｜ sprint/2026-10-12-01 ｜ R1 需求评审 3/3 APPROVED（3 轮）
配套：requirements-statement.md（D1-D10 裁定 + AC-1~9）｜ 取数契约 docs/研发云API/根据单号查询脚本内容_OpenAPI.json

## 1. 需求摘要

故障单 11844486 的人工结论（根因=数据库模型变更脚本）在现有链路不可表达：采集面只有 commit diff、分析面 .sql 仅打标签、规范面无 DB 类目。本 sprint 打通「取数 → 确定性解析 → 类目表达 → 规范面落位 → 红-绿回归 fixture」全链，判据 6（真实单复跑）为手动验收。同时移除 deprecated 别名 fault-review-single（#69）。

## 2. 候选方案与 trade-offs

核心问题：SQL 证据在 pipeline 的落位。

| 方案 | 说明 | trade-offs |
|---|---|---|
| **A. 独立辅助阶段 `sql_evidence`** | 新增 stage_status 第八键，复用 `_run_aux_stage` 降级语义 | ✅ fetch fail-fast 语义不被污染；显式降级可断言；徽标可见。代价：八键锁面同步（7 处） |
| B. 折叠进 fetch 聚合 | get_full_task 加第四块 | ❌ 取数失败要么吞掉（重演 #51 指控）要么把辅助证据升级成必需（fetch 失败即整体失败，语义错误） |
| C. 塞进 code_change 的 diff 文本 | 与 Java diff 同通道 | ❌ 恰是 #51 指控的"模型证据被淹没于代码变更分析"；DDL 与 Java 分析器混装 |

**推荐 A**（R1 三专家共识）。

## 3. 推荐方案

### 3.1 采集面（REQ-1/2）

- `src/api/models.py`：`SqlScript` dataclass（sql_content/db_type/script_type_name/is_red/is_rollback/comments/update_date，字段名对齐契约 json 键 sqlContent 等）。
- `src/api/client.py`：`get_task_sql(task_no) -> list[SqlScript]`，GET /devspace/rpc/v3/task/{taskNo}/sql；可选 `X-Operate-User-Code` 头（env `DEVCLOUD_OPERATE_USER_CODE`，个人 Token 不需要）。单测四态：成功/空/超时/4xx。
- 取数回退三级链（probe_chain 留痕）：故障单号 → 引入单号（可解析时）→ main-trunk-list 主从单关系解析引入单。全空 → 显式缺口（degradations + 阶段 no_material）。
- CLI `--sql-task-no` 人工兜底覆盖。

### 3.2 pipeline（REQ-2）

- `PipelineResult` 新增：`sql_scripts: list[SqlScript]`、`sql_change_summary: SqlChangeSummary | None`、`sql_evidence` 进 `stage_status`。
- 新增 `STAGE_SQL_EVIDENCE = "sql_evidence"`，`_run_sql_evidence_stage` 走 `_run_aux_stage`：成功 → 按结果 success/no_material；单号全缺/接口空 → no_material；网络/凭据异常 → degraded + degradations 显式条目（贯通产物本体，#32/#49 同构）。
- 锁面同步（7 处）：`_ANALYSIS_PAYLOAD_RESULT_FIELDS`、report 读侧 `ANALYSIS_FIELDS`、`SINGLE_PAYLOAD_KEYS`、test_section_table 键集、HTML 徽标、手册 §5.1、stage_status 聚合测试。旧缓存缺字段 → 确定性空值。

### 3.3 分析面（REQ-3/4）

- 新模块 `src/analysis/sql_change_analyzer.py`：确定性正则解析语句类别枚举 {add_column, modify_column, alter_type, drop_column, create_index, drop_index, add_constraint, update_backfill, create_table, drop_table, other}；输出 `SqlChangeSummary`（类别计数、涉及表/列、回滚脚本计数）。`isRollback=Y` 的脚本默认排除出"引入变更"解析、单独计数。方言只覆盖 ANSI/MySQL/Oracle 常见形态，复杂语句归 other。
- `CAUSE_TYPES` 新增 `database_model_change`（根因轴；违规轴本期不动，database_ops 常量保留并注明）。
- LLM 注入：reasoning/labeling prompt 附脚本原文 + sql_change_summary；Delphi 结论复审输入同；CI 仅断言输入包含（mock provider），不锁语义输出。

### 3.4 规范面（REQ-6）

- 新增 `data/standards/production/database_design_standards.json` ≥10 条（字段类型/长度变更、非空约束、默认值、索引、升级回滚配对、存量数据兼容类目），rule ID 前缀对齐 `database_design` 常量；`standards_provenance.json` 记来源。
- CI 断言：StandardsManager 实际加载（category==database_design、≥10 条、进 StandardsMatcher 候选集）+ wheel 打包含该文件。

### 3.5 验收 fixture（REQ-5）

- 合成样本 ×2（禁真实数据入仓）：①无 Java 变更+仅 SQL 脚本；②Java 变更+SQL 共存（断言两类证据独立并列）。红-绿流程：先写测试证明当前实现红 → 实现后绿 → 固化为回归。绿态断言 = mock provider 铸造 `cause_type=database_model_change`（仅验通道接线）+ sql_change_summary 确定性断言。

### 3.6 #69 别名移除（REQ-7）

- pyproject scripts 删 `fault-review-single`；test_dependency_hygiene 删别名断言（保主名+fault-review-check）；手册 §1.3 提示块删除；CHANGELOG breaking 条目与 extras 语义并列；版本 0.7.0→0.8.0（pyproject + 相关版本一致性测试）。

### 3.7 文档（REQ-8）

- 手册：§2.0 凭据表加 X-Operate-User-Code 说明；§3.1 参数表加 --sql-task-no；§5.1 键表加 sql_evidence 行；§4.1 排障衔接；#69 的 §1.3 删除。

## 4. 成功标准

CI 全绿（AC-1~8，见 requirements-statement.md）+ AC-9 手动复跑（环境允许时，产物含脚本证据或含完整 probe_chain 的显式缺口声明）→ v0.8.0 发布，关闭 #51、#69。

## 5. R2 Round 1 修订（对 17 条评审意见的逐项裁定，优先级高于上文冲突处）

### R-1（裁定 arch-I1 blocker）：回退链全部锚定已入库契约

第③级 main-trunk-list 契约已补入 docs 契约文件（请求 `{taskNoList}`，响应 `data[].{taskNo, relatedTaskList[]}`，0 悬空 $ref）。三级链为：①`GET /task/{faultTaskNo}/sql`（契约锚定）→ ②`GET /task/{introduceTaskNo}/sql`（同端点，introduce_task_no 可解析时）→ ③`POST /task/main-trunk-list`（契约锚定，取 relatedTaskList 中引入向单号后再查 ①）。relatedTaskList 内单号/方向的字段语义以契约内联 schema 为准，实现前先以一条真实响应样本核验方向判定；不符则以实际响应修订契约文档。

### R-2（裁定 arch-I2 major）：probe_chain 独立字段化

`PipelineResult` 新增 `sql_probe_chain: list[SqlProbeAttempt]`，元素 schema `{level: fault|introduce|relationship, request: str, outcome: hit|empty|error|skipped, detail: str}`。进 `_ANALYSIS_PAYLOAD_RESULT_FIELDS` 与读侧锁面（与 sql_scripts/sql_change_summary 同批），AC-3/AC-9 的缺口断言落在该字段。

### R-3（裁定 arch-I3 / tech-R2-2 major）：三态映射机制写死

`_run_sql_evidence_stage` 的 step 内部：①捕获取数异常（网络/凭据/超时）→ 登记 DegradationNote + probe_chain(error) + **正常返回**（借 `_run_aux_stage` 的 degradations 增量分支落 degraded，不落 failed）；②单号全缺或三级全空 → 正常返回且产物空。阶段完成后调用方按产物空性二次改写 no_material（与 code_change 后置判定同构）。此为对 D1"与既有 aux 语义一致"的显式细化，不是对 `_run_aux_stage` 本身的扩展。AC-3 三态测试按此机制断言。

### R-4（裁定 arch-I4 major）：阶段编排位置钉死

`sql_evidence` 排在 fetch → preprocess → code_change → **sql_evidence** → analysis 之前（紧随 code_change）；加编排断言：进入 analysis 时 `result.sql_change_summary` 已就绪 **或** `sql_probe_chain` 已含非 hit 的缺口记录（二选一必成立）。

### R-5（裁定 arch-I5 major）：八键锁面扩为可执行清单（红/绿表现）

新增/同步以下锁面，实现 PR 描述逐一勾对：
1. `_ANALYSIS_PAYLOAD_RESULT_FIELDS`（pipeline.py）——新键不进则写侧丢字段（红：payload 断言）
2. report 读侧 `ANALYSIS_FIELDS`（single_render.py）——不进则 rerender 丢字段
3. `generate_single` / `build_single_report_payload` 形参与载荷键
4. `SINGLE_PAYLOAD_KEYS`（test_output_surface）
5. `test_section_table_equals_payload_keys`（=手册 §5.1 首列键集）
6. HTML 徽标（single.html.j2 macro + 徽标渲染测试）
7. 手册 §5.1 键表行
8. **tests/__snapshots__/test_snapshots.ambr**——整载荷等式比较，新增顶层键必红，重生基线
9. **skills/fault-review/SKILL.md:41 载荷顶层键清单**——加键后人工同步（无自动断言，列入 PR checklist）
10. stage_status 聚合/编排测试（含 R-3 三态与 R-4 编排断言）
11. 契约 grep 门禁测试（见 R-11）
12. **报告内容节**：single.md.j2（纯数据节）与 single.html.j2 内容体各新增「数据库脚本证据」节，渲染 `sql_change_summary`（类别计数/涉及表/列/回滚脚本计数）；配模板渲染断言——payload 含新键时报告必须出现对应节（红/绿可判，禁止"有键不渲染"的静默漂移）

### R-6（裁定 arch-I6 / tech-R2-3 major）：SqlScript 改 pydantic + 脱敏口径

- `SqlScript` 为 pydantic BaseModel（对齐 src/api/models.py 既有形态），序列化走 model_dump 单口径。
- **脱敏边界**：对外载荷（JSON/HTML）只含 `sql_change_summary`（解析事实：类别计数/表/列/回滚计数）与 `sql_probe_chain`；**原始 `sql_content` 不进外发载荷**，仅进 LLM prompt（内网端点）与 `--debug` 本地日志。SqlScript 全文仅在 PipelineResult 内存态与调试路径存在。

### R-7（裁定 tech-R2-1 major）：DDL 切分器算法落定

切分前先剥离注释（`--` 行注释与 `/* */` 块注释）→ 字符串字面量状态机扫描（单/双引号）→ 字面量与注释内文本不参与类别匹配 → 按 `;` 切分（PL/SQL BEGIN..END 块整体归 other）。AC-4 反例集必含三类：字面量内伪 DDL、注释内伪 DDL、PL/SQL 块。

### R-8（裁定 tech-R2-4/5/6 minor）

- AC-1 用 `httpx.MockTransport`（仓库既有先例），不引 respx。
- 端点落点：`code_api_prefix`（/portal/ai-gateway）+ `/devspace/rpc/v3/task/{taskNo}/sql`，复用 `_unwrap_envelope`/`_classify_business_failure`；X-Operate-User-Code 经 `_request` kwargs 逐请求注入，env 在请求时读取。
- prompt 注入点 = segments（build_segment_details），截断预算：每脚本原文头部 ≤2000 字符 + sql_change_summary 语句摘要；CAUSE_TYPES 落点 = **src/rules/categories.py**（需求文档的 reasoning/generator.py 表述系引用导入处，修正）。

### R-9（裁定 F-1 major）：红-绿时序

REQ-5 的 fixture 测试代码**先于** REQ-2/3/4 实现落地并跑红（TDD red-first），实现完成后转绿固化回归。切片执行顺序：REQ-1 →（REQ-5 测试先行）→ REQ-2/3/4 → REQ-5 转绿 → REQ-6 → REQ-7/8。

### R-10（裁定 F-2 major）：规则↔枚举对齐

database_design_standards.json 每条规则的检测说明/元数据须引用解析器 11 枚举中的类别（`applies_to: [alter_type, modify_column, ...]`），断言"规则引用的类别 ∈ 枚举全集"，防装饰性规则。

### R-11（裁定 F-3/F-4/F-5 minor）

- 版本一致性范围钉死：pyproject version、dist-info 一致性测试、CHANGELOG 0.8.0 段（Gate 0 断言 CHANGELOG 已更新）。
- #69 移除前全仓 grep `fault-review-single` 残留（含 CI 配置/脚本/文档），清零后才删。
- 契约 grep 门禁（sqlContent 等 ≥5 字段命中 & 0 悬空 $ref）落成 pytest 测试进 CI（R-5 清单第 11 项）。
