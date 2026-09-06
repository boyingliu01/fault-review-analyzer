# Phase 1/6: PREP Summary

- **Sprint ID**: sprint-20260904-37
- **分支**: sprint/2026-09-04-beta-api（worktree: .worktrees/sprint-20260904-beta-api）
- **需求**: 三场景复盘 API 适配

## 需求理解（来自用户，未脑补）

1. **场景一 单个故障复盘**：输入研发云故障单号 → 获取单据信息 → 按现有逻辑复盘 → 形成结论。
   需要单独的 API，供研发云集成（任务单流转环节自动触发——具体环节待定，或按钮手工触发）。
2. **场景二 一批故障单集中复盘**：输入一批故障单号（统一格式，如 EXCEL 文件）→ 集中复盘。
   典型用途：研发团队内部每月例行集中复盘。
3. **场景三 一批 Incident 集中复盘**：客户生产环境问题（Incident，可能对应软件 defect / 配置错误 / 客户补充需求），
   复盘文件中含研发云任务单号（本质是场景二 + Incident 单号提供更丰富信息）。
   不同客户文件格式不同；eDo 导出格式统一但项目中会追加自定义字段（如新电项目）。

## AUTO-ESTIMATE

- **分类**: complex
- **依据**:
  - 跨模块改动：src/api（路由/模型）、异步任务基础设施（新增）、Excel 解析泛化（src/utils + src/analyzer/duplicate）、Incident 信息进分析链路（src/analyzer）
  - 架构决策：同步 vs 异步任务机制、任务状态存储、文件上传方式、研发云集成契约
  - 预估新增/修改文件 10+，测试文件 10+

## 现状盘点

| 能力 | 现状 | 差距 |
|------|------|------|
| 单任务分析 API | `/analyze` 同步端点已有（FastAPI, X-API-Token 认证, 速率限制） | 研发云集成所需的异步触发/回调/幂等未设计 |
| 批量分析 API | `/analyze/batch`（JSON body，同步执行，≤1000 单） | 缺 Excel 文件上传端点；大批量同步执行会超时 |
| Excel 输入 | CLI 有 `read_task_ids_from_excel`（自动识别单号列） | 缺多场景格式解析（Incident 列映射、eDo 格式、自定义字段） |
| Incident 支持 | `src/analyzer/duplicate/issue_map.py` 硬编码新电格式（sheet=Incident, 列 Issue No/urId） | 未产品化，无法适配不同客户格式 |
| 异步任务 | 无 job 队列、无任务状态查询端点 | 三场景共同的基础设施缺口 |

## 关键待确认问题（带入 DESIGN 阶段 grill 访谈）

用户明确要求不确定处必须确认、不得脑补。以下问题待用户回答：

1. 场景一 API 形态：同步（等待复盘完成后返回结论）还是异步（受理后返回任务号，回调/轮询取结论）？分析单耗时量级？
2. 研发云集成方向：研发云调我们的 API（webhook 接收端点）还是我们调研发云的回调？
3. 场景二 EXCEL 统一格式：具体列结构由谁定义？只需单号列还是需要附带其他字段？
4. 场景三：Incident 的额外信息（Issue No、Incident 描述、类型等）是否进入 LLM 分析输入？还是仅用于报告展示与关联？eDo 文件具体列结构？
5. 批量复盘的输出物形式：Excel 汇总报告？HTML？API JSON 响应？
6. 任务规模量级：一次集中复盘典型多少单？（决定是否必须异步 + 并发控制）
7. 部署与认证：API 部署环境？认证沿用 X-API-Token？
8. 场景一"具体环节待定"：API 是否需要幂等去重（同一单重复触发不重复分析）？

status: completed
outputs: [.worktrees/sprint-20260904-beta-api, .sprint-state/sprint-state.json, .sprint-state/phase-outputs/phase-1-summary.md]
decisions: [分类=complex, 旧sprint残留状态--force覆盖(已备份)]
next_phase_context: [进入 DESIGN，grill-with-docs 需求访谈必须先向用户确认上述 8 个问题]
