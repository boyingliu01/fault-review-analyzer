# Phase 4/6: VERIFY（验证）— sprint-20261103-16

> 本文件覆盖上一 sprint（sprint-20261014-79）的同名摘要；旧版内容在 git HEAD 上可取回。
> 交付面：`fault-review publish` —— **仅当研发云结论为空**时把本地复盘结论回写
> `POST /adAnalysis/created/task-analysis?userId=<int32>`；默认 dry-run，`--apply` 才写。

## 目标

对 BUILD 产出的 publish 子命令做代码走查、测试-规格对齐与质量门禁验证，确认符合
`.sprint-state/specification.yaml`（REQ-1~9 / AC-1~24）且对既有 `fault-review <单号>` 分发契约无回归。

## 执行与证据

### 1. delphi code-walkthrough（external 通道，三席固定）

- **席位事实源** = 仓库根 `.delphi-config.json`（profile=`dev-cloud`）：
  architecture=`s-deepseek-v4.1-flash`、technical=`s-glm-5.3-flash`、feasibility=`g-ling-3.1-flash`，
  provider 均为 whalecloud。
- **通道**：全部经 `scripts/delphi-external-review.cjs` 的 Node 进程执行，**不是** Qoder 原生
  subagent（原生派发会丢弃 `model` 绑定）。台账中每条成功结果的 `requested_model` / `model_used` /
  `channel` 均为 `whalecloud/<席位>` + `external`，无一回落。
- **跨世代不可比**：11-04 13:12–17:2x 的结果出自旧 `local-*` 三席；17:32 起按用户裁定换云端三席。
  两代 verdict 混在同一台账里，是"每轮漂移很厉害"的第一个来源。
- **真实修复 5 处**（均已补/改回归断言）：`_network_kind` 的 realpath 异常改 fail-closed（REQ-7）、
  `_audit_int` 去掉版本相关的全零漂移（AC-10）、`_run_apply` 删除不可达的 LOCK_ERROR 合成（REQ-5）、
  `_confirm_state` 空白串不再塞进否定集合（AC-13）、`_marker_hint` 去掉冗余 assert。
- **末轮真实裁决：未全票**。技术席 4/5 分片 APPROVED；架构席 C 批两份材料 REQUEST_CHANGES；
  可行性席 A-f2 / C-f1 / C-f2 REQUEST_CHANGES；B 批架构与技术 t2 REQUEST_CHANGES。
  逐条规格引文反驳见 `phase-outputs/cw-final-adjudication.md` §3。
- **停止循环的依据（实测，非推断）**：同席同材料重跑会改判——`cw-c-f1-tech-t1` r3/r4 APPROVED →
  r5 REQUEST_CHANGES；`cw-c-f2-tech-t2` r4 REQUEST_CHANGES → r5 APPROVED。采样不确定性 +
  技术席按 ~14KB 分片只看得到部分 `runner.py`，是漂移的两个真因。
- **裁决 DR-017（用户选 A）**：A 的字面形态（把反驳写进 `.code-walkthrough-result.json` 放行）
  **做不到诚实**——`hooks/lib/validate-code-walkthrough.cjs` 无 override 字段，硬要求三席
  APPROVED + `consensus_ratio ≥ 0.90` + 1 小时有效期 + `commit == HEAD`。故执行 DR-016 预先承诺的
  诚实变体：**记录真实裁决与覆盖理由、不写该证据文件、披露残余阻断**。未伪造任何门禁证据。
- **残余阻断（披露，不规避）**：Gate MW 在 `hooks/pre-push` 对非 main/master 分支硬阻断
  ⇒ **本分支任何 push 都会被拦**，直到存在真实全票走查或用户另行裁定。
  **不以"改推 master 以触发 `main_branch_push` 跳过"来规避。**

### 2. test-specification-alignment（#367 HARD-GATE）

- **PASS，score = 100.0**（9/9 REQ 均有 `# @test REQ-*` 映射，`missing = []`，扫描面 **13** 个文件）。
- **发现并修掉一处枚举面漏检**：`tests/publish/test_integration_golden.py`（5 用例）既无 `@test`
  标注也不在 spec 的 `test_plan` 里 ⇒ 扫描器结构上看不见第 13 个测试文件，此前的 PASS 100 是在
  12 个文件上算的。处置：补 `# @test REQ-7` + 在 `test_plan` 登记该文件与其断言面。
  **只增扫描面，未改任何 REQ/AC。**
- **Phase 2 冻结执行**：全量 **3334 passed / 21 skipped**（217.56s），覆盖率 **92.72%**
  （阈值 82，唯一事实源 = pyproject `[tool.coverage.report] fail_under`），7 snapshots passed，
  四类失败（业务代码 / 测试数据 / Specification / 环境）均为 **0**。冻结期间 `tests/` 零写入。
- publish 交付面单独复跑：**407 passed / 2 skipped**（`tests/publish` + `tests/api/test_client_raw.py`，9.05s）。
- 证据：`phase-outputs/test-alignment-report.json`（`head_commit` = `df12e79`、`spec_hash` 绑定当前 spec）；
  `scripts/check_alignment_evidence.py` 判"新鲜且 PASS"。**本 sprint 未使用 `--skip-evidence`。**

### 3. 类型面（声明门禁 vs 实际执行的钩子面，#58）

- 声明门禁 `mypy src/ scripts/`：**Success，188 files**。
- 全局钩子按"每个变更 `.py`"扫，`tests/` 因此在面内：初次 **38 errors / 9 files**。
  用 HEAD blob 副本实测分代——`tests/test_review_entry.py` 的 22 条 `_output` arg-type 在 HEAD 上
  就存在（注解写成 `click.testing.Result`，而 runner 是 `typer.testing.CliRunner`），其余 16 条属本
  sprint 新增/改动文件。
- 处置：38 条全部清零，**只动注解/夹具类型，不动任何断言**（`Result` 改从 typer.testing 导入；
  `_next` 泛型化 + cast；`domestic_ok` 的 conclusion/is_confirm 放宽为 `object`；`FakeCloud` 入参
  cast 为 `PublishCloud`；`get_command(app)` cast 为 `click.Group`；删 1 条 unused ignore；
  `__import__("os").write` → `os.write`；`utcoffset()` 先判 None）。
- 复跑受影响面：**539 passed / 2 skipped**；`ruff check` + `ruff format --check` 全绿（417 files）；
  钩子面 mypy **0 error**。

### 4. xp-gate check --all（钩子外＝空变更面，"10 passed" 不是质量证据）

命令 exit 0、汇总 `10 passed / 7 skipped / 17 total`，但逐关卡读下来大部分是**空跑**。
原始输出留存 `phase-outputs/xp-gate-check-all-p4.txt`，特征行：

| Gate | 实测输出 | 含义 |
|------|----------|------|
| 3 复杂度 | `SKIPPED - Complexity (no source files to check).` | 未测 |
| 4 SOLID | `✓ No violations found` + `Files checked: 0` / `0ms` | 21 条规则跑了 0 个文件 |
| 6 架构 | `Grade withheld: archlint analysed 0 of 31242 source file(s), so it did not cover python.` 后仍打 `✅ no high/critical findings` | **0 findings 是"没测"，不是"干净"** |
| 7 IaC | `PASSED - No IaC files detected in changes.` | 空变更面 |
| 8 密钥 | `PASSED - No secrets detected.` | 空变更面；真实拦截在 commit 的暂存面 |
| 10 SAST | `SKIPPED - SAST (no supported language files changed)` | 未测 |
| test-layers | `Sources: 0 files` / `Tests: 0 total`，却打 `Paired: 0/0 (100%)` | 空面假百分比 |
| pbt | `Test files: 0` + `No test files found.` | 未测 |

- **原因**：CLI 形态没有暂存/变更集，多数关卡按"变更文件"取面 ⇒ 面为空。7 个 skipped 关卡自陈
  `Requires git-staged context` / `not invokable from the CLI`（0/1/5/9/11/12/13 只在 pre-commit 里跑）。
- **唯一真扫了面的是 Gate 2**（全仓 1265 文件 / 716 clones），但报的克隆全在
  `.sprint-history/commit-65-*.txt` 与 `.pre-commit-config.yaml` ↔ 文档内嵌 yaml，**不在 publish 变更面**，
  且未打印阈值裁决行。
- **另一处口径差（登记，不改）**：python-health 报 `Python: ✅ C:\Python315\python.exe (3.15.2)`
  而 `Env: venv (.venv)` ⇒ 它解析到的 `python` 与跑测试用的解释器不是同一个。本 sprint 一切
  测试/类型结论均以显式 `./.venv/Scripts/python.exe` 为准。
- **结论**：不把 "10 passed" 当质量证据。真实证据是 §2 的 3334 passed @ 92.72%、§3 的 ruff +
  两侧 mypy 全绿、#367 PASS；密钥面的真实判据在提交时的 Gate 8 暂存扫描。

### 5. native Delphi 通道复发（xp-gate#711）

- 现场核对发现 `~/.qoder/agents/delphi-{architecture,technical,feasibility}.md` 于 **11-05 10:14**
  被写回（本 sprint 11-04 卸载过），`scripts/check_delphi_local_models.py` 判红。
- 处置：按 AGENTS.md 既定路径跑官方 `xp-gate delphi-setup --uninstall`（三份 removed），
  复跑判据 **exit 0 / PASSED**，机器级 channels 仍仅 external。**未手改任何门禁脚本。**

### 6. 浏览器验证（Layer 4）

**N/A**：交付面是 CLI 子命令 + 云端写回，无 UI/前端改动；`src/ui/` 与报告模板均未触碰。
不以"看起来测过了"充当浏览器证据。

### 7. 测试纪律（用户明令，全程遵守）

- **测试期未经允许不得修改生产环境数据**：全部 HTTP 走 `httpx.MockTransport`，
  **零真实请求**发往 `/adAnalysis/created/task-analysis`；写路径默认关闭（dry-run），
  `--apply` + `DEVCLOUD_WRITEBACK_ALLOW` 双开关，CI 从不设置该变量。
- 真实写回仅限用户指定测试单 + 显式授权 + 人工执行，本 sprint **未发生任何真实写**。

## 变更面清单（供 Phase 5 决策）

- 新增：`src/publish/`（8 模块）、`tests/publish/`（14 文件）、`tests/api/test_client_raw.py`、
  `scripts/check_publish_lock_root.py`、`docs/plans/2026-11-03-publish-review-conclusion-design.md`
- 修改：`src/cli/review_entry.py`、`src/api/client.py`、`pyproject.toml`、`docs/DEPLOYMENT.md`、
  `.delphi-config.json`、`scripts/check_delphi_local_models.py` 及 4 个既有测试文件
- **全部尚未提交**（batch C 为未跟踪文件，`git diff` 看不见；须用
  `git ls-files --others --exclude-standard src/publish tests/publish` 枚举）。

## 遗留 hazards（不阻断，登记待处置）

1. **Gate MW push 阻断**（见 §1）：本分支 push 会被拦，需真实全票走查或用户另行裁定。
2. `.sprint-state/phase-outputs/specification.yaml` 是**上一个 sprint**（sprint-20261012-235834）的
   规格副本，与本 sprint 的 `.sprint-state/specification.yaml` 不同源；误用它跑生成器会得到跨 sprint
   假 PASS（#67 同族）。本次未删（属历史记录），但**一切对齐命令必须显式
   `--spec .sprint-state/specification.yaml`**。
3. `xp-gate check --all` 的 CLI 空变更面（见 §4）：属上游门禁形态问题，本仓不手改钩子。
4. 走查末轮未全票的实质分歧已逐条记录在 `cw-final-adjudication.md`，未被"覆盖"抹掉。

---

status: completed
outputs:
  - .sprint-state/phase-outputs/test-alignment-report.json（PASS / score 100 / 13 files）
  - .sprint-state/phase-outputs/cw-final-adjudication.md
  - .sprint-state/phase-outputs/xp-gate-check-all-p4.txt
  - .sprint-state/feedback-log.md（2026-11-12 VERIFY 段，7 小节）
  - .sprint-state/decisions.md（DR-017）
  - .sprint-state/phase-outputs/phase-4-summary.md（本文件）
decisions:
  - DR-017：用户选 A；因校验器无 override 字段，执行"记录真实裁决 + 不写证据文件 + 披露 Gate MW 阻断"的诚实变体
  - 不伪造 `.code-walkthrough-result.json`（承 DR-013 口径）
  - 对齐枚举面漏检就地修复（补标注 + test_plan 登记），不改 REQ/AC
  - 38 条钩子面类型错误按"只动注解"清零，并以 HEAD blob 分代区分预存缺陷
  - native Delphi agent 复发走官方 uninstall，不手改门禁
next_phase_context:
  - Phase 5 需先过 VERSION-GATE，再做**分支完成决策（4 选项）**；提交与 push 均需用户显式授权
  - push 会被 Gate MW 拦（非 main/master 分支 + 无全票走查证据），必须在决策时向用户明示
  - 真实基线：3334 passed / 21 skipped @ 92.72%；publish 面 407 passed / 2 skipped；ruff 与两侧 mypy 全绿
  - 交付为 dry-run-only 形态，全部 HTTP mocked；任何真实写回需另行授权