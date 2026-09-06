---
phase: 2
phase_name: DESIGN
sprint: sprint-20260904-37
status: completed
outputs:
  - path: ".sprint-state/design.md"
    type: file
    note: "设计文档 v5（5 次迭代），Delphi APPROVED 3/3"
  - path: ".sprint-state/phase-outputs/specification.yaml"
    type: file
    note: "7 REQs + 8 slices + build_order"
  - path: ".sprint-state/delphi-reviewed.json"
    type: file
    note: "design mode APPROVED, consensus 1.0, rounds=3"
  - path: ".sprint-state/decisions.md"
    type: file
    note: "DR-001~013 全部用户决策与评审降级记录"
decisions:
  - title: "统一异步任务模型 + 单任务可选同步 (D1/DR-001)"
    rationale: "单耗 5-15 分钟，同步必超时；研发云集成需异步受理"
  - title: "conclusion_mode 双模式 force/reuse (D9/DR-011)"
    rationale: "用户明确要求区分'返回已有结论'与'强制重算覆盖'；质量闸防空结论入库"
  - title: "Incident 注入 LLM 双链路 (D2/DR-002/DR-007/DR-012)"
    rationale: "segments(普通链路)+FaultAnalysisInput(深度链路)；人工结论列防锚定不进 LLM 仅报告对照"
  - title: "幂等 = 部分唯一索引 + 文件锁租约 (M1r/M2r)"
    rationale: "专家 B 本机 SQLite 3.49.1 实测部分唯一索引原子性"
unresolved_issues:
  - "研发云触发环节待定（用户侧事项，不阻塞 BUILD）"
next_phase_context: "specification.yaml 就绪。build_order S1→S8。约束：现有 /analyze 契约零改动；context=None prompt 字节级不变；测试禁连真实 data/jobs.db；enable_job_worker 默认 False。"
---

## Phase 2/6: DESIGN (设计)

- 设计文档 v1→v5 五次迭代（三轮 Delphi 评审驱动：Round 1 三专家 3C+9M → Round 2 仅 2 major → Round 3 全 APPROVED）
- 8 项用户决策（AskUserQuestion 三轮）+ 真实 eDo 样例文件列结构验证（39 列：33 蓝/4 黄/2 无底色）
- Delphi 降级记录：原生 delphi-* Custom Agent 底层模型弃用（error 40506），以 GeneralPurpose 子代理承载角色分离专家（A架构/B技术/C可行性）
- 关键被证伪并修正的设计错误：①v1"结论命中缓存"建立在不存在机制上 → conclusion_mode+conclusions 表；②注入点 handlers/analyze.py 是死文件 → pipeline 两链路+reasoning+root_cause
- specification.yaml：REQ-1(异步基础设施) REQ-2(conclusion_mode) REQ-3(Excel解析) REQ-4(upload) REQ-5(Incident注入) REQ-6(基础设施加固) REQ-7(批量输出物)；S1→S8 垂直切片

