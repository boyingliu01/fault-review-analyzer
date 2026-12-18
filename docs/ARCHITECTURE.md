# 架构文档

## 概述

故障复盘分析工具是一个基于 AI 的故障分析系统，旨在帮助开发团队快速识别和分析软件故障。系统采用模块化架构，结合了自然语言处理、机器学习和数据挖掘技术，提供自动化的故障聚类、根因分析和报告生成功能。

## 系统架构

### 高层架构

```
┌─────────────────────────────────────────────────────────────────────┐
│                     用户界面层                                       │
├─────────────────────────────────────────────────────────────────────┤
│  命令行接口 (CLI)    │  Web 界面 (Streamlit)   │  API 服务 (FastAPI)    │
└─────────────────────────────────────────────────────────────────────┘
                              ↓
┌─────────────────────────────────────────────────────────────────────┐
│                     业务逻辑层                                       │
├─────────────────────────────────────────────────────────────────────┤
│  分析引擎 (Analyzer)  │  数据管理 (Data Manager) │  配置管理 (Config)     │
└─────────────────────────────────────────────────────────────────────┘
                              ↓
┌─────────────────────────────────────────────────────────────────────┐
│                     核心功能层                                       │
├─────────────────────────────────────────────────────────────────────┤
│  数据获取 (API Client) │  数据预处理 (Preprocessor) │  嵌入生成 (Embedding)  │
│  聚类分析 (Clustering)│  标签生成 (Labeling)      │  根因分析 (Root Cause) │
│  规范检查 (Rules)     │  报告生成 (Reporting)      │  可视化 (Visualization)|
└─────────────────────────────────────────────────────────────────────┘
                              ↓
┌─────────────────────────────────────────────────────────────────────┐
│                     数据存储层                                       │
├─────────────────────────────────────────────────────────────────────┤
│  SQLite 缓存        │  Embedding 缓存       │  文件系统 (Output)      │
└─────────────────────────────────────────────────────────────────────┘
```

## 模块结构

### 1. 命令行接口 (CLI)

**路径**: `src/cli/`

CLI 提供了与系统交互的主要方式，支持以下命令：

- `fetch`: 获取任务数据
- `analyze`: 分析任务
- `report`: 生成报告
- `cache`: 管理缓存
- `config`: 配置管理

**核心组件**:
- `main.py`: CLI 入口点
- `commands/`: 各命令实现
- `commands/fetch.py`: 数据获取命令
- `commands/analyze.py`: 分析命令
- `commands/report.py`: 报告命令
- `commands/cache.py`: 缓存管理命令
- `commands/config.py`: 配置命令

### 2. API 服务

**路径**: `src/api/`

API 服务提供了 RESTful 接口，允许其他系统或工具通过 HTTP 与故障复盘分析工具交互。

**核心组件**:
- `server.py`: FastAPI 服务器主文件
- `middleware.py`: 认证和速率限制中间件
- `server_models.py`: API 数据模型
- `dependencies.py`: 依赖注入
- `routes/`: 路由实现
  - `health.py`: 健康检查路由
  - `analyze.py`: 分析路由
  - `clusters.py`: 聚类路由
  - `reports.py`: 报告路由
  - `feedback.py`: 反馈路由
- `client.py`: API 客户端（与研发管理系统通信）
- `models.py`: API 客户端模型
- `exceptions.py`: 异常定义

### 3. 分析引擎

**路径**: `src/analyzer/`

分析引擎是系统的核心，负责协调各个分析组件，完成故障复盘分析。

**核心组件**:
- `pipeline.py`: 分析管道，协调整个分析过程
- `llm_provider.py`: LLM 服务提供者抽象
- `labeling/`: 标签生成模块
  - `generator.py`: 标签生成器
  - `models.py`: 标签数据模型
- `reasoning/`: 根因分析模块
  - `generator.py`: 根因分析生成器
  - `models.py`: 根因分析数据模型

### 4. 数据管理

**路径**: `src/preprocessor/`, `src/embedding/`, `src/clustering/`

数据管理模块负责数据的预处理、嵌入生成和聚类分析。

**核心组件**:
- `preprocessor/`: 数据预处理
  - `processor.py`: 数据预处理程序
  - `models.py`: 预处理数据模型
- `embedding/`: 嵌入生成
  - `generator.py`: 嵌入生成器
  - `models.py`: 嵌入数据模型
- `clustering/`: 聚类分析
  - `analyzer.py`: 聚类分析器
  - `models.py`: 聚类数据模型

### 5. 规范检查

**路径**: `src/rules/`、`src/knowledge/`、`src/analysis/`

规范检查模块负责检查故障与代码变更是否符合开发规范。

**核心组件**:
- `engine.py`: `RulesEngine`——内置规则（`BUILTIN_RULES` 常量）+ 正则/条件检查，产线由
  `AnalysisPipeline` 与 `ReportHandler` 构造
- `models.py` / `categories.py`: 规则模型与故障类别定义
- `src/knowledge/manager.py`: `StandardsManager`——装载规范库 JSON（优先
  `data/standards/production/`，缺失时回退 `data/standards/mock/`）
- `src/analysis/violation_detector.py` / `standards_matcher.py`: 基于 `StandardsManager`
  的违规初筛与规范语义匹配（产线实际使用的两个消费者）

**规范库的装载链路（"PDF 规范"如何进到分析里）**:

```
docs/公司在线规范库*.pdf  （客户文档，`.gitignore` 排除，不入库）
  → docs/规范库内容.txt    （PDF 提取的文本，392 KB；**公开仓不含**，.gitignore 排除，见 private 仓）
  → scripts/parse_standards.py （规则切分、跨行标题拼接、【J*】编号、强制/推荐分级）
  → data/standards/production/*_standards.json （公司资产，`.gitignore` 排除；公开仓只有 example/ 合成样例）
  → StandardsManager → ViolationDetector / StandardsMatcher
```

> 曾有第二份实现 `src/rules/pdf_parser.py`（`PDFRuleParser`：按 `规则名称:`/`描述:`/`严重级别:`
> 这类字段行切规则）——**已删除**。它对真实规范库 PDF 提取结果为 0 条（实测两份 PDF 共 39 万字符
> 无一命中），产线也从没 import 它，其单测全部喂它自己假定出来的文本格式，属于"自我实现、自我
> 验证"的死代码。要接入新的规范来源，请扩 `scripts/parse_standards.py` 或新增一个产出
> `*_standards.json` 同形状的脚本，不要再往 `RulesEngine` 里加第二条装载路径。

> ✅ **issue #36 已落地**：`AppConfig.rules`（`builtin_enabled` / `custom_paths`）由 `RulesEngine`
> 在构造时读取，内置规则的唯一事实源是 `src/rules/engine.py::BUILTIN_RULES` 常量。
> ~~`engine_enhanced.py` 的 `EnhancedRulesEngine.load_custom_rules()` 不在生产调用链上~~ ——
> **整簇已于 #65（2026-10-08）删除**（`engine_enhanced.py` + `advanced_models.py` +
> `condition_evaluator.py`，686 行）：判据从"名字撞上了"改成"可归因证据"后实测，这三个文件只在
> **簇内互相 import**，簇外零读者；`[rules-watch]` extra（watchdog）随它们退场，因为 watchdog 的
> 唯一调用点就是 `engine_enhanced.py` 的规则热重载。**规则装载只有一个入口 `RulesEngine`，
> 不要再加第二条路径。** 重启条件见 `docs/ROADMAP.md` §10.3。
>
> ⚠️ 上述装载链路的**数据侧尚无测试读**（**issue #37**）：`tests/knowledge/` 用的是 `tmp_path`
> 下手工复刻的 mock，`data/standards/production/` 与 `scripts/parse_standards.py` 都还没有
> 回归锁（公开仓里 production/ 是公司资产不在库内）。改规范库数据或解析脚本时不会有任何测试
> 变红，需人工核对。

### 6. 报告生成

**路径**: `src/report/`

报告生成模块负责生成分析报告。

**核心组件**:
- `generator.py`: 报告生成器
- `models.py`: 报告数据模型
- `templates/`: 报告模板（Jinja2）

### 7. 数据存储

**路径**: `src/cache/`, `src/feedback/`

数据存储模块负责管理系统的数据存储和检索。

**核心组件**:
- `cache/`: 缓存管理
  - `manager.py`: 缓存管理器（SQLite；`cache` 表存原始工单，`analysis` 表存分析产物——
    #67 方案 A：pipeline 收尾 `save_analysis` 落库、`report generate` 读它渲染，
    两表生命周期强绑定（invalidate/孤儿 GC 联动），`--no-cache` 分析不落库）
  - `models.py`: 缓存数据模型
- `embedding/`: Embedding 生成与内存缓存
  - `generator.py`: Embedding 生成器（含 LRU 缓存、自适应限流）
- `feedback/`: 反馈管理
  - `manager.py`: 反馈管理器
  - `models.py`: 反馈数据模型

> 本目录曾有 `trigger.py`（`RetrainingTrigger`，名字像"触发重训"实则只返回一段给人看的文案），
> **issue #39** 裁定删除：无调用方、不落库、不入队。增量聚类落地时若要触发重算，那是**新写**
> 一个入口，不要去找回那个类（重启条件见 `docs/ROADMAP.md` §2）。

### 8. 配置管理

**路径**: `src/config/`

配置管理模块负责系统配置的加载和验证。

**核心组件**:
- `manager.py`: 配置管理器
- `models.py`: 配置数据模型
- `validator.py`: 配置验证器

### 9. 可视化

**路径**: `src/visualization/`

可视化模块负责生成分析结果的可视化图表。

**核心组件**:
- `cluster_scatter.py`: 聚类散点图（UMAP + Plotly，已接进 `src/ui/streamlit_app.py`）

> 本目录曾有 `charts.py`（统计图表，9 个公开符号）。2026-10-06 实测它在 `src/` 内零读者
> ——报告侧另有自己在用的图表数据面（`src/report/generator.py`），而它的 `charts` 字段
> **从无生产者填充**——于是 #60 把它连同测试一起删除。重启条件记录在 `docs/ROADMAP.md`。

### 10. 工具和辅助函数

**路径**: `src/utils/`

工具和辅助函数模块提供了通用的工具函数和辅助功能。

**核心组件**:
- `helpers.py`: 通用工具函数
- `logger.py`: 日志管理
- `circuit_breaker.py`: 熔断器模式

### 11. 国际化（已删除 · #65）

~~`src/i18n/`~~ —— 该包（`manager.py` + `translations.py`，共 370 行）**从未接进任何入口**：
没有 CLI 命令、没有 API 端点、没有 UI 调用点读它，唯一"读者"是包内自己。它能在
`KNOWN_DEAD_MODULES = 0` 的账上长期存活，是因为扫描器旧口径按**名字 token** 判读者，
而 `get` / `t` / `language` 是全仓高频名（`dict.get` 也算命中）。2026-10-08 判据收紧为
"可归因证据"后当场删除，连同 `tests/i18n/test_i18n.py`（15 条）。
判据命令：`python scripts/scan_zero_reader_assets.py`。

## 数据流程

### 分析流程

```
1. 数据获取 → 2. 数据预处理 → 3. 嵌入生成 → 4. 聚类分析 → 5. 标签生成 → 6. 根因分析 → 7. 规范检查 → 8. 报告生成
```

### 详细流程说明

1. **数据获取**: 从研发管理系统获取任务数据，包括任务详情、代码变更等。
   - 分析产物落点：`cache.db` 的 `analysis` 表（pipeline `run_single` 收尾写入，
     `report generate` 命令从该表读取渲染；原始工单在 `cache` 表，两表按 task_id 强绑定）。
2. **数据预处理**: 对原始数据进行清洗、格式化和特征提取。
3. **嵌入生成**: 将文本数据转换为向量表示。
4. **聚类分析**: 使用 HDBSCAN 算法对任务进行聚类。
5. **标签生成**: 使用 LLM 自动为聚类生成标签。
6. **根因分析**: 使用 LLM 和规则引擎分析故障根因。
7. **规范检查**: 检查代码变更是否符合开发规范。
8. **报告生成**: 生成分析报告，支持多种格式（HTML、Markdown、JSON）。

## 核心技术

### 自然语言处理

- **文本嵌入**: Sentence-Transformers、OpenAI Embeddings
- **文本分析**: LangChain、LLM（OpenAI、Qwen）
- **聚类算法**: HDBSCAN

### 数据存储

- **向量存储**: 内存管理（EmbeddingGenerator LRU 缓存）+ 文件持久化
- **缓存**: SQLite
- **文件存储**: 本地文件系统

### 接口和通信

- **API 框架**: FastAPI
- **HTTP 客户端**: httpx
- **认证**: API Token
- **速率限制**: 自定义中间件

### 开发工具

- **测试**: pytest、pytest-playwright
- **代码检查**: Ruff
- **类型检查**: mypy
- **代码格式化**: Ruff
- **质量门禁**: xp-gate hooks（pre-commit / pre-push；`.pre-commit-config.yaml` 为 INACTIVE 参考）

## 依赖关系

### 核心依赖

| 依赖库 | 用途 | 版本要求 |
|-------|------|---------|
| typer | 命令行接口 | >=0.9.0 |
| pydantic | 数据验证 | >=2.0.0 |
| fastapi | Web 框架 | >=0.109.0 |
| httpx | HTTP 客户端 | >=0.25.0 |
| openai | OpenAI API | >=1.0.0 |
| sentence-transformers | 文本嵌入（`[local-embedding]` extra） | >=2.2.0 |
| hdbscan | 聚类算法 | >=0.8.0 |
| pandas | 数据分析 | >=2.0.0 |
| numpy | 数值计算 | >=1.24.0 |
| jinja2 | 模板引擎 | >=3.1.0 |
| loguru | 日志库 | >=0.7.0 |

### 开发依赖

| 依赖库 | 用途 | 版本要求 |
|-------|------|---------|
| pytest | 测试框架 | >=7.0.0 |
| pytest-cov | 测试覆盖率 | >=4.0.0 |
| ruff | 代码检查和格式化 | >=0.1.0 |
| mypy | 类型检查 | >=1.0.0 |
| pre-commit | 预提交钩子 | >=3.0.0 |

## 部署架构

### 本地开发

```
开发环境 → 虚拟环境 → 代码运行 → 数据存储 (本地文件)
```

### 生产部署

本项目**不依赖** Docker / Kubernetes / Gunicorn / Nginx（`docs/DEPLOYMENT.md` 明言）。
部署形态是一组 Python CLI 命令 + 一个 FastAPI 服务（`fault-analyzer-api`），
可自行按通用 Python 应用方式封装（systemd / 进程管理 / 自建容器镜像）。

### 数据存储方案

- **同时内存/磁盘**: Embedding 内存缓存 + 本地文件持久化
- **缓存**: SQLite（`./data/cache/cache.db`，`CACHE_DB_PATH` 可覆盖）
- **文件存储**: 本地文件系统（`output/`）

## 扩展性考虑

### 模块扩展性

- **LLM 集成**: 支持多种 LLM 提供商（OpenAI、Qwen、Claude）
- **嵌入模型**: 支持多种嵌入模型（Sentence-Transformers、OpenAI Embeddings）
- **聚类算法**: 支持多种聚类算法（HDBSCAN、K-Means、DBSCAN）
- **规范检查**: 支持自定义规范

### 性能优化

- **异步处理**: 使用 asyncio 处理并发请求
- **缓存机制**: 支持多种缓存后端
- **批处理**: 支持批量分析任务
- **并行计算**: 使用多进程或多线程提高分析速度

### 监控和日志

- **日志管理**: 使用 loguru 进行日志记录（结构化 console/json 两形态，见 `docs/observability_guide.md`）
- **性能指标**: `src/utils/metrics.py` 已于 #33 删除（无采集端落地，零读者）；当前无 Prometheus/Sentry 集成

## 安全考虑

- **API 认证**: 使用 API Token 认证
- **请求限制**: 实现速率限制
- **输入验证**: 对所有输入进行严格验证
- **访问控制**: Token 认证（`X-API-Token`，fail-closed）+ 速率限制

## 结论

故障复盘分析工具的架构设计遵循了模块化和可扩展性原则，各个功能模块相互独立，易于维护和扩展。系统采用了先进的 AI 技术，结合了自然语言处理、机器学习和数据挖掘技术，为开发团队提供了自动化的故障分析解决方案。
