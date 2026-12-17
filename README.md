# Fault Review Analyzer

AI驱动的故障复盘分析工具 - 不依赖预设故障根本原因，基于故障处理过程详细信息独立完成故障复盘分析。

## 功能特性

- **无预设标签**: 不预先定义故障原因分类，从数据中自动习得
- **自动聚类**: 使用HDBSCAN算法自动发现相似故障模式
- **知识自习得**: 通过LLM自动提取技术标签，形成动态知识库
- **规范冲突识别**: 自动识别违反研发规范的缺陷模式

## 安装

### 源码检出（开发/验证）

```bash
# 克隆项目
git clone <repo-url>
cd fault-review-analyzer

# 创建虚拟环境
python -m venv .venv
source .venv/bin/activate  # Linux/Mac
# .venv\Scripts\activate   # Windows

# 安装依赖（dev 含批量聚类族与 ui，便于跑全量测试）
pip install -e ".[dev]"
```

> ⚠️ 改动源码后必须重跑一次 `pip install -e . --no-deps`：`fault-review` 等 console
> 脚本在安装那一刻注册，不重装入口可能仍是旧的。

### wheel 分发（交付/生产）

```bash
pip install fault_review_analyzer-<版本>-py3-none-any.whl
```

**规范库需自备**。本公开仓只带一套**结构同构的合成样例**
（`data/standards/example/`，8 条虚构规则），用于跑通装载/召回/匹配的代码路径。
真实规范库属于公司资产，不随本仓分发；需要时把 `*_standards.json` 放进
`data/standards/production/`（该目录已被 `.gitignore` 排除），或用
`STANDARDS_DATA_DIR` 指向你的库目录。

没有规范库时程序**不会崩**，但规范匹配结果为空、并且会明确告警——那是
"没有规范可比"，不是"这单没违规"。

> ⚠️ 本仓库**未发布到 PyPI**，所以 `pip install fault-review-analyzer`
> 在别的机器上不成立。渠道只有两条：自己构建 wheel（`python scripts/build_wheel.py`）或
> 用别人构建好的 `dist\*.whl`。

按功能面拆依赖（`<wheel>` 指上面那个 `.whl` 的路径）：

```bash
pip install <wheel>                        # 核心（~150 MB）
pip install "<wheel>[clustering]"          # + 批量聚类（纯 CPU，~250 MB）
pip install "<wheel>[local-embedding]"     # + 本地向量通道（含 torch/CUDA，~4.1 GB）
pip install "<wheel>[ui]"                  # + Streamlit 界面
```

Windows 上不想让用户碰 Python 的，用一键安装脚本（现建 venv、装 wheel、写 PATH shim，
卸载只删一个目录）：

```bat
install\install.cmd
```

详细部署说明见 [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)；镜像/离线/自定义目录等参数见
[install/README.md](install/README.md)。

## 快速开始

```bash
# 查看帮助
fault-analyzer --help

# 获取故障数据
fault-analyzer fetch single 12345

# 分析故障
fault-analyzer analyze single 12345

# 生成报告（渲染缓存中已有的分析结果；--format 决定内容与后缀，pdf 未实现）
fault-analyzer report generate 12345 --output ./reports/ --format html

# 批量分析并把每单报告落盘
fault-analyzer analyze batch --output ./reports/
```

### 单故障复盘（skill 入口）

**一条命令**复盘单个故障单，产出给 LLM 读的 JSON + 给人读的 HTML，链路完整（标签 →
根因 → Delphi 复审 → 规范匹配 → 违规初筛 → 复审 → 代码变更 → 改进建议）：

```bash
# 配置好 .env（DEVCLOUD_ACCESS_TOKEN + LLM_API_KEY + LLM_BASE_URL）后
fault-review <urId>
fault-review <urId> --no-llm   # 只要规则初筛
```

这个命令是[发给各质量/研发团队 Agent 的 skill](./docs/SKILL_DISTRIBUTION.md) 的执行入口。

## 配置

复制 `.env.example` 为 `.env` 并填写配置：

```bash
cp .env.example .env
```

主要配置项：
- `API_BASE_URL`: 研发管理系统API地址
- `DEVCLOUD_ACCESS_TOKEN`: 内部平台访问令牌（**必填**，缺失时 `fetch` / `analyze` 直接拒绝启动；旧名 `DEVCLOUD_TOKEN` 仍兼容，两者同时存在时新名优先）
- `LLM_API_KEY`: LLM API密钥
- `LLM_BASE_URL`: LLM 端点（填了 `LLM_API_KEY` 就必须填，否则拒绝启动——防止内部故障数据被静默送往公网）
- `EMBEDDING_PROVIDER`: Embedding服务提供商（**真参与分发**：按 provider 选客户端实现）

> **`config/config.yaml` 里的端点与模型是内部部署的默认值**，开箱即用只对内部网络成立。
> 在别处使用时请显式设置 `LLM_BASE_URL` / `EMBEDDING_BASE_URL` 指向你自己的
> OpenAI 兼容网关，并把 `EMBEDDING_PROVIDER` 设为 `custom`。
>
> 无 `LLM_PROVIDER`：该配置项已删除（#28）。它曾经存在但从不影响行为——`create_llm_provider()`
> 一律返回 OpenAI 兼容客户端，端点完全由 `LLM_BASE_URL` 决定；配一个不存在的供应商名也照跑。
> 留着它只会让人以为"换供应商只需改这一行"，故按"能配就必须被读，否则删"的口径移除。

配置解析口径：`.env` 与 `config/config.yaml` 都从**仓库根**开始找（换目录启动不再丢配置），
且**已导出的环境变量优先于 `.env` 文件**。不使用 LLM 就把 `LLM_API_KEY` 留空（降级为纯规则模式，
属合法配置）；凭据只写 `.env`，不要写进 `config/config.yaml`（它仍在版本库内，`config set` 已拒绝写入）。

### API 服务器配置

启动 REST API 服务时需要额外配置（详见 [API 服务器文档](docs/API_SERVER_README.md)）。
`python -m src.api.server` 会先加载 `.env` 再读下面这组开关（此前该入口静默忽略 `.env`）：

| 变量名 | 描述 | 默认值 |
|-------|------|-------|
| `API_VALID_TOKENS` | 合法 Token 列表（逗号分隔） | *(空)* |
| `API_ALLOW_UNAUTHENTICATED` | 允许免认证访问（仅本地开发） | `false` |
| `API_DOCS_ENABLED` | 启用 /docs /redoc 文档端点 | `false` |
| `API_CORS_ORIGINS` | 允许的跨域来源（逗号分隔） | *(空)* |
| `API_RATE_LIMIT` | 每分钟请求限制 | `60` |

安全默认值：
- **Fail-closed 认证**：未配置 Token 时默认拒绝所有请求，需显式设 `API_ALLOW_UNAUTHENTICATED=true` 才能免认证
- **CORS 默认拒绝**：不配置 `API_CORS_ORIGINS` 则不允许任何跨域来源
- **文档端点默认关闭**：`API_DOCS_ENABLED` 默认为 `false`，需手动开启
- **批量上限**：`/analyze/batch` 每次最多 1000 个去重后的 task ID
- **access_log 默认关闭**：Uvicorn access_log 已禁用，避免泄露查询参数

## 开发

```bash
# 运行测试
pytest tests/ -v --cov=src

# 代码检查
ruff check src/ tests/

# 代码格式化
ruff format src/ tests/

# 类型检查
mypy src/
```

## 项目结构

```
fault-review-analyzer/
├── src/
│   ├── cli/              # 命令行接口（fault-analyzer / fault-review / fault-review-check）
│   ├── api/              # API客户端 + REST API 服务端
│   ├── cache/            # 缓存管理（SQLite）
│   ├── analyzer/         # 分析引擎（pipeline + handlers + labeling/reasoning/review）
│   ├── analysis/         # 独立分析模块（违规/根因/改进）
│   ├── preprocessor/     # 数据预处理
│   ├── embedding/        # 向量化
│   ├── clustering/       # HDBSCAN 聚类
│   ├── rules/            # 规则引擎（BUILTIN_RULES）
│   ├── knowledge/        # 规范库装载
│   ├── report/           # 报告生成（Jinja2 模板）
│   ├── feedback/         # 反馈与复发检测
│   ├── publish/          # 结论回写内部平台（fault-review publish）
│   ├── visualization/    # 聚类散点图
│   ├── ui/               # Streamlit 界面
│   ├── config/           # 配置管理
│   ├── core/             # 共享数据模型（零依赖基础层）
│   └── utils/            # 工具函数
├── data/
│   ├── cache/            # 缓存数据（cache.db）
│   └── standards/        # 规范库（example/ 合成样例；production/ 不入公开仓）
├── output/               # 输出报告
├── tests/                # 测试
└── docs/                 # 文档
```

## 贡献

欢迎贡献！请先阅读 [CONTRIBUTING.md](CONTRIBUTING.md)（开发环境搭建、代码/提交规范、测试要求）。

## License

MIT，详见 [LICENSE](LICENSE)。
