# Sprint Decisions (sprint-20261009-01)

## Decision DR-001
- **Phase**: 1/6 PREP（AC1 前置裁定点，issue 正文明确"需先裁定，别两边各做一半"）
- **Question**: analyze 的分析产物落到哪张表？（方案 A：CacheManager 新增 analysis 独立表；方案 B：CLI 与 API 共用 conclusions 表）
- **Options**: A) CacheManager 新增 `analysis` 表（save_analysis/load_analysis）；B) CLI 改写/读 API 侧 conclusions 表
- **Choice**: **方案 A**
- **Rationale**: ①report.py 读取面 `_ANALYSIS_FIELDS` 本就按分析产物键设计，A 与现有读取契约天然对齐，改动面最小；②CLI 保持自包含（CacheManager 是 CLI 自己的存储层），不产生 CLI→API job_store 的耦合；③API 侧 conclusions 零改动，回归风险最小；④B 需要给一次性 CLI 定义 options_digest 语义（牵强）且读取面整体切换。B 的"单事实源统一"留作 API 成为主入口时的后续重构。
- **Timestamp**: 2026-10-09T12:30+08:00（用户裁定）

## Decision DR-002
- **Phase**: 2/6 DESIGN
- **Question**: 写侧接线的落点：CLI 层（analyze.py 各命令写）还是 pipeline 层（run_single/run_batch 收尾写）？
- **Options**: CLI 层 / pipeline 层
- **Choice**: **pipeline 层**（`AnalysisPipeline._persist_analysis(result)`）
- **Rationale**: result→分析产物 的映射只住一处；CLI single/batch 及未来调用方免费共享；pipeline 已有 `_get_cache_manager()` 惰性实例。`--no-cache` 时跳过写（尊重"完全不碰缓存"语义，报告链路文档注明）。
- **Timestamp**: 2026-10-09

## Decision DR-003
- **Phase**: 2/6 DESIGN（phase-transition 证据校验）
- **Question**: xp-gate 校验器 execSync('git rev-parse HEAD') 恒 null（本机 node→exe spawn 全被 EBUSY 拦截），证据无法程序化核验，如何流转？
- **Options**: --skip-evidence 审计旁路 / 手写 sprint-state.json（禁止）
- **Choice**: --skip-evidence（工具自带的受审计出口），旁路原因如实记录
- **Rationale**: spawn EBUSY 是本机环境级拦截（与 2026-10-08 固化的火绒/飞连过滤层问题同源，node 内 spawnSync cmd.exe EBUSY 实测复现）；证据文件本身真实且已人工核验（requirements-reviewed.json 绑 HEAD 6bac33d、requirements_hash 程序化计算、外部 Delphi 3/3 APPROVED）。旁路只绕过"校验器解析 HEAD"这一步，不伪造任何证据。
- **Timestamp**: 2026-10-09

## Decision DR-004
- **Phase**: 3/6 BUILD（门禁提交）
- **Question**: worktree 里跑门禁提交时，git 向 pre-commit hook 导出 GIT_DIR，xp-gate 钩子的 pytest 调用未包 run_without_git_context ⇒ 测试子进程的 git 调用被劫持到真实仓库（first/second/orphan 测试提交打进 sprint 分支、orphan 线顶掉 HEAD），13F+1E 假失败。在 worktree 修环境重跑，还是回主仓提交？
- **Options**: ①worktree 重试（先给钩子打补丁）②回主仓提交（今日 5 次全链验证可靠）③跳过门禁（禁止）
- **Choice**: ②回主仓提交；同时落地可携带的脚本级免疫（check_alignment_evidence/gen_secrets_baseline/测试 helper 剥离 GIT_*），上游钩子缺口另案
- **Rationale**: 主仓场景 git 不向 hook 导出 GIT_DIR（今日 8733646/1b4a7cd/91f37de/6bac33d 四次 40 分钟全链门禁零事故）；脚本级免疫让任何环境（含将来上游修好后）都 fail-closed；污染已用 reflog 溯源并 reset 6bac33d 完整恢复，工作区内容零丢失。
- **Timestamp**: 2026-10-09
