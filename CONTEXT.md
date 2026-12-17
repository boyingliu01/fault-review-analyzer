# 项目上下文（CONTEXT.md）

## 项目概况

**fault-review-analyzer**：故障复盘分析程序。输入内部平台故障任务单（+ 关联缺陷/代码变更），输出根因分析报告。六阶段单任务链路：fetch → 预处理/图片证据 → 代码变更 diff 分析 → LLM 标签+根因 → Delphi 复核结论 → 规范匹配 + Delphi 复核违规。批量链路（HDBSCAN 聚类）与本 skill 无关。

- 技术栈：Python ≥3.10（`requires-python`）/ httpx / Typer CLI / Streamlit UI / pytest
- 架构：`src/analyzer/pipeline.py` 已拆为 Orchestrator + Handlers（`src/analyzer/handlers/`：fetch/preprocess/cluster/analyze/report/reuse/review/standards/code_analysis 共 9 个；issue #13，**禁止复制分析逻辑**）
- LLM：OpenAI 兼容 provider（`OpenAILLMProvider` + `LLM_BASE_URL`）；`example_platform`=公司，默认指向公司本地部署大模型（模型名 `local_` 前缀）
- 测试分层：单元层零子进程；子进程/临时 git 仓库归 tests/integration；mock 路径守卫常驻

## 本次需求：issue #26 单故障复盘能力封装为 skill

**背景**：历史复盘结论直接发研发团队无人二次确认；改为在他们动手复盘之前把程序结论作为参考输入，接受度高。最轻分享路径 = 封装"单个故障复盘"能力为 skill。

**已确认决策（2026-09-14 与用户确认，勿重新讨论）**：

| 项 | 决策 |
|---|---|
| 交付形态 | pip CLI 包 + SKILL.md 薄壳：新增独立入口命令（最小依赖集），团队 `pip install` 一次；SKILL.md 描述"输入单号 → 跑命令 → 读产物"，Agent 可自动调用 |
| 输入 | 内部平台任务单号（单个） |
| 输出 | JSON 文件（供 LLM 阅读）+ HTML 文件（供人阅读） |
| 分析链路 | 全保留：Delphi 结论/违规复核、规范匹配（保留向量通道）、图片证据视觉读图、代码变更 diff 分析 |
| 取舍原则 | 复盘准确性是最终目标；LLM 多调用、耗时长可接受——不在研发交付主链路上 |
| 明确不做 | 批量复盘与 HDBSCAN 聚类（skill 只提供单任务能力，弱于主程序可接受）；独立部署+内部平台集成（M3）延后 |
| 模型接入 | 复用 OpenAI 兼容 provider；example_platform 默认公司本地大模型（`local_` 前缀模型名） |
| 凭据 | 每人安装时自行指定：① LLM API_KEY ② DEVCLOUD_ACCESS_TOKEN，两项必须写进使用手册 |

**预研实测事实（2026-09-14，sys.modules 实测，落地直接依赖）**：
1. 单任务链路不需要向量化/聚类；唯一牵连是 `_match_standards` 的 StandardsMatcher 在 `EMBEDDING_API_KEY` 非空时走向量通道，不配则自动退化关键词+LLM
2. `example_platform`/`local_` 全仓 0 命中——需新增默认预设（非新协议适配）
3. 依赖瘦身：langchain/langchain-openai 在 src/ 零引用可直接删；`from src.analyzer import AnalysisPipeline` 拉起 hdbscan+sklearn+numpy+pandas；真实传导边是 `src/analysis/__init__.py:3 from .clustering import ClusteringAnalyzer`（eager re-export）——**修包 __init__ 的 eager re-export，不是 pipeline.py:35**；sklearn 被 clustering.py:10 直接 import 但 pyproject 未声明（靠传递依赖侥幸可用）
4. 现有 ReportFormat.JSON（generator.py:391）与 HTML 分支（:388）只吃 5 参数（task_data/segments/labels/root_causes/suggestions）——不含违规检测、代码变更分析、规范匹配、Delphi 复核，**直接发出去信息比手工 markdown 更少，这是封装核心实做项**
5. 硬前置：DEVCLOUD_ACCESS_TOKEN 有效性（issue #1 记其已过期）

**验收要点（Round 1 需求评审后修订，全量可程序化判定）**：

- AC1: 新团队按手册从零安装：pip install + 填 2 个凭据即可跑通；手册写明环境前置（Python ≥3.10、公司内网可达内部平台 API 与 LLM_BASE_URL）与两类凭据的获取渠道（DEVCLOUD_ACCESS_TOKEN=内部平台个人令牌申请路径；LLM API_KEY=平台管理员下发）
- AC2（字段级断言，取代"内容不少于手工 markdown"的主观比较）: 输入真实任务单号，产出 JSON+HTML；JSON 必含 4 组内容——①原 5 字段（task_data/segments/labels/root_causes/suggestions）②违规检测与复核结果 ③代码变更 diff 分析 ④规范匹配结果 + Delphi 复核结论；并含数据完整性元信息（各阶段成功/无素材/失败状态）；HTML 对应章节存在且非空
- AC3: 依赖集不含 torch/hdbscan/umap/langchain
- AC4: 手册写明"程序结论仅供参考、以人工复盘为准"边界，且不携带 LLM 自评置信度（指单次生成 self-reported confidence 字段；Delphi 复核的过程性指标如轮次/一致性不在排除之列）
- AC5（运营验收，本 sprint 交付物之外）: 试点团队按约定渠道（故障复盘群）回报使用记录与反馈，作为"使用前→复盘前参考"的证据

**失败与降级语义（Round 1 评审补全）**：
- **fail-fast 原则**：凭据失效、单号不存在、无权限、LLM 不可达 → 非零退出码（0=成功产出，1=错误），stderr 给出可定位原因（哪个凭据/哪个阶段/网络），**不产出任何可被误读为结论的空产物**
- **自检子命令**（如 `--check`）：前置校验 DEVCLOUD_ACCESS_TOKEN 可拉数、LLM 端点可连通，供 Agent/人工安装后首次验证
- **无素材 ≠ 无问题**：单号无图片证据/无代码变更/规范库无命中 → 对应阶段在产物中显式标注"无素材"，不静默留空
- **嵌入服务故障**：已配 EMBEDDING_API_KEY 但服务不可达 → 与未配 KEY 同路径降级关键词+LLM，产物中标注降级状态
- **可观测性**：六阶段各阶段完成/降级/跳过输出日志行（不约束耗时，只约束可见性）

**交付边界（Round 1 评审补全）**：
- 代码改动范围：**同仓库改造**——新增 CLI 入口 + 依赖瘦身 + 输出增强；不新建仓库
- 分发渠道：内网 git 直装（`pip install git+<内网仓库地址>`），写入手册；不做公共 PyPI 发布
- 产物落盘：默认输出到 `output/`，支持 `--out` 覆盖；文件名沿用现有单任务命名约定
- 使用者职责：人类使用者触发并核对结论（二次确认责任主体是人），Agent 仅负责按 SKILL.md 调用命令与转交产物

## 用户画像

- skill 使用者：各质量/研发团队成员（非本项目维护者）。环境假设：Python ≥3.10 + pip、公司内网（可达内部平台 API 与 LLM_BASE_URL）、能按手册申请两类凭据
- Agent 使用者：各团队配 LLM agent，读 SKILL.md 自动调用 CLI；产物路径可预测（固定命名约定）供 Agent 读取
- 职责边界：人类触发并核对结论（二次确认责任主体是人），Agent 仅调用命令与转交产物
