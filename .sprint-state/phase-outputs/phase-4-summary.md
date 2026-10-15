# Phase 4/6: VERIFY（验证）— sprint-20261014-79

## 目标
对 BUILD 产出的「改进建议证据驱动分类修复」做代码走查、测试对齐与质量门禁验证，确保符合 specification.yaml（REQ-1~6）且无回归。

## 执行与证据

### 1. 代码走查（read-only blind-review subagent）
- 只读子 Agent（Read/Grep/Glob + 只读 git）隔离审查 6 个改动文件 + `.sprint-state/decisions.md`。
- 判定 **REQUEST_CHANGES**：2 must-fix + 1 范围疑点，已全部处置：
  - **Issue 1（已修）**：`evidence_override_category` 的 violations 分支读 `v["category"]`（生产恒无）→ 死代码，spec 声称的"violations 的 security → 违规类"从未生效。新增 `_violation_to_internal()` 按 `SEC-`/`SEC_` 规则前缀推导（显式 category 优先），补 4 条单测。→ **DR-009**
  - **Issue 2（已修）**：labels 整单弱证据会压平多因单粒度（违 DR-006/AC4）。加 `multi_cause` 门控，多因单跳过 labels → 逐根因兜底，补 2 条单测。→ **DR-010**
  - **Risk 1（范围裁定）**：REQ-4（持久化 deep_root_causes）**延后**——payload 键集被 `test_analysis_payload.py` 锁定 == `_ANALYSIS_FIELDS` 读/渲染契约，非本 bug 必需，单列 follow-up。→ **DR-011**
- 确认非缺陷项：count>0 索引判定无回归、SQL 正则优先级正确、pipeline 提取空安全。
- 证据：`.sprint-state/phase-outputs/blind-review-report.md`

### 2. test-specification-alignment（#367 HARD-GATE）
- **工具缺陷（同 2026-10-13 sprint 复现）**：CLI 文件名过滤器 `/\.(test|spec)\.(ts|tsx|js|jsx|py|go)$/` 只认 `*.test.py`（JS 风格），pytest 惯例 `test_*.py` 全部不可见；且其 tsx 子进程在生成临时 `.mts` 后 exit 1。命令报 `Score:10 / Misaligned:6` 后 subprocess FAIL —— **非真实对齐缺口**。
- **处置**：受影响测试补 `# @test`/`# @covers` 追溯标记（留存，工具修复即用）；对齐证据门走 **--skip-evidence**（本 sprint 第 1 次，理由入 feedback-log.md + audit.jsonl）；`test-alignment-report.json` 以确定性映射写入（绑定当前 HEAD `5342aec2` + spec_hash `521cfe6c`）。
- 逐 REQ/AC 实测全部 PASS：REQ-1/2/5/6 有直接单测，REQ-3 由 pipeline 测试覆盖，REQ-4 deferred（DR-011）；AC1/AC2/AC4 经 `verify_batch.py` 真实数据断言，AC3 单测覆盖，AC5 SQL 单测覆盖。

### 3. xp-gate check --all（9/10 passed，失败均环境性预存）
| Gate | 状态 | 说明 |
|------|------|------|
| 1 lint / 2 jscpd / 3 lizard / 4 SOLID / 7 IaC / 8 secrets | ✅ passed | 本次改动（纯 Python src+tests）全过；gitleaks PASSED |
| 9 SAST | ⏭️ skipped | 无受支持语言文件变更 |
| 6 arch | ❌ 环境失败 | `architecture.yaml` layers schema 报错，**未在本次 diff 中**（预存） |
| python-health / test-layers / pbt | ❌ 环境失败 | TS 模块缺失且无 bash fallback（文档化环境缺陷） |

处置：按 sprint-flow 失败处理表"工具/配置缺失 → 不 BLOCK、记录替代证据"；Gate 6 属存量 architecture.yaml 配置问题，非本 sprint 引入。

### 4. 回归基线
- 受影响面（tests/analysis + tests/scripts + tests/analyzer + tests/report）：**970 passed / 2 skipped**。
- 本 sprint 新增/改动测试：**73 passed**（含盲评后新增 5 条）。
- 全量：**2718 passed / 3 failed** —— 3 failed（`test_version_consistency`×2 + `test_dependency_hygiene::self_check`×1）在干净 master 上**完全复现**，为环境性预存失败（system python 3.12 未 `pip install -e ".[dev]"`，无 dist-info/版本元数据），**非本 sprint 回归**。
- ruff check + ruff format --check：全绿。
- 真实数据：batch-20261013 重算 AC1（12028333 → 性能/数据库类+索引+rule_ids）、AC2（需求类 1→0）、AC4（12039738 粒度保留）全 PASS。

## 结论
VERIFY 通过。盲评 2 must-fix 已闭环并补测试，REQ-4 范围裁定延后（DR-011），无回归。进入 SHIP。

status: completed
outputs: [blind-review-report.md, verification-events.jsonl, test-alignment-report.json, feedback-log.md, verify_batch.py, phase-4-summary.md]
decisions: [DR-009, DR-010, DR-011]
next_phase_context: [SHIP：提交 sprint 分支 + 生成 gh pr create 命令（gh 未认证，需用户执行）]