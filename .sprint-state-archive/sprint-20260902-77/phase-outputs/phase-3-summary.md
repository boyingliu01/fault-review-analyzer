# Phase 3/6 BUILD Summary — 复盘结论 Delphi 复审引擎

## 执行模式

ralph-loop（默认），按 slices-manifest.json 顺序 TDD 逐 slice 推进：RED 真实失败 → GREEN 最小实现 → 质量门禁 → 全量回归 → 精确 add 提交。

## Slice 交付清单（5/5 闭环）

| Slice | 提交 | 内容 | 测试增量 |
|-------|------|------|---------|
| SLICE-1 | de296ae | DelphiReviewerBase 基类泛化，DelphiViolationReviewer 继承改造（行为零漂移） | +6（19 旧零漂移） |
| SLICE-2 | f624d2f | ConclusionReviewConfig + ConclusionReviewer（双模型交叉专家，INV-1/3/4） | +18 |
| SLICE-3 | 9aa37f0 | pipeline 接入 `_review_conclusions_with_delphi`（REQ-4/5/8）+ rerun_violations 行为修正 | +10 |
| SLICE-4 | 505a2e5 | 报告/Streamlit 渲染 conclusion_review + 聚合层防静默消失（pending_rebuild 保留） | +11 |
| SLICE-5 | 72d7703 | rerun_conclusions.py 批量重审（幂等续跑/字段保护/失败清单/备份）+ config.yaml 补 conclusion_review 段 + pyproject mypy explicit_package_bases 修 duplicate module | +9 |

## 关键不变量落地

- INV-1 专家级失败 → opinion_failure_verdict 域钩子（结论域 diverged，严禁静默撤真因）
- INV-2 候选级异常 → 保守保留
- INV-3 refuted 反证门槛（key_evidence 须在证据/diff 原文命中）
- INV-4 灰度（conclusion_review.enabled 默认 false；批量脚本编程传参启用不落 yaml）
- REQ-5 插入点固定 `_analyze_with_llm` 后、`_match_standards` 前（撤销不传导至规范匹配/改进建议）
- REQ-4 撤销策略（refuted/insufficient_evidence 移出主列表记 revoked 审计；全撤 pending_rebuild 待人工）
- 聚合层防静默消失（批次推断显式保留 pending_rebuild 空结论单）

## 验证证据

- 全量回归：**1599 passed, 9 skipped**（基线 1590 + SLICE-5 新增 9）
- mypy：`mypy src tests` 39 errors in 13 files（= 基线，xp-gate lint baseline 容忍）；`mypy .` hook 口径消除 duplicate module 崩溃（105 历史遗留与新增文件无关）
- ruff：触碰文件全部通过（UP035/collection.abc 已修，format 对齐）
- pre-commit 门禁：历次提交 9-10/11 PASS（Gate 4 SKIP 为已知清单项；72d7703 达 10/11，Overall 9.1/10）
- SLICE-5 过程修复：测试 async loader 契约对齐（TaskLoader = Awaitable）、urid 记账同步、APIClient 构造补 base_url（对齐 pipeline 写法）

## 决策记录

- DR：结论域批量重审走 `scripts/rerun_conclusions.py` 编程传参 `ConclusionReviewConfig(enabled=True)`，config.yaml 保持 `enabled: false`（INV-4 灰度不落盘）
- DR：pending_rebuild 仅标记待人工，不自动重算（用户裁决）
- DR：mypy 撞名以 `explicit_package_bases = true` 统一 namespace 推断解决，不引入 scripts/__init__.py（避免脚本目录包化副作用）

## 输出物

- 代码：src/analyzer/review/{base,conclusion_reviewer}.py、src/analyzer/pipeline.py、src/report/generator.py、src/ui/{review_data,streamlit_app}.py、scripts/{rerun_violations,rerun_conclusions}.py
- 配置：config/config.yaml（conclusion_review 段）、pyproject.toml（mypy explicit_package_bases）
- 测试：tests/analyzer/test_delphi_base.py、test_conclusion_reviewer.py、test_pipeline_conclusion_review.py、tests/test_report_generator.py、tests/ui/*、tests/scripts/test_rerun_conclusions.py

status: completed
outputs: [5 slice commits (de296ae/f624d2f/9aa37f0/505a2e5/72d7703), CHANGELOG 5 条目, 全量 1599 passed]
decisions: [INV-4 编程传参不落 yaml, pending_rebuild 仅标记, mypy explicit_package_bases]
next_phase_context: [Phase 4 VERIFY: code-walkthrough + test-specification-alignment (#367) + xp-gate check --all; feedback-log.md 必须产出; 181 单重审实战留待 Phase 6 UAT]
