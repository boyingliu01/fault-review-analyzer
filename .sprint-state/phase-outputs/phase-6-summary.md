# Phase 6/6: CLOSE（收尾）— sprint-20261103-16

**Sprint**: sprint-20261103-16（`fault-review publish`：结论回写研发云，仅云端为空时）
**日期**: 2026-11-14
**状态**: `user_decision_required` — **自动可做的收尾已全部完成；只剩 USER ACCEPTANCE（人工，不可代做）**
**发版提交**: `6b00e20`；tag `v0.12.0` = `a4f2c49` → 指向它；GitHub release 已创建并标记 **Latest**
**HEAD / 远端同步**: 本文之后还有 docs-only 的记录回填提交，故**不在此钉住 HEAD**（AGENTS.md：
不写会随提交漂移的事实）。当场判据：`git log --oneline -1` 与
`git rev-list --left-right --count origin/master...master`（发版当时实测 `0 0`）。

## status

user_decision_required

> 为什么不写 `completed`：sprint-flow 明令 "Skip user acceptance, go straight to Ship" 是反模式，
> UAT **必须人工**、禁止自动化/跳过/伪造。本 sprint 的 dry-run 验收与真实 `--apply` 都还没由用户执行，
> 标 completed 等于谎称已验收（同 DR-013/DR-016/DR-017 拒绝过的造假）。
> Phase 6 因此保持 `in_progress`，交接见 `migration-handoff.md`。

## outputs

### 1. Sprint State 备份 / 归档（MANDATORY，已完成）

- `.sprint-state/` → **`.sprint-history/sprint-20261103-16/`**，共 **151** 份已跟踪记录
  （顶层 13 + `phase-outputs/` 138，含 112 份 `cw-*.json` 真实裁决台账）；加 `ARCHIVE-NOTES.md`
  后目录内 152 份。
- **刻意排除三类**（理由与先例见该目录 `ARCHIVE-NOTES.md`）：
  - `脱敏映射表/` 2 份（182 真实单号 + 30 INC + 29 品牌映射）。`.sprint-history/` **不在**
    `delivery_policy.EXCLUDE_DIRS` 内，复制进去等于把脱敏密钥放到一条会被 token 改写的路径上；
    先例 `sprint-20261014-79/` 同样不含它。
  - 未跟踪的可再生评审输入（`cw-*.md`/`.err`、`r1-*`/`r2-*` 逐轮材料），承 DR-018。
  - **`verify_batch.py`（顶层唯一 `.py`）**：归档副本会被本机全局钩子的"逐个变更 `.py` 跑 mypy"
    面（#58）扫到并判红——`cmp` 证明与原件 byte 一致，缺陷是原件既有的 `no-any-return`。
    不归档该脚本（原件仍跟踪、历史可查），**不放宽 mypy exclude**、**不在发版提交里改无关 helper**。
    登记为 A-10。
- 本仓 `.sprint-state/` **未被 gitignore**（`.gitignore` 无 sprint 条目，实测 154 份跟踪），
  且本 sprint 为**单工作树**、无 worktree 删除动作 ⇒ 归档是冗余保全，不是唯一副本。
- **归档时发现陈旧残留**：`phase-6-summary.md`/`retro.md` 属 sprint-20261014-79、
  `emergent-issues.md` 属 sprint-20260904-37。原件已保全进归档，随后由本 sprint 新记录覆盖。

### 2. #369 返工指标（已完成，口径如实标注）

- **CLI**：`npx --no-install xp-gate sprint-status --rework-check` → rc=0，
  `No closed sprints within 7 days`。**它只统计已关闭的 sprint**，UAT 未做不能标 completed，
  故 CLI 未写 `metrics.rework_rate`。**没有为了拿指标而提前关闭 sprint。**
- **git 判据自算**（命令与读数见 `retro.md` §返工指标）：
  `merge_base_sha=df12e79c1366d7f79c1bb1c253c9644068b824ba`、`total_sprint_commits=4`、
  fix 提交 1（`afb808d`，修的是**门禁工具**不是功能）⇒ 自算 25%，**功能面零返工提交**。

### 3. sprint-audit（已完成）

```
npx --no-install xp-gate sprint-audit   → rc=0
Phase Coverage: 5/6 (83%)   Phase 6 CLOSE — not recorded
Overall: 0 warning(s), 0 error(s)   Verdict: PASS_WITH_WARNINGS
```

### 4. 本 sprint 新写的记录

| 文件 | 内容 |
|---|---|
| `phase-outputs/retro.md` | 复盘：5 条做得好的 / 5 条坑与改进 / 返工指标 / 数据 |
| `emergent-issues.md` | A 类工程侧缺口 14 条（0 Critical / 4 Major / 10 Minor）+ B 类 UAT 空表 |
| `phase-outputs/migration-handoff.md` | **WSL + dsh 迁移交接 + 人工验收指引** |
| `phase-outputs/sprint-summary.md` | 按模板的 Sprint 总结 |
| `.sprint-history/learnings.md` | 跨 sprint 教训（新建） |
| `.sprint-history/sprint-20261103-16/ARCHIVE-NOTES.md` | 归档范围、排除理由、陈旧残留登记 |
| `decisions.md` DR-023 | 收尾 + 发版授权、UAT 延后、门禁第 1/4 项处置 |

### 5. CLEANUP（已完成，按单工作树口径收窄）

- **worktree 清理：不适用**。`git worktree list` 只有主仓一个工作树（本 sprint 未做 worktree 隔离），
  **不执行任何目录删除**。
- **本地分支**：`sprint/2026-11-03-01`（tip `233cb62`）已用 `git branch -d`（**安全变体**，
  未合并即拒绝）删除；删除前判据 `git merge-base --is-ancestor sprint/2026-11-03-01 origin/master` → rc=0。
  SHA 已记入台账，可恢复。
- **远程分支**：该分支**从未推送**（DR-018 选本地合并）⇒ 无远程分支可删，未执行 `git push --delete`。
- **遗留 OPEN PR**：无（从未建 PR）。
- **Sprint Lock**：`.sprint-state/sprint.lock` **不存在**（实测）⇒ 无需释放。
- **状态刷新**：经 CLI `phase-transition` 写 `outputs.pushed=true` / `master_head=e9b24c2` 等，
  **未手写 `sprint-state.json`**（唯一例外是 DR-022 授权的那一个 `isolation.merged` 布尔字段）。

### 6. SHIP→CLOSE GATE 逐项（收尾后实测）

| # | 检查 | 命令 | 读数 | 判定 |
|---|---|---|---|---|
| 1 | PR 已合并 | `gh pr list --head sprint/2026-11-03-01 --state merged` | 无 PR（DR-018 选本地合并，从未建） | **形式 ✗ / 实质 ✓**（见下） |
| 2 | 当前在 main | `git rev-parse --abbrev-ref HEAD` | `master` | ✓ |
| 3 | 工作树干净 | `git status --porcelain`（已跟踪面） | 收尾提交后为空 | ✓ |
| 4 | release 存在 | `gh release view v0.12.0` | **已创建**，标记 Latest（URL 见 §7） | ✓ |
| 5 | main 最新 | `git rev-list --left-right --count origin/master...master` | `0 0` | ✓ |

**第 1 项的处置（DR-023）**：该检查的**目的**是"工作已落 main，UAT 不会验错版本"。
实质条件已用 git 判据证明：`merge-base --is-ancestor fe49a29 origin/master` → rc=0、
`merge-base --is-ancestor sprint/2026-11-03-01 origin/master` → rc=0、`0 0`。
形式条件（存在一个 merged PR）**结构性不可能满足**——DR-018 用户选的就是"本地合并到 master"。
故按 DR-012 形态**记录式放行**，不补建一个空 PR 来凑门禁。
⚠️ 这不消除 A-2：走查末轮非全票、Gate MW 跳过、Gate MS 豁免键手工写入，三件事依旧成立。

**第 4 项**：原为 WARNING（最新 release 仅 `v0.8.0`，pyproject 已 `0.11.2`）。
用户 2026-11-14 明确指示"把当前任务收尾后发一个新版本"⇒ 本次 bump `0.12.0` 并发 GitHub release。

### 7. 发版 v0.12.0（用户明确授权，DR-023）

- **版本**：`pyproject.toml` `0.11.2` → **`0.12.0`**（publish 是新功能 ⇒ semver MINOR）。
  单一事实源仍是 pyproject（无 VERSION 文件 / package.json / sync-version 链）。
- **CHANGELOG**：`[Unreleased]` → `[0.12.0] - 2026-11-14`。全仓**没有任何工具或测试依赖
  `[Unreleased]` 这个标题**（判据：`grep -rn Unreleased` 只命中历史记录，`tests/` 内零命中）。
- **editable 元数据对齐**：`python -m pip install -e . --no-deps` → rc=0；
  `importlib.metadata.version('fault-review-analyzer')` = `0.12.0`、`src.__version__` = `0.12.0`。
  判据 `tests/test_version_consistency.py` **6 passed**。
  🔴 顺带**更正 phase-5-summary 的不实描述**：该文件 6 条测试**全部与 CHANGELOG 无关**，
  CHANGELOG 顶部一致性没有任何自动判据，是人工纪律。
- **发版前全量回归**：`3356 passed / 18 skipped / 1 failed @ 92.72%`（401.78s，阈值 82 取自 pyproject）。
  唯一红 = A-11 的负载诱发超时（三个对照读数见该条），**不是本次改动引入**。
- **通道**：GitHub release + tag（本仓只有 `ci.yml`，**无 release workflow**）。仓库实测 **PRIVATE**，
  `gh repo view` → `boyingliu01/fault-review-analyzer`，default branch `master`。
  🚫 **`internal-open-source` 交付分支未触碰**，`verify_delivery.py` 未跑（A-8）。
- **release notes**：`phase-outputs/release-notes-v0.12.0.md`（含"手动验收项尚未执行"与残余披露）。
- **tag / release（实测已创建）**:
  - 收尾提交 **`6b00e20`**（166 files changed, 9270 insertions, 187 deletions），
    `git push origin master` → `e9b24c2..6b00e20`，`origin/master...master` = **`0 0`**。
  - annotated tag **`v0.12.0`** = `a4f2c496a8b7d84ad18d02c099082a7751b7c632` → 指向 `6b00e20`；
    `git push origin v0.12.0` → `* [new tag]`；`git ls-remote --tags origin refs/tags/v0.12.0` 与本地一致。
  - **GitHub release**: <https://github.com/boyingliu01/fault-review-analyzer/releases/tag/v0.12.0>
    （`gh release list` 实测标记 **Latest**，publishedAt `2026-11-14T14:22:51Z` = 北京时间 22:22:51）。
  - push 前均在**同一次调用内**重新核对 `git remote get-url --push origin`
    = `https://github.com/boyingliu01/fault-review-analyzer.git`（不等即 abort，无代理替换）。
- **本次提交的门禁如实读数（不冒充全绿）**:
  - Gate 0 Version Consistency **PASS**（VERSION/CHANGELOG staged）；Gate 1 **PASS**（ruff + mypy）；
    Gate 7 IaC **PASS**；**Gate 8 PASS**（gitleaks `No secrets detected` + detect-secrets
    `no new secrets beyond baseline`）；Gate 11 **PASS**（仍带可见旧 verdict `2026-10-12T16:28:50Z`，A-5）。
  - 🔴 **Gate 5 SKIP**：`No code files changed (only docs/config/VERSION) — test run not needed.`
    ⇒ **门禁没有跑测试**，汇总表记 `coverage: N/A%`。版本 bump 被划出测试面，登记为 **A-12**；
    补偿动作是提交前手工跑的版本一致性 6 passed + 一次全量自跑（A-11 的读数）。
  - Gate 2/3/4/6/9/10/13 SKIP（无匹配面/工具缺席）；**Gate 12 WARN**（`gate-12-file-hygiene.sh` 不存在）。
  - pre-push：Gate MW 判 **`Documentation-only push (no source code files)` → `No code review required`**
    （`pyproject.toml` 被算作非源码）；tag push 判 `points at a commit already published — no new code content`。
    ⇒ **A-2 不因发版而消失**：走查末轮非全票，且本次合并/推送同样未经走查校验。

## decisions

- **DR-023**（新增）：收尾 + 发版授权、UAT 延后到迁移后、门禁第 1 项记录式放行、
  归档排除映射表、返工指标改用 git 判据。详见 `decisions.md`。
- 承 DR-018/021/022：本地合并 → merge 远端 → 授权写 `isolation.merged` → push master。
- **不做的事**：不伪造 UAT、不伪造 `.code-walkthrough-result.json`、不 `--no-verify`、
  不手改门禁脚本、不动 `internal-open-source` 交付分支、不在未授权下真实写回云端。

## 残余披露（不因收尾或发版而消失）

1. **USER ACCEPTANCE 未执行**（唯一阻断项）。真实云端写回路径从未在真单验证（A-1）。
2. **走查末轮非全票**，master 的合并与推送未经 Gate MW 走查校验（A-2）。
3. **上游 `pre-push:1005` 的 `local:` 缺陷未开单**（A-3，需授权）；Gate ML 的 mock 密度
   可能恒 0.0% 而看起来通过。
4. **Gate 11 旧 verdict 背书**（#807 前半）未修，仅可见（A-5）。
5. **Gate MP SKIP** ⇒ 推送未经镜像漂移核对（A-6）。
6. **`lizard` 钉版漂移** 1.21.3 vs 本机 1.25.1，门禁看不见（A-4）；迁移后 `pip install -e ".[dev]"` 自然对齐。
7. **交付包账本未重基线**（A-8）：本次发版是 GitHub release，**未动**交付分支。
8. **`afb808d`/`8dc4577` 两笔的全局覆盖率底线未核**（子集运行），由 `fe49a29` 全量 92.74%
   与合并树 `a6afb5d` 全量 92.72% 覆盖交付面。
9. **无 PR**（第 1 项形式不满足，DR-023 记录式放行）。
10. **`verify_batch.py:33` 既有 `no-any-return`**（A-10）：声明门禁面看不见它，归档副本会让它拦住提交；
    本次以"不归档该脚本"避开，**原件缺陷未修**。
11. **发版前全量回归有 1 条负载诱发的超时红**（A-11）：`test_gate_alignment_cli` 的 300s 子进程预算
    在 16 worker 并行下超时；同一条用例隔离跑 13.59s → skip，CLI 直呼 4s rc=1。
    **未改断言、未删用例、未把 xp-gate 从 PATH 藏起来**。
    ⚠️ 收尾提交的 **Gate 5 判 SKIP（无代码变更）⇒ 没有复跑**，该红的唯一全量证据仍是自跑那次。
12. **版本 bump 被 Gate 5 划出测试面**（A-12，新发现、未开单）：`only docs/config/VERSION` ⇒ 整关跳过，
    而 `test_version_consistency.py` 正是拿版本串当判据。本次以手工跑该文件（6 passed）补偿。
13. **本机 `.env` 缺 `LLM_API_KEY` / `EMBEDDING_API_KEY`**（A-13，用户提问当场暴露）：
    `fault-review-check` 实测 `ok token` + `skip llm-connect` + `skip embedding` ⇒ 验收第①步只会出
    **降级产物**，第②步落在"无可写入结论"护栏上（写请求前 exit 1）。**dry-run 预览正文这项
    在当前 Windows 环境下尚未可验**，须先补凭据；命令本身可用已实测（`--help` rc=0，
    `review` / `publish` 两个子命令齐全，`.venv/Scripts/fault-review.exe` 已装，无需装 skill）。

## next_phase_context

- **本 sprint 不再有自动可做的步骤**。下一步是人工验收，可在**迁移后的 WSL + dsh** 里做：
  命令、前置条件与判读要点见 `phase-outputs/migration-handoff.md` §2。
- 验收通过后：`npx --no-install xp-gate phase-transition 6 completed --render`，
  再跑 `sprint-status --rework-check` 拿 CLI 口径的 `rework_rate`，并把 B 类空表填实。
- 验收发现问题：填 `emergent-issues.md` B 类；有 Critical ⇒ 按 Sprint 2 回 Phase 2 DESIGN。
- 迁移后**先跑三条跨机判据**再动手：`git hook run pre-commit`、
  `python scripts/sync_xp_gate.py --check`、`python scripts/check_delphi_local_models.py`。