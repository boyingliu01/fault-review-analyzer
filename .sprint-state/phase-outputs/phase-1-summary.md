# Phase 1/6: PREP (准备工作) — Summary

- **Sprint**: sprint-20261103-16
- **Branch**: `sprint/2026-11-03-01`（从 `master@df12e79` 切出）
- **Task**: 将单个故障复盘的分析结论回写研发云（仅当研发云侧复盘结论为空时），作为人工复盘参考依据
- **Sizing**: **standard**（新增 2 个 API 方法 + 1 条 CLI 子命令 + 写入门禁 + 测试；无新子系统）

## Decision DR-001: 不建 worktree 隔离（`--no-isolate`）

- **Question**: 是否按默认在 `.worktrees/` 建隔离工作树？
- **Options**: (a) 默认 worktree；(b) 主仓库独立 feature 分支
- **Choice**: (b)
- **Rationale**: `.venv` 是 **editable 安装**，`import src` 实测解析到
  `D:\projects\故障复盘\src`；worktree 里跑 pytest / pre-commit 钩子会**静默导入主仓库旧代码**
  （本仓反复定性的"门禁看着在跑、其实没跑"）。改用独立分支同样不触碰 master。
- **Verification**: `.venv/Scripts/python.exe -c "import src; print(src.__file__)"`

## 事实核查（swagger.json，openapi 3.1.0，1939 条 path）

| 用途 | 端点 | operationId |
|---|---|---|
| **写入**复盘结论 | `POST /adAnalysis/created/task-analysis?userId=<int>` | `createAdTaskAnalysis` |
| **读取**复盘结论 | `POST /adAnalysis/task-analysis`（body `{taskId,taskNo,analysisRole}`） | `qryAdTaskAnalysis_1` |
| 读取复盘评论 | `GET /adAnalysis/task-analysis-comment?taskId=` | `queryAdAnalysisComment` |
| 新增复盘评论 | `POST /adAnalysis/task-analysis-comment` | `addAdAnalysisCatalog` |
| 当前人复盘权限 | `GET /task/{taskId}/task-analysis-priv` | `qryTaskAnalysisPrivDto` |

写入体 `TaskAnalysisAddReqDto` 关键字段：`taskId`(int64, 必需语义)、`conclusion`、`reason`、
`analysisCatalogId`/`analysisCatalogDetailId`、`analysisRole`、`owner*`/`improve*` 系列、
`isConfirm`、`isHistory`、`updateWithNull`。

## 现状（代码面）

- 已有**只读**路径：`APIClient.get_fault_analysis()` →
  `POST /rpc/v3/{taskNo}/inter-analysis`（[src/api/client.py:975](file:///D:/projects/%E6%95%85%E9%9A%9C%E5%A4%8D%E7%9B%98/src/api/client.py#L975)），
  结果以 `TaskInfo.fault_analysis` 参与分析，见
  [src/analyzer/handlers/analyze.py:241](file:///D:/projects/%E6%95%85%E9%9A%9C%E5%A4%8D%E7%9B%98/src/analyzer/handlers/analyze.py#L241)。
- **全仓零 `adAnalysis` 引用** ⇒ 写入面是全新代码，不存在既有写路径可复用。
- 边界路径前缀：`api_path_prefix = /portal/ai-gateway/devspace/rpc/v3/work-item`、
  `code_api_prefix = /portal/ai-gateway/devspace/rpc/v3`；新端点前缀（`/adAnalysis` 是否同挂
  `/portal/ai-gateway/devspace`）**待实测确认**。

## 进入 DESIGN 时必须回答的开放问题

1. `userId`（写入 query 参数）从哪来——令牌是否携带、是否有"当前用户"端点。
2. "结论为空"的判据落在哪个字段（`data.taskAnalysis.conclusion` 为空/空白？还是 `taskAnalysis` 为 null）。
3. 写入字段最小集：是否只写 `conclusion`，其余结构化字段（原因分类/责任人/改进单）保持不动。
4. 回写正文格式（Markdown vs 纯文本）与长度上限。
5. 幂等与不可逆性：写错如何撤回（无删除接口 ⇒ 需要 dry-run 默认）。

## 已知阻塞（Phase 2 DELPHI-GATE 前置）

`python scripts/check_delphi_local_models.py` 当前 **exit 1**：`~/.qoder/agents/delphi-*.md`
三个 native agent 文件于今日 00:10:43 被 xp-gate 写回，需 `xp-gate delphi-setup --uninstall` 清理。
