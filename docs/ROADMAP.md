# 功能路标（ROADMAP）

> 本文档是**未开工特性意图的唯一事实源**。issue 面板只承载"已经决定要做且可验收的工作"与
> "已发生的缺陷/债务"；特性想法、被延后的能力、以及需要外部条件（有效 token、业务方人力、
> 与内部平台团队商议）才能启动的条目一律记在这里，不占用面板。
>
> 每条都写明：原始 issue 编号（历史与讨论在那里）、**当前代码已经具备什么**（`file:line` 实测，
> 不是推测）、缺什么、重启条件。重开成 issue 的前提是能写出可判假的验收标准。

## 0. 面板处置纪律（本仓库怎么分类一个 issue）

| 情形 | 处置 | 例 |
|---|---|---|
| 验收标准已达成 | 关单 + 逐条 AC 的判据注释（附 commit 与锁面测试名） | #8、#11 |
| AC 部分达成，缺口已另立 issue | 关单 + 注释指出残余归谁 | #8 → 删除行语义缺口 = #29 |
| AC 部分达成，缺口未另立 | **不关单**，把标题与正文收窄成剩余那条缺口 | #18（四条 AC 实测 1 达成 3 未达成，收窄为三条缺口，其中散点图接线另立 #43） |
| 纯特性、从未开工 | 关单 + 本文档条目 | #10、#15、#16、#23、#24、#25 |
| 缺陷/债务，尚未清 | 保持 open（面板的价值就在这） | #27 之后的债账（含 #44、#45） |
| 被外部条件阻塞 | 保持 open + 注释写明阻塞源，不伪装成"进行中" | #1 → 阻塞 #2 ~ #6 |
| 人工验收，从未执行 | 保持 open（关掉等于谎称已验收） | #3、#4、#5、#6 |

---

## 1. 根因可落地性验证器（原 #10 · 迭代3 · P1）

**意图**：改进建议不能是"加强测试"这类空话；每条建议须有执行步骤、责任方指向、可量化成功标准，
并对空泛建议给出可判假的拒绝规则。

**当前基础（实测）**：
- 建议的数据结构已要求责任方：`src/analysis/root_cause/models.py:108` `owner: str`；
  prompt 侧写明 `"owner": "建议的责任方"`（`src/analysis/root_cause/prompts.py:124`）。
- 在产的建议生成器：`src/analysis/improvement_recommender.py:41` `ImprovementRecommender`，
  经 `src/analyzer/pipeline.py:9` 的 `regenerate_improvements` 接进复盘链路，
  输出 `ImprovementMeasure`（`src/core/models.py:332`）。

**⚠️ 本条目曾在 2026-10-08 被实测推翻过一次**：本节此前写"没有任何校验器"，而仓库里其实躺着
`src/analysis/root_cause_validator.py`（367 行、含 `NON_ACTIONABLE_PATTERNS` 与打分规则）——
它的**唯一读者是 `tests/analysis/conftest.py` 的 fixture**，从未接进任何入口，于是"文档说没有、
代码里有一块没人用的"两边同时错。**#65 已把它连同 `src/core/models.py` 里的同族残留
（`RootCauseValidation`、`LLMAnalysisResult`）一并删除**（判据与理由见 `CHANGELOG.md` 与 §10.5）。
删它而不是接线，是因为它的答案是**硬编码关键词表**判"可落地"（`关闭/校验/培训/加强`…），
把这种规则接进在产链路等于给结论加一个未标定的裁判；本条目要的判据至今仍未定义。

**缺口**：**没有可判假的"可落地"判据**。`owner` 是必填字段，但 LLM 填什么就收什么——空泛建议
现在只是"字段非空"，不是"可落地"。

**✅ 2026-12-03 部分落地（确定性判据层）**：`src/analysis/root_cause/improvement_validator.py`
补齐了能**确定性判定**的那一半，采取保守路线——只判能判假的，拿不准的记 `unsure`，
**不判不通过**（误杀合理建议的代价大于放过一条空话）：

| 判据 | 判定 | 依据 |
|---|---|---|
| 整句就是空话（加强测试 / 提高…意识 / 完善流程 / 严格执行规范） | `vague` | `VAGUE_PATTERNS`，**整句匹配**而非子串 |
| 同时出现"动作"与"可指认产物"（文件/接口/字段/单测/阈值/数字目标） | `actionable` | `_VERB_CUES` + `_ARTIFACT_CUES` |
| 其余 | `unsure` | 交人工或 LLM 复审 |

关键边界（都有测试锁）：`加强测试覆盖率到 80%` 判 **actionable**（带可度量目标，
不是空话）；`建立代码评审机制` 判 **unsure**（合理但无具体产物，不误杀）。

**调用点**：`RootCauseAnalyzer._to_result` → `RootCauseAnalysisResult.improvement_review`，
三态下标并列，**不给"通过率"**（压成百分比会诱导"跳过 unsure 就算通过"）。
判据：`tests/analysis/test_improvement_validator.py`（24 项）。

**仍未做**：`unsure` 那一档的复审（LLM 或人工）——本节"重启条件"里说的判据
仍未就"什么算足够具体"给出业务裁定；本模块只是把确定性的部分先补齐，
`unsure_indices` 就是那一步的输入面。

**重启条件**：先定判据（例如"成功标准必须含数字或可枚举验收动作"），再决定是 LLM 复审
（可复用 `src/analyzer/review/` 的 Delphi 骨架）还是规则打分。**判据定不出来就不要开工**——
否则只是给 LLM 再加一次自我肯定；且落地时必须同时给出真实调用点（CLI 或 API），
否则又会长成下一个零读者模块（长期门禁：`python scripts/scan_zero_reader_assets.py`）。

## 2. 实时增量聚类（原 #15 · 迭代5 · P3）

**意图**：新故障单 embedding 后匹配最近簇即归入，低于阈值算噪声，支持手动重分类；不重跑全量。

**当前基础（实测）**：**零实现**。聚类只有全量 `fit_predict`
（`src/clustering/analyzer.py:22`、`:96`；调用侧 `src/analyzer/handlers/cluster.py:105`），
没有簇中心持久化，也没有 `predict` 路径。HDBSCAN 本身不提供增量拟合。

**相关的已开单债务**：~~**#39** — `src/feedback/trigger.py` 的 `RetrainingTrigger` 生产零构造，
名字像"触发重训"实则只返回文案。它是本条目的占位钩子：增量聚类落地时，**要么把 #39 的
触发器接到真实重算入口，要么删掉那个类**，不能留着当装饰。~~
→ **#39 已于 2026-10-02 裁定为「删除」并落地**：`src/feedback/trigger.py`、`tests/feedback/
test_retraining_trigger.py`、`src/feedback/__init__.py` 的 re-export，以及
`example_feedback.py`/`debug_recommendations.py` 两个调用示例一并移除。依据是该 issue 自己的
判据——"触发"是假的（`:126-136` 认真拼出的 `training_data` 只被 `len()` 用到、`next_steps`
是四条给人看的中文步骤，无调用方、不落库、不入队），且阈值硬编码、`AppConfig` 无对应字段。
**本条目因此不再有占位钩子**：增量聚类落地时若要"旧簇失效 → 触发全量重算"，那是**新写**一个
入口（形态由当时的重算契约决定），不要去找回那个类；长期门禁
`scripts/scan_zero_reader_assets.py`（`tests/test_zero_reader_assets.py` 锁）会拦住
"零读者公开类"再次长出来。

**重启条件**：需要先回答"簇中心怎么存、旧簇失效何时触发全量重算"两个问题（#39 已不再是其中
一环），再谈实现。

### 2.1 根目录一次性脚本已清面（#34 · 2026-10-02）

**背景**：仓库根曾有 **18 个** tracked `.py`，全部躺在 `[tool.ruff].exclude` 里、不在任何
lint/mypy/覆盖率面上，合计约 2189 行。它们的共同形态是"当时能用、后来没人再看"。

**处置（逐条，不是一刀切；判据见 `output/issue-34-acceptance.md`）**：
- **删除 16 个**：`fetch_*` 6 个、`validate_and_fix.py`、`validate_api_fields.py`、
  `parse_swagger.py`、`phase2_real_analysis.py`、`run_explainability_test.py`、
  `demo_phase1_mock.py`、`demo_phase2_mock.py`、`playwright.config.py`、`example_observability.py`。
  全部有 git 历史可回退。其中 `playwright.config.py` 值得单记：它**从未被 pytest 加载过**
  （名字像 pytest 插件，却没有 `pytest_plugins` 引用、也不是 conftest.py——`--browser`/`--headed`
  实际来自 `pytest-playwright`），且带 **2 处 F821**（`pytest` 未 import，两个 fixture 的装饰器
  根本求值不了）；因为它在 exclude 里，没有任何门禁报过。
- **收编 1 个**：`run_cli.py` → `scripts/run_cli.py`（并修掉"`.env` 按 cwd 相对解析 ⇒ 从别的
  目录调用时静默不载入"的缺陷，改为按仓库根解析）。
- **寄生测试同批删除**：`tests/test_data_flow_validation.py`、`tests/test_fetch_batch_live.py`
  ——它们的**全部**断言都 import 上述已删脚本，实现没了就是空壳（且会收集期 ImportError）。

**落地判据（两道长期门禁，不是"这次清干净了"）**：
- `[tool.ruff].exclude` 的根目录条目**已清零**，由 `tests/test_ruff_exclude_lock.py` 的
  等值/上限断言 + "根目录条目必须为空"的方向性断言钉住——往清单加一行 = 让一个文件退出 lint
  门禁，会当场变红。
- `scripts/scan_zero_reader_assets.py`（`tests/test_zero_reader_assets.py` 锁，含合成仓库双向
  实测）扫"零读者模块"，防同类资产再次长出来。

**重启条件**：不需要重启。**新增根目录脚本一律拒绝**——正确去处是 `scripts/` 并保持 lint 清洁。

## 3. 多模态向量化 — 图片进入向量空间（原 #16 · 迭代5 · P3）

**意图（未开工的那半）**：集成 CLIP 一类多模态 embedding，使图片向量与文本向量在同一空间可比，
从而让截图参与相似度计算与聚类。

**当前基础（实测，已开工的部分不要重做）**：
- 附件图片自动处理**已存在且在生产链路上**：`src/analyzer/image_evidence.py:118` 下载图片、
  `:163` `_vision_read()` 走视觉模型（`vision_model` 默认 `local-qwen3.8-27b`，`:82`）、
  `:203`~`:264` 按 urid + 描述哈希做证据缓存。
- 也就是说 AC 里"图片描述提取（视觉理解）""附件图片自动处理"两条已达成；达成方式是
  **视觉模型转文字 → 走文本 embedding**，而不是图片直接入向量空间。
- UI 已展示该证据：`src/ui/streamlit_app.py:703` 「📷 图片证据」。

**缺口**：`CLIP` 类多模态 embedding 在全仓 0 命中；`src/embedding/generator.py` 只接文本。
"图片向量与文本向量同空间可比较"这条从未实现。

**重启条件**：先量化"截图直入向量空间"相对现有"读图转述"路径的增益（同一批故障单、ARI/NMI 对比），
证明有增益再上模型——现有路径已经拿到图片语义，缺这一条很可能只是成本，别默认要做。

## 4. 复盘结论业务单位确认闭环（原 #23 · 迭代6）

**意图**：结论发给业务单位确认，偏差按环节归因（数据质量/聚类/标签/根因/规范），改进后回归验证。

**当前基础（实测）**：反馈面已有 API 与实现，可直接承载确认与偏差数据，**不需要另起炉灶**：
`src/feedback/manager.py`、`src/feedback/recurrence_detector.py`、`src/api/routes/feedback.py`。
本批已修的复发出口见 **#17**（保持 open，算法级缺口记在 **#38**）。

**缺口**：这不是代码缺口，是**流程缺口**——需要业务方持续投入确认与标注。缺的是"谁来做、多久一次、
偏差记录落在哪个字段"的约定。

**重启条件**：与业务单位约定确认后，把"偏差环节归因"落成 feedback 的字段与统计端点，再开实现 issue。

## 5. 业务单位知识库接入（原 #24 · 迭代6）

**意图**：按需接入各业务单位知识图谱/文档库，作为标签生成、根因推理、规范识别的辅助知识源。

**当前基础（实测）**：三个注入点都已存在，缺的是**接入抽象层本身**：
- 向量检索：`src/embedding/generator.py` + ChromaDB（规范条款已在用，见 `src/analysis/standards_matcher.py`）。
- 结构化知识 → 规则：`src/rules/` 引擎已支持自定义规则加载（**注意**：装载面当前有债，见 **#36**）。
- prompt 上下文注入：`src/analyzer/requirement_context.py`（需求/设计/测试/评审上下文已在链路上）。

**缺口**：多单位/多形态的知识源选择与启停配置、"接入前后结论质量对比"的评估机制，全部未做。

**重启条件**：①#36 的装载面先修好（否则规则通道是假的）；②至少一个业务单位愿意提供可读知识源；
③先定评估口径（同一故障集、接前接后对比什么指标），否则无法验收。

## 6. 内部平台融合 — 单故障复盘 API 独立暴露（原 #25 · 迭代6）

**意图**：内部平台在故障单关闭时按单触发复盘、也支持定时批量；固化"触发 → 异步分析 → 取回结果"契约。

**当前基础（实测，比原 issue 假设的多）**：
- 异步作业子系统**已存在**：`src/api/routes/reviews.py`、`src/api/job_runner.py`、
  `src/api/job_store.py`、`src/api/job_notifier.py`、`src/api/worker_lease.py`、`src/api/file_parsers.py`。
- 单任务与批量分析端点：`src/api/routes/analyze.py`；探活 `/health` `/ready`；Token 认证 fail-closed、
  限流、CORS 白名单均在 `src/api/server.py` + `src/api/middleware.py`。
- 交付分支构造纪律见 `docs/release-runbook.md`（#41 重基线后验收 A1–A6 全绿；第 2 步"移动交付分支
  指针"是发布动作，未经明确指示不执行）。

**缺口**：契约文档化（错误码/幂等语义/回调 vs 轮询的选型结论）、50/批上限是否够用、
与内部平台团队达成的集成方案。**这些是外部协商项，不是待写的代码。**

**重启条件**：与内部平台团队开会定下回调方式与超时容忍度之后，把结论写成可判假的实现 issue
（大概率是"补幂等键 + 回调重试"这一类，而不是"做 API"）。

## 6.1 按 commit 取精确 diff 的取数通道（原 #52 AC1 · 2026-10-03 调研结论）

**意图**：复盘对"代码变更"的全部分析应基于**修复提交粒度**的 diff，而不是分支聚合 diff
（#52 实测 900004：真实修复 3 插入 1 删除，链路拿到 -1573/+0 的整文件假删除，
导致本来正确的"编码错误"结论被复审闸门以"证据不足"撤销）。

**调研结论（2026-10-03，实查 `docs/内部平台API/` 四份现存契约）**：**本批契约不提供该能力。**

| 接口 | 能力 | 为什么不够 |
|---|---|---|
| `task-branch/{taskNo}/changes/content` | 分支聚合 diff | 请求体只有 `{"withContent": bool}`，**无 commitId 参数** |
| `task-branch/{taskNo}/commit-range` | 仅返回 `headCommitId`(分支创建点) / `lastCommitId`(分支最新点) + repo/branch 元数据 | **无 commit 列表、无 parent**，拼不出 `parent..commit` 单提交 diff |
| `task-branch/repo-commit-range` | 同类边界信息 | 同上 |
| `task/{taskNo}/change-file` | 变更文件清单 | 无 diff 内容 |

内部平台 UI「提交记录」页能渲染出 4 行 diff ⇒ 该数据**在服务端存在但未开放到本批 API**。

**当前基础（实测）**：`src/api/client.py` 的 `get_commit_diff` 是废弃桩；`get_commits()` 唯一取数
入口仍是分支聚合接口。本批已让**证据链诚实化**（#52 AC2/AC3：假删除不再静默入库，
产物显式标注 `diff_scope: "branch-aggregate <head>..<last>"` 与 `diff_unreliable: true`），
但**没有**解决"拿不到精确 diff"本身。

**缺口**：按 commit 取 diff 的接口开放（或 UI 那套数据的服务端能力开放给 API）。

**重启条件**：内部平台团队开放"按 commit/commit-range 取单提交 diff"的接口后，改造 `get_commits()`
或实现 `get_commit_diff()`，并补一条"修复行必须出现在 `diff_stats`"的锁面测试
（判据见 #52 AC1/AC4）。在此之前，任何"精确复盘代码变更"的说法都要先看产物里的 `diff_scope`。

## 7. 面板上仍开着的特性/能力条目（不要重复登记）

| issue | 为什么不关 |
|---|---|
| ~~#1 有效 `DEVCLOUD_TOKEN`~~ | **✅ 2026-12-09 解锁**：令牌就位后 `get_task(900001)` 直接成功。途中修正一处易用性缺陷——平台导出脚本用的变量名是 `DEVCLOUD_API_TOKEN`，而配置层只认 `DEVCLOUD_TOKEN` / `DEVCLOUD_ACCESS_TOKEN`，导致"配了却仍 401 且报错不提变量名"（判据 `tests/config/test_manager.py::TestDevcloudTokenAliases`） |
| ~~#2 端到端冒烟（真实数据）~~ | **✅ 2026-12-10 实测通过**。见下方「真实数据验收记录」。CI 的 `smoke` job 仍是**离线**冒烟（合成 fixture、假 urId），两者互补而非替代 |
| #3 ~ #6 人工验收 | **仍未执行**——真实数据能跑通不等于业务结论经人确认过；关单等于谎称已验收 |
| #17 复发检测引擎 | 出口已可用（`d1f491a`：修路由遮蔽、事件循环阻塞、静默退化），但算法级缺陷未清 → #38 |
| #18 Streamlit UI 缺口 | 原四条 AC 实测为"1 达成 / 3 未达成"，已把标题与正文**收窄**成剩余三条。三条缺口**均已落地**：**聚类散点图接线（#43）于 2026-10-02 完成**（`ClusterScatterVisualizer` 进 `src/ui/`，带 `on_select` 联动与 UI 层锁面测试）；**文本搜索与报告预览/下载于 0.8.0 完成**（`feat(#18)`，`CHANGELOG.md:197`）——实测 `src/ui/streamlit_app.py:668` 文本搜索框（纯数字按 urId 精确匹配）、`:1045` 报告预览 expander、`:1062` `st.download_button`，且新增 `src/report/single_render.py` 作为 CLI 与 UI 的同源渲染链。⚠️ **本行此前写"剩两条仍开"是文档漂移**（代码已实现而文档未同步，2026-10-16 实测更正）。面板上 #18 的 open 状态应在人工复核 UI 后按面板纪律关单 |
| #26 skill 封装分发 | 用户明确要求保留为 issue；决策与预研事实已写在其正文 |
| #27 之后的编号段 | 工程债与缺陷账，本仓库当前主要工作量；**本表故意不写上界**，新立的债直接落在这里 |

### 真实数据验收记录（#1 / #2，2026-12-09 ~ 12-10）

**环境**：真实内部平台令牌 + 平台网关的 LLM/embedding（同一把密钥可服务两者，实测
同一 key 调 `/chat/completions` 返回 200）。

**跑通的链路**（全部真实数据，无合成 fixture）：

| 步骤 | 结果 |
|---|---|
| `fetch single 900001` | 成功入缓存 |
| `fetch batch -t 900001,900003,900002` | **3/3 成功**；其中 900003 未关联代码分支，按"无代码变更"降级继续而非失败 |
| `analyze single 900001` | 标签「编码环节, 设计环节」、**3 条根因**、**3 条改进建议**、规范违规命中 `JAVA-0083` |
| `analyze batch --no-cluster` | **3 个任务全部落库**，各自 2~3 条根因 + 1~3 条改进建议 |
| `analyze batch --cluster` | 聚类 0 / 噪声 3——3 张单业务上不相关且样本量过小，**符合预期**，不是缺陷 |
| `report generate`（3 张单，markdown） | 349 / 238 / 219 行，各 7~11 章节，均为正式报告而非 `basic_report` |
| `report generate --format excel` | 三 sheet；「图表数据」含真实计数（`related=5, violated=3`） |

**根因质量抽样**（900001，reconnection 复装换卡类型）：结合故障描述与代码 diff
反推出"点击 Next 再 Back 时卡类型状态被重置为 Physical SIM Card"的具体缺陷，
并列出三条证据（故障描述原文、接口改父类的语义、diff 删除了 `check4SimCard` 等私有方法）。
**这是"读起来像人写的"还是"真的说对了"，需要业务方人工确认（#3~#6 仍未做）。**

**途中排除的一个疑似缺陷**：曾观察到 `analysis` 表为空，一度怀疑 `analyze batch --cluster`
清空单任务结果。逐项复现后**未能重现**——`fetch`（含 `-f`）与 `analyze batch --cluster`
跑完 analysis 行数都不变；单跑 `analyze single` 落库正常（8 个键）。按"宁可不可测量，
也不给自信的错误方向"处理：**不修、不登记为缺陷**，只记下这次排查过的假设，
下次真的复发时先看这里。

**仍未验证**：批量规模 >3 的稳定性、超长 diff 的截断行为、令牌过期后的降级提示。

## 8. 2026-10-01 接手批次留下的**未定位**缺陷（可判假，勿当成"已修"）

### 8.1 `tests/test_gate8_secret_gate.py::test_staged_secret_blocks_commit` 偶发失败

**现象（本机实测，3 次全量）**：1 次 `1 failed / 2294 passed`，2 次 `2295 passed`；同一测试
**单跑 12 次全绿**、`-k` 组合 52 条全绿。失败时断言的正是"暂存真·高熵密钥必须 BLOCK"，
而实际输出是 `✅ PASSED - No secrets detected.`。

**已排除的假设**（都实测过，不是推断）：
- **不是本次改动引入**：本批未触及 `githooks/gate-8.sh`、`.gitleaks.toml` 或该测试文件
  （`git log -1 -- tests/test_gate8_secret_gate.py` 指向 `deb6d1f`，在本批之前）。
- **不是密钥取值问题**：`secrets.token_urlsafe(40)` 实测 2000 次**零次**含 `+`/`/`
  （它是 URL-safe base64），25 个真值过 gitleaks **0 miss**。
- **不是"临时仓库没有 HEAD"**：手工复刻 fixture（`git init` 后不给初始提交）10 次
  **全部 EXIT=1 正确 BLOCK**。
- **不是并行**：未装 pytest-xdist，`addopts` 无 `-n`，串行执行。
- **不是 `.gitleaks.toml` allowlist**：allowlist 的 9 条 paths + 3 条 regexes 都不覆盖该探针。

**剩余怀疑方向（未验证）**：`_run_gate` 用 `subprocess.run` 起外部 bash + `gitleaks` 进程，
并在 `cwd` 与 `GITLEAKS_REPORT_PATH` 之间传参；疑与 `tmp_path` 清理（本机 safe-delete 守卫
会杀 `count>=50` 的批量删除）或 gitleaks 进程时序有关。**重启条件**：再次出现全量偶发失败时，
先用 `--basetemp=<仓内目录>` 排除宿主守卫，再抓失败当次的 `result.stdout` 全量输出
（该测试的断言信息里已经带了 STDOUT，直接看即可）。

### 8.2 🔴 `xp-gate check-alignment` 静默失败**在 v0.20.0 复发**（#57 上游回退，2026-10-16 实测）

**现象（本机实测，可复现）**：`tests/test_gate_alignment_cli.py` 的两条锁面测试**同时判红**
（v0.5.1 记录的状态是"1 passed 1 skipped"，`CHANGELOG.md:363`）：

```
$ xp-gate check-alignment --spec ./no-such-spec.yaml --output ./out.json
EXIT=0            # 且零输出、报告未产出
```

即 #57 描述的三连（"给了 `--output` 却没写出文件""`tsx` 起不来""specPath 解析失败"
三者与成功同外观）**在上游重新成立**。`tests/test_gate_alignment_cli.py` 正确地报了红
—— 它锁的就是 CLI 行为契约，**不要改测试掩盖**。

**根因（已定位到行）**：v0.20.0 的 `bin/xp-gate.js:49-65` 退回 `npx tsx -e "<多行脚本>"`
内联形态，而 #57 修复记录（该测试模块 docstring）明确把"经 cmd.exe 引号地狱 ⇒ 静默 exit 0"
列为根因③、要求**改写临时 `.mts`**。实测该包内 `git grep "\.mts\|tmpdir\|tempFile"` 于
`bin/xp-gate.js` **0 命中** ⇒ 修复已从包里消失（v0.19.x → v0.20.0 回退）。

**影响面（不是"测试红了而已"）**：
- 本机 pre-push / pre-commit 链路**不依赖**它 —— 仓库侧已有 fail-closed 补偿
  `scripts/check_alignment_evidence.py`（接在 `githooks/sprint-gate.sh:143` 的 Gate MS Check 4），
  它独立核对报告存在 / 属于当前规范 / head_commit 在当前线上 / `alignment_status=PASS`。
- CI **不受影响**：`xp-gate` CLI 不是仓库依赖（`pyproject.toml` 无声明）、CI `setup-env` 不装 npm 包
  ⇒ `shutil.which("xp-gate")` 为 `None` ⇒ 两条测试 **skip**（skip 在 CI 算绿）。
- 真正风险是**人工用 `xp-gate check-alignment` 时拿到假绿**：退出码 0、零输出、无报告，
  与"对齐通过"外观完全一致。

**为什么不在仓库内修**：修复本体在 npm 包（仓库外）。仓库侧可判假的那一半已由上述脚本承担。

**重启条件**：① 上游发布含 tempfile 写法的版本后，重跑两条锁面测试应转绿（判据命令
`pytest tests/test_gate_alignment_cli.py -q`，宿主无 CLI 时按设计 skip）；
② 若长期不修，考虑把"本机 xp-gate 版本 + 该 CLI 行为"纳入 `xp-gate doctor` 类自检，
但**不要在仓库里重写一份 alignment 实现**（那是同族重复实现，见 §10 的形态）。

**⚠️ 第二个上游打包缺陷（同批实测）**：`~/.config/xp-gate/hooks/pre-commit:240` source
`lib/python-test-selection.sh`（#399 的智能测试选择库），但该文件**在 npm 包内不存在**
（实测包内 `hooks/lib/` 只有 6 份，缺 `python-test-selection.sh` / `coverage-total.sh` /
`python-incremental-typecheck.sh`；本机 `~/.config/xp-gate/hooks/lib/` 有 8 份、仍缺前者）。
后果：每次跑 pre-commit 都在 stderr 打
`line 240: .../lib/python-test-selection.sh: No such file or directory`，
且 `select_python_test_strategy`（`pre-commit:2422`）**调用时没有 `|| true` 兜底**，
`PY_STRATEGY` 落空串 ⇒ 测试选择降级（本机实测未阻断提交，但门禁行为与设计意图不一致）。

### 8.3 🟠 Delphi 走查席位模型与用户意图**脱节近两周**（2026-10-16 用户发现并更正）

**现象**：用户核对 2026-10-16 那次 code-walkthrough 的产物时发现，三个专家席位实际调用的
是**网关云端**模型（`g-deepseek-v4-pro` / `doubao-seed-2.0-pro` / `g-qwen3.7-plus`），
而用户意图是**三个本地 Flash**（千问 3.8 Flash / DeepSeek Flash / 千问 3.8 27B）。

**根因**：`.delphi-config.json` 是**本机文件**（`.gitignore` 覆盖，仓库内无第二份），
由 2026-10-02 20:33 的上一轮 agent（qoder/workbuddy 时期）写入云端三模型。
此后**没有任何机制比对"配置里的模型"与"用户想要的模型"** —— 走查脚本本身只校验
"三个 distinct model"这条**结构**不变量（`validateDistinctModels`），
对"选哪些模型"完全中立。实测 2026-10-03 的历史产物（`.delphi-expert-r3-architecture.json`）
`requested_model = g-deepseek-v4-pro` ⇒ 偏差**至少自 10-03 起持续**，本次只是被用户看见。

**为什么危险（不是"选错模型"这么轻）**：Gate MW 是**推送前唯一的人工智能评审闸门**，
它放行的 12 个提交会直达 `origin/master`。用**非用户指定**的席位跑，等于
"用别人挑的评委出具放行结论"——即便结论内容合理，**授权链也是断的**。
本次三份 R1 结论（云端席位）与更正后三份 R1 结论（本地席位）恰好在 verdict 上一致
（都是 APPROVED、零 Critical），但这**不能**用来论证"用错模型无所谓"：
正确性不是本次要证明的东西，**"谁批准"才是**。

**处置（已完成）**：`.delphi-config.json` 三个席位改为
`local-qwen3.8-flash` / `local-deepseek-v4-flash` / `local-qwen3.8-27b`
（用户确认仍走同一 example_platform 网关）。实测网关解析为
`Qwen3_8-flash-next` / `DeepSeek-V4-Flash-0731` / `Qwen3_8-27B`，三者互异，
满足 distinct-model 硬不变量。用错模型生成的那份证据**已作废并重跑**。

**防复发（重启条件）**：现状是"配置正确靠人记得"。可判假的加固方向：
① 在 `.delphi-config.json` 里加 `expected_resolved_models` 断言，脚本解析后比对，
不一致即拒（把"用户意图"变成**可判假的结构**，而不是注释）；
② 在走查产物里**落盘 `resolved_model`**（现已落盘）并让 pre-push 回显三个 resolved 名，
使"用的是哪三个"在推送那一刻**可见**，不必事后翻 JSON。
在此之前，**每次走查前必须显式确认席位模型**，不得默认沿用上一次的配置。

## 9. 统计图表与可解释性归因（#60 删除后的重启条件 · 2026-10-06）

2026-10-06 处置零读者存量账时删了两块"实现完整、测试齐全、生产无人调用"的能力面。
本节按面板纪律登记**重启条件**，并写清"当前代码已具备什么"，避免下次误判成零起点或重复造轮子。

### 9.1 统计图表（原 `src/visualization/charts.py`，9 个公开符号）

**当前代码已具备什么（实测）**：
- 报告侧的**图表数据容器**在产：`ChartData`（`src/report/generator.py:83-96`）与
  `ReportData.charts`（同文件 `:126`），序列化口径 `:136`。
- 两个**渲染消费面**都已写好并等着数据：HTML 模板分支 `:1208-1211` / `:1271-1273`，
  Excel 的"图表数据" sheet `:1123-1136`。
- 散点图不在此列，它一直在产：`src/visualization/cluster_scatter.py`（UMAP+Plotly），
  UI 接线在 `src/ui/streamlit_app.py:293`。

**真缺口不是"没有绘图代码"，而是"没有产出图表数据的环节"**：`git grep charts -- src` 的
18 处命中除那条字段声明外**全是读取**，没有任何赋值方 ⇒ `ReportData.charts` 恒为空，
Excel 那份 sheet 永远打印"暂无图表数据"。被删的 `charts.py` 正是补不上这个缺口的方向
（它造的是图片，而报告面要的是数据）。

**重启条件**：补**一个**生产者——把 `ClusterResult` 折叠成 `ChartData`（候选：簇规模分布、
标签 Top-N、规范冲突计数），接在报告 payload 组装处。一处补齐即 HTML/Excel 两个面同时活；
**不要再建 `charts.py` 式的绘图库**。

**✅ 2026-12-09 已落地（单故障报告的图表产出）**：`src/report/single_render.py` 的
`_excel_charts` 成为 `ReportData.charts` 的**首个赋值方**，按 `_CHART_SPECS` 生成三张图：

| 图表 | 数据来源 | 口径 |
|---|---|---|
| 规范匹配分布 | `standard_matches[*].relation` | 按 violated / related 计数 |
| 根因类别分布 | `root_causes[*].cause_type` | 按类别计数 |
| 改进建议优先级 | `improvements[*].priority` | 按高/中/低计数 |

**每条判据都是"某一列的分组计数"**——不做加权、不做评分、不引入新指标，因此可逐条核对。
空字段不出图（Excel 里 0/0 的图比没有图更容易被误读成"统计为 0"）。

判据：`tests/report/test_excel_export_wiring.py::TestChartsProduction`（6 项），
其中一条端到端断言「图表数据 sheet 不再含"暂无图表数据"」。

**✅ 2026-12-10 HTML 渲染面已接**：`single.html.j2` 新增「统计图表」段，
与 Excel / JSON **同源**（都读 `_excel_charts` 的计数），并同步进 TOC
（`_NAV_ITEMS` + `_toc_visible` 两处，目录与模板同源是本仓库的既有契约）。

**渲染方式：纯 CSS 条形图，无 JS、无外部依赖**。理由不是省事——报告会被**转发**，
`generator.py` 自己的注释里写着"被转发的 HTML 里没人会去翻手册"；引 CDN 会让收件人
打开时看到空白。条形宽度是渲染期派生值（`_charts_for_html` 只给 HTML 补 `percent`），
**不写进 JSON**——那会让下游看到一份既非原始计数、又非稳定口径的冗余字段。

判据：`tests/report/test_excel_export_wiring.py::TestHtmlChartRendering` /
`TestBarPercents`（11 项），其中一条断言"HTML 里不得出现 `<script>` 或 http(s) 外链"。

⚠️ 落地时踩到一个真实缺陷并已修：首版把图表段插进了 `{% if root_causes %}` **内部**，
于是**没有根因的分析看不到图表**——正是最需要看分布的场景。

### 9.2 可解释性归因（原 `src/analysis/explainability.py`，616 行 SHAP/plotly）

**当前代码已具备什么（实测）**：
- 向量通道在产：`src/embedding/generator.py` → `ClusterAnalyzer.fit_predict(embeddings)`
  （`src/clustering/analyzer.py:24`）→ `ClusterResult`；降维结果模型 `src/clustering/models.py:16`。
- plotly 仍在依赖里（散点图在用）。

**当时为什么恒走降级分支**（不是"再装一下就好"）：
1. `shap` / `matplotlib` **本机与 CI 均未安装**（`[explain]` extra 已随本模块一并删除，
   这是 **#44 路线 1 的改判**——当时保留 extra 的前提是"有真实调用点"，实测不成立）；
2. 全仓**没有特征矩阵**：`git grep "Tfidf\|feature_matrix\|Vectorizer" -- src` **0 命中**。
   SHAP 需要逐维可解释的特征，而现在是稠密 embedding；
3. **没有任何 CLI/API 入口可达**——即使前两条成立也调不到。

**重启条件**：先回答"归因的输入是什么"。两条可行路线——① 引入词表通道（TF-IDF 或簇内代表词），
② 干脆放弃 SHAP，改用不需要它的归因形态（簇内标签共现 / 关键词贡献度）。任一路线都必须
同时补一个真实调用点（CLI 或 API 端点），否则又会长成下一个零读者模块。恢复 `shap` 依赖属
新增依赖面，需重新走 #44 那类裁定。

## 10. 零读者清面第二批（#65 删除的五簇 · 2026-10-08）

扫描器的读者判定从"AST **名字 token** 撞上了"改成"**可归因证据**"（import 语句解析 /
唯一定义面 / 进程入口三轨，判据与夹具见 `tests/test_zero_reader_assets.py::TestBlindSpotFixes`）
之后，实测暴露 5 簇从未被 `src/` 使用的实现。按 #60 先例全删（用户裁定），处置史在
`CHANGELOG.md` 与 `scripts/delivery_policy.py` 的 `MAINLINE_DELETED` 面。本节按面板纪律写
"当前代码已具备什么（`file:line` 实测）"与"重启条件"。

### 10.1 LLM 增强分析（原 `src/analysis/enhanced_llm_analyzer.py`，205 行）

**当前代码已具备什么（实测）**：在产的 LLM 分析链路是 `src/analyzer/` ——标签生成
`src/analyzer/labeling/generator.py:63` `LabelGenerator`、根因推理
`src/analyzer/reasoning/generator.py:86` `RootCauseAnalyzer`、客户端工厂
`src/analyzer/llm_provider.py:171` `create_llm_provider()`（出站 fail-closed 在 `:19-23`）。

**重启条件**：需要"更强的单次分析"时，扩 `src/analyzer/` 那三处并接进
`src/analyzer/pipeline.py`，**不要再建第二个 analyzer 类**——两块形状相同、只有一块被调用的
形态（`ClusterResult` 那对 `src/analysis/clustering.py` / `src/clustering/analyzer.py` 是 #60 的同款）
正是本簇过去藏身的样子。

### 10.2 国际化（原 `src/i18n/`，370 行 + 15 条测试）

**当前代码已具备什么（实测）**：**零**。全部面向用户的文本直接以中文写在
`src/cli/`、`src/api/`、`src/report/templates/*.j2` 与 `src/ui/streamlit_app.py` 里；
`AppConfig` 没有 `language`/`locale` 字段，环境变量面也没有。

**重启条件**：先回答两个问题——①目标语言集合与判定来源（请求头？配置？用户会话？），
②谁负责翻译（人工词表还是 LLM）。定不出来就别开工：翻译层一旦存在，`src/report/` 与
`src/ui/` 的每一条字面串都成债，而"建个 translations 字典"这种半成品正是本簇活了三年的原因。

### 10.3 增强规则引擎（原 `src/rules/{engine_enhanced,advanced_models,condition_evaluator}.py`，686 行）

**当前代码已具备什么（实测）**：规则装载**唯一入口** `src/rules/engine.py:213` `RulesEngine`
——内置规则事实源是 `BUILTIN_RULES` 常量，`AppConfig.rules`（`builtin_enabled` / `custom_paths`）
自 #36 起在构造时被真正读取。**不要加第二条装载路径。**

**当时为什么没被扫出来**：这三个文件在**簇内互相 import**（`engine_enhanced` 引
`advanced_models` 与 `condition_evaluator`），旧口径的 token 匹配把簇内的自引用算成了读者；
`watchdog` 热重载的唯一调用点也在 `engine_enhanced.py` 里 ⇒ `[rules-watch]` extra 随簇退场。

**重启条件**：条件表达式求值（`condition_evaluator` 想做的那件事）只在"规则需要跨字段比较"
时才值得复活，届时应作为 `RulesEngine` 内部的一个求值后端接进去，并同步补 `AppConfig` 开关；
新增可选依赖走 #44 路线裁定。

### 10.4 Prompt 注入防护（原 `src/security/` 整包：`prompt_guard.py` 193 行 + `__init__.py`）

**当前代码已具备什么（实测）**：入站防护面是**认证与限流**（`src/api/middleware.py`）+
配置校验（`src/config/validator.py`）；**没有**任何 prompt 文本层的检测。出站侧唯一咽喉是
`src/analyzer/llm_provider.py:124`（构造 `messages=[...]` 处）。

**为什么删而不是接线**：它的正则全是通用攻击模式（`<system>`、`debug mode`、`you are now`…），
**从未对内部平台真实故障载荷标定过**——内部工单里出现 `<system>` 这类 XML 片段、"调试模式"字样
是常态，接到链路上第一反应会是误报风暴；而它没有任何调用点，等于"检测能力"只存在于名字里。

**重启条件**：① 先拿脱敏样本标定 FP/TP（`sample_data/` + `output-sanitized/`），给出可判假的
阈值；② 接线点必须是 `llm_provider` 的那一处构造（检测结论写进 `DegradationNote`，#32 的形态），
而不是再开一个"人人可调但没人调"的安全包。

### 10.5 根因可落地性验证（原 `src/analysis/root_cause_validator.py` 367 行 +
`src/core/models.py` 的 `RootCauseValidation`/`LLMAnalysisResult`）

这是 v4 设计稿（`docs/任务名/DESIGN_..._v4.md`）留下的"实现—模型—容器"三件套：三者齐全、
互相引用、**没有一个入口调用**。处置与重启条件见本文 **§1**（该能力仍在册，P1）。

