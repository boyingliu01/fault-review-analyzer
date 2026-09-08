# Sprint Decisions — sprint-20260902-77（复盘结论 Delphi 复审引擎）

## Decision DR-001
- **Phase**: 2/6 DESIGN
- **Question**: Delphi 结论复审的 LLM provider 路径（用户提出优先尝试 Qoder 内置模型服务）
- **Options**: (A) Qoder 内置模型服务（deepseek-v4-flash + qwen3.8-flash）；(B) whalecloud 网关（g-deepseek-v4-flash + g-qwen3.8-flash）
- **Choice**: B（whalecloud，即用户消息中的"退而求其次"方案）
- **Rationale**: 经官方文档核实，Qoder OpenAPI 仅有组织管理接口（成员/群组/计费组/用量查询），不提供模型推理接入点，无法以 whalecloud 同类方式（base_url + api_key）编程调用；whalecloud 双模型已 ping 实测可用（均返回"正常"）。跨模型交叉专家设计不受影响，仅网关落定为 whalecloud。
- **Timestamp**: 2026-09-02T00:00:00+08:00

## Decision DR-002
- **Phase**: 2/6 DESIGN
- **Question**: 设计文档用户审批（HARD-GATE）
- **Options**: (A) 批准，进入 R2 专家评审；(B) 要求修改
- **Choice**: A（批准，进入 R2 专家评审；同时裁决 DR-003/DR-004 两项配套决策）
- **Rationale**: R1 需求评审 PASS_WITH_CAVEATS（4.0/5），5 条放行条件已全部融入设计文档（见 design.md §6 评审记录）。
- **Timestamp**: 2026-09-02T12:00:00+08:00

## Decision DR-003
- **Phase**: 2/6 DESIGN
- **Question**: 181 单批量重审（scripts/rerun_conclusions.py）执行节奏
- **Options**: (A) 抽样 10 单先行验证后再全量；(B) 直接全量 181 单
- **Choice**: B（直接全量 181 单）
- **Rationale**: 用户裁决；依赖 REQ-7 的备份/断点/可恢复设计作为安全垫；R2 评审重点核对全量路径安全机制充分性。
- **Timestamp**: 2026-09-02T12:00:00+08:00

## Decision DR-004
- **Phase**: 2/6 DESIGN
- **Question**: 全单结论被复审撤销（pending_rebuild）的故障单处理方式
- **Options**: (A) 仅标记待人工，不自动重建；(B) 自动触发重新生成结论
- **Choice**: A（仅标记待人工，不自动重建）
- **Rationale**: 用户裁决；避免自动重写历史复盘结论，重建决策权保留在人工。
- **Timestamp**: 2026-09-02T12:00:00+08:00

## Decision DR-005
- **Phase**: 5/6 SHIP
- **Question**: 分支 sprint/2026-09-02-01（领先 master 6 commits）的完成方式
- **Options**: (A) 创建 PR 等评审合并；(B) 本地直接合并 master 并推送
- **Choice**: B（直接合并 master）
- **Rationale**: 用户裁决；全量 1606 passed + 走查返工 e8d2380 + #367 对齐 PASS，质量证据充分。
- **Timestamp**: 2026-09-03T02:20:00+08:00

## Decision DR-006
- **Phase**: 5/6 SHIP（合并阻断处理）
- **Question**: 主仓库 git merge 报 "not in work tree"，core.bare=true 异常
- **Options**: (A) 修复 core.bare=false 后合并；(B) 中止合并上报
- **Choice**: A
- **Rationale**: .git/filter-repo 目录证实 bare 化为 git-filter-repo 历史运行副作用（该工具已知行为）；仓库含完整工作树与 worktrees/，bare=true 显然为损坏状态；修复为 false 是恢复性最小变更。
- **Timestamp**: 2026-09-03T02:18:00+08:00
