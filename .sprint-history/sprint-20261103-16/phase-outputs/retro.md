# Sprint Retro — sprint-20261014-79（改进建议证据驱动分类修复）

**日期**: 2026-10-14

## 做得好的

1. **盲评抓真 bug**：只读子 Agent 揪出 `evidence_override_category` 的 violations 分支是死代码（生产 violations 无 `category` 键，`v.get("category")` 恒 None）——spec REQ-1 声称的"violations 的 security → 违规类"从未生效。`_violation_to_internal()` 按规则 ID 前缀（`SEC-`/`DB-`）推导，让承诺可兑现，且补 4 条单测锁死。盲评还发现 labels 整单弱证据会压平多因单粒度（DR-010 门控修复）。**盲评环节价值实证：两层都要防，光靠作者自查会漏生产数据形状假设。**

2. **真实数据回归纪律**：12028333（issue 原单）→ 性能/数据库类 + 措施落 `mcc_offer_fulfill` 索引 + rule_ids 齐备（AC1）；12039738 多因粒度保留（AC4）；需求类计数 1→0（AC2）。全量 2718 passed，3 failed 在干净 master 上完全复现归因环境性预存（非本 sprint 回归）。

## 坑与改进

1. **生产数据形状假设没先验证**：`evidence_override_category` 初期设计读 `violations[].category`，却没先核实 code_analysis/report 实际写入的键。改进：写证据驱动逻辑前，先 grep 生产 Handler 的 dict 构造点，确认字段存在再写分支（盲评正是在此拦截）。
2. **#367 对齐工具缺陷复现（第二次）**：文件名过滤器 `/\.(test|spec)\.(ts|tsx|js|jsx|py|go)$/` 只认 `*.test.py`（JS 风格），pytest 惯例 `test_*.py` 全不可见 + tsx 子进程崩溃。本 sprint 又走一次 skip-evidence（第 2 次/sprint，仍在上限内）。改进建议：给 xp-gate 仓 #367 工具提 issue 支持 pytest 命名（已重复两次，值得根治）。
3. **gh TLS 瞬时超时**：首次 `gh pr create` 报 `TLS handshake timeout`，加 `GH_CONNECT_TIMEOUT=30` 重试即成功。大中华区 GitHub API 间歇性超时，重试是标准处置（符合 phase-5 NETWORK-RESILIENCE 指南）。
4. **全量 pytest 40 分钟成本高**：无 xdist（system python 无插件）单线程跑 40+ 分钟。改进：小改动先跑受影响文件（本 sprint 73/970 用例），全量仅收口时跑一次。

## 返工指标（#369）

- 盲评前 68 passed → 盲评修复后新增 5 条 + 门控 → 73 passed。**返工面 = 2 个 must-fix**（violations 死代码 + labels 多因压平），均为设计期假设未经验证，非实现粗心。
- **本次 sprint 无明显"返工"型返工**（无 CI 抓漏、无功能回退）；主要成本在盲评环节的二次修复（~10 分钟），为健康成本（设计缺陷在合并前拦截）。

## 数据

- 提交链：`998004e`（代码+测试+契约）→ `5ba70ef`（SHIP 产物）。
- PR #74（sprint/2026-10-14-01 → master），MERGEABLE，合并待用户确认。
- 测试：受影响面 970 passed / 2 skipped；本 sprint 新增/改动 73 passed；全量 2718 passed（3 环境性预存失败）。
- 门禁：xp-gate check --all 9/10 passed（Gate 6 arch config + 3 项 TS 工具为环境性预存）。
- DR-009/010/011 新增，DR-001~008 精化/沿用。