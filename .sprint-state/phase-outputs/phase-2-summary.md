# Phase 2/6 DESIGN Summary — issue #26 单故障复盘 skill 收口

- **Sprint**: sprint-20261010-54（branch sprint/2026-10-10-01，worktree .worktrees/sprint-20261010-201331）

## 关键发现（本阶段最重要产出）

v1 设计基于 issue #26 的 2026-09-14 预研快照写就；R2 Round 1 三专家独立查证仓库后发现**实现面已在先前 sprint 大部分落地**（commit 4c37c30/ed3d0ef/5d595a1：fault-review-single 入口 + skill_profile.yaml + skills/fault-review-single/ + build_single_report_payload 全字段载荷 + [clustering] extra + 依赖卫生锁；#60 已删 clustering.py；#28 已删 LLM_PROVIDER）。v2 重写为增量设计，真实剩余工作量收窄为 6 个 REQ（命令名迁移/extras 对账/stage_status/check 独立脚本/whalecloud 预设/手册补全）。

## 评审链路

1. **R1 需求评审**（requirements 模式，3 专家 2 轮）：Round 1 全 GAPS_FOUND（G1 失败路径 critical/G2 AC2 不可测 critical/G3 画像不全 major）→ CONTEXT.md 增补（修订 AC1-AC5 字段级断言、失败与降级语义、交付边界、用户画像）→ Round 2 全 APPROVED（consensus 1.0）→ requirements-reviewed.json
2. **设计文档用户审批（HARD-GATE）**：DR-101 四项全批准（方案 A/extras 安装语义/whalecloud base_url 内置/命令名 fault-review）
3. **R2 设计评审**（design 模式，3 专家 3 轮）：
   - R1 三 REQUEST_CHANGES（基线过期/重叠实现/形态冲突）→ v2 重写
   - R2 A 仍 REQUEST_CHANGES（check 翻转 typer 形态 critical + dev 丢 streamlit critical），B/C APPROVED → v2.1（check 独立脚本 + dev 双自引用 + 全锁面补全）
   - R3 三全 APPROVED（consensus 1.0，A confidence 8 附带实现期锁面条件已并入设计）→ delphi-reviewed.json

## 产出物

- CONTEXT.md（需求共享理解 + R1 修订）
- docs/plans/2026-10-10-skill-packaging-design.md（v2.1 增量设计）
- .sprint-state/phase-outputs/requirements-reviewed.json（R1 APPROVED，hash 绑定）
- .sprint-state/phase-outputs/specification.yaml（6 REQ / 8 AC / 6 DD，结构化格式）
- .sprint-state/phase-outputs/slices-manifest.json（5 垂直切片：S1 extras 先行 → S2 命令名 → S3 stage_status → S4 check → S5 预设+手册）
- .sprint-state/delphi-reviewed.json（design APPROVED 1.0，3 轮）
- .sprint-state/decisions.md（DR-101）

## 决策记录

- DR-101（用户）：方案 A + extras 安装语义变化接受 + whalecloud base_url 代码内置（落法=profile 缺省档）+ 命令名 fault-review
- DD-003（评审收敛）：check 独立 console script（保 typer 单命令直呼契约）
- DD-004：whalecloud 不恢复 LLM_PROVIDER（#28 裁决），走 skill_profile.yaml 缺省档

status: completed
outputs: [CONTEXT.md, design v2.1, requirements-reviewed.json, specification.yaml, slices-manifest.json, delphi-reviewed.json, DR-101]
decisions: [DR-101 四项批准, v1→v2 现状对账重写, check 独立脚本形态, extras 改名不做兼容别名]
next_phase_context: [S1 extras 先行（CI 安装链前提）；每片独立 conventional commit + CHANGELOG（Gate 0）；锁面清单在各 slice files/tests 字段中全量列出；本机门禁坑：PATH 前置 venv（PyYAML/detect-secrets）、basetemp 指仓内、ruff format 先行]
