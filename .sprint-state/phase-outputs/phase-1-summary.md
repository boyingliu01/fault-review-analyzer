# Phase 1/6 PREP — Summary

**Sprint**: `sprint-20261003-43`
**Date**: 2026-10-03
**Task**: 处理项目所有 open issue（33 条）

## 状态

status: completed

## 输入核实

| 项 | 值 | 备注 |
|---|---|---|
| 分支 | `master` | 用户在保护分支上直接作业（本批为仓库级债，非特性开发） |
| HEAD | `5d6a919` | 与 origin 同步 0/0 |
| open issue 数 | **33** | `gh issue list --state open`（权威） |

**发现并更正的过期事实**：工作区 `output/open-issues.json` 为 2026-09-14 快照（21 条），
与 GitHub 权威面漂移严重（#24/#25 已关、新增 #27~#52 整段债账）。本批一律以 GitHub 为准，
快照重存 `output/live-issues.json`。

## `gh` 工具链诊断（用户提出）

结论：**`gh` 本身完好，无需清理任何配置**。

- 二进制正常（v2.94.0），`gh config list` 可读，历史 run-log 丰富（说明长期在用）；
- 根因是**凭据可见性**：`GH_TOKEN` 仅设在 **User 作用域**（40 字符），
  agent 的工具 shell 不继承 User 环境变量 → `gh auth status` 报"未登录"；
- 该 token 实测有效：`gh api user` → `boyingliu01`，scopes 含 `repo/workflow/project/read:org`；
- `~/.config/gh/hosts.yml` 不存在**不是问题**（env-var 认证是官方设计），
  `gh auth login` 拒绝存储正是因为它检测到 `GH_TOKEN` 已设置——这是防双凭据的保护，非故障；
- **不存在多余配置项**：Machine/process 作用域均未设，PowerShell profile 无 GitHub 相关行。

处置：agent 侧改为显式读取 `[Environment]::GetEnvironmentVariable('GH_TOKEN','User')`，
**未修改用户任何环境变量或凭据**。

## 基线实测（开工前）

| 门禁 | 结果 |
|---|---|
| pytest | **2299 passed, 93 deselected, 0 failed**（259.63s） |
| coverage | **88.99%**（阈值 82%，pyproject 唯一事实源）|
| ruff | All checks passed |
| mypy src/ | Success: no issues found in 136 files |
| mypy scripts/ | Success: no issues found in 42 files |

## 输出物

| 输出 | 路径 |
|---|---|
| 总规划 | `docs/plans/2026-10-03-open-issues-plan.md` |
| 权威 issue 快照 | `output/live-issues.json` |
| Sprint 状态 | `.sprint-state/sprint-state.json` |
| Phase Summary | `.sprint-state/phase-outputs/phase-1-summary.md` |

## 决策

| 决策 | 内容 | 依据 |
|---|---|---|
| DR-001 | 只做 A 类 22 条代码债；B/C/D 类 11 条出处置意见不改代码 | 用户 2026-10-03 选择 |
| DR-002 | 每条 issue 全量回归（2299）+ 独立验证者复核 | 用户 2026-10-03 选择 |
| DR-003 | #3~#6 保持 open，写明阻塞源与重启条件 | 用户 2026-10-03 选择；§0「人工验收不得因看起来测过了而关」|

## next_phase_context

- A 类 22 条按 6 个不相交写面分组（见规划 §3）；
- G2 与 G6 存在 `PipelineResult` 交集风险，G2 先行；
- 验证者需独立复核 #40/#46/#47/#50/#52（门禁与证据链类）；
- 全量回归单次约 4.3 分钟，作为每条 issue 的收口判据。
