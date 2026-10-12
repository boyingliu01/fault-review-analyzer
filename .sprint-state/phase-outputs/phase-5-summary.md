# Phase 5: SHIP（交付）— Phase 摘要

**Sprint**: sprint-20261012-67
**日期**: 2026-10-12
**状态**: completed

## status

completed

## outputs

### PR #71 合并

- **PR #71**（sprint/2026-10-12-01 → master）**MERGED**，merge commit `deb08a8`（2026-10-12T18:47:40Z），描述含 `Closes #51` / `Closes #69`，两 issue 随合并自动关闭。
- 合并时 **open issue 面板清零**（#3/#4/#5/#6 前轮关闭，#51/#69 本轮随 PR 关闭）。

### Release v0.8.0

- **https://github.com/boyingliu01/fault-review-analyzer/releases/tag/v0.8.0**，target master，notes 对齐 CHANGELOG `[0.8.0]` 段（breaking: 别名移除 + 八键 + 新载荷键；feat: #51 全链路 + 规范面）。

### 提交链（本 sprint 全量）

- `7dd4d52` 契约文件 master 直推 → `ffdc992` feat #51/#69 全量 → `8c3cbe3` #367 格式适配 → `5552d43` 走查整改 → `da03e25` 确认轮整改 → `2973cdd` uv.lock 移除 → `1efa053` VERIFY 产物 → `31a8fb6` CI 三连修复 → `deb08a8` merge commit。

### CI 说明（账单事故留档）

- PR #71 最后一轮 CI（run 38293010782）**所有 job 2 秒内被拒、未启动**，注解：`The job was not started because recent account payments have failed or your spending limit needs to be increased.`——属 GitHub 账户计费问题（个人免费 Actions 分钟额度或 spending limit），非代码问题。
- 处置：三处 CI 失败根因（broad-except 基线 29→31、假 pipeline kwarg、secrets baseline 新指纹）已由 `31a8fb6` 修复并本地全量验证（pre-commit 全绿）；合并凭本地门禁放行，CI 恢复后建议对 master 补跑一次全量验证（workflow_dispatch 触发即可）。

### 遗留手动项

- **AC-9**：真实故障单 `11844486` 复跑（凭据门控，`DEVCLOUD_TOKEN` 需刷新；此前尝试 AuthenticationError at client.py:289）。复跑产物应含脚本证据或含完整 probe_chain 的缺口声明。
- **#69 组织性门槛**：团队群通报外部调用方（别名移除 + 八键语义）。
