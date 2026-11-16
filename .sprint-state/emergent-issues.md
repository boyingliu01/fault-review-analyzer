# Emergent Issues — sprint-20261103-16（`fault-review publish` 结论回写）

**日期**: 2026-11-14
**验收状态**: ⚠️ **USER ACCEPTANCE 尚未执行**（人工，禁止自动化/跳过/伪造）

## 0. 先说清楚这份文件的性质

sprint-flow 的 emergent issues 本义是**用户实际使用后**才发现的问题。本 sprint 的 UAT 还没做，
所以**下面没有任何一条是用户验收发现**。这里记录的是两类可核实的东西：

- **A 类：工程侧在 BUILD/VERIFY/SHIP 期间实测发现、且已明确延后或披露的缺口**（逐条带判据）。
- **B 类：UAT 待办与判读要点**（空表，等用户填）。

更早 sprint 的延后项（sprint-20260904-37 的 E-2 恢复扫描串行、E-3② zip-bomb 流式读、
E-4 DNS rebinding TOCTOU 等）**不在本文件**，原件保全在
`.sprint-history/sprint-20261103-16/emergent-issues.md`（归档时的原样快照）与 git 历史中。

---

## A 类：工程侧已发现并披露的缺口

### Critical

无。

### Major

#### A-1 真实云端写回路径从未在真单上验证

- **事实**：本 sprint 全部 HTTP 走 `httpx.MockTransport`，**未向
  `POST /adAnalysis/created/task-analysis` 发过任何写请求**。`--apply` 的双钥匙、锁内重判空、
  写一次不重试、`.uncertain` 阻断等路径都只有 mock 证据。
- **判据**：`DEVCLOUD_WRITEBACK_ALLOW` 当前 **unset**（实测）；CI 全文不含该变量
  （`TestCiNeverEnablesWrites` 三条锁）；全仓只有 `src/publish/runner.py` 读它。
- **为什么延后**：属"测试期不得改生产数据"纪律的正面要求——真实写只能在用户指定测试单 +
  显式授权下**人工**执行。不是遗漏，是设计。
- **关闭条件**：用户在指定测试单上人工执行 `--apply` 并核对云端结果（见 B 类）。

#### A-2 走查末轮非全票，master 的合并与推送未经走查校验

- **事实**：架构/可行性席 REQUEST_CHANGES，技术席 4/5 分片 APPROVED。逐条反驳见
  `phase-outputs/cw-final-adjudication.md` §3（规格原文 AC-14/AC-17/AC-19、REQ-7/REQ-8）。
- **两处人工放行叠加**（不因 push 成功而消失）：① Gate MS 豁免键 `isolation.merged=true`
  手工写入（DR-022 授权）② Gate MW 命中 `main_branch_push` 跳过（DR-018 选定、DR-021 授权）。
- **判据**：`.code-walkthrough-result.json` **不存在**（DR-016/DR-017 拒绝伪造）；
  112 份 `cw-*.json` 真实裁决台账已入库。
- **关闭条件**：出现真实全票走查，或用户另行裁定。停止循环有实测依据：同席同材料重跑会改判
  （`cw-c-f1-tech-t1` r3/r4 APPROVED → r5 REQUEST_CHANGES）。

#### A-3 上游 `pre-push` 的 `local:` shell 缺陷（新发现，**尚未开单**）

- **现象**：全局钩子 `~/.config/xp-gate/hooks/pre-push` 第 **1005** 行在 Gate ML 的
  mock-density 循环里报 `local: can only be used in a function`，**每个测试文件报一次**
  （实测命中 `tests/test_dependency_hygiene.py`、`test_gate8_secret_gate.py`、
  `test_review_entry.py`、`test_skill_docs_sync.py`），随后仍打印
  `Mock density 0.0% (within 30% threshold)`。
- **影响**：`local` 赋值失败 ⇒ 该循环里的变量泄漏到外层 shell，**mock 密度判据可能恒为 0.0%
  而看起来通过**（与 #45 的"覆盖率解析不到却判绿"同族：未知状态被当成通过）。
- **为什么没开单**：开 issue 是对外可见的共享状态动作，需用户授权。证据已在此留档，可直接引用。
- **关闭条件**：用户授权后向 `boyingliu01/xp-gate` 开单（附行号 + 复现输出 + "0.0% 是否真判据"的质疑）。

### Minor

#### A-4 `lizard` 钉版漂移，门禁看不见

- 仓库声明 `lizard==1.21.3`（远端 `c469732` 引入），本机 venv **未装**，PATH 上是系统 Python 的
  **1.25.1**。全仓无版本锁断言 ⇒ 与 #46（detect-secrets 1.5.47 vs 1.5.0）同族。
- 判据：`.venv/Scripts/python.exe -c "import importlib.metadata as m; m.version('lizard')"`
  → `PackageNotFoundError`；`lizard --version` → 1.25.1。
- 未擅自装包/降级（改环境需授权）。迁移到 WSL 后按 `pip install -e ".[dev]"` 自然对齐。

#### A-5 Gate 11 拿上一个 sprint 的旧 verdict 背书（#807 前半，未修）

- 实测 message：`delphi-review APPROVED (verdict timestamp 2026-10-12T16:28:50Z)`，
  比本 sprint 开始早 **22 天**。本次只把时间戳打进 message 让它**可见**，未修判据。
- 已开单 [#807](https://github.com/boyingliu01/xp-gate/issues/807)（OPEN）。

#### A-6 Gate MP SKIP ⇒ 推送未经镜像漂移核对

- `check-hook-mirror.sh` 不存在 ⇒ Gate MP 跳过。与 #45 的"改的是 `githooks/`、跑的是
  `~/.config/xp-gate/`"错位同族。跨机判据仍是 `python scripts/sync_xp_gate.py --check`。

#### A-7 `.sprint-state/` 混入更早 sprint 的记录（sprint-init 不清面）

- 实测：`phase-outputs/phase-6-summary.md` 与 `retro.md` 属 **sprint-20261014-79**，
  `emergent-issues.md` 属 **sprint-20260904-37**，而 `specification.yaml`（顶层）属本 sprint。
  同一目录里混着三个 sprint 的产物。
- **已处置**：三份原件保全进 `.sprint-history/sprint-20261103-16/`（见 `ARCHIVE-NOTES.md`），
  随后由本 sprint 的新记录覆盖。
- **根治建议**：`sprint-init` 应在开新 sprint 时把旧记录移入归档，而不是留在活动目录里。
  未开单（同 A-3 需授权）。

#### A-8 交付包（`internal-open-source`）账本可能需重基线

- 本 sprint 新增 `src/publish/` 8 模块 + 13 个测试文件等，**未跑** `scripts/verify_delivery.py`。
  按双向口径，新增未登记文件会推高"清单外 blob 不等"⇒ 下次构建交付包时 A1 可能判红。
- **本次发版不动交付分支**（GitHub release 与内部开源交付是两条独立通道）。
- 关闭条件：要发交付包时先跑第 1 步（只读）`build_delivery_tree.py --verify` + `verify_delivery.py`，
  把新差异连同理由登记进 `INTENTIONAL_DIFF`。

#### A-9 脱敏映射表在私有主线库内（设计如此，迁移时须注意）

- `.sprint-state/脱敏映射表/`（182 真实单号 + 30 INC + 29 品牌映射）**已被 git 跟踪**
  （`82c378d` 刻意"迁出提交载荷"放进 `.sprint-state/`）。
- **不是泄漏**：`delivery_policy.EXCLUDE_DIRS` 整目录排除 `.sprint-state`，交付包不含它；
  主线库为 PRIVATE 且按设计持有真实数据。
- ⚠️ 但 `.sprint-history/` **不在**排除面内 ⇒ 本次归档**刻意排除**了映射表（先例：
  `sprint-20261014-79/` 同样不含）。迁移后**不得**把它复制进任何对外分享物。

#### A-10 `.sprint-state/verify_batch.py` 的既有类型缺陷被归档动作暴露（已避开，原件待处置）

- **事实**：`verify_batch.py:33` 有 `no-any-return`（`Returning Any from function declared to return
  "dict[Any, Any]"`）。声明的类型门禁面只有 `mypy src/` + `mypy scripts/`，**从来看不见它**。
- **怎么暴露的**：Phase 6 归档把这份 `.py` 复制到 `.sprint-history/`，而本机实际执行的全局钩子
  按"变更的每个 `.py`"跑 mypy（#58 病灶）⇒ 副本被拖进门禁并判红。
  判据：`cmp` 原件与副本 **byte 一致**；对**原件**跑同一条 mypy 命令，报错路径竟解析到**副本**
  （同模块名二义性）。⇒ 缺陷是原件既有的，归档只是让它第一次被看见。
- **处置**：**不归档该脚本**（原件仍被跟踪、git 历史可查，无信息损失），理由与判据写进
  `.sprint-history/sprint-20261103-16/ARCHIVE-NOTES.md` 排除 ③。
  **没有**放宽 mypy exclude，**没有**在发版提交里顺手改无关 helper。
- **关闭条件**：单独一笔修掉原件的 `no-any-return`（并考虑把 `.sprint-state/*.py` 纳入或明确排除
  类型门禁面——当前是"既不在声明面内、又会被钩子面偶然扫到"的灰区）。

#### A-11 全量回归有一条负载诱发的超时红（`test_gate_alignment_cli`）

- **事实**：本次发版前的全量回归 `1 failed / 3356 passed / 18 skipped @ 92.72%`（401.78s）。
  唯一红：`tests/test_gate_alignment_cli.py::TestCheckAlignmentFailClosed::test_output_required_but_missing_must_fail`
  —— `subprocess.TimeoutExpired … xp-gate.CMD check-alignment … timed out after 300 seconds`（gw10）。
- **三个对照读数（证明不是功能缺陷）**：
  | 跑法 | 读数 |
  |---|---|
  | 全量 `-n auto --dist worksteal`（12 核 / 16 worker） | **300s 超时判红** |
  | 同一条用例隔离 `-n0` | **13.59s → skipped**（空 spec 也产出了报告，命中该用例自己的 skip 分支） |
  | 直呼 `xp-gate check-alignment --spec <空> --output <tmp>` ×2 | **各 4s，rc=1，报告产出** |
- **判断**：CLI 本身 4s 完成，隔离跑也正常 ⇒ 红的是**并行负载下的 300s 子进程预算**，
  不是 publish 功能、也不是本次版本 bump（本次只改 `pyproject` 版本串 + CHANGELOG + markdown 记录）。
  本机有 11 个测试文件会 spawn `xp-gate`/`npx`，worksteal 下可能同时冷启动 node 子进程。
- **纪律**：**未**为了让它绿而改断言/删用例/加 skip，也**未**把 `xp-gate` 从 PATH 藏起来
  （那会让整份契约测试静默 skip = 假门禁）。
- **关闭条件**：拿到门禁复跑读数后定性——若门禁下不复现，记为负载型 flake 并考虑给该文件的
  子进程调用加**文件锁串行化**（pyproject 注释里已认可的机制）或改成与负载无关的预算；
  若复现，按 #58 同族向上游/本仓开单。**读数回填在本条下方。**
- **门禁复跑读数（实测，如实）**：**没有复跑**。本收尾提交 `6b00e20` 的 Gate 5 判
  `⏭️ SKIPPED - No code files changed (only docs/config/VERSION) — test run not needed.`
  ⇒ 门禁**没有**给出第二个全量读数，A-11 的唯一全量证据仍是上面那次自跑
  （`1 failed / 3356 passed / 18 skipped @ 92.72%`）。**不得**把"门禁绿"当作该红已消失的证据。
  下次改到 `src/` 或 `tests/` 的提交会真正跑 Gate 5，届时再取复现读数。

#### A-12 版本 bump 提交会被 Gate 5 判为"无代码变更"而跳过测试（新发现，未开单）

- **现象（实测）**：收尾提交 `6b00e20` 改了 `pyproject.toml` 的 `version` 与 `CHANGELOG.md`，
  Gate 5 输出 `⏭️ SKIPPED - No code files changed (only docs/config/VERSION) — test run not needed.`，
  随后 `ℹ️ Test run was skipped — skipping coverage check.`，汇总表记 `Gate 5 SKIP (coverage: N/A%)`。
- **为什么是缺口**：版本串**不是**无风险的文档改动——`tests/test_version_consistency.py` 正是
  拿它当判据（且 editable 安装过期时会判红）。"改版本号 ⇒ 不跑测试"与 #45 的
  "解析不到覆盖率却判绿"同族：**一类真实可红的变更被划出了门禁面**。
- **本次的补偿动作（不是门禁给的）**：提交前手工跑
  `python -m pip install -e . --no-deps`（rc=0，dist 与 `src.__version__` 均为 `0.12.0`）
  + `pytest tests/test_version_consistency.py -n0` → **6 passed**，另跑了一次全量（读数见 A-11）。
- **为什么没开单**：开 issue 属对外可见动作，需用户授权（同 A-3）。证据已留档。
- **关闭条件**：用户授权后向 `boyingliu01/xp-gate` 开单，建议判据改成
  "`pyproject.toml` 的 `[project] version` 进 diff ⇒ 至少跑版本一致性相关测试"，而不是整关跳过。

#### A-13 人工验收指引未说明"命令怎么才可解析"，且本机缺 LLM 凭据（用户提问当场暴露，已修文档）

- **触发**：2026-11-16 用户问"fault-review 是个 skill，不是 pwsh 里能执行的命令，是不是要先安装？"
  ⇒ 说明 §2 写的 `fault-review <单号>` 没交代命令来源，读者会以为要么缺东西、要么要装 skill。
- **实测澄清（两条都可重跑）**：
  - `pyproject.toml` `[project.scripts]` 有 `fault-review = "src.cli.review_entry:main"`，
    `.venv/Scripts/fault-review.exe` **已存在**；`fault-review --help` → **rc=0**，
    列出 `review` / `publish`；`fault-review publish --help` → **rc=0**。**不需要"安装 skill"**——
    `skills/fault-review/SKILL.md` 是给 AI 的说明文档，与可执行命令同名但不同物。
  - 裸 shell（未加 venv PATH）里 `command -v fault-review` → **NOT on PATH**。这就是用户撞到的现象。
- **实测暴露的第二件事（比 PATH 更要紧）**：`fault-review-check` 输出
  `ok token` / `skip llm-connect LLM_API_KEY 未配置` / `skip embedding EMBEDDING_API_KEY 未配置`，
  且 `output/review/*.json` 实测 **0 份**。⇒ 本机现状下验收第①步只会出降级产物，
  第②步会命中"无可写入结论"护栏（`template.py:119` → `runner.py:912`，FAIL + exit 1，**在取锁与写入之前**），
  拿不到 dry-run 预览正文。**要验收 happy path 必须先补 `LLM_API_KEY` + `LLM_BASE_URL`**（凭据只能用户填）。
- **处置**：migration-handoff §2.1 加两行前置（命令可解析 / LLM 凭据）+ 同名辨析注记，
  §2.2 加第 ⓪ 步（PowerShell 与 Bash 两种激活写法）与 `fault-review-check`，
  §2.3 加判读第 8 条（空结论护栏）。护栏行为本身**符合设计**，不是缺陷。
- **关闭条件**：用户补齐 LLM 凭据并按 §2.2 跑通 ①②，把结果填进 B 类。

#### A-14 文档承诺的安装指令不成立：`pip install fault-review-analyzer` 没有任何可解析渠道（实测，未修）

- **触发**：2026-11-16 用户问"CLI 是不是要用户自己装 Python 虚拟环境"——顺着追查发现更上游的问题：
  **根本没有可分发的包**，只有"仓库源码 + 源码安装"。
- **实测（三条，均可重跑）**：
  - `curl -s -o /dev/null -w '%{http_code}' https://pypi.org/pypi/fault-review-analyzer/json` → **HTTP 404**
  - `.venv/Scripts/python.exe -m pip index versions fault-review-analyzer`（本机 `index-url` = 阿里云镜像，
    是 PyPI 的超集）→ **`ERROR: No matching distribution found`**
  - `gh repo view boyingliu01/fault-review-analyzer --json visibility` → **PRIVATE**
- **受影响文案（`git grep` 7 处 / 5 文件）**：`skills/fault-review/SKILL.md:18`、
  `skills/fault-review/安装指南.md:30,206`、`README.md:42`、`docs/DEPLOYMENT.md:113`、
  `docs/SKILL_DISTRIBUTION.md:36,92`。
- **为什么本次不改文案**：这 7 行描述的是**分发渠道**，渠道当前不存在。逐处改成"暂无渠道"等于把缺陷
  写进文档而不解决它，且下一轮无论选哪条打包路线这些行都要重写一遍。**修的是渠道，不是措辞。**
- **候选路线（待用户裁定，未开工）**：① 发布 wheel + 一键安装脚本（自动建 venv、写 shim / PATH）；
  ② PyInstaller/Nuitka 打成 Windows exe（零 Python，体积与杀软是代价）；③ 暂不做，先按源码安装用。
- **关闭条件**：建成任一分发面 ⇒ 7 处文案同步成该渠道的真实命令 ⇒ 在"无源码目录、无预设 venv"的
  干净机器上按文案跑通 `fault-review --help`（退出 0）。
- **进展（2026-11-16，用户裁定路线 ①）**：渠道与文案两侧已落地——
  `scripts/build_wheel.py`（构建 + 自校验规范库/入口点）、`install/install.py` +
  `install.cmd` / `uninstall.cmd` 一键装/卸（安装器最初写成 `.ps1`，因 A-17 改为 Python），
  `tests/test_packaging_contract.py` 锁契约；7 处文案已改为"wheel 路径 / `install\install.cmd`"。
  安装链路在本机沙箱实测：rc=0、43 包、shim 从外部 cwd 可调、用户 PATH 逐字节未变、卸载只删目标目录。
  **仍未关闭的只剩一条**：在**没有源码目录、没有预设 venv**的干净机器上按文案跑通
  `fault-review --help`（本机验证仍借着仓库与已装 Python，不构成该判据）。

#### A-15 wheel 安装态把锁/审计默认写到 `site-packages`（**已修，留档**）

- **现象**：`src/publish/runner.py` 的默认根是 `REPO_ROOT / "output/publish-{locks,audit}"`，
  而 `REPO_ROOT = Path(__file__).resolve().parents[2]`。源码检出时它等于仓库根（≈cwd，看不出问题）；
  **wheel 安装态实测** `REPO_ROOT` = `…\venv\Lib\site-packages` ⇒ 锁与审计写进不可写/共享位置，
  而产物按 `--output-dir` 落在 cwd，三种产物分居两处。
- **判据**：在沙箱 venv 里 `python -c "from src.config.manager import REPO_ROOT; print(REPO_ROOT)"`
  → `…\venv\Lib\site-packages`。
- **修复**：默认改为 `output_root / "publish-locks"`、`output_root / "publish-audit"`（随产物根同源）。
  双层验证：① `tests/publish/test_default_roots.py`（把 `REPO_ROOT` 指向 site-packages 形态，
  dry-run 必产 `publish-audit/`、apply 必取 `publish-locks/`）；② 安装态实跑
  `fault-review publish 900011 --user-id 7`（无 token ⇒ 早退但**审计先落盘**）→
  cwd 下 `output/publish-audit/2026-11.jsonl`，`site-packages/output` **不存在**。

#### A-16 Gate 1 的 PowerShell 发现面不排除 `.venv`（诊断保留；处置已随安装器改写撤销）

- **现象（实测，2026-11-16）**：加入 `install/install.ps1` 后，pre-commit 的 Gate 1 报
  `❌ BLOCKED - PSScriptAnalyzer violations`，命中文件是
  `.venv/Lib/site-packages/playwright/driver/package/bin/reinstall_chrome_beta_win.ps1`
  ——**第三方 vendored 脚本**。适配器 `~/.config/xp-gate/adapters/powershell.sh` 的
  `find` 排除表里有 `.git/node_modules/dist/coverage/.worktrees/.sprint-state/.qoder/...`，
  **没有 `.venv`**；于是本仓从"零 `.ps1` ⇒ 整关 SKIP"变成"扫全树含 venv ⇒ 必红"。
- **第二层病灶（更值得记）**：第一次加 scope 文件**没有生效**——仓库自带的
  `githooks/adapters/powershell.sh` 是 #571 **之前**的快照（`Invoke-ScriptAnalyzer -Path . -Recurse`，
  无 scope/settings/理由协议），而适配器解析顺序是 project 层优先（`hook-module-resolution.sh`
  的 `HOOK_ADAPTER_TIERS`）⇒ 本机那份新适配器**根本没有机会被 source**。
  这与 #45「改的是 `githooks/`、跑的是全局层」是同一族的**反向**错位。
  判据：`grep -c analysis-paths githooks/adapters/powershell.sh` 当时为 **0**。
- **本次曾做的绕行（已撤销）**：同步适配器到已安装版本、加
  `.xp-gate-powershell-analysis-paths` 与 `PSScriptAnalyzerSettings.psd1`、
  `tests/test_gate_powershell_scope.py`。**A-17 让这条路整体作废**（同批 `.ps1` 在 Gate 5
  另有硬阻断），安装器改为 Python 后本仓重新回到"零 `.ps1`"，上述文件全部删除。
  若要复活：`PSScriptAnalyzerSettings.psd1` 与 scope 文件内容可从本文件 git 历史取回，
  且必须先解决 A-17，否则 Gate 1 过了也会被 Gate 5 拦住。
- **仍未修的上游面**：发现面只要还从 cwd 递归，任何"`.venv` 里有 `.ps1`"的仓都会撞同一堵墙。
  关闭条件：授权后向 `boyingliu01/xp-gate` 开单（建议把 `.venv`/`venv`/`site-packages`
  加入排除表，或在有 `requirements`/`pyproject` 时默认排除）；建议与 A-17 同一批提。

#### A-17 Gate 5 对 staged `.ps1` 无出口：仓库没有 Pester 测试也硬要 `coverage.xml`（未修，上游缺陷）

- **现象（实测，2026-11-16，run 2026-11-16-063754）**：暂存两个 `.ps1` 后，Gate 5 的
  PowerShell 分支打印 `No Pester tests found for coverage measurement`（适配器已确认无测试），
  随后仍走 `❌ BLOCKED - coverage.xml not found, so the 82% PowerShell coverage floor cannot be
  verified`。同一轮 Python 侧是绿的（`Python coverage: 93% ✅ (≥ 82%)`）。
- **为什么是死结**：`gate-5-entry.sh` 的 `powershell)` 分支只认 `coverage.xml`（JaCoCo 形态的
  `<counter type="LINE">`）；没有文件就 `return 1`（#570 fail-closed）。它**不跑**任何覆盖率命令，
  也不区分"这仓压根没有 PowerShell 测试"与"Pester 忘了跑"。语言面由 staged 扩展名决定
  （`gate-0-entry.sh` 的 `.ps1`→`powershell`），所以任何 Python 仓只要**提交一个 `.ps1`**
  就被要求先建起一套 Pester 覆盖率（本机 Pester 6.2.0 在，但要覆盖到 82% 需把安装器拆成
  可 mock 的函数簇，代价远超交付本身）。
- **判据命令**：`grep -n "coverage.xml not found" -B6 ~/.config/xp-gate/hooks/gate-entries/gate-5-entry.sh`
  + 上述报告 JSON 的 `gate5_tests`（`"actual": {"coverage": "N/A"}`、`status: SKIP`，
  但钩子体 exit 1 —— 报告与实际裁决不一致，本身是第二条可报面）。
- **本次处置**：不绕门禁，改**不交付 `.ps1`**——安装器改写为 `install/install.py`（只用标准库，
  解释器探测/venv/pip/shime/PATH 全在 Python 里），`install.cmd`/`uninstall.cmd` 只做
  "找 Python 3 → 转交"的薄壳。这样安装逻辑进入现有 pytest 覆盖面（93%），且不再触发
  powershell 语言面。**撤销条件**：上游把"无 Pester 测试"识别为 not-applicable（或提供
  按语言的覆盖率豁免）之后，`.ps1` 路线可以重新评估——但届时仍须先解决 A-16。
- **关闭条件**：向 `boyingliu01/xp-gate` 开单（建议判据：仓库内不存在 `*.Tests.ps1` 时，
  该语言分支应报 not-applicable 而非 BLOCK；或至少与 Python 的 `PY_TEST_SKIPPED` 同构）。

#### A-18 同一工作树并发跑 pytest 时 xdist 分片会被对方 combine 抢走（实测一次，重跑即绿）

- **现象（实测，2026-11-16）**：第一次提交时本树同时有另一会话在跑测试并提交
  （`9e981d7`）。Gate 5 的 pytest 打印 `3390 passed` 完整汇总，却报
  `❌ BLOCKED - Could not determine Python coverage percentage`；现场只剩 9 个
  `.coverage.<host>.<pid>.<rand>` 分片、无合并后的 `.coverage`，随后还出现一份 24% 的
  `.coverage`（另一会话的子集运行写的）。清掉残留后原样重跑，同一 Gate 5 打印
  `Python coverage: 93% ✅ (≥ 82%)`。
- **机理（推断，未被单独复现）**：pytest-cov 的 controller 在 `sessionfinish` 里
  `combine()` 当前目录下**所有** `.coverage.*` 并删除它们；两个进程同时跑时，先到者的
  combine 会把后到者仍在使用的分片一起吃掉/删掉，后到者于是没有可合并的数据。
- **操作结论（写进本仓工作流）**：**提交门禁跑测试期间，不要在同一工作树再起 pytest**
  （包括子集 `--cov` 跑）。concurrent commit 也建议避免；遇到 `Could not determine`
  先确认没有别的进程在跑，再重跑一次，不要急着改门禁。
- **仍然成立的经验**：`--cov-fail-under` 与 `[tool.coverage.report] fail_under` 同源（82），
  Gate 5 读 `.coverage` 只认仓库根的**合并文件**；残留的低百分比 `.coverage` 会直接判红，
  排查前先 `coverage report --format=total` 看它到底是谁的读数。

---

## B 类：USER ACCEPTANCE 待办（等用户填，AI 不得代填）

### 验收日期: ____（未执行）

### 验收环境

- [ ] 本机 Windows（`D:\projects\故障复盘`）
- [ ] 迁移后的 WSL + dsh

### 判读要点（dry-run，零写入）

| # | 看什么 | 期望 |
|---|---|---|
| 1 | 命令默认行为 | 不加 `--apply` 时**只打印预览**，不发写请求 |
| 2 | 首行固定声明 | `【本结论由 AI 生成，仅供复盘参考，最终以人工复盘结论为准】` |
| 3 | 云端已有结论时 | **拒写**并说明命中哪个源（国内 dev/test/mgr、国际 dev/test/mgr 六处） |
| 4 | 云端已确认时 | 拒写 |
| 5 | 正文长度 | 超 8000 码点被截断且首行声明保留 |
| 6 | 缺 `--user-id` | 报错拒绝（无缺省来源，不从令牌/配置推断） |
| 7 | 审计与锁 | `output/publish-audit/YYYY-MM.jsonl`、`output/publish-locks/` 形态符合预期 |

### 发现的问题

#### Critical
（待填）

#### Major
（待填）

#### Minor
（待填）

### 验收结论

- [ ] ✅ 验收通过 → 可把 Phase 6 标 completed 并关闭本 sprint
- [ ] ⚠️ 发现问题需 Sprint 2 迭代
- [x] ⏸ **尚未验收**（当前状态）

---

## 统计（供 Sprint Summary 引用）

| 类别 | 数量 | 说明 |
|---|---|---|
| 用户验收发现 | **0（未验收）** | 不是"没有问题"，是"还没看" |
| 工程侧 Critical | 0 | — |
| 工程侧 Major | 4 | A-1 真实写未验证 / A-2 走查非全票 / A-3 上游 shell 缺陷未开单 / A-11 全量回归一条负载诱发超时红 |
| 工程侧 Minor | 13（+A-15 已修留档） | A-4 ~ A-10、A-12、A-13、A-14、A-17、A-18（A-16 诊断保留、处置已撤销）；A-15 同日修复，不计入未关闭项 |