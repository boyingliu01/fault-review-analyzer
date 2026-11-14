# Phase 5: SHIP（交付）— sprint-20261103-16

**Sprint**: sprint-20261103-16（`fault-review publish`：结论回写研发云，仅云端为空时）
**日期**: 2026-11-13
**状态**: completed（本地合并 + 远端整合；push 经 **DR-021** 显式授权后执行）
**分支**: `sprint/2026-11-03-01` → `master`（fast-forward）；`master` 再 merge `origin/master` ⇒ **`a6afb5d`**

## status

completed

## outputs

### 提交链（4 笔，全部经完整 pre-commit 门禁，无 `--no-verify`）

| commit | 面 | 规模 | Gate 5 | Gate 8 | Gate 11 |
|---|---|---|---|---|---|
| `afb808d` | `fix(githooks)`：sprint-gate 补 `--pre-commit` 模式 + 显式 UTF-8 读取 | 2 文件 | **子集 24%**（全局 82% 底线未核） | PASS | PASS（修复后首次可提交） |
| `8dc4577` | `chore(delphi)`：三席改云端固定模型 + 强化单席漂移判据 | 4 文件，+69/−36 | **子集 24%**（同上） | PASS | PASS |
| `fe49a29` | `feat(publish)`：publish 子命令全量 | 35 文件，+7305/−20 | **全量 3354 passed / 21 skipped @ 92.74%** ⇒ `PASS (coverage: 93%)` | PASS（暂存面 305 KB，no leaks） | PASS |
| `233cb62` | `docs(sprint)`：走查台账与 SHIP 期缺陷处置归档 | 128 文件，+6512/−358 | SKIP（纯记录，无代码变更） | PASS | PASS |

- **两种 Gate 5 读数不可互相"修正"**：变更面小时钩子跑子集并明写
  `subset run -- global floor not checked`（reason `partial_test_run_coverage_not_applicable`）；
  本 sprint 交付面的覆盖率证据是 `fe49a29` 那次**全量** 92.74%（阈值 82 来自 pyproject）。
- **Gate 11 的 PASS 带可见的旧 verdict**：message 现为
  `delphi-review APPROVED (verdict timestamp 2026-10-12T16:28:50Z), sprint phase 5 validated (sprint open 9 day(s)…)`。
  该 verdict 比本 sprint 开始早 22 天 ⇒ 属上游 [#807](https://github.com/boyingliu01/xp-gate/issues/807)
  前半"未验证却背书"，**本次未修**，只让它可见。不把它当"本 sprint 设计已全票"的证据。

### 合并与远端整合（DR-018 → DR-021）

- **本地合并**：`git checkout master && git merge --ff-only sprint/2026-11-03-01` ⇒ master 由 `df12e79` 前进到 `233cb62`。
- **前提变化（2026-11-13 实测）**：`git fetch origin master` 显示远端已由 `7116bcc` 前进到 `d19572c`
  （另一台机器 2026-11-04 的 `c469732`/`d19572c`：dev extra 钉 `lizard==1.21.3`、
  `TestHooksAreRunnable` 补 `@requires_hooks`、setup-env 加 `PIP_RESUME_RETRIES=10`、blind-except 基线复核注释）。
  本地变成 **2 behind / 10 ahead**，DR-018 的 fast-forward 前提失效 ⇒ **停下核对，未机械 push**。
- **用户裁定 merge（非 rebase）**：rebase 会改写本 sprint 全部 SHA，使台账引用的提交号失效。
  只读探针 `git merge-tree --write-tree` rc=0 无冲突；`git merge origin/master` ⇒ **`a6afb5d`**
  （双亲 `98380d5` + `d19572c`，`ort`，4 文件 +18 行），合并后 **0 behind / 11 ahead**、已跟踪面干净。
- **合并树全量回归**（合并前那次不覆盖远端 2 笔）：`3354 passed / 21 skipped / 16 warnings in 230.17s`，
  exit 0，**92.72%**（10820 stmts / 638 miss，阈值 82 达标），7 snapshots passed。
  用例数与合并前一致符合预期：远端两笔对 `src/` **零改动**。
- 合并提交**未跑 pre-commit 门禁链**（`git merge` 不触发 pre-commit），其证据是上面那次全量回归，
  不冒充"门禁全绿"。
- **push**：经 DR-021「提交推送合并」显式授权执行；push 前重新核对
  `git remote get-url --push origin` = `https://github.com/boyingliu01/fault-review-analyzer.git`（无代理替换）。
  远端最终状态以 `git rev-list --left-right --count origin/master...master` 实测为准，记入 Phase 6 CLOSE。
- 549 份分片材料 `.md`/`.err` 与 `cw-*-input.md` 等可再生输入仍留本机未跟踪（DR-018）。

### VERSION-GATE

- 本项目**无 VERSION 文件、无 package.json**，版本单一事实源 `pyproject.toml`（`0.11.2`），
  无 sync-version 同步链 ⇒ 不存在双写漂移面。
- 判据：`tests/test_version_consistency.py` **6 passed**。
  🔴 **本行原文有误，已于 Phase 6 更正**：曾写"含 CHANGELOG 顶部条目与 pyproject 一致性"——
  实读该文件 **6 条测试全部与 CHANGELOG 无关**（校的是 `pyproject` ↔ 已安装 dist 元数据 ↔
  `src.__version__` ↔ tag 形态）。CHANGELOG 顶部一致性**没有任何自动判据**，是人工纪律。
- 本次变更登入 `CHANGELOG.md` 的 `[Unreleased]` 段，**未过早 bump 版本号**（留待实际 release 统一处理）。
- ⚠️ 远端最新 release 仅 `v0.8.0`，与 `0.11.2` 不同步 ⇒ SHIP→CLOSE 门禁第 4 项 WARNING，未处置。
- **后续（Phase 6 / DR-023 已处置）**：用户指示"发一个新版本"⇒ bump `0.11.2` → **`0.12.0`**、
  `[Unreleased]` 转 `[0.12.0] - 2026-11-14`、重装 editable 使 dist 元数据对齐、发 tag + GitHub release。
  第 4 项 WARNING 因此消除；详见 `phase-6-summary.md`。

### 交付形态（安全边界，未因合并而改变）

- **默认 dry-run**；`--apply` 需双钥匙（`DEVCLOUD_WRITEBACK_ALLOW` 精确等于 `1` + 非 CI）。
  CI 全文不含该变量（`TestCiNeverEnablesWrites` 三条锁），全仓只有 `src/publish/runner.py` 读它。
- **本 sprint 未发生任何真实云端写入**：测试全程 `httpx.MockTransport`，不向
  `POST /adAnalysis/created/task-analysis` 发写请求。真实写仅在用户指定测试单 + 显式授权下**人工**执行。
- 只写 `taskId` / `analysisRole="dev"` / `conclusion`；云端任一源非空或已确认 ⇒ 零写。
- 发布前自检 `python scripts/check_publish_lock_root.py`（锁目录与仓库根同 `st_dev` + 可写探针）。

### 上游登记与本机改动撤销条件

- [#806](https://github.com/boyingliu01/xp-gate/issues/806)、[#807](https://github.com/boyingliu01/xp-gate/issues/807)（bug / p1-should-do，OPEN），正文带命令+输出与对照案例。
- 本机改动清单与撤销条件见 `feedback-log.md` §8（仓库内 `githooks/sprint-gate.sh` + 契约测试，**未动全局层**）
  与 §10（机器级 `~/.config/xp-gate/.delphi-config.json` 三席同步，备份
  `backup/delphi-global-before-cloud-sync-20261112T154332Z/`，sha256 `4d1ff919…dcdf17`）。
- 跨机判据一律是命令，不是本机恢复文件：`python scripts/check_delphi_local_models.py`、
  `python scripts/sync_xp_gate.py --check`、`git hook run pre-commit`。

## decisions

- **DR-018**：用户选 ③「提交 + 本地合并到 master」，选择时已看到预览里明示的
  `git push origin master → Gate MW skipped (main_branch_push)` ⇒ 属**人工裁定放行**，
  推翻 DR-017 的"不以改推 master 规避 MW"承诺；不是我方自行规避。
- **DR-019**：Gate 11 最小兼容修复（用户选"最小兼容修复（推荐）"），独立成笔，不混进 publish；
  整体采用上游那份已实测否决（本仓 20 条契约测试 16 failed / 4 passed）。
- **DR-020**：提交过程中门禁抓出的三条本仓缺陷按"修夹具/判据形态、不放宽功能断言"处置；
  Gate 8 走窄范围白名单（精确路径 + 形态正则 + 双向锁），不改低熵夹具、不用 `--no-verify`。
- **DR-021**：远端前进 2 笔使 DR-018 前提失效 ⇒ 用户裁定 **merge**（非 rebase，保台账 SHA 有效），
  随后「提交推送合并」**显式授权 push master**；push 前第二次明示 Gate MW 的 `main_branch_push` 跳过。
- 不做的事（承 DR-013/DR-016/DR-017）：不伪造 `.code-walkthrough-result.json`、不手改全局门禁脚本、
  不删改真实裁决台账、不在未授权下 push 或真实写回。

## 残余披露（不因合并或推送而消失）

1. **走查末轮非全票**：架构/可行性 REQUEST_CHANGES、技术 4/5 分片 APPROVED；逐条反驳见
   `cw-final-adjudication.md` §3。master 上这次合并与推送**未经 Gate MW 的走查校验**。
2. **Gate MW 的 `main_branch_push` 跳过**：DR-018 选定路径、DR-021 再次显式授权后使用。
   它仍会拦 `sprint/2026-11-03-01` 的任何 push（无全票证据文件）。
3. **Gate 11 的旧 verdict 背书**（#807 前半）未修，仅可见。
4. **`afb808d`/`8dc4577` 两笔的全局覆盖率底线未核**（子集运行），由 `fe49a29` 的全量 92.74%
   与合并树 `a6afb5d` 的全量 92.72% 覆盖交付面。
5. **真实写回路径尚未在真单上验证**：AC 中"指定测试单 + 显式授权人工执行"属 Phase 6 之后的独立动作，
   本 sprint 未执行，也不以"看起来测过了"充当验收。
6. **SHIP→CLOSE 门禁未全过**：第 1 项 FAIL（无 PR，DR-018 结构性后果）、第 4 项 WARNING（无 0.11.2 release）。
   逐项命令与实测见 `ship-close-gate.md`；进 Phase 6 前需补做或按 DR-012 形态人工覆盖。
7. **`lizard` 钉版漂移**：仓库声明 `1.21.3`，本机 venv 未装、PATH 上是系统 Python 的 `1.25.1`；
   全仓无版本锁断言 ⇒ 门禁看不见（与 #46 detect-secrets 同族）。未擅自装包/降级。

## next_phase_context

- Phase 6 CLOSE 的 SHIP→CLOSE 门禁：本地合并与远端整合均已完成（master = `a6afb5d`，含远端全部提交）；
  push 经 DR-021 授权执行，**远端最终状态须在 CLOSE 记录里以命令实测写明**。
  第 1/4 项仍未处置 ⇒ 门禁整体仍 BLOCKED，需用户裁定后才能进 CLOSE。
- **USER ACCEPTANCE 必须人工**（禁止自动化/跳过/伪造）：需用户在 dry-run 形态下核对
  `fault-review publish <单号> --user-id <id>` 的预览输出与拒写理由；真实 `--apply` 另行授权。
- 备份 `.sprint-state/` 后再做 #369 返工指标与 emergent issues 收口；
  本仓非 worktree 隔离（单工作树），清理只涉及分支指针，不涉及目录删除。
- 遗留 hazards 承 Phase 4 §7：`phase-outputs/specification.yaml` 是上一个 sprint 的副本，
  一切对齐命令必须显式 `--spec .sprint-state/specification.yaml`。