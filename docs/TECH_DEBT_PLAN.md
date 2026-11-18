# 技术债清理计划：让项目全量符合 xp-gate 质量门禁

> 目标：`xp-gate` 全部门禁对**任意改动**都能一次通过，不再出现"改到某个文件就被 Gate 3 拦下"。
> 设计上的约束来源是 Gate 3 按 `lizard -C 5` 判**整文件**，所以清理单位是「文件」，不是「函数」。
> ⚠️ 2026-11-18 之前，本仓实际执行的 Gate 3 因计数写法恒 PASS，这条约束**没有执行力**；
> 现已修复为**真拦**（issue #94），约束重新生效——动到哪个 `.py`，那个文件就得先降到 CCN ≤ 5。

## 0. 当前基线（每次推进都重新量，不凭记忆）

量具：`python scripts/ccn_debt_report.py`（唯一口径，别用手写正则临时统计）

**本节不再钉住具体数字**——钉一次就埋一条会腐烂的事实源。要不要看当前债务、多少条、
哪些文件，一律跑上面那条命令当场读输出。

2026-10-25 确实做到过 0；此后新功能（`src/publish/*`、报告模板、图片链路等）重新长回
了债，而 Gate 3 因下述口径缺陷**从未拦过**（见「Gate 3 的实际执行力」），于是清零状态
没有任何机器保护、也没人再量。当前读数与清理队列以命令输出为准。

### Gate 3 的实际执行力（2026-11-18 实测）

- 本机钩子的目录解析顺序是 **project → global → script**（`hook-module-resolution.sh`
  的 `HOOK_ADAPTER_DIR_TIERS` / `HOOK_GATE_TIERS`）：仓库 `githooks/adapters/` 没有
  `gate-3.sh`，于是 `GATE_DIR` 落到仓库 `githooks/` ⇒ **实际执行的是仓库那份
  `githooks/gate-3.sh`**（不是全局层）。"全局层一定赢"的旧说法已不成立。
- 仓库那份数警告的写法是 `grep "^Warning cnt"`，而 lizard 的汇总行以 `Total nloc`
  开头、"Warning cnt" 在行中 ⇒ **恒取 0 ⇒ 恒 PASS**。实测：把 CCN 20 的
  `src/analyzer/image_evidence.py` 放进暂存区提交，Gate 3 报 `warnings: 0 / PASS`。
- 全局层 `~/.config/xp-gate/adapters/gate-3.sh` 已改成按 `--csv` 计数（上游 #543），
  但按上面的解析顺序它在本仓不参与判定。
- 结论：**"全量符合门禁"目前只对其他门禁成立**；复杂度这一维没有执行力，P5 的
  真实进度只能由 `scripts/ccn_debt_report.py` 的当场输出定义。

### 修复：计数改读 CSV，并改为真拦（2026-11-18，issue #94）

- 仓库那份 `githooks/gate-3.sh` 已改为读 `lizard --csv` 的第 2 列（CCN）计数
  （列序与版本无关），不再解析表格；并补上原先缺失的三档：
  超阈值 → `BLOCK`；`lizard` 不可用（pyproject 里 `lizard==1.21.3` 是 dev 依赖）
  → `BLOCK`；CSV 读不到解析行 → 先跑阳性探针，探针能解析则是"输入无函数"（`SKIP`），
  否则 `BLOCK`（工具坏了不能被读作干净）。
- 按 2026-11-18 裁定选 **BLOCK**（不是只报不拦）。直接后果：**任何含 CCN > 5 函数的
  `.py` 在被改动时都会阻断提交**，必须在同一笔提交里把该文件清零。
- 判据：`tests/test_gate3_ccn_counting.py`（用假 lizard 驱动真实的 `--csv` 计数与
  各分支，不依赖宿主装了哪一版）；实跑样例见该文件的类名。
- 注意剩余盲区：`lizard` 对**不存在**的路径静默 exit 0，若上游把错误路径塞进
  `CHANGED_FILES`，本门禁会落到"输入无函数"的 `SKIP`。钩子的 `CHANGED_FILES` 取自
  `git diff --cached --diff-filter=ACM`（只含存在的文件），故不另加路径校验。

### 下一步目标

以命令读数为准挑文件清理（有测试保护的在前）；清理顺序现在由 Gate 3 强制——
凡是这次要动的文件，必须先降到 CCN ≤ 5 才能提交。

> ✅ 2026-10-25 批次 34：**两个最大的脚本清零**（6→0、7→0，共 13 个函数），
> 超额量 183 消掉。`generate_client_report.py` 的最大 CCN 从 **51** 降到无超标，
> `export_review_archive.py` 从 **42** 降到无超标。等价性靠**真实数据差分对跑**：
> 前者 169 行逐字节相同；后者真实生成整套 636 文件归档，635 个 sha256 完全相同 +
> xlsx 17770 个单元格逐个比对一致，唯一差异是 `index.html` 里的 `datetime.now()`。
>
> ✅ 2026-10-25 批次 35：`compare_ai_vs_manual_review.py` 3→0（`main` **50**、
> `load_ai` 21、`load_manual` 17），超额量 73 消掉。真实数据对跑：控制台 13 行逐字节
> 相同、落盘 JSON 的 `_summary` + 181 条 `detail` 逐字段相同；合成边界对跑 135 行
> 归一化后完全一致。

> ✅ 2026-10-25：**`src/` 圈复杂度债务全部清零**。最后 5 个文件 / 10 个函数：
> `code_analysis.py`（15、15、7）、`cluster.py`（13、12、8）、`middleware.py`（12、11）、
> `routes/reports.py`（7）、`cli/recurrence.py`（9）。主脚本 114 行 + recurrence 39 行
> 对跑一致；新增 `tests/analyzer/test_refactor_fallbacks.py` 21 个用例补覆盖率，
> 92.58% → 92.67%。**发现一处保持原状的不对称**（`build_result` 的 tasks 与
> noise_tasks 两条路径对越界下标口径不同），用测试锁住而非"顺手统一"。
> ✅ 2026-10-25：`src/analyzer/duplicate/detector.py` 已清零（4 → 0，`candidate_from_task`
> CCN 16、`find_all_pairs` CCN 16、`_match` CCN 12、`find_related` CCN 11）+
> `src/cli/commands/report.py` 已清零（2 → 0，`generate` CCN 16 / 95 行）。
> 对跑 218 行一致；两次踩到"抽函数但判定条件留在调用方"→ CCN 不降反涨。
> ✅ 2026-10-25：`src/analyzer/handlers/analyze.py` 已清零（2 → 0，`analyze_root_cause_deep`
> CCN 18 / 73 行）+ `src/analysis/sql_change_analyzer.py` 已清零（3 → 0，状态机
> `_strip_comments_and_mask_literals` CCN 17）。对跑发现一处 `try` 边界挪动导致的
> 行为变更（转换函数的异常不再被降级）。
> ✅ 2026-10-25：`src/cli/review_check.py` 已清零（2 → 0，`check` CCN 20）。
> ✅ 2026-10-25：`src/rules/engine.py` 已清零（4 → 0，`check` CCN 20、`_match_with_context`
> CCN 14）。**YAML/JSON 两个加载器里各写一遍的一模一样的 14 行 `Rule(...)` 构造**
> 收成一份 `_RULE_FIELD_DEFAULTS` 映射表。对跑抓到一处真实行为变更（config 失败
> 会短路其余探测）。
> ✅ 2026-10-25：`src/api/server.py` 已清零（3 → 0，`lifespan` CCN 20、
> `_recover_jobs` CCN 19、`create_app` CCN 15/112 行）。`_recover_jobs` 里**逐字重复
> 三遍的分页循环**合并成 `_paginate_job_ids`，62 行 → 12 行。覆盖率 92.40% → 92.50%。
> ✅ 2026-10-25：`src/api/routes/reviews.py` 已清零（4 → 0，最重 `upload_review_file`
> CCN 22 / 177 行）。6 处内联 `raise HTTPException` 字典收敛成 3 个构造器。
> ✅ 2026-10-25：`src/analyzer/requirement_context.py`（1 → 0，CCN 27）与
> `src/preprocessor/processor.py`（1 → 0，CCN 24 / 143 行）已清零。对跑抓到一个真 bug：
> `_as_int_id` 少做一次 `int()`，`bool` 内部 ID 会从 `1` 变成 `True`。

> ✅ 2026-10-25：`src/embedding/generator.py` 已清零（4 → 0，最重 `embed_batch` CCN 28）。
> 合并了 3 处逐字重复的实现（`embed_batch` 的有/无缓存双分支、`_local_embed_*` 里两份
> SHA256 向量化、两处 `except` 造异常），覆盖 92.29% → **92.42%**。
> ✅ 2026-10-25：`src/ui/streamlit_app.py` 已清零（13 → 0，最重 `_render_single_detail`
> **CCN 69 / 187 行**，是 `src/` 里最大的超标函数）。**`src/ui/` 至此全部达标。**
> ✅ 2026-10-24：`src/analyzer/image_evidence.py` 已清零（4 → 0，最重 `get_image_evidence` CCN 11）。
> ✅ 2026-10-24：`src/analyzer/review/base.py` 已清零（4 → 0，最重 `_review_candidate` CCN 11）。

> ✅ 2026-10-24：`src/cli/commands/analyze.py` 已清零（5 → 0，最重 `_save_cluster_report` CCN 17）。
> ✅ 2026-10-24：`src/feedback/recurrence_detector.py` 已清零（6 → 0，最重 `detect` CCN 12）。
> ✅ 2026-10-24：`src/ui/review_data.py` 已清零（7 → 0，最重 `build_improvement_summary_df` CCN 12）。
> ✅ 2026-10-24：`src/report/generator.py` 已清零（7 → 0，最重 `_export_excel` CCN 15）。
> ✅ 2026-10-24：`src/api/file_parsers.py` 已清零（7 → 0，最重 `parse_review_file` CCN 29）。
> ✅ 2026-10-24：`src/api/job_runner.py` 已清零（9 → 0，最重 `submit` CCN 12）。
> ✅ 2026-10-24：`src/analyzer/pipeline.py` 已清零（12 → 0，最重 `run_single` CCN 17、`close` 13）。
> ✅ 2026-10-24：`src/api/client.py` 已清零（12 → 0，最重 `get_commits` CCN 27、`_request` CCN 22）。

> `src/ui/streamlit_app.py` 的 `_render_single_detail`（CCN 69 / 187 NLOC）是全仓最大单点，
> 但它跑在 Streamlit 渲染层、测试是 mock 驱动，等价验证成本最高 —— 建议放在 `src/` 批次末段。
> 与之相对，`src/api/client.py`、`src/api/file_parsers.py` 是纯逻辑、测试覆盖足，先啃性价比更高。
>
> ✅ **`scripts/` 中"有测试保护"的文件已全部清零**——剩余 29 个脚本文件全部无测试，
> 需要先决定"补测试 / 直接删 / 接受手工验证"。
>
> 🔄 **当前策略（2026-10-23 起）**：`scripts/` 无测试文件挂起待决策，
> 优先推进 `src/`（生产代码，有 91% 覆盖率兜底）。建议**从"只超 1~2"的文件往上做**，
> 单批风险低、易做等价性比对。
>
> ⚠️ **"无测试"口径在 2026-10-22 修正过**：此前看板用裸文本正则取测试引用面，被
> `tests/test_scripts_type_scope.py` 的 docstring 骗过，把 `analyze_faults.py` 等
> **7 个无测试文件**标成"有测试"。修正后无测试 29 → 36。**看板自身也是被测对象**，
> 它的判据错了，整张优先级队就都错了。

其他门禁当前状态：pytest **2858 passed + 1 xfailed（xp-gate #577 上游缺陷锁，
`xfail(strict=True)`；上游修好后会 XPASS 判红以逼人移除标记） / 3 skipped**、
覆盖率 **91.88%**（阈值 82%）、ruff / mypy / gitleaks / detect-secrets 全绿。

## 1. 为什么不能一次清完

- **单文件是全或无的**：一个文件只要有 1 个函数 CCN 6，改它就会被 Gate 3 判红。
  所以要么整个文件降到 0，要么碰都不要碰。112 个文件无法在少量提交里做完。
- **回归面不可控**：`src/` 是业务代码，`streamlit_app.py` 最高 CCN 69，
  拆解会动渲染路径。一次做太多，一次全量测试（4-5 分钟）根本定位不出是哪一处坏了。
- **提交门禁本身是安全网，也是节流阀**：每次提交都要全量跑一遍门禁（实测 7 分钟），
  批次越大，失败后重试的成本越高。

因此策略是**小批、可回滚、每批都留下可验证的行为证据**。

## 2. 优先级判据（为什么按这个顺序）

`scripts/ccn_debt_report.py` 的队列已内置排序，依据三条：

1. **有测试保护优先**（`✅` 标记）。没有测试的文件改完只能靠人工验证，
   在"清理技术债"这件事上属于**负收益风险**——把可维护性问题换成回归缺陷不划算。
2. **超标幅度小优先**（`CCN−5` 小的先做）。CCN 6 通常只需抽一个判断函数；
   CCN 42 需要重新设计控制流，性质不同，必须单独规划。
3. **文件内函数数少的优先**。1 个函数的文件可以一次做到 0，立刻从债务表消失；
   13 个函数的文件要分多次提交才不会一次动太多。

## 3. 分批计划

### P0：收尾本轮的收尾工作（小、必做）

| # | 工作 | 判据 |
|---|---|---|
| P0-1 | `scripts/ccn_debt_report.py` 进仓并加测试 | 自带测试锁口径（Warnings 区块解析、风险排序） |
| P0-2 | 把"债务数字"接进文档，防止后续漂移 | 本文件 §0 与实跑一致 |
| P0-3 | ✅ **已修（2026-10-25 批次 47）** —— 原状：`verify_delivery.py` 真实运行在红，`build_delivery_tree` 自检报 54 条"未知真实单号"。根因是 10 个真实单号**早就在交付面内**但 `TICKET_MAP` 漏收（4 个在 `CHANGELOG.md` 的历史重构记录里被引用作示例，6 个在 `data/standards/online-source/docs/*.md` 里作为"规范来源：安全治理单/故障单xxx"引用）。已按空闲槽 90000019/31/32/40–46 补登，并在值旁注明每条的出处文件与语义 | ~~补齐 `TICKET_MAP`~~ → 已补齐；`python scripts/verify_delivery.py` 现在 exit 0 |

### P1：`scripts/` 剩余 48 个文件（**先做**）

理由：脚本是我改动最频繁的区域；且 `scripts/` 里多数文件职责单一（CLI 入口 + 几个纯函数），
拆分收益直接，风险低于业务代码。

按风险分三档推进，每档一个提交：

| 档 | 内容 | 文件数 | 说明 |
|---|---|---|---|
| P1-a | 有测试、单文件 ≤ 3 个超标函数 | ~20 | 最快出活，逐个降 0 |
| P1-b | 有测试、单文件 4-7 个超标函数 | ~12 | `build_delivery_tree.py`、`generate_client_report.py` 等 |
| P1-c | 极端值单独规划 | 3-4 | `export_review_archive.export_excel` CCN 42 / `render_report` CCN 40；`generate_client_report.render_md` CCN 51 |

`scan_zero_reader_assets.py`（13 个）与 `scripts/temp/*`（探索脚本）**单独决策**：
- `scan_zero_reader_assets.py` 是分析工具，改动不影响生产链路，可放中优先级；
- `scripts/temp/*` 应优先判断**该不该留在版本库**，而不是花力气重构。
  留着的探索脚本是债务的永久来源。

### P2：`src/` 64 个文件（业务代码，稳字优先）

| 档 | 内容 | 文件数 | 说明 |
|---|---|---|---|
| P2-a | 1 个超标函数 CCN 6-7 | ~20 | 抽出单个判断/循环体，行为等价性最容易证明 |
| P2-b | 1-2 个超标函数 CCN 8-10 | ~18 | 同上，稍多分支 |
| P2-c | 3-5 个超标函数的模块 | ~20 | 按职责切分，逐个模块一个提交 |
| P2-d | 极端值单独规划 | 5 | `ui/streamlit_app.py`（CCN 69，13 个）、`api/client.py`（27，12 个）、`api/file_parsers.py`（29）、`embedding/generator.py`（28）、`analysis/improvement_recommender.py`（27） |

**P2-d 单独成批的理由**：这些不是"抽个函数"能解决的，需要先读懂控制流再决定
是否引入策略表 / 状态机。其中 `streamlit_app.py` 是单文件 UI，拆分要动渲染路径，
必须有对应的 UI 测试兜底（当前 `tests/ui/` 是 mock-based，覆盖有限）——
**如果测试兜不住，宁可先补测试再拆**。

## 4. 每批的完成定义（DoD）

一批算完成，必须同时满足：

1. `python scripts/ccn_debt_report.py --file <该文件>` 显示 **0 个超标函数**；
2. `ruff check` + `ruff format` + `mypy src/ scripts/` 通过；
3. **全量** `pytest tests/ --cov=src` 通过，覆盖率不低于 91.05%（不因重构下降）；
4. 对判据型代码，额外做**行为验证**（不是"测试还绿"，而是直接跑出结论）：
   - 校验/门禁类：构造坏输入，确认仍判红且理由可读；
   - 转换/脱敏类：给定输入，确认输出与重构前逐字一致；
5. 提交信息写清"清理前 → 清理后"的具体数字，并更新本文件 §0 的基线；
6. `git push` 后 `git rev-parse HEAD origin/master` 一致。

## 5. 风险与对策

| 风险 | 对策 |
|---|---|
| 一次拆太多，回归定位不出 | 单批 ≤ 5 个文件；每批先跑该模块测试再跑全量 |
| 拆出行为差异，但测试没覆盖到 | 判据型代码强制做"坏输入仍判红"的行为验证 |
| 覆盖率因拆分下降 | 阈值 82%，但**内部目标是不低于 91.05%**；若下降须查明是新增未覆盖分支还是有删除 |
| `~/.config/xp-gate/hooks` 被并发安装覆盖 | 每批开始/结束跑 `python scripts/patch_xp_gate_hooks.py --check`；异常时 `--apply` 重放（0.35+ 分片布局下 pre-commit 那组只做行为复验，其余 3 个目标仍可重放） |
| 债务清完但新增超标又冒出来 | 依赖 Gate 3 本身：任何改到超标的文件都会被拦，天然阻止新增 |

## 6. 反向约束（什么不做）

- **不为了 CCN 数字好看而降低可读性**。把一个 40 行的清晰函数拆成 8 个
  `_step_1.._step_8` 是欺骗门禁，不是清理债务。拆出来的每个函数必须有可命名的职责。
- **不改判据**。重构过程中任何"顺便把这里放宽一点"的冲动都要拒绝；
  门禁的严格性正是这次清理的目的。
- **不为不能证明行为的代码做重构**。无测试覆盖 + 无法人工验证 ⇒ 先补测试，
  或者记录为已知债务，而不是赌。

## 7. 进度记录

| 日期 | 批次 | 结果 |
|---|---|---|
| 2026-10-21 | 上一轮 | 4 个 scripts 文件降 0（15 个函数）；`scripts/` 138 → 123 |
| 2026-10-22 | P0-1 | `scripts/ccn_debt_report.py` 进仓（量具，自身 0 超标 + 10 条口径测试） |
| 2026-10-22 | P1-a(1) | `check_alignment_evidence.py` 降 0（`_is_ancestor` 6、`check_evidence` 15）|
| 2026-10-22 | 判据修正 | 看板漏认「脚本 subprocess 式」测试引用 → 有测试保护文件 66 → 74 |
| 2026-10-22 | P1-b(1) | `build_delivery_tree.py` 降 0（6 个函数，超额量 44）；用 tree hash 证明行为等价 |
| 2026-10-22 | 判据修正(2) | 看板把 gitignored 的 `scripts/temp/` 算进债务 → 改为只扫 git 跟踪文件，总数 -6 |
| 2026-10-22 | P1-b(2) | `parse_standards.py` 降 0（CCN 43 单函数）；用 8361 行真实文本逐字节证明等价 |
| 2026-10-22 | P1-b(3) | `scan_zero_reader_assets.py` 13 → 0；13 次改动 13 次输出相同 |
| 2026-10-22 | P1-c(1) | **修正看板"有测试"判据**（docstring 骗过正则，漏报 7 个无测试文件） |
| 2026-10-22 | P1-c(2) | `analyze_faults.py` CCN 31 → 0；合成 Excel 驱动报告比对相同 |
| 2026-10-22 | P1-c(3) | `gen_standards_provenance.py` 5 → 0；重生成 provenance JSON 逐字节相同 |
| 2026-10-22 | P1-c(4) | `generate_alignment_report.py` 4 → 0；报告比对相同 |
| 2026-10-22 | P1-c(5) | `verify_ci_locally.py` 4 → 0；`--quick` 输出比对相同 |
| 2026-10-22 | P1-d(1) | `align_duplicate_conclusions.py` 2 → 0；真实 output/ 全量输出相同 |
| 2026-10-22 | P1-d(2) | `regenerate_improvements.py` 1 → 0；合成数据输出相同 |
| 2026-10-22 | P1-d(3) | `rerun_conclusions.py` 2 → 0；三口径统计与落盘清单相同 |
| 2026-10-23 | P2-a(1) | `reuser.py`、`fetch.py`、`clusters.py` 各 1 → 0；34 行行为快照相同 |
| 2026-10-23 | P2-a(2) | `validator.py`、`preprocess.py`、`report.py`、`llm_provider.py`、`delphi_reviewer.py`、`clustering/analyzer.py` → 0；105 行快照相同 |
| 2026-10-23 | P2-a(3) | `issue_map.py`、`standards_wording.py`、`analyze.py` → 0；44 行快照相同 |
| 2026-10-23 | P2-a(4) | `reuse.py`、`job_store.py`、`cli/fetch.py`、`root_cause/prompts.py`、`labeling/generator.py` → 0；43 行快照相同 |
| 2026-10-23 | P2-a(5) | `introduce_diff.py`、`review/material.py`、`feedback/manager.py` → 0；60 行快照相同 |
| 2026-10-23 | P2-a(6) | `handlers/review.py`、`cluster_scatter.py`、`conclusion_reviewer.py` → 0；34 行快照相同 |
| 2026-10-23 | P2-a(7) | `utils/helpers.py`、`utils/excel_reader.py`、`reasoning/generator.py` → 0；**顺带修掉 `chunk_text` 死循环** |
| 2026-10-23 | P2-a(8) | `config/manager.py`、`feedback/notifier.py`、`utils/diff_utils.py` → 0；66 行快照相同 |
| 2026-10-23 | P2-a(9) | `analysis/violation_detector.py`、`analyzer/handlers/standards.py` → 0；142 行快照相同 |
| 2026-10-23 | P2-a(10) | `api/job_notifier.py`、`analysis/root_cause/analyzer.py` → 0；97 行快照含 2 个 prompt 的 SHA256 |
| 2026-10-23 | P2-a(11) | `analysis/standards_matcher.py` 4 函数 → 0；28 行快照相同；补 5 条 embedding 路径测试，覆盖率 91.32% → 91.57% |
| 2026-10-23 | P2-a(12) | `analysis/improvement_recommender.py` 8 函数（CCN 27/22/15/11/11/10/10/9）→ 0；155 行快照相同 |
| 2026-10-23 | P2-a(13) | `tests/test_dependency_hygiene.py` 6 函数（11/10/7/6/6/6）→ 0；消掉 3 份重复判据；185 条成对判定 + 100 行与旧版一致 |
| 2026-10-24 | P2-a(14) | `src/api/client.py` 12 函数（27/22/11/9/8/8/8/8/7/7/7/6）→ 0；265 + 12 条新旧对跑逐字节相同；覆盖率 91.71% → 91.88% |
| 2026-10-24 | P2-a(15) | `src/analyzer/pipeline.py` 12 函数（17/13/12/11/11/9/7/7/7/6/6/6）→ 0；两域复审映射合并成一处；101 + 30 条新旧对跑逐字节相同；覆盖率 91.88% 持平 |
| 2026-10-24 | P2-a(16) | `src/api/job_runner.py` 9 函数（12/10/9/8/8/7/7/6/6）→ 0；58 条新旧对跑**抓到并修掉 1 处语义走样**（空串条目被过滤）；覆盖率 91.88% 持平 |
| 2026-10-24 | P2-a(17) | `src/api/file_parsers.py` 7 函数（29/18/13/10/8/6/6）→ 0；39 条**真实 .xlsx 驱动**的对跑逐字节相同；覆盖率 91.88% → **92.14%** |
| 2026-10-24 | P2-a(18) | `src/report/generator.py` 7 函数（15/12/11/11/9/9/8）→ 0；59 条对跑逐字节相同（含 md/html/excel 产物）；覆盖率 92.14% → **92.17%** |
| 2026-10-24 | P2-a(19) | `src/ui/review_data.py` 7 函数（12/10/8/6/6/6/6）→ 0；53 条对跑**抓到 3 处差异**（1 处必须回退、1 处必须修、1 处差点改错）；覆盖率 92.17% 持平 |
| 2026-10-24 | P2-a(20) | `src/feedback/recurrence_detector.py` 6 函数（12/11/9/8/6/6）→ 0；92 条对跑一致；**含顺序不变性**（issue #38）；覆盖率 92.17% → **92.18%** |
| 2026-10-24 | P2-a(21) | `src/cli/commands/analyze.py` 5 函数（17/15/9/6/6）→ 0；60 条对跑比**退出码+控制台全文+落盘内容**一致；覆盖率 92.18% 持平 |
| 2026-10-24 | P2-a(22) | `src/analyzer/image_evidence.py` 4 函数（11/9/9/6）+ `src/analyzer/review/base.py` 4 函数（11/10/8/8）→ 0；94 条对跑逐字节一致；覆盖率 92.18% → **92.26%** |
| 2026-10-24 | P2-a(23) | `src/analysis/code_change_analyzer.py` 4 函数（13/10/6/6）+ `src/cli/review_entry.py` 4 函数（13/10/7/6）→ 0；71 条对跑逐字节一致（CLI 端比退出码+控制台全文）；覆盖率 92.26% → **92.29%** |
| 2026-10-25 | P2-a(24) | `src/ui/streamlit_app.py` 13 函数（**69**/19/13/12/9/8/8/7/7/7/7/6/6）→ 0；70 场景 519 行 `st.*` 调用序列完全一致；**`src/ui/` 全部达标**；覆盖率 92.29% 持平 |
| 2026-10-25 | P2-a(25) | `src/embedding/generator.py` 4 函数（28/14/7/6）→ 0；391 行对跑完全一致（比真值+缓存键+熔断/限流计数+异常上下文+发出请求）；合并 3 处逐字重复实现；覆盖率 92.29% → **92.42%** |
| 2026-10-25 | P2-a(26) | `src/analyzer/requirement_context.py`（27）+ `src/preprocessor/processor.py`（24/143 行）→ 0；319 + 179 行对跑一致；**对跑抓到 `bool` 内部 ID 从 `1` 变 `True` 的真 bug**；覆盖率 92.42% 持平 |
| 2026-10-25 | P2-a(27) | `src/api/routes/reviews.py` 4 函数（**22**/177 行、9、6、6）→ 0；390 行对跑一致（比 HTTP 状态码 + 响应体三字段）；6 处内联 HTTPException 字典收敛成 3 个构造器；**发现 `InvalidFilePath` 分支新旧均不可达**；覆盖率 92.40% |
| 2026-10-25 | P2-a(28) | `src/api/server.py` 3 函数（20、**19**、15/112 行）→ 0；299 行对跑一致（比路由表+state+调用序列+双进程租约）；**逐字重复 3 遍的分页循环合并**，`_recover_jobs` 62→12 行；覆盖率 92.40% → **92.50%**；超标函数总数首次跌破 100 |
| 2026-10-25 | P2-a(29) | `src/cli/review_check.py` 2 函数（**20**、6）→ 0 + `src/rules/engine.py` 4 函数（**20**、14、6、6）→ 0；221 行 + 300 行对跑一致；**YAML/JSON 各写一遍的 14 行 `Rule(...)` 构造收成一份**；对跑抓到真实行为变更（config 失败短路其余探测）；覆盖率 92.50% → **92.55%** |
| 2026-10-25 | P2-a(30) | `src/analyzer/handlers/analyze.py` 2 函数（**18**/73 行、7）→ 0 + `src/analysis/sql_change_analyzer.py` 3 函数（**17** 状态机、10、8）→ 0；208 行对跑一致（含 28 个 strip 边界 + 11 种 isRollBack 取值）；**对跑抓到 `try` 边界挪动**（转换函数异常不再被降级）；覆盖率 92.55% → **92.58%**；`src/` 完成度 92% |

| 2026-10-25 | P2-a(31) | `src/analyzer/duplicate/detector.py` 4 函数（**16**、**16**、12、11）→ 0 + `src/cli/commands/report.py` 2 函数（**16**/95 行、6）→ 0；218 行对跑一致（含 19 种 task_data 形态 + 10 种 progress 形态 + 「禁止重复配对」+ 15 组 CLI 退出码/落盘）；**两次踩到「抽函数但判定条件留在调用方」** → CCN 不降反涨；覆盖率持平 **92.58%**；`src/` 完成度 **95%**（200 → 10） |
| 2026-10-25 | P2-a(32) | `code_analysis.py` 3（**15**、**15**、7）+ `cluster.py` 3（**13**、12、8）+ `middleware.py` 2（12、11）+ `routes/reports.py` 1（7）+ `cli/recurrence.py` 1（9）→ **全 0**；主脚本 114 行 + recurrence 39 行对跑一致；新增 21 个用例补覆盖率 92.58% → **92.67%**；**`src/` 完成度 100%**（约 200 → 0） |
| 2026-10-25 | P2-a(33) | `scripts/generate_client_report.py` 6 函数（**51**/210 行、23、18、15、12、6）→ **全 0**；169 行对跑逐字节相同（真实 181 单）；`render_md` 按「一~七」章节拆 9 个 `_sec_*`；`aggregate` 累加搬进 `_Agg`；覆盖率持平 **92.7%**、2885 passed |
| 2026-10-25 | P2-a(34) | `scripts/export_review_archive.py` 7 函数（**42**/216 行、**40**/156 行、13、10、9、7、6…）→ **全 0**；**真实生成整套归档差分对跑**：636 文件里 635 个 sha256 相同，xlsx 17770 个单元格值/样式一致，`index.html` 唯一差异是 `datetime.now()`；`export_excel` 拆 8 个 `_sheet_*`、`render_report` 拆 8 个 `_rep_*`、`main` 拆 5 步；超标函数 73 → **60**，文件 29 → **27**，超额量消掉 183 |
| 2026-10-25 | P2-a(35) | `scripts/compare_ai_vs_manual_review.py` 3 函数（**50**/151 行、21、17）→ **全 0**；真实数据对跑：控制台 13 行逐字节相同、`_summary` + 181 条 `detail` 逐字段相同；合成边界对跑 135 行归一化后完全一致；超标函数 60 → **57**，文件 27 → **26**，超额量消掉 73 |
| 2026-10-25 | P2-a(36) | `scripts/rerun_stats_and_sample.py` 5 函数（**17**、15、12、11、7）+ `scripts/run_all_parallel.py` 4 函数（**23**、10、10、8）→ **全 0**；前者真实数据对跑控制台 11 行 + 两份 md（6158/3233 字符）归一化后完全一致，后者纯函数合成输入对跑 44 行逐字节一致（含"畸形参数两版抛同一个 ValueError"）；超标函数 57 → **48**，文件 26 → **24**，超额量消掉 68 |
| 2026-10-25 | P2-a(37) | `scripts/desensitize_comparison_data.py` 3 函数（**24**/119 行、7、6）+ `scripts/analyze_faults_v2.py` 3 函数（**16**、12、9）→ **全 0**；前者真实数据对跑：控制台 35 行逐字节相同 + **三份产物 sha256 完全相同**，另 8 条守卫/残差路径 43 行逐位一致；后者全假件对跑 372 行逐位一致（覆盖 LLM/API/embedding 的各种失败组合）；超标函数 48 → **42**，文件 24 → **22**，超额量消掉 44 |
| 2026-10-25 | P2-a(38) | `scripts/recover_cache_db.py` 3 函数（**15**、12、9）+ `scripts/parse_online_standards.py` 2 函数（**23**/74 行、6）→ **全 0**；前者真实 60MB 库对跑**全量指纹**（156 条 record 的 rowid/values 摘要、106 条 task 的文本摘要、malformed 计数）+ 15 种 parse_record 输入 + 7 个合成损坏库，44 行逐位一致；后者真实 59 篇 md 对跑控制台 29 行 + **11 个产出 JSON sha256 全同**（841 条规则）；超标函数 42 → **37**，文件 22 → **20**，超额量消掉 40 |
| 2026-10-25 | P2-a(39) | `scripts/fetch_project_map.py` 2 函数（**17**、10）+ `scripts/extract_product_line_map.py` 2 函数（**17**、10）→ **全 0**；前者全假件对跑 48 行逐位一致（10 种响应/异常序列 × 6 种 main 场景），后者造真 xlsx 对跑 56 行逐位一致（8 种 sheet 形态 × 12 种取值形态 × 8 种入口，产物 `_meta`+`map` 全量 JSON 比对）；超标函数 37 → **33**，文件 20 → **18**，超额量消掉 34 |
| 2026-10-25 | P2-a(40) | `scripts/run_single_verify.py` 1 函数（**18**/65 行）+ `scripts/run_delphi_review.py` 2 函数（**16**、8）→ **全 0**；前者全假件对跑 15 种 PipelineResult 组合共 173 行逐位一致（含"error 非空时只打表头、一个数据段都不打"这条 return 语义），后者全假件对跑 compute_violations 7 种分支 + run 10 种场景共 118 行逐位一致（含落盘 progress 的 delphi_review 结构逐字段比对）；超标函数 33 → **30**，文件 17 → **16**，超额量消掉 14 |
| 2026-10-25 | P2-a(41-42) | `scripts/rerun_violations.py` 3 函数（**15**、10、6）+ `scripts/restore_revoked_for_rerun.py` 1 函数（**15**）+ `scripts/generate_report.py` 3 函数（**13**、9、9）→ **全 0**；分别对跑：真实 181 progress + 伪造缓存命中 43 行、合成目录 13×5 形态 88 行、真实 181 progress **2780 行**（含 xlsx 逐单元格样式比对 + 空数据边界）；超标函数 30 → **23**，文件 16 → **13**，超额量消掉 42 |
| 2026-10-25 | P2-a(43) | `scripts/verify_delivery.py` 2 函数（**13**、10）+ `scripts/check_secret_tool_consistency.py` 1 函数（**15**）→ **全 0**；前者 122 行逐位一致（11 种 `--check` 分支含空扫描假绿 + 10 种 A1–A6 判定组合），后者 **711 行**逐位一致（`pin×installed×baseline` 全 64 组合 + exe 缺失 + quiet）；超标函数 23 → **20**，文件 13 → **11**，超额量消掉 23。**同时记账一处既有缺陷**：`verify_delivery.py` 真实运行本来就在红（`build_delivery_tree` 报 45 条"未知真实单号"，`CHANGELOG.md` 与 `data/standards/online-source/docs/106581.md` 里的单号不在 `TICKET_MAP`），与本批无关，已登记待办
| 2026-10-25 | P2-a(44) | `scripts/reanalyze_with_images.py` 3 函数（**13**、7、7）+ `scripts/fetch_standards_online.py` 3 函数（9、8、7）→ **全 0**；前者 219 行逐位一致（13 种 JSON 解析输入 + 14 种单篇场景 + 7 种 main 场景），后者 130 行逐位一致（9 种令牌输入 + 4 组树 + 6 种拉取场景）；超标函数 20 → **14**，文件 11 → **9**，超额量消掉 21
| 2026-10-25 | P2-a(45) | `scripts/resolve_cos_images.py` 2 函数（**11**、10）+ `scripts/run_sample_analysis.py` 2 函数（10、9）+ `scripts/generate_image_evidence.py` 2 函数（10、7）→ **全 0**；分别 128 / 28 / 65 行逐位一致（后者显式断言落盘字典**键顺序**，前者用假 httpx 覆盖 10 种下载场景，末者覆盖"有缓存且无占位符必须走缓存分支返回 True"）；超标函数 14 → **8**，文件 9 → **6**，超额量消掉 27
| 2026-10-25 | P2-a(46) | **🎉 收尾**：`run_sample_parallel.py`（`run_all` 10）、`rerun_deep_analysis.py`（9、6）、`rerun_improvements.py`（8）、`strict_check.py`（7）、`run_deep_analysis.py`（6、6）、`gen_sample_fixtures.py`（6）→ **全 0**；分别 40 / 151 / 38 / 314 / 渲染核对 / 118 行逐位一致；超标函数 8 → **0**，文件 6 → **0**，超额量消掉 18 ⇒ **全项目 CCN 技术债清零（331 → 0，417 → 0，消掉 100%）**


### 经验：`**dict` 展开会改变 JSON 落盘字段顺序

`run_sample_analysis._record` 原本 12 个字段按固定顺序写。我把 `labels`/`root_causes`/
`violations`/`improvements`/`standard_matches` 五个 `or []` 合成一个 `_record_lists`
并用 `**` 展开，结果 `code_change_analysis` 从第 10 位跑到了第 12 位——**JSON 文件的
键顺序变了**。字段集合完全一样，但落盘内容不一样。

改成两段展开（`_record_lists` 前 3 个 → 字面量 `code_change_analysis` → `_record_tail`
后 2 个）才保住原顺序，并把完整键序列写进 docstring。

⇒ **`**` 展开前先确认插入位置。**"字段集合一样"不等于"落盘内容一样"。
验证手段：对跑时不能只比 `json.loads(a) == json.loads(b)`（dict 比较忽略顺序），
要么比 `list(d.keys())`，要么比**原始文本**。

### 经验：连写 N 次 `x or 默认值` 就是 N 分 CCN

`run_sample_analysis._record` 里 7 个字段各写一次 `result.x or []` / `or {}`，
直接吃掉 7 分。抽成泛型辅助：

```python
_T = TypeVar("_T")

def _or_default(value: _T | None, default: _T) -> _T:
    return value or default
```

之后每个字段只剩一次调用（不占分）。

这是"抽出去就减分"的**正面**例子。对比批次 41 的 `_classify`：那里的两个相邻
`if x is None` 必须**合并成一个单点入口**才减分，单纯外移不减分。差别在于
**「判断」有没有跟着搬走**——`or` 是一个决策点，把它搬进辅助函数，调用点就不再分叉。

补充：用 `object` 当返回类型会让 mypy 把整条下游类型链污染成 `object`
（`task_data.get()` 全报 `attr-defined`）。必须用 `TypeVar`。

### 经验：`pool.map` 传额外参数用 `functools.partial`，不要用 `lambda`

`resolve_cos_images.download_images` 里 `_download` 原本是内嵌闭包（直接读外层
`timeout`）。抽成模块级 `_download_one(task, timeout)` 后，`pool.map` 需要绑定 `timeout`：

- `lambda t: _download_one(t, timeout)` → ruff `E731`（不要给 lambda 赋值），而且
  在函数内定义闭包本身也是一个决策点。
- `functools.partial(_download_one, timeout=timeout)` → 干净，且调用协议一致
  （同样只接收一个 `task` 参数）。

⇒ 抽闭包为模块级函数时，**捕获的自由变量就是那几个额外参数**，用 `partial` 绑定。

### 经验：替换脚本的先后顺序——先长后短

`gen_sample_fixtures.py` 里三段一模一样的"删 SQLite 边车"循环，其中一段的文本是另一段的
**子串**（前者多一个 `cache_db.name` 元素）。我先替换短的那段，结果把长的待匹配文本也改了，
第二次 `sub()` 直接 assert 失败。

⇒ 用生成脚本批量替换时，**先替换更长 / 更具体的文本**，短的放后面；给 anchor 加足够上下文
（比如带上紧邻的注释行），并始终 `assert s.count(old) == 1`。

### 经验：跨行 f-string 拼接要核对中间的空格

`run_deep_analysis.main` 的汇总行原本是一行 100+ 字符的 `print(f"...")`。拆成两行相邻
f-string 时，Python 会自动拼接字面量，所以**第一行结尾那个空格**（`", "` 里的空格）直接
决定渲染结果。

肉眼核对不可靠。做法：写个小脚本从 `git show HEAD:<file>` 取旧版源码、从工作区取新版，
各自把那段表达式 `eval` 出来比**渲染后的字符串**——一次确认相等。

### 经验：`sum(1 for r in xs if r == 0)` 占 2 分 CCN

生成器里的 `if` 是决策点。`strict_check._print_summary` 里两个这样的生成器 + 一个
`all(...)` 生成器，合起来 7 分。改成：

```python
passed = sum(not r for r in results)   # bool 求和，无 filter
failed = len(results) - passed
```

零决策点，也更直白。（`sum(bool for x in xs)` 里 `bool` 是表达式不是判断，不计分。）

### 经验：SQLite 产物不能比文件字节

`gen_sample_fixtures.generate` 产出 `cache.db`。同一个写入序列两次跑出来的 `cache.db`
字节数可能不同（页内空闲空间、journal 状态），所以等价性比对要下沉到语义层：

- `PRAGMA journal_mode`（本项目要求是 `delete`，不是 `wal`）
- `sqlite_master` 全量 schema（表 + 索引的定义 SQL）
- `SELECT task_id, data FROM cache ORDER BY task_id` 逐行
- **目录里不得有 `cache.db-wal` / `cache.db-shm` 边车**

本批还额外做了"同一目录连续跑两次，产物仍一致"的幂等性检查。

### 经验：`A1 diff == INTENTIONAL_DIFF` 是双向判据，重构会把它顶红

`verify_delivery.py` 的 A1 要求 `T'∩oracle` 中 blob 不等的文件集合**恰好等于**
`INTENTIONAL_DIFF`：

- 清单**外**有不等 → FAIL（说明有未登记的差异）
- 清单**内**已回等/消失 → FAIL（说明清单陈旧，该销账）

所以**任何改动了交付面文件的提交都会顶红 A1**。这不是缺陷，是设计意图。

本轮 CCN 技术债清理（331→0）改了 118 个交付面文件，于是 A1 一次报 118 条。处理办法按
`delivery_policy.py:449-452` 写明的惯例：

1. 先把该路径**连同理由**加进 `INTENTIONAL_DIFF`；
2. 理由要写清**裁定**（"T' 随包取主线新版"）与**兜底**（残扫 0 命中）；
3. 回写方案文档（本文件）。

`INTENTIONAL_DIFF` 30 → 148 条，与存量零重叠。

⇒ 顺序上要注意：**先修 `TICKET_MAP`（让构建器 exit 0），再跑 verify 看 A1 差集**——
因为构建器 fail-closed 时根本走不到 A1，你看不到真实差集。




### 经验：带时间戳的产物，对跑时每个场景必须用干净目录

`reanalyze_with_images.py` 覆盖前会把当前 progress 备份成
`reanalysis_backup/progress_{urid}_{%Y%m%d_%H%M%S}.json`。我的脚手架让
`reanalyze_one` 的多组场景和 `main` 的多组场景**共用同一个 output 目录**，
于是 `progress_8` 被重分析了两次，两次备份文件名精确到秒完全相同，**后写的覆盖了前写的**。

结果 OLD 和 NEW 的备份目录内容不一样，看起来像"行为变了"。实际与代码无关。

⇒ 两条纪律：
1. **每个场景一个干净目录**（`copytree` 到 `work/<场景名>`），不要共用。
2. 写这类脚手架时，先问"我的产物里有没有 `datetime.now()`"——有的话，目录隔离是必须的，
   不是可选的。

### 经验：`elapsed_sec` 之类墙钟字段必须归一化，且要注意 `repr()` 会转义引号

`main` 的批量汇总写到 `reanalysis_<ts>.json`，里面有 `"elapsed_sec": time.time() - start`。
它每次跑都不同，必须归一化掉。

第一版正则 `r'"elapsed_sec": [0-9.e-]+'` 没匹配上——因为对跑脚本用 `repr()` 把内容
打出来，里面的引号变成了 `\"`。改成 `r"elapsed_sec[^:]*: [0-9.e+-]+"` 才稳定。

⇒ **对跑输出经过 `repr()` / `json.dumps` 时，所有正则都要考虑引号转义。**

### 经验：不要照着 `x.get("data") or {}` 里的 `{}` 去推原始类型

`fetch_standards_online.main` 里 `tree = http_get(...).get("data") or {}`，
然后 `walk(tree, [], docs)` 直接 `for n in nodes`。我照着那个 `or {}` 造了
`{"children": [...]}` 的 dict，结果 `for n in tree` 遍历出的是**键名字符串**，
`n.get("type")` 当场 `AttributeError`。

真相：`.get("data")` 返回的是**节点数组（list）**，`or {}` 只是防御性空默认值
（空 dict 迭代也是空，与空 list 行为一致，所以原作者没写 `or []`）。

⇒ 造数据前先确认**原始结构**；`or {}` / `or []` 里的默认值常常只是"随便一个空值"，
不代表真实类型。


### 经验：基线跑不通时，等价性不能拿"运行成功"当锚点

`verify_delivery.py` 按文档用法真跑，直接 `exit 2`：

```
ERROR: 未知真实单号 11948713（CHANGELOG.md）——请补充 TICKET_MAP 或确认合成号
… 共 45 条错误
构建/自检失败（exit 2）
```

失败点在 `build_delivery_tree.py` 的自检，**改动前的 HEAD 版本跑出同样结果**。于是这个脚本
连"改前 vs 改后各跑一遍真实输入、比控制台输出"这条最常用的等价性手段都用不了——两边都只有
一条 exit 2 就退出了，覆盖率是零。

退路是把**判定逻辑与外部世界隔开**：`run_build` / `load_verify` /
`check_delivery_secrets` / `subprocess.run` 全部打桩，直接驱动 A1–A6 的每个分支。
这样拿到的 122 行证据，比"真实跑一次成功"要强得多——因为真实输入只覆盖了"构建成功且全绿"
这一条路径。

⇒ **先确认基线到底跑不跑得通，再决定证据怎么取。** 跑不通不是"不能做等价性验证"的
理由，而是"要往更下层打桩"的信号。同时把跑不通本身作为技术债单独记账，不要顺手在本批
里改掉——那会把"重构"和"修 bug"混在一个 diff 里。


### 经验：抽一个函数不一定够——要把抽完之后**剩下**的判断数一遍

`restore_revoked_for_rerun.main` 原本 CCN 15。我第一次抽出 `_classify(fp, ...)`，
以为交给它 4 个分支就完事了，结果 `_classify` 自己**还是 6 分**：

```
rec is None                    → 1
urid is None                   → 1
not review.get("reviewed_at")  → 1
review.get("revoked")          → 1
rec.get("conclusion_review") or {}  → 1   ← 这个 or 也算
函数基线                        → 1
                                = 6
```

要把"读记录 + 取 urId"这**两个相邻的 None 判断**合并成一个单点入口
`_read_urid() -> tuple[dict, int] | None`，才降到 5。

⇒ **拆分时不要只算"抽出去减几分"，要算"抽完之后这个函数还剩几分"。**
相邻的两个防御性判断（都是 `if x is None: 跳过`）合并成"一次读取、一个返回 None"
往往就是那关键的一分。

### 经验：多阶段脚本要分两层造数据——真实输入 + 伪造下游

`rerun_violations.py` 的 `main()` 有两条互相独立的风险：
①读文件/分类/跳过的逻辑（真实 output/ 就能测）；
②"重算 → 比对 → 落盘"的主路径（**必须 cache 命中才能走到**）。

真实 `cache.db` 的 `task_id` 与 progress 的 `urId` 对不上——181 个单子**全部**落在
"缓存缺失"分支，主路径一次都没执行。如果只跑真实数据就收工，
等于测试了 181 个"跳过"，主路径零覆盖。

做法是同一份 harness 里跑两轮：第一轮用真实 `output/` 测分类与跳过；
第二轮把 `load_task_from_cache` 换成"按 urId 造数据"的假件——它仍然是**两版共有的
模块级符号**，patch 对两版都生效——把主路径完整走通。

⇒ **对跑脚本先问一句："主路径真的被执行到了吗？"** 分支计数（而不是"跑完了没报错"）
才是覆盖率证据。

### 经验：`if err: log; return` 的位置，是最容易在抽函数时被挪走的东西

`run_single_verify.py::run_single`（CCN 18）原本是这么个形状：

```python
print(表头)
if result.error:
    logger.error(...)
    return           # ← 出错时**一个数据段都不打**
print(任务数据) ...
print(标签)  ...
```

我第一版把它抽成 `_print_result(result)`，里面"先打全部段、最后判断 error"，
看起来很自然——但输出会多出 7 个空段（因为各段都是"有才打"，全 None 时就是什么都不打，
可表头之后的换行/分隔语义还是会变）。

教训：**抽函数时"提前返回"必须落在与原实现完全相同的语句位置**。
线性脚本里 `return` / `continue` / `break` 往往夹在一串打印中间，
它们不是装饰，是这段代码的唯一区分性行为。抽之前先把它标出来，
抽之后对着原位置逐句核一遍。

这类分支在真实数据里几乎走不到（`result.error` 只在真出错时出现），
所以"跑一遍看看"永远发现不了它——只能靠列全分支的假件对跑。

### 经验：假件对跑时，先关掉 loguru

`run_delphi_review.compute_violations` 里真实例化了 `StandardsManager()`，
它会打一串「加载规范类别: xxx, 规则数: N」的 INFO 行，每行带毫秒时间戳。
第一次对跑直接出了 42 行伪差异，全部是时间戳。

凡是对跑脚本里出现 `logger.remove()` 就先加上——带时间戳的日志行永远对不上，
而且会把真正的差异淹没掉。

### 经验：原实现里"看起来一样的两个失败"，往往一个重试、一个不重试

`fetch_project_map.py::fetch_one` 重构成 `_post_detail` 时，我把两种失败都归成"返回 None，
外层重试"：

```python
except Exception:            # 原实现：重试
    return None
...
if not task:                 # 原实现：**立刻 return，不重试**
    return None
```

合并之后，「接口返回 200 但 `data.apiTask` 为空」这种**确定性失败**也会白白重试 3 次、
每次 sleep 1.5s。虽然最终返回值一样，但耗时和打点行为变了，而且掩盖了"这个单子就是没数据"
和"网络抖了"的区别。

正确的抽法是让内层函数返回**三态**：可用结果 / 「有响应但没数据」（外层立刻放弃）/
`None`（请求异常，外层重试）。

⇒ **抽函数时不要只问"返回什么值"，要问"调用方拿到这个值之后做什么"。**
返回值相同但触发路径不同，是这类重构最常见的悄悄改变行为的方式。

### 经验：给模块打桩别整个替换 `sys.modules`，尤其当它被 `src/` 里的人在 import 期引用

为了给 `fetch_project_map.main()` 打桩 httpx，第一版写的是

```python
sys.modules["httpx"] = SimpleNamespace(AsyncClient=FakeAsyncClient)
```

结果直接炸：`src/api/client.py` 里有 `httpx.Response` 这类**注解**，import 期就要取属性，
`SimpleNamespace` 上根本没有。改成「保留真 `httpx`，只临时替换 `httpx.AsyncClient`
这一个属性，跑完换回来」，既打到了桩又不破坏 import 期依赖。

### 经验：`int(x)` 收窄类型不能用 `int(str(x))` 顶替

把 `_urid_text` 的入参从 `Any` 收窄成 `object | None` 后，mypy 报
`No overload variant of "int" matches argument type "object"`。

顺手写 `int(str(cell))` 能让 mypy 闭嘴，但**语义变了**：`int(1002.0)` 是 `1002`，
而 `str(1002.0)` 是 `"1002.0"`、`int("1002.0")` 抛 `ValueError`。xlsx 里 urId 常常是
浮点单元格，这一改就会崩。

正确做法是 `isinstance(cell, int | float | str)` 收窄后再 `int(...)`。
⇒ **类型检查报错时，"让检查闭嘴的最短改法"经常就是改变行为的那一版。**

### 经验：抽函数时，"没有契约保护的输出字段"最容易在重构中被静默降级

拆 `parse_online_standards.py::parse_doc`（CCN 23）时，我把「标题 → 规则参数」抽成
`_rule_from_heading` 返回 4 元组 `(title, content, level_word, subcat)`。
原实现里还产出第 5 个值 `code_seq`——**原文规则号**（Java 的 `J000000`、C++ 的
`规则2-1`），写进 `rule["code_seq"]`，兜底是 `code_seq or rid`。

抽函数时一顺手，只带了 4 个"看起来有用"的，`code_seq` 变成传空串 ⇒ 所有编号型规则的
`code_seq` 从 `J000000` 退化成 `JAVA-0001`。

**这个字段不参与 id/code 契约、没有任何测试盯着它**——`pytest` 2885 条全绿、
覆盖率不掉、门禁全 PASS。唯一抓到它的是"11 个产出 JSON 的 sha256 必须全同"这条硬判据
（第一次跑就 11 个文件全 DIFF）。

⇒ **抽函数前先把原函数的每个输出点列一遍，并区分"契约字段"与"仅供人工追溯的字段"。
后者没有测试保护，只能靠产物级差分兜住。** 这也是为什么 `scripts/` 的重构坚持要跑
真实产物差分，而不能停在"lint 过了 + 测试绿了"。

### 经验：页级/字节级解析类脚本，等价性要比"全量指纹"而不是比控制台

`recover_cache_db.py` 的做法是手工解析 SQLite 的 btree 叶页、overflow 链、
record serial types。它的控制台只打 5 条样例 + 一个总数，**中间省略的部分全靠猜**。

对这类脚本我用的判据是"全量指纹"：

```python
digest([r[0] for r in extract_records(data)])        # rowid 全序列
digest([r[1] for r in extract_records(data)])        # values 全序列
digest({k: tasks[k] for k in sorted(tasks)})         # 106 条 task 的完整 JSON
```

配合"合成损坏库"覆盖真实数据走不到的分支（自指溢出链、越界 cell 指针、
指针落进 header 区、只有索引页、全零页）。真实库覆盖"量"，合成库覆盖"边界"，
两者都要。

### 经验：`index()` 切片重构，结束锚**不能用装饰性分隔线**

拆 `_build_brand_map`（44 行）时我用 `"\n\n# ----"` 当结束锚，本意是找函数尾，
结果它匹配到的是**旧函数体前面**那行 `# 1. Token extraction` 分隔线 ⇒ 新函数被插在
开头，旧函数整段原样留在后面，文件里出现两个同名 `_build_brand_map`。
Python 不报错（后定义覆盖前定义），`lizard` 也因此报了旧那份的 CCN——
看起来像"白干一场"，很容易误判成"抽函数不降 CCN"。

**规则：按 `index()` 切代码块时，结束锚必须是"下一个 def / 下一个 class / 文件尾"
这种在整段代码里唯一且语义明确的标记。** 装饰性的 `# ----` 分隔线在一个文件里往往
出现好几次，是最差的锚。

### 经验：对跑脚手架里的每个 monkeypatch，都要先验证"它对旧版也生效"

`desensitize_comparison_data.py` 的残差守卫对跑里，我写了
`d._sanitize_source_path = lambda s: None` 想让路径清洗失效、从而触发"本机路径残差"。
结果两版行为不一致（184 vs 205 字节）——**不是重构引入的差异**，而是旧版那段代码是
**内联在 `main()` 里的**，函数根本不存在，`patch` 静默无效。

判断方法很简单：**如果某段逻辑在旧版里是内联的、在新版里才被抽成函数，那就不能靠
patch 它来构造用例**——必须改成构造输入数据去命中那个分支。这里最终改成"源 JSON 里
直接放 `E:\work\a.xlsx` 明文"，两版都会命中。

同理还有一处：`analyze_faults_v2.py` 对跑时注入了 FakeLLM，但 `_init_all()` 里
`init_llm_provider()` 会把它**覆盖成真的** `OpenAILLMProvider`，于是脚本去打真实端点、
带 1-3 秒重试睡眠、打 42 行带时间戳的 loguru 日志。修法是连 `init_llm_provider` 一起
换成假件，并 `logger.remove()`。

**一句话：对跑脚本本身也是被测代码，它出错时的症状是"两版不一致"，而这个症状和
"重构引入了 bug"长得一模一样。** 先怀疑脚手架。


### 经验：`or` 就是决策点，`or []` 也算一分

`_to_record` 原本 CCN 10。抽出 `_has_code_change(task_data)` 之后仍是 9——因为那句话
只贡献 1 个决策点，剩下 6 个全在六行 `"labels": result.labels or []` 上。
**每个 `or` 都是一次分支。** 把兜底收敛成一处实现才真正降下来：

```python
def _or_default(value: Any, default: Any) -> Any:
    return value or default
```

调用点变成 `_or_default(result.labels, [])`、`_or_default(result.image_evidence, "")`，
整函数降到 5。同理 `data.get(k) or {}` 也该收敛，否则十个字段就是十分。

### 经验：`dict.get(k) or {}` 反过来还能救命——但要看它在哪

`_load_existing` 原本还把"读文件 + 过滤 + 合并"三件事缠在一个双循环里。拆的时候
**先把两种文件的警告文案参数化成模板**（`warn_tpl.format(f=f, e=e)`），再让同一个
`_read_json_file` 服务两条路径——因为这两句 warning 是用户可见输出的一部分，
不能为了"统一"改掉任何一句。

### 经验：会花钱/会打网络的脚本，对跑要退到函数级

`run_all_parallel.py` 端到端跑一次就是 194 次真实 LLM 调用。这种情况不能对跑整体，
但它的**纯函数**（`_load_existing`/`_to_record`/`_append_batch_index`/`_parse_mode`）
占全部超标函数 100%（`run_all` 本身 CCN 不高，因为它只是 `asyncio.gather`），
所以合成输入就够。`main` 的六种模式分支全部用 monkeypatch 假掉 `run_all`/`_save_batch`
来覆盖，不联网。

**顺带一条**：畸形输入 `python run_all_parallel.py 1 2 all` 两版都抛
`ValueError: invalid literal for int() with base 10: 'all'`。这在"真实 CLI"里不算问题
（不会有人这么敲），但**它是现状行为，重构不许改**。我把它写进对跑用例，就是为了防止
以后有人"顺手加个容错"——那是行为变更，应当先立 issue 再改。

### 经验：差分基线必须是"同输入下新旧互比"，不能是"上一次的产物"

`compare_ai_vs_manual_review.py` 的对跑一开始拿当前运行结果去比历史归档的
`output/ai_vs_manual_comparison.json`，报出 39 单 `n_improvements` 对不上。逐个排查
发现：**这 39 单的 `progress_*.json` 在历史对比之后被重跑过**，`improvements` 条数
本来就已经变了。这不是代码差异，是**数据漂移**。

差分的定义要收紧成一句话：**同一份输入，喂给旧代码和新代码，比两个输出。**
"和上次的结果比"只能用来验证"数据没变"，两者不能混用。所以正确顺序是：

```powershell
git stash push -- <被测文件>          # 退回旧版
python scripts/xxx.py <同一份输入>     # 旧版输出 → 存起来
git stash pop                          # 回到新版
python scripts/xxx.py <同一份输入>     # 新版输出
Compare-Object <旧> <新>
```

### 经验：重构 `main()` 这类"线性脚本"时，先按"数据流阶段"切，不要按行数切

`compare_ai_vs_manual_review.py` 的 `main`（CCN 50）看起来是一整坨，其实只有三段
清晰的数据流：

1. **输入 → 明细**：读人工表、读 AI 结果、两侧取并集 → `build_detail`
2. **明细 → 汇总**：各种 Counter / 比率 / 混淆矩阵 → `build_summary`
3. **汇总 → 控制台**：一屏 print → `_print_summary`

按这三段切完，每段还能继续按"统计的是哪一维"细分（`_stage_block` / `_dup_block` /
`_ai_distribution`），而不是按"前 30 行 / 后 30 行"切。**按数据流切出来的函数有名字、
能被单测、能单独读懂；按行数切出来的只会是一堆 `_step_1.._step_8`。**

### 经验：`or {}` / `or []` 每一个都是一分 CCN

`_ai_summary` 拆完还剩 7，`build_summary` 还剩 18，罪魁全是同一类写法：

```python
deep = data.get("deep_root_causes") or {}          # +1
review = data.get("conclusion_review") or {}       # +1
len(data.get("improvements", []) or [])            # +1
```

收敛手段是**把"取并兜底"本身变成辅助函数**，而不只是把表达式搬走：

```python
def _dict_of(data: dict, key: str) -> dict: return data.get(key) or {}
def _list_of(data: dict, key: str) -> list: return data.get(key) or []
def _count_of(data: dict, key: str) -> int: return len(_list_of(data, key))
```

这样调用点变成 `_dict_of(data, "deep_root_causes")`，`or` 只剩在被调方里**一处**，
不用在 10 个调用点各算一分。这是"抽函数不降 CCN"的反例——**抽的是那个 `or` 本身**，
就降了。

### 经验：`scripts/` 没有单元测试，等价性必须靠"真实产物差分"
`src/` 的重构能靠 `pytest` 兜底，`scripts/` 不能——它们零测试覆盖。所以本批换了个判据：
**让新旧两版各跑一遍真实业务，然后比产物的 sha256**。

`export_review_archive.py` 尤其适合这么比：它一次产出 636 个文件（Excel/HTML/JSON/
图片副本/manifest），每一类都能独立校验：

```powershell
python scripts/export_review_archive.py --output-dir .git/arch_old --no-zip   # 旧版
python scripts/export_review_archive.py --output-dir .git/arch_new --no-zip   # 新版
Compare-Object (Get-Content .git/arch_old/manifest.tsv) (Get-Content .git/arch_new/manifest.tsv)
```

`manifest.tsv` 本身就是 `相对路径 + 字节数 + sha256`，**差分几乎零成本**。635/636 相同，
剩下的 `index.html` 是因为页脚有 `datetime.now()` —— 归一化时间戳后逐字节相同。

xlsx 不能比 sha256（zip 容器里带创建时间，每次都不同），要**打开来比单元格**：17770 个
单元格逐个比 `value` / `font.bold` / `fill.fgColor.rgb` / `alignment.wrap_text`，外加列宽、
冻结窗格、自动筛选。这才是"Excel 没变"的定义，sha256 相等只是"文件没变"。

### 经验：拆分前先确认"这个函数是不是一串顺序拼接"

`export_excel`（CCN 42）和 `render_md`（CCN 51）都是被误认为"分支多得没法拆"的典型。
实际读一遍会发现：它们的分支几乎全是**并列的 `if <某字段存在>: 追加一段`**，
彼此不嵌套、不共享状态。这种形状的拆分是**纯搬运**，风险极低：

- 每个 `if` 块整块剪进 `_sheet_xxx` / `_sec_xxx`；
- 顶层只留"按顺序调用"那一列；
- 表头、列宽这类长字面量提成模块常量（否则每个函数还是一大坨）。

判断依据是**有没有跨块共享的中间变量**。`render_md` 里 `cum`（累计占比）只在帕累托
一节内用，`render_report` 里 `sec`（小节列表）是各块 append 的同一列表——后者就保留
在顶层传下去，不要为了"纯函数"把它也塞进每个 `_rep_*`。

### 经验：`add = lines.append` 这种局部别名，拆函数时要跟着改签名

`render_md` 里 `add = lines.append` 是个局部变量，拆成 `_sec_*(add, stats, n)` 后
`add` 变成参数，mypy 立刻报 `no-untyped-def`。正确做法是每个参数都注解，别偷懒：

```python
_Add = Callable[[str], None]
def _sec_summary(add: _Add, stats: dict[str, Any], n: int) -> None: ...
```

⚠️ 别用正则批量替换 `(add,` → `(add: _Add,`——**调用点也会被改到**，变成
`_sec_themes(add: _Add, stats, ...)` 直接语法错误。`def` 行和调用点的前缀不同
（`def ` vs 缩进），正则必须锚定。

### 经验：对跑脚本只能引用两版都有的符号

抽出来的新函数（`_bad_format` / `_pipeline_config` / `_error_from_pipeline`）在旧版里
**根本不存在**，对跑脚本里直接 `rr._bad_format("pdf")` 会 `AttributeError`。

正确做法是只通过**两版都有的公共入口**去触发：这里改成 `get_report` 的 HTTP 调用，
把 `PipelineConfig` 塞进 FakePipeline 后**逐字段记录并打印**——这样新抽出来的配置
构造逻辑仍然被完整比对，但脚本本身不引用任何新符号。

**判据**：写对跑脚本时，先 grep 一遍打算调用的每个符号在 `git show HEAD:<file>` 里
是否存在。新函数只能通过"它的调用者的可观察输出"来验证。

### 经验：移动函数时必须连装饰器一起搬

把 `get_report` 搬到文件后半部分、却把 `@router.get("/reports/{task_id}", ...)`
留在原处，ruff 立刻报：

```
invalid-syntax: Expected class, function definition or async function definition after decorator
```

装饰器是**函数的一部分**，不是"这段代码的位置"。同理，`@staticmethod` / `@property`
跟着函数走，而 `@app.middleware("http")` 这类**注册型**装饰器跟函数一起搬会改变
注册顺序——搬之前要看清楚装饰器是"修饰函数"还是"向某处注册函数"。

### 经验：嵌套闭包上不能加 `@staticmethod`

`setup_middleware` 里抽出来的 `_error_response` / `_auth_rejection` /
`_request_identifier` 是**闭包**（要捕获 `token_validator` / `rate_limiter` /
`allow_unauthenticated`），我顺手加了 `@staticmethod`，mypy 报：

```
error: "staticmethod" used with a non-method  [misc]
```

`staticmethod` 只对**类体里的定义**有意义。在函数体内嵌套的 `def` 上加它，
既不起作用也通不过类型检查。判断依据：这个 `def` 的缩进是不是在 `class` 里。

### 经验：抽出函数后覆盖率会掉，"补测试"是重构的一部分

本轮拆出约 30 个新函数，覆盖率从 **92.58% 掉到 92.57%**（刚好在阈值边缘）。
掉的是那些"原内联在长函数里、从来没被单独走到的兜底分支"：越界回落、`None` 输入、
"既无 A 也无 B"、默认构造器。它们在旧版里同样没被覆盖，但旧版一个函数算一行，
现在拆成多个函数，未覆盖行数占比变了。

**做法**：新增 `tests/analyzer/test_refactor_fallbacks.py`，按"新函数 × 兜底分支"
逐个补用例（21 个），覆盖率回升到 **92.67%**。

**判据**：重构一个文件后必须重跑 `--cov` 并和基线比。覆盖率下降不代表重构有错，
但**必须补到不低于基线**——否则"降复杂度"会被覆盖率下降抵消掉，还留下没验证的新分支。

### 经验：抽 `except` 块时，`try` 的**边界**和它的**内容**一样要逐字核对

`analyze_root_cause_deep` 里旧代码是：

```python
try:
    existing_api_data = await api_client.get_fault_analysis(task_no)
    existing_analysis = self._convert_api_to_existing_analysis(existing_api_data)
except Exception:
    # 降级成空结论
```

拆函数时我顺手写成"先 `await` 拿数据、出了 `try` 再转换"——看起来更整齐（转换不是
I/O，不该在 try 里）。但注释写得很清楚：**"接口返回结构不可控"**。旧版的意思是
"接口连不上**或返回形状不对**，都降级成空结论继续分析"；新版遇到后者会直接炸掉整单。

**判据**：抽 `except` 块时，把 `try` 里的**每一条语句**单独看一遍，问"它抛异常时
旧行为是什么、新行为是什么"。只搬 `await` 而不搬转换、只搬 I/O 而不搬解析，
是最容易发生的一种"看起来更干净"的静默行为变更。

同类前科（本仓已累计 3 次）：把 `if x: return a` 改成 `return a if x else b` 时
顺手交换了求值顺序；把两个 `except` 合并时改变了 catch 范围；把"先构造再 load"
写成"构造失败就 return None"（见 P2-a(29)）。

### 经验：表驱动只在"分支形状完全同构"时才划算

`_strip_comments_and_mask_literals` 拆到 `_advance_one` 后 CCN 仍 8。我试过
`(probe, handler)` 元组表 + `None` 哨兵，结果比直写三函数更绕：开引号那一支要
**返回新的 quote 状态**，注释那两支只返回新下标，形状不同构，只能靠 `None` 哨兵
区分，代码反而更长。

退回后拆成 `_is_line_comment` / `_is_block_comment` / `_peek` 三个判定谓词 +
直写的 `if` 链，CCN 落到 5，可读性也更好。

**判据**：写表驱动前先看各分支的**输入签名与返回签名是否一致**。不一致就不要硬套表
——条件判定提成谓词函数同样能降 CCN，而且不损失可读性。

## 经验：`None` 有两种含义时，返回 `None` 就是行为变更

`review_check.check` 里的 `manager` 变量有两种"空"：**没构造出来**（`ConfigManager(...)`
本身抛异常）与**构造出来了但 `load()` 没通过**。旧代码在 `try` 内先构造再 load，
`except` 里不改 `manager`，所以第二种情况下它**仍然非空**，下游三项探测照常跑。

重构时我写了 `_load_manager` 在 `except` 分支 `return None, ...`，把这两种情况合并成一个
`None` —— 于是校验失败时 token/llm/embedding 三项全部被跳过。用户必须"先修完 config
才能发现网关也连不上"，多跑好几轮。

**判据**：抽函数时，凡是把"局部变量 + 控制流"改写成"返回值"，都要问一遍**这个返回值
有几种空态**。有两种就必须显式区分（返回已构造对象、或用独立标志位），不能糊成
`None`。对跑输出把差异摊成了 `-out[1] ok token 凭据有效` 这样一行，读代码是看不出来的。

### 经验：先数"同一段代码写了几遍"，再决定拆还是合并

`rules/engine.py` 的 `_load_rules_from_yaml` 与 `_load_rules_from_json` 各有 14 行
**逐字相同**的 `Rule(id=..., name=..., ...)` 字段构造。这不只是重复代码：

- 以前加字段必须**记得同步改两处**。`context_in_window` 就是后加的字段，
  只要漏掉 JSON 侧，同一条自定义规则换个扩展名行为就不同——这类缺陷只在
  "有人真的用 JSON 规则文件"时才暴露。
- 抽成 `_RULE_FIELD_DEFAULTS: tuple[tuple[str, Any], ...]` 映射表 +
  `_rule_fields(rule_data)` 之后，加字段是**改一处表**。

同批 `_recover_jobs`（上一轮）也是同一模式：分页循环写三遍 → 抽一次。

**判据**：拆函数前先数形状出现次数。出现 ≥2 次时，**合并**同时降 CCN 和降维护成本；
只拆不合并，CCN 降了但"改一处漏一处"的风险一点没减。

### 经验：对跑脚本引用 API 前，先 `Select-String "def "` 看真实签名

`rules/engine.py` 里我以为有 `load_builtin_rules()`，实际只有私有的 `_load_builtin_rules()`；
`__init__` 已经自动装载内置规则和自定义路径；`load_custom_rules` 收的是**单个 `Path`**
而不是路径列表；`Rule` 的 `description` 是**必填**（无默认值）。对跑脚本因此连错四处，
每处都是 `AttributeError` / `TypeError` 打回来。

**别按记忆写调用**：动手前用 `Select-String -Pattern "    def "` 或读一遍构造签名，
比"写完跑、报错再改"少三轮往返。这不是逻辑问题，纯是省时间。

## 经验：断言"某字符串出现过"时，先确认它真的被打印了

`lifespan` 的 fail-closed 分支抛 `RuntimeError("拒绝启动：...")`。对跑里写了
`log("  EXC", type(e).__name__)` 和 `log("  message-has-refuse", "拒绝启动" in msg)`，
然后断言输出含 `拒绝启动` —— **这条永远失败**，因为那句话只出现在 `msg` 变量里，
而我只打印了布尔值 `True`。补 `log("  message", msg)` 才通过。

与之前"`EXC EmbeddingError` 断言写错"是同一类错误的另一种形态。
**自检逻辑本身也要被验证**：断言失败时第一步是看输出，不是改被测代码。

同类坑：`log()` 把长行截断到 700 字符，导致长异常消息尾部的关键词查不到。
子串断言要确认关键词**在被截断的部分之前**。

### 经验：重复三遍以上的循环，合并它比拆分支更值

`_recover_jobs` 原本 CCN 19，但它的"高复杂度"里有一半不是真复杂度，而是**同一个
分页循环写了三遍**（running 一遍、pending 一遍、每个终态状态又一遍）。抽成
`_paginate_job_ids(store, status)` 后：

- CCN 19 → 0，`_recover_jobs` 62 行 → 12 行
- "先分页收齐再执行"这条 delphi R1-C 约束从 **三处** 收成 **一处**（以前改这条规则
  要同时改三个地方，漏一个就漏页）

**判据**：拆函数前先数"这段代码的相同形状出现了几次"。出现 ≥2 次时，先合并再有
必要才拆——合并同时降 CCN 和降维护成本；单纯拆只降前者。

### 经验：`inspect.isawaitable` 可以统一同步/异步清理函数

`lifespan` 的关闭段有 4 段形状完全一样的 `try/except`，只有日志标签不同，其中
`runner.shutdown` / `notifier.aclose` 是 async，`store.close` / `lease.release` 是同步。
写成

```python
async def _shutdown_once(label, fn):
    try:
        result = fn()
        if inspect.isawaitable(result):
            await result
    except Exception as error:
        logger.bind(exception_type=type(error).__name__).error(f"{label} failed")
```

后 4 段合并成一次表驱动调用，且"逐项隔离失败"这条约束只在一处实现。

### 经验：对跑要比"对外契约"，不是比"内部调用序列"

`api/routes/reviews.py` 这批的对跑判据选了 **HTTP 状态码 + 响应体
`detail.error` / `detail.message` / `detail.detail`**，而不是"`HTTPException` 在
第几行被抛出"或"调了哪些内部函数"。理由：这些端点的对外契约就是响应体，内部怎么拆
（一个大函数 vs 十个 helper）不影响使用者。比内部序列会让每个 helper 的增删都变成
"差异"，把真正的契约变化淹没掉。

**判据怎么选**：
- 渲染类（Streamlit / Jinja）→ 比**渲染出的调用序列/文本**
- HTTP 端点 → 比**状态码 + 响应体逐字段**
- CLI → 比**退出码 + 控制台文本 + 落盘产物**
- 库函数 → 比**返回值 + 抛出的异常类型/上下文 + 副作用（缓存、计数器）**

### 经验：随机 id 要"替换成定值"，不是"删掉"

对跑里 `job_id` 是 `uuid4().hex`，直接影响 `Compare-Object` 每次都报差异。
第一版 `body.pop("job_id")` 删掉它——这等于**放弃了"这个字段存不存在"的校验**，
而字段存在性恰恰是响应契约的一部分（前端读不到 `job_id` 就完全没法用了）。
正确做法是替换成定值 `body["job_id"] = "<uuid>"`，保留字段、抹掉随机性。

### 经验：写 `asyncio.to_thread` 的替身，替身自己也得是 `async def`

对跑里为了注入解析异常，把 `rv.asyncio.to_thread` 换成
`def to_thread_stub(fn, *a): return fn(*a)`。结果是 `await` 拿到的是
`boom()` 返回的 **coroutine 对象本身**（没 await 它），下游 `parsed.task_ids` 报
`AttributeError`。替身必须 `async def` 且内部 `await fn(...)`。

同类坑：任何"包装一个 async 函数"的桩，签名和 await 语义都要与真身一致。

### 经验：`TestClient` 必须在 `TemporaryDirectory` 内部关闭

`with tempfile.TemporaryDirectory() as tmp: client = make_client(tmp)` 这种写法在
Windows 上报 `PermissionError: [WinError 32] 另一个程序正在使用此文件: 'jobs.db'`
——因为 `TemporaryDirectory.__exit__` 先跑，SQLite 句柄还开着。要写成

```python
with tempfile.TemporaryDirectory() as tmp:
    with make_client(tmp) as client:
        ...
```

### 经验：`isinstance(x, int)` 通过后仍要真的 `int()` 一次

抽 `_as_int_id` 时写成 `if isinstance(value, int): return value`。`bool` 是 `int` 的子类，
`isinstance(True, int)` 为真 ⇒ 旧版走的是 `int(internal_id)`，`True` 会变成 `1`；
新版原样返回 `True`。对跑立刻打出 `test_cases(True)` vs `test_cases(1)`。

这类"类型守卫通过后仍需转换"的坑，靠读代码几乎看不出来——`bool`/`IntEnum`/`numpy.int64`
都有相同性质。**判据**：把 `isinstance` 分支抽成函数时，逐字抄原分支里做的**全部操作**，
包括看起来多余的 `int()` / `str()`。

### 经验：表驱动改写必须保住**顺序**，因为顺序常常是外显的

`_extract_production_segments` 第一版把"现象"和"解决方案"并成
`(type, value, prefix)` 三元组循环，结果 `resolution` 排到了 `logs` / `stack_traces`
**前面**。片段顺序会进 `combined_text`、进而进向量、进而影响聚类结果 —— 这是可观测
行为，不是内部细节。

凡是要表驱动的地方，先问一句"**这个集合是有序语义还是集合语义**"：
- 集合语义（如"是否至少有一个"）→ 随便重排
- 有序语义（如"拼进字符串"）→ 顺序必须写死，表驱动只能用于**同位置**的字段

这次最终做法：标量段各调一次 `_append_labelled`（顺序由调用行决定），列表段调
`_append_indexed`，顺序一目了然，并在 docstring 里写明"这里不许表驱动"。

### 经验：对跑桩的"默认值"会把要测的分支吃掉

`run_case(client=None)` 里写了 `c = client if client is not None else FakeClient(...)`，
于是"测 `api_client is None`"这条分支永远测不到 —— 参数被悄悄换成了桩。自检第一版
没抓到，因为输出行数够多。

**判据**：对跑脚本里任何"可选参数 + 默认构造"的写法，都要用哨兵值
（`client="__default__"`）区分"没传"与"显式传 None"，并在自检里断言
该分支的**可观测副作用**（这里是 `calls == []`、`source == ""`）。

### 经验：两个 `except` 块长得一样，不代表它们做的打点一样

`embed_text` 与 `_embed_batch_internal` 的 `except` 块看起来同构，但前者在失败时调
`self._rate_limiter.record_failure()`，后者**不调**。把它们合并成一个公共的
"造异常 + 打点"函数，会给批量路径凭空多记一次限流失败 —— 而这是可观测的行为
（限流器的自适应窗口会被错误地收窄）。

最后只共享了"造 `EmbeddingError`"那一步（纯函数、无副作用），打点顺序仍留在各自的
`except` 里。对跑为此专门加 `batch/remote-err` 用例，比 `limiter` 的
`acquire/success/failure` 三个计数，确认批量失败后仍是 `(0, 0, 0)`。

**判据**：抽公共 `except` 时，先列出每个块的**副作用清单**（计数器、日志、缓存、
状态迁移），只有副作用完全一致才能合并；"造异常"通常可以单独抽，因为它是纯的。

### 经验：自检断言本身也会骗人

对跑脚本里写了 `assert any("EXC EmbeddingError" in ln for ln in OUT)`，当场失败。
第一反应是"代码没走到类型化失败分支"，于是去翻实现 —— 实际是断言写错了：
`log()` 把每个参数**单独 repr** 后空格相连，输出形如
`'EXC' 'EmbeddingError' '向量化失败: RuntimeError'`，串里根本没有连续子串
`EXC EmbeddingError`。

正确顺序是：自检失败时**先打印 OUT 再看**，不要先改被测代码。这次差一点就去
"修"一个根本没坏的分支。

### 经验：抽函数时把"防御性检查"一起挪位 = 行为变更（第 2 次）

`streamlit_app.py` 里把 `int(rows[0])` 的转换挪进新抽的 `_event_first_row_index`，
并顺手在里面 `try/except (TypeError, ValueError)` 兜底。对跑当场抓到差异：

- 旧版：`selection={"rows": ["x"]}` → `filtered.iloc["x"]` 抛
  `TypeError: Cannot index by location index with a non-integer key`，**未捕获、直接冒泡**。
- 新版（当时）：返回 `None`，页面继续渲染。

看起来"更稳健"，但那是对外可观测的行为改变，不属于重构范围。已退回原语义：
`_event_first_row_index` 原样返回 `rows[0]`，让调用方的 try 决定兜底。
**规则**：抽函数只搬"代码在哪"，不搬"错误在哪一层被吃掉"；错误处理的层次是接口契约的一部分。

### 经验：`lizard` 不会告诉你"拆失败了"——拆完必须重量一遍

`_render_report_section` 原本 CCN 是 5（未超标），我为了下沉 `try` 块动了它，
拆完 CCN 反而**升到 9**：把"取配置 / 取内容 / 预览 / 下载"四段直线代码挪进辅助函数后，
主函数只剩四次"辅助函数返回 None 就 return"的判断，**判定次数没减少只是搬了个位置**，
而辅助函数自己又各带 1~2 个判断。

结论：**"抽函数"本身不降 CCN**。降 CCN 的唯一方式是**真正消掉一个决策**——
合并重复形状、用数据表替代 if/elif 链、把"可预期的失败"变成返回值语义。
每拆一个函数都要重新跑 `ccn_debt_report.py --file`，别一次改完再看总数。

### 经验：用 `edit` 做块替换后，**立刻**跑 `ruff check` + `mypy`，不要攒着

`code_change_analyzer.py` 这一批我连着出两次同类事故：

1. 把 `_llm_analyze_changes` 的方法体整段替换成 `_prepare_llm_prompt` + 新的
   `_llm_analyze_changes`，但 `old_string` 只匹配到了函数体——于是旧的 `def` 行与
   三行 docstring 留在原地，**下面直接跟了一个新的 `def`**，`_llm_analyze_changes`
   变成空函数体加一个嵌套定义。
2. 反过来修的时候 `old_string` 从 `def _llm_analyze_changes` 起、`new_string` 也
   以它起，结果又把 `_prepare_llm_prompt` 覆盖没了。

两次都是**紧接着跑 `ruff check` 才发现的**：若按"先把几个函数都改完再统一验证"的
节奏，这两处会一起混进最后那次全量测试，而全量测试未必踩中 —— (1) 的症状是
`_llm_analyze_changes` 返回里面的函数对象，只有专门测它的用例才会红。

判据：**块替换是这一整轮里最容易留伤口的操作，所以验证粒度必须跟它对齐** ——
每替换一块就跑一次 lint + type check（各 2 秒），不要等到批次末尾。

### 经验：等价性对跑脚本自己也要有"不许空输出"自检

`image_evidence.py` 这轮第一版脚本给出 **31 条"一致"结果，几乎全是假的**：

我把占位符夹具写成 `https://x/cos-devspace/task/T1/UUIDAAA/a.png`，而
`_PLACEHOLDER_RE` 只认 `${tenantCosEndpoint}` 与 `https://dev.iwhalecloud.com` 两种前缀。
于是 `extract_image_refs` 全程返回 `[]`，`download_images` 一进去就 `return []`，
视觉读图一次都没调用 —— **下载/读图/缓存整条链路根本没被执行**，而那些
"两边都返回空列表"当然是"一致"的。

唯一的线索是 `### TOTAL_LINES` 只有 31，而用例清单写着 60 多条。

判据：**对跑脚本要在加载被测模块之后、跑用例之前，先打印并断言夹具真的生效**
（这里用 `assert extract_image_refs(PH)` 加一行 `httpx.AsyncClient is FakeClient`）。
这类断言不验证业务，只验证"我测的东西真的是我要测的那个"。

### 经验：重构时"收口两条分支"最容易改掉隐含判据

`download_images` 旧代码两条分支都 `paths.append(dest)`，看着可以合成一条：

```python
if not (dest.exists() and dest.stat().st_size > 0):
    await self._download_one(...)
if dest.exists():          # ← 错
    paths.append(dest)
```

差别在**零字节文件**：旧实现只把"存在**且非空**"算作可用，把空文件当作下载失败。
改成 `exists()` 后，一次写到一半被中断的下载会被当成成功，交给视觉模型读一个空文件。

判据：**"两个分支能合并"只是表象，先逐字对比两边的判断条件**，再决定合并成什么。
现在两边共用 `_usable(path) = path.exists() and path.stat().st_size > 0`，判据只有一份。

### 经验：降 CCN 的真正收益点是"消掉重复形状"，不是"切小函数"

`client.py` 里 `response.get("data") if isinstance(response, dict) else None` 出现 **5 次**。
把它统一到 `_envelope_data` / `_data_list` 之后，`get_change_files`、`get_task_sql`、
`get_main_trunk_tasks`、`get_commits` 四个函数的 CCN **同时**下降——因为重复形状本身
就是分支。**先数重复形状，再想怎么切**，比对着 CCN 数字硬拆有效得多。

### 经验：状态码分派适合表驱动，但只限"纯抛无副作用"的那几支

`_raise_for_status` 里 401/404 是**纯读 + 抛异常、无任何记账**，合进
`_NO_RETRY_ERRORS` 表是安全的；而 200（记成功）/ 429（记失败）/ >=500（不记账）
各自副作用不同，**必须留在 if 链里**。判据：**副作用是否完全相同**。

### 经验：等价比对要单列"降级路径矩阵"

`get_full_task` 拆成三段后，真正的风险不是字段值，而是**哪条例外该被吞、哪条该上抛**。
主脚本 265 条覆盖不到这一点，所以另写了 12 条的降级矩阵
（NotFound/连接/服务端/认证/限流/裸 APIError/"未关联代码分支"/生产信息 404/复盘异常）。
两条脚本结论都是 IDENTICAL。**改 try/except 结构时，这条单列比对是必需的。**

### 经验：抽共同的 try/except 块，必须保住**同步 vs 异步的调用形状**

`pipeline.close()` 关 4 个资源，旧写法是逐段展开的：

```python
await api.close(); await emb.close()
for provider in providers: await provider.close()
cache.close()            # ← 这个没有 await：CacheManager.close 是同步方法
```

我把四段收成 `_close_all` + `_close_quietly(closer)` 之后，`_close_quietly` 里
无条件写了 `await closer()`，于是 `test_pipeline_run_single_still_works` 当场报
`TypeError: object NoneType can't be used in 'await' expression`。

修法是 `outcome = closer(); if isawaitable(outcome): await outcome`。教训：
**抽象 try/except 块时，"被调的 four 个东西是不是同一种可等待形态"要显式确认**，
不能只看到三处都写了 `await` 就假定第四处也该是。

### 🔴 经验：结构锁测试会"落在空处"，比"变窄"更危险

`tests/analyzer/test_pure_deletion_llm_gate.py` 的 `TestGateSplitIsStructural`
原先用 `inspect.getsource(AnalysisPipeline._analyze_code_changes)` 扫两处门槛字符串
（`has_raw_diff` / `if all_diff_content:`）。我把两处门槛各自抽成
`_llm_diff_analysis` / `_merge_violations` 之后，被扫的函数体里再也没有这两个字符串了。

**这类失败看着像"测试太严"，其实是测试的扫描面比它的意图窄。** 真正的危险在于：
如果某个字符串恰好在别处仍能匹配上，锁就会**悄悄失效但仍然显示绿色**——
这正是本仓反复踩的"门禁全绿但缺陷还在"的同族问题。

处理方式：改为扫描**方法族**（`_GATE_METHODS` 显式清单，并注释"重组门槛时必须同步"），
判据本身一条不放宽。同理，`test_broad_except_hygiene.py` 的
`_EXPECTED_BLIND_EXCEPTS` 基线从 31 降到 28 时，必须在注释里写清
"这是真实的减少（哪两处被合并了）"，否则下一个人看到基线下降只会以为有人放水。

### 经验：测试里读一个"从来不存在的字段"，等于没有守卫

`assert_score_absent_when_mostly_skipped` 原本写 `overall.get("effective_gates", 0)`，
可 `effective_gates` 在 xp-gate 的 pre-push 报告里**从来没出现过**，所以它恒为 0
⇒ 这个守卫一直在要求"score 必须是 null"。只是旧报告的 `score` 恰好为空，
才没暴露出来。现已改用报告里真实存在的 `gates_total - gates_skipped`
（详见 xp-gate issue #577）。

### 🔴 经验：把两处"不同语义的提前返回"合成一处，会丢信息

`job_runner._summarize_names` 的旧实现有两条独立的通过路径：

```python
if isinstance(item, str):
    names.append(item)          # 路径①：字符串原样收，**空串也收**
    continue
if not isinstance(item, dict):
    continue                    # 路径②：非 dict 非 str 丢弃
name = item.get("label") or ... or ""
if name:
    names.append(str(name))     # 路径③：dict 要取到非空值才收
```

我第一版把它统一成 `_name_of(item) -> str` 再 `if name` 过滤，
于是路径①的 `""` 被路径③的判据吃掉了：`["", {"label": "L"}]` 从 `['', 'L']`
变成 `['L']`。

**测试全绿**（436 个 api 测试没有一个断言空串条目），是等价比对的第 15 条用例抓到的。
修法：返回类型改 `str | None`，`None` 才代表"不产出名称"，
字符串条目原样返回（含空串）。

判据可以记成一句话：**两个提前返回合成一个时，先问"它们丢弃的集合一样吗"**。
路径①丢弃 ∅、路径③丢弃 falsy，合并就必然改语义。

### 🔴 经验：覆盖率高 ≠ 行为被钉住

上面那个空串差异，在 91.88% 覆盖率、436 个 api 测试全绿的情况下**完全测不出来**。
覆盖率只回答"这行有没有被执行过"，不回答"它的输出有没有被断言过"。

所以每批仍然必须写等价比对脚本，且**输入矩阵要故意包含边界值**
（空串、`0`、`False`、`None`、非预期类型）。本轮 58 条用例里，
真正有价值的就那 1 条 —— 但它值回全部成本。

### 🔴 经验：发现上游缺陷时，"故意让测试红"会阻塞所有提交，正确做法是 xfail(strict=True)

覆盖率门禁带 `--exitfirst`，**任何一个失败都会让所有提交被拦**。所以"让锁保持判红
以提醒上游"这条路走不通 —— 它会把整条交付流水线堵死。

正确姿势是 `@pytest.mark.xfail(strict=True, reason=...)`：

- 日常：记为 `xfailed`，提交照常通过；
- 上游修好后：变 **XPASS 并判红**，逼着回来移除标记 —— 不存在"悄悄变成永久豁免"。

而且这个 strict 语义**必须反证**（塞一份伪造的"已修好"数据，确认测试真的变红），
否则 `strict` 写错或被测代码根本没走到断言时，标记就成了永久豁免。
本轮实测：塞一份 `score=null` 的伪造报告后确实 XPASS 判红，反证通过。

### 经验：等价比对"直接调内部函数"会绕过真正被改的那个决策

`file_parsers.py` 这批改的核心是**三层模板探测谁先命中**（B → A → column_mapping）。
如果对跑脚本直接调 `_parse_template_a/_parse_template_b`，就完全跳过了
`parse_review_file` 里的优先级选择 —— 而"优先级"恰恰是唯一可能被我改坏的东西。

所以这批 39 条用例**全部用真实 .xlsx 文件驱动**（`openpyxl` 现建现删），
只走公开入口 `parse_review_file`。

判据：**对跑脚本的入口层级，必须与"被改动的决策"处于同一层或更高**。
改了私有函数的分支，从公开入口对跑；改了公开入口的顺序，更要从公开入口对跑。
只有"改了叶子函数且公开入口到它只有一条路径"时，才允许直接调那个叶子。

### 经验：报错消息里带随机临时文件名，会让对比出假差异

同一批对跑里 `bad-zip` 一条报了差异：`tmp7i9rbi2x.xlsx` vs `tmp_rov1uac.xlsx`。
不是行为差异，是 `tempfile.mkstemp` 的随机名进了异常消息。
改成固定文件名（`fixed_bad_zip.xlsx`）后完全一致。

写对跑脚本时的通用规则：**任何进输出的字符串都不能含随机的路径/时间/pid**，
否则你要花时间去排除一个自己造出来的假阳性 —— 而假阳性多了，
真阳性（上一批那个空串差异）就容易被一起忽略。

### 🔴 经验：整块替换代码后恢复，必须回原版逐行 diff

改 `generator.generate` 时我用"整块替换"把相邻的 `_generate_content` 一并吞掉了。
`mypy` 当场报 `has no attribute "_generate_content"`，我按记忆补回来 —— **漏了 PDF 分支**：

```python
elif format == ReportFormat.PDF:
    raise self._pdf_not_implemented()
```

`git show HEAD:src/report/generator.py` 逐行对照才发现。
这个漏失**没有任何测试会红**（PDF 的正常路径本来就没测试，只会"静默落到 else"）。

规则：删/换掉的整块代码，恢复时用 `git show HEAD:<file>` 对原文，不要凭记忆重写。
同理，`git diff` 的 `-` 行每次都要扫一遍，看有没有非预期消失的逻辑。

### 🔴 经验：同一个"None 处理不对称"的坑，已经踩了两次

| 批次 | 位置 | 不对称的两条路径 |
|---|---|---|
| P2-a(16) | `job_runner._summarize_names` | `str` 来源收空串 / `dict` 来源要求非空 |
| P2-a(18) | `generator.normalize_degradations` | `dict` 来源 `str(None)`→`"None"` / 对象来源 `or ""`→丢弃 |

两次都是"抽公共函数 → 顺手把差异统一掉 → 产物或返回值变了"。
两次都是**测试全绿**（覆盖率 92%），靠对跑脚本抓到的。

把这条记成模式：**看到同一个字段在两条来源路径上分别处理时，先逐字比对两条路径的
None/空串/falsy 待遇，再决定能不能合并**。合并后必须在 docstring 里写清"为什么不对称"，
并用对跑用例把两条路径各自钉一条。

### 经验：对跑用例的 tag 也不许含随机内容

`generator` 这批对跑 `deg[12..17]` 一度报 6 条差异，全是假阳性 ——
tag 里写了 `f"deg[{i}]{case!r}"`，而 `case` 是自定义对象，repr 含内存地址。

这与上一批 `file_parsers` 的"临时文件名进异常消息"是**同一个坑的第二次**。
统一规则：对跑脚本输出的一切字符串（tag、异常文案、路径）都不能含
内存地址 / 临时文件名 / 时间 / pid。假阳性会稀释真阳性 ——
`job_runner` 那批唯一有价值的 1 条真差异，就是在一片安静里才显眼的。

### 🔴 经验：重构时"顺手变得更稳健"，是行为变更，不是重构

`review_data._read_all_analysis_batches` 旧代码只在 `json.load` 外有 try。
文件若合法但顶层不是 dict（`[1,2]`），`json.load` 成功、`data.get()` 抛
`AttributeError`，未捕获，整批崩。

我第一版加了 `return data if isinstance(data, dict) else None`，把它变成静默跳过。
更稳健 —— 但对跑用例 `batches[infer-not-dict]` 立刻报出：
旧版 `AttributeError`，新版 `[]`。

**已回退。**理由不是"旧行为更好"（它明显是缺陷），而是：

- 重构提交的验收标准是"行为不变"；一旦掺入行为改进，"等价性举证"就失效，
  评审者无法再用对跑结论判断这批改动是否安全；
- 行为改进需要自己的测试（"顶层非 dict 时不崩"），而重构批次不加测试；
- 混在一起后，若真出了回归，无法区分是重构引入的还是改进引入的。

正确做法：记进债（这里是 `docs/TECH_DEBT_PLAN.md` 的候选），独立提交 + 补测试。

**判据：改到某个分支时若冒出"这里其实可以做得更好"的念头 —— 记下来，别做。**

### 🔴 经验：把有序容器换成 set，会打乱"计数相同时"的稳定排序

`_count_measures` 里我把单内去重写成集合推导（`return {...}`）。
`Counter.update` 按插入顺序建键、`sorted(key=count, reverse=True)` 是**稳定排序**，
⇒ 计数相同的项，次序完全由插入顺序决定。

换成 set 后，"加测试"和"改设计"都是 1 次计数，谁排前面变成哈希随机数决定 ——
帕累托图长条顺序会变。测试不会红（没有断言顺序），图会变。

对跑 `build_improvement_summary_df[full]` 把它照了出来。改回保序 list。

**判据：任何"结果要被排序或展示"的去重，都不能用 set/字典键集合。
set 只适合"只判成员、不迭代输出"的场合。**

### 🔴 经验：两件事看起来像一件事，但旧代码是分开判的

`_parse_created_at` 想返回 `(created_at, batch_id 后缀)`，我第一版在 strptime
失败时返回 `("", fp.stem)`。但旧代码里两件事**独立**：

| 输入 `all_analysis_20261332_250000.json` | batch_id | created_at |
|---|---|---|
| 旧代码 | `batch-20261332-250000`（正则匹配就用） | `""`（strptime 失败） |
| 我的第一版 | `batch-all_analysis_20261332_250000` ❌ | `""` |

即"后缀只看正则是否匹配，created_at 还要能 strptime"。已拆开。

**判据：抽函数合并两个输出时，逐个输出问"它的判定条件是什么"，
不能假设它们共用同一个条件。**（与 P2-a(16)/(18) 的"两条来源 None 待遇"同族：
都是"合流时假设了对称性"。）

### 🔴 经验：对跑脚本的输出里不许有"每次运行都不同"的东西（**第三次栽在这里**）

`recurrence_detector` 第一版对跑报了 18 条差异，全部集中在 `first_seen`/`last_seen`
—— 都是无时间戳用例里的 `datetime.now()`，两次运行必然不同。

前两次：
1. `file_parsers` —— 异常消息里带了 `tempfile` 的临时文件名（`tmp7i9rbi2x.xlsx`）；
2. `generator` —— 用例 tag 写了 `f"deg[{i}]{case!r}"`，对象 repr 含内存地址。

**假阳性最贵的代价不是多看一眼，而是把真阳性淹没。**`job_runner` 那批唯一一条
真差异（空串在两条路径上待遇不同）能被我注意到，正是因为周围是安静的。

**判据：写完对跑脚本，先 `Select-String` 自己的输出，找
`now()` / `uuid` / `id()` / `tmp` / `pid` / `object at 0x`。有就改成比**形态**
（如 `a == b`、`len(x)`）而不是比**值**。**

### 🔴 经验：`datetime.now()` 写在两个分支里 ≠ 取同一个时刻

```python
first_seen = min(ts) if ts else datetime.now()
last_seen  = max(ts) if ts else datetime.now()
```

无时间戳时 `now()` 被调用两次。抽成 `_timeline()` 时写成
`now = datetime.now(); return now, now` 更整洁 —— 但那是**行为变更**（通常只差
几微秒，看着无害）。已如实复刻两次调用。

同族：`_norm_of` 把 `sum(a * a for a in vec)` 迁成 `sum(v * v for v in vec)` ——
**浮点求和不满足结合律**，换顺序可能改末位。这批 10 组向量用 `repr` 逐位比过。

**判据：抽函数时，凡是"调用了一次副作用/时钟/随机源"的表达式，数一数旧代码里
它出现了几次。次数也是行为的一部分。**

### 🔴 经验：被测代码里有函数内 `import`，补丁要打到"它 import 的那个模块"

`analyze_clusters` 旧版在函数体内写
`from src.analyzer import AnalysisPipeline, PipelineConfig`。
对跑脚本我只给 `mod.AnalysisPipeline` 打了假类 —— **旧版照样拿到真类**，
于是去读假 config 的 `cache.ttl` 并崩掉，对跑报了 10 条 `TypeError` 差异，
全部与重构无关。

修法：`patch_pipeline()` 同时改 `mod.AnalysisPipeline` 与
`src.analyzer.AnalysisPipeline`。

**判据：找 `git grep "^\s*from .* import"` 里的函数内导入，逐个核对补丁点。**

### 🔴 经验：对跑脚本要自带"不许空输出"的自检

这批中途出现过一次"旧版脚本直接 AttributeError 退出 → 两遍都是空输出 →
`Compare-Object` 报 IDENTICAL"。**假通过比假阳性危险得多**：假阳性你还会再查一眼，
假通过你会直接当成结论。

已加：`assert len(OUT) >= 50`（配一句"输出太少，几乎肯定是脚本在两边都崩了"）。

### 🔴 经验：对跑脚本只能引用**新旧两边都存在**的符号

同一次里还踩到：第 5 节原本直接调 `_cluster_members` / `_as_int` / `_result_rows`
这些**新抽出来的**辅助函数 —— 旧版没有，脚本在旧版上 `AttributeError` 退出。
后来改为只用"旧版里存在的入口"（`_report_target_dir` / `_save_task_reports`），
新辅助函数的正确性靠它们被命令级用例**间接覆盖**。

**判据：写对跑脚本时，每写一个 `mod.xxx` 就问一句"旧版有这个符号吗"。**

### 🔴 本机环境缺陷：门禁跑的是**系统 Python**，不是项目 venv

连续三次提交都在同一处判红：

```
FAILED tests/test_dependency_hygiene.py::TestSecretToolConsistencySelfCheck
       ::test_self_check_passes_on_clean_tree
FAILED tests/test_dependency_hygiene.py::TestDeadTypeIgnoresAreGated
       ::test_mypy_src_reports_no_unused_ignore
❌ BLOCKED - Coverage check FAILED
```

从 pytest 的失败详情里能看到真相：

```
CompletedProcess(args=['C:\Program Files\Python312\python.exe', ...],
                 returncode=1,
                 stdout='... 当前环境已安装      : 1.4.0 ...')
```

| 解释器 | detect-secrets |
|---|---|
| `C:\Program Files\Python312\python.exe`（**PATH 上的**） | **1.4.0** |
| `.venv\Scripts\python.exe`（**项目锁定的**） | **1.5.0** |

**根因**：`githooks/adapters/python.sh` 跑的是**裸 `pytest`**，靠 PATH 解析；而 PATH 上
的 `pytest.exe` 是 user site-packages 的那份（系统 Python），不是 `.venv` 的。
于是 hook 里的 pytest 用系统 Python 起进程 ⇒ `sys.executable` = 系统 Python ⇒
测试里的 `detect-secrets` 是 1.4.0 ⇒ 与 `pyproject.toml` 锁定的 1.5.0 不一致 ⇒ 判红。

**为什么我本地一直跑绿**：我每次都显式用 `.venv\Scripts\python.exe -m pytest`，
从来没让 PATH 决定解释器。⇒ **"本地全绿"与"门禁全绿"测的不是同一个解释器。**

**本机修法（会话级，不改全局 PATH）**：

```powershell
$env:PATH = "D:\Study\LLM\Bug聚类分析\.venv\Scripts;$env:PATH"
git commit ...
```

> ⚠️ 这是**环境配置债**，不是代码债：`githooks/` 里没有任何 venv 发现逻辑
> （`git grep "\.venv\|VIRTUAL_ENV" -- githooks/` 只命中一条 mutmut 注释）。
> 长期有两个选项：① 在 `githooks/adapters/python.sh` 里加 venv 探测（改的是上游
> 拥有制的 adapter 层，按既有裁定**不动**）；② 开发者本机把 venv 的 Scripts 前置到
> PATH（须写进 `AGENTS.md` 的开发环境须知）。当前按 ② 处理并在此备案。


### 🔴 Gate 3 的"只扫 CHANGED_FILES"已经开始反噬（本轮连中两次）

本轮两次提交被拦，**拦下的全是既有超标函数**，不是新写的：

1. `tests/knowledge/test_standards_matcher.py:361` `test_relations_default_to_related_without_llm` (CCN 6)
2. `tests/test_dependency_hygiene.py` 里 **6 个**（11/10/7/6/6/6）

它们一直都在，此前从未被拦，只因为这个文件没进过变更集。

> **推论：任何一个 `src/` 或 `tests/` 文件被改动，就要准备好把该文件全部超标函数清零。**
> 这是"改一行 → 清一整个文件"的连带成本，排期时必须算进去。
> 也再次说明：`scripts/ccn_debt_report.py` 的全量统计才是真账本，门禁绿只是"本次没新增"。

### 🔴 第 6 次"合并长得像的函数"事故：违规证据差点整段丢失

拆 `_collect_specific_categories` 时把 violations 分支写成
`self._override_category_of(self._violation_to_internal(v))`，看着对称，实际是错的：

- `_std_category_to_internal` 是**英文 → 中文**（`"security"` → `"违规类"`）
- `_violation_to_internal` 返回的**已经是中文**
- 再喂英文映射表 ⇒ 查不到 ⇒ `None` ⇒ 违规证据**全部静默丢弃**

不崩溃、不报错，只是 `evidence_override_category` 对含违规证据的单据返回 `None`，
静默退化成关键词兜底。修法：拆出独立的 `_violation_override_of`，
并在两个函数的 docstring 里写明"返回值坐标不同"。

> 这条坑已经踩了 6 次（`extract_removed_lines` 的 `"--- "` 顺序、`_is_skippable_meta`、
> `introduce_diff` 的 `""` 哨兵、`excel_reader` 的三态哨兵、英文/中文类目、
> `_codecov_step_bodies` 与 `_offenders_for` 的两份手抄判据）。
> **判据唯一：先找不对称点，再动手。长得像 ≠ 同构。**

### 📌 "抽函数"不自动降 CCN（本轮实测两例）

把 `a and b and c` 搬进新函数，**分支数跟着搬过去**，CCN 一点没降：

| 函数 | 动作 | CCN |
|---|---|---|
| `_imported_roots` | 新抽出 | 6（`isinstance() and node.module and not node.level` 三个分支） |
| `_assert_mutation_goes_red` | 抽出 `_stage_mutation_tree` + `_mutate_file` | **6 → 8**（`bool(a and b) or bool(c and d)` 一行贡献 4 个） |

只有把**判断本身**消掉才会真降：换数据结构（元组表）、加 `None` 哨兵、
改用 `any(...)`。这两个坑都是 lizard 当场抓出来的——**每次重构必须立刻跑 lizard 复测**。


### 用户裁决（2026-10-23）：`scripts/` 的 29 个无测试文件留到最后统一处理

剩余 59 个超标文件里有 29 个在 `scripts/` 下（73 个函数，**全部无测试**）。
用户明确选择：**先只清 `src/`**（都有测试保护，改动有回归兜底），
`scripts/` 放到最后一批再统一决策（补测试 / 删 / 接受等价性验证）。
⇒ 后续每个 `src/` 文件都优先，`scripts/` 剩余项一律跳过。

同时确定：下一阶段**按文件大小降序**推进（一次清掉多个函数的文件，单位工作量收益最高）。

### ✅ 已修复 issue #75：降级后仍贴 `similarity_only`（模式标签与真实来源不符）

`_degraded_result` 的判据是"有没有配 embedding generator"，而非"这次向量召回成没成"。
向量服务挂了会回落到关键词候选，却仍报 `similarity_only`。与 #56 同族。

**2026-10-25 已修（方案 A）**：新增内部枚举 `_RecallMode`
（`EMBEDDING` / `EMBEDDING_FAILED` / `KEYWORD`），由 `_retrieve_candidates()` 与
`_prepare_candidates()` 一路带出。配了 embedding 但召回失败 ⇒
`similarity_degraded_no_embed`；只有真走向量才是 `similarity_only`。
文案表 `src/report/standards_wording.py` 同步登记（有结果/空结果两套）。

对跑 51 行输出只有 8 行差异（正是那两条降级路径的取值），其余逐字一致。
原`TestEmbeddingPathDegradation` 里两条"锁定缺陷"的断言改为断言正确行为；
新增 `TestModeDescribesWhatHappenedNotWhatIsConfigured`。覆盖率 92.67% → 92.70%。

### 🟡 xp-gate 0.31.1：Python 覆盖率判定搬进 `lib/coverage-total.sh`

上游 #523/#555 把这段从 `hooks/pre-commit` 内联块抽成了
`hooks/lib/coverage-total.sh` 的 `enforce_python_coverage()`（钩子 `source_gate_lib` 它）。
旧补丁锚在内联块上 ⇒ 锚点消失，`patch_xp_gate_hooks.py` 抛 `PatchError`。

已重写补丁脚本：3 个覆盖率补丁改打 `hooks_dir/lib/coverage-total.sh`
（**不是** npm 包里那份同名同字节数的副本——`AUDIT_SCRIPT_DIR` 指向 hooks_dir 自己）。
详见 CHANGELOG `[0.10.42]`。

### 🔴 曾长期误伤：旧锚点其实落在 Dart/Flutter 分支

旧 `_COVERAGE_OLD` 锚点（`... -gt 0 ]; then`）在新版上游里落在
`"dart"|"flutter")` 分支内（其上是 `grep -oP 'coverage: \K' coverage/lcov.info`），
**不是** Python 分支。也就是说那条补丁一直在改一个本仓根本不会执行的分支——
它从未保护过自己声称保护的东西，却让 `pre-commit` 多出 6336 字节无意义改动。

已把 `pre-commit` 还原为上游原版（197709 字节）后重打 4 处真修复。

**教训**：补丁锚点是纯文本，**必须往上找到 `case` 分支标签确认它属于哪个语言/哪段逻辑**，
不能因为"这句话看起来像是 Python 覆盖率的"就直接打。同类锚点误伤没有编译器帮你发现，
只有"这段代码永远不会被执行"这一事实会在很久以后暴露。


### 🔴 Gate 3 只扫 `CHANGED_FILES` ⇒ 不碰的文件永远不被检查

提交 0.10.20 时 Gate 3 拦下 `tests/knowledge/test_standards_matcher.py:361` 的
`test_relations_default_to_related_without_llm`（CCN 6）——一个**既有**测试函数。
它此前从未被拦，只因为该文件没进过变更集；本轮改动它才第一次进入扫描范围。

这解释了为什么必须用 `scripts/ccn_debt_report.py` 做**全量**统计：
"门禁全绿"**不等于**"没有超标函数"，前者只是"本次改动的文件没有超标函数"。


### 🟢 `any()` 替换 `or` 长链：**这次是安全的**

`validate_callback_url` 的 CCN 15 主要来自 6 分支 `or` 链：

```python
if (ip.is_private or ip.is_loopback or ip.is_link_local
        or ip.is_reserved or ip.is_multicast or ip.is_unspecified):
```

改成 `_BLOCKED_ADDRESS_KINDS` 元组 + `any(getattr(ip, kind) ...)`。

**为什么这次可以合，而前几次不行**：六个属性全是**纯读取**，没有日志/计数/缓存
副作用；`any()` 与 `or` 链一样短路且按同序求值。判据是"分支里有没有副作用"，
不是"看起来像不像"。

### 🔴（第 3 次）等价比对脚本调用了新版才有的符号 ⇒ 整段静默失效

`check_notifier` 第一版直接调 `_is_blocked_address()`——那是本轮才抽出来的私有
辅助，**旧版没有**。旧版一跑就 `ImportError`，于是 notifier 整段（含最关键的
SSRF 全部场景）**一行都没比对**，而脚本看起来"跑完了"（97 → 71 行的落差才发现）。

修法：只驱动两版都存在的公开入口 `validate_callback_url`，用 `patch` 假造
`getaddrinfo` 覆盖 11 种 IP 分类。

> **规则（第 3 次重申）**：写等价比对脚本时，每碰一个符号先问"旧版有它吗？"。
> 并且**必须比对两次输出的行数**，否则分段跳过会被当成"跑完了"。

### 🟡 刻意保留的冗余：`_convert_keys` 被调用两次

`analyze` 里原本 `result_data = _convert_keys(parsed)` 紧接着
`result_data = _convert_keys(result_data)`。第二次基本是恒等变换，但删掉属于
"顺手优化"，不改无关行为——保留双调用并加注释。


### 🔴（第 3 次"看着等价、字节不等"）浮点结合律不成立

`_calculate_confidence` 从逐步累加改成"先求加分项再相加"：

| 写法 | 结果 |
|---|---|
| `0.5+0.2+0.2+0.1`（逐步累加） | `0.9999999999999999` |
| `0.5+(0.2+0.2+0.1)`（先求和） | `1.0` |

`min(x, 1.0)` 两个都不截断 ⇒ 报告的置信度数字变了。**2855 条测试全绿**，
只有等价比对看得见。已改回逐步累加。

> 本会话三次同类事故：`strip()` 偷渡进 prompt（0.10.15）、`""` 当哨兵改变日志条数
> （0.10.14）、浮点结合律（0.10.18）。**共同点：都不是测试能覆盖的那类差异。**

### 🟡 `try` 的范围决定 CCN

`_extract_hit_lines` 原实现把 `re.finditer(...)` 和"去重 + 截断"循环**一起**放在
`try:` 里 ⇒ `except re.error` 顺带罩住循环体，等于多一层异常路径。拆成
"只保护 `finditer`"+"独立去重函数"，语义不变（循环不抛 `re.error`），CCN 5。


### 🟢 合并"看起来一样"的两个函数：先找不对称点再合

`diff_utils.extract_added_lines` / `extract_removed_lines` 18 行逐行对称，只差
`startswith("+")` vs `"-"`。合并成 `_extract_prefixed_lines(diff_text, prefix)` 前，
找到唯一的不对称点：删行版本有一句注释「`"--- "` 须先于 `-` 行判断」。
在共用实现里 `_is_skippable_meta()` 先于前缀判断执行 ⇒ 语义保持。

> 这是"看着像就合并"的**正确前置条件**：证明不对称点在新结构里仍然成立。

### 🟡（第 4 次）推导式/生成器里的 `if` 不降 CCN

`_extract_prefixed_lines` 第一版：
```python
line[1:] for line in lines if line and not _is_skippable_meta(line) and line.startswith(p)
```
三个条件串在同一个 `if` 里 ⇒ CCN **7**（比原函数还高）。抽 `_is_content_line()`
提前返回才到 5。同类：`iter_added_lines_by_file` 抽出 `_flush` 后仍 CCN 6，
再抽 `_non_unified_fallback()`（`None` = 继续正常路径）才到 5。


### ✅ 重构挖出的第 1 个真缺陷：`chunk_text` 死循环（既有，非本轮引入）

游标 `start = end - overlap` 在 `end - overlap <= start` 时不前进 ⇒ `while` 永不退出。
触发面很宽：不只 `overlap >= chunk_size`，**`overlap` 只小一点点时也会中招**
（块尾按词边界回退 ⇒ `end` 骤减 ⇒ 游标倒退/原地打转）。
实测 88 组参数 **20 组 HANG**；默认 1000/100 不触发，所以长期潜伏。

修法：`_next_cursor` 强制 `max(end - overlap, start + 1)`。
修复后 88 组全部返回，且与旧版差异**恰好就是原本 HANG 的 20 项**。

### 🔴 验证"死循环"类缺陷的测试不能用 `ThreadPoolExecutor`

第一版 `with ThreadPoolExecutor(...) as pool: future.result(timeout=5)` 反向验证时
**整个 pytest 挂死**——`__exit__` 会 join 那个还在死循环的线程，`timeout` 形同虚设。

改用 `threading.Thread(daemon=True)` + `join(timeout=5)` + `assert not is_alive()`。

**规则**：这类测试本身必须"能失败"。任何会等待工作线程退出的上下文管理器都会
把一个卡死换成另一个卡死。

### 🔴 `git stash` 与可能挂死的步骤不能塞进同一条命令

比对脚本跑到旧版挂住 → `kill` 后台 job → 同一条命令里的 `git stash pop` **没执行**，
三个源文件改动滞留 stash。已及时发现并恢复。

**规则**：`git stash push` / `stash pop` 分两条命令；pop 前先 `git stash list` 确认。
与上轮"`git checkout --` 误伤未提交改动"同类。

### 🟡（第 2 次）合并"看起来一样"的分支会改日志序列

`excel_reader`：解析失败打 warning，而**解析成功但 `task_id <= 0` 是静默跳过**。
我第一版把两者都归成 `None` 统一打 warning ⇒ 非正数单号突然开始刷日志。
改成三态哨兵（正整数 / `_INVALID` / 其它整数）。


### 🔴 收口"重复的 `or \"\"`" 差点把 `strip()` 加进 prompt

`_build_material` 里 `fault_description` 原本不 strip，我换成带 strip 的
`_text_of(...)` ⇒ 超长描述首尾空白被吃掉 ⇒ **prompt 字节改变**。
测试全绿，因为没人在比 prompt 的首尾空白。

**规则**：收口相似代码前，逐条比对每个相似点的**精确语义**
（strip / lower / 去重 / 默认值）。被标为"字节级不变"的产物（prompt、报告、快照）
最怕这种"顺手统一"。

### 🔴（第 3 次）推导式不降 CCN

`apply_conclusion_review` 改成两个带 `if` 的列表推导，CCN **6 → 7**（每个 `if` 都算分支）。
单次遍历 + 显式 `if/else` 才降到 5。

同一轮 `_trace_for` 也是：8 参数顶到 7，最后靠抽 `_legend_style` + `_hover_pair` 才下去。

**已确证**：`for` 里的 `if` 与推导式里的 `if` 对 lizard **完全等价**。
降 CCN 只有一条路——把判断移到**独立的具名函数**里。

### ✅ 覆盖率掉了 0.01% 就要查：新增分支要同时补测试

重构引入 `_hover_pair` 的 `not show_hover` 分支，原测试只覆盖 `show_hover=True`，
覆盖率 91.20% → 91.19%。补 2 条测试（关闭态断言 `text`/`hovertemplate` 同为 `None`，
开启态作对照组），并**反向验证**（删掉提前返回 → 关闭态那条变红、对照组仍绿）。

> 坑：`prepare_data` 至少要 4 个点才能跑 UMAP（2 个点报
> `zero-size array to reduction operation maximum`）。
> 类名是 `ClusterScatterVisualizer`，不是 `ClusterScatterPlot`。


### 🔴 "两个分支都 `return ""`"≠ 等价：副作用序列也会变

`fetch_introduce_task_diff` 两条失败出口都 `return ""`，但日志不同：
API 异常打 `warning` 后**直接返回**；API 成功无 diff 打 `info`。
我抽出 `_commits_or_empty()` 用 `""` 当哨兵，把两条路并成一条 ⇒
**异常路径多打一条 info 日志**。测试全绿，线上日志却变了。

修法：`None`（失败）与 `[]`（成功但空）分开当哨兵。

**规则**：合并分支前逐条比对**副作用**（日志、计数、缓存写入、metrics），
不能只看 `return` 的值。

### 🟡 Windows 下比对脚本会因文件锁假失败

`tempfile.TemporaryDirectory` 清理时撞上 SQLite 未关闭的文件锁
（`WinError 32 另一个程序正在使用此文件`）。改成显式 `conn.close()` +
自行 `shutil.rmtree(ignore_errors=True)`。

⚠️ 关键在于：**若无 `.FATAL` 检查，这一段会静默跳过而其余段落相同**，
看起来就像"全部等价"。`.FATAL` / `.ERR` 检查已经是硬性收尾步骤。


### 🔴 把 `except` 块里的裸 `raise` 搬出函数 = 静默换掉异常类型

`job_store.create_or_get` 原本在 `except sqlite3.IntegrityError:` 里"查不到既有 job
就 `raise` 重抛"。抽成 `_idempotent_hit()` 方法后，`raise` 已不在任何 `except` 块内，
变成 `RuntimeError: No active exception to reraise`——**真实的完整性错误被换掉了**。

依赖**当前帧异常状态**的东西：裸 `raise`、`sys.exc_info()`、`sys.exception()`、
隐式 `__context__`。把它们搬进另一个函数时必须显式传异常对象。

### 🔴 改用推导式/`next()` 不等于降低复杂度

`_strip_code_fence` 从 for 循环改成 `next((i for i, ln in enumerate(lines) if ...), -1)`，
CCN **从 8 涨到 9**：生成器表达式里的 `if` 照样计入分支，`reversed()` 的索引换算又加一层。

lizard 数的是**分支**，不是行数、不是视觉简洁度。真降复杂度只有两条路：
把判断抽成独立函数，或者消掉分支。

### 🔴（第 2 次）比对脚本调用了重构后新增的符号 → 该段静默未比对

`check_cli_fetch()` 调 `f._parse_task_ids` / `f._resolve_task_ids`（本次新抽的私有函数），
旧版没有 ⇒ 旧版只输出一行 `AttributeError`，13 组 CLI 用例**全部没比到**，
而其余部分相同，很容易误判成"全部等价"。

改走 Typer 公开入口 `CliRunner.invoke(f.app, ["batch", ...])` 后，6 条命令路径才真正比到。
另需对输出做时间戳归一化（`<TS>`），否则日志时间戳会把差异淹没。

**硬规则（已犯 2 次）**：比对脚本里出现的每一个符号，先确认"旧版有没有"。
拿不准就**只走公开入口**。收尾必须检查旧版输出里有没有 `.FATAL` / `.ERR`。


### 🔴 头号高频缺陷：拆函数时把 `@router.*` 装饰器留在 helper 上（犯 3 次）

**症状**：URL 一律 **422**（路径参数被当成缺失查询参数），或更糟——helper 带了
`config_manager: ConfigManager` 参数，FastAPI 拿它当 pydantic 字段，**模块导入即失败**。

**成因**：文本替换的锚点是 `async def xxx(`，**没有包含上方的装饰器**；而我把新 helper
插在了装饰器和原函数之间，装饰器就贴到了 helper 上。

**已加结构性防护**（不再靠记性）：
`tests/api/test_route_decorator_placement.py` 用 AST 扫描 `src/api/routes/*.py`，
断言 `@router.*` 的目标函数名不得以下划线开头。已反向验证（注入缺陷 → 变红）。

**操作规则**：
1. 拆分带装饰器的函数时，**先写 helper，再写装饰器 + 原函数**，顺序上让装饰器永远紧邻它
   的函数；或替换锚点从装饰器那一行开始。
2. 改完立刻 `grep "^@router" -A1` 肉眼看一遍位置。

### 🔴 `git checkout -- <file>` 会连带冲掉未提交的重构

做反向验证时用 `git checkout -- src/api/routes/analyze.py` 恢复"注入缺陷"的文件，
但那份重构**尚未提交**，于是连重构一起回滚，白做一遍（也正是在重做时第 3 次踩了装饰器坑）。

**规则**：工作区有未提交改动时，**绝不**用 `git checkout -- <file>`。反向验证要么手工改回，
要么 `git stash` 后精确 `stash pop`，并把"注入的缺陷"与"要保留的重构"分开暂存。

### ⚠️ Gate 3 也检查测试文件

新建的 `tests/api/test_route_decorator_placement.py` 里 `_routed_functions` CCN 8，
提交时被 Gate 3 直接拦下（`BLOCKED - 1 functions with CCN > 5`）。
`githooks/gate-3.sh` 的 `CHANGED_FILES` 过滤是 `\.(ts|tsx|js|jsx|py|go|java|...)$`，
**测试文件同样在内**。已拆成 `_is_router_call` + `_routed_functions`（CCN 4 / 5）。


### 实测教训：等价性比对脚本若调用"重构后才有"的符号，会静默跳过该段

本轮比对 `report.py` 时，初版脚本直接调 `ReportHandler._fallback_suggestions`——但这个方法
是**我这次才抽出来的**，旧版根本没有。于是旧版那一段只输出一行
`AttributeError`，等于**这段压根没比到**，而其余 77 行又是相同的，很容易误读成"全部等价"。

改成走公开入口 `generate_report` + stub generator 抓实参后，7 组建议的实参才真正被对比。

**规则**：
1. 比对脚本只调**两版都存在**的符号（公开入口优先）。
2. 比对结果不能只看"有没有差异行"，必须同时确认旧版输出里**没有** `.FATAL` / `.ERR` 行。
   "差异为零"和"比到了"是两件事。


### 实测教训：替换带装饰器的函数，锚点要从装饰器那行开始

`get_cluster_detail` 上方有 `@router.get("/clusters/{cluster_id}", ...)`。我用
`async def get_cluster_detail(` 作替换锚点，**装饰器没被包含**，于是它留在了
新插到前面的 `_to_task_info` 上 —— 路由指向了辅助函数，`GET /clusters/{id}` 一律
**422**（`cluster_id` 被当成缺失的查询参数）。

抓住它的是一条具体值断言：`assert response.status_code == 404`（实得 422）。
若当初写成 `!= 200`，这个缺陷会以"500 或 422 都算过"的形式溜过去。

**规则**：
1. 替换/移动函数时，锚点从**它上方的第一个装饰器**开始。
2. 断言状态码用**具体值**，不用 `!= 2xx`。
3. 改完立刻跑该文件的测试，别攒到最后一批。

### 实测教训：反复偶发的测试不要判成"并行噪声"

`test_clusters_list_is_available` 断言 `total_clusters == 0`，全量跑时反复偶发失败。
我连续两轮判成"xdist 并行资源竞争"，**是错的**。

真因：同文件同进程的另一个测试把模块级状态
`src.api.routes.clusters._cluster_cache` 设成 `{42: ...}` 且不恢复。
一行脚本即可复现：残留后 `GET /clusters` 返回 `total_clusters: 1`。

**规则**：
1. `xdist` 按**文件**分发，同进程内的**模块级可变状态**是最常见的跨测试污染。
2. 修法让**读者**声明前置状态（`monkeypatch.setattr(..., {})`），而不是要求所有
   写者自觉清理——写者会越来越多，读者只有一处。
3. "偶发"若与执行顺序相关，就是确定性缺陷，必须定位到具体顺序。


### 🔴 最贵的一课：降低 CCN 的动作本身会引入缺陷

为了把 `align()` 的 CCN 从 7 压到 5，我把三段互斥分发写成一行条件表达式：

```python
if verdict == "borderline":
    borderline.append(_borderline_entry(pair))
(reused if verdict == "apply" else skipped).append(link)   # borderline 也进 skipped
```

结果 borderline 的对**同时**进两个桶。**这个缺陷让 `pytest` 全绿（7/7）、
ruff 通过、mypy 通过、lizard 归零**，只有拿真实 `output/`（181 个文件）跑
新旧两版并 diff 输出才暴露：`跳过 58 对` → `跳过 59 对`，而总对数只有 59 对。

**三条可复用的判据**：

1. **互斥集合要断言"不在别的桶里"**。原测试断言 `reused == []` 与
   `len(borderline) == 1`，全对；唯独没写 `skipped == []`。
   ⇒ 凡"N 选一"的统计，每个用例都要断言**其他桶为空**。
2. **优雅写法 ≠ 等价写法**。三元 + 单条 append 比 `if/elif/else` 少两个分支、
   CCN 少 2，但可读性与正确性都退化了。CCN 是**上限**不是**目标**。
3. **加测试必须反向验证**：把缺陷版本重新注入，确认新测试判红
   （实测 `FAILED` + `assert stats["skipped"] == []`），再恢复。
   改完测试只看"变绿"不算数——它可能本来就抓不住。


### 实测教训：短路算子会吞掉副作用

把"逐个执行并累计"改写成 `all(gen)` / `any(gen)` 时，**生成器会短路**——
一旦结果确定为假/真，后面对元素的处理**根本不会发生**。若那些处理有副作用
（打印、写文件、发请求），它们就被静默跳过。

本轮实例：`_print_summary` 原本 `all_ok = all_ok and not bad`（每个 job 都先打印再累计），
改写成 `all(_print_job(...) for ...)` 后，**第一个红的 job 之后的明细全部消失**——
而这份明细正是该函数的唯一产出。

判据：**只有当被调用函数无副作用时**才可改写成短路算子；否则先 list 再 `all()`。


### 实测教训：看板自己的判据也要被测

`has_tests()` 此前只对 `tests/` 全文做正则。`tests/test_scripts_type_scope.py` 的
docstring 里列了 `scripts/analyze_faults.py`——**在解释为什么排除它**——于是看板
认定该文件"有测试保护"。后果不是数字难看，而是**优先级队列排错了**：
CCN 51 / 50 / 42 / 31 的四个无测试文件全被排进"可放心重构"那一档。

处置：`_strip_docstrings_and_comments()` 走 AST 清空所有 string 常量行区间，
再剥 `#` 注释。解析失败退回原文（保守方向 = 宁可漏判"有测试"，不可误判"有测试"）。

**通用规则**：任何用于**决策**的度量，其判据本身必须有测试；
"数字对不对"要和"数字怎么算出来的"一起查。

### 实测教训：依赖外部服务的脚本，用替身 + 故意触发异常来比对

`analyze_faults.py` 要 Excel、要 LLM/embedding 服务，真跑不了。等价性比对的做法：
pandas 合成一张含 NaN 的 3 行表 → embedding 与 RulesEngine 换成替身 →
**故意让一条 embedding 抛、一条规则检查抛**，把两条 `except` 分支都走到 →
比对最终 Markdown 全文。这样错误分支的输出格式（`[Embedding错误]` 等）也在证据内。


### 实测教训：Gate 3 按整文件判定 ⇒ 部分清理无法提交

曾试图在清掉 5/13 个函数时先提交一次，被 `❌ BLOCKED - 8 functions with CCN > 5 found`
拦下。这是门禁的**正确**行为，也把"清理单位是文件"从建议变成了硬约束：
**中途产物根本进不了版本库**，所以每批必须把目标文件做到整文件 0 才能提交。

对应的执行方式：选定一个文件 → 一次做完 → 中途只做本地验证（lizard + 增量输出比对）
→ 归零后跑全量测试再提交。不要试图"分批提交同一个文件"。

### 实测教训：行为等价性优先用「产物比对」而不是「单元测试绿」

本计划已累计用三种产物比对证明等价，都比单测更有说服力：

| 文件 | 比对物 | 结果 |
|---|---|---|
| `build_delivery_tree.py` | 完整构建的 tree hash + 669 文件 + 42 条错误集 | 完全相同 |
| `parse_standards.py` | 8361 行规范库解析结果（132 java + 40 security） | SHA256 相同 |
| `scan_zero_reader_assets.py` | `--json`（42240 字节）与文本（8350 字节）两种输出 | 均相同 |

原因：单测样本往往远小于真实输入（如 `parse_standards` 单测只有 6+4 条规则，
真实输入产出 132+40 条）。**样本覆盖不到的路径，只有产物比对能证明没变。**

### `scripts/temp/` 不是技术债（治理结论）

一度怀疑 `scripts/temp/` 下 34 个探索脚本（CCN 最高 29）是债务永久来源。核实结论：
**该目录是 gitignored 草稿区**（`.gitignore:107`，`git ls-files` 0 个被跟踪）。
它从不提交、不进 CI、不会被 Gate 3 拦下 ⇒ 不属于本计划范围，也不需要删除或清理复杂度。
真正要修的是**看板的度量口径**（已改为只扫跟踪文件）。

### P1-a 现状修正

计划里估的 "有测试 + ≤3 个超标函数 ≈ 20 个文件" **实际只有 4 个**：
`align_duplicate_conclusions.py`、`check_alignment_evidence.py`、
`regenerate_improvements.py`、`rerun_conclusions.py`。

原因是脚本类文件的债务形态与 `src/` 不同：**`scripts/` 里超标的多是 `main()` 单点大函数**
（CLI 入口把参数解析、编排、报告打印全塞在一起），而不是"很多小函数各超一点"。
所以 `scripts/` 的实际优先级应改为**按超额总量排**（`Σ(CCN−5)` 大的先做），
而不是按函数个数。这是实测修正，已反映到队列排序依据里。

### 经验：抽函数时判定条件留在调用方，只是搬家不算降复杂度

`find_related`（CCN 11）第一版把 issue_no 分支的**动作**搬进了 `_issue_no_pair`，
但 `if m.source == "issue_no"` 判定还留在主循环 —— CCN 只从 11 降到 10。
第二版把 `best` 更新也搬出去，反而**涨到 8**：调用方要判 `pair is not None`、
`match is not None and (...)`、`best is None` 三重叠加。

最终版把"一次 `_match` 出两种互斥结果"整体封装进 `_classify_candidate`
（返回 `(第〇层可复用对, 内容层候选 match)`），调用方变成 `pair, match = ...`
加两个独立 `if`，CCN 落到 5 以下。

**判据**：抽函数前先问"判定条件本身能不能一起搬走"。如果不能，说明这个判定是
**调用方语境的一部分**，那就不该硬搬 —— 应该改成分派（把输入变成一个能直接
决定后续动作的返回值），而不是把 `if` 和它的 body 拆到两个函数里。

同类前科（本仓第 2 次）：`sql_change_analyzer._advance_one` 试过表驱动，也是
"分支形状不同构"（一部分返回新状态、一部分只返回新下标），退回直写才降下来。

### 经验：拆「取值 → 判定 → 收集」时，取值的容错方式必须跟着走

`_generate_batch` 原写法里 `tid = task.get("task_id")` 是**容错取值**（字段可能缺失，
缺失就 `continue`），后面 `no_analysis_ids.append(int(tid))` 用的是这个已容错的变量。

第一版我把收集挪到循环体外，写成 `shortfall.append(int(task["task_id"]))`
—— 一旦某个 task 缺 `task_id`，`KeyError` 直接炸掉整个批量。

改成让 `_generate_batch_one` 自己接收 `shortfall` 并追加，`tid` 只在函数开头
从 `.get()` 取一次。

**判据**：搬一段 `tid = obj.get(k)` 到新函数时，顺手检查它后面所有用到 `tid`
的地方 —— 尤其是新写的那些。别在新位置重新从 `obj[k]` 取一遍：字段名一样、
意图一样，但容错方式在搬家时被丢掉了。
