# 部署指南

本指南说明如何安装、配置、运行 **Fault Review Analyzer（故障复盘分析工具）**。

> **版本**：本文档对应 v0.8.0。配置口径、命令形态、依赖分层均以本文档与
> `.env.example` / `config/config.yaml` 为准，与实现逐项对齐（#28 删 `LLM_PROVIDER`、
> #36 规则装载接线、#48 规范库随 wheel 分发、#51 数据库脚本证据均已落地）。

## 目录

- [三种使用形态](#三种使用形态)
- [环境要求](#环境要求)
- [安装](#安装)
  - [源码检出（开发/验证）](#源码检出开发验证)
  - [wheel 分发（交付/生产）](#wheel-分发交付生产)
  - [依赖分层 extras](#依赖分层-extras)
- [配置](#配置)
  - [凭据与 fail-closed](#凭据与-fail-closed)
  - [环境变量总表](#环境变量总表)
  - [配置解析顺序](#配置解析顺序)
- [CLI 使用](#cli-使用)
  - [fault-analyzer 多子命令](#fault-analyzer-多子命令)
  - [fault-review review（默认子命令，skill 入口）](#fault-review-review默认子命令skill-入口)
  - [fault-review publish（结论回写内部平台，默认 dry-run）](#fault-review-publish结论回写内部平台默认-dry-run)
  - [fault-review-check 自检](#fault-review-check-自检)
- [API 服务部署](#api-服务部署)
- [规范库说明](#规范库说明)
- [数据与缓存](#数据与缓存)
- [日志](#日志)
- [常见问题](#常见问题)

## 三种使用形态

工具按用途分三条使用路径，部署前置条件略有差异：

| 形态 | 入口 | 用途 | 需要 |
| --- | --- | --- | --- |
| **本地 CLI 全量** | `fault-analyzer` | 单/批量复盘、聚类、报告、缓存管理 | `DEVCLOUD_ACCESS_TOKEN`；走 LLM 再加 `LLM_API_KEY`+`LLM_BASE_URL` |
| **单故障复盘（skill 分发面）** | `fault-review` | 一条命令复盘单个故障单，产出 JSON+HTML；`review` 为默认子命令 | `DEVCLOUD_ACCESS_TOKEN`；走 LLM 再加 `LLM_API_KEY`+`LLM_BASE_URL` |
| **结论回写（不进 skill）** | `fault-review publish` | 只在结论为空时回写内部平台，默认 dry-run | 同上 + `--user-id`；`--apply` 另需 `DEVCLOUD_WRITEBACK_ALLOW=1` |
| **REST API 服务** | `fault-analyzer-api` | 以服务形式暴露分析能力 | `DEVCLOUD_ACCESS_TOKEN`；`API_VALID_TOKENS` 认证开关 |

三者共用同一套配置解析（`.env` + 环境变量 + `config/config.yaml`）与同一套分析链路。

## 环境要求

### 系统要求

- **操作系统**：Linux、macOS 或 Windows
- **Python 版本**：**3.10 或更高**
- **内存**：核心依赖集 ≥2GB；安装 `[batch]` 聚类族（含 torch 约 2GB）建议 ≥8GB
- **网络**：能访问内部平台 API（`API_BASE_URL`）与内网 LLM 网关（`LLM_BASE_URL`，走 LLM 时）

### 依赖软件

- **Git**：源码检出方式需要
- **pip**：安装 Python 包需要

> 项目**不依赖** Docker / Kubernetes / Gunicorn / Nginx。它是一组 Python CLI 命令与一个
> FastAPI 服务；如需容器化或反向代理，请自行按通用 Python 应用方式封装（本文档不提供
> 虚构的现成清单）。

## 安装

### 源码检出（开发/验证）

```bash
git clone <repo-url>
cd fault-review-analyzer

# 创建虚拟环境
python -m venv .venv
source .venv/bin/activate    # Linux/Mac
.venv\Scripts\activate       # Windows

# 安装（开发态：含 batch 聚类族与 ui，便于跑全量测试）
pip install -e ".[dev]"

# 配置
cp .env.example .env
# 编辑 .env，至少填 DEVCLOUD_ACCESS_TOKEN；走 LLM 再填 LLM_API_KEY + LLM_BASE_URL
```

> ⚠️ **改动源码/升级后必须重跑一次安装**：console 脚本（`fault-review`、`fault-analyzer`、
> `fault-analyzer-api`）是在 `pip install` 那一刻注册的。仓库改了但没重装，入口脚本可能
> 仍是旧的（实测：重跑 `pip install -e . --no-deps` 后 `.venv/Scripts/fault-review.exe`
> 才出现）。

### wheel 分发（交付/生产）

不依赖源码，直接安装已构建的 wheel：

```bash
pip install fault_review_analyzer-<版本>-py3-none-any.whl
```

- **规范库在内部仓形态下随 wheel 分发**（#48 方案 A，见[规范库说明](#规范库说明)），安装态会自动探测到
  `src/data/standards/production/`，**无需**手动设 `STANDARDS_DATA_DIR`。
- wheel **不含** `sample_data/`（离线自检样例）与 `data/` 下的其他资源。

### 依赖分层 extras

按功能面拆分依赖，**默认安装只装核心依赖集**（不含 torch 聚类族）。下表中 `<wheel>` 指
`dist\fault_review_analyzer-<版本>-py3-none-any.whl`：本仓库**未发布到 PyPI**（实测 404），
所以不存在 `pip install fault-review-analyzer` 这种写法，必须先拿到 wheel 文件
（`python scripts/build_wheel.py` 自己构建，或用别人构建好的）。

| extra | 内容 | 磁盘 | 何时装 |
| --- | --- | --- | --- |
| *(无，默认)* | 核心依赖集：CLI、API 客户端、分析链路、报告、规则引擎、fault-review | ~150 MB | 绝大多数场景 |
| `[clustering]` | 聚类三件：`hdbscan` / `scikit-learn` / `umap-learn`（**纯 CPU**） | ~250 MB | 需要 `analyze batch` 聚类时 |
| `[local-embedding]` | `sentence-transformers`（含 torch + CUDA 运行库） | **~4.1 GB** | **仅** `EMBEDDING_PROVIDER=local` 时 |
| `[ui]` | Streamlit Web 界面 | ~80 MB | 需要 `ui` 视图时 |
| `[batch]` | `[clustering]` + `[local-embedding]`（旧名，含义不变） | ~4.3 GB | 两者都要时；新部署建议直接用上面两个 |
| `[dev]` | 开发+测试依赖（自引用 `[batch]`+`[ui]`） | ~6.4 GB | CI 与需要跑到本地向量测试的开发 |
| `[dev-slim]` | 轻量开发集（自引用 `[clustering]`+`[ui]`，**无 torch**） | ~1.3 GB | 日常开发、跑单测、HTTP embedding |
| `[e2e]` | 浏览器端到端测试（Playwright） | +1.4 GB | 跑 `tests/e2e/ui` 时 |

> **为什么 `[local-embedding]` 要单独拆出来**（2026-12-03）：
> `sentence-transformers` 会拉 `torch`，而 PyPI 的 torch 默认捆绑整套 CUDA 13 运行库
> （`nvidia-*` 3.0 GB + torch 1.1 GB + triton 1.0 GB）。它**只在
> `EMBEDDING_PROVIDER=local|sentence-transformers` 时**才被懒加载
> （`src/embedding/generator.py::_LOCAL_PROVIDERS`）——默认走 HTTP embedding 的部署
> 完全用不到，不该为此背 4 GB。
>
> 本机实测：把 torch / triton / sentence-transformers / transformers / nvidia 全部移除后，
> `pytest tests/` 仍 **3686 passed**。

```bash
pip install <wheel>                    # 核心（~150 MB）
pip install "<wheel>[clustering]"      # + 批量聚类（纯 CPU）
pip install "<wheel>[ui]"              # + Streamlit 界面
pip install -e ".[dev-slim]"           # 日常开发（无 torch，~1.3 GB）
pip install -e ".[dev]"                # 完整开发（含本地向量，~6.4 GB）
```

Windows 一键安装（自动建 venv、装 wheel、写 PATH shim，用户不需要懂 Python）：

```bat
install\install.cmd
```

参数（内网镜像 `--index-url`、离线 `--find-links`、自定义目录 `--prefix`、不改 PATH `--no-path`）
与卸载见 [install/README.md](../install/README.md)。

> 版本命名：wheel 内网文件名是下划线形式 `fault_review_analyzer-0.8.0-py3-none-any.whl`，
> pip 安装时两者均可（`fault-review-analyzer` 是正常发行名）。

## 配置

工具使用环境变量 + `.env` 文件 + `config/config.yaml` 三层配置，**环境变量为唯一事实源**。

### 凭据与 fail-closed

| 变量 | 必需性 | 说明 |
| --- | --- | --- |
| `DEVCLOUD_ACCESS_TOKEN` | **必需** | 内部平台访问令牌。缺失时 `fetch` / `analyze` / `fault-review` 直接拒绝启动（退出码 1/2）。旧名 `DEVCLOUD_TOKEN` 仍兼容，两者同时存在时新名优先 |
| `LLM_API_KEY` | 条件必需 | 填了就必须同时填 `LLM_BASE_URL`，否则**拒绝启动**（fail-closed：防止内部故障载荷被静默送往公网） |
| `LLM_BASE_URL` | 条件必需 | LLM 端点；`config/config.yaml` 与 skill 档已写死内网 example_platform 网关 `https://llm-gateway.example.com`，`LLM_BASE_URL` 未设时用它，显式设置时覆盖 |
| `EMBEDDING_API_KEY` | 可选 | 缺失时规范召回退化为关键词重叠（并在产物 `degradations` 中标注） |

不使用 LLM 就把 `LLM_API_KEY` 留空（降级为纯规则初筛，属合法配置）。

### 环境变量总表

下表是 **config 的 env 映射表**（`src/config/manager.py::env_prefix_map`）——即"填了**真实生效**"
的变量。**不在表里的变量填了不生效**（除下方单独标注走独立加载路径的）。

#### API 段（`api.*`）

| 变量名 | 目标字段 | 默认值 | 说明 |
|-------|---------|-------|------|
| `API_BASE_URL` | `api.base_url` | `https://platform.example.com` | 研发管理系统 API 地址 |
| `DEVCLOUD_ACCESS_TOKEN` | `api.api_key` | - | 内部平台令牌，**必需**（`DEVCLOUD_TOKEN` 为兼容旧名） |
| `API_TIMEOUT` | `api.timeout` | `30` | API 请求超时（秒） |
| `API_RETRY` | `api.retry` | `3` | 重试次数 |

#### LLM 段（`llm.*`）

| 变量名 | 目标字段 | 默认值 | 说明 |
|-------|---------|-------|------|
| `LLM_MODEL` | `llm.model` | `local-qwen3.8-27b` | 模型名（example_platform 内网 local 模型）。默认取 27b：2026-10-27 三模型端到端实测 6/6 全正常、零静默缺口；`local-deepseek-v4-flash` 约快 4 倍但有 1 次标签全空。**本变量优先级高于 `config.yaml`** |
| `LLM_API_KEY` | `llm.api_key` | - | LLM 密钥（条件必需） |
| `LLM_TEMPERATURE` | `llm.temperature` | `0.1` | 复盘结论类调用须 **< 0.2**（抑制脑补），默认 0.1，勿调高 |
| `LLM_MAX_TOKENS` | `llm.max_tokens` | `4096` | 最大生成 token |
| `LLM_BASE_URL` | `llm.base_url` | `https://llm-gateway.example.com` | LLM 端点（内网 example_platform 网关） |

> ⚠️ **没有 `LLM_PROVIDER`**（#28 已删）。它曾存在但从不影响行为——`create_llm_provider()`
> 一律返回 OpenAI 兼容客户端，端点完全由 `LLM_BASE_URL` 决定；配一个不存在的供应商名也照跑。
> 留着只会让人误以为"换供应商只需改这一行"，故按"能配就必须被读，否则删"口径移除。

#### Embedding 段（`embedding.*`）

| 变量名 | 目标字段 | 默认值 | 说明 |
|-------|---------|-------|------|
| `EMBEDDING_PROVIDER` | `embedding.provider` | `local` | 真参与分发：白名单 `openai/bge/m3e/codebert/zhipu/local/volcengine/custom/sentence-transformers`；`custom`=任意 OpenAI 兼容网关，`local`=本地 SentenceTransformer |
| `EMBEDDING_MODEL` | `embedding.model` | `local-bge-m3` | 模型名 |
| `EMBEDDING_API_KEY` | `embedding.api_key` | - | 密钥 |
| `EMBEDDING_BASE_URL` | `embedding.base_url` | `https://llm-gateway.example.com/v1` | 端点 |
| `EMBEDDING_BATCH_SIZE` | `embedding.batch_size` | `100` | 批量大小 |

> ⚠️ `EMBEDDING_PROVIDER` 与已删的 `LLM_PROVIDER` 不同——它是**真分发**（按 provider 选
> 客户端实现 + 模型白名单），改它真生效。

#### 聚类段（`clustering.*`，属 `[batch]` extra）

| 变量名 | 目标字段 | 默认值 | 说明 |
|-------|---------|-------|------|
| `CLUSTERING_ALGORITHM` | `clustering.algorithm` | `hdbscan` | 聚类算法 |
| `CLUSTERING_MIN_CLUSTER_SIZE` | `clustering.min_cluster_size` | `5` | 最小聚类大小（`config/config.yaml` 覆盖为 2） |
| `CLUSTERING_MIN_SAMPLES` | `clustering.min_samples` | `3` | 最小样本数（`config/config.yaml` 覆盖为 1） |
| `CLUSTERING_METRIC` | `clustering.metric` | `cosine` | 距离度量 |

#### 缓存段（`cache.*`）

| 变量名 | 目标字段 | 默认值 | 说明 |
|-------|---------|-------|------|
| `CACHE_ENABLED` | `cache.enabled` | `true` | 是否启用缓存 |
| `CACHE_TTL` | `cache.ttl` | `86400` | 缓存 TTL（秒） |
| `CACHE_STORAGE` | `cache.storage` | `sqlite` | 存储方式 |
| `CACHE_DB_PATH` | `cache.db_path` | `./data/cache/cache.db` | SQLite 路径（相对当前目录） |

> 缓存里只有故障单**原始数据**（分析结果从不落缓存，每次运行都重算）。

#### 规则段（`rules.*`）

| 变量名 | 目标字段 | 默认值 | 说明 |
|-------|---------|-------|------|
| `RULES_BUILTIN_ENABLED` | `rules.builtin_enabled` | `true` | 是否启用内置规则 |
| `RULES_CUSTOM_PATH` | `rules.custom_paths` | `./data/rules/custom/` | 自定义规则目录（逗号/分号分隔的列表） |

> 两个旋钮都**真被读**（#36）：唯一装载入口 `src/rules/engine.py::RulesEngine` 构造时按
> `rules` 段决定"装不装内置 + 从哪些目录装外部"。内置规则唯一事实源是 `BUILTIN_RULES`
> 常量（`src/rules/builtin/*.yaml` 三份零读者 YAML 已删）。

#### 输出段（`output.*`）

| 变量名 | 目标字段 | 默认值 | 说明 |
|-------|---------|-------|------|
| `OUTPUT_FORMAT` | `output.format` | `markdown` | 默认输出格式 |
| `OUTPUT_DIRECTORY` | `output.directory` | `./output/` | 默认输出目录 |

#### 日志段（`logging.*`）

| 变量名 | 目标字段 | 默认值 | 说明 |
|-------|---------|-------|------|
| `LOG_LEVEL` | `logging.level` | `INFO` | 日志级别 |
| `LOG_FORMAT` | `logging.format` | `console` | `console`=DEV 彩色单行；`json`=PROD 每行一条 JSON（含完整 traceback，推荐生产） |
| `LOG_FILE` | `logging.file` | *(空)* | 额外文件 sink 路径（不设则只写 stderr），10MB 轮转、保留 7 天 |

三项由 `src/utils/logger.py::setup_logging` 消费，CLI 与 API 两个入口在启动时各装配一次。

#### 独立加载路径（不走 config env 映射）

以下变量**不**经 `env_prefix_map`，由各自模块直接读 `os.environ` 或独立加载：

| 变量名 | 说明 |
|-------|------|
| `STANDARDS_DATA_DIR` | 规范库目录覆盖（可选）。#48 方案 A 后规范库随 wheel 分发、安装态自动探测，此变量仅在"换库/指向别处"时用 |
| `RDEV_DETAIL_URL_TEMPLATE` | 内部平台缺陷明细页 URL 模板（`{urId}` 占位符），Streamlit 明细表链接使用 |
| `API_HOST` / `API_PORT` | API 服务监听地址/端口（`src/api/server.py` 读） |
| `API_VALID_TOKENS` / `API_ALLOW_UNAUTHENTICATED` / `API_DOCS_ENABLED` / `API_ACCESS_LOG` / `API_RATE_LIMIT` / `API_CORS_*` | API 服务认证/CORS/限流/文档开关（`src/api/server.py` 读） |
| `API_JOBS_*` / `API_ENABLE_JOB_WORKER` / `API_JOB_MAX_CONCURRENCY` / `API_JOB_OUTPUT_ROOT` / `API_CALLBACK_WHITELIST` | 异步复盘任务队列配置（`src/api/server.py` 读，单实例部署口径） |

> API 服务全套配置详见 [`docs/API_SERVER_README.md`](API_SERVER_README.md)。

### 配置解析顺序

`.env` 与 `config/config.yaml` 都从**仓库根**开始解析（换目录启动不再丢配置），且
**已导出的环境变量优先于 `.env` 文件**；`config set` 命令**拒绝写入任何 `*_api_key`**
（凭据只走 `.env` / 环境变量，不落版本库内的 yaml）。

## CLI 使用

安装完成后验证：`fault-review --help` 看到 `Usage: fault-review [OPTIONS] COMMAND [ARGS]...`
且命令列表含 `review` 与 `publish` 即成功。`fault-review <单号>` 的既有写法不变——
入口会把它归一化成 `fault-review review <单号>`（D1 兼容面）。

### fault-analyzer 多子命令

```bash
fault-analyzer --help                        # 总帮助
fault-analyzer fetch single <单号>           # 抓取单条故障数据
fault-analyzer fetch batch <文件>            # 批量抓取
fault-analyzer analyze single <单号>         # 分析单个（LLM + 规则）
fault-analyzer analyze batch --output ./reports/   # 批量分析并落盘每单报告
fault-analyzer analyze clusters              # 聚类分析
fault-analyzer report generate <单号> --format html   # 渲染已存分析结果
fault-analyzer cache list | clear | stats | cleanup   # 缓存管理
fault-analyzer config list | set | path      # 配置管理
fault-analyzer recurrence detect <单号>      # 复发检测
```

### fault-review review（默认子命令，skill 入口）

`fault-review` 现在是命令组：`review` 是隐式默认子命令（首参不是已知命令时自动注入），
所以下列写法与旧版逐字等价。

对**单个**故障单跑完整复盘链路（LLM 标签 → 根因 → 结论域 Delphi 复审 → 规范匹配 →
违规初筛 → 违规域 Delphi 复审 → 代码变更分析 → 改进建议 → 规则引擎检查），一步到位
产出两份文件：

```bash
fault-review <urId>                        # 默认：JSON + HTML 到 ./output/review
fault-review review <urId>                 # 显式子命令，行为同上
fault-review <urId> -o ./out -f markdown   # 换目录、加一种格式
fault-review <urId> --no-llm               # 只要规则初筛（不调 LLM）
fault-review <urId> --fresh                # 忽略本地缓存，强制重拉重跑
fault-review <urId> --sql-task-no <单号>   # SQL 脚本取数单号覆盖
```

完整参数：

| 参数 | 说明 |
| --- | --- |
| `<urId>` | 内部平台故障单号（位置参数，必填） |
| `-o / --output-dir` | 产物目录（默认 `./output/review`） |
| `-f / --format` | 产出格式，可重复：`json` / `html` / `markdown`（默认 `json`+`html`；`pdf`/`excel` 明确拒绝） |
| `-c / --config` | 配置档路径；缺省用随包的复盘全链路档 `skill_profile.yaml` |
| `--llm / --no-llm` | 是否走 LLM 标签与根因（默认开） |
| `--delphi-review / --no-delphi-review` | 两处 Delphi 复审开关；缺省按配置档=全开 |
| `--fresh` | 忽略本地缓存，强制重拉重跑 |
| `--sql-task-no` | SQL 脚本取数的单号覆盖（#51） |

退出码：`0` 成功 / `1` 配置校验未通过或分析失败 / `2` 参数用法错误或缺 LLM 凭据 /
`3` 内部渲染缺失。辅助阶段（rules/code_change/standards_match、delphi_review）失败时
产物照出且 `stage_status` 标注、退出码仍为 0。

### fault-review publish（结论回写内部平台，默认 dry-run）

把本地复盘产物里的结论**只在国内 dev/test/mgr 与国际三源都为空时**写回内部平台；写之前
必查权限、必取单号级锁。`publish` **不进 skill 分发面**，避免自动化误触写回。

```bash
fault-review publish <urId> --user-id <内部平台用户ID>            # 默认 dry-run：只预览
fault-review publish <urId> --user-id <id> --dry-run            # 显式等价写法
fault-review publish <urId> --user-id <id> --apply -o ./output  # 真正写入（需双钥匙）
```

| 参数 | 说明 |
| --- | --- |
| `<urId>` | 内部平台故障单号（十进制，位置参数） |
| `--user-id` | 写入人 userId（十进制正整数，**必填**；不从配置/令牌推断，缺省即退出 2） |
| `--apply` | 真正写入；缺省为 dry-run |
| `--dry-run` | 显式声明只预览（与 `--apply` 互斥） |
| `-o / --output-dir` | 产物根目录（默认 `./output`，读 `<目录>/review/review_<单号>.json`） |

**双钥匙**：`--apply` 需要环境变量 `DEVCLOUD_WRITEBACK_ALLOW` 精确等于 `1`（区分大小写、
不 strip）；CI 环境（`CI` / `GITHUB_ACTIONS` 为真）一律拒写。dry-run 只读该变量生成提示行，
不因它拒跑。

**目录**（均在仓库根下，与 cwd 无关）：锁与未确认标记 `output/publish-locks/`；
审计 `output/publish-audit/YYYY-MM.jsonl`（北京时间分片，每次执行最多一行）。`ts` 为
北京时间 `+08:00`。

**共享卷/网络盘禁用 `--apply`**：UNC 路径与 Windows 网络驱动器（`DRIVE_REMOTE`）由 CLI
自检并拒绝；卷类型不可判同样 fail-closed。POSIX 上的 NFS 等网络挂载**没有通用探测手段**，
由部署方签字接受（多副本/NFS 上的 `--apply` 属发布阻断）。发布前跑
`python scripts/check_publish_lock_root.py` 自检锁目录与仓库根同一 `st_dev`。

**出现 `output/publish-locks/<单号>.uncertain` 时**：说明上一次写入结果未知。先**强制刷新**
内部平台页面（必要时等一两个缓存周期），核对结论是否已落库——**仍为空才删标记重跑**，禁止
未核对接除。`stale=true` 的锁同理：当日记工单并指定核对人，3 个工作日未清升级。

**误写处置（无删除端点，四步）**：① 用 `task_id` + `ts` + `conclusion_chars` 与正文前 60
码点定位（成功写入的 stdout 不含正文，取同一产物的 dry-run 预览或本地重建；哈希只用于本地
对账）；② 管理员在内部平台页面手工删除该结论；③ 重跑一次 dry-run 复核页面已空；④ 登记工单。
`artifact_sha256` 是**内容指纹**：文件来源与缓存来源不必相等，按审计里的 `artifact_path`
区分，不要跨来源比对。

**审计目录不可写**时命令仍按业务终态退出，只在 stderr 警告——此时追溯能力下降，生产环境
应巡检 `output/publish-audit/` 可写性。发布前另需核对：workflow 全文不含
`DEVCLOUD_WRITEBACK_ALLOW`，代码里没有自动开启路径。

### fault-review-check 自检

独立自检入口，检测凭据与连通性，输出机器可读行：

```bash
fault-review-check
# ok token 凭据有效
# ok llm-connect 网关可达（https://llm-gateway.example.com）
# skip embedding EMBEDDING_API_KEY 未配置（规范匹配自动退化关键词+LLM）
# 若某必需项失败：
# FAIL token 凭据类 AuthenticationError(...)
# FAIL llm-connect 连通类 端点不可达（ConnectError）
```

退出码：全部必需项通过=0；任一必需项失败=2。探测超时 10s，内网不可达给出排查指引。

## API 服务部署

以服务形式暴露分析能力，供其他系统/前端调用：

```bash
# 启动（先确保 .env 已配置）
fault-analyzer-api
# 或
python -m src.api.server
```

`fault-analyzer-api` 会先加载 `.env` 再读 API 服务开关。默认监听 `0.0.0.0:8000`。

认证默认 **fail-closed**：未配置 `API_VALID_TOKENS` 时拒绝所有请求，需显式设
`API_ALLOW_UNAUTHENTICATED=true` 才能免认证（仅限本地开发）。CORS 默认拒绝、文档端点
默认关闭、`/analyze/batch` 每次最多 1000 个去重后的 task ID、Uvicorn access_log 默认关闭。

健康检查：`GET /health`。完整接口与认证说明见 [`docs/API_SERVER_README.md`](API_SERVER_README.md)。

## 规范库说明

规范库（开发规范文档，用于规范匹配与违规检测）有三份 `*_standards.json`：
`java_coding_standards` / `security_standards` / `database_design_standards`。

**#48 方案 A 后规范库随 wheel 分发**（`pyproject.toml` 的 `force-include` 把它打进
`src/data/standards/production/`）。`_get_default_data_dir()` 的探测顺序：

1. 仓库根 `data/standards/production`（源码检出 / editable 安装的真实位置）
2. 包内 `src/data/standards/production`（wheel 安装态，随包分发）
3. 回退 `data/standards/mock`（开发样例，非产线）

因此**源码检出与 wheel 安装都不必设 `STANDARDS_DATA_DIR`**；仅当你想用另一套规范库时
才显式设它指向含 `*_standards.json` 的目录。

> 历史病灶（#48 修复前）：wheel 不含 `data/`，pip 装完规范库整块为空、只一行 WARNING，
> 产物 `standard_matches` 静默空白——那是"没有规范可比"，不是"这单没违规"。

## 数据与缓存

- **缓存**：SQLite（默认 `./data/cache/cache.db`）。缓存里只有故障单**原始数据**，
  分析结果从不落缓存，每次运行都重算。
- **产物**：`fault-review` 默认写 `./output/review/review_<urId>.{json,html}`；
  `fault-analyzer analyze batch` 默认写 `./output/`。
- **回写状态**：`output/publish-locks/`（单号级锁 `<单号>.lock` 与未确认标记
  `<单号>.uncertain`）、`output/publish-audit/YYYY-MM.jsonl`（审计，北京时间分片）。
  二者都是**本机状态**，不要随产物一起分享；`.uncertain` 不可手工批量清理（见 publish 节）。
- **规范库**：见上节。

> `data/` 下可能含内部平台抓取的真实故障数据与 `output/` 下的复盘产物——**分享前按团队
> 数据出口规范处理，不要提交进任何仓库**。

## 日志

日志装配的唯一入口是 `src/utils/logger.py::setup_logging()`（#12），两个进程入口都已
按 `AppConfig.logging` 调它。不要手写 `logger.remove()` + `logger.add()`。

```bash
export LOG_LEVEL=INFO
export LOG_FORMAT=json          # 生产：每行一条 JSON，可被采集器直接 parse
export LOG_FILE=./logs/app.log  # 可选文件 sink：10MB 轮转、保留 7 天
```

## 常见问题

### Q: 升级代码后 `fault-review` 命令不在了 / 还是旧版？

console 脚本在 `pip install` 那一刻注册。源码改了要重跑 `pip install -e . --no-deps`；
已有 venv 升级后同理。

### Q: 启动报"缺 DEVCLOUD_ACCESS_TOKEN"？

`DEVCLOUD_ACCESS_TOKEN` 是必填。在**当前工作目录**的 `.env` 填它（`_load_env_file()` 从当前目录
加载 `.env`；也可直接导出环境变量）。`fetch` / `analyze` / `fault-review` 在缺失时会
fail-closed 拒绝启动，不产出缺凭据的假产物。

### Q: 填了 `LLM_API_KEY` 但没填 `LLM_BASE_URL`？

程序拒绝启动（fail-closed，退出码 2）。这是有意设计——防止内部故障数据被静默送往公网。
`config/config.yaml` 与 skill 档已把 `base_url` 写死内网 example_platform 网关，所以通常只需
在 `.env` 填 `LLM_API_KEY` 即可，`LLM_BASE_URL` 会落到内网默认。

### Q: 只要规则初筛、不调 LLM 怎么跑？

`fault-review <urId> --no-llm`。把 `LLM_API_KEY` 留空也等效（降级为纯规则模式），但此时
产物 `conclusion_review` / `delphi_review` 为 `null`（"一次都没复核"，不是"复核通过"），
`degradations` 里会注明。

### Q: 生产环境用哪个日志格式？

`LOG_FORMAT=json`。每行一条 JSON（loguru serialize，含完整 traceback 与绑定字段），
可直接喂给日志采集器。

### Q: 要不要 Docker/K8s？

项目自身没有 Dockerfile 或 k8s 清单，它是一组 Python CLI + 一个 FastAPI 服务。若必须
容器化，按通用 Python 应用封装即可，本文档不提供虚构的现成配置。

---

**最后更新**: 2026-10-13（对齐 v0.8.0：删虚构容器化章节、修 LLM_PROVIDER/gpt-4 失真、
规范库随 wheel 分发口径、补 fault-review/fault-review-check 命令形态）