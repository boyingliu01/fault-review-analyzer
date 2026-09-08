# 复盘结论 Delphi 复审引擎 — 设计文档（sprint-20260902-77）

## 1. 背景与目标

人工复核发现复盘根因结论"经不住拷问"——一复核就被推翻（脑补：把配置项当缺陷 11955497；变更性质误判：把修复性变更定性为设计缺陷 11757372）。prompt 纪律只能"劝阻"，结构性复审才能"拦截"。本设计将已实战验证的 Delphi 多专家复审机制（DelphiViolationReviewer，5 单 6 条违规候选全部共识撤销）从违规判定扩展到复盘结论，并将专家独立性从"同模型双 persona"升级为"双模型交叉"。

## 2. 需求列表（R1 评审对象）

- REQ-1 对每条根因结论（cause_type/description/evidence）执行 Delphi 多专家匿名多轮共识复审
- REQ-2 双模型交叉专家：`fact_evidence_auditor`@g-deepseek-v4-flash + `fix_vs_intro_discriminator`@g-qwen3.8-flash（whalecloud 网关，双模型已 ping 验证）；provider 决策见 §3.4 与 DR-001（Qoder 内置模型服务无推理接入点，不可编程调用）
- REQ-3 verdict 语义：`confirmed`（证据支撑成立）/ `refuted`（事实错误或脑补）/ `insufficient_evidence`（证据不足）/ `diverged`（轮尽分歧）；refuted 高门槛：必须附 key_evidence 指向证据/diff 原文中的具体反证行，缺失反证由引擎侧降级为 insufficient_evidence（防 LLM 幻觉反证）
- REQ-4 撤销策略：refuted/insufficient_evidence → 移出结论主列表 + 撤销项降级保留在审计（不静默清空）；diverged → 保留 + 标记待人工；全单结论被撤销 → 复盘状态标记"结论待重建"（pending_rebuild）
- REQ-5 pipeline 自动接入：插入点固定为 `_analyze_with_llm`（含深度追问完成）之后、`_match_standards` 之前（撤销传导至规范匹配与改进建议）；deep_root_causes 锚点失配不做逐条关联（deep 输出无结构化引用），仅在 conclusion_review 全局标注"本单 N 条根因被撤销，深度结论可能受影响"；PipelineResult 新增 `conclusion_review` 审计字段
- REQ-6 渲染：Streamlit UI expander + Markdown 报告渲染 conclusion_review（含撤销项与待人工标记）；diverged 与 confirmed 视觉显著区分，pending_rebuild 报告/UI 顶部显著呈现；未复审单（无 conclusion_review 字段）渲染"未复审"标记；reason 含 reviewer_error 的 diverged 标注"复审失败待人工"（与真实专家分歧区分）。（注：违规复审 Markdown 渲染已在先前迭代先行落地，经验证不再列为工作项）
- REQ-7 批量重审脚本 `scripts/rerun_conclusions.py`：对 181 单历史 progress 离线重审。安全垫：备份后更新；幂等续跑（以 progress 内 conclusion_review.reviewed_at 判定已处理单并跳过）；单条结论异常按兜底 verdict 继续不中断全局，任务级失败汇总失败清单；证据来源 data/cache/cache.db，cache miss 时 API 重拉、重拉失败跳过并统计；读-改-写仅触及 root_causes/conclusion_review（保护 violations/delphi_review 不被冲掉）；显式启用=脚本内编程构造 ConclusionReviewConfig(enabled=True) 传参，不改用户 config.yaml（防 enabled 残留静默烧调用）；与 rerun_violations.py 顺序约束：先结论重审、后违规重算，反向执行时 rerun_violations 须保留 conclusion_review 字段；支持人工终裁叠加文件，可恢复
- REQ-8 配置：AppConfig.review 扩展 conclusion 段（enabled/max_rounds/context_lines/reviewers，含 per-reviewer model/base_url/api_key 覆盖）；conclusion_review.enabled 独立开关默认 false（灰度），批量重审脚本以编程传参显式启用（不改 yaml）；全专家连续失败时 conclusion_review 标注 reviewer_error（可观测，防复审静默失效）
- REQ-9 纪律：温度 0.1；证据不足宁缺毋滥；prompt 采用正向核对指令 + 上游事实注入（遵循负面词表反向锚定风险规范，不罗列"不要脑补 XX"式负面清单）

## 3. 技术方案

### 3.1 模块结构（泛化重构，DRY）

```
src/analyzer/review/
├── base.py                  # 新增：DelphiReviewerBase（通用共识循环）
├── delphi_reviewer.py       # 改造：违规复审继承基类（行为不变，19 测试保持绿）
├── conclusion_reviewer.py   # 新增：结论复审
└── __init__.py              # 导出更新
```

DelphiReviewerBase 持有：providers 构造（per-reviewer model/base_url/api_key 覆盖）、
多轮循环（未达共识注入其他专家匿名反方意见）、全票共识判定（预留 consensus_rule
参数位，本期恒为全票）、`_parse_opinion`（不可解析/非法 verdict → 域保守兜底）、
调用异常域保守兜底、`_final_item` 结构。子类只需提供：verdict 词表、SYSTEM/USER
prompt 模板、`_build_material()`（材料组装），以及域级 verdict 校验钩子
`validate_verdict(verdict, key_evidence, material) -> verdict`（违规域恒等返回；
结论域执行 refuted 反证门槛降级。材料由基类传入解析校验层，接口签名固定，
避免实现时临时加参数）。

**不变量（invariant，R1/R2 高危条件）**：现状存在两级失败路径，兜底映射必须分开
定义、不可用单一钩子统一——
- 专家级失败（round 内单专家解析失败/非法 verdict/调用异常）→ 钩子
  `opinion_failure_verdict`：违规域 `insufficient_evidence`（不放大违规，19 测试
  锁定不变），结论域 `diverged`（保留交人工；严禁 insufficient_evidence 静默撤真因）。
- 候选级异常（review() 顶层 catch：单条对象复审整体失败）→ 钩子
  `candidate_failure_verdict`：两域一致 `diverged`（保守保留对象交人工；违规域
  现状即此行为，泛化不得漂移为撤销）。
- 不变量测试双保险：结论域专家级失败→final=diverged（断言结论不被撤销）；违规域
  候选级异常→diverged（断言候选保留，防基类统一兜底引入回归）。

选择泛化而非复制的理由：pylint duplicate-code 门禁已警告复制模式；共识循环是
纯机制（与领域无关），复制两份必然漂移；泛化在既有 19 个违规复审测试锁定下风险可控。

### 3.2 结论复审 prompt 设计

- `fact_evidence_auditor`（g-deepseek-v4-flash）：正向核对指令——结论中每个事实断言
  必须能在证据/diff 原文中找到逐字或直接可推导的依据；断言无依据 → refuted；
  依据不足以下结论 → insufficient_evidence。
- `fix_vs_intro_discriminator`（g-qwen3.8-flash）：判定结论所指问题是否为本次变更
  引入——变更可能是修复动作（按客户要求调整校验、线程隔离改造等）或配置/模板
  按设计展示；修复性变更被定性为缺陷 → refuted。
- USER 材料：根因结论（cause_type/description/evidence 全文）+ 证据在 diff 中的
  上下文窗口（build_context_window 复用）+ 故障标题/描述摘录 + JSON 输出格式
  （verdict/reason/key_evidence）。
- 反证门槛（引擎侧校验，不依赖 LLM 自觉）：refuted 判定必须附 key_evidence，校验
  算法复用 build_context_window 的子串命中策略（key_evidence 前 60 字符须在
  evidence/diff 原文窗口命中）；反证只能锚定 evidence/diff 原文，不得以故障标题/
  描述文本充当反证（描述本身即脑补高危源）；降级发生在 _parse_opinion 解析层
  （进入 ExpertOpinion 前）——final_verdict 永不出现不满足门槛的 refuted，匿名
  反方意见反馈与共识判定口径一致。

### 3.3 撤销策略落地

- PipelineResult：`conclusion_review: dict | None`（items/revoked/conclusion_status/
  reviewed_at；reviewed_at 供 REQ-7 幂等续跑判定，缺它则重跑烧调用）
- 复审后 `result.root_causes = 保留集`（confirmed 原样；diverged 保留附 diverged 标记）
- 撤销项进入 `conclusion_review["revoked"]`（含 verdict 细分 refuted/insufficient_evidence、reason/key_evidence 审计，供结论重建时针对性注入）
- 全单撤销 → `conclusion_review["conclusion_status"] = "pending_rebuild"`，
  报告/UI 顶部提示"结论待重建（全部根因未通过复审），建议人工复核"
- 聚合层防静默消失：UI 批次推断（review_data.py `not r.get("root_causes")` 条件）
  对 pending_rebuild 单显式保留并标注"待重建"状态；明细统计区分"复审撤销"与
  "本来无结论"；rerun_violations.py 需改为对结论为空单照常重算 violations（现状
  L140 会直接跳过，属行为修改，实施时明确；结论空不阻断违规重算）
- 重审脚本对齐 `run_delphi_review.py` 模式：备份 → 复审 → 人工终裁叠加（可选
  manual 文件）→ 更新 progress（root_causes/conclusion_review）

### 3.4 配置扩展（config/config.yaml）

```yaml
review:
  conclusion_review:
    enabled: false  # 默认灰度关闭；rerun_conclusions.py 显式启用
    max_rounds: 2
    context_lines: 12
    reviewers:
      # base_url/api_key 省略时继承主 LLM 配置（当前 .env 指向 whalecloud 网关）；
      # 若主配置切换网关，双模型名将失效 → 全兜底 diverged（复审静默失效），
      # 生产环境建议显式覆盖 base_url/api_key
      - persona: "fact_evidence_auditor"
        model: "g-deepseek-v4-flash"
      - persona: "fix_vs_intro_discriminator"
        model: "g-qwen3.8-flash"
```

AppConfig.review 新增 `conclusion_review: ConclusionReviewConfig`（ReviewerConfig
复用，model 字段已支持）。model 为空时继承主 LLM 配置（向后兼容，违规复审不受影响）。

provider 路径（DR-001）：Qoder 内置模型服务经官方 OpenAPI 核实仅有组织管理接口
（成员/群组/计费组/用量），无模型推理接入点，不可编程调用；whalecloud 网关
（.env LLM_BASE_URL=https://lab.iwhalecloud.com/gpt-proxy）为既定路径，双模型
ping 实测可用（用户确认的方案）。

### 3.5 测试策略

- 新增 `tests/analyzer/test_conclusion_reviewer.py`：verdict 解析/共识收敛/撤销/
  diverged/专家异常保守/材料含证据与结论/双模型 provider 构造断言
- 不变量专项（R1/R2 高危条件锁定）：结论域专家级失败→final=diverged（断言结论
  不被撤销）；违规域候选级异常→diverged（断言候选保留）；refuted 缺反证→解析层
  自动降级 insufficient_evidence（进入撤销集）
- `base.py` 抽取后全量违规复审测试（19 个）必须保持绿（行为不变验证）
- pipeline 集成：复审撤销更新 root_causes + revoked 审计、reviewer 不可用跳过、
  pending_rebuild 标记
- rerun 脚本专项：幂等续跑（已处理单跳过）/字段保护（violations/delphi_review
  不被冲掉）/失败清单/显式启用不落 yaml
- 报告/UI 渲染测试同步（含"未复审"标记与 reviewer_error diverged 标注）

### 3.6 风险与缓解

| 风险 | 缓解 |
|------|------|
| 181 单重审大面积撤销导致结论真空 | pending_rebuild 状态 + 人工终裁叠加文件 + 备份可恢复 |
| 双模型输出格式差异 | parse_verdict_json 已鲁棒（裸 JSON/markdown/嵌入对象）；失败按域兜底（违规域 insufficient_evidence / 结论域 diverged，见 §3.1 不变量） |
| 成本（约 700~1500 调用） | 复用违规复审实测速度（用户已确认可接受）；脚本支持 --tasks 子集与断点续跑 |
| 负面词表反向锚定 | 正向核对指令 + 上游事实（diff 原文）注入 |

## 4. 测试计划（验收标准）

1. 全量 pytest 通过（基线 1554 passed），新增测试全绿，覆盖率不低于 85%
2. 违规复审既有 19 测试零修改语义通过（泛化不破坏行为的证明）
3. ruff/mypy/pylint 门禁全过
4. 单单真实 LLM 冒烟：1 个故障单端到端复审产出 conclusion_review
5. 181 单重审完成后：统计报告含完成数/跳过数/失败数三口径 + 撤销/保留/diverged
   分布 + 未覆盖单清单（cache miss/error）+ 抽样 5 单人工比对
6. 不变量专项绿：结论域失败兜底=diverged（断言不静默撤结论）、refuted 缺反证降级

## 5. 明确不做

- improvements/labels 不纳入复审（建议/检索性质，风险低，成本翻倍不值）
- 不改变根因分析主链路 prompt（事实纪律已存在）
- 不做多模型以上扩展（3+ 专家成本翻倍边际收益小，配置已支持后续扩展）

## 6. R1 需求评审记录（GeneralPurpose 代理，2026-09-02）

裁决：PASS_WITH_CAVEATS（4.0/5），5 条放行条件已全部融入本设计——
1. 兜底映射 hook 化（高危不变量）→ §3.1
2. pipeline 插入点精确化 → REQ-5
3. refuted 反证门槛 + revoked verdict 细分 → REQ-3/§3.2/§3.3
4. 独立开关默认灰度 + 渲染区分 → REQ-6/REQ-8/§3.4
5. 测试口径修正：R1 声称 15 个有误，pytest --collect-only 核实为 **19 个**，本设计全文按 19 口径

附带采纳：Markdown 报告补齐违规复审渲染（REQ-6）；基类预留 consensus_rule 参数位（§3.1）。

## 7. R2 设计评审记录

### 第 1 轮（双专家并行匿名，2026-09-02）：双 REQUEST_CHANGES，已修订

共同发现：兜底不变量须拆两级（专家级 vs 候选级，§3.1）；REQ-5 方法名
`_run_analysis` 系笔误（实际为 `_analyze_with_llm`）。
- 专家 A（架构）：refuted 反证门槛三细节（子串算法/来源边界/解析层降级时机）、
  deep 锚点失配改全局标注、reviewers 补 base_url/api_key 继承前提声明、
  cache miss 策略、脚本启用方式写明。
- 专家 B（风险）：REQ-7 幂等续跑/失败清单/字段保护、pending_rebuild 聚合层防
  静默消失（review_data 批次推断/rerun_violations）、脚本间顺序耦合与显式启用
  方式、违规渲染缺口已先行落地（REQ-6 修正）、未覆盖单审计口径、reviewer_error
  diverged 歧义标注。
全部融入正文（REQ-5/6/7/8、§3.1~3.6、§3.5、§4 第 5 条）。

### 第 2 轮复核（双专家并行匿名，2026-09-02）：双 PASS_WITH_CAVEATS → 共识达成

专家 A：7/7 条 resolved；专家 B：8/8 条 resolved。共识 2/2 = 100% ≥ 90%，
DELPHI-GATE（R2 APPROVED）通过。第 2 轮新增 4 条 minor 均已融入正文：
- §3.1 子类职责补域级 verdict 校验钩子签名（refuted 反证校验扩展点）
- §3.3 字段枚举补 reviewed_at（幂等续跑依赖）
- §3.3 rerun_violations 现状行为修改标注（现状跳过结论为空单，需改）
- §7 引用编号对齐（§4 第 5 条）
