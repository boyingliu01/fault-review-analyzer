# Emergent Issues — sprint-20260904-37（三场景复盘 API 适配）

来源：Phase 3 blind-review（read-only CodeReview subagent，explicit_target）+ 修复循环中发现的遗留边界。
本文件记录**修复循环中主动延后**的问题——它们需要设计决策或 schema 变更，不适合在本 sprint 内临时修补。

## E-1 callback_state=give_up 无写入点（blind-review M5）

- **现象**：`job_store` 定义了 `CALLBACK_GIVE_UP` 状态，`CallbackNotifier._notify_internal` 重试序列为
  `(*retry_delays, -1)`（最后一次无限等待语义上等同放弃），但重试耗尽后**没有任何代码把
  callback_state 置为 give_up**，任务停留在 `sending`/`failed` 口径，重发判定
  `callback_state not in (delivered, give_up)`（M8.4）永远不会因放弃而跳过。
- **影响**：回调不可达的 job 每次重启恢复都会重发一轮（幂等但浪费）；状态机口径不闭合。
- **建议方案**：notifier 重试耗尽后回调 `store.update_callback_state(job_id, CALLBACK_GIVE_UP)`；
  或 schema 增加重试计数列，由 supervisor 在超过阈值时落 give_up。
- **延后原因**：涉及回调状态机语义变更（谁拥有 give_up 写入权），需设计评审；当前行为安全（只会多试不会漏发）。
- **✅ 已修复（delphi R1-C1，2026-09-04）**：schema 新增 `callback_attempts` 列（含存量库 ALTER 迁移），
  `record_callback_failure(max_attempts=5)` 在重试耗尽时累计计数、达上限置 `give_up`；恢复路径跳过
  delivered/give_up；URL 校验失败分支同样计入 attempts（R2 minor）。固化测试 `TestGiveUp`。

## E-2 恢复扫描串行阻塞 lifespan 启动（blind-review 讨论项）

- **现象**：lifespan 内 `_recover_jobs` 串行处理全部 RUNNING/PENDING job。单任务复盘耗时 5-15 分钟/单
  （用户确认值），大批量 pending（上限 1000 单/批）恢复队列本身不阻塞（submit 后 worker 并发消费），
  但 RUNNING 断点续跑的 reset + submit 扫描与终态补导出在大体量下会拉长启动时间。
- **影响**：极端规模下（多 job × 大批量）服务启动窗口变长；health 在 lifespan 完成前不可用。
- **建议方案**：恢复改为后台 task（lifespan 先 yield、恢复任务异步跑），或对单 job 恢复加超时上限。
- **延后原因**：需权衡"恢复完成前受理新 job"的语义；当前规模（单批 ≤1000、启动阶段串行扫描本身轻量）
  实测无阻塞，先记录后按真实负载再优化。

## E-3 upload 缺 Content-Length 预检与 zip-bomb 防御（blind-review 讨论项）

- **现象**：upload 端点先 `await file.read()` 读满 body 再判断 `_MAX_UPLOAD_BYTES`（超限 413），
  攻击者可发送超大 body 消耗内存/带宽；xlsx 本质是 zip，`_load_sheet_matrices` 虽有行/列上限
  （5000×100），但恶意压缩包（zip bomb）可在解压阶段放大内存占用。
- **影响**：DoS 面（内存放大 + 带宽浪费），beta 部署在内网时可接受，公网部署前必须补。
- **建议方案**：① 读 body 前检查 `request.headers["content-length"]` 直接 413；② load_workbook 后
  校验 `worksheet.max_row/max_column` 超限即拒（已做），再加 `read_only=True` 流式读降低峰值内存。
- **延后原因**：内网部署场景优先级低；read_only 模式会改变解析行为需回归验证模板 A/B 匹配。
- **◐ 部分修复（delphi R1-C2，2026-09-04）**：① 已落地——Content-Length 预检 413 + 1MB 分块读
  累计超限中断 + 空文件 400（`TestUploadGuard` 固化）；zip-bomb 流式读（②）仍延后，公网部署前必须补。

## E-4 回调 URL 校验的 DNS rebinding TOCTOU（blind-review 讨论项）

- **现象**：`validate_callback_url` 在受理时做 DNS 解析校验（SSRF 防御），实际派发时
  httpx 再次解析——两次解析之间存在 TOCTOU 窗口，攻击者可在校验后切换 DNS 记录指向内网地址。
- **影响**：SSRF 防御可被 DNS rebinding 绕过；前提是攻击者能控制受理参数中的域名（内部用户风险）。
- **建议方案**：完整方案为"校验时解析 IP → 派发时强制 connect 到已校验 IP（httpx transport 层固定）"；
  轻量方案为受理时锁定 IP + 白名单域名单（`API_CALLBACK_WHITELIST`，main 已接线）双保险。
- **延后原因**：M6 修复已把校验移入线程池且受理/派发双点校验 + 白名单可配，完整 rebinding 方案
  需要传输层改造；beta 阶段以内网 + 白名单缓解。

## 修复循环已修清单（对照 blind-review 12 项）

| 级别 | 项 | 处置 |
|------|----|------|
| Critical | #1 files 端点 job_id 路径穿越 | ✅ `_JOB_ID_RE` 强校验 + 400（测试 `test_malformed_job_id_rejected`） |
| High | #2 下载端点 output_root 与导出不同源 | ✅ app.state.job_output_root 同源注入（测试 `test_custom_output_root_served_via_files_endpoint`） |
| Medium | M3 notifier httpx client 不关闭 | ✅ `aclose()` + lifespan 关闭接线 |
| Medium | M4 fire-and-forget task 弱引用被 GC | ✅ `_tasks` 强引用集合 + done_callback discard + drain |
| Medium | M5 give_up 无写入点 | ✅ delphi R1-C1 已修（`callback_attempts` + `record_callback_failure`，见 E-1） |
| Medium | M6 受理校验 getaddrinfo 阻塞事件循环 | ✅ `asyncio.to_thread`（含修复中发现的两处漏 await 补齐） |
| Medium | M7 runner=None cancel 不落终态 | ✅ skip 后直接置 cancelled（测试 `test_cancel_without_worker_finalizes_cancelled`） |
| Medium | M8② 损坏 xlsx 500 | ✅ BadZipFile/InvalidFileException/OSError → 422 |
| Medium | M9 终态导出阻塞事件循环 | ✅ `_finalize_job` 导出经 `asyncio.to_thread` |
| Low | L10 `isdigit()` Unicode 数字 | ✅ `isascii() and isdigit()` |
| Low | L11 main() env 未接线白名单/output_root | ✅ `API_CALLBACK_WHITELIST` / `API_JOB_OUTPUT_ROOT` |
| Low | L12 markdown 表格转义缺失 | ✅ `_escape_markdown_cell`（`\|` 与换行） |

## 修复后验证证据（fix-verify）

- 全量回归：**1874 passed, 9 skipped**（基线 1871 + 新增 3，精确吻合）
- ruff check src/ tests/：All checks passed；ruff format：已格式化 job_runner.py
- mypy src/：Success: no issues found in 127 source files
- 目标测试（job_runner + server_recovery + reviews）：73 passed

## E-5 delphi code-walkthrough R2/R3 接受延后的 minor（2026-09-04）

来源：delphi code-walkthrough Round 2（2 Major 已在 R2 修复循环闭合）与 Round 3（3×APPROVED，
consensus 1.0）中三位专家一致接受延后的 minor 项。完整记录见 `.code-walkthrough-result.json`
的 `deferred_minors`：

| # | 项 | 兜底/现状 | 建议时机 |
|---|----|-----------|----------|
| 1 | `record_callback_failure` 的 attempts 读取与状态写入间极窄并发窗口 | 最坏 give_up 被回写 failed，恢复重发自愈收敛 | beta 后按需合并单条 UPDATE |
| 2 | 恢复批量 dispatch 无并发上限 | 启动低频 + 共享 AsyncClient | 与 `job_max_concurrency` 对齐加 Semaphore |
| 3 | submit/cancel 窄窗口竞态 | A3 终态守卫兜底，无悬挂 | 观察真实负载再定 |
| 4 | claim 跳过仅 info 日志，可观测性弱 | 无数据风险 | beta 反馈驱动增强 |
| 5 | finalize 导出与 cancel fallback 毫秒级窗口 | M8 自愈兜底 | 观察真实负载再定 |
| 6 | 取消意图仅存内存，重启丢失 | fallback + CAS claim 收敛 | 需 schema 变更，单独决策 |
| 7 | upload 幂等与 design §2.2 措辞矛盾 | 实现更保守（幂等更安全） | 修订 design 文档措辞 |
| 8 | C2 分块读防护缺固化测试 | 预检 413/空文件 400 已覆盖 | 补测随下个测试批次 |
| 9 | 取消受理后导出失败再恢复可能落 completed_with_errors | 极边缘语义漂移，skipped 明细保留 | beta 后评估 |
| 10 | shutdown 取消 supervisor 后 `_supervisors` 残留 job_id | runner 已 closed，无泄漏路径 | 纯卫生项 |

## delphi code-walkthrough 后验证证据（R2 修复循环，2026-09-04）

- 全量回归：**1892 passed, 9 skipped**（R1 后 1887 + R2 新增 5：TestClaimTask×3 +
  test_export_failure_discards_supervisor + test_submit_all_skipped_finalizes_cancelled）
- ruff check：All checks passed；ruff format：287 files already formatted
- mypy src/：Success: no issues found in 127 source files
- delphi 终态：Round 3 三专家 3×APPROVED（confidence 9/9/9），consensus_ratio=1.0，
  记录于 `.code-walkthrough-result.json` + `.sprint-state/delphi-reviewed.json`

## E-6 xp-gate 全局 pre-commit Gate 1 未过滤 .py 文件（SHIP 阶段发现，2026-09-04）

- **现象**：commit 被 Gate 1 阻断（`RUFF ERRORS detected`）但手动 `ruff check .` 全过。
  根因：全局 hook（`~/.config/xp-gate/hooks/pre-commit` L1016，Python 分支）执行
  `ruff check "$CHANGED_FILES" --output-format json`，把**全部 staged 文件**（含
  `.env.example`）显式传给 ruff；ruff 对命令行显式传入的文件一律按 Python 解析
  （include 目录过滤不生效），`.env.example` 产生 23 个 `invalid-syntax` 误报 → exit 1 → BLOCKED。
  baseline 分支已有 `PY_FILES=$(... grep '\.py$')` 过滤，主调用遗漏——属 xp-gate 工具缺陷。
- **项目侧修复（已落地）**：`pyproject.toml` `[tool.ruff].exclude` 增加 `".env.example"`
  （`force-exclude = true` 已开启，exclude 命中的显式文件会被 ruff 跳过）。
  用 hook 精确命令复现验证：exit 0、输出 `[]`。
- **根治建议（xp-gate 工具侧，非本项目范围）**：Python 分支主调用先过滤
  `PY_FILES=$(echo "$CHANGED_FILES" | grep '\.py$')` 再传 ruff；其他语言适配器同理。
  未修复前，任何项目 stage 非 Python 文本文件（.md/.json/.txt 等）都会触发同类误报。
- **影响**：仅本机 hook 行为，不影响代码质量与 CI（CI 无此 hook）。
