# Emergent Issues — sprint-20260902-77

## E-1 delphi-review 子代理平台模型全面下线
- **现象**：Phase 4 VERIFY 三个 delphi 子代理（architecture/feasibility/technical）全部返回 `40506 model not found or has been deprecated`（GLM-5.2 / DeepSeek-V4-Pro / Qwen3.7-Max）
- **影响**：多专家匿名走查无法按原方式执行
- **处置**：降级 CodeReview 子代理全量走查 + 人工可行性补查；评审质量经 9 项发现（1 critical 修复）验证有效
- **后续**：delphi-review skill 底层模型配置需更新为平台现存模型（skill 维护方）

## E-2 git-filter-repo 副作用致主仓库 bare 化
- **现象**：master 合并报 "not in work tree"，`git config core.bare` 为 true
- **根因**：`.git/filter-repo` 目录证实曾运行 git-filter-repo，其运行副作用将仓库置 bare
- **处置**：`git config core.bare false` 恢复（DR-006），合并/推送/回归全部正常
- **后续**：主仓库今后如再跑 filter-repo 需复查 core.bare

## E-3 xp-gate check --all 独立运行环境不兼容
- **现象**：bash source 适配层在非 hook 上下文失败、jscpd npx 拉取失败，3/10 gates passed
- **根因**：CLI 独立模式与 PowerShell/bash 桥接环境差异（同一套 gate 在 pre-commit hook 实跑 9-10/11 PASS）
- **处置**：以 pre-commit hook 实跑结果为质量门禁权威来源
- **后续**：xp-gate CLI 维护方适配 Windows 独立运行

## E-4 mypy duplicate module（scripts 目录 namespace 化）
- **现象**：新增 tests/scripts 导入 `scripts.rerun_conclusions` 后，`mypy .` 报 "Source file found twice"（直接扫描按顶层 `rerun_conclusions`，测试导入按 `scripts.rerun_conclusions`）
- **处置**：pyproject `[tool.mypy]` 增加 `explicit_package_bases = true`，统一按文件系统路径从 rootdir 推断
- **后续**：无（一次性配置修复）

## E-5 SLICE-2 遗漏 config.yaml conclusion_review 段
- **现象**：SLICE-2 实现了 ConclusionReviewConfig 但 config.yaml 未加配置段（提交清单核实）
- **处置**：SLICE-5 一并补齐（enabled 默认 false），注释语义在走查返工中对齐实际继承行为
- **后续**：无

## UAT 待办（用户手动）
- [ ] 181 单批量重审三口径统计确认（completed/skipped/failed）
- [ ] 抽样 5 单人工比对（撤销结论是否误撤、revoked 理由是否成立）
- [ ] Streamlit/Markdown 报告目检 conclusion_review 渲染
