# Phase 2/6 DESIGN — Summary

**Sprint**: `sprint-20261003-43`
**Date**: 2026-10-03

## 状态

status: completed

## 设计产出：22 条 A 类 issue → 6 个不相交写面工作流

| 任务 | 工作流 | issues | 负责 |
|---|---|---|---|
| task-1 | G1 API 证据链真实性 | 50, 52, 29 | `api-evidence` |
| task-2 | G2 产物诚实度 | 32, 49, 31 | `artifact-honesty` |
| task-3 | G3 配置面/规则装载面 | 27, 28, 35, 36 | `config-rules` |
| task-4 | G4 零读者资产清面 | 33, 34, 39, 43 | `dead-asset-sweep` |
| task-5 | G5 门禁/依赖/类型面 | 40, 42, 44, 46, 47 | `gates-deps` |
| task-6 | G6 测试面/算法面 | 30, 37, 38 | `test-algo`（依赖 task-2/task-4）|

依赖：**task-6 blocked_by task-2, task-4**（G2 改 `PipelineResult`；G4 改 `src/feedback/trigger.py`
与同目录的 `recurrence_detector.py`）。task-1/3/4/5 无依赖，并行开工。

## 设计阶段的事实核实（开工前逐条验证，非采信 issue 自述）

| issue | issue 自述 | 实测核实 |
|---|---|---|
| #50 | `client.py:526` `data.get("data", {})` 在 `{"data": null}` 时返回 None | ✅ 核实，行号与行为一致 |
| #52 | `client.py:295` 取分支聚合 diff；`operType=modify` + `latestContent=""` 无校验 | ✅ 核实（`:295/:321-344`）|
| #29 | LLM 门槛与违规初筛共用"有无新增行" | ✅ 核实（`code_analysis.py:90/:185`）|
| #33/#39/#43 | 三者生产零引用 | ✅ grep 核实，均只有定义 + re-export，`src/` 零调用点 |
| #28 | `create_llm_provider` 无视 provider | ✅ 核实（`llm_provider.py:171`）|

结论：issue 描述**未腐烂**，可直接作为施工依据；但 #37 原文有一处过期事实
（"`git ls-files data/standards` 只跟踪 1 个文件"），已在 task-6 描述中标注要求先实跑确认。

## 关键设计约束（写进各任务描述）

1. **写面不相交**：六个组的文件域互斥；交界处（`handlers/code_analysis.py` 的降级登记 vs 门槛、
   `pyproject.toml` 的 exclude 段 vs mypy 段）显式标注归属。
2. **统一判据族**：G3"能配就必须被读，否则删"；G4"零读者资产要么接线要么删"——
   两组都是本仓反复出现的"看起来生效、实际不生效"形态。
3. **门禁双向验证**：G5 必须证明"该红的能红"，只验绿等于没验。
4. **掩蔽不变式**：#31 不得静默反转被测试保护的"日志不含消息体"契约。
5. **验证口径**（用户决策）：每条 issue 全量回归 2299 + 覆盖率 ≥82%。
6. **独立验证**：`verifier` 对五组做对抗性复核，重点查假绿/假门禁/静默放宽/AC 部分达成当全达成。

## 决策

| 决策 | 内容 |
|---|---|
| DR-004 | 不采用 sprint-flow 默认的 worktree 隔离：本批是仓库级债（跨 6 个系统面），且用户要求在 master 上处理项目 issue；改用**任务级写面隔离**控制并发冲突 |
| DR-005 | teammate 一律**不 commit**，由 Lead 统一暂存/提交/推送，避免并发 `git add` 互相污染 |
| DR-006 | 独立验证者只读不写代码，结论写入 `output/verification-report.md` |

## next_phase_context

- 6 个任务已建，5 个已认领开工，task-6 待 task-2/task-4 完成后唤醒；
- 每组完成后须向 lead 报：AC 逐条判据 + 锁面测试名 + 全量回归数字；
- verifier 已启动，先建立判据基线，收到 Lead 通知后逐组复核；
- 任一组的全量回归失败（<2299 passed 或覆盖率 <82%）即回 BUILD 修复（最多 3 轮）。
