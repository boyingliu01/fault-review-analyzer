# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

**Fault Review Analyzer (故障复盘分析工具)** — An AI-driven pipeline that clusters similar bugs/incidents and discovers root causes without pre-defined labels. It fetches task data from a REST API, preprocesses text, generates vector embeddings via multiple providers (OpenAI, Zhipu, Volcengine, local sentence-transformers), applies HDBSCAN density-based clustering, followed by LLM-based labeling and root cause analysis.

## Development Commands

```bash
# Install in editable mode with dev dependencies
pip install -e ".[dev]"

# 质量门禁随仓库开箱生效（.git/hooks/pre-commit 由 xp-gate 生成，加载 githooks/gate-*.sh）。
# ⚠️ 不要运行 `pre-commit install` —— 它会覆盖 xp-gate 钩子，使全部质量/安全门禁静默失效。
# 详见 AGENTS.md 的 "Setup & Environment" 与 "Security & Data Handling"。

# Copy environment template and fill in keys
cp .env.example .env

# Run all tests with coverage
pytest tests/ -v --cov=src

# Run a single test file
pytest tests/test_clustering.py -v

# Linting and formatting
ruff check src/ tests/
ruff format src/ tests/

# Type checking
mypy src/

# Run full pre-commit hook suite
pre-commit run --all-files
```

The CLI entry point after install:
```bash
fault-analyzer --help
# Common subcommands: fetch --task-id <id>, analyze --task-id <id>, report --task-id <id> --output ./output
```

Run the Streamlit dashboard:
```bash
streamlit run src/ui/streamlit_app.py
```

Run the batch analysis scripts directly (no install required):
```bash
python scripts/run_all_parallel.py all   # Fetch + analyze all tasks (writes output/progress_<urId>.json)
```

## Architecture

Data flows through a five-stage pipeline orchestrated by `src/analyzer/pipeline.py` (`AnalysisPipeline`):

1. **Fetch** (`src/api/`) — `APIClient` (async context manager, httpx) fetches task/bug records and persists them in SQLite cache with TTL via `CacheManager`.
2. **Preprocess** (`src/preprocessor/`) — `DataPreprocessor` extracts text segments and combines them into a single string per task.
3. **Embed** (`src/embedding/`) — `EmbeddingGenerator` supports multiple providers (OpenAI, Zhipu, Volcengine, local) in async batches.
4. **Cluster** (`src/clustering/`) — `ClusterAnalyzer` runs HDBSCAN and emits clustering results.
5. **Analyze** (`src/analyzer/labeling/`, `src/analyzer/reasoning/`) — `LabelGenerator` assigns categories via LLM; `RootCauseAnalyzer` produces structured analysis.

### Module Layout

| Module | Description |
|---------|-------------|
| `src/analyzer/pipeline.py` | Main orchestration, coordinates all components |
| `src/analyzer/labeling/` | LLM-based intelligent label generation |
| `src/analyzer/reasoning/` | LLM-based root cause analysis |
| `src/api/` | REST API client for fetching task data |
| `src/clustering/` | HDBSCAN clustering algorithm implementation |
| `src/embedding/` | Multi-provider embedding generation |
| `src/preprocessor/` | Data cleaning and formatting |
| `src/rules/` | Rule-based violation detection engine |
| `src/report/` | Report generator with Jinja2 templates |
| `src/feedback/` | Feedback collection and recurrence detection |
| `src/visualization/` | Chart generation (Plotly) and scatter plots |
| `src/ui/streamlit_app.py` | Streamlit Web application |
| `src/config/manager.py` | Configuration manager (YAML + env vars) |
| `src/cache/manager.py` | SQLite cache management |
| `src/knowledge/manager.py` | Development standards management |
| `src/core/models.py` | Shared data models across analysis layer |
| `src/cli/` | Typer 命令行入口（fetch / analyze / report / config / cache / recurrence） |
| `src/publish/` | 对外发布链（产物打包、审计留痕、云端上传、模板渲染） |
| `src/utils/` | 横切工具（原子写、熔断器、限流、日志、可选依赖懒加载） |
| `src/analysis/` | Independent analysis modules (violation, root cause, improvement) |
| `src/analysis/root_cause/` | 深度根因分析模块（5层追问机制） |

### Root Cause Analysis Module (`src/analysis/root_cause/`)

**功能**：基于故障单信息 + 现有复盘结论，进行5层深度根因挖掘

**核心组件**：
- `models.py` - 数据模型（FaultAnalysisInput / RootCause / ActionableImprovement / RootCauseAnalysisResult）
- `prompts.py` - Prompt模板（5层分析、追问机制）
- `analyzer.py` - 分析服务（**`RootCauseAnalyzer`**）
- `improvement_validator.py` - 改进措施的"可落地性"三态判定（vague / actionable / unsure）

**使用方式**：
```python
from src.analysis.root_cause import RootCauseAnalyzer, FaultAnalysisInput, ExistingFaultAnalysis

analyzer = RootCauseAnalyzer(llm_provider)
result = await analyzer.analyze(fault_input, existing_analysis)
```

⚠️ **类名以 `src/analysis/root_cause/__init__.py` 的导出为准**，不要按记忆写
（本节曾写作 `DeepRootCauseAnalyzer`，实际不存在——照着抄会 ImportError）。

**Pipeline集成**：
```python
# 在 pipeline.py 中使用
config = PipelineConfig(analyze_root_cause_deep=True)
result = await pipeline.run(task_no, config)
# result.deep_root_causes 包含深度根因分析结果
```

### Coding Conventions

- Max line length: **100** (enforced by Ruff formatter)
- Logging: use **`loguru`** (`from loguru import logger`)
- File paths: prefer **`pathlib.Path`**
- Commit messages: Conventional Commits (`feat`, `fix`, `chore`, `test`, `docs`)

## Configuration

Configuration is loaded from `config/config.yaml`（仓库根优先，其次 cwd）with environment
variable overrides（环境变量赢过文件，`.env` 同样从仓库根解析）:

```bash
# 内部平台认证
DEVCLOUD_ACCESS_TOKEN=<devcloud-access-token>

# LLM configuration
# 无 LLM_PROVIDER：该配置项已删除（#28），端点完全由 LLM_BASE_URL 决定
LLM_MODEL=doubao-seed-1-8-251228
LLM_API_KEY=...
LLM_BASE_URL=https://ark.cn-beijing.volces.com/api/v3

# Embedding configuration
EMBEDDING_PROVIDER=volcengine
EMBEDDING_MODEL=doubao-embedding-vision-251215
EMBEDDING_API_KEY=...
EMBEDDING_BASE_URL=https://ark.cn-beijing.volces.com/api/v3
```

Key config sections:
- `api.api_key` — 内部平台访问令牌 (DEVCLOUD_ACCESS_TOKEN)
- `llm.model` / `llm.base_url` — LLM 模型与端点（**无 `llm.provider`**：该字段已按 #28 删除，
  它从不影响行为，端点只由 `base_url` 决定）
- `embedding.provider` / `embedding.model` — Embedding provider and model（**真分发**，与上面相反）
- `clustering.min_cluster_size` — HDBSCAN minimum cluster size (default: 5, ge=2)
- `clustering.metric` — Distance metric (cosine)
- `cache.ttl` — SQLite cache TTL in seconds (default: 86400)

**校验（M5-3 已落地）**：`ConfigManager.load()` 默认 fail-closed —— `api` 段缺凭据即拒绝启动，
`llm` / `embedding` 按"能力是否启用"分段校验（key 留空 = 显式不用，合法）。数值区间与枚举白名单
只写在 `src/config/models.py`，`ConfigValidator` 只管必填与跨字段一致性。不访问内部平台的入口
（`report` / `cache` 子命令）须显式 `load(validate=False)`。凭据**只走环境变量**：
`fault-analyzer config set` 拒绝写任何 `*_api_key`（默认路径写的是仍在版本库内的 `config/config.yaml`）。
详见 `AGENTS.md` 的"配置口径"。

## Data Storage

- **SQLite Cache**: `./data/cache/cache.db` — API response cache (TTL: 24 hours)。
  ⚠️ 路径以 `config.cache.db_path` 为准（实测默认值是 `./data/cache/cache.db`，**不是**
  `./data/cache.db`）。本行曾写后者，害得按文档查缓存的人对着一个 12 KB 的无关文件得出
  "缓存是空的"的错误结论（实测：真库 60 MB / 11 条任务，那个字面路径下的库 0 条）。
  核对一律用 `ConfigManager().load().cache.db_path`，不要信文档里的字面路径。
- **Image Evidence**: `./output/cos_images/` — Downloaded fault screenshots + vision-LLM extracted evidence cache
- **Rules**: built-in rules live in the `BUILTIN_RULES` constant (`src/rules/engine.py`) — not in
  a `src/rules/builtin/` directory (that package was removed with #36/#65; external rule
  directories come from `rules.custom_paths` / `RULES_CUSTOM_PATH`, default `data/rules/custom/`)
- **Standards**: `data/standards/` — JSON-formatted development standards
- **Reports**: `./output/` — Analysis reports (configurable)

## Test Data

### Fault/Bug Lists (故障单列表)

| File | Description |
|------|-------------|
| `故障单列表.xlsx` | 完整故障单号列表（仅缺陷单号列） |
| `data/测试用故障单号列表.xlsx` | 测试用故障单号列表 |

条数随业务增长，**不要在这里抄**；要值就现场数（`pandas.read_excel(...)` 的行数）。

**故障单号样本（前10条）：**
```
900010, 900009, 900008, 900007, 900006, 900005, 900004, 900003, 900002, 900001
```

**示例：有代码变更的故障单（isCommitCode=Y）**：
- `900001` - reconnection复装业务更换卡类型问题
- `900004` - 创建唯一索引和主键约束

### 开发规范文档

**规范库有两个来源，不要混为一谈**：

| 来源 | 输入 | 产物 |
|---|---|---|
| 旧 PDF 管道 | `docs/规范库内容.txt`（**公开仓不含**——.gitignore 排除，见 private 仓） | `java_coding_standards.json` / `security_standards.json` |
| **在线规范库**（现行主链路） | `data/standards/online-source/docs/*.md` | 其余全部 `*_standards.json` |

在线链路：`scripts/fetch_standards_public.py` 拉取 → `scripts/parse_online_standards.py` 解析
→ `scripts/gen_standards_provenance.py --write` 登记出处。**条数以现场读文件为准**
（`data/standards/production/standards_provenance.json` 的 `shipped_count`），本节不抄数字。

🔴 **#63 已核实的边界（2026-10-06）**：入库那 143 条**不是**当前 `scripts/parse_standards.py`
从登记输入能跑出来的结果——重跑只得 **132** 条，另有 **11 条**只在入库文件里（其中 3 条
连来源都定位不到），116 条存在字段漂移，8 条带着 PDF 页脚串（"版权所有"等）⇒ 入库那份出自
更早的"直接吃 PDF 文本层"的管道。**引用规范库时不得再说"143 条=源 PDF 完整提取"。**
逐条出处状态在这里判假：

```bash
python scripts/gen_standards_provenance.py --check      # 清单 == 现实（含逐条理由）
python scripts/gen_standards_provenance.py --stability  # 重跑两次 byte 一致（AC1）
python scripts/gen_standards_provenance.py --write      # 规范/输入/登记表变过后重生成
```

清单产物 `data/standards/production/standards_provenance.json` **随规范库一起入库**，
且**故意不匹配** `*_standards.json`（那个 glob 是运行时装载面与测试取证面）。
改规范库或改 `parse_standards.py` 之后必须重生成并一起提交，否则
`tests/knowledge/test_standards_provenance.py` 当场判红（清单陈旧与静默缩水都能报）。

**关键规范章节**（⚠️ 下表取自**不入库**的公司规范 PDF（212 页）文本层，
该 PDF 不在 git 索引里 ⇒ 换机无法逐字复核，章节↔id 的对应关系属"仅 id 字面串可辨认"，
不是已核实事实。逐条可复核的出处一律看上面那份清单）：
- 2.1 集合处理（J000000-J000013）：hashCode/equals、subList、Map遍历、ConcurrentModificationException等
- 2.2 并发处理（J000014）：单例线程安全
- 3.1 内存管理（J000107-J000113）：对象引用、内存回收、SQL拼装
- 3.2 并发集合（J000114-J000119）：线程安全集合、ArrayList初始化容量
- 3.3 字符串处理（J000120-J000123）：字符串连接、字符遍历
- 3.4 并发编程（J000124-J000127）：正则预编译、synchronized优化
- 3.5 IO处理（J000127）：try-with-resources资源关闭
- 安全篇：输入校验、异常行为、SQL注入防护

### Swagger API Data Source

接口文档：内部平台的 OpenAPI 定义（`swagger.json`，`.gitignore` 排除，不入库）

**API调用前缀**：
```
Base URL: https://platform.example.com
Prefix: /portal/ai-gateway/devspace
完整路径示例: POST https://platform.example.com/portal/ai-gateway/devspace/rpc/v3/bug/{taskNo}/detail
```

**内部平台文档中心 (docs.example.com)**：
- 独立于研发管理 API 的文档系统
- 需要 Bearer Token 认证（已配置在 `.env` 的 `DEVCLOUD_ACCESS_TOKEN`）
- 返回 HTML 需要 JS 渲染后才能获取实际内容
- 无法通过 API 直接获取文档内容（需模拟浏览器渲染）

**核心查询接口（按taskNo/taskId）：**

| # | 接口名称 | 方法 | 路径 | 备注 |
|---|---------|------|------|------|
| 1 | 任务单详情 | POST | `/rpc/v3/work-item/{taskNo}/detail` | |
| 2 | 需求单详情 | POST | `/rpc/v3/user-story/{taskNo}/detail` | |
| 3 | 缺陷单详情 | POST | `/rpc/v3/bug/{taskNo}/detail` | ✅ 已验证 |
| 4 | 事务单详情 | POST | `/rpc/v3/task/task-no/{taskNo}` | |
| 5 | 操作历史 | POST | `/task/{taskId}/action` | ⚠️ 可能返回404 |
| 6 | 评论列表 | POST | `/task/{taskId}/comment` | ⚠️ 可能返回404 |
| 7 | 验收点 | GET | `/task/{taskId}/review` | ⚠️ 可能返回404 |
| 8 | 影响评估 | GET | `/task/{taskId}/impact` | ⚠️ 可能返回404 |
| 9 | 代码分支 | POST | `/rpc/v3/task-branch/{taskNo}/commit-range` | ⚠️ 可能返回空 |
| 10 | 代码变动 | POST | `/rpc/v3/task-branch/{taskNo}/changes/content` | ⚠️ 可能返回空 |
| 11 | 工时汇总 | GET | `/task/{taskId}/work-hour/summary` | ⚠️ 可能返回404 |
| 12 | 评审纪要 | GET | `/task/audit-summary/{taskAuditSummaryId}` | |
| 13 | 故障复盘结论 | POST | `/rpc/v3/{taskNo}/inter-analysis` | ✅ 已验证 |

**备注**：
- ✅ 已验证 - 接口已测试可用
- ⚠️ 可能返回404 - 测试环境Swagger文档与实际接口可能不一致，需联系研发确认

### 故障复盘数据接口返回字段

**接口**：`POST /rpc/v3/{taskNo}/inter-analysis`

返回结构：
```json
{
  "data": {
    "taskNo": "900001",
    "apiDevTaskAnalysis": {
      "ownerTeamName": "团队A",
      "analysisCatalog": {"name": "研发环节", "nameEn": "Development Phase"},
      "analysisCatalogDetail": {"name": "正常场景遗漏", "nameEn": "Missing normal scenarios"},
      "reason": "详细原因描述...",
      "conclusion": "考虑其他涉及虚拟卡换卡的场景",
      "improveStage": "代码重构+自动化单元测试",
      "improveUserDto": {...},
      "createUserDto": {...},
      "createdTime": "2025-12-25 15:19:54"
    },
    "apiTestTaskAnalysis": {
      "ownerTeamName": "团队B",
      "analysisCatalog": {"name": "测试设计类", "nameEn": "Test Design Category"},
      "analysisCatalogDetail": {"name": "关联场景考虑不全", "nameEn": "Incomplete Consideration of Related Scenarios"},
      "reason": "详细原因描述...",
      "conclusion": "梳理esim相关业务整理专题",
      "improveStage": "模块测试",
      "improveUserDto": {...},
      "createUserDto": {...},
      "createDate": "2025-12-30 10:42:55"
    },
    "apiMgrTaskAnalysis": {
      "testImproveStage": "模块测试",
      "devImproveStage": "代码重构+自动化单元测试",
      "createUserDto": {...},
      "createDate": "2026-01-14 22:30:31"
    }
  }
}
```

## Testing

Test coverage threshold: **`pyproject.toml` → `[tool.coverage.report] fail_under`** is the single
source of truth; pytest-cov reads it automatically, so never re-pass `--cov-fail-under` on the CLI or in CI.
**不要在这里抄阈值数字或当前覆盖率**——它们是易变值，抄一份就是下一次漂移的起点；要值就现场读
（`grep fail_under pyproject.toml` / `pytest --cov` 的 TOTAL 行）。
Excludes `src/cli/*`, `src/ui/*`, `tests/*` and all `__init__.py`.

### Test Structure

```
tests/
├── test_*.py           # Unit tests for individual modules
├── analysis/           # Analysis module tests
├── api/               # API client tests
├── feedback/          # Recurrence detection tests
├── knowledge/         # Standards manager tests
├── visualization/      # Visualization tests
├── ui/                # Streamlit component tests (mock-based)
├── e2e/               # End-to-end tests (Playwright + real/simulated flows)
│   ├── cli/           # CLI command tests (fetch, analyze, report)
│   ├── pipeline/       # Phase1/Phase2 integration tests
│   ├── ui/            # Streamlit UI tests (requires playwright)
│   └── fixtures/      # Shared test fixtures
└── integration/       # Two-phase pipeline integration tests
```

### Running Tests

```bash
# All tests with coverage
pytest tests/ -v --cov=src

# Single test file
pytest tests/test_clustering.py -v

# E2E tests (excludes UI - requires playwright browser)
pytest tests/e2e/cli/ tests/e2e/pipeline/ -v

# E2E tests including UI (requires: pip install -e ".[e2e]" && playwright install chromium)
pytest tests/e2e/ -v

# Specific E2E category
python tests/e2e/run_e2e_tests.py --cli      # CLI tests only
python tests/e2e/run_e2e_tests.py --pipeline # Pipeline tests only
python tests/e2e/run_e2e_tests.py --ui       # UI tests only (headed mode)
```

### E2E Test Categories

| Category | Path | Description |
|----------|------|-------------|
| CLI | `tests/e2e/cli/` | Tests for `fetch`, `analyze`, `report` commands |
| Pipeline | `tests/e2e/pipeline/` | Phase1 (prepare) and Phase2 (analyze) integration |
| UI | `tests/e2e/ui/` | Streamlit app with real browser (Playwright) |

## Development Workflow

1. **Specification** — Edit `.speckit/specify.md`
2. **Planning** — Edit `.speckit/plan.md`
3. **Tasks** — Edit `.speckit/tasks.md`
4. **Implementation** — Follow TDD: write failing test → implement → refactor
5. **Analysis** — Edit `.speckit/analyze.md`
6. **Review** — Use `code-review-checklist.md` before committing

Quality gate before commits:
```bash
ruff check src/ tests/     # Linting
ruff format src/ tests/    # Formatting
mypy src/                  # Type checking
pytest tests/ -v --cov=src # 阈值由 pytest-cov 自动读 pyproject 的 fail_under，不要在命令行重复传
```

## Known Issues

以下四条原文于 2026-09-18 逐条复核（**四条里三条是假的**，保留此句是为了提醒后来人：本节此前
承载的是"记忆"而不是"事实"）。当前状态：

1. ~~**Duplicate ClusteringResult** — `src/core/models.py` 与 `src/analysis/clustering.py` 各定义一份且互不相容~~
   **已不成立**：全仓 `git grep "class ClusteringResult" -- src` **0 命中**（连名字都不存在）；
   实际只有 `src/core/models.py:213 class ClusterResult` 一处定义，`src/clustering/models.py:16` 是
   `DimensionReductionResult`。无重复类型。**2026-10-06 追加**：`src/analysis/clustering.py` 本身
   也已删除（#60 实测它在 `src/` 内零读者，与在产的 `src/clustering/analyzer.py` 是同族重复实现），
   ⇒ 这条现在连"两份"都不存在了，聚类能力唯一事实源是 `src.clustering`。
2. **E2E Test Dependencies**（真实）— UI E2E 需要 `pip install -e ".[e2e]"`（`pyproject.toml:69` 的
   `e2e` extra 含 `pytest-playwright` / `playwright`）并 `playwright install chromium`。
   另注：`pyproject.toml:89` 的 `addopts` 已带 `--ignore=tests/e2e/ui`，UI E2E **默认不跑**。
3. ~~**Pre-commit** — 需要环境变量里的 API key 才能完整校验~~ **不成立**：`githooks/` 全目录
   `git grep "api_key\|API_KEY"` **0 命中**，xp-gate 九道门没有一项读 LLM/平台密钥（Gate 8 是
   **扫描**密钥，方向相反）。真实依赖是解释器与工具链：本机未激活 venv 时可能报
   `Gate MS: working python/python3 not found in PATH`（见 Setup & Environment 的 Windows 注意）。
4. ~~**test_excel.py** — 需要工作目录里的 `SQL缺陷分析结果.xlsx`，已从默认测试中排除~~ **不成立**：
   `tests/test_excel.py:14` 用 `tempfile.NamedTemporaryFile(suffix=".xlsx")` **自建**临时工作簿，
   不依赖任何仓库外文件；全仓 `git grep "SQL缺陷分析结果" -- tests` 0 命中；`addopts` 的 `--ignore`
   只排除 `tests/e2e/ui`，该文件在默认跑内。

## 内外部质量的定义

用户裁定（2026-12-15），需要频繁检查：

| 维度 | 达标标准 | 检查方式 |
|---|---|---|
| **内部质量** | 全仓代码全部符合 xp-gate 的质量门禁要求 | `xp-gate check .`；分项：ruff check + ruff format --check + mypy + `scripts/ccn_debt_report.py`（超标须为 0）+ `scripts/scan_zero_reader_assets.py`（零读者须为 0）+ pytest |
| **外部质量** | 没有 open issue，没有未关闭的已知缺陷 | `gh issue list --state open` 与 `gh pr list --state open` 均为空 |

两者都要达才算整体达标。内部全绿但 open issue 一堆，说明代码规范、问题没解决完。

详见 `AGENTS.md` 的「内外部质量的定义」。

## 公开仓形态

本仓库同时存在**两种形态**：内部形态（公司资产齐全）与公开形态（公司资产被
`.gitignore` 排除）。改动测试或打包配置前先读 `docs/公开仓运维备忘.md` ——
里面记了双判据（`HAS_REAL_STANDARDS` / `HAS_TRACKED_STANDARDS`）、
`force-include` 对缺失源必报错、以及"最低 Python 版本"等已踩过的坑。

公开前自检：`python scripts/check_public_ready.py`（任一击中即 exit 1）。

## Issue 面板与功能路标

见 `AGENTS.md`「Issue 面板与功能路标」与 `docs/ROADMAP.md` §0：**面板只放可判假的债与缺陷，
未开工特性一律进 `docs/ROADMAP.md`**（每条须写"当前代码已具备什么 + 重启条件"）。

## Important Notes

- Never commit API keys or tokens to version control
- Use `.env` file for sensitive configuration
- The `APIConfig.api_key` field is set via `DEVCLOUD_ACCESS_TOKEN` environment variable
- Async tests run under `asyncio_mode = "auto"` — no `@pytest.mark.asyncio` needed
