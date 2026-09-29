# AGENTS.md

This file provides guidance to Qoder (qoder.com) when working with code in this repository.

## Project Overview
**Fault Review Analyzer** - AI驱动的故障复盘分析工具，使用HDBSCAN聚类自动发现故障模式，通过LLM提取技术标签并识别规范冲突。

## Project Structure
```
src/
├── cli/              # Typer CLI入口 (fault-analyzer命令)
├── api/              # REST API客户端 (HTTPX异步)
├── analyzer/         # 分析流程编排与聚类
│   ├── labeling/     # LLM智能标签生成
│   └── reasoning/    # 根因分析推理
├── analysis/         # 独立分析模块
├── clustering/       # HDBSCAN聚类实现
├── embedding/        # Embedding生成
├── preprocessor/     # 数据清洗与格式化
├── cache/            # SQLite缓存管理
├── feedback/         # 反馈采集与复发检测
├── config/           # Pydantic配置管理
├── rules/            # 规范规则引擎
├── report/           # Jinja2报告生成
├── ui/               # Streamlit Web界面
└── utils/            # 工具函数

tests/                # pytest测试 (镜像src结构)
data/                 # 缓存数据与规则定义
output/               # 生成报告 (可安全清理)
```

## Setup & Environment
- Python >=3.10 (支持3.10/3.11/3.12)
- 安装: `pip install -e ".[dev]"`
- 配置: 复制 `.env.example` → `.env`，填写 API keys
- **配置口径（M5-3 已落地，2026-09-14）**：
  - 环境变量是唯一事实源；`.env` 与 `config/config.yaml` 都按**仓库根优先、cwd 次之**解析，且
    `override=False`（已导出的环境变量赢过 `.env` 文件）。从别的目录启动不再静默丢配置。
  - 无参 `ConfigManager()` 现在会读到仓库根 `config/config.yaml`（过去 `DEFAULT_CONFIG_PATH` 零读者，
    那套策展配置从未生效）。`tests/conftest.py` 用 `LOAD_DEFAULT_CONFIG = False` 关掉这条兜底以保持隔离。
  - `ConfigManager.load()` 默认 fail-closed 校验（`ConfigValidator` 必填/跨字段 + pydantic 区间/枚举，
    一次报全）。**缺 `DEVCLOUD_TOKEN` 会直接拒绝**；确实不访问研发云的命令（`report`、`cache` 子命令）
    必须显式传 `validate=False`，新增此类入口时同理，否则会被 api 段必填检查误伤。
  - 数值区间与枚举**只写在 `src/config/models.py`**，`ConfigValidator` 不重复实现（避免 `fail_under` 式
    双写漂移，有契约测试 `TestRangeChecksDelegateToPydantic` 钉住）。
  - `fault-analyzer config set` **拒绝写入任何 `*_api_key`**：默认路径解析后它写的就是**仍在版本库内**的
    `config/config.yaml`（见下方 Security 段）。凭据只走 `.env` / 环境变量。
  - 已知未覆盖：API 服务面 `src/api/dependencies.py:get_config_manager()` 不做校验（fail-closed 目前只
    覆盖 CLI；外送公网那条硬不变量由 `src/analyzer/llm_provider.py` 在构造点拦住）→ issue #27；
    `llm.provider` 是从不生效的装饰字段 → issue #28；`llm.temperature` 的"< 0.2"也只是文档约定。
    三项的处置与理由见 `docs/研发云集成改造方案.md` §4-3 末尾。
- Windows 注意: `scripts/sprint-gate.sh` 与 xp-gate 适配器按 `python` / `python3` 探测解释器，仅装 `py` 启动器（PATH 无 `python`）会触发 `Gate MS: working python/python3 not found in PATH` 并阻断；先激活虚拟环境或把 `.venv/Scripts` 加入 PATH。
- 质量门禁: 本仓库使用 **xp-gate** hooks，随仓库开箱生效、**无需手动安装**。
  - ⚠️ **"哪份钩子在跑"必须先确认**：`git config --global core.hooksPath` 在本机指向
    `~/.config/xp-gate/hooks`，此时 `.git/hooks/pre-commit` **不被执行**，且该目录下的
    `adapters/python.sh` 优先于仓库的 `githooks/adapters/python.sh`（查找顺序
    global flat → global nested → project）。实测后果：本地 Gate 5 输出的覆盖率阈值
    （`79.9%`）在本机任何可见配置里都不存在（`pyproject.toml` 是 82），且报告记
    `"coverage": "N/A"` 仍判绿 → issue #45。**推论：判"某门禁是否生效"时，先看执行的是哪份
    适配器，再读它的内容；改 `githooks/` 不等于改了本机实际跑的代码。**
  - ⛔ **本机当前一条钩子都不执行**（2026-09-29 实测，issue #53）：`.git/config` 的**本地**
    `core.hooksPath = E:/Study/LLM/Bug聚类分析/.git/hooks` 是 E→D 迁移留下的死路径
    （E 盘已并入 D），git 在目录不存在时不报错、只是**静默找不到钩子**：
    `git rev-parse --git-path hooks` 仍输出该 E: 路径，`git hook run pre-commit` 报
    `error: cannot find a hook named pre-commit`。⇒ **本仓库的"门禁通过"在任何时候都必须手工补跑**
    （ruff / mypy / pytest --cov / gitleaks 全历史 / `gen_secrets_baseline --check`），
    或以 `git hook run pre-commit` 自检钩子是否可达。修复需改 git config（禁止在会话里代改）：
    `git config --unset core.hooksPath` 回落到全局 xp-gate；换机/迁移后同类故障一律先跑这条自检。
  - ⚠️ **不要运行 `pre-commit install`** —— 它会覆盖 xp-gate 的 `.git/hooks/pre-commit`，导致全部质量/安全门禁（含 Gate 8 密钥扫描）失效。`.pre-commit-config.yaml` 当前为 INACTIVE 备用参考。

## Build, Test, and Development Commands

### CLI Commands
```bash
fault-analyzer --help                       # 查看所有命令
fault-analyzer fetch single <id>            # 获取故障数据
fault-analyzer analyze single <id>          # 分析故障
fault-analyzer analyze batch --output DIR   # 批量分析并落盘每单报告
fault-analyzer report generate <id> -f html # 渲染缓存结果（markdown/html/json，pdf 未实现）
```

### Testing (Important for Single Test)
```bash
# 运行所有测试
pytest -v --cov=src

# 运行单个测试文件
pytest tests/test_pipeline.py -v

# 运行单个测试类
pytest tests/test_pipeline.py::TestAnalysisPipeline -v

# 运行单个测试方法
pytest tests/test_pipeline.py::TestAnalysisPipeline::test_pipeline_init -v

# 按标记运行
pytest -m "not e2e" -v                    # 排除e2e测试
pytest -m "e2e" -v                        # 仅e2e测试

# 覆盖率检查 (阈值见下方 Coverage Requirements；勿在命令行重复传 --cov-fail-under)
pytest -v --cov=src --cov-report=term-missing
```

### Linting & Formatting
```bash
ruff check src/ tests/                    # 静态检查
ruff check src/ tests/ --fix              # 自动修复
ruff format src/ tests/                   # 格式化
mypy src/                                 # 类型检查
pre-commit run --all-files                # 可选：手动跑框架钩子（config 为 INACTIVE 参考；勿运行 pre-commit install，会覆盖 xp-gate 门禁）
```

## Code Style Guidelines

### Indentation & Line Length
- **4空格缩进** (非tab)
- **最大行长度100** (Ruff强制执行)
- Python 3.10+语法特性

### Naming Conventions
| 类型 | 规范 | 示例 |
|------|------|------|
| 模块/文件 | snake_case | `pipeline.py`, `root_cause_analyzer.py` |
| 类 | PascalCase | `AnalysisPipeline`, `PipelineConfig` |
| 函数/变量 | snake_case | `run_single()`, `task_data` |
| 常量 | UPPER_SNAKE | `DEFAULT_TIMEOUT`, `MAX_RETRIES` |
| 私有方法 | _前缀 | `_fetch_task()`, `_get_api_client()` |

### Import Style
```python
# 标准库
import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# 第三方库
import httpx
import numpy as np
import typer

# 内部模块 (src作为first-party)
from src.analyzer.pipeline import AnalysisPipeline
from src.api.client import APIClient
```

**Import规则:**
- 按标准库 → 第三方 → 内部模块分组
- 每组之间空一行
- 使用 `from src.xxx import xxx` 绝对导入
- 避免相对导入

### Type Hints (Mypy强制)
```python
# 必须添加类型注解
async def run_single(self, task_id: int) -> PipelineResult:
    ...

# 可选/Union类型
result: PipelineResult | None = None
data: dict[str, Any] = {}

# 列表/字典泛型
labels: list[dict] = []
task_ids: list[int] = []
```

**Mypy配置:**
- `disallow_untyped_defs = true` - 所有函数必须有类型
- `disallow_incomplete_defs = true` - 参数和返回值都必须注解
- `strict_optional = true` - 严格可选类型

### Error Handling
```python
# 自定义异常层次结构
from src.api.exceptions import (
    APIConnectionError,
    APIError,
    AuthenticationError,
    NotFoundError,
)

# 使用try-except处理预期异常
async def _request(self, method: str, endpoint: str) -> dict[str, Any]:
    for attempt in range(self.retry):
        try:
            response = await self._client.request(method, endpoint)
            ...
        except httpx.ConnectError as e:
            last_error = APIConnectionError(str(e))
            if attempt < self.retry - 1:
                await asyncio.sleep(2 ** attempt)
        except (AuthenticationError, NotFoundError):
            raise
```

### Dataclasses & Models
```python
@dataclass
class PipelineConfig:
    """Configuration for analysis pipeline."""

    use_cache: bool = True
    use_llm: bool = False
    output_path: Path = field(default_factory=lambda: Path("./output"))
```

### Path Handling
```python
# 使用pathlib代替os.path
from pathlib import Path

output_path = Path("./output") / f"report_{task_id}.md"
output_path.mkdir(parents=True, exist_ok=True)
```

### Logging
```python
from loguru import logger

logger.info(f"Processing task {task_id}")
logger.error(f"Failed to fetch task: {e}")
```

## Testing Guidelines

### Test Structure
```python
class TestAnalysisPipeline:
    """Test suite for AnalysisPipeline."""

    @pytest.fixture
    def mock_config(self):
        return MagicMock()

    def test_pipeline_init(self, mock_config):
        pipeline = AnalysisPipeline(config=mock_config)
        assert pipeline._config == mock_config

    @pytest.mark.asyncio
    async def test_run_single(self, mock_config):
        ...
```

### Async Testing
```python
import pytest

@pytest.mark.asyncio
async def test_async_operation():
    result = await async_function()
    assert result is not None
```

### Mocking
```python
from unittest.mock import AsyncMock, MagicMock, patch

with patch.object(pipeline, "_fetch_task", new_callable=AsyncMock) as mock_fetch:
    mock_fetch.return_value = mock_task
    result = await pipeline.run_single(12345)
```

### Coverage Requirements
- **门禁阈值 = `pyproject.toml` 的 `[tool.coverage.report] fail_under`（当前 82%），这是唯一事实源**
  - pytest-cov 会自动读取它，因此 CI 与 `githooks/adapters/python.sh` 都**不再**传 `--cov-fail-under`；
    在命令行重复传值会造成双写漂移（历史上 pyproject 是 79.9 而文档宣称 80%，两边都对不上）
  - 调阈值只改 pyproject，并同步更新其注释中记录的实测基线
- 实测基线: 86.45%（2026-09-14，`pytest tests/ -m "not e2e" --cov=src`，1892 passed）
- 排除: `src/cli/*`, `src/ui/*`, `tests/*`, 所有 `__init__.py`
- 使用 `pytest -v --cov=src` 验证

## Commit & PR Guidelines

### Conventional Commits
```
feat(api): add retry backoff for failed requests
fix(analyzer): handle missing task data gracefully
test(clustering): add edge cases for HDBSCAN
chore(deps): update pandas to 2.2.0
docs(readme): update installation instructions
```

### PR Requirements
- 描述意图和主要变更
- 引用相关task/issue ID
- 附测试证据 (`pytest`输出或覆盖率变化)
- UI/报告变更需附截图或示例

### Issue 面板与功能路标

**面板只放"可判假的债与缺陷"，特性意图放 `docs/ROADMAP.md`。** 分类判据表在
`docs/ROADMAP.md` §0，处置一条 issue 前按它走，要点：

- 关单必须留**逐条 AC 的判据注释**（附 commit 号与锁面测试名），不许只写"已完成"。
- AC 部分达成且缺口未另立 → **不关单**，把标题与正文收窄成剩余缺口（#18 即此例）。
- 纯特性、从未开工 → 关单并在 `docs/ROADMAP.md` 立条目，条目必须写"当前代码已具备什么"
  （`file:line` 实测）与"重启条件"，避免下次重造或误判成零起点。
- 人工验收类（#3 ~ #6）**永不因"看起来测过了"而关**：关单等于谎称已验收。
- **不要在文档里钉住会随提交漂移的计数**（如 `verify_delivery.py` 的 A1 条数、diff/equal 计数）：
  写一次就埋一条会腐烂的事实源，一律指向脚本当场输出。

## Security & Data Handling
- **禁止提交真实API密钥** - 使用 `.env` 文件管理（`.env` 已被忽略且未跟踪；⚠️ `config/config.yaml`
  虽被 `.gitignore:45` 的模式覆盖，却**仍在版本库内**——它在规则生效前就已提交，而 `.gitignore` 从不
  让已跟踪文件脱管。实测其 3 处 `api_key` 当前**全为空串**故无泄漏，但**在本机填入真实密钥即等于写进
  被跟踪文件**。如需本地配置，先 `git rm --cached config/config.yaml`，不要指望忽略规则生效。）
- **禁止提交生产故障数据** - 冒烟/演示一律使用 `sample_data/`（**合成** fixture：假 urId 900001+、虚构标题与 diff，由 `python scripts/gen_sample_fixtures.py --out DIR` 再生，可安全入库）
- **清理输出** - `output/` 内容分享前执行 `python scripts/sanitize_output.py`，导出到 `output-sanitized/`：真实单号一致性映射、邮箱与私网 IP 打码；内网域名与客户名经 `SANITIZE_INNER_DOMAINS` / `SANITIZE_CUSTOMER_NAMES`（或 `--inner-domains` / `--customer-names`）注入占位——**脚本自身零硬编码机密**，映射表仅本机打印，勿随导出物分享。
- **密钥检测（M4 三件套已于 2026-09-14 全部落地，不要再按"待落地"描述）**:
  - gitleaks — xp-gate **Gate 8** 主防线，**fail-closed**：本机未安装或异常退出一律 `exit 1` 阻断提交（附安装指引），
    不再 SKIP 放行（`githooks/gate-8.sh:48-62`）。本机经 winget 装有 gitleaks 8.30.1，其包目录已在注册表用户 PATH，
    **新开终端**即可直接解析，无需会话级 export。
  - detect-secrets — 已并入 Gate 8 作**次要防线**（基线比对，仅拦 `.secrets.baseline` 之外的新增密钥）；
    基线由 `python scripts/gen_secrets_baseline.py` 跨平台重生成，重跑后须 `git add`。
    版本锁在 pyproject dev extra，**必须同时满足两条**：与 `.secrets.baseline` 的 `version` 一致
    （`--check` 不一致即 exit 2，已由 `tests/test_dependency_hygiene.py::TestSecretsPinMatchesBaseline` 锁住），
    且**必须是公共 PyPI 上真实存在的版本**——曾锁 `==1.5.47`（本机一份无 dist-info 的手工拷贝，
    公共索引只到 1.5.0），CI 五个 job 全部死在 `pip install -e ".[dev]"`，本地完全看不出来（2026-09-18 实测）。
    ⚠️ 本机 PATH 上仍是那份 1.5.47（插件集与关键字规则都不同于 1.5.0），本地 `--check` 会 exit 2、
    本地 Gate 8 的 `detect-secrets-hook` 用的也不是锁定的工具 → issue #46。
  - `.gitleaks.toml` allowlist 已收紧：`docs/.*` 与 `output/.*`、`__pycache__/.*` 等全域豁免**已删除**，
    现仅保留 3 组语义明确的豁免（入库的占位符/样例文件、`.qoder/` 工具缓存、扫描基础设施自引用）；
    bare 32-hex 规则改为要求 `api_token`/`access_token`/`auth_token` 关键字上下文，以免把 commit SHA 误报为令牌。
  - CI `security` job（`.github/workflows/ci.yml`）：`python scripts/gen_secrets_baseline.py --check`
    基线核对（检出基线外新密钥即 `exit 1`；**不要退回 `detect-secrets scan --baseline` 那种写法——
    它只把更新后的基线打到 stdout，恒退出 0，当门禁是摆设**）+ gitleaks **8.30.1 固定版本**（与本机对齐）
    全历史 `detect --redact --exit-code 1`。本机全历史实测 no leaks found / exit 0。
  - ⚠️ **detect-secrets 的枚举面在非 git 目录里是空的**：`scan` 默认只走 `git ls-files`，非 git 目录
    下它仅往 stderr 警告一句，然后产出**空 results 并 exit 0**（2026-09-29 #41 实测）。交付构建器要在
    临时目录里重生成 `.secrets.baseline`、A6 要在临时 staging 上跑 `--check`，若沿用默认枚举就会得到
    "空基线 + 永远绿的比对"——两个门禁同时变摆设。现由 `gen_secrets_baseline.scan_tree` 的
    `_git_lists_tracked_files` 判据自动补 `--all-files`（仓库根不变，仍走 git 跟踪面；顺带修掉
    "库内未跟踪目录只扫到与跟踪文件同名的那些"的漏扫），A6 另加"基线非空却报 0 处扫描即判红"的
    非空性守卫。**验收任何密钥类门禁时，两个方向都要验：该绿要绿，且扫描条数非零。**
  - ⚠️ **同名病灶第二处：`core.quotepath` 让中文名文件整体不进扫描面**（2026-09-29 #41 同批实测）。
    git 默认把非 ASCII 路径转义成 `"docs/\347\240\224..."`，detect-secrets 拿它与遍历时的真实路径对不上，
    于是 **4 个中文名文件（含 `docs/研发云集成改造方案.md` 的 `api_key` 合成占位、竞赛材料、skill 手册）
    整库扫描静默漏检**，单文件扫描却能抓到；旧基线 39 个键零非 ASCII 就是旁证。现由
    `gen_secrets_baseline._scan_env()` 注入 `GIT_CONFIG_COUNT/KEY_0/VALUE_0`（git ≥ 2.31）关闭该转义。
    **推论：对"某文件明明有问题却没被扫出来"类现象，先怀疑枚举面，再怀疑规则面。**
  - ⚠️ gitleaks 缺口精确定位（8.30.1 实测，逐形态见 issue #40）：带 `*_API_KEY=` 上下文 + **高熵随机值**
    会被 `generic-api-key` 抓到（这就是 M2 验收"放个假 key 必须变红"已达成）；漏的是两类——
    ①**无关键字上下文的裸 key**（默认 `openai-api-key` 规则把 `T3BlbkFJ` 同时写进 keywords 预筛和正则，
    现发行的 `sk-proj-<40位随机>` 不含该标记，故裸写永不命中）；②**低熵值**（字典词/顺序字符，
    过不了 `generic-api-key` 的 entropy 3.5）。**写验证样本时务必用真·随机高熵值**：用
    `sk-proj-TESTONLYaBcDeFg…` 这类占位串去测会得到"规则抓不到该形态"的假结论（本仓踩过）。
    补前缀规则 + fixture 锁面属 M4 范围。
  - 结论：**本地暂存面 + CI 全历史面双向已闭环**，因此向本仓库提交任何内容前，Gate 8 会真实拦截密钥形态字符串。
- **LLM 出站 fail-closed**（`src/analyzer/llm_provider.py:19-23`）：`api_key` 非空而 `base_url` 为空时抛
  `ValueError` 拒绝启动，不再静默回落公网 `https://api.openai.com/v1`——内部生产故障载荷（真实客户名 /
  内部用户 ID / 源码 diff / 截图 OCR）绝不可无声外送。清空 `LLM_API_KEY` 即为显式禁用 LLM。
  复盘分析类调用的 `LLM_TEMPERATURE` 必须 **< 0.2**（默认 0.1）。
- 🚦 **`docs/release-runbook.md`「构建」小节的第 2 步（移动交付分支指针）是发布动作：未经用户明确
  指示不得执行。** 第 1 步（构建 + 验收）只读、随时可跑。交付树由
  `python scripts/build_delivery_tree.py`（策略清单 `scripts/delivery_policy.py`）构建，
  不再取 `HEAD^{tree}`，所以"把 `swagger.json`、`生产环境api.txt`、`task_117*.json` 等真实客户故障数据
  整体带回交付包"这条路已被脚本封死。验收 A1–A6 已双向化（2026-09-29 #41 重基线）：
  **清单外 blob 不等**与**清单条目回等/消失（陈旧记账）**都会判红。**此处故意不钉死数字**：
  构建源是 HEAD，每个改到未登记文件的提交都会推高它——一律以 `python scripts/verify_delivery.py`
  当场输出为准；新差异要**连同理由**登记进 `INTENTIONAL_DIFF`，主线主动删除的路径登记
  `MAINLINE_DELETED`（不要写进 `EXCLUDE_FILES`——那面的条目被锁"必须在 git 索引里"），
  并回写方案文档 M1 小节。核对交付面时**必须按 blob 逐项比对，按路径核对会漏判**
  （例：`docs/研发云API/*` 记为"排除"，实际以改名的 `docs/task-api-specs/*` 留存于交付树）。
  `.secrets.baseline` 由构建器在 T' 内容上**重生成**（现成副本会因 token 改写改变 finding 哈希，
  让交付仓 security job 开盒即红——2026-09-29 实测 4 处；verify 的 A6 常驻兜底）。
  口径由来见 `docs/研发云集成改造方案.md` §1.1 与 M1。
  ⚠️ 反向同样成立：`a0aedc7` **只能当止漏回退点与脱敏映射 oracle，不是交付目标**——它比主线少 20 个
  功能文件、**没有异步作业子系统**（`src/api/job_*`、`worker_lease`、`file_parsers`、`routes/reviews`），
  直接沿用会交付一个不提供 `POST /reviews/jobs` 的包。
- ⚠️ **交付政策清单（`scripts/delivery_policy.py`）的 `OVERRIDE_FILES` 不要留 no-op 条目**：
  取 pre-share 版而该文件主线已同步回同一内容时，覆盖当下无效果，却会在主线此后演进时
  **静默把交付物冻结在旧版**（pre-share 分支不跟主线走）。`build_delivery_tree.py` 已对 no-op 覆盖
  fail-closed；此类条目一律直接删，删完若该路径变成 T'↔oracle 的真实差异，须同步登记进 `INTENTIONAL_DIFF`
  （`tests/scripts/test_delivery_policy_consistency.py` 锁住这两个动作的耦合）。
- ⚠️ 勿运行 `pre-commit install`：会覆盖 xp-gate hook，使上述门禁全部失效。

## Ruff Lint Rules
- **E, W**: pycodestyle错误/警告
- **F**: Pyflakes
- **I**: isort导入排序
- **B**: flake8-bugbear
- **UP**: pyupgrade
- **PTH**: 使用pathlib

**忽略规则:** `E501`(行长度由formatter处理), `B008`(默认参数函数调用), `ARG001`(未使用函数参数)
