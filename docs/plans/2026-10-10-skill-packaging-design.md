# 设计文档 v2.1：单故障复盘 skill 收口（issue #26）—— 增量设计

- **日期**: 2026-10-10（v2.1：吸收 R2 Round 2 架构专家 2 个 critical（check 形态/CI tests/ui 收集）与全锁面清单补全；v2 基于 HEAD `e0fb9c5` 重写；v1 基于 2026-09-14 预研快照，已废弃）
- **Sprint**: sprint-20261010-54（branch sprint/2026-10-10-01）
- **输入**: CONTEXT.md、issue #26 已拍板决策、R1 需求评审 2 轮、R2 Round 1 三专家设计评审（架构/技术/可行性）

## 0. 现状对账（v1 → v2 重写的根本原因）

issue #26 的实现面已在先前 sprint（sprint-20261003-43 等，commit `4c37c30`/`ed3d0ef`/`5d595a1`）大部分落地，v1 设计引用的 2026-09-14 预研快照已过期：

| v1 假设（已过期） | 当前 HEAD 事实 |
|---|---|
| 单任务 JSON/HTML 仅 5 字段，需新建聚合模块 full_single.py | `build_single_report_payload`（generator.py）已是四格式共用唯一完整载荷，含 violations/code_change_analysis/standard_matches/conclusion_review/delphi_review/degradations |
| 需新建 src/cli/skill_entry.py + `fault-review` 入口 | `src/cli/review_entry.py` + console script `fault-review-single`（pyproject）+ `src/cli/skill_profile.yaml` 已发布（v0.5.0），含 preflight/退出码/降级注记 |
| `src/analysis/__init__.py:3` eager re-export 需 PEP 562 懒加载 | 已随 #60 整体删除（clustering.py 零读者删除），import 链已达标，无对象可改 |
| langchain 需删 / sklearn 未声明 | langchain 已删净；sklearn 已在 `[clustering]` extra 显式声明（pyproject.toml:76） |
| 需新增 `LLM_PROVIDER=example_platform` provider preset | **与 #28 裁决冲突**：LLMConfig 已刻意删除 provider 字段（"少一个能骗人的配置面比留着更诚实"），create_llm_provider 只认 base_url |
| 退出码 0/1 | 已实现 0/1/2/3（2=配置/凭据/规范库前置失败，3=渲染缺失），SKILL.md 已锁定 |
| AC3 需新建依赖守卫 | `tests/test_dependency_hygiene.py` 已锁：子进程 sys.modules 断言 + `[clustering]` 恰好重四 + dev 自引用 |

**v1 保留且仍成立的部分**：方案 A 方向（同仓库独立入口 + extras 分层 + 零分析逻辑复制）、AC1-AC5 程序化验收口径、fail-fast/无素材标注/降级语义、SKILL.md 消费侧契约——均与已落地实现同向，v2 转为「对齐 + 增量补全」。

## 1. 真实剩余增量（本 sprint 全部工作量）

### REQ-1 命令名迁移：`fault-review-single` → `fault-review`（用户已拍板）

- pyproject `[project.scripts]`：`fault-review = "src.cli.review_entry:app"`（app 对象不变，仅改脚本名）；`fault-review-single` 保留一个过渡版本作 deprecated 别名（同一入口对象），并在 `--help` 与手册标注"将在下个大版本移除"（移除动作登记独立 issue 追踪）
- review_entry.py 内 `typer.Typer(name=...)` 与 docstring 同步改为 fault-review（`--help` 显示新名）
- 同步锁面（全量清单）：
  - `tests/test_review_entry.py`（顶层调用契约不变：`fault-review <单号>` 单命令直呼）
  - `tests/test_skill_docs_sync.py`（含 `test_entry_point_name_matches_script`）
  - `tests/test_dependency_hygiene.py::test_review_single_entry_point_is_registered`（别名保留期仍绿；别名移除时同步改）
  - `skills/fault-review-single/` 目录改名 `skills/fault-review/`，SKILL.md/使用说明内命令名全量替换
  - `src/core/models.py:380`、`scripts/gen_sample_fixtures.py:83` 的 docstring/注释中旧路径引用（改名后悬空）
  - `src/cli/skill_profile.yaml` 头注释中的旧命令名
  - `docs/DEPLOYMENT.md`、`AGENTS.md`、CHANGELOG
- **零逻辑改动**：review_entry.py 的实现（preflight/formats/PipelineConfig 复用）不动

### REQ-2 extras 命名对账：`[clustering]` → `[batch]`，新增 `[ui]`（用户已拍板 base/batch/ui）

- pyproject：`[project.optional-dependencies]` 中 `clustering` 改名 `batch`（四个重依赖 sentence-transformers/hdbscan/scikit-learn/umap-learn 原样保留，版本区间不动）；新增 `ui = ["streamlit>=...", "plotly>=..."]`（自 dev 迁出）
- **dev 同时自引用 `[batch]` 与 `[ui]`**：`fault-review-analyzer[batch]` + `fault-review-analyzer[ui]` 两条并列——CI `pip install -e ".[dev]"` 后 tests/ui/ 的顶层 `from streamlit.testing.v1 import AppTest` 收集不破（架构专家 R2 critical ②）
- **不建 `[base]` extra**（PEP 621 核心依赖即 base，空壳会漂移）
- 同步锁面（全量清单）：
  - `tests/test_dependency_hygiene.py`（extra 名断言 + dev 自引用断言）
  - `tests/test_skill_docs_sync.py::TestDependencyFaceClaimsAreTrue`（直接读 `optional-dependencies["clustering"]`，改名后 KeyError）
  - **用户可见提示面**（架构专家 R3 附带条件）：`src/ui/streamlit_app.py:358/383` 硬编码 `[clustering]` 提示串（改名后成"照敲必然失败"的假安装指令，且配套锁 tests/ui/test_cluster_scatter_wiring.py:186 自造 error 不会变红——silent 漂移，必须显式同步）；`src/utils/optional_deps.py:44` 默认 `extra="clustering"` 改 "batch"（有 TestExtraNamesInHintsAreDeclared 门禁兜底，改漏必红）
  - `.github/actions/setup-env` + `.github/workflows/ci.yml` 安装命令（`pip install -e '.[dev]'` 语义经自引用保持）
  - `README`/使用说明中的安装命令**及正文散文处的 `[clustering]` 提及**（如使用说明 :426/:531）、CHANGELOG 破坏性变更条目 + version bump
- 兼容性说明：内部工具早期用户少，extra 改名在 CHANGELOG 声明即可，不做 `[clustering]` 兼容别名（避免两套语义重叠的 extra 长期并存——专家 B 意见采纳）

### REQ-3 stage_status 元信息（v1 §3.2 唯一真增量）

- `PipelineResult` 新增 `stage_status: dict[str, str]` 字段，枚举 `success | no_material | degraded | failed`
- **阶段与 run_single 实际步骤对齐**（架构专家 R2 minor）：六阶段 = `fetch / preprocess(含图片证据) / rules(规则初筛 _apply_rule_checks) / code_change / analysis(LLM 标签+根因 + improvements 生成) / delphi_review(结论域+违规域两处复审) / standards_match`——七键；improvements 归入 analysis，两处 Delphi 合并为 delphi_review 一键
- **采集点**：`run_single` 内每个 Handler 调用边界 + 异常分支；**辅助阶段（rules/code_change/standards_match，及 delphi_review 可选降级）异常在边界局部捕获只记 failed，不得冒泡至 pipeline.py:442 顶层兜底**（否则 exit 1 不落盘——技术专家 R2 major；验收显式断言"辅助阶段抛异常仍 exit 0 且产物带标注"）
- **delphi_review 聚合规则**（技术专家 R2 major）：结论域/违规域两处复审独立取态后合成——任一 failed → failed；均 no_material → no_material；任一 degraded → degraded；否则 success
- no_material 与既有 `DegradationNote` 互补（stage_status=机器可判 enum 供 Agent；degradations=人读注记），不重复
- 进 `build_single_report_payload`（唯一载荷），JSON/HTML 同源携带；HTML 各章节头显示对应阶段状态徽标
- **同步进 #67 写侧 analysis_payload**（`_ANALYSIS_PAYLOAD_RESULT_FIELDS` + 读侧 `_ANALYSIS_FIELDS`），保持"同一执行单一口径"，report generate 读侧与单故障产物不漂移（架构专家 R2 minor）
- **锁面**：`tests/test_skill_docs_sync.py::test_section_table_equals_payload_keys`（§5.1 键表与载荷顶层键完全相等断言）——载荷加 stage_status 键必须同步使用说明 §5.1 键表与 SKILL.md 产物键清单；**另**（架构专家 R3）：`tests/report/test_output_surface.py::SINGLE_PAYLOAD_KEYS`（载荷顶层键精确等值锁）、`tests/analyzer/test_analysis_payload.py::test_full_result_maps_every_result_side_field`（读侧字段映射 fixture 补键）、`tests/test_snapshots.py`（HTML 徽标 + JSON 新键改快照基线需重生）；HTML 徽标在渲染测试补轻量断言（技术专家 R3 minor）；schema 断言测试锁定（AC2）
- 部分产物语义（并入既有退出码表）：fetch/analysis 必需阶段失败 → 既有 exit 1/2 路径，不落盘产物；辅助阶段 failed → 产物照出 + stage_status 标注 + exit 0

### REQ-4 自检能力：独立 console script `fault-review-check`（不挂 review app 子命令）

- **形态裁定**（架构专家 R2 critical ①）：当前 review app 只有一个命令，`fault-review <单号>` 依赖 typer 单命令直呼形态；若追加 `@app.command() check` 会强制翻转为命令组、破坏顶层契约与 REQ-1。故 check 实现为**独立 console script**：`fault-review-check = "src.cli.review_check:app"`（新小模块，仅自检逻辑，与 review 零耦合）
- 检测项：① DEVCLOUD_TOKEN 可拉数（轻量 API 探测，端点与限频在实现切片定）② LLM 端点可连通（配了 API_KEY 才探测）③ 嵌入服务探测**失败仅警告不阻断**
- 退出码：全部必需项通过=0；任一必需项失败=2（复用既有"前置失败"语义）；机器可读行输出并**区分凭据类/连通类子因**（架构专家 R2 minor），如 `ok token 凭据有效` / `FAIL llm-connect 连通失败(端点不可达)`
- 探测超时 10s（常量），内网不可达给出排查指引
- **锁面**：pyproject scripts 注册断言（hygiene 或 docs_sync 测试）；REQ-6 手册补 check 小节（否则 `test_manual_covers_every_entry_flag` 红——check 为独立入口不在该锁内，但手册仍须覆盖）

### REQ-5 example_platform 预设（不恢复 LLM_PROVIDER）

- 实现载体：`src/cli/skill_profile.yaml` 内 `llm.base_url` 写入公司默认端点作为**缺省档**；env `LLM_BASE_URL` 未设时用它，显式设置时覆盖（复用既有 env > profile > default 解析顺序——manager.py 已支持 profile 缺省档，零新机制）
- 模型名约定 `local_` 前缀写入手册（凭据小节），不进代码
- 设计显式引用 #28 裁决：不恢复 provider 字段——base_url 直填，预设只是"档案里带默认值"（专家 B 意见采纳）
- **skill_profile.yaml 头注释同步改写**：原文"base_url 与 key 全部来自环境变量、写进本文件会被提交并打进 wheel"改为"key 永不落档；base_url 为内网缺省值（非凭据，可随 wheel 分发），env 可覆盖"——消除文件自述与实现的矛盾（技术/可行性专家 R2 意见）
- **锁面**：`tests/test_skill_docs_sync.py::test_skill_profile_snippet_matches_shipped_file`（使用说明 §7.1 内联片段与随包文件逐字一致）——REQ-6 同步 §7.1
- AC 断言：`LLM_BASE_URL` 未设 + example_platform 档 → create_llm_provider 收到公司端点；设 env 后被覆盖

### REQ-6 手册补全（`skills/fault-review/使用说明.md`）

在既有 T1-T6 实操手册上补全 R1 评审要求：
- 环境前置：Python ≥3.10、公司内网可达内部平台 API 与 LLM_BASE_URL、pip 可用
- 凭据获取渠道：DEVCLOUD_TOKEN=内部平台个人令牌申请路径；LLM API_KEY=平台管理员下发；EMBEDDING_API_KEY 标注为**可选第三项**（必需=2 项）
- 退出码表 0/1/2/3 全列 + 每个码的排查动作；`fault-review-check` 用法小节（含机器可读输出解读）
- §5.1 产物键表补 `stage_status`（test_section_table_equals_payload_keys 锁面）；§7.1 配置档片段随 skill_profile.yaml 同步
- 安装命令按 REQ-2 新 extras 更新（`[batch]`/`[ui]`）
- 边界声明确认保留："程序结论仅供参考、以人工复盘为准"；产物不含 self-reported confidence（schema 断言白名单同步扩展防误伤）
- 规范库约束保留（wheel 不含 data/，STANDARDS_DATA_DIR 指向或向维护者索取导出）

## 2. 明确不做（对齐已拍板决策与专家意见）

- 不新建 `full_single.py` / `full_single.html.j2`（聚合已有唯一实现）
- 不新建 `skill_entry.py`（复用 review_entry.py 单实现）
- 不恢复 `LLM_PROVIDER` 字段（#28 裁决）
- 不做本地使用埋点（AC5 靠试点群回报，保持零上传面）
- 不做公共 PyPI 发布（内网 git 直装/wheel 分发，手册既有口径）

## 3. 成功标准（AC，程序化验收）

| ID | 标准 | 验证方式 |
|----|------|---------|
| AC1 | 手册含环境前置+凭据渠道+退出码 0-3 表+新 extras 安装命令；新 venv 按手册实操跑通（--basetemp 指仓内规避本机杀软干扰） | 文档评审 + tests/test_skill_docs_sync.py 扩展断言 + 手册实操 |
| AC2 | JSON 含 4 组内容 + stage_status；HTML 对应章节非空 | 既有 payload schema 断言 + 新增 stage_status 断言 |
| AC3 | 依赖集不含 torch/hdbscan/umap/langchain | 既有 tests/test_dependency_hygiene.py（改名后同步）+ 新 venv pip list 断言 |
| AC4 | 手册"仅供参考"边界；产物无 self-reported confidence 字段 | 文档评审 + payload schema 断言 |
| AC5 | （运营验收，本 sprint 外）试点团队回报使用记录 | 人工跟进 |

## 4. 切片建议（供 to-issues）

1. REQ-2 extras 对账（先行：影响 CI 安装链，其他切片的测试都跑在它上面；锁面：hygiene + docs_sync + dev 双自引用）
2. REQ-1 命令名迁移（脚本名 + 锁面全清单含 docstring 悬空引用清理）
3. REQ-3 stage_status（核心代码增量：字段 + 采集点 + 局部异常捕获 + 聚合规则 + 写侧同步 + payload + 断言）
4. REQ-4 fault-review-check 独立脚本（单测 + 退出码 + 注册断言）
5. REQ-5 example_platform 预设 + REQ-6 手册补全（文档/配置密集，合并一个切片）
