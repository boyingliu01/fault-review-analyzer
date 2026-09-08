# Feedback Log — sprint-20260902-77 Phase 4 VERIFY

## 评审方式与降级说明

原计划 delphi-review --mode code-walkthrough（3 匿名专家：架构/可行性/技术）。执行时三个 delphi 子代理全部返回 `40506 model not found or has been deprecated`（GLM-5.2 / DeepSeek-V4-Pro / Qwen3.7-Max 已被平台下线）。按 sprint-flow 失败处理规则（工具缺失 → SKIP 不 BLOCK + 记录）降级为：
- **CodeReview 子代理**（当前平台模型）对 de296ae^..HEAD 全量 5 commits（24 files +1968/-278）做逐文件核实评审；
- **可行性视角**由主会话人工补齐（批量场景耗时/中断恢复/回滚评估，见下文"可行性视角补查"）。

## CodeReview 评审发现与处置（9 项）

| # | Severity | 问题 | 处置 |
|---|----------|------|------|
| C1 | critical | `build_fault_info` 对 `extract_added_lines` 返回的 str 逐字符迭代，code_snippet 变单字符乱码 → 181 单批量重审将因无代码上下文批量误撤结论 | **已修复**（e8d2380）：整段拼接 `diff_parts` + 新增真实 unified diff 测试锁定 |
| M1 | major | 非数字 urId 抛 ValueError 未捕获，中止整批（违背批量容错契约） | **已修复**：try/except 入失败清单 + 测试 |
| M2 | major | 全专家失败的兜底意见被判"全票共识"（len==1）；reviewer_error 标注只识别单前缀，解析失败/非法 verdict/候选异常场景无标注 | **最小修复**：基类新增 `FAILURE_REASON_PREFIXES` 四前缀常量，pipeline 与脚本统一判定；"共识=True"矛盾保留（diverged 语义即待人工 + reviewer_error 标注甄别，不撤销不违反 INV-1）。彻底修复（共识判定排除兜底意见）会改变违规域既有语义，本 sprint 不动 |
| M3 | major | 幂等续跑把全专家失败单据永久固化（reviewed_at 已写），唯一补救是 --force 全量重跑 | **已修复**：跳过条件加 `not reviewer_error`，失败单续跑自动重试 + 测试 |
| m1 | minor | progress 写回非原子，中断留半截 JSON | **已修复**：tmp + replace 原子写 |
| m2 | minor | HTML 报告未渲染 conclusion_review | **接受为已知限制**：违规域 delphi_review 在 HTML 亦未渲染（既有模式）；markdown/Streamlit 全量渲染；记入 test-alignment REQ-6 PASS_WITH_CAVEATS |
| m3 | minor | config.yaml 注释称"继承违规域双专家的模型与凭据"，实际模型名是内置默认（仅凭据/网关继承） | **已修复**：注释对齐实际语义 |
| s1 | minor | 反证门槛大小写敏感，专家引用大小写变体触发误降级 | **已修复**：casefold 比较 + 测试 |
| s2 | minor | null description 把 "None" 字面量送进材料/审计 | **已修复**：`or ""`（材料/身份键）+ 测试 |

**未发现**维度（评审明确声明）：安全（异常掩蔽/参数化查询/备份路径均既有模式）、异步资源（TaskLoader 契约/APIClient finally close/gather return_exceptions）、核心不变量 INV-1/2/3/4。

## 可行性视角补查（人工）

- 批量耗时预算：181 单 × 2 专家 × 1-2 轮 × 串行 await；低温 flash 模型单次 5-15s，预算 1.5-3h；`--fetch-api` 每单新建连接有开销但仅 cache miss 触发，可接受（后续可加并发，当前以稳为先）。
- 中断恢复：reviewed_at 仅在整单成功写盘后存在（M3 修复后失败单自动重试）→ Ctrl-C 重跑零浪费。
- 回滚：conclusions_rerun_backup_<ts>/ 全量原文件 + revoked 审计内联 reason，可逆向恢复；字段保护使其他域（violations/delphi_review/improvements）不受污染。
- 灰度：enabled=false 时 `_get_conclusion_reviewer` 短路返回 None（不创建 provider 不耗 token），测试锁定。

## 验证证据快照

- 全量回归：**1606 passed, 9 skipped, 0 failed**（基线 1554 → 5 commits 净增 52）
- 返工后针对性回归：scripts 13 + conclusion 21 + pipeline 10 + violation 19 = 63 passed
- mypy：39 errors = xp-gate baseline（零新增）；ruff 触碰文件零错误
- pre-commit：e8d2380 门禁 9/11（Gate 4 Principles SKIP 为已知清单项），Overall 8.2/10
- #367 程序化对齐：test-alignment-report.json verdict=PASS（8/9 REQ PASS、1 PASS_WITH_CAVEATS、4/4 INV PASS、2 acceptance DEFERRED_TO_CLOSE 按用户裁决 DR-003 留 Phase 6 UAT）

## 遗留项（带入后续 Phase）

1. REQ-6 HTML 渲染限制（低优先级，随违规域一并处理）
2. 181 单全量重审实战 + 三口径统计 + 抽样 5 单人工比对（Phase 6 UAT，需真实 whalecloud 网关凭据）
3. delphi-review 子代理底层模型下线问题（平台侧，非本仓库可控）
