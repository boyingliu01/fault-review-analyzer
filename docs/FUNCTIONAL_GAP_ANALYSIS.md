# 功能 GAP 分析报告（Functional Gap Analysis）

**分析日期**: 2026-08-25
**修复完成日期**: 2026-08-26
**分析对象**: Fault Review Analyzer（故障复盘分析工具）
**基线**: `master`（G1-G18 全部修复，见提交历史）
**需求来源**:
- `.sprint-state/specification.yaml` — 《代码变更分析链路补齐方案》
- `.speckit/specify.md` — 《故障复盘分析系统 - 核心流水线》功能规格
- `.speckit/plan.md` + GSTACK CEO Review（26 项改进）
- `.speckit/tasks.md` — 任务分解

---

## 〇、修复状态总览

| 批次 | 缺口 | 提交 | 状态 |
|------|------|------|------|
| 第一批 | G5-G9 | `571d779` | ✅ 已修复并推送 |
| 第二批 | G10-G13 | `221a78a` | ✅ 已修复并推送 |
| 第三批 | G14-G18 | `65a8b47` | ✅ 已修复并推送 |
| 关键缺口 | G1-G4 | `b9bdda5` | ✅ 已修复并推送 |

**全部 18 项缺口已关闭。** 全量测试 **1370 passed**，ruff/mypy 通过。

---

## 一、总体结论

代码变更分析链路（specification.yaml）**已基本完整实现（6/7）**。核心流水线（specify.md）的功能模块大多已实现，但存在 **4 个关键功能缺口（GAP）** 与 **6 个部分实现（PARTIAL）**，主要集中于：**ChromaDB 存储未接线、簇语义标签为死代码、深度根因分析被占位符绕过、改进建议未接入主流水线、REST API 路径与规范不一致**。

---

## 二、代码变更分析链路（specification.yaml）GAP

| # | 需求项 | 状态 | 证据 |
|---|--------|------|------|
| 1 | `CommitInfo` 含 `diff` 字段 | ✅ 已实现 | `src/api/models.py:23` — `diff: str = Field(default="", ...)` |
| 2 | `APIClient.get_code_diffs()` + 降级 | ⚠️ **GAP** | 方法 `get_code_diffs()` 全仓不存在；功能在 `get_commits()`（`client.py:261`）。降级不完整：`get_commits()` 走 `_request()` 失败时**抛异常**而非返回空，仅 `get_full_task()` 捕获 `NotFoundError` |
| 3 | `run_single()` 集成 `CodeChangeAnalyzer` + `_analyze_code_changes()` | ✅ 已实现 | `pipeline.py:174,224`；`src/analysis/code_change_analyzer.py:68` |
| 4 | `PipelineResult.code_change_analysis` 字段 | ✅ 已实现 | `pipeline.py:75,261,292,866` |
| 5 | `RulesEngine.check()` 改为检查代码 diff（保留 commit message 兜底） | ✅ 已实现 | `src/rules/engine.py:329-350` — diff 优先，message 兜底 |
| 6 | `PipelineResult.violations` 填充真实违规数据 | ✅ 已实现 | `pipeline.py:283,270-275` — RulesEngine + ViolationDetector 双源 |
| 7 | `run_clustering()` 输入改为"故障描述+代码变更分析摘要"，优先代码特征 | ✅ 已实现 | `pipeline.py:418-473` — `clustering_mode: code_change_enhanced / text_only` |

**代码变更链路唯一缺口**: 规范命名的 `get_code_diffs()` 方法未实现（改为 `get_commits()`），且在线抓取路径缺少"API 不可用时返回空"的优雅降级。

---

## 三、核心流水线（specify.md）功能 GAP

### 3.1 数据获取与预处理

| 需求 | 状态 | 证据 / 缺口 |
|------|------|-------------|
| 获取完整故障信息（含代码变更） | ✅ 已实现 | `client.py:395-419` `get_full_task()` 同时取 task + commits |
| 获取**复盘结论** | ⚠️ **PARTIAL** | `get_fault_analysis()`（`client.py:421-432`）仅在 `_analyze_root_cause_deep()` 中调用，且受 `analyze_root_cause_deep`（默认 `False`）门控；**标准 fetch 流程不获取复盘结论** |
| 文本预处理（提取关键字段、组合分析文本） | ✅ 已实现 | `src/preprocessor/processor.py:9-24,187-198` |
| SQLite 缓存（避免重复请求） | ✅ 已实现 | `src/cache/manager.py:61-103`（TTL 86400），`fetch.py:50-65` 接线 |
| **Embedding 生成并存储到 ChromaDB** | ⚠️ **关键 GAP** | Embedding 已实现（`generator.py:193,276`），但 **`ChromaManager` 从未被 pipeline/orchestrator/handler 引用**。`run_clustering()`（`pipeline.py:448-452`）计算 embedding 后直接 `np.array → fit_predict()`，**未持久化到 ChromaDB**。存储层是死代码 |

### 3.2 聚类、标签与根因分析

| 需求 | 状态 | 证据 / 缺口 |
|------|------|-------------|
| HDBSCAN 聚类发现相似问题簇 | ✅ 已实现 | `src/clustering/analyzer.py:29-72`，`pipeline.py:382-473` |
| 小于 min_cluster_size 标记为噪声（-1） | ✅ 已实现 | `analyzer.py:51-52,104`；`test_business_rules.py:262-332` |
| **为每个聚类簇生成语义标签**（如"数据库问题"） | ⚠️ **GAP（死代码）** | `LabelGenerator.generate_for_cluster()`（`generator.py:114-147`）**从未被调用**（grep 仅定义处 1 处匹配）。`run_clustering()` 不生成 `cluster_label`，规范输出字段 `cluster_label`（specify.md:91）从未填充 |
| 深度根因分析（**5 层追问机制**） | ⚠️ **GAP** | (a) 追问机制为 **3 问非 5 层**（`root_cause/prompts.py:40-51`）；(b) 重构后的 orchestrator 路径 `handlers/analyze.py:113-128` 的 `analyze_root_cause_deep()` 是**占位符直接返回 `{}`**，真实逻辑只在旧 `AnalysisPipeline`（`pipeline.py:642-699`） |
| 根因分析优先使用现有复盘结论（规则3） | ⚠️ **PARTIAL** | 实现为"仅供参考、不要直接复制"（`prompts.py:15-27,81`），与规范"**优先使用**现有结论"语义相反 |
| 单样本簇 → 噪声点 | ✅ 已实现 | `analyzer.py:51-52`；`test_business_rules.py:262-278` |
| 无代码变更 → 跳过违规检测，仅根因分析 | ✅ 已实现 | `pipeline.py:224-227,270`；`rules/engine.py:340` |

### 3.3 违规检测与改进建议

| 需求 | 状态 | 证据 / 缺口 |
|------|------|-------------|
| 基于开发规范检测代码变更违规 | ✅ 已实现 | `ViolationDetector.detect()`（`violation_detector.py:147-191`）+ `RulesEngine.check()`（`engine.py:329-381`）+ `StandardsMatcher` |
| **只有 `isCommitCode=Y` 的故障单才做违规检测**（规则1） | ⚠️ **GAP** | `isCommitCode`/`is_commit_code` 字段在 `src/` 中**完全不存在**。`TaskInfo`（`api/models.py:82-93`）无此字段；门控隐式基于 `development.commits` 是否存在，而非规范标志位 |
| **改进建议关联具体规范条款**（引用编号如 J000001）（规则4） | ⚠️ **GAP** | `ImprovementRecommender` 输出 `ImprovementMeasure`（`improvement_recommender.py:13-24`）**无 `rule_id` 字段**，建议来自按类别（"违规类"等）的模板，不引用规范编号。仅 ViolationDetector/StandardsMatcher 输出带 rule_id |
| **生成改进建议和行动项** | ⚠️ **GAP（未接线）** | `ImprovementRecommender` 仅在 `streamlit_app.py`（行 32,456,504）实例化，**未接入 pipeline/orchestrator**。`PipelineResult` **无 `improvements` 字段**（grep 0 匹配）。规范输出字段 `improvements`（specify.md:94）从未作为流水线输出 |
| RulesEngine 加载规则、模式匹配、违规判定 | ✅ 已实现 | `engine.py:229-255`（内置+自定义加载）、`check()` 匹配判定；`knowledge/manager.py:30-75` 加载 J000xxx 规范条款 |

### 3.4 输出层与 REST API

| 需求 | 状态 | 证据 / 缺口 |
|------|------|-------------|
| CLI 批量操作（fetch/analyze/report） | ✅ 已实现 | `src/cli/main.py:17-21` 注册 5 个子应用 |
| Streamlit 交互式 Web 界面 | ✅ 已实现 | `streamlit_app.py:40-85`（5 个页面） |
| **可视化报告（Excel 导出 + 聚类散点图、统计图表）** | ⚠️ **PARTIAL** | **散点图**在产：`src/visualization/cluster_scatter.py`（UMAP+Plotly），已接进 UI（`src/ui/streamlit_app.py:293`）。**Excel 导出已实现**：`src/report/generator.py:1082 _export_excel` 写摘要/图表数据/表格三 sheet，`--format excel` 经 `parse_report_format` 可达（**2026-12-04 补注**：该句此前只对了一半——解析层确实可达，但 CLI 的 `_SINGLE_FORMATS` 曾主动拒绝 EXCEL，`generate()` 的 EXCEL 分支因此无人能调到；现已接线，判据 `tests/report/test_excel_export_wiring.py::TestCliEntry`），openpyxl 是核心依赖（`pyproject.toml:65`）——本行原写的"**Excel 导出完全缺失**（全仓 grep openpyxl/xlsx 0 匹配）"是**过期事实**，已于 2026-10-06 更正。真缺的是**统计图表的数据生产环节**：`ReportData.charts`（`src/report/generator.py:126`）在 `src/` 内**只有读取、没有任何赋值方**（`git grep charts -- src` 的 18 处命中除那条字段声明外全是读取），故 Excel 的"图表数据"sheet 恒走"暂无图表数据"分支；曾用于此的 `src/visualization/charts.py` 因零读者于 #60 删除，重启条件见 `docs/ROADMAP.md` §9 |
| **REST API 端点** | ⚠️ **PARTIAL** | 端点存在但**路径与规范不一致**：无 `/api/v1` 前缀（全部在根路径）；无 `GET /api/v1/tasks/{id}/result`（最接近为 `GET /reports/{task_id}`）；**无 `/ready` 健康检查**（仅 `/health`）；`GET /clusters` 读内存缓存 `_cluster_cache` 但**无任何路由填充它** → 实际恒为空列表，`GET /clusters/{id}` 恒 404 |
| **反馈循环（RecurrencePattern、recurrence_detector.py）** | ⚠️ **PARTIAL** | Feedback 模型/管理器/SQLite 持久化/API/重训触发器均已实现；但 **`RecurrencePattern` 模型缺失**、**`recurrence_detector.py` 不存在**、模型命名为 `Feedback` 而非 `FeedbackRecord` |

---

## 四、非功能需求 GAP

| 需求 | 状态 | 证据 / 缺口 |
|------|------|-------------|
| 性能：单故障处理 < 30 秒（不含 LLM） | ⚠️ **GAP（不可验证/无强制）** | 无端到端耗时预算/断言。仅 `client.py:32` 设单次 HTTP timeout=30，非整体 SLA。`run_single()` 无 `time.perf_counter` 预算检查 |
| 可扩展性：支持 1000+ 故障单批量 | ⚠️ **PARTIAL** | CLI/聚类路径支持（`pipeline.py:363-380` semaphore+gather，embedding 按 batch_size 分块）；但 REST `/analyze/batch` 被 `server_models.py:8` `MAX_BATCH_TASK_IDS=50` 上限，**通过 HTTP API 无法一次处理 1000+** |
| 可靠性：API 缓存避免重复请求 | ✅ 已实现 | SQLite 缓存 + LRU embedding 缓存 + ChromaDB 降级文件缓存 |
| 可维护性：模块化架构 | ✅ 已实现 | 目录结构与 Clean Architecture 分层一致 |

---

## 五、GAP 汇总（按优先级）

### 🔴 关键缺口（功能不可达 / 死代码）

| # | 缺口 | 影响 | 修复 |
|---|------|------|------|
| G1 | **ChromaDB 存储未接线**（`ChromaManager` 无任何调用方） | 规范 Phase1 "存储到 ChromaDB" 从未执行，向量存储层是死代码 | ✅ `_store_cluster_embeddings()` 接入 `run_clustering()` |
| G2 | **簇语义标签是死代码**（`generate_for_cluster` 未被调用） | 规范输出 `cluster_label` 从未产生 | ✅ `_generate_cluster_labels()` 接入 `run_clustering()` |
| G3 | **深度根因分析被占位符绕过**（`handlers/analyze.py:113-128` 返回 `{}`） | 生产（orchestrator）路径实际不做深度根因分析 | ✅ 真实逻辑移植进 handler |
| G4 | **改进建议未接入主流水线**（`PipelineResult` 无 `improvements` 字段） | 规范输出 `improvements`/行动项不作为流水线产物 | ✅ 新增 `improvements` 字段 + `_generate_improvements()` |

### 🟠 重要缺口（语义偏差 / 部分实现）

| # | 缺口 | 修复 |
|---|------|------|
| G5 | `isCommitCode` 字段不存在，规则1门控不按规范标志位 | ✅ `TaskInfo.is_commit_code` + `_analyze_code_changes()` 显式门控 |
| G6 | 改进建议不关联规范条款（无 `rule_id`） | ✅ `ImprovementMeasure.rule_ids` + 违规项回填 |
| G7 | 深度根因"5层追问"实为 3 问 | ✅ `prompts.py` 扩展为 5 层追问 |
| G8 | 复盘结论不在标准 fetch 流程获取 | ✅ `get_full_task()` 纳入 `get_fault_analysis()` |
| G9 | REST API 路径与规范不一致（无 `/api/v1`、无 `/tasks/{id}/result`、无 `/ready`、clusters 缓存未填充） | ✅ 加 `/api/v1` 前缀、新增端点、接线 `update_cluster_cache()` |
| G10 | 反馈循环缺 `RecurrencePattern` / `recurrence_detector.py` | ✅ 实现模型 + 检测器 + `/feedback/recurrences` 端点（该端点此前被路由遮蔽实际不可达；算法级缺陷见 §六 与 issue #38） |
| G11 | Excel 导出缺失 | ✅ `ReportFormat.EXCEL` + openpyxl writer |
| G12 | 根因分析"优先使用现有结论"语义相反 | ✅ prompt 措辞对齐规范 |
| G13 | `get_code_diffs()` 未实现 + 抓取无优雅降级 | ✅ 新增别名 + 优雅降级 |

### 🟡 次要缺口

| # | 缺口 | 修复 |
|---|------|------|
| G14 | <30 秒 SLA 无强制/度量 | ✅ `run_single()` 记录 `processing_time` |
| G15 | REST 批量上限 50，无法 HTTP 达 1000+ | ✅ 提升到 1000 |
| G16 | CLI 批量不支持直接传任务号列表/Excel 输入 | ✅ `analyze batch --excel` + `excel_reader` |
| G17 | fetch 侧无速率限制（仅 embedding 侧有 `AdaptiveRateLimiter`） | ✅ `AdaptiveRateLimiter` + APIClient 接线 |
| G18 | 噪声点（cluster_id=-1）无独立下游分析分支 | ✅ `noise_tasks` 独立列表 + 单独分析建议 |

---

## 六、结论

**代码变更分析链路（specification.yaml）**：功能完整，G13 缺口已修复（新增 `get_code_diffs()` 别名 + 优雅降级）。

**核心流水线（specify.md）**：骨架完整，全部 18 项缺口（G1-G18）已关闭。规范要求的 ChromaDB 存储、簇语义标签、深度根因分析、改进建议/行动项、REST `/api/v1` 路径、Excel 导出等输出产物均可通过流水线/API/CLI 产生。

> ⚠️ **口径更正（批次10 取证）**：上句中的"反馈复发检测"**不成立**。复发检测的唯一产线出口是
> `GET /feedback/recurrences`（`src/api/routes/feedback.py:186` 是 `RecurrenceDetector` 在全仓
> 生产代码里的唯一构造点），流水线与 CLI 都不产生该产物；而且在该 route 被
> `GET /feedback/{feedback_id}` 按声明顺序吞掉期间它实际不可达（已修复并加锁面
> `tests/api/test_route_shadowing.py`）。"标记为复发"也未落地：结果只作为 HTTP 响应返回，
> 不落库、不打标签，UI/报告侧零消费。算法级缺陷见 issue #38。
> 下游 `RetrainingTrigger`（"复发 → 再训练"）是生产零构造的死代码，**已按 #39 删除**
> （`src/feedback/trigger.py` + 其单测 + `src/feedback/__init__.py` 的导出；"再训练闭环"
> 的表述同步从这里与 `docs/ROADMAP.md` §2 移除）——即"反馈→复发→再训练"闭环当前
> 任何一环都不成立，不要再按"闭环已存在"描述。

**验证**：全量测试 **1370 passed**，ruff lint/format 通过，mypy 通过。

**遗留建议**：若 REST `/api/v1` 前缀与根路径并存的兼容策略需要进一步收敛，可在 `.speckit/specify.md` 中文档化。此为前提已确认的设计决策（按规范对齐 + 保留旧路径兼容）。

---

*本报告初版由对 master@9618ad0 的全量代码审查生成；修复状态更新于 G1-G18 全部完成之后。*
