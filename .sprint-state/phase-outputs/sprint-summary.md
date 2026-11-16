# Sprint Summary — `fault-review publish`：结论回写研发云（仅云端为空时）

## Sprint 元信息

```yaml
Sprint ID: sprint-20261103-16
开始日期: 2026-11-03
收尾日期: 2026-11-14
日历跨度: 11 天（含跨机等待与评审轮次）
交付版本: v0.12.0（pyproject 0.11.2 → 0.12.0，新功能按 semver MINOR）
最终状态: user_decision_required（自动收尾已全部完成，只剩人工验收）
发版提交: 6b00e20；tag v0.12.0 = a4f2c49 → 指向它（本文之后另有 docs-only 回填提交，
  HEAD 不在此钉住；判据 git log --oneline -1 与 git rev-list --left-right --count origin/master...master）
```

## 阶段执行统计

⚠️ 下表"耗时"取自 `sprint-state.json` 的 `phase_history.duration_seconds`，
那是**CLI 转换时间戳之差**，不是实际投入工时（Phase 4 的 14s 只是转换间隔，
实际走查工作跨 11-04 → 11-12）。不要把它当效率指标。

| Phase | CLI 记录耗时 | 状态 | 用户裁定次数 | 备注 |
|---|---|---|---|---|
| 1/6 PREP | 11s | ✅ completed | 1 | 单工作树（未做 worktree 隔离）；complex 规模 |
| 2/6 DESIGN | 58983s (~16.4h) | ✅ completed | 3 | R1 2/3 → DR-012 覆盖；R2 round 11 三席 3/3；DR-013 审计化 skip-evidence |
| 3/6 BUILD | 2082s (~35min) | ✅ completed | 0 | S1–S8 切片，TDD，dry-run-only 交付面 |
| 4/6 VERIFY | 14s（转换间隔） | ✅ completed | 3 | 走查末轮**非全票** → DR-015 有界重试停止 / DR-016 不伪造 / DR-017 记录式放行 |
| 5/6 SHIP | 202s（转换间隔） | ✅ completed | 4 | DR-018 本地合并 / DR-019 Gate 11 最小修复 / DR-020 三条夹具缺陷 / DR-021 merge+push / DR-022 Gate MS 豁免 |
| 6/6 CLOSE | — | ⏸ in_progress | 1 | DR-023 收尾+发版授权；**UAT 必须人工，未执行** |

## Skills 调用统计（只列实际用到的）

| Skill | 次数 | 结果 | 备注 |
|---|---|---|---|
| sprint-flow | 1 | ⏸ 5/6 | 本文件即 Phase 6 产物 |
| delphi-review（R1 需求） | 多轮 | ⚠️ 2/3 APPROVED | 可行性席 REQUEST_CHANGES，0 critical / 6 major → DR-012 用户覆盖 |
| delphi-review（R2 设计） | 11 rounds | ✅ 3/3 APPROVED | consensus 1.0，0 critical |
| delphi-review（code-walkthrough） | 5 rounds × 5 分片 | ⚠️ **非全票** | 架构/可行性 REQUEST_CHANGES，技术 4/5 APPROVED；112 份裁决台账入库 |
| to-issues | 1 | ✅ | `slices-manifest.json`，S1–S8 |
| test-driven-development | S1–S8 | ✅ | `red-evidence.md` |
| test-specification-alignment | 1 | ✅ PASS | score 100.0，9 REQ / 13 测试文件，**未用** skip-evidence |
| brainstorming / grill | Phase 2 | ✅ | 设计文档 + Q1–Q8 绑定裁定 |
| browser / qa / benchmark / canary | 0 | N/A | **CLI/后端功能，无 UI 变更、无部署面** |

## Emergent 发现统计

| 类别 | 数量 | 处理状态 |
|---|---|---|
| **用户验收发现** | **0（尚未验收）** | 不是"没有问题"，是"还没看" |
| 工程侧 Critical | 0 | — |
| 工程侧 Major | 4 | A-1 真实写未验证 / A-2 走查非全票 / A-3 上游 shell 缺陷未开单 / A-11 全量回归一条负载诱发超时红 |
| 工程侧 Minor | 10 | A-4 lizard 漂移 / A-5 旧 verdict 背书 / A-6 Gate MP SKIP / A-7 状态目录混 sprint / A-8 交付账本 / A-9 映射表 / A-10 verify_batch 既有类型缺陷 / A-12 版本 bump 被 Gate 5 划出测试面 / A-13 验收指引未说明命令如何解析 + 本机缺 LLM 凭据 |

详见 `emergent-issues.md`。**Sprint 2 触发：none（待 UAT 结果再定）**。

## 交付物清单

| 交付物 | 路径 | 状态 |
|---|---|---|
| Specification | `.sprint-state/specification.yaml`（顶层，9 REQ） | ✅ |
| 设计文档 | `docs/plans/2026-11-03-publish-review-conclusion-design.md` | ✅ |
| 实现 | `src/publish/` 8 模块 + `src/cli/review_entry.py` 命令组 | ✅ 已合并推送 |
| 测试 | `tests/publish/` 13 文件 | ✅ |
| 对齐报告 | `.sprint-state/phase-outputs/test-alignment-report.json` | ✅ PASS score 100 |
| 走查台账 | `.sprint-state/phase-outputs/cw-*.json`（112 份） | ✅ 入库（末轮非全票，如实） |
| 逐条反驳 | `.sprint-state/phase-outputs/cw-final-adjudication.md` | ✅ |
| Feedback Log | `.sprint-state/feedback-log.md` | ✅ |
| Emergent Issues | `.sprint-state/emergent-issues.md` | ⚠️ B 类待用户填 |
| Retro | `.sprint-state/phase-outputs/retro.md` | ✅ |
| 归档 | `.sprint-history/sprint-20261103-16/`（151 份 + NOTES；排除映射表/可再生输入/`verify_batch.py`） | ✅ |
| 迁移交接 | `.sprint-state/phase-outputs/migration-handoff.md` | ✅ |
| Sprint Summary | 本文件 | ✅ |
| Release Notes | `.sprint-state/phase-outputs/release-notes-v0.12.0.md` | ✅ |
| GitHub Release | [`v0.12.0`](https://github.com/boyingliu01/fault-review-analyzer/releases/tag/v0.12.0) | ✅ 已创建，标记 **Latest**（2026-11-14T14:22:51Z） |

## 关键决策记录（本 sprint 新增 DR-018 ~ DR-023）

| 决策 | 选择 | 理由要点 |
|---|---|---|
| DR-018 分支完成 | 提交 + **本地合并到 master** | 用户明示看到 `main_branch_push` 跳过点后选定，推翻 DR-017 承诺，属人工裁定 |
| DR-019 Gate 11 拦死提交 | **最小兼容修复** | 整体采用上游那份实测否决（20 条契约测试 16 failed）；不手改全局钩子 |
| DR-020 门禁抓出三缺陷 | **修夹具/判据形态，不放宽断言** | 墙钟上限改标度比+CPU 双判；Gate 8 窄范围白名单+双向锁 |
| DR-021 远端已前进 | **merge 而非 rebase** | rebase 会改写全部 SHA，毁掉 112 份台账的跨机复核能力 |
| DR-022 Gate MS 硬阻断 | **授权写 `isolation.merged` 后 push** | 写入的是已用 git 判据验证的事实；同时重生成过期对齐证据并公开纠正前记录 |
| DR-023 收尾 + 发版 | **自动收尾全做完，UAT 延后到迁移后；发 v0.12.0** | 用户明确指示；门禁第 1 项按 DR-012 形态记录式放行 |

## 质量证据（命令 + 读数，不写"看起来绿"）

```
合并树全量：.venv/Scripts/python.exe -m pytest -q --cov --cov-report=term-missing
  → 3354 passed, 21 skipped, 16 warnings in 230.17s，exit 0
  → TOTAL 10820 stmts / 638 miss / 2782 branch / 276 partial
  → Required test coverage of 82.0% reached. Total coverage: 92.72%
  → 7 snapshots passed
对齐：python scripts/generate_alignment_report.py --spec .sprint-state/specification.yaml
  → PASS score=100.0，9 REQ / 13 测试文件，misaligned=[]，spec_hash=11dfcafae5e2…（与现算一致）
复核：python scripts/check_alignment_evidence.py → ✅ 对齐证据新鲜且 alignment_status=PASS，rc=0
审计：npx --no-install xp-gate sprint-audit → PASS_WITH_WARNINGS，0 warning / 0 error
远端：git rev-list --left-right --count origin/master...master → 0 0
发版前全量（版本 bump 后）：python -m pytest -q --cov=src --basetemp=<仓内>
  → 1 failed, 3356 passed, 18 skipped, 16 warnings in 401.78s，exit 1
  → Total coverage: 92.72%（≥82）；7 snapshots passed
  → 唯一红 = tests/test_gate_alignment_cli.py::…::test_output_required_but_missing_must_fail
     subprocess.TimeoutExpired（xp-gate check-alignment，300s，gw10）
  → 对照：同一条用例 -n0 隔离跑 13.59s → skipped；CLI 直呼 ×2 各 4s / rc=1 / 报告产出
  ⇒ 负载诱发的子进程预算超时，非功能缺陷（A-11）；未改断言/未删用例/未藏 PATH
版本：pip install -e . --no-deps → rc=0；dist 0.12.0 == src.__version__ 0.12.0
  → tests/test_version_consistency.py 6 passed（该文件不含 CHANGELOG 判据，已更正 phase-5 记录）
```

**门禁如实读数**：Gate 8 PASS（暂存面 305 KB，no leaks）｜Gate 11 PASS（带可见旧 verdict，#807 前半未修）
｜Gate MS PASS（授权豁免键）｜**Gate MW skipped**（`main_branch_push`）｜**Gate MP SKIP**（无 mirror 脚本）
｜Gate ML SKIP（并暴露上游 `pre-push:1005` 的 `local:` 缺陷）。
⚠️ `afb808d`/`8dc4577` 两笔跑的是**子集**覆盖率（24%，明写 global floor not checked），
交付面覆盖率证据是 `fe49a29` 全量 92.74% 与合并树 92.72%。

**收尾提交 `6b00e20` 的门禁读数**：Gate 0/1/7/**8**/11 PASS｜🔴 **Gate 5 SKIP**
（`only docs/config/VERSION — test run not needed` ⇒ **没跑测试**，`coverage: N/A%`，A-12）｜
Gate 12 WARN（脚本缺席）｜pre-push Gate MW 判 `Documentation-only push` ⇒ **未经走查**（A-2 不消失）。
发版执行：push `e9b24c2..6b00e20`（`0 0`）→ tag `v0.12.0`=`a4f2c49` → release 标记 **Latest**。

## 下一步行动

1. **人工验收**（唯一阻断项）：按 `migration-handoff.md` §2 执行，可在 WSL + dsh 里做。
2. 验收通过 ⇒ `phase-transition 6 completed --render` + `sprint-status --rework-check`，关闭 sprint。
3. 需授权才做的：真实 `--apply`、上游 A-3 开单、交付包重建。

---

**报告生成**: sprint-flow Phase 6（自动收尾部分）
**真实云端写入次数**: **0**