# Sprint Retro — sprint-20261103-16（`fault-review publish` 结论回写研发云）

**日期**: 2026-11-14
**范围**: 只在云端六处结论都为空时回写；默认 dry-run；`--apply` 双钥匙。

## 做得好的

1. **"停下核对"救了一次错误前提**。DR-018 当时认定"推 master 即 fast-forward"，
   2026-11-13 实测远端已由 `7116bcc` 前进到 `d19572c`（另一台机器的两笔 CI 修复），
   本地变成 2 behind / 10 ahead。**没有机械执行既定 push**，而是先跑只读探针
   `git merge-tree --write-tree`（rc=0 无冲突）、报告差异、由用户裁定 merge 而非 rebase。
   rebase 会改写本 sprint 全部 SHA，让 112 份走查台账与 DR-018~020 引用的提交号全部失效。
   **教训固化：前提是会过期的，执行前重新测一次比事后解释便宜得多。**

2. **拒绝伪造证据，四次都一样**。R1 真实结果 2/3（DR-013 走审计化 `--skip-evidence`）、
   走查末轮非全票（DR-016/017 **不写** `.code-walkthrough-result.json`）、
   Gate MS 豁免键（DR-022 先取得授权再写**一个**布尔字段）、
   对齐证据过期（DR-022 用门禁自己的 hint 重生成，而不是改判据）。
   每次都有"更省事但造假"的岔路，都没走。

3. **自己抓出自己的记录错误并公开纠正**。Phase 4/5 曾引用
   `spec_hash=8d54cf95f381…`/`head_commit=df12e79` 的对齐 PASS 当本 sprint 证据；
   实测现算 hash 是 `11dfcafae5e2…` ⇒ 那份报告描述的**不是当前这份规范**。
   DR-022 明写"作为本 sprint 证据不成立，已作废"，并重生成 + 复核
   （`check_alignment_evidence.py` → `✅ 对齐证据新鲜且 alignment_status=PASS`，rc=0）。

4. **门禁抓出的三条缺陷按"修夹具/判据形态、不放宽功能断言"处置**（DR-020）。
   尤其 1 MiB 脱敏那条：原来用 **1.0s 墙钟**上限，在 `-n auto --cov` 插桩下假红；
   改成**标度比 + 绝对 CPU 上限**双判后，正向三种负载都过，反向"故意二次的实现"
   被两条判据**各自**判红（11.7s / 12.9s）。**测的是复杂度，不是机器多快。**

5. **合并后重跑全量，而不是复用合并前的绿灯**。远端两笔对 `src/` 零改动，
   用例数不变符合预期，但仍跑了合并树全量：`3354 passed / 21 skipped @ 92.72%`。
   并且如实写明"合并提交未跑 pre-commit 门禁链（`git merge` 不触发），
   其证据是这次全量回归，不冒充门禁全绿"。

## 坑与改进

1. **门禁的执行顺序与文档预期不一致，且没人告诉你**。DR-018 以为推 master 会命中
   Gate MW 的 `main_branch_push` 跳过；实测**先被 Gate MS 拦死**
   （`sprint-gate.sh:222` Branch mismatch），根本没走到 MW。
   改进：判"某门禁会不会放行"时，先读**实际执行的那份钩子**的调用顺序，
   再读各关卡判据；不要按关卡编号推断顺序。

2. **豁免键存在，但没有任何 CLI 能写它**。`isolation.merged` 是 Gate MS 为已合并 sprint
   设计的豁免键，npm 包 lib 只读不写、`sprint-init` 只在建 sprint 时写 isolation，
   本仓集成测试在夹具里直接赋值 ⇒ 真实流程里**只能手工写**，而 sprint-flow 明令禁止手写
   `sprint-state.json`。这是上游的流程空洞（已留档，待授权开单）。
   改进：遇到"门禁要求的字段没有写入入口"时，先证明 git 判据成立、再取得显式授权、
   只写那一个字段、写后校验类型（Gate MS 对非布尔 fail-closed）。

3. **本地模型席位不稳定，评审漂移消耗大量轮次**。内部算力频繁调整导致本地席位持续
   `network_error`；改云端三席后仍出现"同席同材料重跑会改判"。
   改进已固化：**有界重试**（集中修一轮后同文本重跑，仍非全票就停下交人工裁决），
   以及 `scripts/check_delphi_local_models.py` 的**逐席精确相等**判据 + native 残留判红。

4. **活动状态目录里混着三个 sprint 的产物**（见 emergent-issues A-7）。
   `phase-6-summary.md`/`retro.md` 属上一个 sprint、`emergent-issues.md` 属更早一个，
   而顶层 `specification.yaml` 属本 sprint。**差点把别人的收尾当成本 sprint 的记录沿用。**
   改进：写任何 phase 记录前先读首行的 sprint id；归档时把陈旧原件单独登记。

5. **`--rework-check` 只统计已关闭的 sprint**，而 UAT 未做就不能标 completed ⇒
   返工指标在 CLOSE 期间拿不到 CLI 读数。本次改用 git 判据自算并如实标注来源（见下）。
   改进：不要为了拿指标而提前关闭 sprint。

## 返工指标（#369）

**CLI 读数**：`npx --no-install xp-gate sprint-status --rework-check` → rc=0，
输出 `No closed sprints within 7 days`（本 sprint 未关闭，故 CLI 未写 `metrics.rework_rate`）。

**git 判据自算**（可重跑，不依赖本机恢复文件）：

```bash
git rev-parse df12e79                                  # base 全 SHA
git merge-base --is-ancestor df12e79 sprint/2026-11-03-01   # rc=0
git rev-list --count df12e79..sprint/2026-11-03-01     # → 4
git log --format='%s' df12e79..sprint/2026-11-03-01 | grep -cE '^fix(\(.+\))?:'   # → 1
```

| 指标 | 值 | 口径 |
|---|---|---|
| `merge_base_sha` | `df12e79c1366d7f79c1bb1c253c9644068b824ba` | sprint 分支分叉点 |
| `total_sprint_commits` | **4** | base → sprint 分支 tip `233cb62` |
| fix 提交数 | **1**（`afb808d fix(githooks)`） | conventional commits `^fix:` |
| 自算返工率 | **25%**（1/4，≤30% 无告警） | ⚠️ 见下 |

⚠️ **这个 25% 不是功能返工**：唯一的 fix 提交修的是**门禁工具**（vendored `sprint-gate.sh`
不认 `--pre-commit`，DR-019），不是 publish 功能本身的回退。publish 功能面
**零功能返工提交**（`fe49a29` 一笔交付，其后三笔均为记录/合并）。
分支 tip 之后 master 上另有 `98380d5`/`977b52e`/`e9b24c2` 三笔收尾记录 + `a6afb5d` 合并
+ 远端 `c469732`/`d19572c` 两笔，不计入 sprint 分支口径。

## 数据

- **提交链**：`afb808d` → `8dc4577` → `fe49a29` → `233cb62` → `98380d5` → `a6afb5d`(merge)
  → `977b52e` → `e9b24c2`；`origin/master...master` = **`0 0`**（实测）。
- **合并树全量**：`3354 passed / 21 skipped / 16 warnings in 230.17s`，exit 0，
  `TOTAL 10820 stmts / 638 miss` ⇒ **92.72%**（阈值 82 取自 pyproject），7 snapshots passed。
- **对齐**：`alignment_status=PASS`、`score=100.0`、9 REQ / 13 个 `tests/publish` 测试文件、
  `misaligned=[]`、`anti_pattern_detected=False`、`spec_hash=11dfcafae5e2…`（与现算一致）。
- **门禁**：Gate 8 PASS（暂存面 305 KB，no leaks）；Gate 11 PASS（带可见旧 verdict，A-5）；
  Gate MS PASS（授权豁免键）；Gate MW **skipped**；Gate MP **SKIP**；Gate ML SKIP（A-3）。
- **sprint-audit**：`PASS_WITH_WARNINGS`，**0 warning / 0 error**，Phase Coverage 5/6。
- **决策**：DR-012 ~ DR-023（本 sprint 新增 DR-018~023）。
- **真实云端写入**：**0 次**。`DEVCLOUD_WRITEBACK_ALLOW` unset（实测）。