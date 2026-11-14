# 归档说明 — sprint-20261103-16

**归档时间**: 2026-11-14
**来源**: `.sprint-state/`（本仓**未** gitignore 该目录，且本 sprint 为单工作树、无 worktree 删除动作，
故归档是冗余保全而非唯一副本；仍按 sprint-flow Phase 6 的 MANDATORY 步骤执行）

## 归档范围与刻意排除

- **纳入**：`git ls-files .sprint-state` 的**已跟踪**文件，共 **151** 份（顶层 13 + `phase-outputs/` 138）；
  加本说明文件后目录内共 152 份。
- **排除 ①「脱敏映射表/」2 份**（`脱敏替换映射表.json` / `.md`，含 182 个真实单号 + 30 个 INC + 29 个品牌映射）。
  理由：`.sprint-history/` **不在** `scripts/delivery_policy.py` 的 `EXCLUDE_DIRS` 内
  （该清单只排除 `.sprint-state` 与 `.sprint-state-archive`），而映射表是"真实值 ↔ 占位值"的对照本体，
  经交付构建器 token 改写会自我指涉地失效，且一旦随包即等于交出脱敏密钥。
  先例：`.sprint-history/sprint-20261014-79/` 同样不含映射表。
  ⚠️ 映射表仍留在 `.sprint-state/脱敏映射表/`（私有主线库内，被交付面整目录排除）；
  **不得复制进任何对外分享物**。
- **排除 ②未跟踪的可再生评审输入**：`cw-*.md`（31）/`cw-*.err`（112）/`r1-*`、`r2-*` 逐轮 json+err 等。
  承 DR-018 裁定：分片材料属可再生输入，只留本机；**裁决台账 `cw-*.json`（112 份）已跟踪并已纳入本归档**。
- **排除 ③ `verify_batch.py`（顶层唯一一份 `.py`）**——**实测后追加的排除，理由是门禁面而非内容**：
  归档会把它变成**第二个同模块名的类型检查面**。本机实际执行的全局钩子按"变更的每个 `.py`"跑
  `mypy --ignore-missing-imports`（issue #58 的病灶），于是这份**内容完全相同的副本**被拖进类型门禁并判红：
  ```
  .sprint-history/sprint-20261103-16/verify_batch.py:33:5: error: Returning Any from function
    declared to return "dict[Any, Any]"  [no-any-return]
  ```
  判据（可重跑）：`cmp .sprint-state/verify_batch.py <归档副本>` → **byte 一致**；
  对**原件**跑同一条 mypy 命令，报错路径竟解析到**归档副本**（同模块名二义性，`checked 1 source file`）。
  ⇒ 该 error 是原件**既有**的潜在缺陷（声明门禁面只有 `mypy src/` + `mypy scripts/`，从来看不见它），
  不是归档引入的新缺陷；但归档会让它**在每次改到该副本时拦住提交**。
  处置：**不归档这份脚本**（原件仍被 git 跟踪、且在 git 历史里可查，无信息损失），
  **不**为了让归档通过而放宽 mypy exclude（那是"加一行排除让文件退出门禁"，本仓明令禁止），
  也**不**在发版提交里顺手改一个无关 helper 的类型注解（超出本次范围）。
  原件的这条 `no-any-return` 已登记为待处置项（见 `.sprint-state/emergent-issues.md` A-10）。

## 归档时发现的陈旧残留（属更早的 sprint，非本 sprint 产物）

本目录保留的是**归档当时** `.sprint-state/` 的原样快照，因此下列三份文件的内容属于更早的 sprint。
它们随后已被本 sprint（20261103-16）的新记录覆盖；原件在本目录与 git 历史中均可查：

| 文件 | 实际所属 sprint | 处置 |
|---|---|---|
| `phase-outputs/phase-6-summary.md` | sprint-20261014-79 | 本 sprint 重写 |
| `phase-outputs/retro.md` | sprint-20261014-79 | 本 sprint 重写 |
| `emergent-issues.md` | sprint-20260904-37 | 本 sprint 重写 |

同族 hazard（承 Phase 5 §7）：`.sprint-state/phase-outputs/specification.yaml` 曾是上一个 sprint 的副本；
本 sprint 的对齐判据一律显式 `--spec .sprint-state/specification.yaml`（顶层那份才是本 sprint 的规格，
`spec_hash=11dfcafae5e2…`，见 `phase-outputs/test-alignment-report.json`）。