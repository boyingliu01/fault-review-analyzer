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
- 🔴 **提交前必须把 venv 的 Scripts 前置到 PATH（2026-10-23 实测踩坑）**：
  ```powershell
  $env:PATH = "<repo>\.venv\Scripts;$env:PATH"
  ```
  **为什么**：`githooks/adapters/python.sh` 跑的是**裸 `pytest`**，靠 PATH 解析。本机 PATH 上的
  `pytest.exe` 来自 user site-packages（系统 Python `C:\Program Files\Python312\python.exe`），
  **不是** `.venv` 的。于是门禁里的 pytest 用**系统 Python** 起进程，测试里 `sys.executable`
  也指向系统 Python ⇒ `detect-secrets` 是 **1.4.0**，与 `pyproject.toml` 锁定的 **1.5.0**
  冲突 ⇒ `TestSecretToolConsistencySelfCheck` 与 `TestDeadTypeIgnoresAreGated` 必然判红，
  提交被 `❌ BLOCKED` 挡住。
  ⚠️ **"本地全绿" ≠ "门禁全绿"**：用 `.venv\Scripts\python.exe -m pytest` 跑永远绿，
  因为那条命令绕过了 PATH。两者测的**不是同一个解释器**。
  `githooks/` 里没有任何 venv 发现逻辑（`git grep "\.venv\|VIRTUAL_ENV" -- githooks/` 只命中
  一条 mutmut 注释），adapter 层属上游拥有制暂不改，故本机须自行前置 PATH。

- **配置口径（M5-3 已落地，2026-09-14）**：
  - 环境变量是唯一事实源；`.env` 与 `config/config.yaml` 都按**仓库根优先、cwd 次之**解析，且
    `override=False`（已导出的环境变量赢过 `.env` 文件）。从别的目录启动不再静默丢配置。
  - 无参 `ConfigManager()` 现在会读到仓库根 `config/config.yaml`（过去 `DEFAULT_CONFIG_PATH` 零读者，
    那套策展配置从未生效）。`tests/conftest.py` 用 `LOAD_DEFAULT_CONFIG = False` 关掉这条兜底以保持隔离。
  - `ConfigManager.load()` 默认 fail-closed 校验（`ConfigValidator` 必填/跨字段 + pydantic 区间/枚举，
    一次报全）。**缺 `DEVCLOUD_ACCESS_TOKEN` 会直接拒绝**；确实不访问内部平台的命令（`report`、`cache` 子命令）
    必须显式传 `validate=False`，新增此类入口时同理，否则会被 api 段必填检查误伤。
  - 数值区间与枚举**只写在 `src/config/models.py`**，`ConfigValidator` 不重复实现（避免 `fail_under` 式
    双写漂移，有契约测试 `TestRangeChecksDelegateToPydantic` 钉住）。
  - `fault-analyzer config set` **拒绝写入任何 `*_api_key`**：默认路径解析后它写的就是**仍在版本库内**的
    `config/config.yaml`（见下方 Security 段）。凭据只走 `.env` / 环境变量。
  - ✅ **API 服务面已接校验（#27 已落地，2026-10-03）**：按**端点分级**，不是 `lifespan` 一刀切
    （`create_app()` 同时是 30+ 个 API 测试的直接入口，`with TestClient(app)` 会跑 lifespan）。
    真访问内部平台/触发 LLM 的（`POST /analyze`、`/analyze/batch`、`/clusters/analyze`、job worker
    工厂）走 `src/api/dependencies.py::get_cloud_config_manager()` —— fail-closed，失败返回 **503**
    并在 `detail.required_env` 写明缺哪个变量；只读缓存类（`/health`、`GET /clusters`、
    `/clusters/{id}`、`/reports/{id}`、`/tasks/{id}/result`）保持 `validate=False`，无云凭据仍可用。
    `create_app(validate_config=...)` 把"本进程要不要云凭据"变成**部署声明**：`main()` 传 `True`
    （缺凭据拒绝启动），测试与只读部署默认 `False`。
    ⚠️ `get_config_manager()` 返回**manager**（路由要调 `.get_config()`），不是 `load()` 的
    `AppConfig`——写成 `return ConfigManager().load(...)` 会让所有只读端点挂在 AttributeError 上。
    判据：`tests/api/test_config_gate.py`（含"缺凭据时只读端点仍可用"与"配好了必须放行"双向）。
  - ✅ **`llm.provider` 已删（#28 落地，选 B 删字段）**：`create_llm_provider()` 从不读它、一律走
    OpenAI 兼容客户端，端点只由 `llm.base_url` 决定——留着就是"能骗人的配置面"（配
    `LLM_PROVIDER=definitely-not-a-real-provider` 照跑）。已同步删 `env_prefix_map` 的
    `LLM_PROVIDER`、`config list` 展示行、`config/config.yaml`、`.env.example`、`README.md`、
    `CLAUDE.md`、`config/config.yaml.example`。对照 `embedding.provider` 是**真分发**（按 provider
    选客户端实现 + `models.EmbeddingConfig` 白名单），保留。
  - ✅ **校验期日志形态已定案（#35 落地，选候 ③"校验器不打日志"）**：`config_entry` 里
    `manager.load()` 在 `setup_logging()` **之前**且顺序不能改（#12：装配必须看见 `-c` 指定的那份
    配置）。于是 `ConfigValidator` 零日志，错误只经 `ConfigValidationError.errors` 交给渲染层——
    信息没少（逐项清单比 `failed with N errors` 计数更全），"形态不受 `LOG_FORMAT` 约束"的矛盾消失。
    **新增校验逻辑不要在校验器里打日志**。判据：`tests/config/test_validator_silence.py`。
  - ✅ **规则装载面已接线（#36 落地）**：唯一装载入口 `RulesEngine` 在构造时按 `AppConfig.rules`
    决定"装不装内置 + 从哪些目录装外部"，两个旋钮都有"配置取值 ↔ 实际行为"闭环测试；
    `RULES_CUSTOM_PATH` 已进 `env_prefix_map`（列表型，逗号/分号分隔）；内置规则**唯一事实源 =
    `src/rules/engine.py::BUILTIN_RULES` 常量**（`src/rules/builtin/*.yaml` 与
    `src/rules/custom/example_custom_rules.yaml` 三份零读者 YAML 已删，原 9 条 YAML 规则并入常量）。
    **实测否决了"改读 YAML"**：`yaml.safe_dump(BUILTIN_RULES)` 当场抛
    `RepresenterError: cannot represent an object re.IGNORECASE`，且 YAML 表达不了 `security-001`
    的 `flags`/`options`（丢了会让误报率反弹）。判据：`tests/rules/test_reuse_config_loading.py`、
    `tests/rules/test_builtin_rules_contract.py`。
  - ✅ **`llm.temperature < 0.2` 已按 #62 落地（方案 B，2026-10-04）**：文档曾写"必须 < 0.2"而代码只卡
    `[0,1]`——与已删的 `llm.provider`（#28）同族的"能骗人的配置面"。现保留 `[0,1]` 硬区间**不阻断**既有部署，
    但 `models.LLMConfig` / `ReviewerConfig` 的 validator 对 `>= RECOMMENDED_MAX_TEMPERATURE (0.2)` 发
    `UserWarning`（用 `warnings` 不用 loguru，遵守 #35"校验器不打日志"）。判据：
    `tests/config/test_temperature_warning.py`（双向：越界必警告、默认值/低值必静默、`[0,1]` 外仍报错）。
    收紧为 `lt=0.2`（方案 A）会让显式配高温的在产部署直接起不来，属需另行裁定的策略变更，未选。
- Windows 注意: `githooks/sprint-gate.sh` 与 xp-gate 适配器按 `python` / `python3` 探测解释器，仅装 `py` 启动器（PATH 无 `python`）会触发 `Gate MS: working python/python3 not found in PATH` 并阻断；先激活虚拟环境或把 `.venv/Scripts` 加入 PATH。
- 质量门禁: 本仓库使用 **xp-gate** hooks，随仓库开箱生效、**无需手动安装**。
  - 🔑 **提交前必须激活虚拟环境**（或把 `.venv/Scripts` 加入 PATH）。2026-09-30 实测：钩子可达后，
    工具缺失**不是**静默放行——Gate 1 因 `ruff` 不在 PATH 而 SKIP，Gate 5 却按
    `QUALITY-GATES-CODE-OF-CONDUCT.md` 直接 `❌ BLOCKED - Required tool 'pytest' not available`
    阻断提交。即"忘记激活 venv ⇒ 提交被拦"，不会假绿，但会白白拦你一次。
  - 🔴 **Gate 3（复杂度）自 2026-11-18 起真拦**（issue #94）：阈值 CCN 5、对象是**本次改动的
    文件整份**（不是只查新函数）。改到任何 `.py` 就得把该文件所有函数降到 ≤ 5，否则
    `❌ BLOCKED - N functions with CCN > 5`。`lizard` 不可用（pyproject dev 依赖
    `lizard==1.21.3`）同样 BLOCK。判据：`tests/test_gate3_ccn_counting.py`。量债务：
    `python scripts/ccn_debt_report.py`。修复前它因计数写法恒 PASS（实测 CCN 20/22/14
    仍报 PASSED），所以本仓 2026-10-25 之后的复杂度债都没被拦过。
  - ⚠️ **"哪份钩子/适配器在跑"必须先确认**：`git config --global core.hooksPath` 在本机指向
    `~/.config/xp-gate/hooks`，此时 `.git/hooks/pre-commit` **不被执行**。⚠️ **旧文档的优先级
    说法已在 xp-gate 0.38.4 实测中翻转**：`hook-module-resolution.sh` 的
    `HOOK_ADAPTER_DIR_TIERS` 是 **project → global → script**，仓库有 `githooks/adapter-common.sh`
    ⇒ `ADAPTER_DIR` = 仓库 `githooks/`；`HOOK_GATE_TIERS` 随之落到 `ADAPTER_DIR`，而仓库
    `githooks/adapters/` 里没有 `gate-*.sh` ⇒ `GATE_DIR` = 仓库 `githooks/` ⇒ **实际执行的是
    仓库那几份 `gate-{3,4,7,8,9}.sh`**。历史后果（当时确实由全局层执行）：本地 Gate 5 用
    `--cov=. --cov-fail-under=80`（`pyproject` 是
    82 且 `source=["src"]`），把测试目录算进分母 ⇒ 实测 **76.49% 假红 BLOCKED**（14.5 分钟白跑），
    报告还记 `"coverage": "N/A"` → issue #45。**推论：判"某门禁是否生效"时，先看执行的是哪份
    适配器，再读它的内容；改 `githooks/` 不等于改了本机实际跑的代码。**
  - 🔴 **#45 的第二条病灶（同日 2026-09-30 实测并已修全局层）：Stage 2 的覆盖率数值永远解析不到**。
    全局钩子体 `~/.config/xp-gate/hooks/pre-commit` 用
    `coverage report --format=total | grep -o '[0-9]*%'` 取值，而 `--format=total` 输出的是
    **不带 `%` 的裸数字**（本机实测输出 `89`）⇒ grep 恒空 ⇒ 每次都打
    `⚠️ Could not determine Python coverage percentage` 而**该阶段从未真正核过百分比**（就是 `"coverage": "N/A"` 的由来）。
    修法：取前导数字，并把阈值从硬编码改为**读本仓库 `pyproject` 的 `fail_under`**（读不到才回落）。
    特征行形如 `Python coverage: <N>% ✅ (≥ <阈值>%)`——这里的数字是**读出来的**，不要往文档里抄。
    **同类硬编码可能仍在 npm 包里，升级/`setup-global` 会把它写回来** ⇒ 升级后必须复验
    `python scripts/sync_xp_gate.py --check`，不要凭"升级成功"就认为门禁正常。
  - 🔴 **#45 AC2 已落地：解析不到覆盖率 = 红，不再是"⚠️ + PASSED"**（2026-10-02 改全局层）。
    原逻辑在两处只打警告就继续（`Could not determine Python coverage percentage`、
    `coverage.py not available`），于是"工具坏了/launcher 静默失败"与"通过"外观完全一致。
    现两处都 `exit 1`（与 Gate 8 的 M4 同口径：未知状态一律当红），提示指向
    `pyproject.toml [tool.coverage.report] fail_under`。
    同时修掉一处**只在成功分支低语的口径错**：成功行原写死字面量 `(≥ 80%)`，与比较用的
    `$COVERAGE_THRESHOLD`（实测解析为 82）不一致 ⇒ 读输出的人会以为阈值是 80。现改为
    `(≥ ${COVERAGE_THRESHOLD}%)`，两边同源。**复验判据**：干净树上 `coverage report --format=total`
    打印裸数字且 exit 0；故意删掉 `.coverage` 后门禁必须 `❌ BLOCKED` 且 exit 1。
    注：同一份钩子里 Go/TS/Flutter/PowerShell 分支的 80 是各自语言的**真实**阈值（非本次病灶），未改动。
  - ⚠️ **裸 `pytest` 曾经必须先连内网**（2026-09-30 实测，Gate 5 第二条假红）：钩子跑的是
    `pytest --cov`（不带 `-m`），而 `tests/e2e/*` 需内网可达 + 真实 `DEVCLOUD_ACCESS_TOKEN`，离线机器上
    `tests/e2e/cli/test_fetch.py` 两条 `getaddrinfo failed` ⇒ 套件全绿也 exit 1。
    现已把 `-m "not e2e"` 收进 `pyproject [tool.pytest.ini_options] addopts`（单一事实源，命令行
    `-m e2e` 会覆盖它），`tests/e2e/run_e2e_tests.py` 各分支相应补显式 `-m e2e`（否则默认排除后
    它收集 0 条却看起来"跑过了"）。**推论：新增需要外部网络的测试一律放 `tests/e2e/` 或自己打
    `@pytest.mark.e2e`，`tests/e2e/conftest.py` 会给该目录自动打标。**
    **默认排除不等于永不运行**——以下三种情况必须显式 `pytest -m e2e`（或
    `python tests/e2e/run_e2e_tests.py --cli|--pipeline|--ui`）跑一遍，且在内网 + 真实
    `DEVCLOUD_ACCESS_TOKEN` 的环境下跑：① 改过 `tests/e2e/` 任何文件；② 改过 `src/api/`、`src/cache/`
    或内部平台契约（这批改动的真实效果只有联网才可见）；③ 发版前（CI 五个 job 全是 `-m "not e2e"`，
    它们绿了不代表集成面绿）。漏跑不会有任何报警：默认集合里压根没有它们。
  - 🟢 **#45 的本机处置（2026-09-30，用户授权）**：已把仓库口径的 `gate-8.sh` 与 `adapters/python.sh`
    **覆盖进全局层**（`~/.config/xp-gate/{adapters,hooks}/…`，原件备份在
    `~/.config/xp-gate/backup/pre-sync-20260930/`）。两条硬教训：
    ① **`xp-gate` 升级/`setup-global` 会把这两份覆盖回去**。**跨机复验判据 = `python scripts/sync_xp_gate.py --check`**
      （只读，exit 1 即不一致）。它判**四**件事：全局副本内容漂移、钩子目录不可达、钩子体里
      `COVERAGE_PERCENT=$(… | grep -o '[0-9]*%)` 那条旧病灶被 npm 写回来、以及钩子体的 mypy
      扫描面退回"按变更文件逐个跑"（issue #58，见下条）。修复动作是同脚本的
      `--sync`（覆盖前逐份进 `~/.config/xp-gate/backup/auto-<UTC>/`，**不改 git config**）。
      人类可读的特征行仍然成立：跑钩子应看到 `→ Gate 8: Secret scanning (gitleaks + detect-secrets)...`
      且覆盖率不再打印 `Required test coverage of 80%`；但**不要**再靠肉眼看它——`tests/test_gate8_secret_gate.py`
      只锁**仓库**那份，锁不到全局层，`xp-gate doctor` 也只报"gitleaks available"、不报旗标。
    ② 覆盖时**不要**连 `adapter-common.sh` 一起拷——全局那份（Sep 22）比仓库那份（Sep 14）新，
      仓库的 `python.sh`/`gate-8.sh` 靠 `source … || true` 兜底，函数仍从全局 adapter-common 取得。
  - 🟢 **xp-gate 0.35+（本机 0.38.4）把门禁判定拆到 `hooks/gate-entries/`**（2026-11-16 实测）：
    `pre-commit` 只剩调度，#45 那批渲染默认值 / PARTIAL / WARN-FAIL 计数 / DEGRADED 与 #554 的
    PASS 守卫都改由上游在 `gate-13-entry.sh` / `gate-5-entry.sh` 实现。`scripts/patch_xp_gate_hooks.py`
    因此**按代分派**：探测到 `gate-entries/` 就只做行为复验、不写文件；仍撞上单体布局才打补丁。
    判据仍是 `python scripts/patch_xp_gate_hooks.py --check`（4 个目标全绿，pre-commit 那条打印
    "已实现…无需打补丁"）。**别按版本号写死路径**：判据要跟着读者位置走，否则升级一次就整组假红。
  - 🔴 **#58：实际执行的全局钩子会按"变更的每个 `.py`"跑 mypy，`tests/` 因此在面内**（2026-10-06 提交
    #64 时当场撞红）。`~/.config/xp-gate/hooks/pre-commit` 的 mypy 分支写作
    `PY_MYPY_FILES=$(echo "$CHANGED_FILES" | grep "\.py$")` → `mypy --ignore-missing-imports $PY_MYPY_FILES`，
    而仓库声明的类型门禁口径只有 `mypy src/` + `mypy scripts/`（`[tool.mypy] exclude` 注释原文
    「CI 从不跑 `mypy tests/`」）。⇒ **改 `tests/**` 的提交会被 `tests/` 里 HEAD 上既有的 error 拦住**
    （实测 5 条 `unused-ignore`，同一时刻声明口径两侧各自 exit 0）。
    同一缺陷在 npm 包里有两份实现，2026-10-01 只修了**适配器**那份（`githooks/adapters/python.sh`，
    由 `tests/test_gate_mypy_scope.py` 锁着）⇒ 那条锁看不见钩子体里的并列分支，这就是它能存活的原因。
    仓库侧已把"看不见"变成可判假：`--check` 的第四判 + `TestHookBodyMypyScope`（夹具文本构造，
    **不读宿主那份钩子**，否则又是一条依赖环境的假门禁）。
    **本机临时办法**（不改全局层，按用户口径）：提交前先 `mypy <本次改到的每个 tests/*.py>`，
    把真出现的 dead ignore 就地清掉（本批就是删了 5 条 `# type: ignore[assignment]`）。
    **真正的修复在上游**：该分支应复用适配器函数；`hooks/pre-commit` 被 `xp-gate.json` 的 manifest
    以 sha256 登记，手改会破坏完整性校验且 `setup-global`/升级会覆盖回来。
    ⚠️ 同批还暴露一条**同类假红**：Gate 1 的 debug 语句检测是对变更文件做原文 grep
    （`breakpoint()\|pdb\.set_trace()\|import pdb`），于是**测试夹具里的字符串**也会让它 BLOCKED
    （实测：一条"合法形态不得判红"的夹具含 `grep -n 'breakpoint()'` 被拦）。写这类夹具时避开那些字面串。
  - ✅ **`core.hooksPath` 死路径已修**（原 ⛔ 条，2026-09-29 实测，issue #53）：`.git/config` 的**本地**
    值曾是 E→D 迁移留下的 `E:/Study/LLM/Bug聚类分析/.git/hooks`（E 盘已并入 D），git 在目录不存在时
    不报错、只是**静默找不到钩子**（`git hook run pre-commit` 报 `cannot find a hook named pre-commit`），
    于是一整批提交（含 #41 的两笔）在零门禁下落地。现已 `git config --unset core.hooksPath` 回落全局
    xp-gate（原值备份 `/tmp/git-config.before-unset.bak`，`git rev-parse --git-path hooks` 现输出
    `C:\Users\think\.config\xp-gate\hooks`）。**规则：本仓库的 `core.hooksPath` 只允许为空或相对路径，
    绝不写绝对盘符路径**（E→D 已因此全灭一次）。**换机/迁移后一律先跑
    `git hook run pre-commit` 自检钩子可达**；改 `git config` 属会话外权限，须先取得用户明确指示。
  - ⚠️ **本机 Node.js 曾不在 PATH**（2026-09-30 实测）：`C:\Program Files\nodejs` 未登记进用户 PATH
    （`%APPDATA%\Roaming\npm` 已在），导致 Gate 4/6/9 的 `npx tsx` 全部 SKIP 且 `xp-gate` 命令本身跑不起来
    （`doctor` 报 `Environment: Node.js: Not found`）。已追加该目录到用户 PATH（回滚文件
    `C:\Users\think\user-path-before-nodejs.txt`），**需新开终端**才生效。
  - ⚠️ **E→D 迁移的第二处后遗症：venv 的 console-script launcher**（2026-09-30 实测）：
    `.venv/Scripts/pytest.exe`、`mypy.exe` 内嵌的是旧 E: 解释器路径，执行时**无输出、exit 1**（静默失败），
    `ruff.exe`/`detect-secrets.exe` 却正常 ⇒ 判据是"`python -m pytest` 能跑 ≠ `pytest` 能用"。
    修复：`python -m pip install --force-reinstall --no-deps pytest mypy`（重生成 launcher）。
    **同一病灶当天在 `coverage.exe` 上复发一次**，且它更阴：钩子只用 `command -v coverage` 判可用性
    （launcher 存在即通过），随后执行得到空输出 ⇒ Stage 2 报 `Could not determine …`，
    与上面的 grep 缺陷叠成"看起来只是警告、实则从未核对百分比"。已同法修复，判据：
    `coverage report --format=total` 当场输出 `89` 且 exit 0。
  - 🔴 **同一类病灶的第四处：Gate 1 的 shellcheck 此前从未执行过**（2026-09-30 实测，`deb6d1f` 提交时暴露）。
    钩子继承**调用它的那次 shell 的 PATH**；那次 Bash 只 export 了 `.venv/Scripts` + nodejs，
    `shellcheck`（在 `~/scoop/shims`）不在其中，于是 shell 分支被跳过，`githooks/gate-8.sh` 缺
    shebang/shell 指令（SC2148）一直没被核过。把 scoop 补进 PATH 后 Gate 1 立刻以
    `baseline: 0, current: 1` 阻断。**推论：某门禁"从没报过红"先查它依赖的工具在不在 PATH，再下结论说它通过过；
    同一提交在不同 PATH 下得到的绿灯不是同一件事。** 现 `githooks/gate-8.sh` 首行为
    `# shellcheck shell=bash`（它被 source 而非执行，故不给 shebang）。**同族
    `githooks/gate-{3,4,7,9}.sh` 同样缺该指令**，本次未一并改（不在 diff 面内），下次动它们时补。
  - ⚠️ **下列"恢复文件"只在本机存在，换机/迁移后即失效**，因此**不能**当跨机复验判据，判据一律写命令：
    `/tmp/git-config.before-unset.bak`（#53 前的 `core.hooksPath` 原值）、
    `C:\Users\think\user-path-before-nodejs.txt`（追加 nodejs 前的用户 PATH 原值）、
    `~/.config/xp-gate/backup/{pre-sync-20260930,pre-covfix-20260930,auto-<UTC>}/`（全局层被覆盖前的原件）。
    对应的可重跑判据分别是：`git hook run pre-commit`（钩子可达）、`xp-gate doctor`（工具齐备）、
    `python scripts/sync_xp_gate.py --check`（全局层与仓库口径一致）。
  - ⚠️ **不要运行 `pre-commit install`** —— 它会覆盖 xp-gate 的 `.git/hooks/pre-commit`，导致全部质量/安全门禁（含 Gate 8 密钥扫描）失效。`.pre-commit-config.yaml` 当前为 INACTIVE 备用参考。

## Delphi 评审配置（开发环境，2026-11-04 改云端三席）

- **事实源 = 仓库根 [`.delphi-config.json`](.delphi-config.json)**（已入库，`.gitignore`
  用 `!/.delphi-config.json` 仅放行根目录这一份）。三席固定为
  `s-deepseek-v4.1-flash`（架构）/ `s-glm-5.3-flash`（技术）/ `s-qwen3.8-flash`（可行性）。
  2026-11-04 用户裁定改云端：内部本地算力经常调整，本地席位持续 `network_error`
  （retryable:false）；2026-11-02 的本地三席口径已废止。
- **只走 external 通道**：Qoder 原生 subagent 派发会丢弃 `model` 绑定（三席永远跑会话
  模型），只有 `scripts/delphi-external-review.cjs` 会把配置里的 `model` 原样发出。
  机器级 `~/.config/xp-gate/.delphi-config.json` 已置 `"channels": ["external"]`，
  native agent 已卸载；`xp-gate init` 不会再装回。
- **升级后的复发面（上游 [xp-gate#711](https://github.com/boyingliu01/xp-gate/issues/711)）**：
  `channels: ["external"]` 只是偏好，不是物理关闭——实测 `xp-gate delphi-setup --model`
  不读它，会无条件把三个 `~/.qoder/agents/delphi-*.md` 写回；`doctor` 在 external-only
  下只打 SKIP，看不见这些残留。本仓因此把"agent 文件存在"本身判红：
  升级或跑过修复命令后，先跑判据；红则 `xp-gate delphi-setup --uninstall`，
  偏好缺失时 `python scripts/check_delphi_local_models.py --fix`。
- **守卫在安装时没有执行点（上游 [xp-gate#712](https://github.com/boyingliu01/xp-gate/issues/712)）**：
  `xp-gate install` = `init` + `doctor --fix`，而 Delphi 那条链只有 `xp-gate doctor delphi`
  才会跑 ⇒ 装完/升完无人核对。#712 同时请求让项目配置声明固定席位（`pinned_models`）。
  **在该项落地前，本仓的逐席精确校验 + native 残留判红不能删**；落地后按
  `docs/delphi-model-drift-incident.md` §4.4 的撤销清单迁移（先证明 `doctor delphi` 真的在跑）。
- **判据（只读）**：`python scripts/check_delphi_local_models.py`。项目配置按**逐席
  精确相等**判红（换成其他 `local-*` / `s-*` 云端也红；`s-qwen3.8-flash` 是显式
  放行条目），缺配置也红；native agent
  残留也红（无 agent 时只提示偏好未固化，避免 CI 恒红）；全局配置只做海外模型安全网。
  CI 的 `lint` job 已跑同一条命令。
- **密钥**：配置文件只写 `${OPENCODE_EXAMPLE_PLATFORM_API_KEY}`，严禁写入明文。

## Build, Test, and Development Commands

### CLI Commands
```bash
fault-analyzer --help                       # 查看所有命令
fault-analyzer fetch single <id>            # 获取故障数据
fault-analyzer analyze single <id>          # 分析故障（产物落库 analysis 表 + 可选落盘）
fault-analyzer analyze batch --output DIR   # 批量分析并落盘每单报告（产物同样落库）
fault-analyzer report generate <id> -f html # 渲染分析产物（markdown/html/json，pdf 未实现）
                                            # 注：--no-cache 分析不落库；未 analyze 的单
                                            # 只出基本信息版（*_basic_report.md，exit 1）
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
pytest -v                               # 默认已排除 e2e：-m "not e2e" 在 pyproject addopts 里
pytest -m "e2e" -v                      # 仅 e2e（需内网可达 + 真实 DEVCLOUD_ACCESS_TOKEN）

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
- **门禁阈值 = `pyproject.toml` 的 `[tool.coverage.report] fail_under`，这是唯一事实源**
  - pytest-cov 会自动读取它，因此 CI 与 `githooks/adapters/python.sh` 都**不再**传 `--cov-fail-under`；
    在命令行重复传值会造成双写漂移（历史上出现过 pyproject 与文档宣称的数字对不上）
  - 调阈值只改 pyproject
- **本文件不记录覆盖率数字与用例数**：它们是易变值，抄一份就是下一次漂移的起点。
  要值就现场跑 `pytest --cov` 读 TOTAL 行；`pyproject.toml` 的 `[tool.coverage.report]`
  上方注释里有历史读数与由来，那是唯一的一处。
- **本地 Gate 5 的读数与裸跑不是同一件事，不要互相"修正"**：两者的**分母与阈值来源**可能不同
  （钩子可能把 `tests/` 也算进覆盖率面，或用自己的阈值），所以数字本来就不该相等。
  ⚠️ 核对自己的门禁时，先看它实际执行的是**哪份**适配器（见上文"哪份钩子/适配器在跑"），
  再以**自己实际跑的命令**为准。未知状态（解析不到覆盖率）一律当红——"没能看"不等于"看过且没问题"。
- 🧹 **仓内 `--basetemp` 只允许固定名 `.pytest-tmp`（2026-11-16 立规，防临时目录增殖）**：
  `pyproject` 的 `addopts` 已默认带 `--basetemp=.pytest-tmp`，pytest 每次启动会清空**同名**旧目录
  ⇒ 不再按后缀累积。仓内换任何其他名字（`-gate2`/`-verify7` 式随手后缀、`.pytest-bt-*` 等）会被
  `tests/conftest.py` 的 `pytest_configure` 在**创建目录之前**直接拒绝（exit 4，消息里带合规名字）。
  **要并发跑两份，把 `--basetemp` 指到仓库外**；`scripts/verify_ci_locally.py` 的 `.pytest-tmp-ci`
  是显式放行的第二个名字（xdist 的 `<basetemp>/popen-gwN` 子目录自然放行）。判据：
  `tests/test_pytest_basetemp_policy.py`。由来：2026-11-16 一次清理出 25 个 `.pytest-tmp*`、约 177MB
  ——每轮随手换后缀，而 pytest 只清理同名目录，`.gitignore` 又让它们对 `git status` 隐形。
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

### 内外部质量的定义（用户裁定，2026-12-15）

**这是本文档里唯一由用户明确定义、需要频繁检查的判据。**

#### 内部质量达标 = 全仓代码全部符合 xp-gate 的质量门禁要求

```bash
# 一条命令看全（缺哪个工具会明说，不会静默跳过）
xp-gate check .          # 或按需只跑某门：xp-gate check . --gates complexity

# 分项自查（与 CI 同口径）
ruff check src/ tests/ scripts/
ruff format --check src/ tests/ scripts/
mypy src/
python scripts/ccn_debt_report.py            # 超标函数总数必须为 0
python scripts/scan_zero_reader_assets.py    # 零读者模块必须为 0
pytest tests/ -q --cov=src                   # 阈值由 pyproject 的 fail_under 决定
```

**Gate 6 的 Python 分层检查**：运行 `bash scripts/check_python_layers.sh`。
`architecture.yaml` 声明层边界，`.layer-baseline.json` 仅记录已测得的历史依赖边；
CI 使用同一检查入口。`layers_checked_baselined` 表示实际检查且无新增违规，
**不等于零存量违规**。重构后删除对应基线项，不得通过扩充基线掩盖新增问题。
**层策略裁定（2026-12-17，用户确认）**：方向原则是**上层可依赖下层、下层不得依赖上层**；
逐对放行的理由写在 `architecture.yaml` 顶部与各层注释里，**新增 `allowedImports`
条目必须带注释说明它为什么是"上层用下层"**，不许无注释放行。
`xp-gate arch` 的 archlint 路径若报告 NOT CHECKED，不应算作 Python 架构检查通过。

**Gate 4 principles 的 `.principlesrc` 降级口径（2026-12-17）**：`overrides` 只把下列
findings 降为 **info（仍报出、不阻断）**，其余 warnings（生产代码与测试结构）一律真修：

- `tests/**` 的 `many-exports`——Python adapter 把每个顶层 `def`/`class` 都算导出，
  在测试文件里即"test 函数个数"：一个有 11 个测试的文件不是"模块做了太多事"；
- `tests/**` 的 `code-duplication`——文件内 3 行窗口匹配，测试的 arrange-act-assert
  脚手架天然重复，且测试代码不交付给用户（生产面同规则仍阻断）；
- `tests/**` 的 `solid.dip`——Python 没有 `new` 语法，本仓该规则的命中全部来自
  字符串里的 Java 规则夹具（如 `tests/rules/test_issue72_engine_false_positives.py`）；
- 5 个**数据契约集合模块**的 `many-exports`（`src/core/models.py`、
  `src/core/task_models.py`、`src/core/feedback_models.py`、`src/config/models.py`、
  `src/api/server_models.py`）——10 的导出门槛面向行为模块；模型集合按域拆分要动
  全仓 import 面，收益低于风险（2026-12-17 逐个评估后裁定）；
- `scripts/**`、`install/**` 的 `many-exports`——实测**零外部读者**，顶层函数是
  脚本内部结构，不是公共接口。

判据：`xp-gate check . --gates principles` 的 `warnings` 计数（应为 0 才算达标）；
`info` 计数不是债务，但**不要**把新的生产代码违规加进这份降级清单。

**本机 xp-gate 补丁（2026-12-17，易耗品）**：`xp-gate check` 此前恒报 `0/2`——
principles 报告明明 PASS/0 却被包装层判 failed。根因是上游
`principles/adapters/python.ts` 没声明 `declaresRuleCoverage`（base 默认 false，
只有 java/typescript/csharp 声明），每个 `.py` 被记为 unanalysed →
`nothingWasAnalysed` → checker exit 2 → `lib/check.js` 计 failed。已提
[xp-gate#993](https://github.com/boyingliu01/xp-gate/issues/993)，并在本机全局包
打了同款一行补丁（`readonly declaresRuleCoverage: boolean = true`）。
⚠️ **xp-gate 升级会覆盖该补丁**：升级后若 `xp-gate check` 又变 0/2 而 principles
报告是 PASS，按 #993 重打；判据 `xp-gate check . 2>&1 | grep -c "NOT ANALYSED"`
应为 0。打补丁后终态：**`xp-gate check .` = 1/2**（principles PASS 0 errors /
0 warnings；arch NOT CHECKED 是 archlint 无 Python 探测器，上游 #728，本仓的
Python 架构判据是 Gate 6 的 `scripts/check_python_layers.sh`，当前干净）。

#### 外部质量达标 = 没有 open issue，没有未关闭的已知缺陷

```bash
gh issue list --state open     # 必须为空
gh pr list --state open        # 必须为空
```

"已知缺陷"的范围包含：面板上的 issue、`docs/ROADMAP.md` §8 里登记的未定位缺陷、
以及任何在文档里被标为"已知问题"却没有对应 issue 的条目。

#### 检查时不要混为一谈

| 维度 | 管什么 | 不管什么 |
|---|---|---|
| 内部质量 | 代码本身：风格、类型、复杂度、死代码、测试覆盖 | 功能对不对、用户能不能用 |
| 外部质量 | 已知问题的处置状态 | 代码写得怎么样 |

两个都达标才算整体达标。**内部全绿但 open issue 一堆**是常见状态——
那说明代码规范，但问题没解决完。

### 公开仓形态

同一份代码有**内部形态**与**公开形态**（公司资产被 `.gitignore` 排除）。
两者都要能跑；判据与已踩的坑见 `docs/公开仓运维备忘.md`。要点：

- 测试判据要**两个**布尔值：`HAS_REAL_STANDARDS`（有文件 → 内容类断言）与
  `HAS_TRACKED_STANDARDS`（被 git 跟踪 → 入库类断言）。合成一个会给出错误结论
- `force-include` 对不存在的源**必然报错** ⇒ 打包映射由 `hatch_build.py` 按实际文件生成
- 本地默认解释器证明不了 `requires-python` 下限可用（`tomllib` 等是 3.11+）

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
- 🧹 **零读者模块的门禁在扫描器里，不在 issue 面板**：判据命令
  `python scripts/scan_zero_reader_assets.py`（`tests/test_zero_reader_assets.py` 锁）。
  `__init__.py` 的 re-export **不算读者**——#33/#60 反复出现的形态正是"实现+测试齐全、生产零引用、
  靠 re-export 看起来像能力"。**`KNOWN_DEAD_MODULES` 存量账自 #60 起为 0 且上限也是 0**：新长大的
  零读者模块只能**当场处置**（接线或删除），往账上加数字即判红。
  ✅ **#65（2026-10-08）把"漏报面"本身变成可判假**：判据不再是 AST **名字 token** 撞上了，而是
  三轨**可归因证据**——①import 语句解析到绝对模块路径或 `(模块,符号)` 对（含 `from . import x`
  这类**相对导入**，不解析就会让整个 `src/rules/` 误报），②符号在全仓只有唯一定义面**且**读者文件
  自己没有绑定这个名字（形参/赋值/`with … as`/`except as`/import alias 都算自绑），③进程入口豁免 =
  `[project.scripts]` 声明，或 `__main__` 守卫**且**被启动面按路径**整词**记载（子串不算——
  `python -m src.boot_ext` 不能让 `src/boot.py` 买到豁免；只有守卫也不算，那只是自测）。
  旧口径的撞名命中降级为提示（"请复核有无动态派发"），不参与判定。收紧后当场暴露并删除 5 簇
  （`enhanced_llm_analyzer` / `src/i18n` 整包 / `engine_enhanced` 三件套 / `src/security` 整包 /
  `root_cause_validator` 与它在 `src/core/models.py` 的同族残留），重启条件写在 `docs/ROADMAP.md` §10。
  ⚠️ 仍然成立的盲区：getattr / 字符串路由这类**动态派发** AST 看不见 ⇒ "扫描器没报"**不等于**
  "没有零读者模块"，怀疑时手工 `git grep <module> -- src` 复核。
  ⚠️ **第二个盲区（#36 的空包壳实测）：扫描器按设计整份排除 `__init__.py`**，于是"只剩一行
  docstring 的包目录"完全不在它的判据面内——`src/rules/{builtin,custom}/__init__.py` 就靠这条
  在 YAML 删除后又活了一轮，并且让 `CLAUDE.md` 的"内置规范住在 `src/rules/builtin/`"看起来仍然
  成立。已于 `23267c2` 删除并登记进 `MAINLINE_DELETED`。判据命令对这类形态是**结构性失明**的，
  所以清面包时必须做一次"包目录只剩壳"的走查，别只看扫描器的 exit code。判据命令（实测现输出为空）：
  `for f in $(git ls-files "src/**/__init__.py"); do d=$(dirname "$f"); [ "$(git ls-files "$d" | wc -l)" -eq 1 ] && echo "$d"; done`

## Security & Data Handling
- **禁止提交真实API密钥** - 使用 `.env` 文件管理（`.env` 已被忽略且未跟踪；⚠️ `config/config.yaml`
  虽被 `.gitignore:45` 的模式覆盖，却**仍在版本库内**——它在规则生效前就已提交，而 `.gitignore` 从不
  让已跟踪文件脱管。实测其 3 处 `api_key` 当前**全为空串**故无泄漏，但**在本机填入真实密钥即等于写进
  被跟踪文件**。如需本地配置，先 `git rm --cached config/config.yaml`，不要指望忽略规则生效。）
- **禁止提交生产故障数据** - 冒烟/演示一律使用 `sample_data/`（**合成** fixture：假 urId 900001+、虚构标题与 diff，由 `python scripts/gen_sample_fixtures.py --out DIR` 再生，可安全入库）
- **清理输出** - `output/` 内容分享前执行 `python scripts/sanitize_output.py`，导出到 `output-sanitized/`：真实单号一致性映射、邮箱与私网 IP 打码；内网域名与客户名经 `SANITIZE_INNER_DOMAINS` / `SANITIZE_CUSTOMER_NAMES`（或 `--inner-domains` / `--customer-names`）注入占位——**脚本自身零硬编码机密**，映射表仅本机打印，勿随导出物分享。
- 🔴 **规范库（安全规则的下界）的出处面已可判假（#63，2026-10-06）**：入库
  `data/standards/production/*_standards.json`（java 143 + security 40）**不是**当前
  `scripts/parse_standards.py` 能从登记输入 `docs/规范库内容.txt` 跑出来的结果——重跑得 132 条、
  11 条只在库里（3 条来源定位不到）、116 条字段漂移、8 条带 PDF 页脚串 ⇒ 入库那份出自更早的
  "直接吃 PDF 文本层"的管道，而那份 PDF **未入库**、无法换机复核。逐条出处登记在
  `data/standards/production/standards_provenance.json`（随库入库，名字故意不匹配
  `*_standards.json`，因为那个 glob 是运行时装载面）。**3 条来源定位不到的规则
  （J000129/131/134）已于 2026-10-09 按 #66 裁定降级登记为 `[unverified]`**：
  复核到头（两份 PDF 文本层 J0001xx 全集与内容关键词均不含这 3 条），保留在库但
  消费方应视为未核实规则；未走删除路径（MIN_RULES=143/40 实测口径不变）。
  判据命令：
  `python scripts/gen_standards_provenance.py --check`（清单==现实）与 `--stability`
  （重跑两次 byte 一致，AC1）；改规范数据/解析脚本后必须 `--write` 重生成并一起提交，
  否则 `tests/knowledge/test_standards_provenance.py` 判红。**`MIN_RULES` 自本条起是实测值
  （143/40）而不是余量**——原来的 135 下界正好盖住了"143→132"这种缩水，谁重跑都不会报。
  **不要再在任何文档里说"143 条=源 PDF 完整提取"。**
- **密钥检测（M4 三件套已于 2026-09-14 全部落地，不要再按"待落地"描述）**:
  - gitleaks — xp-gate **Gate 8** 主防线，**fail-closed**：本机未安装或异常退出一律 `exit 1` 阻断提交（附安装指引），
    不再 SKIP 放行（`githooks/gate-8.sh:51-65`）。本机经 winget 装有 gitleaks 8.30.1，其包目录已在注册表用户 PATH，
    **新开终端**即可直接解析，无需会话级 export。
  - 🔴 **Gate 8 的第四个"假门禁"：扫描旗标用错**（2026-09-30 实测）。三层副本（仓库 `githooks/gate-8.sh`、
    全局 `~/.config/xp-gate/{adapters,hooks}/gate-8.sh`、`@boyingliu01/xp-gate@0.19.3` 包内）都写
    `gitleaks git --pre-commit`，而 8.30.1 下该旗标扫的是 **`git diff`（未暂存内容）**，不是待提交的暂存区。
    实测（把真·随机高熵值写入 `LLM_API_KEY`（前缀 `sk-proj-`）并 `git add`）：`--pre-commit` **扫 0 字节 / no leaks
    found / exit 0**，`--staged` **扫 125 字节 / leaks found: 1 / exit 1**。⇒ 在此之前"本地暂存面已闭环"
    的说法不成立，密钥只能等 CI 全历史扫描（push 之后）才发现。仓库侧已改 `git --staged`
    （`githooks/gate-8.sh:31`）并由 `tests/test_gate8_secret_gate.py` 用临时 git 仓库 + 真 gitleaks
    **双向锁住**（暂存密钥必须 BLOCK / 干净暂存必须 PASS，另加调用行文本锁）；全局层同步见上文 #45 条。
    **上游未修**：npm 包内的 `gate-8.sh` 仍是 `--pre-commit`，任何机器重跑 `setup-global`/升级都会把本机
    覆盖回假门禁 ⇒ 复验判据见上文，别只信 `xp-gate doctor`（它只报"gitleaks available"，不报旗标）。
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
    安装口径抽在 `.github/actions/install-gitleaks`，`test` job 也用同一个 action 把 gitleaks 放进
    PATH，并紧跟一步 `command -v gitleaks`——否则 `tests/test_gate8_secret_gate.py` 三条行为锁在
    缺 gitleaks 的 runner 上**整域 skip 而 skip 算绿**（2026-09-30 Delphi R1 的 C-1 Major 就是这个）。
  - ⚠️ **detect-secrets 的枚举面在非 git 目录里是空的**：`scan` 默认只走 `git ls-files`，非 git 目录
    下它仅往 stderr 警告一句，然后产出**空 results 并 exit 0**（2026-09-29 #41 实测）。交付构建器要在
    临时目录里重生成 `.secrets.baseline`、A6 要在临时 staging 上跑 `--check`，若沿用默认枚举就会得到
    "空基线 + 永远绿的比对"——两个门禁同时变摆设。现由 `gen_secrets_baseline.scan_tree` 的
    `_git_lists_tracked_files` 判据自动补 `--all-files`（仓库根不变，仍走 git 跟踪面；顺带修掉
    "库内未跟踪目录只扫到与跟踪文件同名的那些"的漏扫），A6 另加"基线非空却报 0 处扫描即判红"的
    非空性守卫。**验收任何密钥类门禁时，两个方向都要验：该绿要绿，且扫描条数非零。**
  - ⚠️ **同名病灶第二处：`core.quotepath` 让中文名文件整体不进扫描面**（2026-09-29 #41 同批实测）。
    git 默认把非 ASCII 路径转义成 `"docs/\347\240\224..."`，detect-secrets 拿它与遍历时的真实路径对不上，
    于是 **4 个中文名文件（含 `docs/内部平台集成改造方案.md` 的 `api_key` 合成占位、竞赛材料、skill 手册）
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
  - 结论：**本地暂存面（`git --staged`，2026-09-30 起）+ CI 全历史面双向闭环**，因此向本仓库提交任何内容前，
    Gate 8 会真实拦截密钥形态字符串。⚠️ 但"本地暂存面"有三个前提，缺一即退化为摆设：
    ①钩子可达（`git hook run pre-commit` 自检，见上文质量门禁段）；②执行的是仓库口径的 `gate-8.sh`
    而不是全局层那份（#45）；③旗标是 `--staged` 而不是 `--pre-commit`（本节）。
- **LLM 出站 fail-closed**（`src/analyzer/llm_provider.py:19-23`）：`api_key` 非空而 `base_url` 为空时抛
  `ValueError` 拒绝启动，不再静默回落公网 `https://api.openai.com/v1`——内部生产故障载荷（真实客户名 /
  内部用户 ID / 源码 diff / 截图 OCR）绝不可无声外送。清空 `LLM_API_KEY` 即为显式禁用 LLM。
  复盘分析类调用的 `LLM_TEMPERATURE` **建议 < 0.2**（默认 0.1）。#62 起越界不再被代码硬拦，而是发
  `UserWarning`（保留 `[0,1]` 不阻断既有部署）——详见上文"配置口径"的 #62 条。
- 🔴 **构造 `httpx` 客户端时必须显式决定代理来源：`trust_env=False`，或显式传 `proxy=`/`mounts=`**
  （2026-10-01 实测立规；同类缺陷当时一次抓出 **3 处**实例）。`httpx.AsyncClient()` 默认 `trust_env=True`，
  会在 `__init__` 里读 `HTTP(S)_PROXY` / `NO_PROXY`；**`NO_PROXY` 里出现 `[::1]` 这类畸形 token 时，
  `httpx._utils.get_environment_proxies()` 会产出畸形键 `all://*[::1]`，并当场抛
  `httpx.InvalidURL: Invalid port: ':1]'`** —— 后果不是"某次请求失败"而是**对象根本构造不出来**：
  `create_app()` 整体不可用、`AsyncOpenAI` 构造即崩、`EmbeddingGenerator._get_client()` 直接抛。
  - **判据（实测，httpx 0.28.1）**：`AsyncClient.__init__` 里
    `allow_env_proxies = trust_env and transport is None`（`httpx/_client.py`）。五条实测结论：
    ①`trust_env=False` ⇒ OK；②显式 `proxy=<值>` ⇒ OK（环境代理被跳过）；③显式 `transport=` ⇒ OK；
    ④**`mounts=` 不顶用** ⇒ 仍 FAIL（它只改路由，`transport` 仍是 `None`，`allow_env_proxies` 依旧为真）；
    ⑤**`trust_env=True` + 什么都不传 ⇒ FAIL**（即默认的裸构造）。
    ⚠️ 一个**容易记反**的点：`trust_env=True` 的"危险"与目标是不是内网**无关**——
    **只要该进程会构造 client，畸形 `NO_PROXY` 就让它崩**，公网 SaaS 目标一样崩。
    所以"目标是公网 ⇒ 保留 `trust_env=True`"是**错的口径**（本文件上一版曾这么写，已更正）；
    正确说法是：**构造期必须显式给出代理来源，不能把决定权留给宿主环境变量。**
  - 既有范例：`src/api/client.py:70,97`、`src/analyzer/llm_provider.py:86-91`、
    `src/api/server.py:357`、`src/embedding/generator.py`（`_get_client()` 两处 + `_embed_volcengine_vision`）。
  - **有意保留 `trust_env=True` 的唯一豁免**：`src/analyzer/image_evidence.py` 的 COS 通道——它**依赖**
    企业出口代理才能访问公网（本机畸形 `NO_PROXY` 下该通道无测试覆盖，故未被本批暴露）。
    改它属**行为变更**（会断开走代理的部署），需要单独立项评估，**不要顺手改**。
  - ⚠️ **给 OpenAI 兼容 SDK 传 `http_client=` 时用的是同一个判据**：不传的话 SDK 会自建
    `trust_env=True` 的 client（`AsyncHttpxClientWrapper`），等于绕过上面的决定。
    实测：传了 `http_client=` 时 SDK **原样使用**该对象，且 `AsyncOpenAI.close()`（实现即
    `await self._client.aclose()`）会**连带关闭**它 ⇒ 无需另写关闭逻辑（已实测 `is_closed` 翻转）。
  - 🚫 **不要为它写"故意造畸形 `NO_PROXY`"的单测**：本机该变量由宿主/工具链注入、CI 不注入，
    写进测试会造出一条依赖宿主环境的假门禁（且它锁的是 httpx 的解析行为，不是本仓的决定）。
    真复现判据是目标测试文件（`tests/api/routes/test_reviews.py`、`tests/embedding/`）。
    若要显式锁"本仓显式传参"，可判假的形态是**调用结构/文本锁**（同
    `tests/test_gate8_secret_gate.py` 的调用行文本锁），而不是造环境。
  - ⚠️ **本机 `pytest` 的一条既有假红，别误读成本批改动**：默认 temp 目录下，pytest 会在打印
    `[100%]` **之后**、汇总行**之前**被宿主 harness 的 safe-delete 守卫杀掉，表现为
    `[exit code: 1]` 且**没有** `passed` 汇总行（stderr 里是
    `[safe-delete][SAFE_DELETE_BULK_CONFIRM_REQUIRED] {"count":…,"threshold":50}`）。
    已在 `git stash` 干净树上复现过 ⇒ **与任何改动无关**。`addopts` 现已默认
    `--basetemp=.pytest-tmp`（见 Testing 段），无需再手加。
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
  （例：`docs/内部平台API/*` 记为"排除"，实际以改名的 `docs/task-api-specs/*` 留存于交付树）。
  ⚠️ **本机跑 `verify_delivery.py` 必须先把 `TMPDIR`/`TEMP`/`TMP` 指到仓内目录**
  （`export TMPDIR="$PWD/.verify-tmp"` 之类）：它在 `%TEMP%` 里做两次全量构建 + 一次 staging
  密钥核对，`TemporaryDirectory` 清理会被宿主 safe-delete 守卫拦杀——症状是"构建行打印完就
  `exit 1`，**一行断言都没有**"，极易被误读成构建本身失败。与裸 `pytest` 需要
  `--basetemp=<仓内目录>` 是同一条病灶（见上文），不是改动引入的。
  `.secrets.baseline` 由构建器在 T' 内容上**重生成**（现成副本会因 token 改写改变 finding 哈希，
  让交付仓 security job 开盒即红——2026-09-29 实测 4 处；verify 的 A6 常驻兜底）。
  口径由来见 `docs/内部平台集成改造方案.md` §1.1 与 M1。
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
