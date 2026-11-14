# SHIP→CLOSE GATE 实测记录 — sprint-20261103-16

**首次执行**: 2026-11-13（Phase 5 已 completed，尝试进入 Phase 6 前的强制门禁）
**判据来源**: `sprint-flow/references/phase-5-ship.md` §SHIP COMPLETION GATE（5 项）
**当前结论**: **仍 BLOCKED** —— 第 5 项已由用户裁定的 merge 处置完毕；第 1 项 FAIL、第 4 项 WARNING 未处置。
未进入 Phase 6，未做任何 CLOSE 步骤，**未 push**。

## 逐项实测

| # | 检查 | 命令 | 实测 | 判定 |
|---|------|------|------|------|
| 1 | PR 已合并 | `gh pr list --head sprint/2026-11-03-01 --state merged --json number` | `[]`；`--state all` 也是 `[]` | **FAIL（未处置）** |
| 2 | 当前在主干 | `git branch --show-current` | `master` | PASS |
| 3 | 工作树干净 | `git status --porcelain -uno` / 全量 | 已跟踪面 **0**；未跟踪 546+（DR-018 明示不入库的分片材料） | PASS（已跟踪面）／字面 FAIL（含未跟踪） |
| 4 | release 存在 | `gh release list --limit 5` | 最新 `v0.8.0`（2026-10-12）；`pyproject` 已是 **0.11.2**，无对应 release | **WARNING（未处置）** |
| 5 | 主干最新 | `git fetch origin master` + `rev-list --left-right --count` | 首测 **2 behind / 10 ahead**；merge 后 **0 behind / 11 ahead** | 首测 FAIL → **已处置 PASS** |

第 1 项 FAIL 是 DR-018 的直接后果：用户选了「提交 + 本地合并到 master」，**从未创建 PR**，
所以"PR merged"这条判据在本 sprint 结构上不可能为真。它不是漏做了一步，而是分支完成决策
与该门禁的假设不同源，需人工裁定（同 DR-012/DR-013/DR-017 的处置形态）。

## 第 5 项的由来与处置（DR-018 前提变化）

DR-018 作出时 `origin/master` = `7116bcc`，本地 master 是它的**直系后代**，`git push origin master`
是 fast-forward。**2026-11-13 fetch 实测已不是**：

```
7116bcc..d19572c  master -> origin/master
```

远端多出 2 个提交（作者 刘伯英，2026-11-04，来自另一台机器）：

| commit | 标题 | 实质改动 |
|--------|------|----------|
| `c469732` | test+build: 修 CI 九连红（2026-11-04 走查，全部有据） | `pyproject` dev extra 加 `lizard==1.21.3`；`tests/test_xp_gate_hook_contracts.py` 给 `TestHooksAreRunnable` 补 `@requires_hooks`；`tests/test_broad_except_hygiene.py` 仅注释（基线仍 28） |
| `d19572c` | fix(ci): blind-except 基线复核回 28；setup-env 加 PIP_RESUME_RETRIES | `.github/actions/setup-env/action.yml` 加 `PIP_RESUME_RETRIES: "10"` |

直接 push 会被拒（non-fast-forward）。**用户裁定：「远端代码 pull 到本地之后和本地新开发的代码合并」**
⇒ 取 merge，不取 rebase（rebase 会改写本 sprint 全部 SHA，使已归档台账引用的
`afb808d/8dc4577/fe49a29/233cb62/98380d5` 全部失效）。

### 只读探针（合并前，未动 ref/工作树）

```
git merge-tree --write-tree --name-only master origin/master
→ rc=0，无冲突清单，结果树 2314184aea6e60d9c577fd34517a983a62cce2bd
```

唯一双侧都改到的文件是 `pyproject.toml`，改动区域不重叠。

### 实际合并（已执行）

```
git merge origin/master -m "Merge origin/master：整合另一机 CI 修复与本 sprint publish 实现"
→ MERGE_RC=0，Auto-merging pyproject.toml，Merge made by the 'ort' strategy
→ 4 files changed, 18 insertions(+)
```

- 合并提交 **`a6afb5d`**，双亲 `98380d5`（本地）+ `d19572c`（远端）。
- `git rev-list --left-right --count origin/master...master` → **`0  11`**（不再落后）。
- 已跟踪面 `git status --porcelain -uno` → **0**。
- 合并后声明核对：`version = "0.11.2"`、`lizard==1.21.3`、`fail_under = 82` 并存，
  `src/publish/` 8 个模块齐全。
- URL 来源核对：`git remote get-url origin` 与 `--push` 两侧均为
  `https://github.com/boyingliu01/fault-review-analyzer.git`，与任务目标同源，无代理替换。

## 合并后必须重跑证据（现有绿灯不覆盖合并树）

本 sprint 的 `3354 passed / 21 skipped @ 92.74%` 是在**不含这 2 个远端提交**的树上测的，
故在 `a6afb5d` 上重跑全量。**已跑完（2026-11-13，exit 0）**：

```
.venv/Scripts/python.exe -m pytest -q --cov --cov-report=term-missing --basetemp=<仓内>
→ 3354 passed, 21 skipped, 16 warnings in 230.17s (0:03:50)
→ TOTAL 10820 stmts / 638 miss / 2782 branch / 276 partial = 93%
→ Required test coverage of 82.0% reached. Total coverage: 92.72%
→ 7 snapshots passed
```

用例数与合并前完全一致（3354/21），符合预期：远端两个提交对 `src/` **零改动**，
只动了依赖声明、CI action、两处测试文件（其中 `test_broad_except_hygiene.py` 仅注释，
`test_xp_gate_hook_contracts.py` 加 `@requires_hooks`——本机钩子存在，故仍执行而非跳过）。
覆盖率读数 92.72%（合并前那次记的是 92.74%），阈值 82 达标。
原始日志：仓内 `.verify-merged.log`（未跟踪）。

合并引入一处真实的依赖声明变更，且本机现状与它不一致：

```
command -v lizard  → C:\Users\admin\AppData\Local\Programs\Python\Python312\Scripts\lizard
lizard --version   → 1.25.1                      # 远端钉的是 1.21.3
.venv 内           → PackageNotFoundError: lizard  # venv 里根本没装
合并前 master 上跑 tests/scripts/test_ccn_debt_report.py → 27 passed
```

即：本机靠 **PATH 上的系统 Python 1.25.1** 让那 27 条绿，而合并后仓库声明的是 **1.21.3**。
这与 AGENTS.md 记录的 `detect-secrets 1.5.47 vs 1.5.0`（issue #46）是**同族病灶**——
"本地全绿 ≠ 声明口径下全绿"。远端钉 1.21.3 的理由原文是「该版 `-C 5` 不产生 Warnings 区块，
解析逻辑按此写的」（`tests/scripts/test_ccn_debt_report.py:11` 的 docstring），
该前提**未在 1.25.1 上被验证过**。

**已核实不存在版本锁**：`grep` 全仓，`1.21.3` 只出现在上述 docstring，没有任何断言把
已安装版本与钉版比对（不同于 `TestSecretsPinMatchesBaseline` 那种双向锁）⇒ 本机 1.25.1
不会判红，这条漂移**门禁看不见**，只能靠披露。未擅自装包/降级改环境（属需另行裁定的动作）。

## 未做的事（纪律）

- **未 push**（任何分支）；未 rebase；未删分支；未建 PR；未建 release。
- 未进入 Phase 6，未写 `phase-6-summary.md`，未做 backup/archive/cleanup，未动 `sprint-state.json`。
- 未伪造 UAT，未以任何方式规避 Gate MW（`main_branch_push` 跳过仍是 DR-018 记录的人工裁定，
  且**走查末轮非全票的事实不因合并而消失**）。
- `git merge-tree` 只写对象库、不改 ref 与工作树；探针输出文件已删。

## 待用户裁定（剩余两项）

1. **push 授权**：`a6afb5d` 已含远端全部提交，push 现在是 fast-forward；但它仍会命中 Gate MW 的
   `main_branch_push` 跳过。这是 DR-018 已明示的规避点，需本次显式确认（共享状态、不可逆）。
2. **SHIP→CLOSE 门禁第 1/4 项**：无 PR、无 0.11.2 release。要么补做（建 PR／发 release），
   要么按 DR-012 形态记录一次人工覆盖放行，然后才进 Phase 6 的人工验收。

---

## 2026-11-13 后续：push 实跑被 Gate MS 拦下（DR-022）

按 DR-021 授权执行 `git push origin master`（调用内先重新核对
`git remote get-url --push origin` = `https://github.com/boyingliu01/fault-review-analyzer.git`，
不匹配即中止）⇒ **PUSH_RC=1，远端无变更**。拦路的不是 Gate MW：

```
❌ Gate MS: Branch mismatch.
   Sprint branch: sprint/2026-11-03-01
   Current branch: master
   Push must be from the sprint's isolation branch.
⚠️  Gate MS: Phase 4 对齐证据不可信（#57，暂不阻断）：
   spec_hash=8d54cf95f381 ≠ 现算=11dfcafae5e2
⚠️ Gate MP: check-hook-mirror.sh not found. SKIP — 本次 push 未经镜像漂移核对。
❌ BLOCKED - Gate MS: Sprint Flow Enforcement
```

**DR-018 的预期不完整**：Gate MS 在 pre-push 链里排在 Gate MW **之前**
（全局 `pre-push:453` 调 `sprint-gate.sh --pre-push`，MW 的 `main_branch_push` 跳过在 `:1304`），
所以"推 master 即命中 MW 跳过"这条路径**根本走不到 MW**。

### 合规豁免与事实判据

`githooks/sprint-gate.sh:214-217`：`SPRINT_MERGED=true` ⇒ `No active sprint; completed sprint is
already merged. PASS.` + `exit 0`。该值取自 `sprint-state.json` 的 `isolation.merged`（`:103-119`，
缺字段默认 false，非布尔值 fail-closed）。

- 事实判据：`git merge-base --is-ancestor sprint/2026-11-03-01 master` → **rc=0**（确已合并）。
- **无 CLI 可写该字段**：npm 包 `lib/` 全量检索只有 `isolation.branch`/`worktree_path` 的读取，
  `sprint-init.js:208` 只在建 sprint 时写 isolation；本仓 `tests/integration/test_sprint_gate.py`
  是在夹具里直接赋值。⇒ 只能手工写，与 sprint-flow"禁止手工写 sprint-state.json"冲突，
  故**先取得用户显式授权**（DR-022），未擅自动手。

### 用户裁定与已执行动作（DR-022）

1. **对齐证据立即重生成并复核**（不是改判据、不是跳过）：
   `python scripts/generate_alignment_report.py --spec .sprint-state/specification.yaml` → rc=0，
   `PASS / score=100.0 / 9 REQ / 13 测试文件 / misaligned=[] / anti_pattern=False / errors=[]`，
   `spec_hash=11dfcafae5e2…` 与现算一致，`head_commit=977b52e`，`timestamp=2026-11-13T01:41:21Z`。
   门禁侧复核 `python scripts/check_alignment_evidence.py` → `✅ 对齐证据新鲜且 alignment_status=PASS`，rc=0。
   **旧报告作废**：`spec_hash=8d54cf95…`/`head_commit=df12e79`/`2026-11-12T13:06:39Z` 那份
   描述的不是当前规范，此前 Phase 4/5 记录把它当本 sprint 证据是不成立的，已纠正。
2. **手工写入唯一字段** `isolation.merged = true`（其余状态仍由 CLI 管）；
   写后 `json.load` 通过、`isinstance(merged, bool)` 为真。
3. 随后提交记录并重跑 push（结果见下方"push 最终状态"）。

### 两处人工放行叠加（不因 push 成功而消失）

- Gate MS 豁免键手工写入（DR-022 授权）；
- Gate MW 的 `main_branch_push` 跳过（DR-018 选定、DR-021 授权）。
- **走查末轮非全票的事实依旧成立**，本次推送未经走查校验；Gate MP 亦 SKIP（无镜像核对）。