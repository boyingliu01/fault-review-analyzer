# Phase 2/6 DESIGN Summary

- **CONTEXT.md 快速路径**（已存在，跳过访谈，R1 照执行）。
- **R1 需求评审**：3 专家（deepseek-v4.1-flash/glm-5.3-flash/hy3）3 轮收敛——Round1 22 gap（3 blocker）→ 修订陈述（D1-D10）→ Round2 剩 4（tech 实证 blocker：契约文件悬空 $ref 属实）→ 修复契约提取脚本（ref 链深度独立计数）+ D3 三级回退/D4 确定性字段/AC-7 加载器断言 → Round3 3/3 APPROVED。
- **设计文档**：docs/plans/2026-10-12-db-script-evidence-design.md。方案 A（独立辅助阶段 sql_evidence，stage 第八键）胜出（vs 折叠 fetch / 塞 code_change）。
- **R2 设计评审**：3 专家 3 轮收敛——Round1 17 issue（arch 6/tech 6/feas 5）→ §5 修订（R-1~R-11：回退链锚定已入库契约+main-trunk-list 补入、probe_chain 字段化、三态映射机制、编排位置、锁面 12 项清单、SqlScript 改 pydantic+脱敏边界、DDL 切分器算法、红-绿时序、规则↔枚举对齐、版本/grep/契约门禁）→ Round2 tech/feas APPROVED，arch 剩 1（模板内容节）→ R-5 补第 12 项 → Round3 3/3 APPROVED。
- **产出**：requirements-reviewed.json（hash 按 Node 公式 stmt+context原始字节+date 校验通过）、specification.yaml（REQ-1~8/AC-1~9）、slices-manifest.json（SLICE-1~8）、delphi-reviewed.json（design mode APPROVED）。
- **关键决策**：sql_content 不进外发载荷（脱敏）；收窄方向不判定（无基准）；判据6 手动验收不进 CI；#69 fold 进 v0.8.0。

status: completed
outputs: [design doc, specification.yaml, slices-manifest.json, requirements-reviewed.json, delphi-reviewed.json, r1-*/r2-*.json]
decisions: [方案A 独立辅助阶段；三级回退+probe_chain；sql_content 不外发；判据6 手动；#69 同版]
next_phase_context: [SLICE-2 红测先行；锁面 12 项是最大回归风险；八键 stage_status 同步涉及 snapshots 基线重生]
