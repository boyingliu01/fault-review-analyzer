# v0.8.0 — 数据库模型变更脚本进链路（#51）+ 别名移除（#69）

## ⚠️ Breaking Changes

### #69: 移除 deprecated 别名 `fault-review-single` + stage_status 七键扩八键

- `[project.scripts]` 移除 `fault-review-single` 别名（v0.7.0 命令名迁移的过渡别名，按预告在本大版本移除）：主入口 `fault-review` 与自检入口 `fault-review-check` 不变。脚本/CI/文档请统一使用 `fault-review <单号>`。
- `stage_status` 七键扩八键：新增 `sql_evidence` 键（fetch / preprocess / rules / code_change / **sql_evidence** / analysis / delphi_review / standards_match），取值语义不变（`success / no_material / degraded / failed`）。外部消费 stage_status 的脚本需感知第八键。
- 分析产物新增载荷键：`sql_change_summary`（数据库脚本确定性解析事实）与 `sql_probe_chain`（三级回退取数留痕）进 JSON/HTML 产物与 #67 读写两侧载荷；原始脚本内容不进外发载荷（脱敏边界）。

## ✨ Features

### #51: 数据库模型变更脚本证据全链路 + 规范面 database_design

- **采集面**：`APIClient.get_task_sql(task_no)`（`/devspace/rpc/v3/task/{taskNo}/sql`，可选 `X-Operate-User-Code` 头，env `DEVCLOUD_OPERATE_USER_CODE`）；CLI `--sql-task-no` 人工兜底。三级回退链（故障单号 → 引入单号 → main-trunk-list 主从单关系解析）逐级留痕 `sql_probe_chain`，命中即止；全空时显式缺口（degradations + 阶段 no_material）。
- **分析面**：新模块 `src/analysis/sql_change_analyzer.py`——确定性 DDL 解析器（注释剥离 + 字符串字面量遮蔽 + 按 `;` 切分），语句类别 11 枚举（add_column/modify_column/alter_type/drop_column/create_index/drop_index/add_constraint/update_backfill/create_table/drop_table/other），输出 `SqlChangeSummary`（类别计数/涉及表列/回滚脚本计数）；isRollBack=Y 的脚本排除出引入变更解析、单独计数。
- **类目表达**：`CAUSE_TYPES` 新增 `database_model_change`（根因轴）；reasoning/labeling prompt 注入数据库脚本证据段（sql_change_summary 摘要 + 每脚本头部 2000 字符原文，无脚本不注入）；Delphi 结论复审材料同步携带该段并进反证锚定面。
- **报告**：single.md/single.html 新增「数据库脚本证据」节（渲染 sql_change_summary；载荷含新键时报告必渲染对应节）。
- **规范面**：新增 `data/standards/production/database_design_standards.json`（12 条，rule ID 前缀 `DB-`，每条 `applies_to` 引用解析器 11 枚举）；`standards_provenance.json` 登记 hand_authored 出处。
- **手册同步**：§2.0 凭据表 `X-Operate-User-Code`、§3.1 `--sql-task-no`、§5.1 键表 `sql_evidence` 行、§4.1/§9 排障衔接。

## 📌 手动验收项（凭据门控）

- AC-9：真实故障单 `11844486` 复跑（需有效 `DEVCLOUD_TOKEN`），产物应含脚本证据或含完整 probe_chain 的缺口声明。

**Full Changelog**: v0.7.0...v0.8.0
