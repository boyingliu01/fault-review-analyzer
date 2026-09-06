# Phase 3/6 BUILD Summary

## Sprint: sprint-20260904-37（三场景复盘 API 适配）

## 完成内容（S1-S8 ralph-loop TDD: RED → GREEN）

| Slice | 内容 | 新增测试 |
|-------|------|---------|
| S1 | job_store：SQLite 存储 + 幂等部分唯一索引 + job_tasks 预插 | 26 |
| S2 | job_runner：worker-pool + cancel 三态（skipped/在途跑完/未开始跳过）+ 惰性 pipeline 实例 | 15 |
| S3 | reviews 路由族（create/upload/list/status/cancel/result/files）+ notifier + server 注册 | 24 |
| S4 | conclusions 表 + conclusion_mode（force/reuse）+ 质量闸（partial/degraded）+ 降级链路 | 17 |
| S5 | file_parsers（模板 A/B + 灵活列映射）+ upload 端点（413/422 防御） | 22 |
| S6 | Incident 注入两链路（pipeline.run_single incident_context + reasoning/root_cause prompt） | 24 |
| S7 | RateLimiter 加权（batch/llm 权重）+ 文件锁租约 WorkerLease | 19 |
| S8 | lifespan 恢复三态（M8.1-8.4）+ health 暴露（job_worker/lease）+ 终态导出三件套 | 22+1 |

场景覆盖：场景一（单故障单 create API + 异步/复用）、场景二（Excel 批量 upload + 模板 A）、
场景三（eDo Incident upload + 模板 B + incident_meta 透传注入分析）。

## blind-review 与修复循环

- 审查方式：read-only CodeReview subagent（explicit_target: worktree 分支 vs master）
- 发现：**1 Critical + 1 High + 7 Medium + 3 Low**
- 修复处置（12 项全部记录于 `.sprint-state/emergent-issues.md`）：
  - ✅ 已修 11 项：Critical #1 job_id 路径穿越（`_JOB_ID_RE` 强校验）、High #2 output_root 同源、
    M3 notifier aclose、M4 task 强引用、M6 getaddrinfo 线程池（**含修复中发现的两处漏 await 补齐**）、
    M7 runner=None cancel 落 cancelled、M8② 损坏 xlsx → 422、M9 终态导出 to_thread、
    L10 isascii+isdigit、L11 main env 接线（API_CALLBACK_WHITELIST / API_JOB_OUTPUT_ROOT）、
    L12 markdown 转义
  - ⏸ 延后 1 项（E-1 give_up 无写入点，需状态机设计评审）+ 新增 3 项讨论（E-2 恢复串行 /
    E-3 upload 预检 / E-4 DNS TOCTOU），共 4 项 emergent

## 验证（fix-verify 终态）

- 全量回归：**1874 passed, 9 skipped**（S8 基线 1871 + 修复补测 3，精确吻合）
- ruff check src/ tests/：All checks passed（+ format 全绿）
- mypy src/：Success: no issues found in 127 source files
- 修复补测：test_malformed_job_id_rejected / test_cancel_without_worker_finalizes_cancelled /
  test_custom_output_root_served_via_files_endpoint + _RecordingNotifier.aclose 对齐

## 决策

- DR-008: Medium 中 M5（give_up 写入点）延后——需要回调状态机所有权设计，当前行为安全（只多试不漏发）
- 修复循环 1 轮完成（max 3），无 BLOCK

## next_phase_context

- VERIFY：code-walkthrough（delphi-review --mode code-walkthrough）+ test-specification-alignment（#367）
- 真实数据 fixture：data/ 下 eDo 样例列结构（用户提供的样例文件路径已在 Phase 2 确认）
- 交付物基线：specification.yaml（REQ-1~REQ-7 ↔ S1-S8）
