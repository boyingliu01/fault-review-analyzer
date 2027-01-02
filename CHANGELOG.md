# Changelog

本项目的所有重要变更将记录在本文件中。

格式基于 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)。

> ## 关于本文件的历史起点
>
> 本仓库自 **v0.18.0** 起作为公开开发仓使用。**更早的变更记录不在此处**——
> 它们包含内部系统标识、真实故障单号与客户信息，保留在内部仓库中。
>
> 这不是"历史被删掉了"，而是**两个仓的边界**：公开仓记录公开之后发生的事，
> 内部仓保存完整沿革。需要追溯更早的变更时请查内部仓库。
>
> 相应地，本文件不引用任何内网地址、真实单号或客户名称；示例一律用占位符。

## [0.19.2] - 2027-01-02

### Changed

- 重复代码治理：抽取脚本公共引导/缓存读取/进度扫描/结果整形、违规重算公共逻辑、
  图片任务扫描、SQLite 连接初始化、LLM JSON 解析、上下文窗口判断与 Streamlit
  帕累托图渲染；`G-DUPLICATE` 由 202 clones 降至 151 clones。
- 测试夹具去重：共享最小 `config.yaml` 模板、embedding mock 与重复单结论复用辅助。
- 模块导出边界收紧：新增 `src/utils/llm_json.py`、`src/utils/context_window.py`
  承接跨模块辅助，避免 `src/utils/helpers.py` 导出过多。

### Fixed

- 修复 `scripts/fetch_standards_online.py` / `scripts/fetch_standards_public.py`
  的动态 URL SAST 告警：统一改用 HTTPS-only opener，拒绝 `file://` 等本地协议。
- 修复 `scripts/check_alignment_evidence.py` 在临时仓库缺少脚本引导模块时的导入失败，
  保持 Sprint Gate 对齐证据检查可用。
- 修复重构后 `G-PRINCIPLES` 新增的模块导出与测试类方法数告警，恢复 0 warning。

## [0.19.1] - 2027-01-01

### Changed

- Delphi 评审三席切换到 tokensaver 网关：`deepseek-v4.1-flash` / `hy4-flash` /
  `qwen3.8-flash`（whalecloud `s-qwen3.8-flash` 配额耗尽）；同步更新项目席位守卫
  脚本、`tests/scripts/test_check_delphi_local_models.py` 与 `.delphi-config.json.example`。
- 同步 xp-gate 0.41.179 的 Gate 5 分支形态：钩子契约测试改为按 `if`/`fi` 嵌套深度
  判定 PASS 赋值是否被分支守卫（不再要求分支开头紧贴赋值行）。

### Fixed

- 引入单号推断按每个修复提交各自父提交做 blame（多个修复提交不再共用最早基线）；
  缺少 `commit_id` 或父提交不可得时整体跳过；裸数字单号只接受行首独立数字并排除
  8 位日期/11 位手机号形态；仓库目录名只允许安全字符并拒绝 Windows 保留名（含
  `CON.txt`/`com1.log` 等带扩展名形态）/冒号。
- 修复 `githooks/adapters/cpp.sh` 的 `run_tests` 返回 `tail` 退出码导致
  `ctest` / `make test` 失败被吞的问题，并补充回归测试。
- 移除 `.gitleaks.toml` 对本机 `.venv` / `.pytest-tmp` / `__pycache__` 的全局忽略，
  并锁住 force-add 后仍会被扫描。
- 结论模板与 `EmptyConclusionError`/`RenderedConclusion` 下沉到
  `src/utils/conclusion.py`（`publish` 保留兼容导出），移除 `api→publish` 反向依赖，
  恢复层 DAG；报告链接额外拒绝 `//` 协议相对 URL。
- 行级 blame 解析 unified diff hunk 的旧行号并直接 blame 指定行（不再按文本首匹配，
  重复行不会指错引入提交）；`EmptyConclusionError` 保持 `PublishError` 继承契约，
  报告链接在结论超过 8000 字截断后仍保留且不突破字数上限；`commit_id` / `base_rev`
  必须是合法十六进制 SHA（或 `HEAD`），拒绝选项注入形态。
- 行级 blame 先校验 rev 快照对应旧行文本（防 diff 行号错配），并为单次推断加上
  30 秒/80 次 git 调用全局预算、30 条文件历史上限与 commit message 缓存。
- AI 推断引入单号在拉取 diff 前绑定校验：来源提交必须出现在平台该任务的 commit
  列表中，否则拒绝使用并清空（防提交消息伪造单号）。
- 本地 git 调用隔离危险仓库配置：关闭 `core.fsmonitor`/hooksPath/pager/editor/
  `diff.external` 与系统/全局被控配置、去掉继承 `GIT_*` 环境、加
  `--no-ext-diff --no-textconv`，要求 `.git` 为目录并校验仓库/`.git`/`.git/config`
  属主与非 world-writable。
- 引入单推断对畸形 payload 防护，新增统一异常降级与 pipeline 边界异常捕获（绝不中断分析）。

## [0.19.0] - 2026-12-30

### Added

- **引入单号自动推断**：平台未回显 `introduce_task_no` 时，基于本地 git 仓库的
  `git blame` 做行级推断（优先）与文件级兜底，并通过 `INTRODUCE_REPO_ROOT` 回填。
- **详细复盘报告链接**：结论正文末尾可附带报告 URL（`REPORT_URL_PREFIX`）；异步任务
  `summary.json` 与单任务回调 payload 同步携带 `report_url`。
- **聚类基线评估脚本**：`scripts/eval_clustering_baseline.py` 在小样本上对比纯文本与
  根因特征的 HDBSCAN 参数效果。

### Changed

- 适配 xp-gate 0.41.163+：Delphi 第三席 role 由 `feasibility` 调整为 `security`；
  hook 分片/场景化布局下补丁脚本改为行为复验；全仓 shellcheck 与 CCN 债务清零。
- Gate 8 工作树扫描允许本机 `.venv` / `.pytest-tmp` / `__pycache__` 产物；
  `.xp-gate-config.json` 改为忽略。
- 新增空架构基线 `.architecture-baseline.json`：archlint 对 Python 无 detector 时按
  baseline ratchet 判定；Python 层边界仍由 `architecture.yaml` 的层检查强制。

### Fixed

- 引入单号推断边界：行级 blame 命中无任务号时继续尝试其余旧行；文件级兜底改为
  修复提交之前最近一次带任务单号的提交；按提交时间选最早修复提交，父提交不可得时
  跳过推断而不回退 HEAD；`repo_url` 目录名拒绝路径分隔符；推断在 `asyncio.to_thread`
  中执行；结论摘要渲染失败不中断 job 落库。

## [0.18.3] - 2026-12-20

### Changed

- 质量门禁清零：Gate 4 principles 告警 112 → 0（三路重构），Gate 6 架构债务账本清零
  （共享模型迁 core 层、断 config→rules 循环依赖、层策略裁定放行 38 条合法边）。
- 启用 Python-aware Gate 6 层检查；`.principlesrc` 声明 Gate 4 测试面/脚本面降级口径。

### Docs

- 交付前文档核对：修 14 份配套文档与代码事实不一致处。
- 修正「`docs/规范库内容.txt` 已入库」误述——公开仓不含（gitignore 排除）。
- `coverage.xml` 不入库——推送前现场生成的产物。

## [0.18.2] - 2026-12-15

### Fixed

- **合成规范库"装进去了但用不上"**。v0.18.1 修好了打包，但
  `_get_default_data_dir()` 的探测链只认 `production/` —— 库在包里却装载不到，
  干净环境装完仍是"规范匹配为空"。

  实测复现（干净 venv 装 wheel）：

      WARNING  规范数据目录不存在: .../site-packages/data/standards/mock
      自动探测到的类别: 0 | 规则: 0

  探测链补上 `example/` 回退，**排在 production 之后**（真实库优先，样例只在
  没有真实库时兜底，且命中时打 WARNING——规则内容是虚构的）。

  **教训**："包装进去了"与"用得上"是两件事，必须分别验。首发时只验了前者。

  判据：`tests/knowledge/test_standards_packaging.py::TestExampleLibraryFallback`（2 项），
  其中一条锁"两者都在时选 production"。

## [0.18.1] - 2026-12-15

### Fixed

- **v0.18.0 的 wheel 里两种规范库都没有**（发版后发现）。构建钩子只映射了
  `data/standards/production/`（公开仓里不存在），忘了映射
  `data/standards/example/`。于是公开仓装出来的包**完全没有规范可比**——
  用户看到"规范匹配为空"，而那是本仓最核心的能力之一。

  两类库的映射语义本就不同，钩子现在分开处理：

  | 库 | 条件 | 理由 |
  |---|---|---|
  | `example/` | **存在即打包** | 公开仓唯一可用的库，我们自己的数据 |
  | `production/` | 存在才打包 | 公司资产，公开仓没有 |

  判据：`tests/knowledge/test_standards_packaging.py::TestExampleLibraryAlwaysShips`（2 项），
  其中一条专门验证"公开仓形态（无 production）下 example 仍被打包"。

## [0.18.0] - 2026-12-15

### Docs

- **修正公开仓用户会照做的安装指引**（转公开后遗留的过时表述）：

  | 位置 | 原 | 现 |
  |---|---|---|
  | README 安装段 | 规范库已随 wheel 分发 | **规范库需自备**（公开仓只带结构同构的合成样例） |
  | README 配置段 | 默认锁内网网关，只需填两个 key | 端点与模型是**内部部署的默认值**，别处使用需显式指向自己的网关 |
  | README 备注 | 「仓库为 PRIVATE」 | 已移除（现为 public） |
  | 技能手册两处 | 规范库随 wheel 分发 | 区分「内部仓形态」与「公开仓不含」 |

  判据：`docs/DEPLOYMENT.md` 里的同类表述属**历史叙述**（"#48 方案 A 后…"），
  按纪律不改——改历史记录会销毁可追溯性。

### Added

- **`scripts/verify_both_forms.py`：双形态验证一条命令跑完**。

  两种形态（内部 / 公开）的差别全部来自"某些公司资产在不在"。此前靠人手 `mv`
  模拟公开形态——容易漏（忘了恢复、漏掉某个资产）、**无法重复**。脚本把那套动作
  固化：移走资产 → 跑测 → **无论成败都恢复** → 两种形态输出对照。

  实测：内部形态 3751 passed / 55 skipped，公开形态 3615 passed / 191 skipped，
  均 0 failed / 0 error。

- **`tests/scripts/test_verify_both_forms.py`（9 项）**：重点锁**恢复**而不是"跑得通"
  ——这个脚本做破坏性动作（把公司资产移出仓库），恢复逻辑有 bug 就会把资产
  留在临时目录被清理掉。其中一条专门验证"测试跑挂时也必须恢复"，另一条锁住
  `ok` 判据**同时看退出码与计数**（只看计数会漏掉"pytest 收集错误退出 1、
  末行无 failed 字样"这类假绿）。

### Changed

- **脱敏遗留的措辞清理**（不影响功能，但影响可读性）：

  | 位置 | 原（脱敏后） | 现 |
  |---|---|---|
  | UI 列名 / 报告字段（21 处，含 9 处测试断言） | 内部平台链接 | **缺陷详情链接** |
  | 校验清单一处叠字 | 内部平台平台 | 内部平台 |
  | `image_evidence.py` 注释 | 走同一 example_platform 代理 | 走同一个 LLM 网关 |

  `example_platform` 是脱敏时生成的占位名，已从 `_OPENAI_COMPATIBLE_PROVIDERS`
  白名单里移除——它不是真实 provider，留着会让读者以为它是某种官方通道。

### Docs

- **新增 `docs/公开仓运维备忘.md`**：把本轮公开化的经验固化成可复用的判断，而不是流水账。
  十条要点，核心是三条反直觉的：

  1. **测试判据要两个布尔值，不是一个**——"内容能读"（`HAS_REAL_STANDARDS`）与
     "会被打包"（`HAS_TRACKED_STANDARDS`）在"私有库放在工作区但未跟踪"时结论相反；
  2. **`` 在"下划线紧邻数字"处不可靠**——`progress_11xxxxxxx.json` 里 `_` 与 `1`
     之间没有词边界，用 `11[0-9]{6}` 会静默漏报（修正后多抓出 8 处）；
  3. **给全局门禁工具打本地补丁是易耗品**——xp-gate 三次自动升级把补丁全部覆盖，
     能上游修就不要本地修；必须本地修时要记录、升级后复验、同步提 issue。

  同时在 `CLAUDE.md` / `AGENTS.md` 建立入口索引，避免备忘写完没人读。

### Fixed

- **构建钩子测试在 CI 上必然失败**（test job 三个 Python 版本全红）。测试需要
  `import hatchling` 才能构造 hook 实例，而 hatchling 是**构建期**依赖、不在
  `[dev-slim]` 里 ⇒ `ModuleNotFoundError`。

  处理：把 `hatchling>=1.27` 加进 `[dev]` 与 `[dev-slim]`，而**不是**用
  `importorskip` 让它跳过——那几条用例锁的正是"公开仓能否构建"，
  是最不该被静默跳过的一类。（`importorskip` 仍保留，作为没有构建工具的
  极端环境下的兜底。）

### Fixed

- **`tomllib` 破坏 Python 3.10 兼容**：新加的两处测试辅助直接 `import tomllib`
  （**3.11+** 标准库），会让整个文件在 3.10 上**收集期报错**（不是 skip）。
  改用项目既有做法 `pytest.importorskip("tomllib")`，把"没有这个模块"变成"跳过"。

- **`.secrets.baseline` 未收录新建的 `.delphi-config.json.example`**，
  detect-secrets 因此报"基线外新发现"。已按既有流程重生成。

### Fixed

- **公开仓形态下 51 个测试失败 / 7 个 error**（CI test job 红）。根因是同一件事的多种表现：
  公司规范库与本地席位配置不随公开仓分发，而一批用例把"它们存在"当成了前提。

  处理原则：**用两个不同的判据，而不是一个布尔值**——

  | 判据 | 含义 | 谁用 |
  |---|---|---|
  | `HAS_REAL_STANDARDS` | 工作区有库文件 | **内容类**断言（能读、能匹配、能召回） |
  | `HAS_TRACKED_STANDARDS` | 库被 git 跟踪 | **入库类**断言（会被打进 wheel、在出处清单里） |

  合成一个布尔值会让其中一类给出错误结论：本地把私有库放工作区（未跟踪）时，
  "内容能读"成立而"会被打包"不成立。两条判据各自 `skip` 并写明**不同**的原因，
  读者能区分"没库"与"库没入库"。

  受影响面：`tests/knowledge/*`（内容/入库两类分开）、`tests/test_review_entry.py`
  （入口链路需真实库）、`tests/analysis/test_violation_detector_extended.py`
  （规则 ID 对真实库语义）、`tests/scripts/test_{delivery_policy_consistency,ccn_debt_report}.py`
  （交付清单引用规范库路径）。

- **lint job 的席位治理检查在公开仓必失败**：`check_delphi_local_models.py` 要求
  `.delphi-config.json` 逐席精确等于三个本地模型，而该文件不随公开仓分发。
  改为**有文件才检查**，没有则打 `::notice::` 明确跳过（不是静默通过）。

### Fixed

- **公开仓构建失败：`force-include` 要求公司规范库存在**（CI 9 个 job 全红）。
  `[tool.hatch.build.targets.wheel.force-include]` 对**不存在的源直接抛**
  `FileNotFoundError`，而公开仓把规范库 `.gitignore` 掉了 ⇒
  `pip install -e ".[dev-slim]"` 在 setup 阶段就失败，没有一个 job 跑到测试。

  改为 `hatch_build.py` 构建钩子**按实际存在的文件生成映射**：有库就打包
  （25 份，与原先一致），没库就跳过（运行时规范匹配为空，但代码可用——
  与 `knowledge/manager.py` 的降级口径同构）。

  本地双形态验证：有库 `wheel 含 25 份`、无库 `构建成功`、无库 `editable 安装成功`。
  判据：`tests/knowledge/test_standards_packaging.py::TestBuildHookHandlesMissingLibrary`（4 项）
  + `tests/test_packaging_contract.py` 的两条改写。

### Changed

- **CI 改用 `[dev-slim]`**：`dev` 经 `[batch]` 拉 `sentence-transformers` → `torch` →
  整套 CUDA 运行库（实测约 4.1 GB），而本仓的它**只有懒加载路径**
  （`EMBEDDING_PROVIDER=local` 才触发），测试里也只有字符串引用，没有一处真 import。
  本地以 `dev-slim` 形态跑全量 **3736 passed / 0 failed**，与装 `dev` 时一致；
  两者差异**只有 `[batch]` 这一项**。历史上 Secret Scanning 就红在
  triton-3.9.0.whl 下到 115/286 MB 被掐断——少装 4 GB 换来的是更短的下载与更低的瞬断概率。

### Fixed

- **provider 判定不再依赖枚举公司专有名称**（脱敏时暴露的真实缺陷）。

  把代码里的网关名替换成占位符后，`_OPENAI_COMPATIBLE_PROVIDERS` 白名单与
  配置枚举 `validate_provider` 都不再包含实际使用的名字 ⇒ `_get_client()` 返回
  `None`，**embedding 整块失效**——而编译与多数单测都不报错，因为白名单
  "看起来还在"。这是最坏的失效形态：静默降级，只有真跑一次才知道。

  判据改为「给了 `base_url` 且不属于本地模型通道」：base_url 本身就是声明
  "那里有一个 OpenAI 兼容端点"，比枚举名字更可靠；配置枚举保留 `custom`
  作为通用口子（白名单仍拦打错字，但不该枚举具体网关名）。

  判据：`tests/embedding/test_generator_extended.py::TestCustomGatewayDetection`（5 项）。

- **`.delphi-config.json` / `.claude/settings.local.json` 排除出公开面**：
  前者含本机网关指向，后者是个人编辑器配置；另提供脱敏的
  `.delphi-config.json.example`。

### Changed

- **公开仓脱敏完成：扫描从 532 处降到 0**。

  处理手法分三类，按"是否公司资产"判断，而不是一律改字：

  | 类别 | 手法 | 例 |
  |---|---|---|
  | 公司/客户资产 | 外置（`.gitignore` + `git rm --cached`，**文件留在磁盘**） | 规范库、原文、真实单、参赛材料、内部方案文档、生产 API 文档、sprint 台账 |
  | 叙述性提及 | 批量替换为占位符 | 平台名→`内部平台`、内网域名→`example.com`、真实单号→`9000xx` |
  | 判据本身 | 进白名单**并逐条写理由** | 检查器自身的字面量、交付链的敏感词定义面、脱敏测试夹具 |

  **CHANGELOG 按方案 A 重置**：完整历史（601 KB）留在内部仓，公开仓从本版起记。
  文件头写明"这不是历史被删掉，而是两个仓的边界"，避免后来者以为记录缺失。

- **新增 `scripts/sanitize_public.py`**：批量替换工具。只做"安全可判"的三类替换
  （品牌名、内网域名、真实单号），**跳过交付链定义面**——那些文件的字面量就是
  "什么算敏感"的判据，改了就成瞎的。幂等，重复执行不产生二次差异。

- **修掉两处批量替换引入的缺陷**（都是测试发现的，不是事后自查）：
  1. 「内部平台平台」这类重复词（原名已含"平台"之意，替换后叠字）；
  2. UI 测试断言默认 URL 模板，却读到了开发者本机 `.env` 里的真实地址——
     已改为显式 `monkeypatch.delenv`，失败信息也不会再把内网地址打进日志。

- **新增 `tests/scripts/test_check_public_ready.py`（14 项）**：锁住扫描器
  "真的能抓到 / 不误报 / 白名单不退化成整文件豁免"三条性质——扫描"通过"与
  扫描"什么都没看"必须可区分。

### Changed

- **仓库用途变更：转为公开开发仓**。此前的开发在内部环境进行，代码稳定后才推送到
  内部仓库；从本版本起，GitHub 仓库作为日常开发与 CI 的主环境。

  随之而来的边界调整：
  - 公司规范库、规范原文、真实故障单数据、内部 API 定义**不随本仓分发**，
    改由 `data/standards/example/` 提供结构同构的合成样例，保证代码路径仍可测；
  - 依赖真实数据的用例在公开仓显示为 `skipped`（不是 `passed`），
    看到它就等于看到"这部分没验证过"；
  - 新增 `scripts/check_public_ready.py`，对 git 索引做公司资产扫描，
    任一命中即 `exit 1`。
