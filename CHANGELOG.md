# Changelog

本项目的所有重要变更将记录在本文件中。

格式基于 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)。

## [0.13.0] - 2026-12-03

### Added

- **在线规范库全量接入：59/59 篇（此前只解析 16 篇），规则 841 → 2345 条**。
  `DOC_MAP` 补齐 27 篇、新增 11 个家族：Java 语言编码规范、6 篇安全规范、
  Python/Golang/ES5/ES6、PostgreSQL 全分册、Elasticsearch、国际域平台类等
  此前**从未进入在线解析管道**，只能落在与在线源不一致的旧 PDF 产物里。
  新增 `scripts/fetch_standards_public.py`：走规范库公开渲染层（Docsify 正文即
  独立 markdown），免令牌即可拉全量，与文档中心 API 渠道同源同内容。
- **解析器补齐 5 类真实排版**（此前整批漏采）：段落式 `【等级】正文`、
  LaTeX 着色 `$\color{..}强制$`、加粗 `**强制**`、锚点式
  `- [2.1](2.1) <a name=..>`（ES5/ES6 整篇 270 条）、祈使句式标题
  `### 禁止…`（安全红线等 32 条）。
- **三段切分（标题 / 正文 / 说明）**：新增 `description` 字段，419 条规则切出
  独立说明段。J000020 的选型判据（冲突概率低用乐观锁、重试不少于 3 次）
  不再混在正文里。
- **CI 新增 `delivery` job**：A1–A6 交付验收接入门禁，回落标记
  （`VERIFIED_VIA_FALLBACK`）未显式接受即判红。
- **CI 新增 `standards` job**：规范库出处清单、解析器可复现、条数下界三道离线判据。

### Fixed

- **#95 Gate 8 Secret Scanning 长期红且不可信**：12 处命中逐条核实均为误报
  （环境变量名 / 占位串 / 测试夹具），就地加 allowlist；2 个无注释语法文件
  重生成基线收编。正反向均验证：`--check` exit 0；植入真凭据后 exit 1。
  CI Secret Scanning 由恒红转为通过。
- **#93 验收链路打通，A1–A6 从"断言未执行"到全部 ✓**：`fix/pre-share-blockers`
  与 `delivery-oracle-v0.10.13` 实测不可恢复，按 issue 路线 2 实现回落链
  （首选仍是原 ref，不可解析才回落到上一次已发布的交付仓，并在结论行显式标出）。
- **#78 交付树实测带上 `sample_data/cache.db`**：A3 通过 + 交付树内
  `test_review_entry.py` 25 passed。
- **#90 三段切分落地**：说明段独立成字段；「无说明段的普通规则」不误切；
    整条即说明时正文不变空。
- **#88 端到端召回确认**：真实 embedding 下，J000020 从**第 563 位**升到**第 3 位**
  （其在线版 JAVA-0022 排第 1），已出现在 `standard_matches` 里。
- **`StandardsManager` 按 category id 静默覆盖**（Delphi 走查发现）：两个规范文件
  声明同一 `category` 时后加载者整类替换前者且不打日志，实测 5+7 条只剩 5 条。
  改为同 id **合并** + 撞 id 抛错。
- **`fetch_standards_public.py` 部分拉取会发布残缺语料**：原先"先写成功的、
  再返回非零"，网络抖动一次就把残缺语料连同索引落进仓库，且因旧文件还在、
  下次比对显示"未变"——残缺被固化。改为**任一失败整批不写盘**。
- **写盘崩溃安全**：改为暂存后统一 `Path.replace()`，并新增 `*.tmp-*` 残留检测
  （跨文件替换非事务，故改为可发现 + 幂等重跑）。
- **`UnicodeDecodeError` 未被捕获**：它是 `ValueError` 子类、**不是** `OSError`，
  原实现会让一份非 UTF-8 规范文件崩掉整个装载。
- **两处测试解除宿主依赖**：Delphi 全局配置（宿主 `g-*` 模型）与
  `check-alignment` 参数契约（xp-gate 0.41 改为 `--spec/--json`）。
  全量测试首次全绿。

## [Unreleased]

### Changed

- **内部：圈复杂度清理（P5；Gate 3 改为真拦后，动到的文件必须先清零）**：
  `src/analyzer/image_evidence.py` 的三个超标函数（`url_rejection_reason` 12、
  `extract_image_urls` 14、`_download_one` 11）拆成"解析 / 校验 / 落盘"小函数，全部降到
  CCN ≤ 5；行为不变（日志文案、跳过条件、`.part` 原子替换、`trust_env=True` 豁免均保留）。
  判据：`tests/analyzer/test_image_evidence*.py`。
- **内部：`src/publish/lock.py` 圈复杂度清零**：`acquire` 17 / `_inspect` 15 / `release` 10 /
  `_self_delete` 8 拆成 `_establish` / `_persist` / `_payload_bytes` / `_write_locked` /
  `_unlink_if_owned` 与模块级小函数（锁内容校验、静默 fstat/close/unlink），全部 CCN ≤ 5。
  语义不变：`O_CREAT|O_EXCL` 单机互斥、`lock_id` 归属校验、`<unreadable>` 判 held、
  失败自删只删自己那份、`release()` 返回值仍是"本进程是否已无残留"。
  判据：`tests/publish/test_lock.py`（39 条，含短写/写异常/fstat 抖动三条自删路径）。
- **内部：`src/publish/{cloud,artifact,audit,template}.py` 圈复杂度清零**：`_map_write`(15)、
  `read_international`(11)、`read_domestic`(10)、`check_permission`(9)、`write_audit`(8)、
  `_strip_conclusion`(8)、`_root_cause_lines`(8)、`_improvement_lines`(7)、`render_conclusion`(6)、
  `verify_token`(6)、`clean_text`(6)、`load_artifact`(6) 拆成"状态码/信封/形状/文本窗口"小函数，
  全部 CCN ≤ 5。判定口径不变：`connect` 不建 `.uncertain`、`timeout/other/无状态` 才判"结果未知"、
  结论回显窗口仍按 20 码点吞尾、`MAX_ITEMS` 只计有效条目。判据：`tests/publish/test_cloud.py`
  （78）、`test_audit/test_artifact/test_template`（101）。
- **内部：`src/publish/runner.py` 圈复杂度清零**：`_pipeline`(32)、`_write_failure_message`(13)、
  `_read_domestic_all`(13)、`_read_failure_message`(11)、`render_message`(11)、
  `_create_uncertain_marker`(8)、`_handle_write_timeout`(8)、`_run_apply`(8)、`_lock_skip`(7)、
  `orchestrate`(7)、`_drive_kind`(6) 按"校验 / 预检 / 读现状 / 写判定 / 文案"拆成阶段函数，
  全部 CCN ≤ 5。阶段短路用内部 `_Stop` 异常表达（只在 `_pipeline` 边界捕获），
  审计 step 编号（1、1.5、2、3、3b、3c、4、5、6、7、8）与读序优先级
  （读失败 > 形状非法 > 已有确认结论 > 已有结论）保持不变。判据：`tests/publish`（378）。
- **内部：`src/analyzer/model_seats.py` 圈复杂度清零**：`_catalog_items`(12)、
  `_raise_on_chat_status`(10)、`audit_seats`(10)、`fetch_catalog`(8)、`collect_seats`(6)
  拆成"目录解包 / 目录索引 / 状态分类 / 目录拉取 / 席位构造"小函数，全部 CCN ≤ 5。
  判定口径不变：401/403 在任何路径上都直接判凭据失败、目录不可达仍是"无法判定"
  （不是合规）、`REQUIRE_INTERNAL_MODEL=false` 仍只降级不跳过。
  判据：`tests/analyzer/test_model_seats.py`（36）、`tests/cli/test_review_check.py`、
  `tests/test_review_entry.py`。
- **内部：入口 / 报告 / API / 分析层的圈复杂度清零（13 个文件、20 个函数）**：
  `build_toc`(14)、`_preflight_seats_or_exit`(12)、`request_raw`(11)、`_rank_by_lexical`(9)、
  `_request_raw_once`(8)、`_check_model_seats`(8)、`_collect_rule_evidence`(8)、
  `_parse_env_value`(8)、`_preflight_or_exit`(7)、`unreliable_diff_files`(7)、
  `_inject_image_evidence`(7)、`_read_raw_body`(6)、`check`(6)、`_retrieve_candidates`(6)、
  `_fuse_rrf`(6)、`_revoked_rule_ids`(6)、`enrich_with_image_evidence`(6)、`_summary_line`(6)、
  `set_config`(6)、`_head_problem`(6) 拆成"目录表 / 状态分类 / 词汇统计 / 阶段函数"，全部 CCN ≤ 5。
  行为口径不变：目录条目顺序与 `{% if %}` 同源、写请求（非 GET/HEAD）仍只发一次、
  凭据类键仍拒绝写入配置文件、截图证据缺口的三种语义（没传截图 / 读不到 / 配置缺失）仍分开登记。
  判据：`tests/cli`+`tests/report`+`tests/api`（668）、
  `tests/analysis`+`tests/analyzer`+`tests/config`+`tests/cli`+`tests/scripts`（1257）。
- **内部：`scripts/` 圈复杂度清零（P5 收口，`ccn_debt_report.py` 现报 0 超标）**：
  `scripts/build_wheel.py::_verify`(11)、`scripts/patch_xp_gate_hooks.py` 的
  `_absorbed_precommit_problems`(11) 与 `process_hook`(6)，以及
  `export_review_archive.py::_table`(6)、`gen_standards_provenance.py::_check_parse_stability`(6)、
  `analyze_faults_v2.py` 的 `_one_task`(6)/`_assign_clusters`(6)、
  `standards_text_quality.py` 的 `title_looks_truncated`(6)/`format_report`(6)
  按"逐项断言 / 逐条检查 / 表格行渲染"拆成小函数，全部 CCN ≤ 5。
  行为口径不变：wheel 三条验证（规范库文件 / `entry_points.txt` 唯一且含两个命令 / METADATA）
  与原实现逐条对应、分片布局复验的四条标记与 Gate 5 守卫判据顺序不变、
  报告表格的 HTML 片段透传与转义口径不变、`_one_task` 的 LLM 分支与打印顺序不变。
  判据：`tests/knowledge/{test_standards_text_quality,test_standards_provenance}.py`、
  `tests/test_xp_gate_hook_contracts.py`、`tests/test_packaging_contract.py`、
  `tests/scripts`（366）。
- **内部：`tests/` 圈复杂度清零（P5 收口；看板排除测试目录，这批债此前不可见）**：
  `ccn_debt_report.py` 按 `TEST_PATH` 排除 `tests/`，于是上一轮报 0 时这里仍藏着 8 个文件、
  9 个超标函数——Gate 3 扫的是"改动文件整份"，谁下次改到这些测试就会被拦。
  `test_no_library_id_reused_for_other_semantics`(7)、
  `test_exceptions_still_correspond_to_a_real_exclusion`(6)、
  `test_never_uses_a_shell`(6)、`_env_map_keys`(6)/`_env_map_dict`(6)、
  `test_ids_unique_and_match_code`(7)、`_Routes.__call__`(7)、
  `_assignment_is_guarded`(7)、`test_cmd_wrappers_call_the_python_module`(6)
  按"取数据 / 判形态 / 分派"拆成模块级小函数，全部 CCN ≤ 5。断言不改：重复 id 集合仍
  **急切求值**（原实现写在 f-string 里）、伪端点列表仍按原先后顺序匹配、
  `.cmd` 两条包装脚本改为 `parametrize` 后断言逐条不变。
  判据：`lizard --csv` 对上述文件无 CCN > 5 行；`pytest` 同批文件 158 条全绿。

### Fixed

- **本仓 xp-gate 契约适配 0.40.0（升级后两条锁当场转红）**：0.40.0 的发布清单里没有
  `lib/check-alignment-runner.cjs`，于是 ①`scripts/patch_xp_gate_hooks.py` 对该目标报
  "钩子不存在"⇒ `--check` exit 2；②`xp-gate check-alignment` 自身走
  `npx tsx lib/check-alignment-runner.cjs` ⇒ `ERR_MODULE_NOT_FOUND`、exit 1、零输出
  （上游缺陷，已登记 [xp-gate#894](https://github.com/boyingliu01/xp-gate/issues/894)）。
  处置：**改为判行为不判文件** —— 补丁脚本用临时 `.mjs` 直接调包内
  `lib/test-alignment.ts::runFullAlignment`，断言"不可达 spec ⇒ BLOCKED 且 `errors` 带被拒路径"
  （#57 判据 3）；CLI 那条契约在错误形态命中 `ERR_MODULE_NOT_FOUND … check-alignment-runner.cjs`
  时显式 skip 并点名该缺陷，上游修好后断言原样生效。附带踩到并写进注释的两个形态坑：
  `npx tsx -e "<多行脚本>"` 经 `npx.CMD` 转发**静默 exit 0、零输出**（与 #57 记的 cmd
  引号地狱同族）；经它转发的**环境变量里的 `%` 会被 cmd 二次展开**（`fs.existsSync(undefined)`
  只发一条 DEP0187 警告、静默 `false`），探针因此把路径以 JSON 字面量内联。
  判据：`python scripts/patch_xp_gate_hooks.py --check`（4 个目标全绿）、
  `tests/test_gate_alignment_cli.py`（2 skipped，理由指向上游缺陷）、
  `tests/test_xp_gate_hook_contracts.py`（16 通过/2 skipped）。
- **`src/publish/runner.py` 在 Linux 上 `mypy src/` 判红（迁移到 WSL 时当场暴露）**：
  `_drive_type_of` 直写 `ctypes.windll.kernel32`，而 Linux 的 `posix` stub 没有 `windll` ⇒
  `Module has no attribute "windll"`，并把 `tests/test_dependency_hygiene.py::
  TestDeadTypeIgnoresAreGated::test_mypy_src_reports_no_unused_ignore` 一起带红。
  Windows 侧看不见这条（那边 stub 有该属性），所以此前"mypy src/ 全绿"只在一台机器上成立。
  现把取属性收进 `_kernel32()` 并显式标注为 `Any`：Windows 的 stub 里 `windll` 是**函数**，
  `windll.kernel32` 在那边同样判红，直接写任何一侧都过不了另一侧。运行时行为不变
  （`_drive_kind` 仍先用 `os.name != "nt"` 拦掉非 Windows，Linux 上不会走到这里）。
  判据：`mypy src/` 在 Windows 与 Linux 两侧各自 exit 0；`tests/publish`（378）。
- **规范库正文里的 PDF 伪码位在装载层归一（#90 的「全库部首/异码位归一」）**：入库的
  `data/standards/production/*_standards.json` 来自 PDF 文本层，183 条里有 217 条命中
  Kangxi 部首（U+2F00–U+2FD5）与 CJK 部首补充区（U+2E80–U+2EFF）共 1314 个字符 ——
  `常⻅`/`⻓度`/`⻛险` 这类不是"另一个字"，是同一个字的另一种码位，直接伤害词面通道与
  LLM 精排。现由 `StandardsManager` 装载时归一（`normalize_radicals`）：56 个可映射字符走
  NFKC，10 个无规范分解的简化部首形（`⻓⻅⻚⻛⻢⻉⻋⻄⻔⻬`）按字形对照表补，表外字符
  原样保留（宁可留可见噪声也不猜错字）。**不改入库 JSON**：库文件保持抽取原貌（出处清单
  记录的就是那份字节），交付树 blob 比对与 provenance 均不受影响。
  判据：`tests/knowledge/test_standards_text_quality.py::TestLoaderNormalizesRadicalsAtLoadTime`
  （含"装载后全库正文零部首码位"）、`tests/knowledge/test_standards_matcher.py` 改锁
  `_extract_terms` 的正则边界（真实库归一后不再有"照抄标题也未必命中"的现象）。
- **Gate 3 复杂度门禁此前从未真正拦过提交（#94）**：`githooks/gate-3.sh` 从 lizard 的表格里
  找 "Warning cnt" 那一项计数，而汇总行以 `Total nloc` 开头、给显式文件参数时 lizard 连汇总块
  都不打印 ⇒ 计数恒 0 ⇒ 恒 PASS（实测 CCN 20/22/14 的文件仍打 PASSED，2026-10-25 之后的
  复杂度债因此无人拦）。现改为读 `lizard --csv` 的 CCN 列，并按裁定改为**真拦**：超阈值、
  lizard 不可用、CSV 不可解析都 `exit 1`；"读不到行"用阳性探针区分"输入无函数"（SKIP）与
  工具损坏（BLOCK）。判据：`tests/test_gate3_ccn_counting.py`（假 lizard 驱动真实的计数与
  分支，不依赖宿主装了哪一版）。同批更正 `docs/TECH_DEBT_PLAN.md` 与 `AGENTS.md` 中
  "Gate 3 有执行力 / 全局适配器一定赢"两处与实测不符的口径。
- **交付验收在缺 ref 时不再伪装成"断言失败"（#93）**：`verify_delivery.py` 进构建前
  先查 `OVERRIDE_REF` / `CARRIED_REF` / `ORACLE_REF` 三个 ref，缺任一条就在首行打印
  "缺少验收 ref，断言未执行（A1–A6 全未运行）"并列出缺失项，退出码 **3**（与断言
  失败的 2 分开）；`build_delivery_tree.py` 单独被调用时同样给结论而非
  `CalledProcessError` traceback。判据：
  `tests/scripts/test_verify_delivery_preflight.py`。
- **图片证据链路：端点/图床/视觉模型三处硬编码（#83）**：COS 端点此前是写死的
  示例域名，钉钉等任意 https markdown 图床的图片被静默丢弃，视觉模型名同样不可配。
  现改为 `RDEV_COS_ENDPOINT`（空则回退 `API_BASE_URL` 的 origin，两者都空时**不发
  请求**并在 `degradations` 写"未配置图片服务地址"）+ 任意 https 图床（仅限 https、
  拒绝回环/私网字面量、`Content-Type: image/*`、`MAX_IMAGE_BYTES` 上限、重定向后
  复查、`.part` 原子替换）+ `VISION_MODEL`（`fault-review-check` 的视觉席位随之读
  配置，模型不可路由会在自检阶段点名）。判据：
  `tests/analyzer/test_image_evidence_sources.py`、
  `tests/analyzer/test_image_evidence.py`、`tests/cli/test_review_check.py`。
- **单故障 HTML 的报告可读性（#82）**：390/768/1440/1920 四档宽度实测均无页面级
  横向滚动（`max-width: 1100px` + `margin: 0 auto` + `padding: clamp(16px, 4vw, 40px)`，
  补 viewport meta，SQL 表格套 `.table-wrap` 内部横滚；`segment.content` 不再
  `[:500]` 静默截断（markdown 同族一并修），commit/log/stack_trace/
  introduce_task_diff/image_evidence 改用 `<pre class="code">` 保留换行；顶部加
  章节锚点目录（`toc` 载荷由 `build_toc` 与模板 `{% if %}` 同源生成，杜绝死链）；
  阶段徽标改中文（成功/无素材/降级/失败）；空概要不再输出"概要:"；无命中提示从
  `.violation` 改中性 `.match-note`；Delphi / 结论域审计按 verdict 区分
  "撤销（误报）/ 撤销（证据不足）/ 保留"（markdown 同步）。
  判据：`tests/report/test_single_html_readability.py`、
  `tests/report/test_output_surface.py::TestSinglePayloadIsSingleSource`。
- **交付包带上合成冒烟样本 `sample_data/cache.db`（#78）**：`*.db` 是防真实缓存库
  泄漏的防御性模式，却把已入库的合成 fixture（假单号 900001+）一并挡在交付树外 ⇒
  发布分支 fresh checkout 跑 `tests/test_review_entry.py` 固定 2 条红。现加入
  `EXCLUDE_FILE_EXCEPTIONS` 放行，并登记 `MUST_INCLUDE`（A3 兜底：再被排除面吞掉
  即构建失败）；另加政策锁"`sample_data/` 的已跟踪文件不得被排除"。判据：
  `tests/scripts/test_delivery_policy_consistency.py::test_sample_data_tracked_files_are_delivered`。
- **自检补齐静态项：安装形态 / `.env` 解析 / 规范库 / 产物目录（#81）**：
  `fault-review-check` 此前只探网络端点，"装好了"与"能出一单"之间还有四处看不见的
  断层。新增 `install`（版本、editable 与否、三个 console script 是否在 PATH；只 WARN）、
  `env-file`（仓库根优先/当前目录次之解析出的实际 `.env`；未找到只 WARN）、
  `standards`（规范库条数，空库 FAIL——`fault-review` 本来就会拒绝出结论）、
  `output`（向 `./output/review` 真写一个探针文件再删除，不可写 FAIL）。
  判据：`tests/cli/test_review_check.py::TestStaticChecks`。
- **自检新增对话探测：`/v1/models` 里有不等于模型能对话（#77）**：`fault-review-check`
  此前只 `GET /v1/models`，网关对可见模型回 `503 route_policy_error
  no_eligible_route` 时仍全绿，随后 `fault-review` 必然失败。现对**实际生效**的每个
  对话席位（主分析 + 视觉读图 + 启用的两处复审，空 `model` 按继承主模型展开；同一
  `model+base_url` 只探一次）发一次 `max_tokens=1` 的 `chat/completions`，按
  401/403=凭据、404/503 route_policy=路由、5xx/网络=连通分类，失败行点名模型与用途。
- **自检与运行入口校验席位归属，默认只许本地部署渠道（#87）**：同一网关既有本地
  席位也有按量计费的商用渠道，而复盘会把故障原文/diff/截图发给模型；此前配成外部
  渠道无任何提示。现 `llm-seats` 查目录（`/api/user/models` 优先、`/v1/models` 回落）
  的 `owned_by`/`vendor`，覆盖主分析、视觉、两处复审（含代码默认值）与远端嵌入
  席位；外部渠道或无法判定（目录不可达/条目缺失/归属未声明）默认 FAIL。
  `REQUIRE_INTERNAL_MODEL=false` 为显式放行，`fault-review` 仍会审计并把
  "本次使用了外部渠道模型"写进产物 `degradations`；`INTERNAL_MODEL_OWNERS` 可覆盖
  本地归属标记。判据：`tests/analyzer/test_model_seats.py`、
  `tests/cli/test_review_check.py::TestLlmModelProbe/TestSeatOwnershipCheck`、
  `tests/test_review_entry.py::TestSeatPreflight`。
- **`--no-llm` 不再执行 Delphi 复审，降级文案与产物同口径（#76）**：入口按
  `delphi_was_skipped(..., use_llm=False)` 往 `degradations` 写"未执行"，而 pipeline 的
  `_get_delphi_reviewer` / `_get_conclusion_reviewer` 只判 `review.enabled` + key——`.env`
  配了 key 时 `--no-llm` 照样真跑复审（实测 276.6s vs 全链路 204.8s），产物
  `delphi_review` 非 null 而文案称 null。现 `use_llm` 下沉到执行侧两个工厂，且
  `--no-llm --delphi-review` 无论有无 key 都按互斥拒绝（退出码 2）。判据：
  `tests/analyzer/test_pipeline_delegation.py::TestNoLlmDisablesDelphiReviewers`、
  `tests/test_review_entry.py::...::test_no_llm_never_constructs_reviewers`（原缺陷复现条件：
  两处复审开 + 有 key，构造复审器即抛错）。
- **Delphi 评审专家模型默认改为继承主模型（#80）**：`ConclusionReviewConfig` /
  `DelphiReviewConfig` 的默认工厂曾写死 `local-deepseek-v4-flash` / `local-qwen3.8-flash`
  / `local-qwen3.8-27b`。换网关后专家调用全 404、复审静默兜底成 `diverged`——产物看上去
  "复核过、有分歧待人工"，实际一次复核都没发生。现默认 `model=""`（继承 `llm.model`），
  随包 `skill_profile.yaml` 不再依赖具体模型名；要多模型交叉评审需在自己的配置档显式填。
  判据：`tests/analyzer/test_conclusion_reviewer.py::TestConfigDefaults`、
  `tests/analyzer/test_delphi_reviewer.py::TestConfigDefaults`（默认空 + provider 实际模型）。
- **规范召回增加词面通道，同族强制条款不再被纯稠密 Top-8 挤掉（#88）**：真实并发故障里
  J000020（并发修改同一记录需加锁，强制级）余弦排 563/1036，同族 J000018/19/22 排 48/113/24，
  Top-8 一条都进不来，LLM 精排拿不到就不可能选中。根因是 1036 条的余弦压在
  0.8676~0.8946 窄带内 + 全局截断（清洗条款文本只换来 0.001 相似度/8 个名次）。
  现召回 = 稠密 Top-K ∪ 词面 BM25 Top-K（CJK 二字组 + 英文词，IDF 压低「使用/数据」
  这类通用词），RRF 按名次融合、去重后封顶 2×Top-K 送精排（8→16）；词面通道只决定
  "进不进候选"，`similarity` 仍是真实余弦。稠密失败/无 embedding 时仍走原有关键词
  降级路径（#56/#75 语义不变）。判据：`tests/knowledge/test_standards_recall_fusion.py`
  （稠密 Top-8 漏召回复现 / BM25+IDF / RRF 去重封顶 / similarity 语义 / 精排 prompt 可见性 /
  降级路径未被污染）+ 真实库词面排序回归。
- **不可信 diff 不再驱动分析（#84）**：`operType=modify` + 空 `latestContent` 的文件，
  其 diffContent 是"整文件删除"假事实。#52 只在展示层标注 `diff_unreliable`，假删除仍进入
  `diff_stats`、违规初筛与 LLM 根因（实测真实 3 插入 1 删除，产物记 -1573 行）。现由
  client 在数据层把这类文件的 diff 剔出 `commit.diff`（`CodeChange` 保留以说明原因），
  `diff_provenance` 新增 `diff_unreliable_files` 列出被排除文件；全部文件都被排除时登记
  `code_analysis.diff_unreliable` 降级并使该阶段 `degraded`，混合场景保持 `success`。
  判据：`tests/analyzer/test_diff_unreliable_excluded.py`（清单/真实分析器 diff_stats/
  pipeline 降级与 stage_status 三层）、`tests/api/test_diff_scope_and_fake_deletion.py`。
- **规范 J000020 文本损坏（#90）**：库内条目是 PDF 提取残骸——标题被硬换行切断（"要么在应"）、
  说明被拼进 `content` 且尾部带"版权所有 第 25/121 页"、夹着康熙部首码位（⼀/⽤/⻚），
  "冲突概率 <20% 用乐观锁、重试 ≥3 次"这段判据整段丢失。按登记的在线源重写 title/content；
  新增 `scripts/standards_text_quality.py`（页脚噪声/部首码位/截断标题识别，住在 `scripts/`
  因为它只在入库期被解析脚本调用），两个 parse 脚本落盘前打印告警（不阻断）——截断判据
  排除以「检查方式/查询方法/引用/启动参数」等独立块开头的正文，否则干净 markdown 分册会整批
  误报（实测 VUE 35/40、RN 42/48）；`standards_provenance.json` 重生成。判据：
  `tests/knowledge/test_standards_text_quality.py` + `gen_standards_provenance.py --check/--stability`。
- **api 测试缓存泄漏导致全量并行跑的偶发假红**：`tests/api/routes/test_clusters.py` 往模块级
  `_cluster_cache` 写畸形数据后不还原，同一 xdist worker 里后续命中 `GET /clusters` 的测试
  （`test_middleware*`）拿到 500。加 autouse fixture 逐测备份/还原；判据：`-n0` 下两文件同跑全绿。

## [0.12.2] - 2026-11-30

### Changed

- **迁移收尾发版**：把 v0.12.1 之后积压的提交一并纳入——Gate 3 真拦后的**全仓圈复杂度清零**
  （`src/`、`tests/`、`scripts/`）、`fault-review-check` 的对话探测与席位归属校验
  （#77/#81/#87）、规范召回词面 BM25 通道（#88）、单故障 HTML 可读性（#82）、
  图片链路三处硬编码收口（#83）、不可信 diff 剔除（#84）、规范库部首码位装载层归一（#90）、
  交付验收缺 ref 时退出码 3（#93）。逐条细节见上方 `[Unreleased]`。

### Fixed

- **测试隔离**：`--basetemp` 守卫新增"工作区根目录"拒绝档（2026-11-18 又扫出 8 个
  `tmp-pytest-*`、207 个夹具仓），夹具专用 `gitconfig-test` 挪到仓库根并经
  `GIT_CONFIG_GLOBAL` 注入。判据：`tests/test_pytest_basetemp_policy.py`。
- **Linux 上的 `mypy src/`**：`src/publish/runner.py` 的 `ctypes.windll` 取法改为
  `sys.modules`（`posix` stub 没有 `windll`，Windows stub 里它又是函数）。
- **`tests/ui/test_cluster_scatter_wiring.py` 的 AppTest 冷启动超时**：门禁 12 worker
  并行下偶发 `Timed out waiting for script to finish`；单独跑 3×、全 `tests/ui/` 目录 3×、
  xdist 子集均绿 ⇒ 判为并行争用而非装配回归，`default_timeout` 30 → 60s。
- **`tests/test_gate_alignment_cli.py` 的子进程解码跟随宿主 locale（本机 cp936）**：
  2026-11-30 全量并行跑两次，第二次在 `test_output_required_but_missing_must_fail` 判红，
  而同一命令连跑 3 次都是"报告已产出、rc=1"（应 skip）。`text=True` 不传 `encoding` 时
  按 `locale.getpreferredencoding()` 解码，xp-gate 的 stderr 含 node 告警 ⇒ 偶发
  `UnicodeDecodeError` 让 rc 既非 0 也非 1。现显式 `encoding="utf-8", errors="replace"`，
  与宿主 locale 解耦。
- **CI `test (3.10)`：`tests/test_packaging_contract.py` 与 `tests/publish/test_cli_compat.py`
  在模块头 `import tomllib`**——那是 3.11+ 标准库，3.10 上收集期即 `ModuleNotFoundError`
  （2026-11-30 CI 实测 2 处失败，与 PR #92 当时症状相同）。按本仓既定写法改为**函数内**
  `pytest.importorskip("tomllib")`（同 `tests/test_dependency_hygiene.py`）。双向实测：
  真实 Python 3.10.20 下 HEAD 版 2 处报 `No module named 'tomllib'`，修补后
  29 passed / 4 skipped。
- **xp-gate 0.40.0 下的两条契约锁**：`check-alignment` 的 runner 不在发布清单里，
  补丁脚本改判**引擎行为**（不可达 spec ⇒ BLOCKED 且理由带被拒路径），CLI 契约在
  上游缺陷形态（[xp-gate#894](https://github.com/boyingliu01/xp-gate/issues/894)）下显式 skip。
  逐条见上方 `[Unreleased]` Fixed。

## [0.12.1] - 2026-11-16

### Added — 可分发：wheel 构建脚本 + Windows 一键安装

- `scripts/build_wheel.py`：`pip wheel` 产出 wheel 并**自校验**——规范库 14 份
  `*_standards.json` 全部在包内 `src/data/standards/production/`、`entry_points.txt` 含
  `fault-review` 与 `fault-review-check`、METADATA 存在；打印路径/大小/sha256。
- `install/install.py` + `install.cmd`：一条命令建专用 venv（`%LOCALAPPDATA%\fault-review`）、
  装 wheel、写 `bin\fault-review.cmd` / `fault-review-check.cmd` shim、把 `bin` 追加到**
  当前用户** PATH。shim 不 `cd`，所以 `.env` 与 `output/` 仍落在调用者目录。
  PATH 通过注册表原始值（`winreg.QueryValueEx`，不展开 `%VAR%`）读、按原 value kind 写回，
  **不用 `setx`**（1024 字符静默截断且会把 `REG_EXPAND_SZ` 降级）。支持
  `--index-url` / `--find-links` / `--prefix` / `--no-path` / `--force`。
  `install.cmd` 只负责"找到 Python 3 → 转交 `install.py`"。
- `uninstall.cmd`（= `install.py uninstall`）：只删安装目录与该条 PATH；目标目录最后一级不是
  `fault-review` 时拒绝执行。
- `tests/test_packaging_contract.py`：锁 force-include 覆盖全部规范库、两个入口点、
  cmd 外壳形态、调用点不用 `shell=True`（AST 判据，注释不算）、PATH 读改写保留 value kind、
  shim 不 `cd`、卸载拒绝外来前缀，以及 PATH 合并/去重、版本门槛、wheel 选择等纯函数行为。
  > 安装器用 Python 而非 `.ps1`：本仓没有 Pester 测试，而 Gate 5 对任何 staged `.ps1`
  > 都要求 `coverage.xml`（缺则硬阻断），见 `.sprint-state/emergent-issues.md` A-17。

### Fixed

- **wheel 安装态的锁与审计默认目录**：`src/publish/runner.py` 原先默认
  `REPO_ROOT/output/publish-{locks,audit}`，而 wheel 安装下 `REPO_ROOT` 是 `site-packages`
  ⇒ 锁与审计会写进不可写/共享位置，产物却按 `--output-dir` 落在 cwd。现两者默认随
  `--output-dir` 同根，源码检出与安装态语义一致。判据：`tests/publish/test_default_roots.py`
  （把 `REPO_ROOT` 指向 site-packages 形态）+ 安装态实跑（审计落 cwd，site-packages 下无 `output/`）。

### Changed

- 安装文案改为真实渠道：本仓库**未发布到 PyPI**（实测 404、仓库 PRIVATE），
  `pip install fault-review-analyzer` 不再出现在 README / DEPLOYMENT / SKILL.md /
  安装指南 / 使用说明 / SKILL_DISTRIBUTION 里，统一指向"wheel 路径"或
  `install\install.cmd`。

## [0.12.0] - 2026-11-14

### Added — `fault-review publish`：把本地复盘结论回写研发云（默认 dry-run）

- 新增子命令 `fault-review publish <单号> --user-id <id> [--apply]`：**只在**国内
  dev/test/mgr 与国际 dev/test/mgr 六处结论都为空时写入；任一非空/已确认 ⇒ 零写并说明命中的源。
- **默认 dry-run**：只打印 `预览：…` 与 `提示：DEVCLOUD_WRITEBACK_ALLOW=…` 两行加正文，不发写请求。
- `--apply` 需双钥匙：`DEVCLOUD_WRITEBACK_ALLOW` 精确等于 `1`，且 CI 环境一律拒写；UNC/Windows
  网络卷目录拒绝写入。写前查权限、取单号级 O_EXCL 锁并在锁内重跑空判据，写只发一次、不重试。
- 审计落 `output/publish-audit/YYYY-MM.jsonl`（16 键白名单、服务端文本脱敏、北京时间分片）；
  锁与未确认标记落 `output/publish-locks/`。写超时/结果未知时建 `.uncertain` 阻断再次 `--apply`，
  按审计里的 `task_id`/`ts`/`conclusion_chars` 人工核对后在研发云页面删除。
- **既有用法不变**：`fault-review <单号>` 仍等价于 `fault-review review <单号>`；入口改为命令组，
  `fault-review --help` 现列出 `review` 与 `publish`。`publish` 不进 skill 分发面。
- 部署文档同步：默认 dry-run、双钥匙、共享卷/网络盘禁用 `--apply`、审计/锁目录、误写与
  `.uncertain` 处置；发布前自检 `python scripts/check_publish_lock_root.py`（锁目录与仓库根同 `st_dev`）。

## [0.11.2] - 2026-10-30

### 质量门禁 — xp-gate 0.32.1 全量核查：无不符合项，Gate 4 的 18 项 warning 登记为技术债

**背景**：xp-gate 升到 0.32.1（含本项目上报并已修的 #624 / #634）后，重新核对本仓对
全套质量门禁的符合度。结论：**阻断项全部通过，没有任何不符合项**，因此本轮**不做重构**。

**核查结果是可判假的，不是"看着绿"**：用一次真实提交跑完整 13 道门禁，落盘报告为
`.xp-gate/reports/pre-commit/2026-10-30-*.json`，`overall = 9/12 ran, 0 failed, score 10, verdict PARTIAL`
（PARTIAL 来自 3 项按设计 SKIP，见下表）。

| 门禁 | 状态 | 依据 |
|---|---|---|
| Gate 1 代码质量 | PASS | ruff / mypy 全绿 |
| Gate 2 重复代码 | PASS | 仅报告信息，不阻断 |
| Gate 3 复杂度 | PASS | **全仓 CCN>5 的函数数 = 0**（自筛明细表口径，非看 Warnings 区块） |
| Gate 4 Clean Code + SOLID | PASS（18 warning / 0 error） | 见下 |
| Gate 5 测试 + 覆盖率 | PASS | 2920 passed / 3 skipped / 92.71%（阈值 82%） |
| Gate 6 架构 + Boy Scout | SKIP | `architecture_not_configured`（本仓无架构配置） |
| Gate 7 IaC | SKIP | 无 IaC 文件 |
| Gate 8 密钥扫描 | PASS | 90 处 finding 全在基线内 |
| Gate 9 SAST / Gate 10 构建 | PASS / SKIP | 按语言与文件类型 |
| Gate 11 Sprint / Gate 12 文件卫生 / Gate 13 编译严格度 | PASS | — |

**Gate 4 的 18 项为什么登记而不是重构**：全部是 `severity: warning`、**0 个 error**，
而 `gate-4.sh` 只在 `ERROR_COUNT > 0` 时 BLOCKED。已用真实提交验证：改动含 warning 的文件
提交成功，报告记 `Gate 4: PASS (warnings: 2)`。**它们不构成"不符合质量要求"。**

清单（阈值：large-file 1150 行 / srp 15 方法 / many-exports 10 个）。行数一律取**门禁报告口径**
（`xp-gate principles --format json`；它比 `wc -l` 多 1，因计入末行，复现时勿混用）：

- **超大文件 4 个** — `src/analyzer/pipeline.py`（1983 行）、`src/report/generator.py`（1738）、
  `src/ui/streamlit_app.py`（1421）、`src/api/client.py`（1224）
- **超大类 7 个** — `CodeAnalysisHandler`（22 方法）、`ClusterHandler`（20）、`DuplicateDetector`（19）、
  `ConfigManager` / `RulesEngine`（各 18）、`APIClient`（17）、`CircuitBreaker`（16）
  ⚠️ `APIClient` 的真实方法数是 **52**（AST 实测），门禁报 17 是其统计口径只计部分方法 ——
  **门禁数字偏低，实际债更大**
- **导出过多 6 个** — `src/api/server_models.py`（23）、`src/core/models.py`（20）、
  `src/ui/review_data.py`（13）、`src/api/models.py` / `src/config/models.py` / `src/report/generator.py`（各 12）、
  `src/feedback/models.py`（11）。这类多数是**数据模型文件的合理聚合**，拆分收益有限

**为什么这次不顺手重构**：拆分 4 个 1700+ 行的文件与 7 个核心类属于架构级手术，
会牵连大量 import、测试与快照，风险和收益不成比例；而它们当前**不阻断任何提交**。
按"修问题、不加功能、不做无谓大改"的口径，登记为技术债，等有具体触发场景时再动。

### 上游反馈 — 新发现并上报 xp-gate #665

核查过程本身暴露了一个 xp-gate 的**报告可信度缺陷**，已提
[#665](https://github.com/boyingliu01/xp-gate/issues/665)：Gate 5 在子集运行（智能测试选择）下，
判定逻辑正确地豁免了全局覆盖率阈值，但落盘报告写成
`actual.coverage=28` 与 `thresholds.lines=82` 并列、`status=PASS`、`reason=""` ——
**数字自相矛盾且不记豁免原因**，读报告的人无法区分"真的只有 28% 却放行"和"子集运行按设计豁免"。
判定分支本身没问题（`PARTIAL_TEST_RUN=true` → 警告 + `return 0`；`=false` → BLOCKED，两种都实测过），
问题在豁免路径没把"这是豁免"交回报告层。

另在 [#658](https://github.com/boyingliu01/xp-gate/issues/658) 追加了 0.32.1 的实测证据：
`npm pack` 后 `tar -tzf | grep -c '^package/gates/'` = **0**，`files` 字段仍缺 `gates/`，
`python-health` / `test-layers` / `pbt` 三个 gate 在发布形态下依然不可用。并补充了第二个发现：
**即使模块能加载，`test-layers` 与 `pbt-detect` 的识别表也全是 JS/TS 专属**
（`.test.ts` / `.spec.ts`），对本仓 221 个 `tests/**/test_*.py` 恒定输出 `Tests: 0 total`，
且 `0/0` 直接印成 `100%` —— 与 #634 同类，属"没检查却算通过"。

## [0.11.1] - 2026-10-30

### 技术债 — CCN 看板修复 + 测试代码复杂度清零

**发现的量具缺陷（这才是真问题）**：`scripts/ccn_debt_report.py` 长期恒报"超标函数总数：0"，
而那个 0 看起来像"债务清光了"。三个独立缺陷叠加：

1. **口径错**：它只解析 lizard 的 `Warnings` 区块，而 **`-C 5` 根本不产生该区块**
   （lizard 1.21.3 实测：`-C 1/2/3/4` 有、`-C 5/6` 没有）。改为解析函数明细表并按 CCN 自筛。
2. **去重缺**：同一函数同时出现在明细表与 Warnings 区块时被算两次，债务虚高一倍。
   按 `(path, name, 起始行)` 去重。
3. **fail-open**：`scan()` 不看 `returncode`、丢 stderr，lizard 没装或崩了就静默返回 `[]`。
   改为抛 `LizardUnavailable` → `rc=2` + 明确报错。注意 **lizard 的 `rc=1` 表示"扫出了警告"，是正常结果**。

**测试代码复杂度清零**：修好口径后全仓实测 **40 个 CCN > 5 的函数**，其中
`scripts/` + `src/` 是 **0 个**、`tests/` 是 **38 个**（24 个文件，CCN 6~17）。
已全部重构降到阈值内（`tests/` 现为 0），断言与期望值一字未改；
改动前后全量测试**同为 2898 passed / 3 skipped、覆盖率 92.70%**。

**口径登记**：xp-gate 的 sprint 归档目录 `.sprint-state/`、`.sprint-history/` 不计入
技术债统计 —— 那里的 `.py` 是一次性验证脚本，被 `phase-outputs/*.md` 逐条引用作为
验收取证，删不得改不得。已加 3 条锁防止它们悄悄漏回默认扫描面。

**上报 xp-gate**：[#634](https://github.com/boyingliu01/xp-gate/issues/634) ——
Gate 3 的测试文件排除规则只认 `_test.py` / `__tests__/` / `*.test.*`，
认不出 pytest 默认的 `tests/test_*.py`，导致整个测试套件被按生产代码卡 CCN。
本文这一次清理正是被那个规则波及的结果。

**已在上游修复（0.32.1.0，2026-10-30）**：xp-gate 补了 `(^|/)(tests?)/` 目录锚点与
`(^|/)test_[^/]*\.py$` 文件名锚点，并同步了 `scripts/ccn-report.cjs` 的 `TEST_PATH`
（两处不一致会让基线写入面与门禁判定面漂移）。同一批还修了
[#624](https://github.com/boyingliu01/xp-gate/issues/624)（Gate 0 的
`[skip-version-check]` bypass 结构性失效 + `has_real_source` 算了不用）。
两个 issue 均已关闭。本机全局层仍是 0.31.4，需重新安装后才会生效。

### 交付面 — 参赛材料改为"携带面"进包（用户裁定）

**背景**：上一版按方案 A 重建交付树时，会删掉 gitea 交付仓里的 `docs/参赛材料/` 8 份。
用户明确要求**保留**，故重新裁定为方案 ②（原样保留 + 豁免残扫）。

- 新增 `delivery_policy.CARRIED_FROM_REMOTE` + `CARRIED_REF`，从**已发布的交付树**
  原样携带这 8 份进新交付树；`build_delivery_tree` 新增 `carried` action。
- 不复用 `OVERRIDE_FILES` 的原因：它绑定单一 ref，且对 no-op override fail-closed，
  而本批 8 份里有 4 份与主线同名文件内容相同，会被自己的守卫拦下。
- 内容源必须是 oracle 侧：主线同名的
  `核心代码提交包脱敏清单.md`、`AI复盘与产品线复盘结论对比分析报告.md` **含真实单号**；
  oracle 那份已脱敏。
- 这 8 份实测有 28 处残扫命中（`研发云`×8、`iwhalecloud`×2、`Singtel`×1，其余同值重复）。
  构建器原本因 content 是 blob sha 而跳过残扫，现改为**读出真实内容扫一遍**，
  再靠 `RESIDUAL_ALLOWLIST` 按 (路径, 规则名, 值) 三元组逐条精确豁免。
  签发理由与边界写在 `delivery_policy` 的豁免块与 `docs/研发云集成改造方案.md` 的 D-R3。

### 修复 — oracle 自指与账本误判（都是我上一轮引入的）

- **oracle 自指**：`ORACLE_REF` 是随 runbook 第 2 步移动的分支，上一轮被移到了自己的
  产物 `dbfb4a9`，于是下次构建的"oracle"成了上一次构建自己 —— 实测 `diff 0`，
  A1 把 `INTENTIONAL_DIFF` 里 148 条**全部判成"陈旧应清理"**，而一条都没失效。
  新增 `ORACLE_PINNED_REF`（钉住的 tag）**只给携带面用**；账本前提校验仍用
  `ORACLE_REF`（那三个面的语义就是"当前 oracle"）。
- **误销一条账**：修上条时先把账本校验挂到了钉住快照上，
  `.dev-workflow/config.yml` 因此被判"不在 oracle 树里"而销账 —— 错在用**发布快照**
  回答**当前 oracle** 的问题：该路径在 `dd9e06c` 里存在（blob `8a5d3c8`），
  只是从没进过已发布的 `c134fa6`。A2 报 `意外缺失` 才顶出错误，已恢复登记。
- **A3 覆盖不到携带面**：携带文件主线无对等物，A1/A2 都不会报它们丢失。
  已把 `CARRIED_FROM_REMOTE` 并进 A3 与构建器的完整性断言。
- 新增 5 条测试锁（`test_delivery_policy_consistency.py`），目的都是让"豁免"不能被
  悄悄扩大：携带路径不得被排除/改名、只允许 `docs/` 前缀、豁免只能指向参与构建或
  在 git 索引里的路径、豁免三元组必须有名字和值、主线改名后不得与携带面撞车。

### 适配 — xp-gate 0.31.1 → 0.31.2

xp-gate 升级后 4 个契约测试转红，逐条查证后**全是上游修好、我们该收手**：
三条补丁删除或收窄，两条测试判据按上游新实现重写。

- **#570 上游已修**：判不出覆盖率时现在 `return 1` 阻断（`coverage-total.sh` L91-106）。
  ⇒ 删除 `_COVERAGE_CANNOT_DETERMINE_*` 补丁。
- **文案读真实阈值上游已修**：三处文案都改成 `${COVERAGE_THRESHOLD:-80}`。
  ⇒ 删除 `_COVERAGE_MESSAGE_*` 补丁。
- **#577 上游已修**：`lib/prepush-score.py` 新增 `if len(ran) * 2 <= total: return None`。
  ⇒ 按 xfail 标记自身的训示移除标记（摘除说明写在用例 docstring 里），断言原样保留。
- **#597 上游已改实现**：Python 主体从 `<<PY` heredoc 改成临时文件。
  ⇒ heredoc 用例改为"没有 heredoc 则通过、有则仍查命令替换"，且**先剥注释**再找
  （0.31.2 把 `python3 - <<PY` 写在了注释里描述修复历史，我第一版修订没剥就被自己坑了）。
- **`_COVERAGE_TOOL_GUARD` 仍必要**：上游 0.31.2 在 `command -v coverage` 失败时
  **依然只警告然后 `return 0`**。缺工具 ≠ 判据不适用，这条继续由本仓补丁兜住。
- **自校验判据按上游新结构重写**：`_prepush_problems` 原按 `'gates_total': len(_gates)`
  判"真的算了"，但 0.31.2 把评分抽到 scorer，该字面量不存在 ⇒ 校验**恒假**，
  上游越改越对反而报错。改为结构判据：汇总数字不得是数字字面量，且必须
  "自算或交给 scorer 二者其一"。`_coverage_total_problems` 同类修正。
- **`GATE5_FAIL_CLOSED_MARKER` 两次踩坑记档**：不能再钉在我们自己补丁的文案上
  （0.31.2 补丁删了，marker 恒不命中，把"上游修好了"报成"上游回退了"）。
  现钉在上游 #570 那句独有说明 `No .coverage / coverage report was produced`。

### 验证

```
build_delivery_tree.py → tree 1f98a5d, files 679, rc 0
                         (equal 366, diff 148, T'-only 165, oracle-only 1)
verify_delivery.py     → A1–A6 全 ✓, exit 0, "M1.2 验收：全部断言通过"
test_xp_gate_hook_contracts.py → 16 passed
test_delivery_policy_consistency.py → 23 passed（原 18 + 新增 5）
patch_xp_gate_hooks.py --check → rc 0（4 个目标全部就位）
```

## [0.11.0] - 2026-10-25

### 发版说明 — 项目质量门禁全量达标

本项目此前存在的**全部**技术债与质量门禁偏差已清零。这是一个**纯质量版本**：
不新增特性、不改业务流程，所有变更都保持行为等价（逐文件差分对跑验证）。

### 核心成果

> 起点数字是**本次发版时实测复现**的：把起始基线提交 `d24e9e5`（技术债清理计划立项那个
> 提交）`git archive` 到临时目录，用当前版 `ccn_debt_report.py` 重新扫描。三种扫描面的
> 实测结果都列出，避免"起点"在不同口径下各说各话。

| 扫描面 | 起点（`d24e9e5` 实测） | 现在 |
|---|---|---|
| **默认面 `scripts` + `src`**（报告脚本的默认 target） | **318 个超标函数 / 103 个文件 / 超额量 1989** | **0 / 0 / 0** |
| 加 `tests/` | 369 个 / 131 个文件 / 2120 | **0 / 0 / 0** |
| 整棵树（含 `.sprint-history/`） | 370 个 / 132 个文件 / 2126 | **0 / 0 / 0** |

其中起点按目录拆（默认面）：`src` **204 个函数 / 64 个文件**，`scripts` **114 个 / 39 个**。

| 其他指标 | 起点 | 现在 |
|---|---|---|
| 项目 open issue | 1（#75） | **0** |
| `verify_delivery.py`（A1–A6 交付验收） | **红**（exit 2） | **绿**（exit 0） |
| 测试 | 2885 passed | **2885 passed / 3 skipped / 1 xfailed** |
| 覆盖率（`--cov=src`，阈值 82%） | 92.70% | **92.70%（持平，未下降）** |

**CCN 债务共清理 103 个文件 / 318 个函数**（默认面口径：`src` 64 个文件 + `scripts`
39 个文件），分 47 个批次完成，每批单独提交推送，全部通过 ruff / mypy / pytest /
xp-gate 12 道门禁。

### 行为等价性验证方法

`scripts/` 目录**零测试覆盖**，所以每一批重构都用**差分对跑**取证：把旧版（`git stash`）
与新版在同一份输入上各跑一遍，逐行比对输出。手段按产物形态选择：

| 产物形态 | 比对方式 |
|---|---|
| 控制台输出 | 逐行位置比对（时间戳/临时路径归一化） |
| `output/` 整目录 | `manifest.tsv` + 文件清单 + 字节数 |
| xlsx | 逐单元格 value / `font.bold` / `fill.fgColor` / `alignment.wrap_text` / 列宽 / 冻结窗格 / 自动筛选 |
| JSON 落盘 | 规范化文本 + **键顺序**（`list(d.keys())`，因为 dict 比较忽略顺序） |
| SQLite | `journal_mode` + `sqlite_master` 全量 schema + 逐行记录 + 无 `-wal`/`-shm` 边车 |
| 单个文件 | `sha256` |
| 解析器/页面级 | 全序列摘要 + 合成损坏输入 |

证据规模示例：`generate_report.py` **2780 行**逐位一致、`check_secret_tool_consistency.py`
**711 行**逐位一致、`strict_check.py` **314 行**逐位一致。

### 顺带修掉的真实缺陷（`P0-3`）

`verify_delivery.py` 长期失败，根因是 10 个真实单号**早就在交付面内**但 `TICKET_MAP`
漏登记（4 个在 `CHANGELOG.md` 作为示例引用、6 个在规范文档作为"规范来源：安全治理单/故障单"
引用），另有重构造成的 118 个交付面差异未登记进 `INTENTIONAL_DIFF`。已按仓库既有惯例
（逐条注明出处与裁定理由）补齐，交付验收 A1–A6 全绿。

### 记录下来的复用经验

`CHANGELOG.md` 各批次与 `docs/TECH_DEBT_PLAN.md` 的「经验」小节沉淀了这批工作中反复踩到的
坑，其中最有代表性的几条：

- **`**dict` 展开会改变 JSON 落盘字段顺序** —— 字段集合一样 ≠ 落盘内容一样。
- **"抽函数"本身不降 CCN** —— 只有把*判断*搬走才降分；相邻的 `is None` 守卫要**合并成单点入口**。
- **`sum(1 for x in xs if cond)` 占 2 分** —— 改成 `sum(not x for x in xs)` 零决策点。
- **`or 默认值` 连写 N 次就是 N 分 CCN** —— 抽成泛型 `_or_default` 后每处只剩一次调用。
- **带时间戳的产物，对跑时每个场景必须用干净目录**（`copytree` 到 `work/<scene>`）。
- **"门禁全绿" ≠ "无超标函数"** —— Gate 3 只扫 `CHANGED_FILES`，未改动文件永不进扫描面。
- **替换脚本先长后短** —— 短 anchor 是长 anchor 的子串时，先替换短的会让长的匹配不上。
- **跨行 f-string 拼接要核对中间的空格** —— 肉眼不可靠，应 eval 两版表达式比渲染结果。

### 已知仍存在的项（不在本项目范围内）

xp-gate 上游自身有 26 个 open issue（#570–#594），本地均已打补丁或显式绕过，并已在
上游登记。详见 `docs/TECH_DEBT_PLAN.md`。

## [0.10.55] - 2026-10-25

### Fixed — `P0-3`：`verify_delivery.py` 从红转绿（`TICKET_MAP` 补登 10 个真实单号）

`python scripts/verify_delivery.py` 此前长期失败（`构建/自检失败（exit 2）`），
`build_delivery_tree` 自检报 **54 条 "未知真实单号"**。这条债在批次 43 首次实测确认，
且**改动前的 HEAD 同样红**，与重构无关，因此一直单列在 `docs/TECH_DEBT_PLAN.md` 的 `P0-3`。

**根因**：10 个真实单号**早就在交付面内**（它们出现在会被打进交付树的文件正文里），
但 `delivery_policy.TICKET_MAP` 漏收 ⇒ `scan_unknown_tickets` 与残扫都按 fail-closed
判红。分两类：

| 出处 | 单号 | 语义 |
|------|------|------|
| `CHANGELOG.md` | `11834534`、`11874684`、`11927203`、`11948713` | 历史重构记录里"被引用作示例"的单号（如"兼容 CJK 相邻（如 `\"同11834534\"`）"、"多出来的那一对是 `(11927203, 11948713)`"） |
| `data/standards/online-source/docs/*.md` | `11537913`、`11546904`、`11547236`、`11537910`、`11109465`、`11511020` | 规范文档里的"规范来源：安全治理单/故障单 xxx"引用（gomo app 安全治理系列、V9 数字签名 JS 加固、PERF-001 防止前端重复提交） |

**修法**：按空闲槽位补进 `TICKET_MAP`（`90000019`、`90000031`、`90000032`、`90000040`–`90000046`），
并在每个值旁注明出处文件与语义——这正是该表原有的登记惯例（"无 oracle 证据的新增分配"
也要写明来源）。

### 三条测试锁仍然全绿

`TICKET_MAP` 是手工登记表，但有四条判据锁着，补登时必须同时满足：

| 判据 | 本次为何通过 |
|------|-------------|
| 键值**位数相等**（改写会改变字段宽度） | 10 个真实号都是 8 位，分配到的槽位也都是 8 位 `900000NN` |
| 键**不互为前缀**（改写顺序会变得不确定） | 新增键全是 `11xxxxxxx`，两两不同长等长，无前缀关系 |
| 合成号**不得再被映射**（自我改写） | `90000019`/`31`/`32`/`40`–`46` 都不在键集合里 |
| **槽位共用**必须显式声明 | 10 个槽位各只被一个真实号占用，`SHARED_SYNTHETIC_SLOTS` 无需改动 |

另外 `TICKET_KEYS_UNSCANNED`（残扫正则 `11[0-9]{6}` 盖不到的键）也无需改动：
新增键全部是 11 前缀的 8 位形态，**都在**残扫覆盖范围内。

### 验证

- `pytest tests/scripts/test_delivery_policy_consistency.py` → **18 passed**
- `build_delivery_tree` 单独跑 → **0 条 ERROR**，`files: 671`，`rc: 0`
- `python scripts/verify_delivery.py` → **A1–A6 全 ✓，exit 0**

### Fixed — `INTENTIONAL_DIFF` 登记本轮重构的 118 个差异（A1 双向判据）

修好 `TICKET_MAP` 后 `build_delivery_tree` 转绿（`rc: 0`），但 `verify_delivery` 的 **A1**
立刻报红 118 条"清单外 blob 不等"——因为 A1 是**双向**判据：`T'∩oracle` 中 blob 不等者
必须**恰好等于** `INTENTIONAL_DIFF`（清单外有不等 = FAIL；清单内已回等/消失 = 陈旧 = 也 FAIL）。

这 118 个文件正是本轮 CCN 技术债清理工程（`git log 1cbf917..5aea288`，331→0 超标函数）
改过的全部文件：`src/` 76 个、`tests/` 22 个、`scripts/` 20 个，加上 `CHANGELOG.md`、
`pyproject.toml`、`docs/ROADMAP.md`、`githooks/gate-{3,4,7,9}.sh` 等。

按仓内既有的登记惯例（`delivery_policy.py:449-452` 明确写了"master 演进产生新差异时，
先把该路径**连同理由**加进本清单并回写方案文档"）追加，裁定写明：

> **T' 随包取主线新版。** 理由：这些文件全部是行为等价重构（每个文件都有逐位一致的
> 差分对跑证据，记录在各批次 CHANGELOG 段），交付物应当拿到新代码；敏感面由构建器
> 残扫兜底（本轮残扫 0 命中，`build_delivery_tree rc=0`）。

`INTENTIONAL_DIFF`：**30 → 148**。与存量 30 条**零重叠**（实测交集为空），即纯追加。

### 踩坑记录：先分清"漏登记"和"正则漏"

这条债最省事的误判是"交付树的脱敏正则漏了这两类输入"。核实后发现**不是**：
`scan_unknown_tickets` 用的就是 `11[0-9]{6}`，这 10 个号全都匹配得上，构建器**正确地**
把它们当成了真实单号并 fail-closed 拦下——失败是设计意图，错的是登记表。

⇒ 看到 "未知真实单号" 时，先分清是**登记表缺条目**还是**正则缺形态**。判据：
号本身在不在 `TICKET_MAP` 的键里、以及它在正文里是"数据"还是"引用"。
本例全是"引用"（举例、规范来源），所以正确做法是给它们占位号，而不是放宽正则。

### 踩坑记录：`gen_secrets_baseline` 的"裸 hex 过滤"与 pre-commit hook 口径不一致

给 `delivery_policy.py` 加完 128 行后，Gate 8 突然报：

```
Secret Type: Hex High Entropy String
Location:    scripts/delivery_policy.py:186
```

第 186 行是 `"pinned_blob": "41863c4d...d7f3"` —— 一个 **git blob sha**，不是凭据。
它从 `1a048b6`（该文件诞生时）起就一直在，之前从没报过；这次因为文件被改动、整文件
重新扫描才浮出来。

**根因是一处口径不一致**：

- `scripts/gen_secrets_baseline.py` 有 `_is_bare_hex_fingerprint` / `_drop_bare_hex_fingerprints`：
  凡是"高熵类型 + 该行没有凭据关键字上下文"的 finding，**生成与 `--check` 两侧都丢弃**；
- 但 pre-commit 跑的是 `detect-secrets-hook`，**不认那层过滤**，要求基线里必须有这条。

所以重新生成基线之后仍然红——这不是"忘了 git add"，而是两边规则不同。

**修法**：给该行加 `# pragma: allowlist secret`（门禁自己提示的标准方案），并写清为什么：

```python
# 内容寻址的 git blob sha（40 位十六进制），不是凭据。
# detect-secrets 的 HexHighEntropyString 会把它当高熵 hex —— 显式 allowlist，
# 因为 gen_secrets_baseline 的"裸 hex 过滤"只在生成/核对侧生效，
# 而 pre-commit 的 detect-secrets-hook 不认那层过滤（两边口径必须靠本注释对齐）。
"pinned_blob": "41863c4d...d7f3",  # pragma: allowlist secret
```

⚠️ 注意这不是"放宽门禁"：allowlist 只作用于**这一行**，且理由写在旁边可复核。

**顺带发现的规律**：`.secrets.baseline` 记录的是 **行号**。任何给已有文件插入/删除行的
改动都会让该文件的历史 finding 行号漂移，于是下一次提交时整文件重扫 → 报"不在基线"。
所以改完这类文件后**必须**重新 `python scripts/gen_secrets_baseline.py` 并 `git add`。
本轮最终基线与实际行号已核对对齐（`delivery_policy.py` → line 243）。

## [0.10.54] - 2026-10-25

### Changed — 🎉 `scripts/` 技术债清零：**全项目 CCN 超标函数 331 → 0**

批次 46，`scripts/` 最后 6 个文件、8 个超标函数（超额量 18）全部归零。

| 文件 | 原超标函数 | 超额 | 拆分方式 |
|------|-----------|------|----------|
| `run_sample_parallel.py` | `run_all` **10** | 5 | 抽 `_or_default`/`_has_code_change`/`_record_head`/`_record_tail`/`_record`/`_pipeline_config` |
| `rerun_deep_analysis.py` | `_rerun_one` 9、`load_task_from_cache` 6 | 5 | 前者抽 `_load_old`/`_print_review`；后者抽 `_db_path`/`_query_data` |
| `rerun_improvements.py` | `main` 8 | 3 | 抽 `_Tally` 类 + `_write_record`/`_rerun_one`/`_print_summary`/`_require_files` |
| `strict_check.py` | `main` 7 | 2 | 抽 `CHECKS` 表 + `_run_all_checks`/`_print_summary`；`sum(1 for r in ... if ...)` 改 `sum(not r for r in ...)` |
| `run_deep_analysis.py` | `_pending_urids` 6、`main` 6 | 2 | 前者抽 `_is_pending`；后者抽 `_parse_force`/`_print_errors` |
| `gen_sample_fixtures.py` | `generate` 6 | 1 | 三段重复的"删 SQLite 边车"合并为 `_sidecars`/`_unlink_if_exists` |

**全项目最终状态（`python scripts/ccn_debt_report.py` 全量扫描）**：

```
超标函数总数：0    涉及文件：0
其中有测试保护的：0 个文件    无测试：0 个文件
累计超标量：0（CCN 总和 0，阈值总和 0）
```

起点是 **331 个超标函数 / 112 个文件 / 累计超额量 417**；现在是 **0 / 0 / 0**。
`src/`、`tests/`、`scripts/` 三个目录全部清零。

### 行为等价性证据

- **`run_sample_parallel.py`（40 行逐位一致）**：`run_all` 3 种场景，每种都打印
  `PipelineConfig` 的**全部字段值**（尤其 `max_concurrency=3`）、上下文进入/退出标志、
  透传给 `run_batch` 的 urids，以及返回记录的**键顺序**（12 个字段依次比对）。
- **`rerun_deep_analysis.py`（151 行逐位一致）**：`load_task_from_cache` 覆盖 3 组候选路径
  （只有 `data/cache/cache.db` / 只有 `data/cache.db` / 两者都有取第一个 / 都没有）
  × 5 个 task_id + `data` 非法 JSON；`_rerun_one` 7 种场景（缓存缺失 / progress 不存在 /
  新结论为空保留旧数据 / LLM 抛异常 / 有旧结论 / 命中高风险词 / 未命中 / 旧结论为 `{}`），
  比对待写回 progress 文件与备份文件的规范化内容。
- **`rerun_improvements.py`（38 行逐位一致）**：5 种目录形态（无 root_causes / 无
  improvements / 有单内重复 / 多单混合 / 空目录触发 `SystemExit(1)`），比对 stdout +
  stderr + 全目录落盘内容（含改名后的备份目录与 `improvements_deduped_at`）。
- **`strict_check.py`（314 行逐位一致）**：假 `subprocess.run` 驱动 5 种返回码组合
  （全绿 / 首个红 / 末个红 / 全红 / 混合且无输出），逐条比对 5 个命令的**完整 argv**
  （含 ruff 严格检查那串 28 条 ignore 规则）、打印的标题/命令/STDOUT/STDERR/返回码，
  以及汇总通过数与进程退出码。
- **`gen_sample_fixtures.py`（118 行逐位一致）**：3 组样本（默认 3 单 / 单笔 / 900001-900002
  重复对）+ `main()` 全流程，比对产物文件清单、progress/all_urids 的规范化 JSON、
  `cache.db` 的 `journal_mode`、`sqlite_master` 全量 schema、每条 `(task_id, data)` 记录，
  以及**无 `-wal`/`-shm` 边车残留**；另含"同目录重跑一次产物仍一致"的幂等性检查。
- **`run_deep_analysis.py`**：汇总行是跨行 f-string 拼接（`f"... 空 {x}, "` + `f"错误 {y}..."`），
  单独写了渲染核对脚本，把两版 f-string 各自 eval 后比对，结果逐字符一致
  （`'\n完成 3 起: 成功 2, 空 1, 错误 0，耗时 13s'`）。

### 踩坑记录

**1. 替换顺序错了会让后一处 anchor 匹配不上。**
`gen_sample_fixtures.py` 里三段一模一样的"删边车"循环，其中第一段的文本是第二段的**子串**。
我先替换了 `_remove_db_and_sidecars` 里那段（含 `cache_db.name` 的更短版本），再把
`generate` 里那段替换成调用——结果第一次替换把第二处的待匹配文本也改掉了。
正确做法：**先替换更长/更具体的文本，再替换短的**；或给每处 anchor 加足够的上下文。

**2. 跨行 f-string 拼接必须核对中间的空格。**
把一行超长的 print 拆成两行相邻 f-string：
`f"... 空 {s['empty']}, "` + `f"错误 {s['error']}..."`。
Python 自动拼接字符串字面量，所以 `", "` 末尾那个空格决定了渲染结果。
肉眼核对不可靠，我另写了脚本把旧版源码里的 f-string 和新版两行拼起来的表达式分别
`eval`，再比字符串——一次就确认了相等。

**3. `sum(1 for r in xs if r == 0)` 是 2 分 CCN，不是 0 分。**
`strict_check._print_summary` 里两个这样的生成器（一个 `if` 各算 1 分）+ `all(...)` 一个
生成器，合起来 7 分。改成：

```python
passed = sum(not r for r in results)   # bool 求和，无 filter
failed = len(results) - passed
```

零决策点，而且比原来更直白。（注意：`sum(bool for x in xs)` 里 `bool` 是表达式不是判断，
不算 CCN。）

## [0.10.53] - 2026-10-25

### Changed — `scripts/` 技术债清理（批次 45）：三个脚本 CCN 归零

| 文件 | 原超标函数 | 超额 | 拆分方式 |
|------|-----------|------|----------|
| `resolve_cos_images.py` | 2（`download_images` **11**、`main` 10） | 11 | `download_images` 拆 `_load_progress`/`_cached_entry`/`_collect_refs`/`_collect_tasks`/`_download_one`/`_write_manifests`；`main` 拆 `_urids_with_refs`/`_parse_args`/`_count_ok` |
| `run_sample_analysis.py` | 2（`_load_existing_results` 10、`run_one` 9） | 9 | 前者拆 `_is_done`/`_absorb`/`_read_json`/`_load_progress_files`/`_load_batch_files`；后者拆 `_has_code_change`/`_record`（+`_or_default`/`_record_lists`/`_record_tail`） |
| `generate_image_evidence.py` | 2（`main` 10、`generate_one` 7） | 7 | `generate_one` 拆 `_read_progress`/`_has_cache`/`_extract`；`main` 拆 `_urids_with_refs`/`_parse_args`/`_run_batches` |

### 行为等价性证据

- **`resolve_cos_images.py`（128 行逐位一致）**：`download_images` 10 种场景（全部新下载 /
  含 404 / 含网络异常 / progress 缺失 / progress 损坏 / 无占位符 / 全已缓存 / 部分缓存 /
  零字节缓存 / 多单混合），每种都对比 results 字典 + 控制台 + 落盘目录（图片字节数 +
  `manifest.json` 内容）；`main` 4 种场景。
- **`run_sample_analysis.py`（28 行逐位一致）**：`_load_existing_results` 5 种目录形态
  （空 / progress 混合成败 / 批量覆盖同 urId / 批量 `results` 为空+缺失+损坏+非 dict /
  两个批量文件后读覆盖前读）；`run_one` 10 种 `PipelineResult` 形态，**并显式断言落盘
  字典的键顺序**。
- **`generate_image_evidence.py`（65 行逐位一致）**：`generate_one` 8 种场景（含
  **"有缓存且无占位符时必须走缓存分支返回 True"** 这条顺序语义），并记录 extractor
  调用次数；`main` 4 种场景（含 25 个单子触发分批），用 loguru sink 捕获全部日志验证
  分批进度打点。

### 踩坑记录

**1. `**dict` 展开会改变 JSON 落盘字段顺序——这是一处真实的可观测差异。**
`_record` 原本 12 个字段按固定顺序写入。我第一版把 `labels`/`root_causes`/`violations`/
`improvements`/`standard_matches` 五个 `or []` 合成一个 `_record_lists` 并用 `**` 展开，
结果 `code_change_analysis` 从中间跑到了末尾——**JSON 文件的键顺序变了**。

改成两段：`_record_lists`（前 3 个）→ 字面量 `code_change_analysis` → `_record_tail`
（后 2 个），才保住原顺序。并在文档字符串里把完整键序列写下来，供后人核对。

⇒ **任何 `**` 展开都要核对插入位置**；"字段集合一样"不等于"落盘内容一样"。

**2. 连写 7 次 `or 默认值` 就是 7 分 CCN。**
`_record` 里每个字段都写 `result.x or []`，7 个字段直接吃掉 7 分。抽成一个泛型辅助
`_or_default(value: _T | None, default: _T) -> _T` 之后，每个字段只剩一次调用（不占分）。

这是"抽出去就减分"的正面例子。对比批次 41 的 `_classify`：那里的两个相邻 `if x is None`
必须**合并成一个单点入口**才减分，单纯外移不减分——差别在于「判断」有没有跟着搬走。

**3. 用 `functools.partial` 而不是 `lambda` 传额外参数。**
`download_images` 里 `_download` 原本是内嵌闭包（直接读外层 `timeout`）。抽成模块级
`_download_one(task, timeout)` 后，`pool.map` 需要绑定 `timeout`——`lambda` 会触发
ruff `E731`，`functools.partial` 不会，且调用协议一致（同样只接收一个 task 参数）。

**4. mypy 的 `object` 返回值会污染整条链。**
`_or_default(value: object, default: object) -> object` 让 `task_data` 变成 `object`，
下游 `.get()` 全部 `attr-defined` 报错。换成 `TypeVar` 才修好：

```python
_T = TypeVar("_T")

def _or_default(value: _T | None, default: _T) -> _T:
    return value or default
```

## [0.10.52] - 2026-10-25

### Changed — `scripts/` 技术债清理（批次 44）：两个脚本 CCN 归零

| 文件 | 原超标函数 | 超额 | 拆分方式 |
|------|-----------|------|----------|
| `reanalyze_with_images.py` | 3（`main` **13**、`_parse_llm_json` 7、`reanalyze_one` 7） | 13 | `_parse_llm_json` 拆 `_strip_fence`/`_strip_fence_lines`；`reanalyze_one` 拆 `_load_inputs`/`_build_prompt`/`_ask_llm`/`_save_merged`；`main` 拆 `_urids_with_evidence`/`_resolve_urids`/`_run_all`/`_write_batch_summary` |
| `fetch_standards_online.py` | 3（`main` 9、`walk` 8、`_load_token` 7） | 9 | `_load_token` 拆 `_token_from_env`/`_token_from_file`；`walk` 拆 `_walk_title`/`_walk_doc`/`_walk_other` + `_SKIP_TYPES`；`main` 拆 `_load_tree`/`_fetch_one`/`_pull_doc`/`_write_meta`/`_write_index` |

### 行为等价性证据

- **`reanalyze_with_images.py`（219 行逐位一致）**：`_parse_llm_json` 13 种输入
  （纯 JSON / 前后空格 / ```` ```json ```` 包裹 / ```` ``` ```` 裸围栏 / 只有开头围栏 /
  **只有结尾围栏（原实现不剥，必须照样报错）** / 单行 ```` ``` ```` / 空围栏 /
  三连围栏 / `[]` 非对象 / `"str"` 非对象 / 非法 JSON / 空串）；
  `reanalyze_one` 14 种场景（progress 缺失 / 无证据 / 证据损坏 / progress 损坏 /
  证据文本为空 / 正常 / 围栏包裹 / LLM 抛异常 / LLM 返回空白 / LLM 返回空串 /
  非法 JSON / JSON 非对象 / 缺字段 / 只有 labels）；
  `main` 7 种场景（无参数 / LLM 未配置 / 指定单子 / 多个单子 / 单子缺失 /
  非数字参数 / `all`）。落盘产物（progress + reanalysis_backup + 批量汇总）逐个比对。
- **`fetch_standards_online.py`（130 行逐位一致）**：`_load_token` 9 种输入
  （env 有值 / env 全空白 / env 空串 / env 缺失 + `.env` 有值 / `.env` 首个值为空取第二个 /
  `.env` 全空 / 无 `.env` / `.env` 无该键 / env 与文件都有时取 env）；
  `walk` 4 组树（11 节点混合嵌套，含 **DRAFT/README 即使带 children 也必须跳过**、
  TITLE children 为 None、UNKNOWN 空/None/缺失 children、DOC 无 name）；
  `main` 6 种场景（本地目录树 / 需拉目录树 / 跳过已存在 / `--force` 重拉 /
  部分 http 失败 / 全部失败）。落盘产物（docs/*.md + *.meta.json + docs_index.json）
  与 sleep 调用次数逐个比对。

### 踩坑记录

**1. `_merge_record` 算两次会写出两份不同内容。** 我第一版把 `merged = _merge_record(rec, new)`
写在了 `reanalyze_one` 和 `_save_merged` 两处。`_merge_record` 里带 `datetime.now()`，
两次调用会得到**不同的** `reanalysis_time`——落盘一份、打印里报另一份的时间，而且肉眼极难发现
（同一秒内跑通常相同）。改成只算一次、把 `merged` 传进 `_save_merged`。

**2. 备份文件名只精确到秒，同秒内两次写会互相覆盖——这在测试脚手架里表现为"新旧版本不一样"。**
`reanalyze_one` 和 `main` 都对 `progress_8` 做过重分析，两次的备份文件名都是
`progress_8_<同秒>.json`，后写的覆盖前写的。于是 OLD 和 NEW 的 `reanalysis_backup/`
目录内容不一致，看起来像行为变了。实际是**测试脚手架的目录复用问题**：改成每个场景独立目录。
⇒ 带 `%Y%m%d_%H%M%S` 时间戳的产物，对跑时**每个场景必须用干净目录**，否则同秒碰撞。

**3. `elapsed_sec` 是墙钟，必须归一化。** 它是 `time.time() - start`，每次跑都不同。
最初我试图用正则匹配 `"elapsed_sec": [0-9.e-]+`，但输出经过了 `repr()`，引号变成了
`\"`，正则失配。改成 `elapsed_sec[^:]*: [0-9.e+-]+` 才稳定匹配。
⇒ **对跑输出经过 `repr()` 时，所有正则都要考虑引号被转义。**

**4. PowerShell 里往 `.py` 内容塞 `\n` 会变成字面量。** `Get-Content -Raw` + `.Replace()`
里写 `"...\n..."` 时，PowerShell 双引号内 `\n` 不是换行而是反斜杠加 n，直接写进文件导致
`SyntaxError: unexpected character after line continuation character`。
⇒ 生成 Python 代码一律用 `write`/`edit` 工具，不要用 PowerShell 字符串拼接。

**5. `walk(tree, [], docs)` 的 `tree` 必须是 list。** 我一度把它当 dict（`{"children": [...]}`）
造数据，结果 `for n in tree` 遍历出的是键名字符串，`n.get("type")` 直接 `AttributeError`。
原实现 `main` 里 `tree = http_get(...).get("data") or {}`——`.get("data")` 返回的就是
**list**（目录节点数组），`or {}` 是防御性的空默认值（空 dict 迭代也是空，行为等价）。
⇒ 造数据前先确认**原始结构**，不要照着 `.get("data") or {}` 里的 `{}` 就认为是 dict。

## [0.10.51] - 2026-10-25

### Changed — `scripts/` 技术债清理（批次 43）：两个脚本 CCN 归零

| 文件 | 原超标函数 | 超额 | 拆分方式 |
|------|-----------|------|----------|
| `verify_delivery.py` | 2（`check_delivery_secrets` **13**、`main` 10） | 13 | `check_delivery_secrets` 拆 `_secrets_env`/`_run_secrets_check`/`_check_pass`/`_check_fail`/`_pinned_findings`/`_first_line`；`main` 拆 `_a1_diff`/`_a2_only`/`_a3_missing`/`_diff_failures`/`_only_failures`/`_require_failures`/`_collect_failures`/`_print_report`/`_mark` |
| `check_secret_tool_consistency.py` | 1（`main` **15**） | 10 | `_missing_problems`/`_mismatch_problems`/`_pair_problem`/`_report_header`/`_report_ok`/`_report_fail` |

### 行为等价性证据

- **`verify_delivery.py`（122 行逐位一致）**：`check_delivery_secrets` 11 种分支——
  脚本缺失、`--check` 返回非 0 且有 stderr、返回非 0 但只有 stdout、返回非 0 且两者皆空、
  `returncode==0` 但报 0 处扫描而基线有 finding（**空扫描假绿**，必须判红）、
  报 0 处扫描但基线无 finding（合法）、有 finding 且有扫描行、有 finding 但输出无扫描行
  （同样判红）、输出为空且无 finding、输出为空且有 finding；
  `main` 10 种 A1–A6 判定组合（全绿 / tree 不同 / A1 清单外 / A1 陈旧 / A2 意外缺失 /
  A2 陈旧 / A3 缺失 / A6 失败 / 全空 / 全部失败）。
- **`check_secret_tool_consistency.py`（711 行逐位一致）**：真实仓库元数据跑两次
  （正常 + `--quiet`），再枚举 `pin × installed × baseline` 各取
  `{None, 1.5.0, 1.5.47, 1.5.0}` 的**全部 64 种组合**，加 exe 缺失、全绿 + `--quiet`。

### ⚠️ 一个需要记下来的既有事实：`verify_delivery.py` 在本仓当前状态下就是红的

跑基线时发现真实执行 `python scripts/verify_delivery.py` 直接失败：

```
ERROR: 未知真实单号 11948713（CHANGELOG.md）——请补充 TICKET_MAP 或确认合成号
… 共 45 条错误
构建/自检失败（exit 2）
```

失败发生在 `build_delivery_tree.py` 的自检环节，**与本次重构无关**（改动前 HEAD
版本跑同样的结果）。原因是交付树里出现了未登记在 `TICKET_MAP` 的真实单号
（`CHANGELOG.md` 与 `data/standards/online-source/docs/106581.md`）。

⇒ 所以这个脚本的等价性**不能拿"真实运行成功"当基线**——它本来就不成功。
改为把 `run_build` / `load_verify` / `check_delivery_secrets` / `subprocess.run`
全部打桩，直接驱动 A1–A6 判定逻辑。

**这条登记为技术债**：`TICKET_MAP` 需要补齐这 45 条，或 `build_delivery_tree`
的脱敏正则漏了这两类文件。留待后续处理（不在本批范围内，且涉及交付策略口径）。

### 踩坑记录

**`lambda` 当判定文案函数会被 ruff E731 拦下，而且在函数里定义闭包本身也是一分 CCN。**
我第一版写 `mark = lambda ok: "✓" if ok else "✗"` 放在 `_print_report` 里，
既违反 E731，又给函数加了判断点。改成模块级 `_mark(ok: bool) -> str`。

**`A4` 的 ✓ 是硬编码的，但那是对的。** 原实现里 `print("A4 残扫（构建器 fail-closed exit 0）：✓")`
是常量——因为 A4 的判定发生在 `run_build()` 里（构建器失败就 `SystemExit(2)`，
根本走不到打印）。我在 `_print_report` 里保留了这条常量并加了注释说明原因，
避免下一个人把它误当成"忘了实现"。

## [0.10.50] - 2026-10-25

### Changed — `scripts/` 技术债清理（批次 41–42）：三个脚本 CCN 归零

| 文件 | 原超标函数 | 超额 | 拆分方式 |
|------|-----------|------|----------|
| `rerun_violations.py` | 3（`compute_violations` **15**、`main` 10、`load_task_from_cache` 6） | 16 | `compute_violations` 拆 `_rule_violations`/`_detector_violations`（+`_diff_content`/`_detector_input`/`_by_rule_details`/`_by_rule_labels`/`_label_parts`）；`main` 拆 `_Tally` 类 + `_rerun_one`/`_target_progress`/`_print_summary`；`load_task_from_cache` 拆 `_db_path`/`_query_data` |
| `restore_revoked_for_rerun.py` | 1（`main` **15**） | 10 | `_scan`/`_classify`/`_read_urid`/`_urid_of`/`_snapshot_ok`/`_restore` |
| `generate_report.py` | 3（`build_summary_md` **13**、`build_detail_df` 9、`build_group_df` 9） | 16 | `build_detail_df` 拆 `_detail_row`（+`_root_summary`/`_imp_summary`/`_deep_summary`）；`build_group_df` 拆 `_group_row`/`_group_rules`；`build_summary_md` 拆 `_head_lines`/`_viol_lines`/`_imp_lines`/`_imp_category_counts`/`_focus_lines`/`_deep_lines`/`_deep_distribution` |

### 行为等价性证据

- **`rerun_violations.py`（真实 181 个 progress + 真实 cache.db；43 行逐位一致）**：
  真实 output/ 全量对跑（181 个文件，缓存全部缺失的路径）、再加 12 个"伪造缓存命中"
  走通「重算 → 比对 → 落盘」主路径、`compute_violations` 8 种分支（含 `rule_details`
  为空时回退 `violated_rules` 的分支，以及 `R3:rule-three` / `plainlabel` / `R4:`
  三种标签拆解边界）、5 种跳过分支（无 urId / `error` 非空 / 缓存缺失 / `violations`
  为 None / 正常）。落盘 JSON 去掉 `violations_recomputed_at` 后逐文件摘要比对，
  备份目录文件数与文件 sha256 也比对。
- **`restore_revoked_for_rerun.py`（合成 output/ + 合成备份目录；88 行逐位一致）**：
  13 种 progress 形态 × 5 种快照形态，含损坏 JSON、`urId` 非数字、`reviewed_at` 为空串、
  快照带复审痕迹、`root_causes` 为空、快照损坏；6 个场景——dry-run 不写回 / 真跑 /
  再跑一次 / 备份目录不存在 `SystemExit(1)` / 空 output / 只有坏 JSON+全保留单。
- **`generate_report.py`（真实 181 个 progress；**2780 行逐位一致**）**：三个 df 的全量
  记录（JSON 摘要比对）+ 汇总 md 全文逐行 + **xlsx 端到端逐单元格比对**
  （`rep.` 值、`font.bold`、`fill.fgColor.rgb`、`alignment.wrap_text`、列宽、
  三个 sheet 的 `dimensions`）+ 空数据边界（0 记录时三个 sheet 的 `A1:A1` 形态）。

### 踩坑记录

**`_classify` 抽出来还是 6 分——因为 `is None` 判断有三处。**
`restore_revoked_for_rerun.main` 原本 15 分，我第一次拆成
`_classify(fp, ...)` 之后它自己还有 6 分：`rec is None` + `urid is None` +
`not review.get("reviewed_at")` + `review.get("revoked")` + `or {}` = 5，
再加函数本身的基线 1 = 6。把"读记录 + 取 urId"合并成
`_read_urid() -> tuple[dict, int] | None` 一个单点判断，才降到 5。

⇒ **拆分时不要只看"抽出去一个函数就减几分"，要把抽完之后剩下的判断数一下。**
有时候抽两次才够。

## [0.10.49] - 2026-10-25

### Changed — `scripts/` 技术债清理（批次 40）：两个脚本 CCN 归零

| 文件 | 原超标函数 | 超额 | 拆分方式 |
|------|-----------|------|----------|
| `run_single_verify.py` | 1（`run_single` **18** / 65 行） | 13 | 按输出段拆 `_print_header`/`_print_body`（+`_print_task_data`/`_print_labels`/`_print_root_causes`/`_print_violations`/`_print_code_change`/`_print_improvements`/`_print_report`）+ `_pipeline_config` |
| `run_delphi_review.py` | 2（`run` **16**、`compute_violations` 8） | 14 | `compute_violations` 拆 `_rule_violations`/`_diff_content`/`_detector_input`/`_detected_violations`；`run` 拆 `_process_target`/`_review_one`/`_load_progress`/`_no_hits_record`/`_apply_manual_verdicts`/`_print_verdicts`/`_review_payload`/`_print_candidates`/`_print_summary` |

### 行为等价性证据

**`run_single_verify.py`（全假件；173 行逐位一致）**：15 种 `PipelineResult` 组合——
`error` 单独出现、`error` 同时带数据、全空、全字段齐（含第 4 个 commit / 第 6 个标签
被截断）、`development` 为 None、`commits` 为空、`task_data` 为空 dict，以及 8 个数据段
各自单独出现、`report` 为空串、所有列表都为空。

**`run_delphi_review.py`（全假件；118 行逐位一致）**：`compute_violations` 7 种分支
（无命中无 diff / 有命中无 diff / 空 commits / commits 无 diff / diff 命中且规则+检测器
都有 / diff 但检测器未命中 / 检测器命中但 details 为空）+ `run` 10 种场景
（progress 全缺失→rc=1 / 缓存无数据 / 零候选 / 全保留 / 部分撤销 / `diverged`+人工终裁
改判 / `diverged` 无人工结论 / progress 坏 JSON / 混合成功失败→rc=0 / `tasks=None` 走
模块 `TASKS`）。落盘 progress 的完整 JSON（含 `delphi_review` 结构与
`delphi_reviewed_at`）逐字段比对。

### 踩坑记录

1. **`if error: return` 的位置被我挪到了所有打印之后。** `run_single_verify` 原实现是
   「打印表头 → `if result.error: logger.error(...); return`」，即**出错时只打表头、
   一个数据段都不打**。我第一次抽成 `_print_result` 时把它写成"打完所有段再判断 error"，
   输出会多出 7 个空段。改成 `_print_header` + `if error: log; return` + `_print_body`
   三段式才对齐。这个分支在真实数据里几乎走不到（`error` 不常见），最容易漏。
2. **`result` 的类型是 `PipelineResult`，不是 `object`。** 我起初标 `object` 省事，
   mypy 直接报 8 个 `attr-defined`。改成从 `src.analyzer` 导入 `PipelineResult` 后
   还有 `list[dict] | None` 的告警——这恰好证实了原实现 `if result.labels:` 的必要性：
   这些字段**真的可能为 None**，不是防御性代码。
3. **`compute_violations` 会真实例化 `StandardsManager()`**，对跑时打出一串带时间戳的
   「加载规范类别」INFO 行，产生 42 行伪差异。加 `logger.remove()` 关掉 sink 即可。

## [0.10.48] - 2026-10-25

### Changed — `scripts/` 技术债清理（批次 39）：两个脚本 CCN 归零

| 文件 | 原超标函数 | 超额 | 拆分方式 |
|------|-----------|------|----------|
| `fetch_project_map.py` | 2（`main` **17**、`fetch_one` 10） | 17 | `fetch_one` 拆 `_post_detail`/`_api_task`/`_entry_of`；`main` 拆 `_init_base_url`/`_auth_headers`/`_collect_urids`/`_urid_of`/`_load_existing`/`_fetch_all`/`_pending`/`_nonempty_count` |
| `extract_product_line_map.py` | 2（`extract` **17**、`main` 10） | 17 | `extract` 拆 `_add_sheet`/`_add_row`/`_header_of`/`_cell`/`_urid_text`；`main` 拆 `_resolve_src_dir`/`_require_mapping`/`_resolve_conflicts`/`_distribution`/`_print_result` |

### 行为等价性证据

**`fetch_project_map.py`（全假件，不联网；48 行逐位一致）**：`fetch_one` 10 种响应/异常序列——
正常返回、无 `taskNo` 走 `taskId` 兜底、`apiTask` 为空、业务码非法且无 data、业务码非法但有 data、
`data` 键缺失、`data` 为空 dict、`异常→成功`、连续 3 次异常、2 次异常后拿到空 task；
`main` 6 种场景——首跑抓 3 条（其中 1 条返回 None）、重跑 todo 为空不写盘、`--force` 重抓、
全部返回 None 只写空 dict、未配置 `API_BASE_URL` 走 `SystemExit(1)`、空 output 目录。

**`extract_product_line_map.py`（造真 xlsx；56 行逐位一致）**：8 个 sheet 形态（两列齐全 /
前缀不符应忽略 / 完全空 / 只有表头 / 缺 `urId` 列 / 缺产品线列 / 超短行）+ 12 种 urId 与产品线取值
（int / `1002.0` / `"1003"` / None / 空串 / 全空格 / 产品线是数字 123）+ 同表冲突 + 跨文件冲突；
`main` 8 种入口——位置参数、环境变量、位置参数优先于环境变量、两者都没有、
目录不存在、目录存在但无匹配 xlsx、有 xlsx 但一条都没提取到、环境变量是空白串。
产物 `_meta`（除 `generated_at`/`source_dir`）与 `map` 全量 JSON 比对。

### 踩坑记录

1. **`httpx` 不能整个换成 `SimpleNamespace`。** 为了给 `main` 打桩我第一版写了
   `sys.modules["httpx"] = SimpleNamespace(AsyncClient=...)`，结果 `src.api.client` 在
   **import 期**就要 `httpx.Response` 做类型注解，直接
   `AttributeError: 'types.SimpleNamespace' object has no attribute 'Response'`。
   改成「保留真 httpx，只临时替换 `httpx.AsyncClient` 这个属性」，用完再换回来。
2. **`fetch_one` 的"失败"其实分三种，原实现只对一种重试。** 原代码里
   `if not task: return None` 是**立刻返回**（不重试），而 `except: sleep(1.5)` 才重试。
   我第一次抽 `_post_detail` 时让两种都返回 `None`，导致「响应里没有 apiTask」也会
   白白重试 3 次。修法是让 `_post_detail` 区分三态：可用 entry / `{}`（有响应但没数据，
   外层立刻放弃）/ `None`（请求异常，外层重试）。
3. **mypy 不接受 `int(cell)`，`cell: object`。** 原实现写 `int(urid)` 是因为 `urid`
   是 `Any`；我把它收窄成 `object | None` 之后 mypy 报
   `No overload variant of "int" matches argument type "object"`。
   **不能用 `int(str(cell))` 糊过去**——`str(1002.0)` 是 `"1002.0"`，`int("1002.0")` 会抛
   `ValueError`，而 `int(1002.0)` 是 `1002`，语义不同。正确写法是 `isinstance` 收窄后再 `int`。

## [0.10.47] - 2026-10-25

### Changed — `scripts/` 技术债清理（批次 38）：两个脚本 CCN 归零

| 文件 | 原超标函数 | 超额 | 拆分方式 |
|------|-----------|------|----------|
| `recover_cache_db.py` | 3（`extract_records` **15**、`parse_record` 12、`collect_tasks` 9） | 21 | `parse_record` 拆 `_read_header_types`/`_decode_serial`（+`_decode_int`/`_const_value`/`_blob_or_text`/`_is_text_type`）；`extract_records` 拆 `_page_geometry`/`_leaf_cells`/`_cell_offsets`/`_in_page`/`_one_cell`/`_cell_payload`（+`_chain_overflow`）；`collect_tasks` 拆 `_task_text`/`_task_obj`/`_is_task_obj` |
| `parse_online_standards.py` | 2（`parse_doc` **23** / 74 行、`main` 6） | 19 | `parse_doc` 拆 `_rule_from_heading`/`_rule_level`（+`_explicit_level`/`_numbered_level`）/`_rule_dict`/`_content_lines`（+`_body_line`/`_is_skippable`）/`_subcategory`/`_push_section`；`main` 拆 `_ingest_docs`/`_write_families`/`_family_doc` |

### 行为等价性证据

**`recover_cache_db.py`（真实 60 MB 库 + 7 个合成损坏库）**：这个脚本是把 SQLite
页级结构手工解析出来的，单看控制台（只打 5 条样例）根本不够，所以改成比**全量指纹**：

- 真实库 14771 页 → `extract_records` 得 **156 条 record**，rowid 序列摘要
  `9bb047ffe4fd7db8`、values 序列摘要 `a72ebed03b118fd6` **两版相同**；
- `collect_tasks` 得 **106 条 task**，key 集合摘要 `5f9a4259e4fd4859`、
  全部 JSON 文本摘要 `a2c05683c9713de5` **两版相同**；`[提示]` 行的
  malformed 计数（25 条）也相同；
- `parse_record` 15 种输入（NULL / 1·2 字节整数 / 常量 8·9 / float / TEXT / BLOB /
  混合 / 空 header / header 越界 / header 为 0）+ `serial_size(0..19)` 全表 +
  4 种 `read_varint`（含 9 字节形态）；
- 7 个合成库：只有索引页 / 全零页 / cell 指针越过页尾 / 指针落在 header 区内 /
  自指溢出链（验证 `seen` 防环）/ 非 task 对象 / 坏 JSON。
  **44 行输出逐位一致。**

**`parse_online_standards.py`（真实 59 篇 markdown）**：控制台 29 行逐字节相同；
**11 个产出 JSON 的 sha256 全部相同**（合计 841 条规则）。

### 踩坑记录

**`code_seq` 差点被我吃掉。** 拆 `parse_doc` 时把「标题 → 规则参数」抽成
`_rule_from_heading`，返回 4 元组 `(title, content, level, subcat)`——原实现里
还有第 5 个值 `code_seq`（原文规则号如 `J000000`、`规则2-1`，写进 `code_seq` 字段）。
抽函数时一顺手就只带了"看起来有用"的 4 个，`code_seq` 变成传空串 ⇒ 841 条规则里
所有编号型规则的 `code_seq` 会从 `J000000` 退化成 `JAVA-0001`（`code_seq or rid` 的
兜底），而**这个字段不参与 id/code 契约、没有测试盯着**，测试全绿也发现不了。

是靠"真实产物 sha256 必须相同"这条硬判据抓回来的（第一次跑就 11 个文件全 DIFF）。
教训：**抽函数前先把原函数的每个输出点列一遍，尤其是那些"只供人工追溯"的字段——
它们没有契约保护，最容易在重构中被静默降级。**

## [0.10.46] - 2026-10-25

### Changed — `scripts/` 技术债清理（批次 37）：两个脚本 CCN 归零

| 文件 | 原超标函数 | 超额 | 拆分方式 |
|------|-----------|------|----------|
| `desensitize_comparison_data.py` | 3（`main` **24** / 119 行、`_build_brand_map` 7、`_collect_texts.walk` 6） | 22 | `main` 拆 `_preflight`/`_apply_brand_rules`/`_apply_ticket_map`/`_apply_inc_map`/`_sanitize_source_path`/`_residual_check`（+`_residual_ticket_shapes`/`_residual_inc_shapes`/`_residual_brand_tokens`/`_residual_paths`）/`_write_mapping`/`_mapping_md`/`_print_summary`；`_build_brand_map` 拆 `_composite_rules`/`_standalone_rules`/`_compile_token` + 模块级 `_MODULE_NAMES`/`MODULE_PLACEHOLDERS`/`RESIDUAL_TOKENS`；嵌套闭包 `walk` 提成模块级 `_walk_texts` + `_container_values` |
| `analyze_faults_v2.py` | 3（`generate_report` **16**、`analyze` 12、`fetch_task_from_api` 9） | 22 | `generate_report` 拆 `_overview_lines`/`_task_lines`/`_llm_lines`/`_llm_table`/`_info_block`/`_summary_section`/`_cluster_rows`/`_group_by_cluster`；`analyze` 拆 `_init_all`/`_one_task`/`_assign_clusters`/`_label_valid` + `_analysis_text`/`_llm_analysis_text`/`_fallback_analysis_text`；`fetch_task_from_api` 拆 `_task_to_info`/`_section_content` |

### 行为等价性证据

**`desensitize_comparison_data.py`（真实数据，三份产物 + 八条守卫路径）**：

- 主路径：控制台 35 行逐字节相同；三份落盘产物 sha256 **完全相同**——
  `参赛材料/批次明细数据_181单_脱敏版.json`（`0ABF1AFF…`）、
  `.sprint-state/脱敏映射表/脱敏替换映射表.json`（`EA91C597…`）、
  同目录 `.md`（`134D38D8…`）。
- 守卫/残差路径（喂脏数据，比退出码 + stderr）：源文件不存在、映射表落在参赛目录内、
  单号形态残差、INC 形态残差、品牌 token 残差、本机路径残差、`iwhalecloud` 域名残差、
  正常路径——**8 个用例、43 行输出逐位一致**。

> 📌 **改这个脚本时必须知道的一条**：`blob` 的拼接顺序是由 `_collect_texts` 的遍历序
> 决定的，而 `CASE-0001` 指"blob 里最先出现的那个单号"⇒ **遍历顺序就是映射表的契约**。
> 我第一版想用显式栈替换递归来降复杂度，一算就发现顺序会变成近似倒序、整张映射表错位，
> 于是退回"递归前序 + 提成模块级函数"。同理 `_standalone_rules()` 的列表顺序也是契约
> （拉丁 token 必须排在中文 `新电` 之前，否则 `新电SIC` → `运营商ASIC` 漏替）。

**`analyze_faults_v2.py`（全假件，不联网）**：`generate_report` 用 5 组数据形态
（空 results / 全 embedding 失败 / 混合多聚类 / `embedding=[]` / 标题 300 字符截断）；
`fetch_task_from_api` 走 3 条路径（五段齐全 / 仅需求 / 无此单 / API 抛异常 / 无 client）；
`analyze` 走 8 种组合（LLM 正常 / LLM 抛异常 / LLM 返非 JSON / 无 LLM key / embedding 单条失败 /
embedding 全失败 / API 抛异常 / 空任务列表）；`analyze_with_llm` 4 种。
**372 行输出逐位一致。**

### 踩坑记录

1. **`END` 锚点误匹配到函数体内部的分隔符**：拆 `_build_brand_map` 时用
   `"\n\n# ----"` 当结束锚，结果它匹配到的是旧函数体**前面**那行分隔符，
   导致旧函数整段残留、文件里出现两个同名 `_build_brand_map`（后者覆盖前者，
   CCN 看起来"没降"）。教训：**按 `index()` 切片重构时，结束锚必须用"下一个
   def/类定义"这种唯一标记，不要用装饰性分隔线。**
2. **旧版内联代码里的 monkeypatch 会失效**：对跑 `residual-path` 用例时我 patch 了
   `_sanitize_source_path`，但旧版这段是**内联在 main 里**的，patch 不见效 ⇒ 两版
   行为不同、`Compare-Object` 报出一处 184 vs 205 字节差。这不是重构引入的差异，
   是**测试脚手架对旧版无效**。改成"构造源数据直接带 `E:\work` 明文"后两版都能触发。
   教训：**对跑脚本里每个 monkeypatch 都必须先验证它对两版都生效**。
3. **`_init_all()` 会覆盖注入的假 LLM**：`analyze` 第一次对跑打出了 42 行 loguru 时间戳
   差异——`init_llm_provider()` 把注入的 FakeLLM 换成了真的 `OpenAILLMProvider`，
   于是脚本去打真实端点、带 1-3 秒重试睡眠。修法：连 `init_llm_provider` 一起换掉，
   并 `logger.remove()` 关掉 sink。

## [0.10.45] - 2026-10-25

### Changed — `scripts/` 技术债清理（批次 36）：两个脚本 CCN 归零

| 文件 | 原超标函数 | 超额 | 拆分方式 |
|------|-----------|------|----------|
| `rerun_stats_and_sample.py` | 5（`build_sample_md` **17**、`build_breakdown_md` 15、`main` 12、`verify_backup` 11、`pick_sample` 7） | 37 | 报告按章节拆 `_breakdown_head/_primary/_multi/_samples/_reasoning/_categories/_tail` + `_breakdown_counters`；UAT 材料拆 `_sample_head/_sample_block/_verdict_table/_revoked_block/_kept_block/_evidence_lines/_confirmed_reasons`；`main` 拆 `collect_stats`（+`_merge_record`/`_bucket_of`/`_revocation_entry`）+ `_print_counts` + `_print_groups` + `write_reports`；`verify_backup` 拆 `_backup_mismatch`/`_verify_text`/`_backup_file`/`_revoked_of`/`_backup_descriptions`；`pick_sample` 的排序键抽成 `_by_revoked_count`/`_by_item_count` |
| `run_all_parallel.py` | 4（`main` **23**、`_load_existing` 10、`_to_record` 10、`_append_batch_index` 8） | 31 | `main` 拆 `_parse_mode`（+`_is_explicit_list`/`_plan_specified`/`_plan_force`/`_plan_resume`）+ `_report`（+`_failed_urids`/`_no_root_cause_urids`/`_print_optional`）；`_load_existing` 拆 `_merge_progress`/`_merge_batches`/`_read_json_file`/`_is_done`；`_to_record` 的 6 个 `or` 兜底收敛到 `_or_default`；`_append_batch_index` 抽出 `_read_batches` |

### 行为等价性证据

**`rerun_stats_and_sample.py`（真实数据全链路）**：181 份 `progress_*.json` 跑一遍，
控制台 11 行逐字节相同；两份落盘产物 `uat_sample_<date>.md`（6158 字符）与
`revoke_reason_breakdown_<date>.md`（3233 字符）在归一化掉 `生成时间` 之后**完全一致**。

**`run_all_parallel.py`（函数级合成输入）**：这个脚本会真调 LLM 且消耗真金白银，
不适合端到端对跑，改为对纯函数喂合成输入，新旧两版各跑 44 行输出、归一化临时路径后
逐字节一致。覆盖：

- `_load_existing`：正常 / 空 `root_causes` / 带 `error` / 半截 JSON / 缺 `root_causes`
  键 / 批量文件覆盖增量文件 / 批量文件无 `results` / 空目录；
- `_to_record`：五个字段全 `None`、`task_data=None`、`development` 为 `None`/`{}`/
  `{"commits": []}`/`{"commits": [{}]}`、`root_causes` 为 `{}`（非 list）；
- `_append_batch_index`：无有效 urId 早退不写盘、正常写、同 `batch_id` 覆盖、
  `batches.json` 已损坏；
- `main` 的模式分支：指定单 / `all --force --yes` / `all` 续跑且全完成早退 /
  `all` 续跑有待跑 / 裸 `--force` / 畸形 `1 2 all`（**两版都抛同一个
  `ValueError: invalid literal for int() with base 10: 'all'`**——故意保持，不"顺手修"）。

### 一句话教训

`_to_record` 从 CCN 10 降到 9 的时候我一度以为"抽个 `_has_code_change` 就完事"，
结果只降了 1——因为它那句只贡献 1 个决策点，剩下 6 个全在 `result.xxx or []` 上。
**`or` 就是一个决策点，`or []` 也算。** 后来把兜底收敛成 `_or_default(value, default)`
一处实现，调用点变成 `_or_default(result.labels, [])`，才真正降到 5 以下。

## [0.10.44] - 2026-10-25

### Changed — `scripts/` 技术债清理（批次 35）：`compare_ai_vs_manual_review.py` CCN 归零

第三个超额最大的脚本，3 个超标函数、超额量 73：

| 函数 | 原 CCN | 拆分方式 |
|------|--------|----------|
| `main` | **50** / 151 行 | 拆 `_detail_row` + `build_detail`（建明细）、`_stage_block`/`_by_product_line`/`_confusion`/`_line_stats`/`_dup_reason_groups`/`_time_stats`/`build_summary`（汇总）、`_print_summary`（控制台） |
| `load_ai` | 21 | 拆 `_stage_labels` / `_non_empty` / `_ai_summary` / `_read_progress` / `_list_of` / `_dict_of` / `_count_of` |
| `load_manual` | 17 | 拆 `_MANUAL_COLUMNS`（表头候选表）+ `_normalize_header` / `_column_index` / `_cell_text` / `_normalize_urid` / `_urid_of_row` / `_manual_row` / `_load_manual_sheet` |

复算辅助也归零：`build_summary` 18 → `_count_where`/`_blank_block`/`_dup_block`/`_ai_distribution`/`_problem_category_counts`；
`_ai_summary` 7、`_by_product_line` 6 各拆一个单点辅助。

### 行为等价性证据

脚本零单元测试覆盖，故做两层差分；**判据是"新旧互比"，不是"和历史产物比"**：

1. **真实数据全链路**（当前 `output/progress_*.json` 181 单 + 从历史对比 JSON 反向
   构造的等价人工表）：控制台输出 13 行逐字节相同；落盘 JSON 的 `_summary` 全部
   字段与 181 条 `detail` **逐字段相同**，唯一差异是 `generated_at` 时间戳。
2. **合成边界数据**（另一张造的表 + 5 份构造的 progress JSON）：覆盖
   `load_manual` 的 sheet 名过滤 / 只有表头的表 / 缺 urId 列的表 / 表头带空格 /
   urId 为 float·int·空·带空格 / 超短行；`load_ai` 的坏 JSON / 无 urId /
   `labels` 含空名与非枚举标签 / `confidence` 为 None 或缺失 / 五个字段为 None。
   新旧输出 **135 行归一化后完全一致**。

⚠️ **踩到的一个坑（已写进技术债计划的经验）**：一开始拿当前跑出的结果去和历史
归档的 `ai_vs_manual_comparison.json` 比，发现 39 单对不上——排查后确认是
`progress_*.json` 在历史对比之后被重跑过，属**数据漂移**而非代码差异。差分的基线
必须是"同一份输入下新旧两版的输出"，不能是"上一次的产物"。

### 待办（记录为债，本批不修）

真实人工表 `DEFAULT_XLSX`（`E:\work\...\新电泄漏缺陷完整复盘结论.xlsx`）不在本机，
因此本批的真实数据对跑用的是**反向构造**的等价表（字段结构相同、人工列取自历史
对比 JSON）。原表在手时应再跑一次 `python scripts/compare_ai_vs_manual_review.py`
确认输出一致。

## [0.10.43] - 2026-10-25

### Changed — `scripts/` 技术债清理（批次 34）：两个最大脚本的 CCN 归零

Gate 3（`lizard -C 5`）此前对 `scripts/` 是盲区：这两个脚本从不进 `CHANGED_FILES`
之外的扫描，累计 **13 个超标函数、超额量 183**。本批按"整文件清零"处理。

**`scripts/generate_client_report.py`（6 → 0）**

| 函数 | 原 CCN | 拆分方式 |
|------|--------|----------|
| `render_md` | **51** | 按「一~七」章节拆成 `_sec_header/_sec_summary/_sec_panorama/_sec_pareto/_sec_layers/_sec_lines/_sec_violations/_sec_roadmap/_sec_footer`，顶层只留调用顺序 |
| `aggregate` | 23 | 逐条累加搬进 `_Agg` 累加器（`add`/`_add_confidence`/`_add_deep`/`_add_layer_item`/`_add_violations`/`as_stats`），产品线定档拆出 `_assign_lines` |
| `_apply_group_majority` | 18 | 拆 `_load_project_groups` / `_group_majority` / `_apply_one_group` / `_fill_pending` |
| `_llm_common_themes` | 15 | 拆 `_layer_sample` / `_layer_blocks` / `_parse_themes` / `_ask_llm_themes` |
| `classify_product_line` | 12 | 拆 `_line_by_module` / `_line_by_keywords(min_hits=)` |
| `load_product_line_map` | 6 | 拆 `_read_product_line_data` |

**`scripts/export_review_archive.py`（7 → 0）**

| 函数 | 原 CCN | 拆分方式 |
|------|--------|----------|
| `export_excel` | **42** | 8 个 sheet 各拆成 `_sheet_*`，表头/列宽提成模块常量；顶层只是顺序调用 |
| `render_report` | **40** | 按小节拆成 `_rep_labels/_rep_root_causes/_rep_deep/_rep_improvements/_rep_standards/_rep_code_change/_rep_image/_rep_review`，`_report_sections` 负责顺序 |
| `main` | 13 | 按「1.~7.」步骤拆成 `_backup_jsons`/`_copy_images`/`_copy_summary_mds`/`_make_zip`/`_parse_args` |
| `render_index` | 10 | 拆 `_index_cards` / `_index_filter_buttons` / `_index_row` |
| `_deep_rows` | 9 | 拆 `_deep_base` / `_deep_tail` / `_layer_row` / `_layer_rows` |
| `_overview_row` | 7 | 拆 `_title_of` / `_deep_flag` / `_verdict_or_empty` |
| `strip_scores` / `load_data` / `_sheet_evidence` / `_sheet_improvements` / `export_html` | 6 | 各自拆出单职责辅助函数 |

### 行为等价性证据（不是"测试过了"就算）

脚本无单元测试，故两个文件都做了**差分对跑**，且是真实数据（`output/progress_*.json`
181 单 + 对比明细 181 单）：

- `generate_client_report.py`：旧/新各跑一遍等价脚本，输出 **169 行逐字节相同**
  （`Compare-Object` 零差异）。覆盖 `aggregate` 全部 11 个字段、`aggregate_line`、
  `classify_product_line` 15 个构造用例、`render_md` 6 种
  `(themes, use_llm, line_themes)` 组合的全文 sha256、`_llm_common_themes` 的
  prompt **逐字**比对、空 stats 边界、provider=None、LLM 抛异常、坏 JSON。
- `export_review_archive.py`：旧/新各**真实生成一整套归档**（636 文件），逐文件
  sha256 比对：**635 个完全相同**；`html/index.html` 唯一差异是页脚的
  `datetime.now()` 时间戳（归一化后逐字节相同）；`复盘数据汇总.xlsx` 比到
  **17770 个单元格**的值/字体/填充/换行/列宽/冻结窗格/自动筛选，**完全一致**。

### 有意保留的不对称（写进注释，不"顺手统一"）

- `_sec_themes`：`use_llm` 传 `None` 且 `themes` 非空时，原实现的 `if/elif` **两条都不走**，
  这一节整段不输出。改成 `if not (themes and use_llm)` 会多印一个标题，故保留双守卫并注明。
- `_sec_line_themes`：`lt` 为空但 `use_llm` 为真时走"列示例"分支——两条路径并不按
  "有没有主题"互斥，不能合成 `if/else`。
- `_read_json_or_warn`：文件不存在时**静默**返回 `None`，只有解析失败才 `[warn]`
  （原实现 `progress_*` 靠 glob 保证存在，汇总 JSON 靠 `if fp.exists()` 静默跳过）。
- `_html_stats`：`lines` 恒为 3 是既有硬编码，不是按数据算的。
- `classify_product_line`：两轮关键词判定（先"≥2 个命中"、再"≥1 个命中"）是既有口径，
  合成一轮会让弱信号抢在强信号前面。

## [0.10.42] - 2026-10-25

### Fixed — #75：`match_mode` 标签与真实召回来源不符

`StandardsMatcher` 的降级裁决原本问的是**"配没配 embedding generator"**：

```python
return self._degraded_result(query_text, matches, self._embedding_generator is not None)
```

于是"配了 embedding、但向量召回抛异常、回落到关键词"这条路径会报
`similarity_only` —— 而它的 `similarity` 其实是字面重合度。标签的字面承诺
（"按向量相似度判定"）与真实来源相反，调用方无法区分"真的向量判定"与
"向量服务挂了、实际按字面重合度凑出来的"。

**根因是判据选错了对象**：问"配置里有什么"而不是"这次实际发生了什么"。
与 #56 同一族（用成功的标签描述降级/失败的结果）。

#### 修复

新增内部枚举 `_RecallMode`（`EMBEDDING` / `EMBEDDING_FAILED` / `KEYWORD`），
由 `_retrieve_candidates()` 与 `_prepare_candidates()` 一路带出，交给
`_degraded_result()` 裁决：

| 场景 | 修复前 | 修复后 |
|---|---|---|
| 向量召回成功 | `similarity_only` | `similarity_only`（不变） |
| 配了 embedding，向量召回抛异常 | `similarity_only` ❌ | **`similarity_degraded_no_embed`** |
| 压根没有 embedding 能力 | `keyword_only` / `keyword_degraded_no_match` | 同左（不变） |

`src/report/standards_wording.py` 同步登记新模式，分「有结果」「空结果」两套说明；
`_EMPTY_AFTER_RECALL` 补了相应补语——空结果时必须能说清"这**不是**『无相关规范』的判定结果"。

#### 等价性对跑

6 种召回场景 × 8 条查询 = **51 行**输出，**只有 8 行差异**——正好是那两条降级路径的
`match_mode` 取值。其余（`matches` 数量、`rule_id`、`similarity` 值、`relations`、
`to_dict()` 形状、`SIMILARITY_THRESHOLD`）逐字一致，**无连带行为漂移**。

#### 测试

原 `TestEmbeddingPathDegradation` 里两条"照抄既有语义锁定缺陷"的断言改成断言正确行为；
新增 `TestModeDescribesWhatHappenedNotWhatIsConfigured`（3 个参数化场景 + 文案登记检查）。
覆盖率 92.67% → **92.70%**。

### Changed — 适配 xp-gate 0.31.1 的钩子结构变更

上游 #523/#555 把 Python 覆盖率的解析与裁决从 `hooks/pre-commit` 的内联块搬进了
`hooks/lib/coverage-total.sh`（钩子用 `source_gate_lib` 读入）。旧补丁锚在 pre-commit
的内联块上，上游抽取后锚点消失 ⇒ `patch_xp_gate_hooks.py` 抛 `PatchError`。

#### 补丁脚本重写

| 补丁 id | 旧目标 | 新目标 |
|---|---|---|
| `coverage-tool-fail-closed`（新） | — | `lib/coverage-total.sh` |
| `coverage-cannot-determine-fail-closed` | `pre-commit`（`coverage-fail-closed`） | `lib/coverage-total.sh` |
| `coverage-message-threshold`（新） | — | `lib/coverage-total.sh` |

⚠️ **`coverage-total.sh` 不在 npm 包内**。它看起来"在 `lib/` 下"，但 `pre-commit` 用
`AUDIT_SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"` 定位自己，
再 source `${AUDIT_SCRIPT_DIR}/lib/coverage-total.sh` ⇒ 真正被加载的是
`~/.config/xp-gate/hooks/lib/coverage-total.sh`。npm 包里那份**同名同字节数（4162）**
只是安装源，改它等于改了个没人读的副本。新增 `_HOOKS_LIB_TARGETS` 区分归属。

#### 顺带修掉一条**误伤**

旧 `_COVERAGE_OLD` 锚点（`if [ -n "$COVERAGE_PERCENT" ] ... -gt 0`）在新版上游里
**不在 Python 分支上**，而是落在 `"dart"|"flutter")` 分支里（其上是
`grep -oP 'coverage: \K' coverage/lcov.info`）。旧补丁一直在**误改 Dart/Flutter 分支**，
而本仓是纯 Python 项目，Dart 分支根本不会被执行——于是这个"修复"从未真正保护过它声称
保护的东西，还让 `pre-commit` 的字节数多出 6336 字节的无意义改动。

**教训**：锚点是纯文本的，它在文件里的位置必须**逐个确认**（往上找到 `case` 分支标签），
不能因为"这句话看着像是 Python 覆盖率的"就直接打。已把 `pre-commit` 还原为上游原版
（197709 字节）后重打那 4 处真修复（`gate5-render-defaults` / `partial-verdict` /
`publish-warn-counts` / `degraded-arm`，这些锚点确认仍在且确实属于 Gate 5 自身）。

#### 测试随之更新

`test_coverage_floor_fails_closed_when_undeterminable` 原本从 `pre-commit` 里正则抽块——
块搬家后永远 skip（**假绿**）。改为直接 source `lib/coverage-total.sh` 调真实函数，
用假 `coverage` 命令绕开"工具在不在 PATH"那条更早的分支，直击"判不出"。
新增 `test_coverage_floor_blocks_on_low_coverage`：覆盖率 90%/阈值 95% 必须拦，
且文案必须报真实阈值。

### 关于 xp-gate 自身

- 已补评论到 [xp-gate#555](https://github.com/boyingliu01/xp-gate/issues/555)：
  `coverage-total.sh` 的**提示文案**仍硬编码 `80`（判据已经读 `COVERAGE_THRESHOLD` 了，
  但阻断消息写着"90% below 80% threshold"——一条会教人怀疑门禁的错话）。
- 上游 fail-open（判不出覆盖率只警告不阻断）仍在 [xp-gate#570](https://github.com/boyingliu01/xp-gate/issues/570)
  跟踪（OPEN），本仓用补丁先兜住。

## [0.10.41] - 2026-10-25

### Changed — 技术债清理收口：`src/` 圈复杂度债务**全部清零**

最后 5 个文件 / 10 个函数归零。技术债基线 83 函数 / 34 文件 → **73 函数 / 29 文件**，
**`src/` 从起点约 200 个超标函数降到 0**，剩余债务全部在 `scripts/`
（73 个函数 / 29 个文件，全部无测试，按用户裁决留到最后）。覆盖率 92.58% → **92.67%**。

| 文件 | 函数数 | 最大 CCN |
|---|---|---|
| `src/analyzer/handlers/code_analysis.py` | 3 → 0 | 15 |
| `src/analyzer/handlers/cluster.py` | 3 → 0 | 13 |
| `src/api/middleware.py` | 2 → 0 | 12 |
| `src/api/routes/reports.py` | 1 → 0 | 7 |
| `src/cli/commands/recurrence.py` | 1 → 0 | 9 |

### 等价性对跑

主脚本 **114 行** + recurrence 脚本 **39 行**，均完全一致。

- `diff_provenance` 10 种 commit 形态（含 `code_changes: None`、`None` change 项、
  多原因去重保序）
- `detect_violations` 6 条（无检测器 / 不违规 / `rule_details` 优先 / `rule_label`
  有无冒号两种）
- `llm_analyze_code_diff` 10 组 + **发出去的 system/user prompt 正文逐字比对**
  （8 commit 只取前 5、超长 diff 截 3000、长结果截 500、无 provider、异常登记降级）
- `build_cluster_texts` 8 组、`build_result` 7 组、`generate_cluster_labels` 6 条
- `RateLimiter` 三档阈值 × 12 次调用序列 + 加权 + 多标识符 + 清理队列内部状态
- `auth_middleware` 401 / 403 / 429 / 放行 四态响应体（timestamp 归一）
- `get_report` 6 条，**`PipelineConfig` 九个字段逐一打印**
- recurrence CLI 9 种场景的退出码 + stdout + 落盘 JSON + notify 参数
  （含环境变量与显式参数优先级）

### 新增测试补覆盖率

抽出函数后 Coverage 从 92.58% 掉到 92.57%，新增
`tests/analyzer/test_refactor_fallbacks.py`（21 个用例）补回降级与兜底分支，
最终 **92.67%**（2880 passed）。

### ⚠️ 一处保持原状的不对称

`build_result` 的 `tasks` 路径与 `noise_tasks` 路径对「`processed_tasks` 下标越界」
的处理**不同**：前者给空串，后者回落任务本身的标题。

重构时没有统一，而是拆成 `_processed_title` / `_noise_title` 两个函数并加
`test_noise_tasks_and_result_tasks_differ_on_missing_processed` 把它锁住。
「顺手统一"看似更干净，但那是行为变更，不属于技术债清理范围。

### 记录的坑

- **对跑脚本只能引用两版都有的符号**。`_bad_format` / `_pipeline_config` 是新抽出来的，
  旧版没有，脚本直接 `AttributeError`。改成通过 `get_report` 入口间接验证，
  并把 `PipelineConfig` 的九个字段在 FakePipeline 里逐一记录后打印。
- **`task_id: str` 参数配 `int(task_id)`**：`/reports/ok` 会抛 `ValueError` 走
  400 InvalidTaskId 分支，不是 404。对跑里保留了这个真实行为。
- **`@router.get(...)` 装饰器留在原处、函数被搬到文件后面** → ruff
  `invalid-syntax: Expected class, function definition or async function definition
  after decorator`。移动函数时必须连装饰器一起搬。
- **`@staticmethod` 用在嵌套闭包上**：mypy 报 `"staticmethod" used with a non-method`。
  `setup_middleware` 里定义的 `_error_response` / `_auth_rejection` /
  `_request_identifier` 是**闭包**（要捕获 `token_validator` / `rate_limiter` /
  `allow_unauthenticated`），加装饰器既无效又报错。

## [0.10.40] - 2026-10-25

### Changed — 技术债清理：`duplicate/detector.py` 与 `cli/commands/report.py`

`src/analyzer/duplicate/detector.py` 4 → **0**（`candidate_from_task` CCN 16、
`find_all_pairs` CCN 16、`_match` CCN 12、`find_related` CCN 11）。
`src/cli/commands/report.py` 2 → **0**（`generate` CCN 16 / 95 行、`list_reports` CCN 6）。
技术债基线 89 函数 / 36 文件 → **83 函数 / 34 文件**，`src/` 16 → **10**。
覆盖率 92.58% → **92.58%**（持平，2859 passed）。

`find_all_pairs`（CCN 16，三层扫描挤在一个函数里）拆成三个层各一个方法：

| 新函数 | 职责 |
|---|---|
| `_group_by_issue` | 按 issue_no 分组（无 issue_no 的单不进组） |
| `_issue_no_group_pairs` | 一个组内的配对 + 被覆盖的 id 集合 |
| `_content_layer_pairs` | 剩余单两两扫描 |

`find_related`（CCN 11）拆成 `_classify_candidate`（单个候选一次 `_match`，
返回 `(第〇层可复用对, 内容层候选)` + `_better`（rank 竞争）+ `_best_content_match`
（一趟扫描）。`_match` 拆出 `_is_explicit` / `_diff_similarity` /
`_verdict_source` / `_passes_threshold` 四个纯判定。

`generate`（CCN 16 / 95 行，三个分支各写一遍自己的收尾）拆成
`_generate_single_task` / `_generate_cluster` / `_generate_batch` +
`_generate_batch_one` + `_report_batch_shortfall`。

### 等价性对跑

**218 行**完全一致。

**`detector.py`**（纯函数，逐字段比）：
- `candidate_from_task` **19 种** task_data 形态（含 `task_id` 字符串/None/0、
  `development` None/空、`commits` None/空/无 diff/空 diff/None diff、
  `related_task_nos` list/tuple/空/None）× 顺序敏感
- `_is_reviewed` **10 种** progress 形态（`reviewed_at` 有值/空串/None、
  `conclusion_review` None/空 dict、`root_causes` 有/空/缺）
- `resolve_master` 7 组（复审结论优先 → 日期更早 → id 更小，含日期空 vs 有）
- `_match` 15 组（含 issue_no 三态、显式关系双向、单边无 diff、
  **描述 1000 字符 vs 900+100 的 `_DESC_SLICE` 截断边界**）
- `find_related` 10 组（issue_no 命中但对方无结论 / 自己是主单 / 多候选取 rank 高）
- `find_all_pairs` 10 组（同 issue 组有主/无主、多组、组+内容层混合、
  纯内容层三单全同、**禁止重复配对**）
- `_similarity` 6 组、`_normalize` 6 组

**`report.py`**（CLI，退出码 + stdout 逐行 + 落盘文件名与内容）：
- 15 组 `generate` 调用：单任务（有分析 / 无分析 / 不在缓存 / html / json /
  非法格式）、聚类（有任务 / 无任务 / html）、批量（空缓存 / 全有 / 全无 /
  混合 / 混合+`--allow-partial` / 任务缺 `task_id`）
- 3 组 `list`（空目录 / 有报告 / 混入非报告文件）+ 不存在的输出目录

### 又一次「抽函数反而涨 CCN」

`find_related` 第一版把 issue_no 分支搬进 `_issue_no_pair`，主循环里的
`if m.source == "issue_no"` 判定**留在原地**——CCN 从 11 降到 10，几乎没动。
第二版把 `best` 更新也搬出去，结果**涨到 8**（`pair is not None`、
`match is not None and (...)`、`best is None` 三重判空叠加）。

退回后改成"一次 `_match` 出两种结果"的 `_classify_candidate`，CCN 落到 5 以下。

**判据（本仓第 2 次踩）**：抽函数时如果**判定条件本身留在调用方**，
那只是把代码搬家，不算降低复杂度。要么把"判定 + 动作"整段搬走，
要么把多个判空合并成一次返回（本例用 `tuple` 承载"两种互斥结果"）。

### ⚠️ 一处差点改成 `KeyError`

`_generate_batch` 第一版把 `shortfall.append(int(task["task_id"]))` 写在循环体外，
但旧代码用的是 `task.get("task_id")`（字段可能缺失，缺失就 `continue`）。
`task["task_id"]` 遇到缺字段直接 `KeyError`。改成让 `_generate_batch_one`
自己接收 `shortfall` 列表并追加，`tid` 只从 `.get()` 取一次。

**教训**：拆"取值 → 判定 → 收集"三步时，**取值的容错方式**（`.get()` vs `[]`）
必须跟着走。搬到另一处再从零写一遍，最容易把 `.get()` 写成 `[]`。

### 记录的其他坑

- **`_SINGLE_FORMATS` 是 `set[ReportFormat]`，不能直接 `sorted()`** —
  `ReportFormat` 是 `Enum` 但没实现 `__lt__`，对跑脚本里 `sorted(rc._SINGLE_FORMATS)`
  直接 `TypeError`。要 `sorted(x.value for x in ...)`。
- `_consider_candidate` 返回 `(pair, best)` 二元组那版被砍掉：调用方
  `pair, best = ...` 之后还要判 `pair is not None` 再 `return`，比原版更绕。
  **多返回值只在"两个值都要用"时划算**；这里命中 pair 就立即返回，
  `best` 是后续才用的，拆成单值返回更清楚。

## [0.10.39] - 2026-10-25

### Changed — 技术债清理：`analyzer/handlers/analyze.py` 与 `analysis/sql_change_analyzer.py`

`src/analyzer/handlers/analyze.py` 2 → **0**（`analyze_root_cause_deep` CCN 18、
`analyze_root_cause` CCN 7）。
`src/analysis/sql_change_analyzer.py` 3 → **0**（`_strip_comments_and_mask_literals`
CCN 17、`build_sql_evidence_text` CCN 10、`parse_sql_scripts` CCN 8）。
技术债基线 94 函数 / 38 文件 → **89 函数 / 36 文件**，`src/` 21 → **16**。
覆盖率 92.55% → **92.58%**。

`analyze_root_cause_deep`（CCN 18 / 73 行）拆成三个"取一件证据、失败就降级登记"
的方法 + 一个纯组装函数：

| 新函数 | 职责 |
|---|---|
| `_collect_existing_analysis` | 取既有复盘结论；接口或结构异常 → 空结论 + 登记 gap |
| `_inject_image_evidence` | 截图证据并入描述；提取失败 → 原描述 + 登记 gap |
| `_collect_requirement_context` | 需求-测试传导链；失败 → gap 声明 + 并入 degradations |
| `_build_fault_input` | 把 task_data + 三件套组装成 `FaultAnalysisInput` |

`_strip_comments_and_mask_literals`（CCN 17）是一个逐字符状态机，拆成
`_advance_one`（单步形态分派）+ `_consume_quoted` / `_consume_line_comment` /
`_consume_block_comment`，主循环只剩 `while i < len(sql): i, quote = _advance_one(...)`。

### 等价性对跑

**208 行**完全一致。

**`sql_change_analyzer.py`**（纯函数，逐字节比）：
- `_strip_comments_and_mask_literals` **28 个**边界用例：行/块注释、未闭合块注释、
  单双引号、反斜杠转义引号（`'it\'s a DROP TABLE x'`）、末尾反斜杠、双反斜杠、
  未闭合引号、引号内含 `--`/`/*`、反引号不处理、CRLF、嵌套块注释（不嵌套）、
  紧邻空引号
- `_split_statements` 9 个（含 `begin_date` 不被误认成 `BEGIN`）
- `_classify` 22 种语句（11 个 DDL 类别 + DML + PL/SQL 块 + 空串 + 大小写 + 多余空白）
- `parse_sql_scripts` 19 组：空列表 / 空脚本 / 纯空白 / `None` 内容 / 多语句 /
  **11 种 isRollBack 取值**（`Y`/`y`/`true`/`TRUE`/`N`/`n`/`false`/空/`1`/`yes`/
  带空格 `Y`）/ 回滚与空混合 / 表名去重 / 大小写 / 注释里的 DDL / 字面量里的 DDL /
  PL/SQL 块 / `db_type=None`
- `build_sql_evidence_text` 9 组，含脚本原文 **1900 / 1901 字符**的截断边界

**`analyze.py`**（打桩比对外契约）：
- `analyze_root_cause`：返回列表 + **传给 `RootCauseAnalyzer.analyze` 的 segments**，
  覆盖 analyzer 不可用 / 无 segments / 无根因 / 多根因；`introduce_task_diff`
  有无 × `incident_context` 三态（None / 空 dict / 有内容）的 6 组注入组合
- `analyze_root_cause_deep`：返回 dict + **传给 `DeepRootCauseAnalyzer.analyze` 的
  `FaultAnalysisInput` 全字段**（12 个字段逐一打印）+ `degradations` 三元组
  （step/reason/impact）。7 种 task_data 形态覆盖三个单号键（`task_no` / `taskId` /
  `task_id`）、无单号、空串单号、全字段、snake_case 字段
- 5 条降级路径：`get_fault_analysis` 抛异常 / 图片证据抛异常 / 图片证据有内容 /
  `api_client=None` / 三者都正常
- `degradations=None` 时不崩
- **`analyzer.analyze()` 抛异常必须照常抛出**（不被降级吞掉）——这是 docstring
  明确承诺的语义，单独用一条用例锁住

### ⚠️ 一处差点写错：`try` 的范围包含了转换函数

第一版 `_collect_existing_analysis` 写成了：

```python
try:
    existing_api_data = await api_client.get_fault_analysis(task_no)
except Exception:
    ...降级...
    return ExistingFaultAnalysis()
return self._convert_api_to_existing_analysis(existing_api_data)
```

但旧代码的 `try` 里**同时包含** `_convert_api_to_existing_analysis(...)`：

```python
try:
    existing_api_data = await api_client.get_fault_analysis(task_no)
    existing_analysis = self._convert_api_to_existing_analysis(existing_api_data)
except Exception:
    ...降级...
```

也就是说**接口返回结构异常**（`get_fault_analysis` 返回了预期外的形状，转换时
`KeyError`/`ValidationError`）在旧版里也会被降级成空结论，新版则会直接炸掉整单。
把 `return self._convert_api_to_existing_analysis(...)` 移回 `try` 内即可。

**教训**：抽 `except` 块时，`try` 的**边界**和它的**内容**一样要逐字核对。
"把 await 单独拎出来"看起来更整齐，但顺手把转换挪到了保护域之外——这正是注释里
写着的"接口返回结构不可控"那个场景。

### 记录的其他坑

- **`SqlScript` 的定义在 `src/api/models.py`**，`sql_change_analyzer` 里只在
  `TYPE_CHECKING` 下导入它。对跑脚本 `sca.SqlScript` 直接 `AttributeError`。
  再次印证上一条经验：**先看 `TYPE_CHECKING` 块再写调用**。
- **`_ParsedScript` 里加了 `is_empty` 属性但没人用** —— 自造的死代码。删掉。
  重构时"顺手加个便利属性"要克制：没有调用方就不写。
- 表驱动 `_advance_one`（`(probe, handler)` 元组表 + `None` 哨兵）比三函数直写
  更绕且更容易错，试了一版就退回。**表驱动只有在"分支形状完全同构"时才划算**；
  这里开引号要返回 `quote`、注释不返回，形状不同构。

## [0.10.38] - 2026-10-25

### Changed — 技术债清理：`cli/review_check.py` 与 `rules/engine.py` 全部降到 CCN ≤ 5

`src/cli/review_check.py` 2 → **0**（`check` CCN 20、`_probe_llm_endpoint` CCN 6）。
`src/rules/engine.py` 4 → **0**（`check` CCN 20、`_match_with_context` CCN 14、
`_load_rules_from_yaml` / `_load_rules_from_json` 各 CCN 6）。
技术债基线 100 函数 / 40 文件 → **94 函数 / 38 文件**，`src/` 27 → **21**。
覆盖率 92.50% → **92.55%**。

`review_check.check`（CCN 20 / 79 行）拆成"一项一个函数"：
`_load_manager`（config）/ `_check_token` / `_check_llm` / `_check_embedding` /
`_check_configured_items`，每项返回 `(lines, required_failed)`。

`rules/engine.check`（CCN 20 / 47 行）拆成
`_collect_code_content` → `_collect_dev_content` → `_commit_parts`（收集阶段）
与 `_rule_violation` → `_should_scan` → `_context_gate_passes` / `_excluded`（判定阶段），
`check` 本体只剩 5 行。

**顺手消除的逐字重复（本轮真正降维护成本的部分）：**

- `_load_rules_from_yaml` 与 `_load_rules_from_json` 里各写了一遍**一模一样的 14 行
  `Rule(...)` 字段构造**。抽成模块级 `_RULE_FIELD_DEFAULTS` 映射表 +
  `_rule_fields()` 后，两个加载器各自只剩"读文件 + 调一个函数"。这不是纯美化：
  以前 YAML 侧加字段（`context_in_window` 就是这么加的）必须记得同步 JSON 侧，
  漏了就是"同一条自定义规则换个扩展名行为不同"。
- `_probe_llm_endpoint` 与 `_probe_embedding_endpoint` 的 URL/headers 拼接口径
  抽成 `_models_url_and_headers`。

### 等价性对跑

`review_check.py` **221 行**、`rules/engine.py` **300 行**，两轮均完全一致。

**`review_check.py` 判据**（CLI 出口）：退出码 + stdout 逐行 + stderr 逐行。
打桩覆盖 `ConfigManager`（正常 / 校验失败 / `ValueError`）、`APIClient.verify_token`
（正常 / `AuthenticationError` / `APIConnectionError` / `ServerError` / 未分类异常）、
`httpx.get`（200 / 302 / 401 / 403 / 404 / 500 / 503 / `ConnectError` /
`TimeoutException` / `HTTPError` / `ReadError`），并交叉组合 token×llm×embedding 的
失败矩阵。探测函数**绕过 CLI 直接调用**再跑一遍同样的状态码/异常矩阵——因为两个
探测对同一状态码的归类口径不同，只从 CLI 出口看不出内部差异。

**`rules/engine.py` 判据**：`check()` 返回值的 `rule_id / rule_name / severity /
message / evidence` 全字段。

- 内置规则全集快照（id/category/severity/enabled/pattern/context_pattern/
  exclude_pattern/context_in_window/options 键）
- 14 个代码样本（敏感信息、硬编码 token、单线程 vs 并发 ArrayList、subList、
  字符串拼接、try-with-resources vs 未关闭资源、SQL 拼接、循环内正则编译、
  equals 无 hashCode）逐条判定
- 7 种文件路径的跳过判定（`__tests__` / `test/` / `tests/` / `Test.java` /
  `.spec.ts` / `mocks/`）
- `code_changes` 只取 `new_content`（`old_content`、空串、测试文件、无 `file_path`）
- diff 行筛选：只有删除行 / 只有上下文行 / 新增行 / 多处新增 / 多文件 / 无 diff 头
- 500KB 截断的两个边界（超限 / 近限）
- 自定义规则 YAML 与 JSON 各 10 种加载（正常 / 空文件 / 无 `rules` 键 / 坏语法 /
  文件不存在）的返回条数 + 全字段快照
- 自定义规则装载后的实际判定：`context_in_window` 窗口内/外、`exclude_pattern`
  排除、`value_group`+`value_exclude` 后置排除、无 id 跳过、`enabled=False` 跳过、
  非法正则只告警
- `_context_in_window` 8 个窗口语义用例 + 2 个非法正则
- `_match_with_context` 10 个用例（无分组 / 上限 5 条 / 空行匹配 / 超长行截断 /
  value_group 命中与排除 / lastindex 越界 / 只有 group / 只有 exclude / 非法正则）

### 🔴 对跑抓到的真实行为变更：`config` 失败时会短路其余三项探测

第一版 `_load_manager` 在 `ConfigManager.load()` 抛异常时 `return None, ...`，
于是下游 `if manager is not None:` 把 token / llm-connect / embedding 三项**全部跳过**。

但改动前的行为是：`manager` 在 `try` 内**先构造再 load**，构造成功而 `load()` 失败时
它已非空 ⇒ **三项探测照常跑完**。对跑输出直接摊开差异：

```
--- config/校验失败
 exit 2
 out[0] FAIL config 凭据类 配置校验未通过（0 项，见下方明细）
-out[1] ok token 凭据有效                      ← 旧版有，新版没了
-out[2] ok llm-connect 网关可达（...）
-out[3] ok embedding 端点可达（...）
```

这是**用户体验上的退步**，不是"更严谨"：用户改一处配置就能一次看到所有问题，
短路后必须"修完 config 才能发现网关也连不上"，多跑几轮。

修复：`_load_manager` 在异常分支返回**已构造的 manager**（`manager: ConfigManager | None = None`
先声明，`except` 里 `return manager, ...`），并在 docstring 写明"这里不许写成
`return None` —— 那是行为变更"。这类"`None` 有两种含义（没构造出来 / 构造了但没通过）"
的坑，靠读代码很难发现，只有让新旧两版跑同一组输入才会暴露。

### 记录的其他坑

- **类名是 `RulesEngine` 不是 `RuleEngine`**。批量替换时按记忆写了 `RuleEngine`，
  ruff `F821` + mypy `name-defined` 立刻报出来。教训同前：`edit`/`sed` 改完立刻跑
  `ruff check` + `mypy`。
- **`Rule` 的 `description` 是必填字段**（无默认值）。对跑里构造 `Rule(id=..., name=...)`
  直接 `TypeError`。
- **`RulesEngine.__init__` 已经自动装载内置规则 + 自定义路径**，没有 `load_builtin_rules()`
  这个公开方法（只有私有的 `_load_builtin_rules`）；`load_custom_rules` 收的是**单个
  `Path`**（目录或文件），不是路径列表。对跑脚本按想象调 API 会连错三处。
- **`httpx` 的 `ReadError` 是 `HTTPError` 的子类但不是 `ConnectError`/`TimeoutException`**，
  用来验证"第三类兜底 except"这一分支确实可达。

## [0.10.37] - 2026-10-25

### Changed — 技术债清理：`api/server.py` 的 3 个超标函数降到 CCN ≤ 5

`src/api/server.py` 3 → **0**（`_recover_jobs` CCN 19、`lifespan` CCN 20、
`create_app` CCN 15 / 112 行）。
技术债基线 103 函数 / 41 文件 → **100 函数 / 40 文件**，`src/` 30 → **27**。
覆盖率 92.40% → **92.50%**。

| 超标函数 | 原 CCN | 拆分去向 |
|---|---|---|
| `lifespan` | 20 | `_validate_config_or_refuse_startup` / `_acquire_worker_lease` / `_start_job_worker` / `_shutdown_once` / `_shutdown_resources` |
| `_recover_jobs` | 19 | `_paginate_job_ids` / `_callback_undelivered` / `_resume_running_jobs` / `_resubmit_pending_jobs` / `_redispatch_undelivered_callbacks` |
| `create_app` | 15 | `_build_app`（+`_OPENAPI_TAGS` 常量）/ `_initial_state` / `_add_cors_middleware` / `_hide_disabled_docs` / `_setup_job_infrastructure` |

真正的收益点：**同一个分页循环在 `_recover_jobs` 里被逐字写了三遍**（running 一
遍、pending 一遍、每个终态状态又一遍）。抽成 `_paginate_job_ids(store, status)`
后这三份合并成一份，`_recover_jobs` 从 62 行降到 12 行，而且"先分页收齐再执行"
这条 delphi R1-C 约束从此只需要在一处保证。

`_shutdown_once` 用 `inspect.isawaitable(result)` 同时承接同步
（`store.close` / `lease.release`）与异步（`runner.shutdown` / `notifier.aclose`）
两类清理函数——原来 4 段 `try/except` 只有日志标签不同，形状完全一样。

### 等价性对跑

**299 行**完全一致。判据：

- `create_app(...)` 的产物：**路由表**（path + methods + 路由类名）、`app.state`
  的 6 个关键字段、`app.openapi()` 的 tags 与 paths
- docs 关闭/开启时 `/docs`、`/redoc`、`/openapi.json` 的状态码
- job 基础设施 6 种参数组合下的 state 快照（store/notifier/runner 有无）
- **双进程租约**：同一 lock 路径起两个 app，第二个必须 `worker_enabled=False`、
  `job_runner` 被清空
- `_recover_jobs` 的**调用序列**：`runner.submitted`、`notifier.dispatched`（含
  payload）、`store.calls`（list/reset 的顺序与页码）。10 种场景覆盖全空 /
  仅 running / 仅 pending / running 分三页 / running+pending / 各终态回调 /
  已 delivered / 已 give_up / 无 callback_url / 四者混合
- 分页边界：`total ∈ {0, 1, 50, 100, 201}` 与 `page_size=20` 交互下的
  `submitted` 数量、`reset_unmatched` 次数、实际请求的页码序列
- `parse_environment_list` 7 种输入 × 有无 default、
  `parse_environment_bool` 7 种输入 × 有无 default（含 5 种抛 `ValueError` 的）

### 记录：`拒绝启动` 这条断言的坑

`lifespan` 的 fail-closed 分支会抛 `RuntimeError("拒绝启动：...")`。对跑里我先写
`log("  EXC", type(e).__name__)`、`log("  message-has-refuse", "拒绝启动" in msg)`，
然后断言输出里含 `拒绝启动`——**这条永远失败**，因为那句话只出现在
`msg` 变量里，而我只打了布尔值。补一行 `log("  message", msg)` 才通过。

**教训**：断言某个字符串出现过时，要确认它**真的被打印进了输出**，而不是只被
`in` 检查过。这和之前"`EXC EmbeddingError` 断言写错"是同一类错误的另一种形态——
自检逻辑本身也要被验证。

### 记录的其他坑

- **`config/config.yaml` 自带凭据**，所以 `validate_config=True` 的真实校验是**通过**的，
  "拒绝启动"分支根本进不去。对跑必须 monkeypatch `ConfigManager.load` 抛
  `ConfigValidationError` 才能覆盖那段文案与异常链。
- **随机临时目录路径混进输出**：`job_output_root` 用了 `tmp_path/outx`，两次运行
  目录名不同 ⇒ `Compare-Object` 每次都报差异。要把 `tmp[a-z0-9_]+` 归一化成 `<tmp>`。
  这与"`job_id` 是 uuid"同性质：**凡是随机/临时路径都要在打印前归一**。
- **子串断言会被自己的截断吃掉**：`log()` 原来把每行截到 700 字符，长异常消息被切断后
  里边的关键词就查不到了。要么放宽截断，要么别把关键词放在长行的尾部。

## [0.10.36] - 2026-10-25

### Changed — 技术债清理：`api/routes/reviews.py` 的 4 个超标函数降到 CCN ≤ 5

`src/api/routes/reviews.py` 4 → **0**（最重 `upload_review_file` CCN 22 / 177 行）。
技术债基线 107 函数 / 42 文件 → **103 函数 / 41 文件**，`src/` 34 → **30**。

| 超标函数 | 原 CCN | 拆分去向 |
|---|---|---|
| `upload_review_file` | 22 | `_check_xlsx_filename` / `_check_conclusion_mode` / `_parse_column_mapping` / `_reject_declared_oversize` / `_read_upload_bytes` / `_parse_uploaded_xlsx` / `_check_parsed_task_ids` / `_parse_job_options` + 三个错误构造函数 |
| `download_job_file` | 9 | `_check_download_job_id` / `_check_download_name` / `_resolve_download_target` |
| `_normalize_task_ids` | 6 | `_normalize_one_task_id` + `_invalid_task_id` |
| `get_review_job_result` | 6 | `_get_job_or_404` + `_job_not_found` |

收益点不只是分支搬家：上传端点的 6 处 `raise HTTPException(...)` 内联字典
（400 × 4、413 × 2、422 × 4）原本各写一遍同样的三段结构，改成
`_upload_bad_request` / `_upload_unprocessable` / `_file_too_large` 三个构造器后，
"哪个错误码配哪个 status"这件事集中成三处，改一处即改全部。

### 等价性对跑

**390 行**完全一致。判据是 HTTP 状态码 + 响应体 `detail.error` / `detail.message` /
`detail.detail` 的每个字段（不是内部调用序列）——因为这些端点对外的契约就是响应体，
内部怎么拆不影响它。覆盖：

- 503（job 基础设施未配置）：5 个端点各一遍
- `_normalize_task_ids` 15 种输入：正常、空、bool（True/False）、非数字、空串、
  Unicode 数字（`²`）、全角数字、负数、小数、`2^63`、`2^63-1`、int 超界、混合、
  None —— 逐个比 `error` + `message` + `status_code`
- `list_review_jobs` 分页归一：8 种 query（`page=0`/`-5`/`abc`、
  `page_size=0`/`99999`/`1`、`status_filter`）
- `get_review_job_result`：404 / 409（running）/ 6 种终态与非终态 / 空 task 列表
- `download_job_file`：正常两个文件 / 不存在 / `../` / `..\` / `sub/../../` /
  大写 job_id / 31 位 / 非 hex 字符 / 300 字符文件名
- `upload_review_file`：文件扩展名 4 种、`conclusion_mode` 5 种、
  `column_mapping` 7 种、`callback_url` 4 种、`options` 5 种、
  声明超限 Content-Length、真实超限（临时收紧 `_MAX_UPLOAD_BYTES` 到 4）、
  分块读取、两类解析异常（monkeypatch `parse_review_file`）、
  成功受理全字段、无有效单号 422、无法识别格式 422

### 🔴 记录：`InvalidFilePath` 是不可达的防御性兜底

`download_job_file` 里"解析后路径逃出 job 输出目录"那条 400 分支，新旧两版**都走不到**：
`name` 带 `/`、`\`、`..` 的任何组合都会先被上一条 `InvalidFileName` 拦掉；
而通过检查的 `name` 全是单段文件名，`(base / name).resolve()` 之后 `base` 必然是
`target` 的祖先。对跑把这个观察显式打进了输出
（`### InvalidFilePath-reached False`），新旧一致。

不删它（纵深防御，且 `Path.resolve()` 的行为依赖平台），但**不得把它算进测试覆盖的分支**。

### 记录的其他坑

- **写桩时 `asyncio.to_thread` 的替身必须是 coroutine**：第一版写成
  `def to_thread_stub(fn, *a): return fn(*a)`，于是 `await` 拿到的是 `boom()` 返回的
  coroutine 本身，报 `AttributeError: 'coroutine' object has no attribute 'task_ids'`。
  替身要 `async def` 且内部 `await fn(...)`。
- **对跑必须屏蔽随机 id**：`job_id` 是 `uuid4().hex`，直接打进输出会让
  `Compare-Object` 每次都是"有差异"。要把它替换成定值（`<uuid>`）**而不是删掉**——
  删掉就看不出"这个字段存不存在"了，那是契约的一部分。
- **`TemporaryDirectory` 清理时数据库句柄还开着**：`TestClient` 必须在
  `with TemporaryDirectory()` **内部**用 `with client:` 关闭，否则 Windows 报
  `PermissionError: [WinError 32] 另一个程序正在使用此文件`。

## [0.10.35] - 2026-10-25

### Changed — 技术债清理：`requirement_context.py` + `processor.py` 的 2 个超标函数降到 CCN ≤ 5

`src/analyzer/requirement_context.py` 1 → 0（`fetch_requirement_context` CCN 27），
`src/preprocessor/processor.py` 1 → 0（`_extract_segments` CCN 24 / 143 行）。
技术债基线 109 函数 / 44 文件 → **107 函数 / 42 文件**，`src/` 36 → **34**。

| 超标函数 | 原 CCN | 拆分去向 |
|---|---|---|
| `fetch_requirement_context` | 27 | `_task_keys` / `_collect_test_case_ids` / `_collect_parent_task` / `_usable_parent` / `_collect_requirement_chain` / `_apply_introduce_fallback` / `_collect_requirement_detail` / `_note_missing_description` |
| `_extract_segments` | 24 | `_extract_doc_segments`（标题/描述/需求/设计，表驱动）/ `_extract_dev_segments` / `_extract_test_segments` / `_extract_production_segments` / `_append_indexed` / `_append_labelled` + 模块级 `_simple_segment` / `_indexed_segment` / `_commit_text` / `_review_text` |

### 等价性对跑

- `requirement_context.py`：**319 行**完全一致。比 `RequirementContext` 全部字段
  （`source` / `requirement_no` / `requirement_title` / `requirement_desc` /
  `test_case_ids` / `data_gaps` 的顺序与文案）+ api_client 被调用的方法与参数序列。
  覆盖 api_client 为 None、内部 ID 六种形态（int/数字串/非数字串/None/浮点/bool）、
  三套 task_data 字段名回退、父单八种形态、引入单五种回退、需求详情六种结果、
  五种失败组合、`degrade_requirement_gaps` 六种输入。
- `processor.py`：**179 行**完全一致。比 `ProcessedTask` 的 segments 顺序 + 每段
  全字段 + `combined_text` + `metadata`。覆盖全空 / 单字段 / 空串边界、开发四类
  提交（无 diff / 恰好 2000 / 2001 字符 / 有变更文件 / 无）、评审通过与否、
  测试用例、生产四段全组合与空串、六种截断上限、时间字段有无、process_batch
  顺序与空列表。

### 🔴 对跑抓到并修掉：`_as_int_id` 少了 `int()` 一次，`True` 不再是 `1`

抽 `_as_int_id` 时写成：

```python
if isinstance(value, int):
    return value          # ← 漏了 int(value)
```

`bool` 是 `int` 的子类，`isinstance(True, int)` 为真，所以旧版走 `int(internal_id)`
会把 `True` 变成 `1`；新版原样返回 `True`，对跑立刻抓到
`test_cases(True)` vs `test_cases(1)` 的差异。若内部 ID 是真值布尔，
`get_related_test_case_ids(True)` 与 `get_related_test_case_ids(1)` 在 HTTP
序列化上可能不同（`true` vs `1`）。已补 `int(value)` 并把这个理由写进 docstring。

**教训**：`isinstance(x, int)` 通过后仍要真的 `int()` 一次——`bool` 会从这条缝里进来。

### 记录的其他坑

- **`_extract_production_segments` 差点改掉片段顺序**：第一版把"现象"和"解决方案"
  合并成一个 `(type, value, prefix)` 表驱动循环，结果 `resolution` 排到了
  `logs` / `stack_traces` **之前**。片段顺序会进 `combined_text`、进而影响向量，
  是**可观测行为**。已改回"标量段单独调 `_append_labelled`、列表段调
  `_append_indexed`"，把顺序写死并在 docstring 里注明"这里不许表驱动"。
- **对跑桩的哨兵值**：`run_case(client=None)` 最初写成
  `c = client if client is not None else FakeClient(...)`，于是"测 api_client 为 None"
  永远测不到（被替换成了桩）。改用 `"_default_"` 哨兵区分"没传"与"显式传 None"。
  自检立刻发现了这点（`calls` 不为空、`source` 不为空），否则那条最重要的
  降级分支根本没有被对跑覆盖。
- **`TaskInfo` / `CommitInfo` / `CodeReview` / `ProductionInfo` 的必填字段**：
  `title`、`create_time`、`commit_id`、`message`、`time`、`incident_time` 都是必填。
  对跑构造 fixture 时逐个补齐（`create_time` 还接受不了 `None`，只能给真 datetime）。

## [0.10.34] - 2026-10-25

### Changed — 技术债清理：`embedding/generator.py` 的 4 个超标函数降到 CCN ≤ 5

`src/embedding/generator.py` 4 → **0**（最重 `embed_batch` CCN 28）。
技术债基线 113 函数 / 45 文件 → **109 函数 / 44 文件**，`src/` 40 → **36**。

| 超标函数 | 原 CCN | 拆分去向 |
|---|---|---|
| `embed_batch` | 28 | `_split_cached`（三分类：空文本/命中/未命中）/ `_embed_uncached`（按 provider 分派）/ `_fill_one_by_one`（视觉模型逐条）/ 模块级 `_compact` / `_fill` |
| `embed_text` | 14 | `_cache_hit_or_validate` / `_guarded_single_call` / `_single_remote_call`（视觉 vs 通用分派）/ `_store_and_return` / 模块级 `_raise_translated` |
| `_local_embed_single` | 7 | 模块级 `_hash_vector`（与 `_local_embed_batch` 内那份**逐字重复**的实现合并） |
| `_get_client` | 6 | 模块级 `_OPENAI_COMPATIBLE_PROVIDERS` 常量 / `_ZHIPU_BASE_URL` 常量 / `_make_openai_client` |

顺带消掉的三处重复形状（这才是真正的降 CCN 收益点）：

- `embed_batch` 前半段"有缓存 / 无缓存"两个分支除了 `self._cache.get(text)`
  之外**逐字相同**，合并成 `_split_cached` 后 `self._cache is not None` 这个判断
  从 6 处降到 2 处（`_cached` / `_store` 各一处）。
- `_local_embed_single` 与 `_local_embed_batch` 里的 SHA256 向量化是**同一段代码写了两遍**
  （一处闭包 `text_to_vector`、一处循环体），合并成模块级 `_hash_vector`。
- `embed_text` 与 `_embed_batch_internal` 的 `except` 块形状相同，抽出 `_embedding_error`
  只负责造异常，**打点顺序仍留在各自的 except 里**（两者对 `rate_limiter.record_failure()`
  的处理不同，见下）。

### 等价性对跑

391 行输出，新旧版本 `Compare-Object` **完全一致**。判据逐条比：

- 返回值本身
- 缓存键集合（`LRUEmbeddingCache._cache` 的 keys）
- 熔断器 `record_success` 次数 / `record_failure` 记录的异常类型序列
- 限流器 `acquire` / `record_success` / `record_failure` 计数
- 抛出的异常类型 + `.context` 键值 + `.__cause__` 类型
- 实际发出的 HTTP 请求（url / payload / headers / timeout）

覆盖 5 个 provider × 3 种文本（空串/纯空白/正常）、4 个 provider × 5 种批量
（空列表/全空/正常/混合/单元素）、缓存开关、熔断打开、远程 RuntimeError、
远程 ValueError、client 造不出来、sentence-transformers 单条与批量、
zhipu 固定 base_url、火山视觉 base_url 的四种形态与 HTTP 404、`close()` 幂等、
`get_dimension` / `cosine_similarity` / `embed_tasks`。

### 🔴 记录：`embed_text` 与 `_embed_batch_internal` 的失败打点**不是**同一套

两者 `except` 块看起来一样，但 `embed_text` 在失败时调
`self._rate_limiter.record_failure()`，而 `_embed_batch_internal` **不调**。
所以只共享了"造异常"那一步，没把打点一起收进公共函数 —— 否则会给批量路径
凭空多记一次限流失败，那是行为变更。对跑里 `batch/remote-err` 用例专门比了
`limiter` 的三个计数，确认批量失败后限流器状态还是 `(0, 0, 0)`。

### 记录的其他坑

- **块替换又吃掉了一个 `def` 行（第 5 次）**：补 `_raise_translated` 时
  `old_string` 用的是 `def _compact(...)` 那一行，`new_string` 却没把它写回去，
  `_compact` 只剩函数体、注释悬空。`ruff check` 立刻报 `F821 Undefined name`
  才被发现。这次是按"块替换后立刻 lint"的纪律抓到，没有流到测试阶段。
- **`Callable` 只用于注解**：写进 `from collections.abc import Callable` 会触发
  `TC003`（应移入 type-checking 块）。移进已有的 `TYPE_CHECKING` 块即可。
- **`_make_openai_client` 的 `base_url` 必须允许 `None`**：`self.base_url` 的类型是
  `str | None`，改动前是直接透传给 `AsyncOpenAI(base_url=...)` 的。收紧成 `str`
  会让 mypy 报 `arg-type` —— 而这个 `None` 是真实可能出现的（配置没给 base_url）。
- **对跑脚本的自检断言写错了格式**：`log()` 把每个参数单独 `repr` 后空格相连，
  所以输出是 `'EXC' 'EmbeddingError' '...'`，而我按 `EXC EmbeddingError` 去查，
  断言失败。**教训：自检断言本身也会骗人** —— 当时第一反应是"代码没走到那条分支"，
  实际是断言写错。后来改成先打印 OUT 再看，才发现分支走了。

## [0.10.33] - 2026-10-25

### Changed — 技术债清理：`streamlit_app.py` 的 13 个超标函数全部降到 CCN ≤ 5

`src/ui/streamlit_app.py` 13 → **0**（该文件是 `src/` 里最后一个待清理文件）。
技术债基线 126 函数 / 46 文件 → **113 函数 / 45 文件**，`src/` 53 → **40**。
最大的一处 `_render_single_detail` 原为 **CCN 69 / 187 行**，是 `src/` 里最大的超标函数。

| 超标函数 | 原 CCN | 拆分去向 |
|---|---|---|
| `_render_single_detail` | 69 | `_render_root_causes` / `_render_violations` / `_render_violation_review` / `_render_delphi_review` / `_render_conclusion_review` / `_render_improvements` / `_render_deep_root_causes` / `_render_image_evidence`（各自再拆条目级渲染器；裁决文案与优先级文案移到模块级常量表） |
| `_render_detail_table` | 19 | `_LinkedFilters` + `_FilterPicks` 数据类 / `_echo_link_captions` / `_render_filter_controls` / `_render_search_box` / `_build_mask` / `_echo_empty_result` / `_render_detail_dataframe` |
| `_render_sidebar` | 13 | `_render_scope_selector` / `_render_annotation_panel` / `_render_batch_stats` / `_unique_urid_total` / `_scope_options` |
| `_scatter_selected_urid` | 12 | `_event_first_point` / `_scatter_urid_from_groups` / `_scatter_urid_from_hover` |
| `_render_report_section` | 9 | `_cache_db_path` / `_load_report_content` / `_render_report_preview` / `_render_report_download` |
| `_render_review` | 8 | `_render_review_body` / `_render_charts`（`_ChartEvents` 数据类）/ `_scope_label` / `_render_metric_row` |
| `_render_cluster_scatter` | 8 | `_build_scatter_figure` / `_register_scatter_groups` / `_groups_by_label` |
| `_filter_records_by_batch` | 7 | `_batch_urids` / `_find_batch`（`_batch_name` / `_batch_count` 一并复用 `_find_batch`） |
| `_pareto_selected_cause` / `_improvement_selected_measure` | 7 / 7 | 两者原本是**逐字重复**的两份实现，合并到 `_event_first_bar_x` |
| `_violation_selected_rule` | 7 | `_event_first_row_index` / `_event_selection` |
| `_render_recurrence_panel` | 6 | `_recurrence_panel_df` |
| `_get_selected_urid` | 6 | `_event_first_row_index` |

### 等价性对跑

70 个场景 / **519 行** `st.*` 调用序列，新旧版本 `Compare-Object` **完全一致**。
判据是"对 `st` 的可观测副作用序列"（含 `sidebar.*` 与 `expander` / `columns` 的上下文归属），
不比较内部辅助函数。

### 🔴 记录：`_event_first_row_index` 差点"顺手变得更稳健"

抽 `_event_first_row_index` 时把 `int(rows[0])` 的转换一起挪了进去，并在里面
`try/except (TypeError, ValueError)` 兜底。对跑当场发现差异：

- 旧版：`selection={"rows": ["x"]}` → `filtered.iloc["x"]` 抛
  `TypeError: Cannot index by location index with a non-integer key`，未捕获，直接冒泡。
- 新版（当时）：返回 `None`，页面继续往下渲染。

**"更稳健"= 行为变更**，不属于重构范围。已退回原语义（`_event_first_row_index`
原样返回 `rows[0]`，让调用方的 try 决定兜底），并把这个理由写进它的 docstring。
这是"抽函数时把防御性检查一起挪位"的第 2 次踩坑。

### 记录的其他坑

- `_build_mask` 的第一版把七个条件拆成 `_dropdown_conditions` + `_checkbox_conditions`，
  但搜索掩码和散点联动的**叠加顺序**（search 最先、urid 最后）是旧版显式写死的。
  改成 `list.insert(0, ...)` / `list.append(...)` 保住顺序，对跑把 9 组筛选组合
  逐一比对行数确认。
- `_render_report_section` 第一次拆完后 CCN 反而**升到 9**（多于原来的 5）。
  原因是只把 `try` 块挪走、判定逻辑还留在原地，等于把一段直线代码换成了"主函数判 4 次
  + 辅助函数再判 4 次"。拆完必须重新量一遍，`lizard` 不会告诉你"拆失败了"。

## [0.10.32] - 2026-10-24

### Changed — 技术债清理：`code_change_analyzer.py` + `review_entry.py` 的 8 个超标函数降到 CCN ≤ 5

`src/analysis/code_change_analyzer.py` 4 → 0，`src/cli/review_entry.py` 4 → 0。
技术债基线 134 函数 / 48 文件 → **126 函数 / 46 文件**，`src/` 61 → **53**。

| 文件 | 超标函数 | 拆分去向 |
|---|---|---|
| `code_change_analyzer.py` | `_llm_analyze_changes` 13 | `_diff_preview` / `_build_llm_prompt` / `_invoke_provider` / `_resolve_coroutine` / `_prepare_llm_prompt` |
| | `generate_analysis_text` 10 | `_diff_stats_text` / `_file_types_text` / `_modules_text` / `_patterns_text` / `_summary_parts` |
| | `parse_commits` 6 | `_commit_timestamp` / `_to_code_change` |
| | `identify_changed_modules` 6 | `_module_of` |
| `review_entry.py` | `review` 13 | `_resolve_profile` / `_echo_degradations` / `_echo_failure` / `_write_reports` / `_run_single` / `_merge_entry_facts` / `_finish` |
| | `_skill_degradations` 10 | `_KEYWORD_DEGRADED_NOTE` / `_NO_LLM_NOTE` / `_delphi_skip_reason` / `embedding_provides_vectors` / `delphi_was_skipped` |
| | `_parse_formats` 7 | `_parse_one_format` / `_format_choices` / `_dedupe` |
| | `_preflight_or_exit` 6 | `_CREDENTIAL_HINT` / `_exit_missing_key_for_llm` / `_exit_missing_key_for_delphi` / `_warn_review_skipped` / `_review_enabled` |

### 记录的坑

- **`review_entry.py` 里没有 `import Any`**。抽出的两个辅助函数先用 `Any` 做注解，
  ruff `F821` 与 mypy `name-defined` 同时报。改用真实类型（`AppConfig` /
  `EmbeddingConfig` / `DegradationNote` / `PipelineResult`）后两条都消失 ——
  `from __future__ import annotations` 已存在，所以把 `AppConfig` / `EmbeddingConfig`
  放进 `TYPE_CHECKING` 块即可，不会引入运行期导入。
- **`_llm_analyze_changes` 的 `hasattr` 检查顺序**：旧版先判 `_llm_provider` 真值、
  再组装 prompt、最后才 `hasattr(..., "generate")`。合并成一个前置检查后三条仍都在
  同一条"返回空串"的出口上，但**只要有一条落到不同出口就是行为变更**，所以
  对跑把 `generate` 签名、返回 None、返回超长串、抛异常、在运行中的事件循环里调用
  这几种都单列了用例。
- 抽取辅助函数时用 `edit` 做块替换，**两次把 `def` 与 docstring 留成了孤儿**
  （一次是 `_llm_analyze_changes` 被重复插入，一次是 `_prepare_llm_prompt` 覆盖掉
  了原本的 `def` 行）。两次都是 `ruff check` / `mypy` 立刻报语法或未定义才发现的。
  规则：块替换后立刻跑 `ruff check` + `mypy`，不要攒着最后一起跑。

### 等价性举证

`git stash` 前后对跑，`Compare-Object` 逐字节一致，**71 条**：
`parse_commits` 11 种（ISO+Z / 无 Z / 非法 ISO / datetime 对象 / int 时间戳 / None /
缺键 / list / files_changed 非列表 / 混合多 commit）、`analyze_diff` 8 种（空 / git 格式 /
研发云格式 / 新增文件 / 删除文件 / 只有 hunk / 双文件 / 无标记）、
`detect_file_types` 与 `identify_changed_modules` 各 1 组（含大写扩展名、`.tar.gz`、
Windows 反斜杠、`tests/` 排除）、`generate_change_summary` 3 种、
`extract_code_patterns` 5 种、`generate_analysis_text` 5 种、
`_llm_analyze_changes` 14 种（无 provider / 无 generate / 双参签名 / 单参签名 /
async 签名 / 抛异常 / 无 diff / 无 commit / 超长回复 / None 回复 / 超长 diff /
缺 files_changed / 六条 commit / 在已运行的事件循环内调用）、
`_parse_formats` 16 种、CLI 端 4 种（无参、`--help` 全文、pdf、未知格式）——
CLI 端比的是**退出码 + 控制台全文 + 异常类型**。

全量：**2859 passed + 1 xfailed / 3 skipped**，覆盖率 92.26% → **92.29%**。

## [0.10.31] - 2026-10-24

### Changed — 技术债清理：`image_evidence.py` + `review/base.py` 的 8 个超标函数降到 CCN ≤ 5

`src/analyzer/image_evidence.py` 4 → 0，`src/analyzer/review/base.py` 4 → 0。
技术债基线 142 函数 / 50 文件 → **134 函数 / 48 文件**，`src/` 69 → **61**。

| 文件 | 超标函数 | 拆分去向 |
|---|---|---|
| `image_evidence.py` | `get_image_evidence` 11 | `_task_urid` / `_read_images` / `_evidence_text` / `_evidence_payload` |
| | `download_images` 9 | `_download_one` / `_image_dest` / `_usable` |
| | `_load_cached_evidence` 9 | `_read_evidence_cache` / `_is_stale` / `_evidence_lines` |
| | `_vision_read` 6 | `_image_data_url` / `_call_vision` |
| `review/base.py` | `_review_candidate` 11 | `_unanimous_verdict` / `_flatten` / `_diverged_item` |
| | `build_context_window` 10 | `_locate_evidence_lines` / `_first_hit` / `_format_numbered` |
| | `parse_verdict_json` 8 | `_strip_code_fence` / `_as_dict_or_none` |
| | `_collect_round.ask` 8 | `_ask_one` / `_build_user_prompt` / `_round_feedback` / `_failure_opinion` |

### 记录的坑

- **`download_images` 的"可用"判据是"存在且非空"**，不是"存在"。重构时先用
  `dest.exists()` 收口两条 append 分支，零字节文件会被当成下载成功 —— 已改回
  `_usable()` = `exists() and st_size > 0`，并让断点续传与下载后校验共用同一个判据。
- **对跑脚本第一版是假通过**：占位符夹具写成 `https://x/cos-devspace/...`，而
  `_PLACEHOLDER_RE` 只认 `${tenantCosEndpoint}` 与 `https://dev.iwhalecloud.com` 两种前缀，
  `extract_image_refs` 全程返回 `[]` ⇒ 下载/读图链路一次都没执行，31 条用例几乎全是
  "两边都返回空"。已在脚本头部加**夹具自检**（`assert extract_image_refs(PH)` +
  打印 mock 是否真的替换成功），通过后链路才真正跑到。
- `DelphiReviewerBase._parse_opinion` 是**同步**方法，对跑脚本里写成 `async def` 会得到
  `'coroutine' object has no attribute 'verdict'`；7 条 review 用例一开始全报这个。

### 等价性举证

`git stash` 前后对跑，`Compare-Object` 逐字节一致，**94 条**：`download_images` 10 种
（无引用 / 成功 / 404 / 空 body / 抛异常 / 续传命中非空 / 续传命中空文件 / 无扩展名 /
`${tenantCosEndpoint}` 形态 / 两图）、`get_image_evidence` 20 种（三种单号键名 / 缓存命中 /
缓存含 `real_root_cause` / 缓存条目 content 为空 / 缺 `image_evidence` 键 / 描述 hash 变更 /
无 hash / JSON 损坏 / 非 dict / 下载失败 / 视觉返回空串 / 视觉返回 None / 空 API key 等）、
`build_context_window` 10 种、`parse_verdict_json` 16 种、多轮共识循环 7 种
（首轮一致 / 次轮一致 / 三轮仍分歧 / 三专家 / 单专家 / 一位专家抛异常 / max_rounds=1）。
比较面包含返回值、写入磁盘的文件树与 JSON 内容、真实发起的 URL、视觉调用次数。

全量：**2859 passed + 1 xfailed / 3 skipped**，覆盖率 **92.18% → 92.26%**。

## [0.10.30] - 2026-10-24

### refactor: `src/cli/commands/analyze.py` 5 个超标函数全部降到 CCN ≤ 5

| 原函数 | 原 CCN | 拆分后的职责划分 |
|---|---|---|
| `_save_cluster_report` | 17 | `_cluster_members` / `_cluster_summary_text` / `_to_cluster_report` / `_overall_summary` / `_cluster_report_path` / `_cluster_metrics` / `_as_int` |
| `analyze_clusters` | 15 | `_cached_task_ids` / `_run_pipeline_coroutine` / `_clusters_by_task` / `_cluster_distribution_table` / `_cluster_report_lines` / `_output_file` |
| `analyze_single` | 9 | `_result_table` / `_result_rows` / `_segment_count` / `_top_labels` / `_single_report_path` |
| `analyze_batch` | 6 | `_excel_task_ids` / `_cached_task_ids` |
| `_run_batch_analysis` | 6 | `_report_cluster_outcome` / `_report_batch_outcome` |

### 🔴 差点把两种退出码合并成一种

`analyze_batch --excel` 的旧实现在 Excel 分支上有**两条不同的出口**：

```python
try:
    task_ids = read_task_ids_from_excel(excel)
except (FileNotFoundError, ValueError) as e:
    console.print(f"[red]{e}[/red]")
    raise typer.Exit(1) from None      # ← 读取失败：exit 1

if not task_ids:
    console.print("[yellow]Excel 中未找到有效的故障单号[/yellow]")
    return                             # ← 读到但没单号：exit 0
```

抽 `_excel_task_ids` 时最自然是"都返回 `[]`、调用方统一判空"——那会把
"Excel 里没有有效单号"从 **exit 0** 改成 **exit 1**，等于把一次正常的信息性
退出变成失败。已改成三态：

| 情形 | 返回 | 调用方 |
|---|---|---|
| 读取失败 | `None` | `raise typer.Exit(1)` |
| 读到但无有效单号 | `[]` | `return`（exit 0） |
| 正常 | 非空 `list` | 继续分析 |

### 其余如实保留的行为

- **`_run_pipeline_coroutine`** 把各处重复的 `try/finally: await pipeline.close()`
  收口。`close()` 的时机与旧实现完全一致（同一个 `asyncio.run` 内、异常照常上抛），
  对跑覆盖了 `run_single` / `run_clustering` / `run_batch` 三条路径的抛异常用例。
- **`analyze_clusters` 里的重复导入**（函数内 `from src.analyzer import
  AnalysisPipeline, PipelineConfig`）已删除，改用模块级导入 —— 两者是同一个类，
  但 `PipelineConfig(use_cache=True, use_llm=False)` 的参数**保留原样**（模块级
  其他地方用的是 `use_llm=True`），这是有意为之。
- **`ClusterReport` 提升到模块层**：它既在注解里、又在构造时用到，`TYPE_CHECKING`
  会触发 ruff `TC004`，字符串注解会触发 `F821`/mypy `name-defined`。模块层导入是
  唯一同时满足两条的选择（`src/report/models.py` 不导入任何 `src` 模块，无循环风险）。
- `ReportGenerator` / `BatchReport` 仍保持函数内延迟导入（沿用原行为）。

### 等价性举证

60 条用例，`Compare-Object` 逐字节一致（`git stash` 前后对跑）。
这批是 CLI 命令，所以比的是**退出码 + 控制台全文 + 落盘文件路径与内容**，
pipeline / 缓存 / config 全部用假对象替换：

- `analyze_single` 6 种（正常、结果全空、仅 preprocessed、无 segments 键、
  error、pipeline 抛异常）× 输出到目录 / 输出到文件 / 不输出
- `analyze_batch` 12 种（clusters 模式 6 + 逐单模式 6：无缓存、无 output、
  output 目录、output 文件、错误结果、pipeline 抛异常、全部报告为空、空结果列表）
- `analyze_batch --excel` 4 种（ok / 空 / 文件不存在 / 内容非法）——**退出码是本批重点**
- `analyze_clusters` 7 种（无缓存、无 output、output 目录、output 文件、错误结果、
  错误+无 output、抛异常）
- `_save_task_reports` / `_report_target_dir` 的直接行为

### 记一笔：测试桩把"假类"和"函数内导入"打架，造出 10 条假差异

`analyze_clusters` 旧版在函数体内写 `from src.analyzer import AnalysisPipeline`。
我只在 `mod.AnalysisPipeline` 上打补丁，旧版仍然拿到**真类**，于是去读假 config 的
`cache.ttl` 并崩掉 —— 对跑报了 10 条 `TypeError`/`AttributeError` 差异，全部与我的
重构无关。

修法：`patch_pipeline()` 同时改 `mod.` 与 `src.analyzer.` 两个名字。

**判据：被测代码里有函数内 `import` 时，打补丁必须打到"它 import 的那个模块"上，
而不是"它所在的那个模块"上。**

同时补了脚本自检：`assert len(OUT) >= 50`，防止两边都崩 → 都是空输出 → 报 IDENTICAL
的假通过（这次差点就发生了）。

## [0.10.29] - 2026-10-24

### refactor: `src/feedback/recurrence_detector.py` 6 个超标函数全部降到 CCN ≤ 5

| 原函数 | 原 CCN | 拆分后的职责划分 |
|---|---|---|
| `detect` | 12 | `_warn_if_degraded_in_loop` / `_resolve_ids` / `_patterns_from_clusters` |
| `_build_pattern` | 11 | `_timeline` / `_max_severity` / `_task_timestamp` |
| `_cosine_similarity` | 9 | `_usable_vector_pair` / `_norm_of` |
| `_cluster_by_similarity` | 8 | `_similar_unassigned` |
| `_aggregate_keywords` | 6 | `_keyword_text` / `_count_tokens` |
| `_parse_timestamp` | 6 | `_to_datetime`（只解析，不做时区归一） |

### 🔴 三处"差一点改写既有行为"的点，全部如实保留

**① `datetime.now()` 被调用两次，不是一次**

`_build_pattern` 的旧写法是两条**独立**表达式：

```python
first_seen = min(parsed_ts) if parsed_ts else datetime.now()
last_seen  = max(parsed_ts) if parsed_ts else datetime.now()
```

无时间戳时 `datetime.now()` 被调用**两次**（值通常只差几微秒）。抽
`_timeline` 时最自然是 `now = datetime.now(); return now, now` —— 更整洁，
但把两次取值合并成了一次。已如实复刻两次调用并在注释里说明。

**② 余弦相似度的求和顺序不能变**

`_cosine_similarity` → `_norm_of` 时把 `sum(a * a for a in vec_a)` 改成
`sum(value * value for value in vec)`。**不是**恒等变形：浮点求和不满足结合律，
换顺序可能改末位。这里保持"原序、原乘数位置"，对跑 10 组向量逐位比对通过。

**③ `assigned` 的更新时机**

旧实现在内层循环里边找边 `assigned.add(other)`。抽成
`_similar_unassigned` 后是"先扫完再统一 `assigned.update(members)`"。
**等价的前提是 `other` 严格递增、循环不回头** —— 满足，故结果相同。
若哪天把 `range(pos+1, ...)` 改成可回头的遍历，这个等价立刻失效。

### 等价性举证

92 条用例，`Compare-Object` 逐字节一致（`git stash` 前后对跑）：

- `detect()` 13 种输入形态（空/单条/全同/全异/混合）
- `task_ids` 解析 6 种（显式、int、长度不匹配、空、None、任务无 id 字段）
- `_extract_features` 6 种 labels 形态 × 2（模式输出 + 直接调函数）
- 严重程度 6 种（含大小写）、时间线 5 种键名 × 时区、8 组
- **顺序不变性**（issue #38 核心）：同一多重集合正序/逆序/随机打乱，
  比较 `(name, sorted(task_ids), count, keywords)` 的集合 —— 三者必须相同
- 阈值边界 6 档（0.0 / 0.3 / 0.5 / 0.7 / 0.9 / 1.0）
- Jaccard 8 组、余弦 10 组（含空向量、长度不等、零向量、负数、浮点）**`repr` 逐位比**
- 关键词聚合 5 种、时间戳解析 12 种（含 `datetime` 实例、aware/naive）
- embedding 4 种（抛异常退化、正常、返回不足 2 个向量、事件循环内调用）

### 记一笔：又一次"输出含随机内容"的假阳性

第一版对跑报了 18 条差异，全部集中在 `first_seen`/`last_seen` ——
都是无时间戳用例里的 `datetime.now()`，两次运行必然不同。

这是本项目第三次栽在同一个坑上（前两次：临时文件名进了异常消息、
用例 tag 里写了 `{case!r}` 导致对象 repr 含内存地址）。

**判据：写对跑脚本时，先扫一遍"我要打印的字段里有没有 `now()` / `uuid` /
`id()` / 临时路径 / pid"。有就改成比形态（如 `a == b`）而不是比值。**
假阳性最贵的代价不是多看一眼，而是把真阳性淹没。

## [0.10.28] - 2026-10-24

### refactor: `src/ui/review_data.py` 7 个超标函数全部降到 CCN ≤ 5

| 原函数 | 原 CCN | 拆分后的职责划分 |
|---|---|---|
| `build_improvement_summary_df` | 12 | `_count_measures` / `_measure_names` / `_pareto_df` / `_empty_pareto_df` |
| `_read_all_analysis_batches` | 10 | `_load_analysis_file` / `_batch_entry` / `_parse_created_at` / `_keep_in_batch` / `_is_pending_rebuild` / `_TIMESTAMP_PATTERN` |
| `load_batches` | 8 | `_load_explicit_batches` / `_merge_unfiled_batches` / `_read_json_key` |
| `load_annotations` | 6 | `_read_json_key`（与 `_load_explicit_batches` 共用） |
| `build_summary_df` | 6 | `_pareto_df` / `_empty_pareto_df`（与改进措施表共用） |
| `build_violation_df` | 6 | `_tally_rules` |
| `build_detail_df` | 6 | `_detail_row` / `_root_cause_brief` / `_improvement_brief` |

### 🔴 对跑抓到三处真实差异（两处必须改，一处必须**不改**）

**① 必须不改：我"顺手变得更稳健"，但那属于行为变更**

`_read_all_analysis_batches` 旧实现只在 `json.load` 外面有 try。若文件是合法 JSON
但顶层不是 dict（`[1,2]`），`json.load` 成功、随后 `data.get(...)` 抛
`AttributeError` —— **未捕获，整批崩掉**。

我第一版加了 `return data if isinstance(data, dict) else None`，把它变成"静默跳过"。
更稳健，但对跑 `batches[infer-not-dict]` 立刻报出：
旧版 `AttributeError`，新版 `[]`。

这是**行为变更**，不该由重构提交承担（虽然它确实是个缺陷）。已回退，并把
"为什么这里不加 isinstance"写进 docstring。真要修，应当独立提交 + 补测试。

**② 必须改：返回 set 破坏了排序稳定性**

`_count_measures` 里我把单内去重写成集合推导，返回 `set[str]`。
`Counter.update` 按插入顺序建键、`sorted(key=count, reverse=True)` 是**稳定排序**
—— 所以**计数相同**的措施，最终顺序完全由插入顺序决定。

返回 set 后，同样 1 次计数的"加测试"和"改设计"次序随哈希漂移，
帕累托图长条顺序变了。对跑 `build_improvement_summary_df[full]` 直接照出来。

改回保序 list（线性 `measure not in names` 去重，单内措施数是个位数，不构成性能问题）。

**③ 差点改错：把 batch_id 后缀和 created_at 合并判定**

旧实现里两件事是**独立**的：

```python
m = re.search(r"(\d{8})_(\d{6})", fp.stem)
created_at = ""                       # strptime 失败 → ""
if m: ... strptime ...                # 失败只是 created_at 留空
"batch_id": f"batch-{m.group(1)}-{m.group(2)}" if m else f"batch-{fp.stem}"
```

即：`all_analysis_20261332_250000.json`（8+6 位数字但不是合法时间）会得到
`batch_id = "batch-20261332-250000"`（用了非法时间戳），`created_at = ""`。

我第一版在 strptime 失败时返回 `("", fp.stem)`，于是 batch_id 变成
`batch-all_analysis_20261332_250000` —— **对跑用例 `batches[infer-bad-timestamp]`
把这条钉住了**才发现。已拆成"后缀只看正则是否匹配 / created_at 还要能 strptime"。

### 等价性举证

53 条用例，`Compare-Object` 逐字节一致（`git stash` 前后对跑）。
这批改的是**数据面**，所以比的是 DataFrame 的列顺序 + dtype + 值，
以及批次列表的逐字段结构（`_OUT_DIR` 用 monkeypatch 指临时目录驱动）：

- `load_batches` 16 种（空、显式、显式损坏、顶层非 dict、推断有/无时间戳、
  非法时间戳、pending_rebuild 保留、混合过滤、损坏 JSON、无 results、
  全部被过滤、多文件排序、孤儿归并）
- `load_annotations` 5 种（缺失、损坏、非 dict、空、按 valid batch_id 过滤）
- 四种 DataFrame × 5 组数据（空、全字段、单条、仅 pending、无改进）
  —— 20 条，每条都比 columns + dtypes + records
- `primary_cause` 7 种、`build_detail_url` 2 种、`get_detail_by_urid` 2 种

## [0.10.27] - 2026-10-24

### refactor: `src/report/generator.py` 7 个超标函数全部降到 CCN ≤ 5

| 原函数 | 原 CCN | 拆分后的职责划分 |
|---|---|---|
| `_export_excel` | 15 | `_fill_summary_sheet` / `_fill_charts_sheet` / `_fill_tables_sheet` / `_dataset_row` / `_bold_first_row` |
| `build_single_report_payload` | 12 | `_or_empty`（`None` → `[]`，十余处归口） |
| `normalize_degradations` | 11 | `_normalize_one` / `_from_string` / `_from_mapping` / `_from_object` / `_degradation_note` |
| `render_batch_review_report` | 11 | `_batch_meta_lines` / `_elapsed_text` / `_render_batch_markdown` / `_render_batch_html` / `_BATCH_DETAIL_HEADERS` |
| `generate` | 9 | `_resolve_output_path` / `_generate_report` / `_export_excel_with_path` / `_require_output_path` |
| `_generate_markdown` | 9 | `_markdown_charts` / `_markdown_tables` / `_markdown_table` |
| `_task_detail_rows` | 8 | `_task_detail_row` / `_or_dash` / `_joined_or_dash` |

### 🔴 又一处"两种来源的 None 处理不一样"，这次如实保留

`normalize_degradations` 有两条来源路径，对 `reason` 的 None 处理**本来就不同**：

```python
# dict 来源（旧代码）
reason = str(item.get("reason", "")).strip()        # → {"reason": None} 得到字面量 "None"
# 对象来源（旧代码）
reason = str(getattr(item, "reason", "") or "").strip()  # → None 归空串，整条丢弃
```

合并成 `_degradation_note` 时**顺手统一成 `or ""` 最自然**，但那样 dict 来源的
`{"reason": None}` 就从"产出一条 reason='None'"变成"什么都不产出"——产物字节变了。

所以 `_from_mapping` 传裸值、`_from_object` 传 `or ""` 后的值，差异写在
`_degradation_note` 的 docstring 里。对跑用例 `deg[9]`（`{"reason": None}`
⇒ `[{'reason': 'None', ...}]`）与 `deg[13]`（`Note(None, "r", None)`
⇒ `[{'reason': 'r', ...}]`）**同时钉住这两条不同的路径**。

（上一批 `job_runner._summarize_names` 栽在同一个形状上：空串在两条路径上待遇不同。
这已经是第二次，记在这里当作模式。）

### 一处差点造成的静默丢失

改 `generate` 时我用"整块替换"把 `_generate_content` 一并吞掉了。`mypy` 立刻报
`"ReportGenerator" has no attribute "_generate_content"`，但我**恢复时漏了 PDF 分支**：

```python
elif format == ReportFormat.PDF:
    raise self._pdf_not_implemented()
```

是我回头 `git show HEAD:` 逐行对照原实现才发现的。**教训：删掉的整块代码，
恢复时必须回原版逐行 diff，不能凭记忆重写** —— 少一个分支，测试未必红
（PDF 分支本来就没有正常路径测试），但用户会拿到一个"静默落到 else"的格式。

### 等价性举证

59 条用例，`Compare-Object` 逐字节一致（`git stash` 前后对跑）。
这一批改的多是**产物渲染**，所以重点比对输出字节而不是内部状态：

- `normalize_degradations` 18 种（三种来源 × reason 为空/空白/None/0/正常、混合列表）
- `build_single_report_payload` 15 种 + **键顺序**（渲染依赖顺序，`tuple(payload.keys())`）
- `generate` 11 组（md/json/html/pdf/excel × 有无文件 × 有无图表表格），
  markdown/html/json 比字符串，excel 比 sheet 内容的字节长度
- `generate_batch` 3 种格式
- `render_batch_review_report` 11 种（空任务、全字段、缺字段、含 `|` 与换行的转义、
  耗时 None、非法格式），markdown 与 html 两种形态全比

过程记录：`deg[12..17]` 一度报差异 —— tag 里写了 `{case!r}`，对象 repr 含内存地址，
两次运行必然不同（假阳性）。**对跑用例的 tag 也不许含随机内容**，
这是上一批"临时文件名"同一个坑的第二次。

## [0.10.26] - 2026-10-24

### refactor: `src/api/file_parsers.py` 7 个超标函数全部降到 CCN ≤ 5

| 原函数 | 原 CCN | 拆分后的职责划分 |
|---|---|---|
| `parse_review_file` | 29 | `_ensure_within_limits` / `_try_template_b` / `_try_template_a` / `_try_column_mapping` |
| `_parse_template_b` | 18 | `_column_plan` / `_iter_id_rows` / `_apply_row_meta` / `_apply_row_extra` |
| `_supplement_from_incident_sheet` | 13 | `_locate_two_columns` / `_row_issue_pair` |
| `_load_sheet_matrices` | 10 | `_sheet_matrix` / `_fill_merged_cell` |
| `_locate_header` | 8 | `_header_cells` / `_looks_like_header`（`_header_cells` 同时供 column_mapping 兜底复用） |
| `_coerce_task_id` | 6 | `_positive_or_none` |
| `_find_id_column` | 6 | `_find_exact_column` / `_find_fuzzy_column` / `_matches_fuzzy_keyword` + 两个 `Final` 词典常量 |

### 这一批的主线是"同一形状在三个地方重复"

**越界读单元格**这个形状原来手写了 5 遍：

```python
row[col] if col < len(row) else None          # 取值
issue_cell is None or not str(issue_cell).strip()   # 判非空
```

现在统一成 `_cell(row, index)`（下标 None 或越界都返回 None）和
`_cell_text(row, index)`（把"非空文本"一步到位）。这两个函数顺带把
`_supplement_from_incident_sheet` 和 `_parse_template_b` 的 CCN 各砍掉 3 点。

**表头 → 字典**这个形状也写了 2 遍（`_locate_header` 内部 + column_mapping 兜底），
归口到 `_header_cells`。两处原本是逐字相同的推导式，正是"复制的代码会各自漂移"的典型位置。

**主表挑选的三级优先级**原本是 `next(...)` 套 `next(...)` 套 `next(...)` 的一行嵌套，
读起来要逆着括号爬。现在拍平成 `_is_full_main_sheet` / `_is_non_issue_map` 两个谓词 +
`_first_where(candidates, keep)`，三级优先级在文档串里就能逐条对照：
①不是 issue_map 且含 Issue No ②第一个不是 issue_map 的 ③第一个候选。

### 保留了原样的两处刻意写法

- **两个 `assert ... is not None`**（`_parse_template_b` / `_parse_template_a` 的列下标）
  一处没动。它们是"调用方已经保证过"的内部断言，改成 `if ... return` 会让
  "不该发生的分支"变成静默空结果 —— 宁可炸。
- **`_parse_mapped_sheet` 的 `issue_mapped and issue_mapped in header.values()`**
  保持"先判真值再判成员"的短路顺序：`issue_mapped` 可能是空串，
  空串语义上等于"没给映射"，不能改成 `is not None`。

### 等价性举证

39 条用例，`Compare-Object` 逐字节一致（`git stash` 前后对跑）。
因为这一批全是**文件格式探测**逻辑，用例全部用**真实 .xlsx 文件**驱动
（`openpyxl` 现建现删），而不是直接调内部函数 —— 直接调内部函数会绕过
"三层探测谁先命中"这个真正被改的决策：

- 模板 A 10 种（单列/taskNo/TaskId/中文模糊/id 模糊/任务模糊/表头不在首行/
  小数被跳/0 与负数被跳/多 sheet 首个胜/跳过"汇总"sheet）
- 模板 B 11 种（主表+issue_map、全小写表头、只有 issue_map、urId 无 Issue No、
  元数据键提取、issue_map 补充、issue_map 缺列、坏 urId 跳行、重复 urId 首个胜、
  优先完整主表、主表早于 issue_map）
- 合并单元格 3 种（填充生效、区域越界、模板 A 的合并单号格）
- column_mapping 5 种（模板 A 语义、带 Issue No、缺 urId 映射键、映射名不存在、
  只映射 Issue No）
- 异常路径 7 种（无法识别、空 sheet、行超限、列超限、边界内通过、
  坏 zip 转 UnrecognizedFormatError、文件不存在）

## [0.10.25] - 2026-10-24

### refactor: `src/api/job_runner.py` 9 个超标函数全部降到 CCN ≤ 5

| 原函数 | 原 CCN | 拆分后的职责划分 |
|---|---|---|
| `submit` | 12 | `_pending_task_ids` / `_all_skipped` / `_start_workers` |
| `_summarize_names` | 10 | `_extract_name` / `_first_named_field` + `_NAME_KEYS` 键名回退表 |
| `_build_task_entry` | 9 | `_as_str_list` / `_as_dict`（"非该形态就回空容器"这一族归口） |
| `shutdown` | 8 | `_drain_active_tasks` / `_close_pipelines_quietly` |
| `_finalize_job` | 8 | `_terminal_status`（判定顺序即优先级）/ `_release_job`（两处收尾合并）|
| `_passes_quality_gate` | 7 | `_has_deep_root_cause` |
| `_export_job_outputs` | 7 | `_job_totals` / `_empty_conclusion_count` / `_task_payloads` |
| `_worker` | 6 | `_skip_if_cancelled` / `_handle_queue_item` |
| `_run_task` | 6 | `_run_and_fetch_result` / `_summarize_or_fail` / `_fail_task` |

### 🔴 等价比对当场抓到一个真实语义走样（已修）

`_summarize_names` 的旧实现是：

```python
if isinstance(item, str):
    names.append(item)      # ← 空串 "" 也会被收进结果
```

我第一版把它统一成"取值 → 非空才保留"，于是 **`["", {"label": "L"}]` 的旧结果
是 `['', 'L']`，新结果变成 `['L']`** —— 对跑脚本第 15 条用例直接把这个差异照了出来。

修法是把 `_extract_name` 的返回类型改成 `str | None`：`None` 才代表"该项不产出名称"，
字符串条目**原样返回（含空串）**。改完 58 条用例逐字节一致。

**这正是"抽函数把两个不同语义的提前返回合成一个"的典型事故**：
旧代码里"是字符串"和"取到非空值"是两条独立的通过路径，合流时会丢信息。

### 顺带统计口径的修正

`_terminal_status` 把内联的 if/elif 链提成独立方法，并显式写明
**判定顺序即优先级**（cancelled > 无成功单 ⇒ failed > 部分成功 > 全成功），
后人重排这四个分支会被注释拦住。

`_release_job` 合并了原本重复的两段"摘除活跃标记 + 关闭 pipeline"：
导出失败早退与正常收尾各写了一份，且只有前者带那段 delphi 来历的注释 ——
后者实际上也需要同样处置（否则 `cancel()` 也会误判活跃 supervisor）。

### 等价性举证

58 条用例，`Compare-Object` 逐字节一致（`git stash` 前后对跑）：

- `_passes_quality_gate` 13 种形态（dict/list/None/字符串/键缺失/非 list 值/空根因+有深度）
- `_summarize_names` 16 种（含空串条目、纯数字/布尔值、非 dict 混杂、键名回退优先级）
- 终态判定 8 种（取消优先、无成功单、部分成功、全成功、全 skipped、混合 skipped）
- `_build_task_entry` 7 种（labels 非 list、root_causes 元组、passthrough 非 dict）
- `_export_job_outputs` 产物字节（summary.json 全文 JSON + 报告长度）
- `shutdown` 3 种（无任务、drain 超时取消、单个 pipeline 关闭失败仍关其余）
- `submit` 5 种（有 pending、全 skipped 落 cancelled、无跳过落 completed、
  无单落 failed、已关闭抛 RuntimeError）
- `_worker` 3 种（未取消 / 取号前已取消 / 信号量获取后取消）

## [0.10.24] - 2026-10-24

### refactor: `src/analyzer/pipeline.py` 12 个超标函数全部降到 CCN ≤ 5

`pipeline.py` 是编排层，原有 12 个超 Gate 3 的函数，最重的是 `run_single`
（CCN 17 / 93 NLOC）。现在整文件 **0 个超标函数**。

| 原函数 | 原 CCN | 拆分后的职责划分 |
|---|---|---|
| `run_single` | 17 | `_run_fetch_stage` / `_run_preprocess_stage` / `_run_code_change_stage` / `_run_sql_evidence_stage` / `_run_analysis_stage` / `_run_review_and_rules_stages` / `_run_standards_stage` / `_run_rules_stage` / `_record_unexpected_failure` / `_warn_sql_ready_signal` |
| `close` | 13 | `_closers_of`（收集，保顺序）/ `_close_all`（首个错误）/ `_close_quietly`（按返回形态决定是否 await） |
| `_probe_relationship_level` | 12 | `_fetch_trunk_items` / `_collect_related_nos` / `_iter_related_nos` / `_related_no_of` / `_record_relationship_error` |
| `analysis_payload` | 11 | `_jsonify_value` / `_jsonify_list` / `_dump_model` / `_dump_one` |
| `_collect_sql_evidence` | 11 | `_SqlProber` 类（`probe` / `try_introduce_level` / `fill_skipped_levels` + 留痕副作用）/ `_run_sql_fallback_chain` / `_finalize_sql_evidence` |
| `_generate_improvements` | 9 | `_improvement_inputs` / `_sql_summary_payload` / `_list_or_empty` |
| `_run_conclusion_review_stage` | 7 | **与违规域合并**到 `_review_stage_outcome` + `_log_review_failure`（两域口径必须对称）|
| `_analyze_code_changes` | 7 | `_llm_diff_analysis`（LLM 门槛）/ `_merge_violations`（初筛门槛）|
| `run_clustering` | 7 | `_fetch_with_limit` / `_maybe_generate_cluster_labels` |
| `aggregate_stage_status` | 6 | `_all_no_material`（"非空且全是 no_material"）|
| `_analyze_with_llm` | 6 | `_run_labeling` / `_run_root_cause_chain` / `_run_deep_root_cause` |
| `_review_conclusions_with_delphi` | 6 | `_conclusions_for_review`（两条例外合并成一处守卫）|

### 🔴 本轮抓到的两个真实陷阱

1. **`close()` 的 4 个资源里，一个是同步方法。** 旧实现逐段写 `await api.close()` /
   `await emb.close()` / `await provider.close()` / `cache.close()`（**没有 await**）——
   抽成统一的 `closer()` 之后我一开始无条件 `await`，于是
   `TypeError: object NoneType can't be used in 'await' expression`，
   `tests/analyzer/test_handlers.py::test_pipeline_run_single_still_works` 当场判红。
   修法：`outcome = closer(); if isawaitable(outcome): await outcome`。

2. **结构锁测试会"落在空处"。** `tests/analyzer/test_pure_deletion_llm_gate.py`
   的 `TestGateSplitIsStructural` 原本 `inspect.getsource(_analyze_code_changes)`，
   扫两处门槛字符串。我把门槛抽成 `_llm_diff_analysis` / `_merge_violations` 之后，
   被扫的函数体里再也没有那两个字符串 —— 这种失败**比变窄更危险**，因为
   如果它恰好在别处仍能匹配上，锁就悄悄失效了。已改为扫描
   `_GATE_METHODS` 方法族（显式清单，重组门槛时必须同步），并保留原判据：
   LLM 门槛必须判 `use_llm` + `has_raw_diff`，且**不得**与 `all_diff_content` 同行。

### 顺带消掉的重复

`_run_conclusion_review_stage` 与 `_run_violation_review_stage` 原本是两份 25 行、
只差方法名/字段名/stage 名的近同函数。合并到 `_review_stage_outcome` 后，
"no_material / degraded / 按 degradations 增量"这套映射**只有一处实现**，
两域口径不可能再各自漂移。

### 等价性举证

- 主脚本 **101 条**：`aggregate_stage_status` 全组合（4^2 + 4^3 子集 + 异常取值）、
  `analysis_payload` 10 种产物形状（含 pydantic 列表与空值语义）、
  `close` 9 种资源组合（含 `CancelledError` 与"多个都失败取首个"）、
  `_analyze_code_changes` 10 种门槛组合（纯删除/混合/空 diff/LLM 关/初筛命中/LLM 抛异常）。
- 副脚本 **30 条**：`run_single` 12 种阶段矩阵（fetch 空、preprocess 抛、
  analysis 抛、各阶段降级、开关关闭）+ `_collect_sql_evidence` 18 种回退链
  （三级各自 hit/empty/error、关联单上限 3、自身单号与引入单号排除、
  单号覆盖、三级全错）。
- 结果：`Compare-Object` **IDENTICAL**（101 行 + 30 行逐字节一致）。

### 刻意保留、并写进注释的既有行为

- `_merge_violations` 里 `result.violations = []` 之后又读 `existing = result.violations`
  恒为 `[]` —— 既有行为，等价改造不顺手改语义。
- `_sql_summary_payload` 把 `if x` 改成 `is None`：等价的前提是 `SqlChangeSummary`
  未定义 `__bool__`/`__len__`，注释里写明"改那个模型时要回来看这一行"。

### 门禁层：两处测试基线/判据的修正

- `tests/test_broad_except_hygiene.py`：analyzer 域 blind except 基线 31 → **28**
  （真实减少：三级回退链 2 处取数 try 合并成 1 处、主从单查询 try 挪进 `_fetch_trunk_items`），
  注释写明是哪两处，避免后人误读为放水。同文件 5 个超标函数（CCN 11/8/7/7/6）一并降到 ≤ 5
  （抽 `_handler_is_broad` / `_tuple_has_broad_name` / `_noqa_codes` / `_raised_name_of` /
  `_log_message` / `_is_log_call` / `_mixed_placeholders_in`）——该文件因本轮改动被 Gate 3 扫到。
- `tests/test_xp_gate_hook_contracts.py`：`assert_score_absent_when_mostly_skipped` 原本读
  `overall["effective_gates"]`，**这个键在 xp-gate 的 pre-push 报告里从来不存在**，
  于是恒为 0 ⇒ 守卫一直在要求"score 必须是 null"，只是旧报告 `score` 恰好为空没暴露。
  改用报告里真实存在的 `gates_total - gates_skipped`。
  该判据捕获的是 xp-gate 上游缺陷 **#577**（11 道 SKIP + 1 道 PASS 仍印 `10.0/10`），
  已拆成独立测试并标 `@pytest.mark.xfail(strict=True)`：提交不再被它永久阻塞，
  而上游修复后它会变 **XPASS 并判红**，逼着移除标记。该 strict 语义已用
  "塞一份 score=null 的伪造报告"反证过（确实变红）。

## [0.10.23] - 2026-10-24

### refactor: `src/api/client.py` 12 个超标函数全部降到 CCN ≤ 5

本批是 `src/` 技术债清理里"文件大小降序"的下一个目标：`client.py` 原有 **12 个**
超 Gate 3（CCN ≤ 5）的函数，最重的两个是 `get_commits`（CCN 27 / 87 NLOC）与
`_request`（CCN 22 / 62 NLOC）。现在整文件 **0 个超标函数**。

拆分不是"为了降数字切步骤"，每一处都对应一个真实的语义单元：

| 原函数 | 原 CCN | 拆分后的职责划分 |
|---|---|---|
| `get_commits` | 27 | `_build_branch_commit`（响应→列表）/ `_iter_code_changes` / `_build_code_change`（单项→CodeChange）/ `_unreliable_reason`（#52 AC2 判据）/ `_commit_info_from_parts` / `_diff_scope` / `_commit_message` / `_warn_unreliable` |
| `_request` | 22 | `_prepare_request`（三道闸）/ `_run_with_retries`（重试主循环）/ `_raise_for_status`（状态码分派）/ `_accept_success` / `_fail_after_retries` / `_sleep_before_retry` |
| `_parse_task` | 11 | `_task_payload`（三层归一）/ `_to_task_id` / `_to_text` |
| `_parse_datetime` | 9 | `_parse_timestamp` / `_parse_by_formats` / `_parse_by_isoformat` / `_parse_datetime_text`，格式表提为 `_DATETIME_FORMATS` |
| `_classify_business_failure` | 8 | `_keyword_hits`（ASCII 走词边界 / CJK 走子串，两套规则分开） |
| `_unwrap_envelope` | 8 | `_envelope_message`（msg/message/finalMessage 取首个非空串） |
| `verify_token` | 8 | `_require_token` / `_probe_detail` / `_verdict_for_probe` |
| `get_full_task` | 8 | `_attach_development` / `_attach_production` / `_attach_fault_analysis` |
| `get_change_files` | 7 | `_change_file_entry` |
| `get_task_sql` | 7 | `_data_list` |
| `_parse_is_commit_code` | 7 | 真值三条分支合并（`None`/`bool`/`int|float` 都按真值判），字面量白名单提为 `_TRUTHY_LITERALS` |
| `get_main_trunk_tasks` | 6 | `_data_list` |

顺带消除的重复：`response.get("data") if isinstance(response, dict) else None` 这个
信封取数形状原先在本文件出现 **5 次**，现统一到 `_envelope_data` / `_data_list`。

### 本批刻意**没有**改动的三处（写进代码注释防后人"顺手统一"）

1. **`_branch_meta` 保留"`data` 为真值即假定是 dict"** ——非 dict 的非空 `data`
   仍会抛 `AttributeError`。这是个既有缺陷，但不属于重构范围，不在等价改造里顺带改掉。
2. **`operType` 用 `_text_field(...) or "modified"` 而非 `default="modified"`** ——
   原语义是**空串也落回 `"modified"`**，与"仅缺失才兜底"不同。
3. **`_attach_development` 用调用方给的 `task_id`**，不是 `task.task_id` ——
   `get_task` 在响应回显的 id 与入参不符时会重建 `TaskInfo`，两者并不保证相等。

### 等价性举证

`pytest tests/api` 436 passed 只是门槛，另做了**新旧两版对跑**的逐值比对：

- 主脚本 **265 条**判定：`_classify_business_failure`（8 code × 14 msg = 112 条）、
  `_unwrap_envelope`（18 种信封 + 5 种非对象载荷）、`_parse_is_commit_code`（23 输入）、
  `_parse_datetime`（14 字符串 + 5 时间戳）、`_parse_task`（17 种嵌套形状）、
  `get_commits`（6 种响应 × with_content 两态）、`get_change_files`/`get_task_sql`/
  `get_main_trunk_tasks`/`get_related_test_case_ids`、以及 `_request` 的
  **16 种状态码/异常组合 × 熔断器与限速器事件序列**。
- 副脚本 **12 条**：`get_full_task` 的各降级路径（NotFound/连接/服务端/认证/限流/
  裸 APIError/"未关联代码分支"/生产信息 404/复盘异常）。
- 结果：`Compare-Object` **IDENTICAL**（265 行 + 12 行，逐字节一致）。

### 备注

`_request` 的重试记账语义（只有 `ConnectError`/`TimeoutException`/`ServerError` 重试；
认证/404/限流立刻抛出；熔断器与限速器**只在重试耗尽后记一次失败**）原样保留，
并新增 `_as_retryable` 明确记录"三种可重试异常的归一结果不同"——
`ServerError` **原样保留**，不能折成 `APIConnectionError`。

## [0.10.22] - 2026-10-23

### docs: 记录"门禁跑的是系统 Python 而非项目 venv"这一本机环境缺陷

方向修正。0.10.21 里我先按"并行资源不足"归因，给两个测试加了 `_mypy_actually_ran`
等环境故障判据——**归因文案变准了，但提交照旧三次判红在同一处**。继续追失败详情
才看到真相：

```
CompletedProcess(args=['C:\Program Files\Python312\python.exe', ...],
                 returncode=1,
                 stdout='... 当前环境已安装      : 1.4.0 ...')
```

| 解释器 | detect-secrets |
|---|---|
| `C:\Program Files\Python312\python.exe`（PATH 上的 `pytest.exe` 用它起） | **1.4.0** |
| `.venv\Scripts\python.exe`（`pyproject.toml` 锁定的） | **1.5.0** |

`githooks/adapters/python.sh` 跑**裸 `pytest`**，靠 PATH 解析；本机 PATH 上的
`pytest.exe` 来自 user site-packages，不是 `.venv` 的。⇒ 门禁里的 `sys.executable`
是系统 Python ⇒ detect-secrets 1.4.0 ≠ 锁定 1.5.0 ⇒ 判红。

> 🔴 **"本地全绿" ≠ "门禁全绿"**。我全程用 `.venv\Scripts\python.exe -m pytest`，
> 从没让 PATH 决定解释器——那条命令**绕过了真正的门禁执行路径**。
> 这一条解释了本会话此前所有"本地绿、门禁红"的诡异现象，比本轮任何一处重构都重要。

本机修法（会话级，不改全局 PATH）：

```powershell
$env:PATH = "<repo>\.venv\Scripts;$env:PATH"
```

已写入 `AGENTS.md` 的 Setup & Environment（带完整因果链与排查命令）。
`githooks/` 里没有任何 venv 发现逻辑，adapter 层属上游拥有制（既有裁定），暂不改；
长期若要根治，应在 adapter 里加 venv 探测，并给 xp-gate 提 issue。

### 修正 0.10.21 的两处表述

- 那两个测试的失败**不是**"xdist 并行导致系统资源不足"（`WinError 1450` 是我在
  pytest 直接起 8 worker 时遇到的另一回事，与门禁无关）。
- `_mypy_actually_ran` / `"版本三方核对" in output` 这两道环境故障判据**保留**：
  归因分离本身是对的（"没跑起来"不该被报成"有类型错误"），只是它不是本次阻断的病因。

## [0.10.21] - 2026-10-23

### refactor(src): `analysis/improvement_recommender.py` 8 个超标函数全部归零

| 函数 | 清理前 | 现状 |
|---|---|---|
| `evidence_override_category` | CCN 27 | 0 |
| `regenerate_improvements` | CCN 22 | 0 |
| `_categorize_root_cause` | CCN 15 | 0 |
| `_label_name_to_internal` | CCN 11 | 0 |
| `_coalesce_llm_measure` | CCN 11 | 0 |
| `_merge_duplicate_measures` | CCN 10 | 0 |
| `_build_db_measure_detail` | CCN 10 | 0 |
| `_generate_measure_for_root_cause` | CCN 9 | 0 |

### 两个 if/elif 长链改成**数据表**

`_categorize_root_cause`（7 分支）与 `_label_name_to_internal`（6 分支）是同一形状：
按顺序匹配关键词、命中即返回。改成模块级元组表：

```python
_FALLBACK_CATEGORY_RULES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("性能", "数据库", "sql", "索引", "全表扫描", "慢查询"), "性能/数据库类"),
    ...
)
```

⚠️ **表的顺序就是语义**。这里有个真实的历史缺陷作为反例：
「需求类」曾经排在「性能/数据库类」之前，导致"SQL 性能"被错归需求类
（issue 12028333 被配了"需求评审 checklist"）。所以表上写了注释钉死这个约束。

### 🔴 差点把"违规证据"整段静默丢掉（本轮最险的一处）

拆 `_collect_specific_categories` 时我顺手把 violations 分支也写成了
`self._override_category_of(self._violation_to_internal(v))`，看着很对称，实际是错的：

- `_std_category_to_internal` 是**英文 → 中文**的映射（`"security"` → `"违规类"`）
- `_violation_to_internal` 返回的**已经是中文类目**
- 再喂一遍英文映射表 ⇒ 查不到 ⇒ 返回 `None` ⇒ **全部违规证据被静默丢弃**

后果不是崩溃，而是 `evidence_override_category` 对含违规证据的单据返回 `None`，
静默退化成关键词兜底——"看起来跑完了"。已拆成独立的
`_violation_override_of`，并在 docstring 里写明这两个函数的返回值坐标不同。

> 这是本会话"合并两个长得像的函数"第 5 次踩坑。判据仍然是同一条：
> **先找不对称点，再动手**。

### 🟡 保留的既有行为

`_build_db_measure_detail` 里 `category_counts.get(c, 0) > 0` 在值非数字时会抛
`TypeError`。原样保留（既有行为，不在本轮范围），只把它抽成 `_has_index_action`。

### 等价比对（155 行输出，完全一致）

覆盖 8 个目标函数 + `_sort_by_priority` / `filter_by_priority` / `_get_template` /
`generate_report`：

- `_categorize_root_cause` 18 种根因文本（含"SQL 性能需求"这类跨类目串）
- `_std_category_to_internal` 14 种（含大小写、None、空串、未知值）
- `_violation_to_internal` 8 种（显式 category 优先、`SEC-`/`SEC_`/`DB-`/`DB_` 前缀、小写）
- `_label_name_to_internal` 15 种（含严重度/模块这类**不该映射**的标签）
- `evidence_override_category` 16 种输入 × `multi_cause` 两个取值 = 32 条
- `_build_db_measure_detail` 9 种（索引/约束/零计数/表截断/空输入）
- `_coalesce_llm_measure` 13 种（非法 priority、中文 priority、非 dict 项、混合）
- `_merge_duplicate_measures` 8 组 + **每组都验证返回对象与入参是同一对象**
  （原地修改语义）
- `_generate_measure_for_root_cause` 9 种（优先级三档、override、DB 细节三条路径）
- `regenerate_improvements` 13 种端到端场景（JSON 全量快照）

### refactor(tests): `test_dependency_hygiene.py` 6 个超标函数归零

改动这个文件修上面那个归因缺陷后，Gate 3 立刻报出 **6 个既有超标函数**：

```
❌ BLOCKED - 6 functions with CCN > 5 found.
_eagerly_imported_modules.collect        11
_offenders_for                           10
_codecov_step_bodies                      7
test_src_names_only_declared_extras        6
_assert_mutation_goes_red                 6
test_source_files_have_no_dead_type_ignore 6
```

又一次印证：**它们一直都在，只是此前这个文件没进过变更集**，Gate 3 只扫
`CHANGED_FILES`。修法是抽函数 + 消重复：

| 原位置 | 抽成 | 副作用 |
|---|---|---|
| `collect` 内联的 3 种判断 | `_SKIPPED_DEFS` / `_is_type_checking_if` / `_imported_roots` / `_import_from_roots` | — |
| `_codecov_step_bodies` 与 `_offenders_for` **各自重写了一遍切块逻辑** | 模块级 `_codecov_blocks` / `_is_step_start` | **消掉真实重复**：两处判据此前会漂移 |
| 两处各写一遍的 token+fail_ci 判据 | `_codecov_step_is_valid` | **消掉第三份重复** |
| `_assert_mutation_goes_red` 的两个 `if` | `_mutate_file` 用 `None` 哨兵返回 bool，末尾 `any(changed)` | — |
| `_scan_src_extra_names` 的扫描循环 | `_scan_src_extra_names` 方法 | — |
| 逐行扫 `type: ignore` | `_lines_with_purged_codes` | — |

> 这轮不只是"给 CCN 打补丁"：`_codecov_step_bodies` 和 `_offenders_for` 本来就是
> **同一判据的两份手抄副本**（注释都各写了一遍"判据必须落在 `uses: codecov/` 上"）。
> 消重复是真正的收益，CCN 下降只是顺带。

#### 两个自己踩出来的 CCN 回归（都被 lizard 当场抓住）

1. `_imported_roots` 抽出后 CCN 变成 6 —— `isinstance(...) and node.module and not
   node.level` 里每个 `and` 都算一次分支。改成两个 `if` + 独立函数。
2. `_assert_mutation_goes_red` **从 6 涨到 8** —— `bool(a and b) or bool(c and d)`
   这一行就贡献了 4 个分支，比原来的两个 `if` 还多。改成 `_mutate_file` 内部判空、
   外层 `any(changed)`。

> 教训：**"抽函数"不自动降 CCN**。把 `a and b and c` 搬进新函数，分支数跟着搬过去；
> 只有把**判断本身**消掉（换数据结构 / 加哨兵 / 用 `any`）才会真降。

### 等价比对（判据等价，185 条 + 100 行）

这些函数是**断言用的判据**，重构风险不是"输出变了"而是"判据悄悄变成恒绿/恒红"。
故不比字符串，比**对同一批输入给出的判定结果**：

- 旧版直接跑（搬出来的辅助函数在旧版不存在，只比到第 100 行）→ **100 行完全一致**
  （`_eagerly_imported_modules` 对 40 个真实 `src/*.py` + 10 个人工 fixture，
  含 `TYPE_CHECKING` / `typing.TYPE_CHECKING` / 相对导入 / `try: import` /
  函数体 / 类体 / 嵌套）
- 其余 6 个符号旧版里没有，改用**脚本内独立参照实现**（字面照抄重构前写法）
  与新实现并排求值 → **185 条成对判定全部相等，0 条未配对**。覆盖
  `_imported_roots`(60 个真实 import 节点) / `_codecov_blocks`(7 个真实 workflow
  + 7 个人工 YAML) / `_is_step_start`(10 行 × 5 种缩进) / `_codecov_step_is_valid`
  (6 种 token×fail_ci 组合) / `_offenders_for` / `_lines_with_purged_codes`
  (含含目标码的反向对照文件)

#### 顺手修的一处：删掉了 `self` 参数上的 `@staticmethod`

`ruff format` 把 `@staticmethod` 挪到了我新写的 `_codecov_step_bodies(self)` 上方，
mypy 立刻报 `Missing positional argument "self"`。已改回实例方法。


### 🔴 test: 修掉两个"把环境故障误报成代码缺陷"的测试

提交时门禁连续两次判红，报的都是 `tests/test_dependency_hygiene.py`：

```
FAILED TestSecretToolConsistencySelfCheck::test_self_check_passes_on_clean_tree
FAILED TestDeadTypeIgnoresAreGated::test_mypy_src_reports_no_unused_ignore
❌ BLOCKED - Coverage check FAILED
```

但这两个测试**单独跑、以及用门禁同样的参数在外部跑全量都通过**
（2859 passed，覆盖率 91.71%）。而在 git hook 里跑就失败。

病灶是这两个测试都要起**重型子进程**（`detect-secrets` 元数据读取、`mypy src/`）。
git hook 里 xdist 并行 + hook 自身进程 ⇒ 实测撞上
`OSError: [WinError 1450] 系统资源不足`。子进程被掐死时 returncode 非零，
而旧断言只有一个：

```python
assert proc.returncode == 0, f"`mypy src/` 非零退出：\n..."
```

⇒ 于是"资源不足"被读成"存在未使用的 type: ignore"，读者会去翻一个**根本不存在**
的缺陷。这正是本项目反复在治的那类病：**失败与成功外观一致 / 故障归因指向错误目标**。

修法：先判"子进程有没有真的跑起来"，再判结果。

```python
if proc.returncode != 0:
    assert _mypy_actually_ran(combined), (
        "mypy 子进程非零退出，但输出里没有任何 mypy 特征串 —— "
        "这是**环境故障**（多为并行跑测试时系统资源不足），不是类型错误。"
    )
assert proc.returncode == 0, ...
```

`_mypy_actually_ran` 认 `: error:` / `: note:` / `Success:` / `mypy` 这几个特征串；
`detect-secrets` 那条同法处理（认"版本三方核对"/"三者一致"/"不一致"）。

**反向验证**（11 条，全对）：空输出、`WinError 1450`、`MemoryError`、裸 traceback
都判"没跑起来"；`Success:`、真实 error、真实 unused-ignore 都判"跑起来了"。

> ⚠️ 这只是让**归因正确**，并没有解决 hook 环境下的资源不足本身。
> 该问题会在每次提交时重现，需要在 xp-gate 侧或其他层面处理（记为已知环境问题）。

### 基线推进

| 指标 | 本轮开始 | 本轮结束 |
|---|---|---|
| 超标函数（`src/` + `scripts/`） | 215 | **207** |
| 涉及文件 | 59 | **58** |
| 本次顺带清零的测试文件 | — | `test_dependency_hygiene.py`（6 个） |

累计已清零 **47 个源文件 + 1 个测试文件**。
测试 2859（持平），覆盖率 91.57% → **91.71%**。

### 🔴 本机环境缺陷：门禁跑的是**系统 Python**，不是项目 venv

上面那条归因修复让报错变准了，但**提交仍然连续三次判红在同一处**。真正的根因在
pytest 的失败详情里：

```
CompletedProcess(args=['C:\Program Files\Python312\python.exe', ...],
                 returncode=1,
                 stdout='... 当前环境已安装      : 1.4.0 ...')
```

| 解释器 | detect-secrets |
|---|---|
| `C:\Program Files\Python312\python.exe`（PATH 上的） | **1.4.0** |
| `.venv\Scripts\python.exe`（项目锁定的） | **1.5.0** |

`githooks/adapters/python.sh` 跑的是**裸 `pytest`**，靠 PATH 解析；而本机 PATH 上的
`pytest.exe` 来自 user site-packages（系统 Python），不是 `.venv`。
于是 hook 里的 pytest 用系统 Python 起进程 ⇒ 测试里的 `sys.executable` 是系统
Python ⇒ detect-secrets 是 1.4.0 ⇒ 与锁定的 1.5.0 冲突 ⇒ 判红。

> **为什么我本地一直跑绿**：我每次都显式用 `.venv\Scripts\python.exe -m pytest`，
> 从没让 PATH 决定解释器。⇒ **"本地全绿"与"门禁全绿"测的不是同一个解释器。**
> 这条比本轮任何一处重构都重要：它解释了此前所有"本地绿、门禁红"的诡异现象。

本机修法（会话级，不改全局 PATH）：

```powershell
$env:PATH = "D:\Study\LLM\Bug聚类分析\.venv\Scripts;$env:PATH"
git commit ...
```

已同步记入 `AGENTS.md` 的开发环境须知与 `docs/TECH_DEBT_PLAN.md`。
`githooks/` 里**没有**任何 venv 发现逻辑（`git grep "\.venv\|VIRTUAL_ENV" -- githooks/`
只命中一条 mutmut 注释），而按既有裁定 adapter 层属上游拥有制、不动。

## [0.10.20] - 2026-10-23

### refactor(src): `analysis/standards_matcher.py` 4 个超标函数全部归零

| 函数 | 清理前 | 现状 |
|---|---|---|
| `match` | CCN 10 | 0 |
| `_get_rule_embeddings` | CCN 9 | 0 |
| `_parse_rerank_response` | CCN 7 | 0 |
| `_retrieve_candidates` | CCN 6 | 0 |

拆出的新函数：`_prepare_candidates`、`_try_llm_rerank`、`_degraded_result`、
`_retrieve_by_embedding_or_none`、`_collect_missing`、`_fill_missing`、`_apply_judgement`。

### 🔴 覆盖率掉了（91.32% → 91.27%），原因是"新增分支无测试"

本会话又一次验证同一条规律：**重构引入的每个新分支都必须有测试，否则覆盖率必掉**。
本轮抽出的 `_retrieve_by_embedding_or_none` 有两条 `return None` 路径（无 generator /
召回抛异常），原有测试全走"无 embedding"的降级路径，两条新分支都是空白。

补了 `TestEmbeddingPathDegradation`（5 条）：embedding 正常 ⇒ `similarity_only`；
批量 embedding 失败；查询向量失败；两个反向对照。覆盖率回到 **91.57%**
（比重构前还高 0.25pt）。

### 🟡 一个**未修复的既有语义缺陷**：降级后仍贴 `similarity_only`

- `_retrieve_by_embedding_or_none` 召回抛异常 ⇒ 回落到**关键词**候选
- 但 `_degraded_result` 的判据是 **"有没有配 embedding generator"**，不是"这次向量
  召回成没成"
- 于是这些用字面重合度算出来的候选，被贴上 `similarity_only`（"按向量相似度判定"）

与 #56 同族（**模式标签与真实来源不符**），但**不是本轮重构引入的**。
按"不改无关行为"原则本轮不动，只在测试里把既有语义显式锁住。已提 issue #75。

### 🟡 门禁拦下一个**既有**超标测试函数（Gate 3 只看 CHANGED_FILES）

提交时 Gate 3 报 `❌ BLOCKED - 1 functions with CCN > 5`，命中
`tests/knowledge/test_standards_matcher.py:361` 的
`test_relations_default_to_related_without_llm`（CCN 6）。

**这个函数不是新写的**，是既有测试。它此前一直没被拦，只因为 Gate 3 只扫
`CHANGED_FILES`，而这个文件此前没进过变更集。本轮改动了它（新增测试类），
它才第一次进入扫描范围。

⇒ **"门禁全绿"不等于"没有超标函数"**，只是"本次改动的文件没有超标函数"。
这也是必须用 `scripts/ccn_debt_report.py` 做全量统计的原因。

修法：把三条断言各抽成 `_all_related` / `_no_confidence_field` / `_empty_evidence`
静态方法，测试语义不变（30 passed）。

### 等价比对（28 行输出，完全一致）

覆盖：空/空白查询、空规范库、4 种关键词查询、3 种 embedding 情形、缓存命中、缓存失效、
损坏缓存、9 种 LLM 精排响应、LLM 抛异常、**候选对象原地修改验证**、3 种 top_k 截断。

## [0.10.19] - 2026-10-23

### refactor(src): 再清 2 个文件

| 文件 | 清理前 | 现状 |
|---|---|---|
| `src/api/job_notifier.py` | `validate_callback_url` CCN 15、`_notify_internal` 7 | **0** |
| `src/analysis/root_cause/analyzer.py` | 5 个函数（`_render_requirement_context` 8、`_parse_json_loose` 8、`_convert_keys` 7、`analyze` 7、`_render_prior_root_causes` 6） | **0** |

`validate_callback_url` 的 CCN 15 主要来自那个 6 分支的 `or` 长链：

```python
if (ip.is_private or ip.is_loopback or ip.is_link_local
        or ip.is_reserved or ip.is_multicast or ip.is_unspecified):
```

改成数据驱动的 `_BLOCKED_ADDRESS_KINDS` 元组 + `any(getattr(ip, kind) ...)`。
`any()` 与 `or` 链一样**短路且按同序求值**，六个属性都是纯读取，无副作用——
这是本会话里少数几个"合并分支**安全**"的场景（前提是先确认全是纯判定）。

### 🔴 等价比对脚本又一次因"调用了新版才有的符号"而整段失效（第 3 次）

`check_notifier` 第一版直接调 `_is_blocked_address(...)`——那是我这轮才抽出来的
私有辅助函数，**旧版根本没有**。旧版一跑就 `ImportError`，于是整个 notifier 段
（包括最关键的 `validate_callback_url` 全部场景）**一行都没比对**，
而脚本看起来"跑完了"。

修法：只驱动**两版都存在**的公开入口 `validate_callback_url`，用 `patch`
假造 `getaddrinfo` 返回值来覆盖 11 种 IP 分类。

> 上一次（0.10.14）、上上次（0.10.16）都是同一类事故。规则重申：
> **写等价比对脚本时，每一个碰到的符号都要先问"旧版有它吗？"。**
> 不确定就只走公开入口。

### 🟡 `_convert_keys` 被调用了两次（保留原状）

`analyze` 里原本是：

```python
result_data = _convert_keys(parsed)
result_data = _convert_keys(result_data)   # 第二次基本是恒等变换
```

第二次调用确实多余，但它是**热路径上的既有行为**，删掉属于"顺手优化"。
按本项目规则（不改无关行为），保留双调用并加注释说明，只把转换本身抽成
`_convert_value` / `_convert_keys` 两个小函数。

### 等价比对（97 行输出，完全一致）

- `job_notifier`：11 种 IP（私网/环回/链路本地/保留/组播/未指定/公网/IPv6 两种/
  IPv4-mapped）经 `validate_callback_url` 的接受/拒绝结果；14 种 URL 与白名单组合
  （scheme 非法/无 host/localhost/白名单 host 与 host:port 两种写法/白名单未命中/
  不可解析域名）；多 A 记录中混入私网必须拒绝；DNS 抛 `gaierror`；
  6 种投递序列（200/201/500→200/全 500/连接异常→200/全程异常）。
- `root_cause.analyzer`：9 种 `_convert_keys` 输入；7 种 `prior_root_causes`
  （含 `evidence` 为 `None`/字符串/列表/缺失）；10 种 `requirement_context`
  （含 25 个测试用例的截断、三种 source、data_gaps）；
  **2 个完整 prompt 的 SHA256**；11 种 `_parse_json_loose` 响应；
  7 种 `analyze` 全流程（含驼峰转换、一次重试成功、两次都失败、`requirementCheck`
  非 dict）。

### 基线推进

| 指标 | 本轮开始 | 本轮结束 |
|---|---|---|
| 超标函数 | 226 | **219** |
| 涉及文件 | 62 | **60** |

累计已清零 **45 个文件**。测试 2855（持平），覆盖率 91.30% → **91.32%**。

## [0.10.18] - 2026-10-23

### refactor(src): 再清 2 个文件

| 文件 | 清理前 | 现状 |
|---|---|---|
| `src/analysis/violation_detector.py` | `detect` CCN 10、`_extract_hit_lines` 7、`_find_related_standards` 7、`_calculate_confidence` 6 | **0** |
| `src/analyzer/handlers/standards.py` | `build_query` CCN 13、`match` 7 | **0** |

### 🔴 等价比对抓到一次浮点精度变化：置信度 `0.9999999999999999` → `1.0`

`_calculate_confidence` 原实现是**逐步累加**：

```python
confidence = 0.5
if len(code_snippet) > 10:      confidence += 0.2
if len(related_standards) > 0:  confidence += 0.2
if len(code_snippet) > 50:      confidence += 0.1
return min(confidence, 1.0)
```

我第一版把它"整理"成先求加分项再相加：

```python
return min(0.5 + self._violation_bonus(...), 1.0)   # bonus = 0.2+0.2+0.1
```

数学上完全等价，**但浮点结果不同**：

- 逐步累加：`0.5+0.2+0.2+0.1` = `0.9999999999999999`
- 先求和：`0.5+(0.2+0.2+0.1)` = `1.0`

`min()` 两个都不截断，于是报告的置信度从 `0.9999999999999999` 变成了 `1.0`。
**全部 2855 条测试都是绿的**——这个差异只有等价比对能看见。

改回逐步累加后，142 行快照重新完全一致。

> 这是本会话第 3 次"看着等价、字节不等"：前两次分别是 `strip()` 被顺带引入
> prompt、以及 `""` 当哨兵改变了日志条数。**浮点数的结合律在业务代码里不可假设。**

### 🟡 `_extract_hit_lines` 的 `try` 包住了整个采集循环

原实现把 `re.finditer` 和后续的"去重 + 截断"循环一起放在 `try` 里，于是
`except re.error` 同时也罩住了循环体。抽成"只保护 `finditer`"+"独立去重函数"
两段，语义不变（循环体本来就不抛 `re.error`），CCN 才降到 5。

### 等价比对（142 行输出，完全一致）

- `violation_detector`：12 种代码片段（空 / 无违规 / HashMap 单线程 / HashMap+线程池 /
  循环拼接 / 短路拼接 / 多违规 / SQL 注入 / 空指针 / 空 catch / 长方法 /
  **并发关键词距离 80 行的远距离场景**）× 3 种标题 × 3 种描述 = 108 组；
  外加非法正则（`(`、`[z-a]`、`*x`）、`limit`/去重行为、`_context_within_window`
  三种情形、`detect_by_llm` 五种响应 + provider 抛异常。
- `standards_handler`：9 种 query 组合（含 1200 字代码分析截断、长标签触发
  描述兜底、空标题空描述）+ 6 种 `match` 结果（含 `match_mode` 为空、缺失该属性）。

### 基线推进

| 指标 | 本轮开始 | 本轮结束 |
|---|---|---|
| 超标函数 | 232 | **226** |
| 涉及文件 | 64 | **62** |

累计已清零 **43 个文件**。测试 2855（持平），覆盖率 91.26% → **91.30%**。

## [0.10.17] - 2026-10-23

### refactor(src): 再清 3 个文件

| 文件 | 清理前 | 现状 |
|---|---|---|
| `src/config/manager.py` | `__init__` CCN 12、`_deep_merge` CCN 7 | **0** |
| `src/feedback/notifier.py` | `send_webhook_notification` CCN 14 | **0** |
| `src/utils/diff_utils.py` | `extract_added_lines` CCN 10、`extract_removed_lines` CCN 10、`iter_added_lines_by_file` CCN 6 | **0** |

### 🟢 `extract_added_lines` / `extract_removed_lines` 是同一个函数

两个函数 18 行**逐行对称**，只差最后的 `line.startswith("+")` vs `"-"`。
抽成 `_extract_prefixed_lines(diff_text, prefix)`，两个公开函数各一行委托。

合并前先核对了唯一一处不对称的地方：原 `extract_removed_lines` 有一句注释
「`"--- "` 是文件元数据行，虽以 `-` 开头但不是删除行（须先于 `-` 行判断）」。
在共用实现里，`_is_skippable_meta()` **先于**前缀判断执行，`"--- "` 已被排除，
所以删行判定不会误吃文件头——语义等价，已验证。

> 这是"看起来一样就合并"的**正确做法**：先找不对称点，证明它在新结构里仍然成立。

### 🟡 CCN 5 是一道很窄的门：推导式里的 `if` 也计数

两次先降后升：

- `_extract_prefixed_lines` 第一版用生成器表达式
  `line for line in ... if line and not _is_skippable_meta(line) and line.startswith(prefix)`
  ——三个条件串在同一个 `if` 里，CCN 直接 **7**。改成 `_is_content_line(line, prefix)`
  提前返回，才落到 5。
- `iter_added_lines_by_file` 把 `_flush` 提出来后又变 CCN 6，因为"入口空文本/非 diff"
  那两个 `if` 还留着。再抽 `_non_unified_fallback()` 返回 `None` 表示"继续走正常路径"，
  才到 5。

> 记第 4 次：**推导式/生成器里的多个 `if` 不降 CCN，只增不减**。要降必须把条件
> 挪进独立函数。

### 等价比对（66 行输出，全部一致）

- `config.manager`：9 种构造组合（str/Path 路径、`config_file` 优先、显式 config 覆盖、
  defaults 回落、缺失文件、`LOAD_DEFAULT_CONFIG` 开关）+ 6 种 `merge` 重载组合。
- `feedback.notifier`：5 种 URL（空/非 http(s)/http/https/自定义 timeout）、空列表、
  传输异常（`RuntimeError` 不吞、`ConnectError` 返回 `[]`）、序列化失败、
  防抖三态（首次推送 / 窗口内跳过 / `debounce_minutes=0` 关闭）。
- `utils.diff_utils`：10 种 diff 文本（完整 / 空 / 空白 / 非 diff / 裸代码 / 只有头部 /
  CRLF / `\ No newline` / `/dev/null` 新增 / 删除文件）× 三个提取函数 + 4 种路径解析。

唯一差异是 `RecurrencePattern.first_seen/last_seen` 的 `datetime.now()` 默认值，
规范化后 **66 行完全相同**。

### 基线推进

| 指标 | 本轮开始 | 本轮结束 |
|---|---|---|
| 超标函数 | 238 | **233** |
| 涉及文件 | 67 | **64** |

累计已清零 **41 个文件**。测试 2855（持平），覆盖率 91.23% → **91.26%**。

## [0.10.16] - 2026-10-23

### 🐛 fix(utils): `chunk_text` 在 overlap 接近块长时**死循环**（既有缺陷）

重构 `helpers.py` 时，等价比对脚本**挂死**了。查下去发现是 `chunk_text` 的
游标推进有缺陷：

```python
start = end - overlap if end < len(text) else end
```

当 `end - overlap <= start` 时游标**不前进**，`while` 永不退出。触发条件比想象的宽得多：

- `overlap >= chunk_size`（最直观）
- **`overlap` 只比 `chunk_size` 小一点**，且块尾恰好按词边界回退了很多——
  比如 `chunk_size=10, overlap=9` 遇到 `"hello world"`，回退到 `last_space=5`，
  于是 `end = start+5`、`start = end-9`，当场打转

实测 88 个参数组合里 **20 个 HANG**，`chunk_size=10/overlap=9`、`5/4`、
`30/29`、`50/49` 全线挂死。默认参数（1000/100）不触发，所以一直没被发现。

**修复**：`_next_cursor(start, end, total, overlap)` 强制游标至少前进 1 字符。
修复后同样 88 组全部正常返回，且与旧版的差异**全部集中在原本 HANG 的那 20 项**，
其余 68 项逐字节相同。

### ✅ 给"会挂死"的缺陷补回归测试：不能用 `ThreadPoolExecutor`

新增 `test_chunk_text_terminates_when_overlap_not_smaller_than_chunk`（4 个参数化用例）。

第一版用 `with ThreadPoolExecutor(...) as pool: future.result(timeout=5)`——
**反向验证时整个 pytest 挂死**：异常抛出后 `__exit__` 会 join 那个仍在死循环的
工作线程，超时形同虚设。

改成 `threading.Thread(daemon=True)` + `join(timeout=5)` + `assert not worker.is_alive()`。
反向验证（把 `max(...)` 去掉）确认：修复版 `FINISHED`/exit=0，
注入缺陷后 `ALIVE`/exit=2。

> 教训：验证"死循环"类缺陷的测试，**任何会等待工作线程退出的上下文管理器都不能用**。
> 这类测试本身必须是"能失败"的，否则它只是把一个卡死换成了另一个卡死。

### 🔴 等价比对脚本被死循环拖死，导致 `git stash` 差点丢改动

比对脚本跑到旧版时挂住 → 我 kill 了后台 job → 但**同一条命令里的 `git stash pop`
还没执行**，三个源文件的改动滞留在 stash 里。及时发现并 `stash pop` 恢复。

**规则**：`git stash push` 与 `stash pop` **不要塞进同一个长命令**，
尤其当中间步骤可能挂死/被 kill 时。要么分两条命令，要么在 pop 之前先
`git stash list` 确认。这条和上一轮"`git checkout --` 误伤"是同一类风险。

### refactor(src): 再清 3 个文件

| 文件 | 清理前 | 现状 |
|---|---|---|
| `src/utils/helpers.py` | 2 个函数 CCN 10 / 8 | **0** |
| `src/utils/excel_reader.py` | 2 个函数 CCN 11 / 7 | **0** |
| `src/analyzer/reasoning/generator.py` | 2 个函数 CCN 10 / 9 | **0** |

### 🟡 又一处"顺手统一"会改日志：`task_id <= 0` 原本**静默**跳过

`excel_reader` 里原实现：解析失败走 `except` 打 warning，而**解析成功但
`task_id <= 0` 是静默 continue**。我第一版把两者都归成 `None` 并统一打 warning
——非正数单号会突然开始在日志里刷。

改成三态哨兵：正整数 / `_INVALID`（解析失败，打 warning）/ 其它整数（静默跳过）。

> 这是本轮第 2 次因"合并相似分支"改变**日志序列**（上轮是 `introduce_diff`）。

### 等价比对

- `chunk_text`：88 组参数 × 11 种文本，逐项子进程 + 8s 超时（避免一项挂死拖垮全部）⇒
  修复版 0 HANG；与旧版差异 20 处，**全部**是旧版 HANG 的那 20 项。
- `excel_reader` 15 组（含大小写列名、精确 vs 模糊优先级、重复列、非正数、浮点单号、
  空列名、非 Excel 内容、文件不存在）。
- `reasoning.generator` 13 组 analyze + 9 组 `_parse_response`，
  **完整比对 system_prompt / user_prompt 与调用次数**（40 行输出，除临时目录路径外逐字节相同）。

### 基线推进

| 指标 | 本轮开始 | 本轮结束 |
|---|---|---|
| 超标函数 | 244 | **238** |
| 涉及文件 | 70 | **67** |
| 累计超标量 Σ(CCN−5) | 1593 | **1568** |
| 有测试保护的文件 | 38 | **35** |

累计已清零 **38 个文件**。测试 2851 → **2855**，覆盖率 91.20% → **91.23%**。

## [0.10.15] - 2026-10-23

### refactor(src): 再清 3 个文件（超额 7 的那批）

| 文件 | 清理前 | 现状 |
|---|---|---|
| `src/analyzer/handlers/review.py` | 1 个函数 CCN 12 | **0** |
| `src/visualization/cluster_scatter.py` | 2 个函数 CCN 10 / 7 | **0** |
| `src/analyzer/review/conclusion_reviewer.py` | 2 个函数 CCN 12 / 6 | **0** |

### 🔴 差点把 `strip()` 偷偷加进 prompt：`_text_of` 不能拿来取 `fault_description`

`_build_material` 里 `fault_description` 原本是 `(fault_info.get("description", "") or "")[:200]`
——**不 strip**。我为了收口重复的 `or ""`，顺手换成了 `_text_of(...)`，
而 `_text_of` 内部有 `.strip()`。

这意味着**超长描述首尾的空白会被吃掉**，prompt 字节因此改变（AC"prompt 字节级不变"直接破）。
测试全绿——因为没有一个测试去比 prompt 的首尾空白。

已改回原表达式并加注释说明"此处不 strip：与改造前保持字节一致"。

**规则**：收口相似代码时，先逐条比对每个相似点的**精确语义**（strip/lower/去重/默认值），
长得像 ≠ 语义相同。凡是被标为"字节级不变"的产物（prompt、报告、快照），
这类"顺手统一"是最危险的重构。

### 🔴 又一个"推导式不降 CCN"，这次连试三次

`apply_conclusion_review` 从 `for` 循环改成两个带条件的列表推导后，CCN **从 6 涨到 7**
（每个推导的 `if` 各算一个分支）。改成单次遍历 + 显式 `if/else` 才降到 5。

同一轮里 `_trace_for` 也踩了：8 个参数把 CCN 顶到 7，先想着"用参数表收敛"，
结果 `labels.index(label)` 被塞进循环里、更慢更绕。最后是抽出 `_legend_style` +
`_hover_pair` 两个纯函数才下去。

**这两次合起来说明**：`for` 循环里的 `if` 和推导式里的 `if` 对 lizard **完全等价**。
降 CCN 的唯一有效手段是**把判断移到独立的具名函数里**，不是换语法。

### ✅ 补齐覆盖率：新增 2 条散点图测试并反向验证

本轮第一次全量跑出来覆盖率 91.19%，比上轮（91.20%）**掉了 0.01%**——因为重构
新增了 `_hover_pair` 的 `not show_hover` 分支，而原有测试只测 `show_hover=True`。

补 `test_create_figure_without_hover`（断言 `text` 与 `hovertemplate` 同为 `None`）
与 `test_create_figure_with_hover_keeps_text`（对照组）。

**反向验证**：把 `if not show_hover: return None, None` 删掉后重跑 →
`test_create_figure_without_hover` 变红、对照组仍绿（证明它精确锁住该分支）。恢复后再跑全绿。

> 写测试时的两个小坑：`prepare_data` 至少要 4 个点才能跑 UMAP（2 个点报
> `zero-size array to reduction operation maximum`）；以及 `viz` 是
> `ClusterScatterVisualizer`，不是 `ClusterScatterPlot`。

### 等价比对：34 行逐字节相同

覆盖 scatter 7 组数据 × 2 种 show_hover 的**完整 Figure 序列化**
（trace 名/x/y/text/hovertemplate/颜色 + 全部 layout 字段），
`_build_hover_text` 4 组，`apply_conclusion_review` 8 组（含 items 缺失、None 项、部分对齐），
`review_conclusions` 8 组（全保留/全撤销/深度影响/全专家失败/部分失败/无意见/无 items/无复审器）。

### 基线推进

| 指标 | 本轮开始 | 本轮结束 |
|---|---|---|
| 超标函数 | 249 | **244** |
| 涉及文件 | 73 | **70** |
| 累计超标量 Σ(CCN−5) | 1615 | **1593** |
| 有测试保护的文件 | 41 | **38** |

累计已清零 **35 个文件**。测试 2849 → **2851**，覆盖率 91.20% → **91.20%**（持平）。

## [0.10.14] - 2026-10-23

### refactor(src): 再清 3 个文件（超额 5~6 的那批）

| 文件 | 清理前 | 现状 |
|---|---|---|
| `src/analyzer/introduce_diff.py` | 1 个函数 CCN 11 | **0** |
| `src/analyzer/review/material.py` | 3 个函数 CCN 8 / 7 / 6 | **0** |
| `src/feedback/manager.py` | 2 个函数 CCN 8 / 7 | **0** |

### 🟡 抽函数时差点改掉日志序列（这次是"多打一条"）

`fetch_introduce_task_diff` 原本两条出口都是 `return ""`，但**日志不同**：

- API 抛异常 → `logger.warning("拉取...失败(降级忽略)")`，**然后直接返回**
- API 成功但没有 diff → `logger.info("...无代码变更内容")`

我第一版抽出 `_commits_or_empty()` 用 `""` 当哨兵，把两条路并成一条，
于是**异常路径会多打一条 info 日志**——测试不会红，但线上日志会变。

修法：用 `None`（失败）与 `[]`（成功但空）区分，异常路径 `return ""` 前不再打 info。

**规则**：抽函数时把"两个分支都 `return` 同一处"当成等价，是错的。
`return` 的值相同不代表**副作用序列**相同。合并分支前先逐条比对副作用
（日志、计数、缓存写入、metrics）。

### 等价比对：60 行逐字节相同

覆盖 introduce_diff 14 组（缺字段/两种拼写共存/非数字单号/空 commits/
全空 diff/接口异常/单号是 0/超长截断/API 客户端为 None）、
review material 10×3 组（非 dict/commits 非 list/混合脏结构/超长描述/None 字段）、
feedback manager 19 组（空库统计/造数据后统计/9 种筛选组合/审核不存在与存在的记录/审核后统计）。

> 本轮比对脚本第一次运行时在 feedback 那段 `.FATAL`：Windows 下
> `tempfile.TemporaryDirectory` 清理时撞上 SQLite 未关闭的文件锁（WinError 32）。
> 改成显式 `conn.close()` + 自行 `shutil.rmtree(ignore_errors=True)` 才过。
> 注意：**若无 `.FATAL` 检查，这段会静默跳过而其余段落相同**，又一次差点漏掉。

### 基线推进

| 指标 | 本轮开始 | 本轮结束 |
|---|---|---|
| 超标函数 | 255 | **249** |
| 涉及文件 | 76 | **73** |
| 累计超标量 Σ(CCN−5) | 1632 | **1615** |
| 有测试保护的文件 | 44 | **41** |

累计已清零 **32 个文件**。覆盖率 91.15% → **91.20%**。

## [0.10.13] - 2026-10-23

### refactor(src): 再清 5 个文件（超额 4~5 的那批）

| 文件 | 清理前 | 现状 |
|---|---|---|
| `src/analyzer/handlers/reuse.py` | 1 个函数 CCN 9 | **0** |
| `src/api/job_store.py` | 2 个函数 CCN 8 / 6 | **0** |
| `src/cli/commands/fetch.py` | 2 个函数 CCN 8 / 6 | **0** |
| `src/analysis/root_cause/prompts.py` | 1 个函数 CCN 10 | **0** |
| `src/analyzer/labeling/generator.py` | 1 个函数 CCN 10 | **0** |

### 🔴 抽函数时差点改掉异常语义：裸 `raise` 出了 `except` 块就失效

`job_store.create_or_get` 原来在 `except sqlite3.IntegrityError:` 里判断
"查不到既有 job 就 `raise` 重抛"。我把这段抽成 `_idempotent_hit()` 方法后，
**`raise` 已经不在任何 `except` 块内**——它不再是"重抛当前异常"，而是
`RuntimeError: No active exception to reraise`，会把真实的完整性错误吞掉、
换成一个更难排查的错。

**修法**：把异常对象**显式传进去**，`raise conflict`。

**规则**：把 `except` 块里的 `raise`（裸重抛）搬到别的函数时，必须同时把
异常对象传过去。`raise`、`sys.exc_info()`、`__context__` 这类都依赖**当前帧**
的异常状态，跨函数就没了。

### 🔴 同一个坑换了个形式又踩了一次：`_first_line_with` 里的分支爆炸

`labeling/generator.py` 的 `_strip_code_fence` 从 for 循环改成
`next((i for i, ln in enumerate(lines) if "{" in ln), -1)` 之后，CCN 反而**从 8 涨到 9**
——生成器表达式里的 `if` 同样计入分支，而且 `reversed` + 索引换算又加了一层判断。

最后拆成 `_first_line_with(lines, needle)` 独立方法，CCN 才真的下去。
**教训**：改成"看起来更 Pythonic"的推导式不等于降低复杂度，lizard 数的是分支不是行数。

### ⚠️ 等价性比对脚本第二次因为"调用重构后新增的符号"而静默跳过

上一轮已经记过这条教训，这轮在 CLI 部分又犯了一次：脚本直接调
`f._parse_task_ids` / `f._resolve_task_ids`——都是我这次新抽的私有函数，
旧版没有，于是旧版只输出一行 `AttributeError`，13 组 CLI 用例**全部没比到**。

改成走 **Typer 公开命令入口**（`CliRunner.invoke(f.app, ["batch", ...])`）后，
6 条命令路径（含真实 API 失败 + 汇总打印）才真正被对比。
另外加了时间戳归一化（`<TS>`），否则日志行的时间会把差异淹没。

**这条已经犯两次了，升级为硬规则**：比对脚本里出现的每个符号，都要先问
"它在旧版存在吗"。若不确定，就只走公开入口。

### 等价比对：43 行逐字节相同

覆盖 reuse 7 组（strong/无结论/无缓存/缓存抛异常/provider 缺失/provider 抛异常）、
job_store 12 组（幂等命中、incident 元数据、空 task_ids、7 种分页组合）、
CLI 6 条命令路径、render_incident_context 8 组（含 DR-007 人工结论列过滤）、
label generator 10 组响应形态（含 fenced / 嵌套花括号 / 单行 fence / 残缺 JSON）。

### 基线推进

| 指标 | 本轮开始 | 本轮结束 |
|---|---|---|
| 超标函数 | 262 | **255** |
| 涉及文件 | 81 | **76** |
| 累计超标量 Σ(CCN−5) | 1654 | **1632** |
| 有测试保护的文件 | 49 | **44** |

累计已清零 **29 个文件**。覆盖率 91.08% → **91.15%**。

## [0.10.12] - 2026-10-23

### refactor(src): 再清 3 个文件，并给"装饰器贴错函数"加结构性防护

| 文件 | 清理前 | 现状 |
|---|---|---|
| `src/analyzer/duplicate/issue_map.py` | 1 个函数 CCN 9 | **0** |
| `src/report/standards_wording.py` | 1 个函数 CCN 8 | **0** |
| `src/api/routes/analyze.py` | 2 个函数 CCN 6/7 | **0** |

- `issue_map.py`：`_read_frame`（读表 + 缺列校验）/ `_is_blank`；
  `if key not in mapping` 改 `dict.setdefault`——原代码对已存在 key 也会 `int(urid)`，
  所以 `setdefault` 不改变求值时机。
- `standards_wording.py`：抽出 `_unregistered` / `_empty_note` / `_note_for`。
  `mode == "llm_rerank"` 提成 `_SILENT_WHEN_HAS_MATCHES` frozenset。
- `analyze.py`：抽出 `_failed_response` / `_completed_response` / `_http_error` /
  `_invalid_task_id` / `_result_error` / `_result_lookup_config` / `_load_result`。
  `_result_lookup_config` 的注释保留"绝不触发 LLM"这条约束。

### 🔴 同一个错误，我犯了三次

拆分带装饰器的函数时，替换锚点**没包含上方的 `@router.get(...)`**，装饰器就留在了
新插入的 helper 上。三次分别是：

1. `clusters.py` 的 `GET /clusters/{cluster_id}` → 装饰器落到 `_to_task_info`
2. `analyze.py` 的 `GET /tasks/{task_id}/result` → 落到 `_http_error`
3. 同上的第二次尝试 → 落到 `_load_result`（这次更糟：`_load_result` 有
   `config_manager: ConfigManager` 参数，FastAPI 把它当 pydantic 字段，**整个模块导入失败**）

前两次都是被"具体状态码必须是 404/400"的测试抓住的。第三次直接把应用打挂了。

**这次不再只写教训，而是加结构性防护**：`tests/api/test_route_decorator_placement.py`
用 AST 扫描 `src/api/routes/*.py`，断言每个 `@router.*` 装饰器的目标函数名**不得以下划线
开头**。路由处理器一律是公开函数，所以这条不变量正好编码了"装饰器不许落在 helper 上"。

**反向验证过**：把 `analyze.py` 的装饰器人为贴回 `_http_error` 后，新测试变红
（`test_router_decorator_is_not_left_on_a_private_helper[analyze.py]`），
原有的两条状态码测试同时也红；恢复后全绿。

**为什么值得加这层**：状态码断言只在"有人真的调那个 URL"时才报错，而装饰器贴错后
helper 自身的单测照样绿。AST 检查是**静态**的，改错当场红，不依赖有没有人跑那条路径。

### 过程失误：`git checkout -- <file>` 把整份重构冲掉了

做反向验证时我用 `git checkout -- src/api/routes/analyze.py` 恢复"注入缺陷"的文件，
但那份文件里的重构**尚未提交**，于是连重构一起回滚了。之后不得不重做一遍（也就是
上面第 3 次踩装饰器坑的那次）。

**规则**：在工作区有未提交改动时，绝不用 `git checkout -- <file>` 恢复文件。
反向验证的正确做法是**手工把改动改回去**（或用 `git stash` + 精确 `stash pop`），
并把"注入的缺陷"和"要保留的重构"分开。

### 等价比对：44 行逐字节相同

覆盖 issue_map 12 组（含重复 urId / 空单元格 / 缺列 / 无 sheet / 文件不存在）、
standards_wording 16 组（8 个 mode × 有无匹配 + 默认参数）、analyze 的 3 组转换 +
4 组非法 ID + 路由表结构。

这一轮的比对脚本特意只调**两版都存在的公开符号**（上一轮的教训），
并确认旧版输出里没有任何 `.FATAL`。

### 基线推进

| 指标 | 本轮开始 | 本轮结束 |
|---|---|---|
| 超标函数 | 266 | **262** |
| 涉及文件 | 84 | **81** |
| 累计超标量 Σ(CCN−5) | 1664 | **1654** |
| 有测试保护的文件 | 52 | **49** |

累计已清零 **24 个文件**。测试数 2837 → **2849**（新增 12 条路由结构防护测试）。

## [0.10.11] - 2026-10-23

### refactor(src): 再清 6 个文件（单函数超额 1~2 的那批）

延续"从只超 1~2 的文件往上做"的策略，这批 6 个文件全部清零：

| 文件 | 清理前 | 现状 |
|---|---|---|
| `src/config/validator.py` | 2 个函数 CCN 6 | **0** |
| `src/analyzer/handlers/preprocess.py` | 2 个函数 CCN 6 | **0** |
| `src/analyzer/handlers/report.py` | 1 个函数 CCN 7 | **0** |
| `src/analyzer/llm_provider.py` | 1 个函数 CCN 7 | **0** |
| `src/analyzer/review/delphi_reviewer.py` | 1 个函数 CCN 7 | **0** |
| `src/clustering/analyzer.py` | 1 个函数 CCN 7 | **0** |

几个值得留意的拆法：

- **`validator.py`**：`base_url`/`api_path_prefix` 的"必填 + 前缀正确"是同一形状，
  抽 `_require_prefixed`；但 `embedding.base_url` 是**可选**字段（填了才校验），
  语义不同，单独抽 `_has_bad_prefix`。**没有把两种语义硬塞进一个函数**。
- **`preprocess.py`**：`_has_image_placeholders` 的四个判据用 `any((...))` 一步到位。
  这里 `any()` 安全——四个元素都是纯布尔表达式，无副作用。
  `enrich_with_image_evidence` 抽出 `_note_evidence_gap`（降级登记，集中一处）
  与 `_inject_evidence`（segment + 合并文本）。**两处降级文案必须逐字保留**：
  一条讲"图在但没读出"，一条讲"提取过程异常"，语义不同，不能合并成一句。
- **`report.py`**：兜底建议抽 `_fallback_suggestions`。"有 improvements 就不用兜底"
  的优先级原样保留。
- **`llm_provider.py`**：`generate` 抽出 `_request_kwargs` 与 `_handle_call_error`。
  重试判据 `attempt < _MAX_ATTEMPTS and isinstance(...)` 与原
  `not final and isinstance(...)` 等价（`final` 就是 `attempt == _MAX_ATTEMPTS`）。
- **`delphi_reviewer.py`**：原代码两个分支构造**完全相同**的字典、只差进哪个桶。
  抽 `_annotate` 消掉重复，撤销判据提成模块级 `REVOKING_VERDICTS`。
  这里没有复用 `VALID_VERDICTS`——那个是三元组含 `violation`，判"撤销"会错。
- **`clustering/analyzer.py`**：拆 `_validated_input` / `_labels_for`。
  特意核对了**校验顺序未变**（空输入 → reshape → 算法分派），因为两者同时触发时
  抛的 `ClusteringError` 类型不同。

### 等价比对：105 行逐字节相同

覆盖 validator 13 组配置、preprocess 12 组图片证据场景 + 9 组占位符判据、
report 7 组兜底建议、llm 6 组重试剧本、delphi 4 组裁决、cluster 5 组输入。

**过程中发现并修正了比对脚本自身的一个盲区**：初版直接调私有方法
`ReportHandler._fallback_suggestions`，但该方法在**旧版不存在** ⇒ 旧版那一行报
`AttributeError`，等于这段根本没比到。改成走公开入口 `generate_report` +
stub generator 抓实参后，7 组建议的实参才真正被对比。

**教训**：等价性比对脚本若调用"重构后才有"的符号，会**静默跳过**该段。
比对脚本本身也要检查——"旧版没报错"不能只看有没有差异行，要看旧版有没有
`.FATAL` / `.ERR` 记录。

### 基线推进

| 指标 | 本轮开始 | 本轮结束 |
|---|---|---|
| 超标函数 | 274 | **266** |
| 涉及文件 | 90 | **84** |
| 累计超标量 Σ(CCN−5) | 1676 | **1664** |
| 有测试保护的文件 | 58 | **52** |

累计已清零 **21 个文件**。

## [0.10.10] - 2026-10-23

### refactor(src): 开始清 `src/`，先拿 3 个"只超 1"的文件热身

上一轮结束时 `scripts/` 里"有测试保护"的文件已全部清零，剩下 29 个脚本全无测试
（等你定夺"补测试 / 删 / 手工验证"）。本轮改走**风险更低的那一半**：`src/` 是
生产代码，有 91% 覆盖率兜底，改错了测试会红。

| 文件 | 清理前 | 现状 |
|---|---|---|
| `src/analyzer/duplicate/reuser.py` | 1 个函数 CCN 6 | **0** |
| `src/analyzer/handlers/fetch.py` | 1 个函数 CCN 6 | **0** |
| `src/api/routes/clusters.py` | 1 个函数 CCN 6 | **0** |

- `reuser.py`：`apply_reused_conclusion` 拆出 `_reuse_audit` / `_merge_deep_root_causes`。
  后者保留了"主单无深度结论时不写该键"的原语义（改成无条件赋值会凭空造出
  `deep_root_causes: None`，属于行为变更，已避免）。
- `fetch.py`：`fetch_task` 拆出 `_load_cached` / `_save_cached` / `_try_cache`。
- `clusters.py`：`get_cluster_detail` 拆出 `_to_task_info` / `_cached_cluster` /
  `_detail_failed`。

### 🔴 编辑时把路由装饰器"贴错了函数"

替换 `get_cluster_detail` 时我从 `async def get_cluster_detail(` 开始匹配，
没包含它上方那段 `@router.get("/clusters/{cluster_id}", ...)`，结果装饰器留在了
新插到它前面的 `_to_task_info` 上。

后果：`GET /clusters/{cluster_id}` 实际指向 `_to_task_info`，FastAPI 把
`cluster_id` 当成缺少的查询参数 ⇒ 一律 **422**（不是 404）。

测试当场抓住：`test_not_found` 期望 404 实得 422。**这条测试的价值就在于此**——
`assert response.status_code == 404` 这种"具体值"断言，比
`assert response.status_code != 200` 强得多，它把"走进了错误的处理器"也一并锁住。

**教训**：用文本匹配替换一个带装饰器的函数时，替换锚点必须**从装饰器那一行开始**，
否则装饰器会被"留给"别人。改完应立刻跑该文件的测试，而不是攒到最后。

### 还修了一个真实存在的测试隔离缺陷（不是并行噪声）

全量跑时 `tests/api/test_config_gate.py::test_clusters_list_is_available` 反复偶发失败，
它断言 `total_clusters == 0`。前几轮我把这判成"xdist 并行资源竞争"——**这个判断是错的**。

实测根因：`tests/api/routes/test_clusters.py` 最后一个测试
`test_unexpected_error_is_redacted_from_response_and_logs` 把模块级可变状态
`src.api.routes.clusters._cluster_cache` 设成 `{42: {...}}` 且**不恢复**。同进程随后
跑 `test_config_gate` 时就读到残留缓存。直接复现：

```python
cluster_routes._cluster_cache = {42: {"tasks": ["SENTINEL"]}}
client.get("/clusters").json()  # => {'total_clusters': 1, ...}   断言失败
```

处置：在 `no_cloud_credentials` fixture 里 `monkeypatch.setattr(cluster_routes,
"_cluster_cache", {})`。"没有云凭据的空系统"本就该是空缓存，这才是该 fixture 应表达的
前置状态，而不是迁就别的测试留下的脏数据。

**教训**：反复偶发的测试不能记成"噪声"就放过。`xdist` 按文件分发，同进程内的
**模块级可变状态**是最常见的跨测试污染源；修法是让**读者**声明自己的前置状态，
而不是要求所有**写者**自觉清理。

### 等价比对证据

| 目标 | 覆盖情形 | 结果 |
|---|---|---|
| `reuser.apply_reused_conclusion` | 主单 6 种形态（full / 无 deep / deep=None / deep={} / 无 urId / 空记录） | 34 行输出**逐字节相同** |
| `FetchHandler.fetch_task` | 5 种缓存×API 组合（命中/未命中/禁用缓存/无 API/两者皆无） | 同上（含 cache 读写调用轨迹、api 调用轨迹） |
| `clusters.get_cluster_detail` | 7 条响应路径（正常×4 / 404 / 500 / 非法数据） | 同上（含状态码与响应体全文） |

### 基线推进

| 指标 | 本轮开始 | 本轮结束 |
|---|---|---|
| 超标函数 | 277 | **274** |
| 涉及文件 | 93 | **90** |
| 累计超标量 Σ(CCN−5) | 1679 | **1676** |
| `src/` 超标文件 | 64 | **61** |

## [0.10.9] - 2026-10-22

### refactor(scripts): 最后 3 个"有测试保护"的 scripts 文件清零

`scripts/` 里此前只剩这 3 个还有测试保护，清完它们后 `scripts/` 的
"有测试"档位归零（其余 32 个文件无测试，另行决策）。

| 文件 | 清理前 | 现状 |
|---|---|---|
| `scripts/align_duplicate_conclusions.py` | 2 个函数 / CCN 20 | **0** |
| `scripts/regenerate_improvements.py` | 1 个函数 / CCN 19 | **0** |
| `scripts/rerun_conclusions.py` | 2 个函数 / CCN 16 | **0** |

`align`（CCN 20）拆出 `_load_records` / `_is_already_reused` / `_is_actionable` /
`_pair_state` / `_dispatch_pair` / `_apply_pair` / `_borderline_entry` /
`_write_borderline` / `_build_candidates`；`main` 拆出 `_build_parser` / `_no_input_guard` /
`_print_stats` / `_report_failed`。

`regenerate_improvements.main`（CCN 19）引入 `RegenRun` 数据类承载"统计 + 措施覆盖计数 +
变更样例"，拆出 `_process_one` / `_load_record` / `_count_measures` / `_count_into` /
`_record_change` / `_write_back` / `_print_coverage` / `_print_summary`。

`rerun_conclusions.run_conclusion_review`（CCN 16）拆出 `_read_progress` / `_urid_of` /
`_should_skip` / `_review_one` / `_merge_review` / `_write_back` / `_process_progress`；
`_mark_reviewer_error` 拆出 `_all_opinions_failed`。

### 🔴 抓到一个"单测全绿但产品输出错"的回归

**发现途径**：重构完 `align_duplicate_conclusions.py` 后，我对真实 `output/`（181 个
progress 文件）分别跑新旧版本的 `--dry-run` 并比对输出。新版 `跳过 59 对`，旧版
`跳过 58 对`。多出来的那一对是 `(11927203, 11948713)`。

**根因**：我为了把 `align` 的 CCN 降到 5，把三段分发改写成一行条件表达式：

```python
if verdict == "borderline":
    borderline.append(_borderline_entry(pair))
# apply 与 skip 都记成主从元组，只是落进不同的桶
(reused if verdict == "apply" else skipped).append(link)   # ← borderline 也落到 skipped
```

`borderline` 的对**同时**进了清单和 `skipped`——58+1 变成 59+1，比总数 59 还多。
把 `borderline` 当 `skip` 的真实后果是：需要人工确认的 borderline 清单看起来
"已经被跳过了"，人工复核环节被静默跳过。

**为什么单测没抓住**：`test_borderline_not_written_but_listed` 断言了
`reused == []`、`len(borderline) == 1`、原文件未改动、清单文件已生成——唯独没断言
`skipped`。测试只锁了"这个对了"和"那个对了"，没锁"两者互斥"。

**处置**：
1. 恢复三段互斥判定（`if/elif/else`）；
2. 补断言 `assert stats["skipped"] == []`；
3. **反向验证**：把缺陷版本重新注入，确认新测试当场判红
   （`FAILED test_borderline_not_written_but_listed` / `assert stats["skipped"] == []`），
   恢复后 7 条全绿。不验证"测试能抓住缺陷"就等于没加测试。

### 等价比对证据

| 文件 | 比对物 | 结果 |
|---|---|---|
| `align_duplicate_conclusions.py` | 真实 `output/`（181 文件）+ `--dry-run` 全量输出 | 1395 字节，SHA256 `79b5651c` **相同**；退出码均 0 |
| `regenerate_improvements.py` | 合成 4 个 progress（含损坏 JSON）的完整 stdout + 统计 | 逐字节相同 |
| `rerun_conclusions.py` | 假 reviewer/loader 驱动的三口径统计 + 落盘文件清单 | 逐字节相同（备份目录时间戳已归一化） |

### 基线推进

| 指标 | 本轮开始 | 本轮结束 |
|---|---|---|
| 超标函数 | 282 | **277** |
| 涉及文件 | 96 | **93** |
| 累计超标量 Σ(CCN−5) | 1721 | **1679** |
| `scripts/` 有测试但超标 | 3 | **0** |

## [0.10.8] - 2026-10-22

### refactor(scripts): 再清 2 个文件到 0

| 文件 | 清理前 | 现状 |
|---|---|---|
| `scripts/generate_alignment_report.py` | 4 个函数，最高 CCN 17 | **0** |
| `scripts/verify_ci_locally.py` | 4 个函数，最高 CCN 16 | **0** |

`resolve_scan_paths`（CCN 17）的三级优先级拆成 `_declared_dirs` / `_plan_paths`
（内含 `_plan_entries` / `_dict_keys` / `_flatten` / `_is_py` / `_existing`）；
`build_report` 拆出 `_score` / `_scan_path_strings` / `_misaligned`；
`extract_reqs` 的结构化分支拆出 `_structured_reqs` / `_declared_ids`；
`collect_test_files` 的路径展开拆出 `_candidates`。

`verify_ci_locally.py`：`main`（CCN 16）拆出 `_build_parser` / `_print_drift` /
`_print_failure_tail` / `_run_steps` / `_print_summary`；`_explain_host_dep_note`（CCN 14）
拆出 `_attribute_one` / `_attribute_failures` / `_print_host_dep` / `_print_repo_owned` /
`_print_reading_notes`；`check_version_drift` 拆出 `_python_version_warnings` /
`_ruff_version_warnings`；`_probe_which_ids_still_fail_without_xp_gate` 拆出
`_rerun_without_xp_gate` / `_probe_result`。

### 一次**差点引入**的缺陷（写在这里因为它很隐蔽）

重构 `_print_summary` 时我写成：

```python
all_ok = all(_print_job(job, rows, with_gitleaks) for job, rows in results.items())
```

`all()` 对生成器**会短路**：一旦某个 job 红了，后面的 job 就**不会被打印**。
原代码用的是 `all_ok = all_ok and not bad`（先打印、后累计），行为是"全打印完再判断"。
换成 `all(generator)` 会让"第一个红 job 之后的明细全部消失"——而这段代码的
全部价值就是**给出完整归属清单**。已改成先列表推导（逐个执行、全部打印）再 `all()`：

```python
outcomes = [_print_job(job, rows, with_gitleaks) for job, rows in results.items()]
return all(outcomes)
```

**通用教训**：把"逐个执行并累计"改写成 `all()`/`any()` 这类短路算子时，
副作用（打印、IO、写文件）会被静默跳过。只有当被调用函数**无副作用**时才可这样改。

### 等价比对证据

| 文件 | 比对物 | 结果 |
|---|---|---|
| `generate_alignment_report.py` | `build_report()` 产出的报告（去掉 timestamp/head_commit/spec_hash） | 9 字段 / 1022 字节，SHA256 `71f424dd` 相同 |
| `verify_ci_locally.py` | `--quick` 的完整 stdout（归一化耗时数字） | 1921 字节，SHA256 `8f5013c5` 相同；退出码均 0 |

### 基线推进

| 指标 | 本轮开始 | 本轮结束 |
|---|---|---|
| 超标函数 | 290 | **282** |
| 涉及文件 | 98 | **96** |
| 累计超标量 Σ(CCN−5) | 1769 | **1721** |

## [0.10.7] - 2026-10-22

### fix(ccn_debt_report): "有测试保护"判据被 docstring 骗过——漏报 7 个无测试文件

`tests/test_scripts_type_scope.py` 的模块 docstring 里写着：

```
- `scripts/analyze_faults.py` / `analyze_faults_v2.py`：早期一次性调研脚本，与
  `[tool.ruff] exclude` 里同一批文件，无人调用、无测试，……
```

这是在**解释为什么把它排除**，不是在测它。但看板按裸文本正则取"被引用面"，
于是把 `analyze_faults.py` 标成"有测试保护"——一句话注释让一个**无测试**文件
跳进了"可放心重构"的优先级队列。

更糟的是这批文件正是 CCN 最高、风险最大的那批：

| 文件 | 最大 CCN | 之前被误标 |
|---|---|---|
| `scripts/generate_client_report.py` | 51 | 有测试 |
| `scripts/compare_ai_vs_manual_review.py` | 50 | 有测试 |
| `scripts/export_review_archive.py` | 42 | 有测试 |
| `scripts/analyze_faults.py` | 31 | 有测试 |

修正：`_strip_docstrings_and_comments()` 走 AST 把所有 string 常量的行区间清空，
再剥 `#` 注释，**只留代码**作引用面。解析失败时退回原文（方向保守：宁可漏判"有测试"）。

效果：**无测试文件 29 → 36**（多认出 7 个），有测试 72 → 65。
"先补测试再重构"这条优先级的判断对象这才对上了。

### refactor(scripts): 三个文件整文件清零

| 文件 | 清理前 | 现状 |
|---|---|---|
| `scripts/analyze_faults.py` | 1 个函数 CCN 31 | **0** |
| `scripts/gen_standards_provenance.py` | 5 个函数，最高 CCN 19 | **0** |
| `scripts/ccn_debt_report.py`（含本轮新增函数） | — | **0** |

`analyze_faults.py`：160 行 / CCN 31 的巨型函数按原有六段（读数据 → 加载配置 →
初始化组件 → 逐条处理 → 聚类 → 出报告）拆成同名子函数，每段仍是原来那段代码。

`gen_standards_provenance.py`：`build_manifest` 按三个文件族拆成
`_pdf_pipeline_files` / `_hand_authored_files` / `_online_pipeline_files`；
`run_stability` 拆出 `_parse_once` / `_check_parse_stability` / `_manifest_stable`；
`_sha256` 的目录分支拆成 `_sha256_dir`；`main` 拆出 `_build_parser` / `_print_counts` /
`_check_written` / `_load_or_report` / `_report_problems`。

### 行为等价性证据

| 文件 | 比对物 | 结果 |
|---|---|---|
| `analyze_faults.py` | 合成 Excel 驱动的完整 Markdown 报告 | 1111 字节，SHA256 `4175a806` 相同 |
| `gen_standards_provenance.py` | 重生成的 `standards_provenance.json` | 45436 字节，SHA256 `c8aac4ab` **逐字节相同**；`--check` 与 `--stability` 均通过 |

`analyze_faults.py` 的对照方式值得一提：它依赖 Excel + 外部 LLM/embedding 服务，
没法真跑。于是用 pandas 合成一张含 NaN 单元格的 3 行表，把 embedding 与
RulesEngine 替身化，并**故意让其中一条 embedding 抛异常、一条规则检查抛异常**，
把两条 `except` 分支都走到，再比对最终报告全文——两条错误分支的输出行
（`[Embedding错误]` / `[规则检查错误]`）也在比对范围内。

### 一处自己挖自己填的坑

新加的 `_strip_docstrings_and_comments` 自己 CCN 10，被
`test_ccn_debt_report.py::test_self_has_no_oversized_functions` 当场抓红——
这条自反测试是上一轮特意留下的，这次正好兑现了价值。拆成
`_is_string_constant` / `_node_span` / `_string_spans` / `_blank_spans` 后归零。
（第一次拆分后仍报 CCN 6，因为 `and` 短路和 `getattr` 默认值也计入分支。）

### 一个被排除的伪缺陷

`--stability` 报"清单 40341 字节"，而文件是 45436 字节。看着像 bug，实测是
**字符数 vs UTF-8 字节数**：文件 40341 个字符 / 45436 个字节，中文占多字节。
用 `git stash` 对未重构版本跑一遍，同样报 40341 ⇒ 既有现象，非本次引入，无需修。

### 基线推进

| 指标 | 本轮开始 | 本轮结束 |
|---|---|---|
| 超标函数 | 296 | **290** |
| 涉及文件 | 100 | **98** |
| 累计超标量 Σ(CCN−5) | 1803 | **1769** |
| 无测试保护的文件 | 33（按修正后口径） | **33** |

## [0.10.6] - 2026-10-22

### refactor(scripts): `scan_zero_reader_assets.py` 13 → 8 个超标函数（进行中）

零读者资产扫描器，782 行、13 个超标函数，是 `scripts/` 里超额量最大的文件。
本批先清掉 5 个（含 CCN 16、14、12 各一个），剩余 8 个留待下批。

| 函数 | 清理前 | 处理 |
|---|---|---|
| `_name_tokens` | CCN 9 | 抽 `_node_tokens` / `_alias_tokens`（按节点类型取值） |
| `_bound_names` | CCN 16 | 抽 `_node_bound` + 派发表 `_BOUND_RULES`，及 `_targets` / `_arg_names` / `_def_names` / `_alias_bound` / `_assign_bound` / `_withitem_bound` / `_except_bound` / `_names_of` / `_target_of` |
| `_resolve_import` | CCN 14 | 抽 `_relative_anchor` / `_join_module` / `_import_base` / `_symbol_paths` / `_from_import_evidence` |
| `_launch_evidence_files` | CCN 12 | 抽 `_all_tracked_files` / `_rglob_tracked` / `_git_all_files` / `_under_prefix` / `_is_launch_evidence` |
| `_entry_point_modules` | CCN 9 | 抽 `_has_main_guard` / `_launch_mentions` |
| `_mentions` | CCN 7 | 抽 `_is_whole_word_hit` / `_touches_identifier` |
| `_imported_modules` | CCN 7 | 抽 `_import_roots` |
| `_root_py_files` | CCN 7 | 抽 `_is_root_level` |

`_bound_names` 的处理值得一提：拆成 if/elif 后仍是 CCN 11（每个 `isinstance` 都算一个分支），
所以改用**派发表** `_BOUND_RULES`——每加一种 AST 节点只需加一行，复杂度不再随节点种类增长。

### 行为等价性：每次改动后都重跑扫描器并比对输出

这个扫描器是 Gate 的一部分，判错的后果是"把有读者的资产报成零读者"（进而误删）。
所以每做一步重构都完整跑一次 `--json` 并与基线比对，**7 次改动、7 次输出 SHA256 全部相同**：

```
zr_before  42240 字节  3858274df248afc2
zr_nowB    42240 字节  3858274df248afc2
```

### 过程中犯的两个错（已修正，记录以免重犯）

1. **`_node_bound` 派发表初版引用了不存在的 `_targets_target`**，且 `Final[tuple[tuple[type, Any], ...]]`
   的类型标注让 mypy 报 `Incompatible types in assignment`。改成 `Callable[[Any], set[str]]` 的
   具名别名 `_BoundRule` 后通过。
2. **删重复定义时删多了。** `_resolve_import` 一度有两份定义（mypy `no-redef`），用脚本删掉第一份时
   把紧随其后的 `_ImportEvidence` / `_symbol_paths` / `_from_import_evidence` 一并删了，
   导致 `F821 Undefined name`。教训：按行号区间批量删除前，必须确认区间边界属于要删的那一块。

### 基线推进

| 指标 | 本轮开始 | 本轮结束 |
|---|---|---|
| 超标函数 | 309 | **304** |
| 涉及文件 | 101 | 101 |
| 累计超标量 Σ(CCN−5) | 1888 | **1847** |

### refactor(scripts): `scan_zero_reader_assets.py` 13 → 0（全部清零）

零读者资产扫描器，782 行、13 个超标函数，是 `scripts/` 里超额量最大的文件。

| 函数 | 清理前 | 处理 |
|---|---|---|
| `_name_tokens` | CCN 9 | 抽 `_node_tokens` / `_alias_tokens` / `_str_constant`（按节点类型取值） |
| `_bound_names` | CCN 16 | 抽 `_node_bound` + 派发表 `_BOUND_RULES`，及 `_targets` / `_arg_names` / `_def_names` / `_alias_bound` / `_assign_bound` / `_withitem_bound` / `_except_bound` / `_names_of` / `_target_of` |
| `_resolve_import` | CCN 14 | 抽 `_relative_anchor` / `_join_module` / `_import_base` / `_symbol_paths` / `_from_import_evidence` |
| `_launch_evidence_files` | CCN 12 | 抽 `_all_tracked_files` / `_rglob_tracked` / `_git_all_files` / `_under_prefix` / `_is_launch_evidence` |
| `_entry_point_modules` | CCN 9 | 抽 `_has_main_guard` / `_launch_mentions` / `_guard_modules` |
| `_mentions` | CCN 7 | 抽 `_is_whole_word_hit` / `_touches_identifier` |
| `_imported_modules` | CCN 7 | 抽 `_import_roots` |
| `_root_py_files` | CCN 7 | 抽 `_is_root_level` / `_local_root_py` |
| `scan_dead_modules` | CCN 15 | 抽 `_audited_definitions` / `_scan_one_module` / `_dead_module_candidate` / `_dead_module_finding` / `_dead_module_hint` / `_is_dead_module` / `_dead_symbols_of` / `_dead_symbol_finding` |
| `_render` | CCN 11 | 抽 `_section` / `_dead_module_block` / `_stale_block` / `_dead_symbol_block` / `_orphan_block` / `_ledger_line` |
| `_known_modules_still_dead` | CCN 7 | 抽 `_still_dead_entry` |
| `_import_reason` | CCN 6 | 抽 `_symbol_hit` |
| `main` | CCN 6 | 抽 `_build_parser` / `_result_json` |

`_bound_names` 值得一提：拆成 if/elif 后仍是 CCN 11（每个 `isinstance` 都算一个分支），
所以改用**派发表** `_BOUND_RULES`——每加一种 AST 节点只需加一行，复杂度不再随节点种类增长。

### 行为等价性：13 次改动，13 次输出完全一致

这个扫描器是 Gate 的一部分，判错的后果是"把有读者的资产报成零读者"（进而误删）。
所以每做一步重构都完整跑一次并与基线比对，**JSON 与文本两种输出都逐字节相同**：

```
--json :  42240 字节  3858274df248afc2   （13 次改动，全部相同）
文本    :   8350 字节  ee220958ef68fb9c   （重构前后相同）
```

### 这次踩到的坑（已修正，记录以免重犯）

1. **Gate 3 按整文件判定 ⇒ 部分清理无法提交。** 我先清了 5 个函数就想提交，被
   `❌ BLOCKED - 8 functions with CCN > 5 found` 拦下。这是门禁的**正确**行为，也说明
   本计划的"清理单位是文件"不只是建议——中途产物根本进不了版本库。
2. **`_node_bound` 派发表初版引用了不存在的 `_targets_target`**，且
   `Final[tuple[tuple[type, Any], ...]]` 让 mypy 报 `Incompatible types in assignment`。
   改成具名别名 `_BoundRule = tuple[tuple[type[ast.AST], ...], Callable[[Any], set[str]]]` 后通过。
3. **按行号批量删除时删多了。** `_resolve_import` 一度有两份定义（mypy `no-redef`），
   用脚本删第一份时把紧随其后的 `_ImportEvidence` / `_symbol_paths` / `_from_import_evidence`
   一并删了，导致 `F821`。教训：按行号区间删除前必须确认区间边界属于要删的那一块。
4. **替换循环体后残留了旧语句**（`scan_dead_modules` 末尾多出两行），被 ruff/mypy 抓出。

### 基线推进

| 指标 | 本轮开始 | 本轮结束 |
|---|---|---|
| 超标函数 | 309 | **296** |
| 涉及文件 | 101 | **100** |
| 累计超标量 Σ(CCN−5) | 1888 | **1824** |

## [0.10.5] - 2026-10-22

### fix(scripts): 债务看板把 gitignored 草稿区算进了技术债

`scan()` 之前让 lizard 自己走目录，于是 `scripts/temp/` 被计入债务。而
`scripts/temp/` 是 **gitignored 草稿区**（`.gitignore:107`，实测 34 个文件、
`git ls-files` **0 个被跟踪**）。

这比"数字不准"更严重：技术债总量里混进了**从不提交、不会进 CI、也永远不会被
Gate 3 拦下**的文件，优先级排序跟着错。Gate 3 只看改动文件，改动文件必然是跟踪
文件 ⇒ **债务的正确全集 = git 跟踪的 .py**，不是"目录下所有 .py"。

改为先用 `git ls-files -z` 取清单再喂给 lizard；非 git 仓库时退回原行为（不静默返回空，
否则会把债务谎报成 0）。加 2 条测试锁住，其中一条断言 `scripts/temp/` 不出现在结果里。

实测这一改让虚高的数字回落：**6 个函数 / 6 个文件**。

### refactor(scripts): `parse_standards.py` 降 0（3 个超标函数，最高 CCN 43）

这是目前 `scripts/` 里单函数复杂度最高的文件，也是规范库的唯一解析器。

| 函数 | 清理前 | 处理 |
|---|---|---|
| `parse_security_standards` | **CCN 43** | 拆成 11 个单一职责函数：`_sec_start_index` / `_sec_section` / `_sec_candidate` / `_sec_step` / `_sec_reject` / `_sec_is_faq` / `_sec_title` / `_sec_can_join` / `_sec_description` / `_sec_window` / `_sec_collect` / `_sec_take` / `_sec_pick` / `_sec_rule` |
| `parse_java_standards` | CCN 19 | 拆成 `_java_step` / `_java_rule` / `_java_content` / `_java_stops_content` / `_java_subsection` / `_first_time` |
| `_join_multiline_title` | CCN 10 | 拆成 `_needs_join` / `_join_one` + 常量 `_TITLE_CONT_ENDINGS` |

#### 行为等价性：用真实规范库 8361 行证明，不是只看单元测试

单元测试的样本是 6 条 java + 4 条 security，**样本太小，不足以证明解析器等价**。
所以另做端到端对比：用 `git stash` 取重构前的版本，两边各解析一次
`docs/规范库内容.txt`（8361 行）的**完整输出**并落盘比较：

| 对比项 | 重构前 | 重构后 |
|---|---|---|
| java 规则数 | 132 | 132 |
| security 规则数 | 40 | 40 |
| 输出字节数 | 94294 | 94294 |
| **SHA256** | `e1c58f9d...` | `e1c58f9d...` |

**逐字节相同。**

#### 拆分中确认的两处"看着像分歧、实则等价"

1. **`subcategory` 的兜底分支根本不可达。** 旧码在 `major_num not in SECURITY_SECTION_MAP`
   时用 `current_section_name` 兜底，但实测映射表键集 **恰好等于** 允许范围
   `{5..11}`，差集为空 ⇒ 该 else 分支不可达。所以删掉 `current_section_name` 这项状态是安全的。
2. **range 边界改写等价。** `i+1+consumed .. i+15+consumed` 与
   `start .. start+14`（`start=i+1+consumed`）逐个下标验证相同。

#### 一个必须说明的既存事实（不是本次引入的）

`java_coding_standards.json` 入库 **143** 条，而当前解析器重跑只得 **132** 条。
这个差异在 `git stash` 前（即未重构的 HEAD 版本）**一模一样**，是 CLAUDE.md 已记录的
#63 结论——入库那份出自更早的"直接吃 PDF 文本层"的管道。
本次重构**没有**改变任何一条解析结果，也没有试图掩盖这个差异。

### 基线推进

| 指标 | 本轮开始 | 本轮结束 |
|---|---|---|
| 超标函数 | 319 | **309** |
| 涉及文件 | 109 | **101** |
| 累计超标量 Σ(CCN−5) | 2021 | **1888** |

## [0.10.4] - 2026-10-22

### fix(scripts): 债务看板漏认「脚本 subprocess 式」测试引用

`ccn_debt_report.py` 判断"文件有无测试保护"时只认 `import`，漏掉了本仓相当一批
**跑脚本 subprocess** 的测试（`tests/knowledge/test_standards_provenance.py` 直接
`python scripts/gen_standards_provenance.py --check`）。

后果不是显示不准，而是**优先级判据失效**：本该优先清理的文件被排到最后。
实测漏认 `parse_standards`、`gen_standards_provenance` 等 4 个文件，有测试保护的文件数
66 → **74**。

补 `PATH_REF_RE` 识别 `scripts/xxx.py` 与 `scripts\temp\xxx.py` 两种路径形态，
并加 5 条测试锁住（含"文档里提到 `scripts/foo` 但没有 `.py` 不算引用"这条负向断言）。

### refactor(scripts): `build_delivery_tree.py` 降 0（6 个超标函数，超额量 44）

这是 `scripts/` 里「有测试保护 + 超额量最大」的文件，也是 P1 的第一个大目标。

| 函数 | 清理前 | 处理 |
|---|---|---|
| `is_excluded` | CCN 14 | 抽 `_matches_pattern` / `_is_suffix_pattern` / `_is_prefix_pattern` / `_in_excluded_dir` |
| `build` | CCN 20 | 拆成 `_one_file` / `_override_entry` / `_trim_spec_library` / `_rewrite_entry` / `_record_rename` / `_apply_override` / `_backfill_overrides` |
| `main` | CCN 20 | 拆成 `_parse_args` / `_produce` / `_summarise` / `_paths_by_action` / `_print_summary` / `_write_report` |
| `regen_secrets_baseline` | CCN 6 | 三个 fail-closed 各拆一支：`_baseline_precheck` / `_rescan_baseline` / `_check_version` |
| `_scan_residual` | CCN 7 | 抽 `_one_residual` / `_allowlist_for` |
| `verify` | CCN 7 | 抽 `_classify`（用 `in_built != in_oracle` 表达互斥，而不是两条独立判断） |

**行为等价性是实测证明的，不是"测试绿了"推断的。** 用 `git stash` 拿出重构前的版本，
两者各跑一次完整构建，逐项对比：

| 对比项 | 结果 |
|---|---|
| 退出码 | 都是 2 |
| 错误条数与错误集 | 都是 42 条，逐条相同 |
| 文件数 | 都是 669 |
| **tree hash** | **完全相同** |

（那 42 条错误是仓库既有状态——`CHANGELOG.md` 等处出现未登记进 `TICKET_MAP` 的真实单号
如 `11834534`，与本次重构无关，且重构前后一模一样。）

`is_excluded` 的四种通配形态（`*suffix` / `prefix*` / `prefix*suffix` / 精确串）
另有单独的单测式验证，确认判定顺序与旧 if/elif 链一致。

### 基线推进

| 指标 | 本轮开始 | 本轮结束 |
|---|---|---|
| 超标函数 | 331 | **319** |
| 涉及文件 | 112 | **109** |
| 累计超标量 Σ(CCN−5) | 2082 | **2021** |
| 有测试保护的文件 | 66 → 74（判据修正后） | **74** |

## [0.10.3] - 2026-10-22

### docs(quality-gates): 制定长期技术债清理计划

新增 `docs/TECH_DEBT_PLAN.md`。目标：让 `xp-gate` 全部门禁对**任意改动**都能一次通过，
不再出现"改到某个文件就被 Gate 3 拦下"。

计划的关键判断（都是实测得出的，不是估计）：

- **清理单位是「文件」而非「函数」**：Gate 3 用 `lizard -C 5` 按整文件判定，
  一个文件只要有 1 个函数 CCN 6，改它就会被拦。112 个文件不可能在小批提交里做完。
- **优先级三条**：有测试保护优先 > 超标幅度小优先 > 文件内函数数少优先。
- **反向约束**（明确写进计划，防止为了数字好看而破坏可读性）：
  不把 40 行清晰函数拆成 `_step_1.._step_8` 骗门禁；重构期间不放宽任何判据；
  不能证明行为的代码先补测试，不赌。

### feat(scripts): 新增圈复杂度债务看板 `ccn_debt_report.py`

```bash
python scripts/ccn_debt_report.py                 # 总览 + 按风险排序的清理队列
python scripts/ccn_debt_report.py --target src    # 只看某个目录
python scripts/ccn_debt_report.py --file <path>   # 单文件明细（规划拆分用）
python scripts/ccn_debt_report.py --json          # 机器可读
```

**为什么需要它**：所有"进度"数字都必须出自同一口径。第一版我用正则逐行匹配 lizard 输出，
把各文件明细里的**全部函数**都误当成超标行，得出 1606 个超标函数的错误数字（真实 331）。
所以这个脚本严格按 lizard 的 **Warnings 区块**解析，并配了 `tests/scripts/test_ccn_debt_report.py`
（10 条）把口径锁住：明细区同形行不得计数、阈值为 Gate 3 的 5、风险排序方向、`--json` 自洽。

其中一条测试是**自指**的：`test_self_has_no_oversized_functions` 断言工具自己过 Gate 3。
它第一版就抓到了我自己新写的 4 个超标函数（`scan` 7 / `_test_face` 7 /
`_print_overview` 6 / `main` 6），已全部拆到 0 —— 否则我就是在用一个新增债务去清债务。

### refactor(scripts): `check_alignment_evidence.py` 降 0（P1-a 第 1 个）

| 函数 | 清理前 | 处理 |
|---|---|---|
| `_is_ancestor` | CCN 6 | 抽出 `_run_merge_base`（子进程与三态映射分离）+ `_ANCESTRY_CODES` 表 |
| `check_evidence` | CCN 15 | 按五个独立判据拆为 `_load_report` / `_head_problem` / `_spec_problem` / `_status_problem` / `_collect` |

三态语义（True / False / None）原样保留：`None` 仍是"git 本身出了故障"，
调用方按"未知当红"处置 —— 这条是 #45 AC2 的口径，拆分时没有放宽。

行为验证（不止测试绿）：
- `tests/` 相关 14 passed；
- CLI 直接跑：真实证据 → `✅ 对齐证据新鲜且 alignment_status=PASS`、exit 0；
  指定不存在的 report → `❌ 对齐证据不存在：…` 并指出重跑命令、exit 1。

### 基线推进

| 指标 | 本轮开始 | 本轮结束 |
|---|---|---|
| 超标函数 | 331 | **325** |
| 涉及文件 | 112 | **110** |
| 累计超标量 Σ(CCN−5) | 2082 | **2065** |

### 计划修正：`scripts/` 的债务形态与预估不同

原计划估"有测试 + ≤3 个超标函数 ≈ 20 个文件"，**实际只有 4 个**。原因是
`scripts/` 超标的多是 `main()` 单点大函数（CLI 入口把参数解析、编排、报告打印全塞一起），
不是"很多小函数各超一点"。所以 `scripts/` 侧改为按**超额总量 Σ(CCN−5)** 排优先级，
而不是按函数个数。已写入计划文档。

## [0.10.2] - 2026-10-22

### fix(xp-gate): `check-alignment` 的补丁纳入可重放脚本（第 8 处修复）

上一轮我手工改过 npm 包内的 `lib/check-alignment-runner.cjs` 让它打印 `report.errors`，
但那处改动**不在版本控制里、也不在补丁脚本里** ⇒ 又一次被 `xp-gate` 安装覆盖回原版时，
`tests/test_gate_alignment_cli.py` 立刻判红（`Status: BLOCKED / Misaligned: 0`，无任何理由）。
本轮把它补成 `PATCHES` 表的第 8 项 `alignment-reasons`：

- `_TARGET_RELPATHS` 声明"这个目标不在 `hooks/` 而在包内 `lib/`"；
- `_npm_package_root()` 自动探测全局安装位置（`%APPDATA%/npm/node_modules`、
  `~/.npm-global/lib/node_modules`、`/usr/local/lib` 等），可用 `--package-dir` 覆盖；
- `_all_targets()` 从 `PATCHES` 去重推导目标列表，`--hook` 的可选值随之自动扩展；
- 新增 `_alignment_problems()` 自校验。

现在 `--check` 一次覆盖**三个**目标文件共 8 处修复，`--apply` 从 pristine 重放
（pre-commit 199783 B / pre-push 60259 B / cjs 2513→3441 B）。

### refactor(quality-gates): 清理 scripts/ 圈复杂度债务（第一批 4 个文件 15 个函数）

Gate 3 用 lizard 按**整文件**判 CCN ≤ 5，所以任何被改动触碰的脚本都会被全量扫描。
全仓存量债务实测 **342 个超标函数 / 115 个文件**，远超单轮可清理范围；本轮按
"先清 `scripts/`、`src/` 分批后续"推进，这一批清了 4 个有测试保护的脚本：

| 文件 | 清理前 | 清理后 |
|---|---|---|
| `scripts/verify_smoke_offline.py` | 1（`main` CCN 6） | **0** |
| `scripts/gen_secrets_baseline.py` | 4（`main` 10 / `_check` 10 / `_is_bare_hex_fingerprint` 6 / `_drop_bare_hex_fingerprints` 6） | **0** |
| `scripts/sanitize_output.py` | 4（`main` 16 / `_domain_alternation` 8 / `sanitize_tree` 7 / `_alternation_re` 6） | **0** |
| `scripts/check_delphi_local_models.py` | 6（`check_config` 15 / `_shape_problem` 11 / `_cost_hint` 8 / `main` 8 / `_seats_from_profile` 6 / `_pair_seats` 6） | **0** |

`scripts/` 整体：138 → **123** 个超标函数。

**拆分原则：只搬代码，不改判据。** 每个提取出的函数对应一个可命名的职责：

- `verify_smoke_offline`：`_parse_args` / `_prepare_generated` / `_prepare_workdir` /
  `_run_alignment` / `_assert_smoke_output`。退出码与内容断言**两条都要过**的原判据
  一字未动（`ci.yml:137-138` 那条"只查退出码会在识别出 0 对时全绿"的教训）。
- `gen_secrets_baseline`：`_line_at` / `_kept_findings` / `_version_problem` /
  `_report_new_findings` / `_self_check` / `_write_baseline`。有一处**行为修正**：
  原 `main` 自检失败时用 `sys.exit(...)`（抛 `SystemExit`），改为 `return 1` 并打 stderr
  —— 退出码仍是 1，但不再让调用方难以捕获。
- `sanitize_output`：`_skip_reason` / `_sanitize_one` / `_split_env` / `_print_totals` /
  `_forms_of_domain` / `_domain_parts` / `_compile_longest_first`。两个正则构造器原先各自
  实现"长词优先排序 + 空表返回 None"，现共用一个编译函数（`_domain_alternation` 原本就是
  `re.IGNORECASE`，保持不变）。
- `check_delphi_local_models`：`_load_config` / `_pick_seats` / `_seat_lines` /
  `_offender_lines` / `_experts_container` / `_experts_shape_problem` /
  `_missing_seats_problem` / `_render_seats` / `_seats_or_problem` /
  `_warn_legacy_local_config` / `_check_paths`。

**验证（不止是"测试还绿"）：**

- lizard `-C 5`：4 个文件均 `No thresholds exceeded`；`scripts/` 138 → 123。
- `ruff check` + `ruff format` 通过；`mypy scripts/gen_secrets_baseline.py` no issues。
- 行为回归：
  - `gen_secrets_baseline.py --check` → 90 处 finding 全部在基线内，exit 0（CI 走这条）。
  - `Sanitizer` 实测 4 例：中文粘连客户名（`对接FooBar系统` → `对接Customer系统`）、
    关键词、两种内网域名脱敏，输出与重构前一致。
  - `check_delphi_local_models.py` 默认配置 → PASSED exit 0；`experts` 为数组 → 精确报
    "数组会让下标变成 role" 并 BLOCKED；`claude-opus-4` 云端模型 → 报缺席位 + 非本地并 BLOCKED。
- pytest：`sanitize` 29 passed、`delphi` 26 passed、`test_verify_ci_locally.py` 20 passed。

### chore(xp-gate): 上报 6 个门禁缺陷 issue（#569–#575）

全部用 registry 原版 0.30.5 tarball **复核确认仍存在**后上报，不是凭记忆：

- #569 pre-push 报告三个汇总数字全是写死的（`gates_total` 字面量 8，而列表里 12 道门）
- #570 Gate 5 覆盖率门禁 fail-open（判不出覆盖率只警告不阻断、0% 被当"未知"放行）
- #571 Gate 5 状态渲染默认值仍是 `:-PASS`（3 处）
- #572 pre-push 跳过清单按逗号切分（会凭空造出不存在的"门禁"）
- #573 check-alignment 判红不给理由（`report.errors` 从未打印）
- #574 `gatesDegraded` 永远只是 WARN 的副本，评分循环不认 DEGRADED
- #575 SKIP 不参与 verdict 判定（只跑 3 道门仍报 `verdict: PASS`）

### 已知剩余债务（下一批）

`scripts/` 还有 123 个超标函数，热门点：`scan_zero_reader_assets.py` 13、
`export_review_archive.py` 7（`export_excel` CCN 42、`render_report` CCN 40）、
`build_delivery_tree.py` 6、`generate_client_report.py` 6（`render_md` CCN 51）。
`src/` 另有约 200 个（`ui/streamlit_app.py` 最高 CCN 69、`api/client.py` CCN 27、
`embedding/generator.py` CCN 28、`analysis/improvement_recommender.py` CCN 27），
按约定分批后续处理。

## [0.10.1] - 2026-10-21

### fix(quality-gates): 全量复检 xp-gate 0.30.5，修 4 处新缺陷 + 2 处被静默回滚的修复

按「用最新 xp-gate 全量检查、发现问题就修」重跑一遍。0.30.5 已修掉我此前上报的
全部 5 条（#553 jq fail-open、#554 Gate 5 SKIP/PASS、#555 阈值字面量、
#556 `--cov-fail-under=0`、#557 无条件横幅），但复检又抓到 4 处新问题，以及
**2 处我修过、被 xp-gate 重装钩子时静默回滚的修复**。

**核心教训：`~/.config/xp-gate/hooks/` 下的手工修复不持久。** 实测两次被抹掉
（`pre-commit` 一度与 npm 包内文件**逐字节相同**）。因此本轮把修复改成**仓库内可重放
脚本** `scripts/patch_xp_gate_hooks.py`，并提供 `--check` / `--apply`（幂等）：
任何 xp-gate 升级或重装之后跑一次即可复原；`tests/test_xp_gate_hook_contracts.py`
里有一条锁专门断言它「全部就位」，另有一条断言 `--apply` 是幂等的。

新发现并修复的 4 处 0.30.5 缺陷：

1. **`check-alignment` 判红却不给理由（#57 回魂）**。只打印
   `Status: BLOCKED / Score: 0 / Misaligned: 0`——「被阻断，错位 0 条」自相矛盾，
   真正原因在 `report.errors` 里从未输出。已在 `check-alignment-runner.cjs` 补打
   `Reasons:`；若非 PASS 却没有记录任何原因，显式说明「这是 bug」而不是留白。
2. **跳过清单按逗号切分**。`#557` 的修复用 `sed 's/|/ , /g'` + `tr ',' '\n'`，
   但 `,` 只是显示转换，描述里本来就有逗号。实测
   `"…absent, parity NOT verified|…"` 被切成三条，其中一条是并不存在的「门禁」。
   改为按真实分隔符 `|` 切。横幅的全部作用就是让人看清哪些检查没跑，切错等于废掉它。
3. **Gate 5 渲染默认值仍是 `:-PASS`**（3 处）。任何未赋值状态会被渲染成「通过」；
   默认方向改为 `:-SKIP`，「没有判据」不能读作「通过」。
4. **`gatesDegraded` 把 WARN 也算进去**，而全仓没有任何门会产出 `DEGRADED`——
   该字段只是 WARN 的副本。已把 `DEGRADED` 拆成独立分支。

被静默回滚、本轮恢复的 2 处：

- **#45 AC2 覆盖率 fail-closed**：读不到覆盖率（或 `parse_error`、实测 0%）时
  `exit 0`。覆盖率门禁唯一的职责就是回答覆盖率问题，答不出来是一次**失败的**回答。
- **PARTIAL verdict**：12 道门只跑 3 道仍报 `PASS`，因为 SKIP 被排除在分母外，
  「没跑」与「跑过」得分相同。

同时修掉 **`scripts/sync_xp_gate.py` 的判据方向错误**。它此前假设「仓库版是唯一口径，
全局层必须逐字节一致」；但上游已接管 `gate-8.sh` / `python.sh`，全局副本比仓库副本新
（含 #499 / #513）。逐字节比对在每次正常升级后必然报假红，而假红的常规处置是
`--sync` —— 会用旧版覆盖新版，把上游修复**逆回滚**。改为对上游拥有的层断言
「上游修复标记是否还在」（`_UPSTREAM_OWNED`），并且 `--sync` 永不覆盖该层。
刻意**没有**选择「豁免比对」：那会让判据看不见陈旧副本、换布局的野外副本、
部分同步三类真实故障（`tests/scripts/test_sync_xp_gate.py` 有 5 条锁守着，第一版
「豁免」写法正是被它们判红后改回来的）。

**删除了 `tests/test_prepush_hook_contract.py` 与
`tests/test_gate5_coverage_threshold_contract.py`**：它们锁的是我给 xp-gate 0.29.0
打的补丁的**确切文本**。0.30.5 用不同实现修了同一批缺陷，于是断言全红而行为已正确。
**因更好的实现而失败的测试是负债**——常规反应是把断言放松。改为
`tests/test_xp_gate_hook_contracts.py`，只断言**结果**：分支判据用 bash 把钩子里的真实
片段抽出来跑（缺陷形态正是「某个值走错分支」，grep 看不见），结构性不变量与措辞无关。

### fix(quality-gates): Gate 5 部分运行不许报 PASS

`3d0caa1` 那次提交自己的门禁输出就是证据：

```
⚠️  Partial coverage 23% (subset test run, not full suite).
  Gate 5: Tests + Coverage                      PASS (coverage: 23%)
```

门禁刚说完「23%，只是子集运行」，紧接的汇总行却写 `PASS`——而门槛是 82%。
汇总行正是人真正会读的那一行，`PASS` 摆在那里就是一句覆盖率主张。

两处成因：①覆盖率解析分支用**字面量 80** 比较（第三份阈值拷贝；顶部已解析的
`PY_COV_FAIL_UNDER` 在此处根本没被使用）；②子集运行只 `WARN`，随后状态默认
`PASS`。改为 `DEGRADED`（本钩子既有状态值，不给下游引入新词汇），汇总行不再
能被扫读成「覆盖率已验证」；该分支的 80 全部换为 `${PY_COV_FAIL_UNDER:-80}`。
注意 partial 提示文案在 TypeScript / Flutter / 通用三处各有一份，只改通用那份。

**同类但更早的教训（本次一并补记）**：第一轮我修过的子集覆盖率两处
（显式 `--cov-fail-under=0`、`COV_EXIT` 在 partial 时不升级为 BLOCK）在本次
「恢复备份」操作中被回滚了 —— 备份早于修改。症状与原始缺陷一模一样（8 tests
passed、23%、然后 `❌ BLOCKED - Coverage check FAILED`），已重新修好并双向实测：
省略该旗标在 23% 时 exit 1，传 `=0` 则 exit 0。**教训：拿备份回滚前先确认备份
是否包含之后的修复。**

新测试含**执行型**断言（把真实 guard 片段抽出来在 bash 里跑三种输入，
分别得到 DEGRADED / PASS / SKIP），而不只是 grep —— grep 抓不到「状态逻辑走错
分支」这一类缺陷，而这正是本案的形态。

### fix(quality-gates): DEGRADED 不该被判成 FAIL

上一条改完立刻撞出新问题：Gate 5 如实报 `DEGRADED` 之后，评分循环把它落进
`*)` 分支（＝硬失败），于是同一个提交的汇总是

```
Overall Score: 8.9/10 | 8/12 gates passed (effective: 8/9, skipped: 3, verdict: FAIL)
```

而这个提交没有任何失败测试、没有任何门禁报错，唯一「异常」就是覆盖率来自子集运行
——而那正是 #494 智能选择的**正常预期结果**。拿 FAIL 去否掉它，只会把人训练成
找 `--no-verify`。

第一版修法只把 DEGRADED 从 `*)` 里挪出来、只累加 `NONPASS_COUNT`，**实测仍是
FAIL**：判据是 `(NONPASS_COUNT - WARN_COUNT) > 0` 即 FAIL，所以必须同时累加
`WARN_COUNT`。改为 DEGRADED 与 WARN 同类：`verdict: WARN`（不阻断，但也绝不
能是 PASS），并保留 `DEGRADED_COUNT`/`DEGRADED_JSON` 供报告枚举。
新增 2 条锁，其中一条把评分分支真跑一遍断言结果为 `WARN`。

### refactor(quality-gates): 降低圈复杂度以通过 Gate 3（CCN ≤ 5）

第一次提交被 Gate 3 拦下：`❌ BLOCKED - 14 functions with CCN > 5 found.` 这是**门禁
正常工作**，不是误报 —— `githooks/gate-3.sh` 用 lizard 扫"本次变更的整个文件"，而本轮
把两个测试文件之外的全部改动都落在 `scripts/` 下，于是这些文件里**原有的**高复杂度
函数也一并进入扫描面。

必须如实记一笔：`scripts/sync_xp_gate.py` 里多数超标的函数（`_mypy_scope_problems`
CCN 13、`hook_body_problems` 11、`find_drift` 20、`do_sync` 15、`main` 12）**不是我这次
写的**，是历史代码；本轮之所以被扫到，只因为我改了同一个文件。它们的复杂度来自
"每多识别一种病灶形态就多一个分支"，而每种形态都对应一条真实的假绿/假红路径，所以
不能靠删判据来降复杂度。

做法统一为**按职责拆函数**，不合并判据、不改任何一条判据的语义：
- `find_drift` 拆成 `_copy_label` / `_upstream_copy_problem` / `_local_copy_problem` /
  `_existing_copy_problems` / `_missing_copy_is_reportable` / `_missing_copy_problems`；
- `do_sync` 拆成 `_sync_targets` / `_skip_upstream_owned` / `_overwrite_with_backup`；
- `main` 拆成 `_run_check` / `_run_sync` / `_print_check_failure` / `_print_sync_actions`；
- `_mypy_scope_problems` 拆出 `_collect_dynamic_mypy_vars` / `_is_per_file_mypy_arg` /
  `_mypy_call_problems`，并把两段长提示提成模块常量（判据文字原样保留）；
- `hook_body_problems` 拆出 `_coverage_branch_problems` / `_known_bad_problems` /
  `_failclosed_problems`；`_sourced_lib_lines` 拆出 `_resolve_lib_path` / `_readable_lib` /
  `_sourced_libs_in` / `_non_comment_lines`；
- `global_copies` 拆出 `_copies_of_name`，`effective_hooks_dir` 拆出
  `_query_git_hooks_path` / `_hooks_dir_problems`。

验证方式：重构前后 `--check` 均为 exit 0、`tests/scripts/test_sync_xp_gate.py` 19 条全绿、
`tests/test_xp_gate_hook_contracts.py` 14 条全绿，然后跑全量确认无回归。
`scripts/patch_xp_gate_hooks.py` 与两个测试文件从 14 处告警降到 0 处。
`scripts/sync_xp_gate.py` 降到 0 处（`lizard -C 5` 汇总 `Warning cnt 0`）。

**顺带发现（未在本轮处理）**：`scripts/verify_ci_locally.py`、
`scripts/verify_delivery.py`、`scripts/verify_smoke_offline.py` 里另有 4 个函数 CCN > 5，
属同族技术债。它们没被本轮改动触及，因此不在 Gate 3 扫描面内；已记入待办。

### fix(quality-gates): pre-push 报告的汇总数字全是写死的

全量测试里两条锁同时红，抓的是同一处：0.30.5 的 pre-push 报告生成片段里

```python
'score': '10.0/10' if '$verdict' == 'PASS' else '0.0/10',
'gates_passed': passed,          # passed = 1 if verdict == 'PASS' else 0
'gates_total': 8,                # 而下面 literally 列了 12 道门
```

三个数字都与它们所概括的门禁无关。后果：改动一个 `.md` 的推送（12 道门只跑 3 道、
全绿）会印 `10.0/10, 1/8`；6 道跑全绿与 12 道跑全绿印同一行；而 `0.0/10` 会被读成
「门禁全挂了」，事实是「一道都没测」。这是 #557 那个形态换个字段又出现一次。

改为把 gates 列表提成 `_gates`，三个汇总数一律从它派生：
`gates_total = len(_gates)`、`gates_passed = 统计 status == 'PASS'`、新增
`gates_skipped`；`score` 由 `_score()` 按"实际跑过的门"计算，**一道都没跑时返回
`None` 而不是 `0.0`**（未测定 ≠ 全挂）。SKIP 不进分母。

验证方式是把钩子里那段 Python 原样抽出来，用真实输入跑四种局面：全绿 → `10.0/10`、
`12/12`；只跑 3 道全绿 → `10.0/10`、`gates_passed 3`、`gates_skipped 9`；全跳过 →
`score is None`；跑过 4 道 2 挂 → `5.0/10`。11 项断言全过。

**踩到的两个坑（都是我造成的，测试当场抓到）**：
1. 该片段嵌在**未加引号的 heredoc**（`python3 - <<PY`）里，我在注释里写了反引号，
   bash 会把它当命令替换真去执行 —— 被
   `test_unquoted_heredoc_body_has_no_command_substitution` 判红。这条测试是本轮
   早先为自己加的，立刻报了新账。
2. 修完坑 1，我在警告文字里又写了 `$(...)`，同一个陷阱再来一次。

**同时记一处环境事故**：跑全量测试期间 `~/.config/xp-gate/hooks/pre-commit` 被静默
回滚成 npm 包内的原版（sha256 与包内逐字节相同，本地 5 处修复全丢），`pre-push` 也被
重新拉起。这正是 `scripts/patch_xp_gate_hooks.py` 存在的理由：重放一次即恢复（实测
从包内原版 196176/57987 字节 → 打补丁后 198250/59858 字节，6 处修复全部从零应用成功）。
另有 2 条测试失败属**我自己的版本漂移**：升了 `pyproject.toml` 但 editable 安装的
元数据仍是 0.10.0，`src.__version__` 读的是安装元数据 ⇒ `pip install -e .` 后一致。
`tests/test_version_consistency.py` 的报错信息里就写着"若因 editable 安装过期，请重装
而非放宽本条"，是我该先想到的。

### fix(quality-gates): pre-push 三处静默 + 一处横幅漏报

**先说过程教训**：本轮我三次以为「改好了」，实际都没有落盘。
- `Copy-Item` 恢复备份后，`pre-commit` 里的子集覆盖率修复消失（备份早于修改）；
- `pre-push` 的补丁脚本**打印了 6 处替换成功**，但 `LastWriteTime` 仍是 14:38，
  下一次 push 打出来的还是旧文案（"No UI changes detected" / "ALL CHECKS PASSED"）。
⇒ **改完 `~/.config` 下的文件必须回读断言，脚本自称成功不算证据。**

三处静默（均已实测复现、修复、双向验证）：

1. **Gate UI 从未生效**。判据写成
   `jq -r '.isUiSprint' 2>/dev/null || echo "false"`，而 `jq -r` 对空输入
   **打印空串且退出 0**，`|| echo` 永不触发；加上检测器
   `src/npm-package/lib/ui-detector.ts` 本仓不存在、stderr 被 `2>/dev/null`
   丢掉 ⇒ 这个门对**每一次 push** 都报 "No UI changes detected"，包括改了
   `src/ui/` 的 push。改为 verdict 不可判定时退化为路径判据，出现 UI 形态
   路径即 fail-closed 阻断。双向实测：docs-only 放行、`src/ui/streamlit_app.py` 阻断。
2. **Gate M (Python) 在超时/异常退出时不记录状态**，末尾汇总无法区分
   "mutation score 正常" 与 "根本没测"。
3. **末尾横幅无条件打 "ALL CHECKS PASSED"**，而 Gate MP（镜像一致性）与
   Gate M (Python) 都没跑。改为逐条列出未跑项及原因，并明说该次 push 上
   mutation score 与镜像一致性是 UNKNOWN。

修完第 3 条又撞出一个：汇总首版打印 `- M-python:  — unknown`（状态为空）——
「无 Python 源文件变更」这条最外层的分支恰好是唯一没赋状态的分支。补齐默认值
与 PASS 分支的清零后，现在是 `- M-python: SKIP — no changed Python source in this push`。

新增 `tests/test_prepush_hook_contract.py` 7 条锁；把三处缺陷重新注入后其中 3 条
立刻转红（已验证）。

## [0.10.0] - 2026-10-20

### fix(quality-gates): 第二轮全量体检 —— Gate 5 假绿、阈值双源、pre-push 三处静默

上一轮修的是"门禁不写理由"，这一轮把范围扩到 **pre-push 链 + CI 六个 job 等价命令 +
hook 源码逐分支审计**，又找出 5 处同族缺陷。判据都是当场实测，不是读代码推测。

#### 1. Gate 5 把 SKIP 覆盖成 PASS（本轮最高危）

```bash
1991  if [ "$PROJECT_LANG" = "documentation-only" ] || ...; then
1993    GATE_5_STATUS="SKIP"
3065  GATE_5_STATUS="PASS"        # ← 在 if/else 之外，无条件
```

docs-only 提交打印 "SKIPPED - Tests & coverage"，随后审计轨迹与质量报告都记 PASS。
实测产物：`{"status": "PASS", "actual": {"coverage": "N/A"}}`。**"Tests + Coverage:
PASS" 绝不能描述一次没跑测试的提交**——这是全仓覆盖率结论所在的门。与上一轮 Gate 6
同一病灶（状态在 skip 分支之后赋值），但影响面最大。修法：改为"未赋值才默认 PASS"，
三处渲染默认值同步由 PASS 改 SKIP。实测同一提交：`4/12 passed` → `3/12 passed`。

#### 2. Gate 5 报的阈值是写死的 80，实际执行 82

报告里 `"thresholds": { "lines": 80, "functions": 80, ... }` 是**字面量**，而本仓
`fail_under` 是 82。读者据此以为有 9 个点余量，实际只有 7——而且它和同一次提交上的
`pyproject.toml`、CI 都矛盾。这正是上一轮在 `coverage-total.sh` 修过的"一个阈值两个
真相源"。修法：把解析提到钩子顶部做成**唯一**具名解析器，pytest 的两次调用与报告
读同一个值；in-branch 那份解析器与 `=80` 兜底一并删除（不留影子副本）。
实测 docs-only 提交（Python 分支根本不跑）现在也报 `"lines": 82`。

#### 3. pre-push Gate UI：`jq` 空输入让门禁永久失效

```bash
IS_UI_SPRINT=$(echo "$UI_DETECTION" | jq -r '.isUiSprint' 2>/dev/null || echo "false")
```

`jq -r` 对空输入**打印空串且退出 0**，`|| echo false` 永不触发 ⇒ `IS_UI_SPRINT=""`，
`[ "" == "true" ]` 为假 ⇒ 报 "No UI changes detected"。而它调用的
`src/npm-package/lib/ui-detector.ts` 本仓不存在，`npx` 失败、stderr 被 `2>/dev/null`
丢掉 ⇒ **这个门自建立起对每次 push 都报"无 UI 变更"，包括改了 `src/ui/` 的 push**。
修法：verdict 无法判定时退化为路径判据，出现 UI 形态路径即 fail-closed 阻断，
并给出两条明确出路（补 review 或显式带 reason 绕过）。双向实测：docs-only 放行、
改 `src/ui/streamlit_app.py` 阻断。

#### 4. pre-push 末尾横幅在说"ALL CHECKS PASSED"，实际有两道没跑

Gate MP（镜像一致性）因本仓无 npm 镜像而 SKIP、Gate M (Python) 因 `src/mutation/gate-m.ts`
缺失而 SKIP，两者都不记录状态，末尾照样打 `ALL CHECKS PASSED`。修法：记录每个
skip 的原因，横幅改为逐条列出"哪些检查没跑、为什么"，并明说 mutation score 与镜像
一致性在此次 push 上是 UNKNOWN。此处我自己先写错一版：`for x in $LIST` 按空格切分，
把带空格的理由拆成了一行一个单词（实测 7 行垃圾），改用 `while IFS= read -r` 后修正。

#### 5. 版本号抬升暴露的本地环境漂移（非代码缺陷）

`0.9.2 → 0.10.0` 后 `tests/test_version_consistency.py` 有 2 条红：`src.__version__`
仍是 0.9.2。测试自己写明了处置口径——"若因 editable 安装过期，请重装而非放宽本条"。
按此执行 `pip install -e . --no-deps` 后 6 条全绿。**记录在此是因为它容易被误判成
代码回归**，而正确动作是重装而不是改断言。

### 验证

`2813 passed, 3 skipped` · 覆盖率 91.05%（门限 82）· `ruff check`/`format` 全绿 ·
`mypy src/`(123) 与 `scripts/`(53) 干净 · CI 六 job 等价命令逐条本地通过
（含 `python -m build` 产出 0.10.0 wheel/sdist 且 `twine check` PASSED）·
pre-push 实跑横幅如实列出 2 项未跑检查 · 新增 `tests/test_gate5_coverage_threshold_contract.py`
8 条锁，且**把两处缺陷重新注入后其中 3 条立刻转红**（双向验证过）。

### fix(quality-gates): 全量门禁体检 —— 修掉 6 处"没检查却算通过"

**背景**：xp-gate 升级到 0.29.0 后要求做一次全量质量门禁体检。结论是**六处缺陷同属一个
病灶族**：*某道门其实什么都没查，但报告把它记成"查过且干净"*。这不是"多几条告警"，
而是"报告在撒谎"——`10.0/10 PASS` 与"6/12 门禁被跳过"同时出现在同一份 master.json 里。

#### 1. `githooks/gate-3.sh` / `gate-4.sh` 从不写 `GATE_*_REASON`

钩子的覆盖率矩阵读 `GATE_3_REASON` / `GATE_4_REASON`（`classify_coverage_reason`），
再据此把结论解释成 `no_source_files_changed` / `tool_not_installed` / `unknown`。
全局层那份写，**本仓库这两份从来不写** ⇒ 仓库层被选中执行时矩阵一律落成 `unknown`，
"工具没装所以什么都没查"与"查过且干净"在报告里长得一模一样。
现补齐两条门禁的每个分支（8 处 `GATE_4_REASON` + 5 处 `GATE_3_REASON`），
并由 `tests/test_gate_reason_contract.py` 双向锁住（缺任一取值即红；钩子若不再读也判红，
防止本仓补的东西变成死代码）。

#### 2. 未赋值的门禁状态被默认算作 PASS（假绿主因）

`pre-commit` 里约 10 处 `${GATE_n_STATUS:-PASS}`：**从未赋过状态**的门禁被渲染成 PASS、
并被计进分子与分母。实测一次 docs-only 提交：

```
Gate 2: Duplicate Code    SKIP      <- 门禁自己打印了 SKIPPED
Gate 6: Architecture      PASS      <- 打印了 SKIPPED - not available，却写死 PASS
Overall Score: 10.0/10 | 6/12 gates passed (effective: 6/6, verdict: PASS)
```

两处独立成因：①`GATE_6_STATUS="PASS"` 在两条 skip 分支**之后**无条件赋值；
②渲染/评分默认值是 PASS。默认方向改为 **SKIP**（"没跑"不等于"通过"；PASS 从此只表示
"某道检查真的跑了且没发现问题"）。修后同一提交变成 `Gate 6: SKIP`，汇总如实反映。

#### 3. `#45 AC2` 的 fail-closed 被上游升级静默抹掉

xp-gate 0.29.0 把 Python 覆盖率分支搬进 `hooks/lib/coverage-total.sh`，同时带回了
"解析不到覆盖率只打 ⚠️ 然后 `return 0`"的旧行为 ⇒ **覆盖率未知的提交会通过**。
已在本机 `~/.config/xp-gate/hooks/lib/coverage-total.sh` 恢复为 `BLOCKED - Could not
determine Python coverage percentage` + `return 1`（原件备份 `*.bak-pre-45-restore`），
复验判据：删掉 `.coverage` 后门禁必须非零退出（实测 exit 1）。

同一文件里的阈值同时从硬编码 `80` 改为**读 `pyproject` 的 `fail_under`（现 82）**——
本仓声明 82 而钩子按 80 判，一份 81% 的提交会"本地过、CI 红"。修后实测：
仓库内 `python_coverage_threshold` = 82，无 pyproject 时回落 80。

#### 4. `scripts/sync_xp_gate.py --check` exit 1（其中一条是**假红**）

三处问题：`hooks/gate-8.sh`、`hooks/python.sh` 缺失副本（`--sync` 已补建）；
以及 `--check` 只扫 `hooks/pre-commit` 一个文件——而 xp-gate #523 已把覆盖率分支搬进
它 `source` 的 `hooks/lib/coverage-total.sh`，于是**修好的安装**被判"标记缺失"。
假红的常见处置是去改进程里根本不存在的那段代码，或干脆加 `|| true`。
修法：`--check` 现在把钩子**确实 source 的** `hooks/lib/*.sh` 一并纳入判据
（按 `source`/`source_gate_lib` 语句判定，不是按目录里有啥；`${AUDIT_SCRIPT_DIR}`
前缀归一后再解析）。三条新测试分别锁：标记在 source 的库里 ⇒ 绿；标记在**未** source
的库里 ⇒ 仍红；库在 `hooks/` 之外 ⇒ 不采信。

#### 5. `xp-gate check-alignment` 不打印 `report.errors`（工具缺陷 + 测试双层）

`report.errors` 里明明有 `Failed to parse specification: Specification file not found: …`，
但 `bin/xp-gate.js` 与 `lib/check-alignment-runner.cjs` 两个启动器都只打
`Status/Score/Misaligned` ⇒ 操作者看到三个数字，看不到原因。
同时本仓测试断言的子串是 `"spec not found"`，**在任何措辞下都不可能出现**（引擎实际输出
`Specification file not found`）⇒ 该测试自 #57 落地起就没绿过，两层缺陷叠在一起。
已修工具侧（两个启动器都补打 `errors[]`，`--json` 文档逐字节不变），
并把断言改为正则（`spec\w*…not found` + 必须带出被拒绝的路径），不锁具体英文措辞。

#### 6. 子集测试运行被误拦 + 规范库反例代码块触发密钥门禁

- **子集覆盖率**：`pytest-cov` 会自动读 pyproject 的 `fail_under`，所以"不传
  `--cov-fail-under`"**并不能**关掉阈值——一次 23% 的子集运行照样 exit 1，
  而钩子下一行又打印"Partial coverage … not full suite"并打算放行。
  修法：子集档显式传 `--cov-fail-under=0`（**覆盖**配置值，而不是省略旗标），
  且 `COV_EXIT` 非零在子集档不再升级成 BLOCK。全量档口径不变。
  实测同一次提交：修前 `❌ BLOCKED - Coverage check FAILED` → 修后
  `⚠️ Partial coverage 23%` + `✅ PASSED`，且注入 ruff 缺陷仍能正确 BLOCK。
- **gitleaks 全历史 23 处 → 0 处**：22 处是 `zhipu-api-key` 规则把 HBase
  reference-file 文件名（`<hex32>.<hex>`）当成智谱密钥（规则收窄为"关键字上下文 + 形态"，
  见 `.gitleaks.toml`）；剩下 1 处是外购规范 `23632.md` 里"禁止硬编码密钥"一节的
  `<font color="red">反例</font>` 代码块。后者用**精确到文件 + 只匹配该示例值字符集**
  的 allowlist 放行（`^[A-Za-z0-9+/]{22}==$`）。
  ⚠️ 过程中实测到一个陷阱：只写 `paths = [该文件]` 会把整个文件放行——往同一路径塞一个
  真 GitHub PAT，全历史扫描照样 `no leaks found`（去掉该块后 2 处命中）。
  故 paths 必须与一条只匹配该假值形态的正则同时成立，双向锁在
  `tests/test_gate8_secret_gate.py`。

### 验证

`2805 passed, 3 skipped` · `ruff check` 全绿 · `ruff format --check` 386 文件 · `mypy src/`
（123 文件）与 `mypy scripts/`（53 文件）· `gitleaks detect` 全历史 `no leaks found` ·
`gen_secrets_baseline --check` 90/90 在基线内 · `sync_xp_gate --check` exit 0 ·
真实门禁实跑 9/9 有效门禁 PASS、3 道 SKIP 各有明确理由。

## [0.9.2] - 2026-10-17

### chore(ci): GitHub Actions 因计费不可用 ⇒ 新增本地 CI 等价验证

**背景**：本仓 CI 自 **2026-10-14 03:19** 起全部 job 在 2-3 秒被拒启动，GitHub 原话
`The job was not started because recent account payments have failed or your spending
limit needs to be increased.`。定位过程：最后一次真正跑起来的 run 是 `38416198252`
（10-13 14:46，其中 `lint` job 跑了 4m24s 并判红 —— 正是 `e5d3ebd` 修的 ruff format
问题，CI 日志逐字确认 `--> src/rules/engine.py:436:36`）；从 `38505634615`（10-14 03:19）
起 job 只能在 2 秒内被拒。**用户决定不在 GitHub 付费** ⇒ CI 长期不可用，
"CI 是不是绿的"此后必须**本地自证**。详见 `docs/delphi-model-drift-incident.md` §附录。

**新增 `scripts/verify_ci_locally.py`**：把 `ci.yml` 五个门禁 job 的判据逐条搬到本地：
- `lint`：`ruff check` + `ruff format --check`（`src/ tests/ scripts/`）+ 三条仓库侧测试。
- `type`：`mypy src/` + `mypy scripts/`。
- `test`：`pytest tests/ -m "not e2e" --cov=src`（`--quick` 可跳过）。
- `smoke`：**复刻 ci.yml 的两条 fixture 闭环命令**（不是换一个 pytest 文件跑）。
- `security`：`gen_secrets_baseline.py --check`（`--with-gitleaks` 附带全历史扫描）。
- **不假装等价**：结论显式标注与 CI 的差异 —— 本机只跑一个 Python 版本（CI 跑
  3.10/3.11/3.12 矩阵）、OS 不同、ruff 版本可能不同（CI 由 `ruff>=0.1.0` 解析，
  实测装到 0.17.0）。
- **已自证价值**：首跑即抓出本次新增两个脚本自身的 ruff 未格式化与一个未用 import
  —— 即 CI `lint` job 会判红的东西。

**新增 `scripts/verify_smoke_offline.py`**：跨平台复刻 smoke job（CI 用 bash 的
`/tmp` + `tee` + `set -euo pipefail`，Windows 不能照搬）。**关键保留**了 CI 的
`grep -F "复用 1 对（dry-run）: [(900001, 900002)]"` **内容断言** ——
ci.yml:137-138 明确记着"只查退出码的门禁会在识别出 0 对重复单时全绿"。

**测试**：`tests/scripts/test_verify_ci_locally.py`（9 条）。其中一条是**双向锁**：
`verify_smoke_offline.EXPECTED_LINE` 必须与 `ci.yml` 里 `grep -F` 的字面串一致，
改一边而不同步另一边当场判红。

**四轮 Delphi code-walkthrough 评审迭代**（席位全为本地模型，零配额消耗）：
R1 `REQUEST_CHANGES`（3 critical）→ R2/R3 同类意见 → **R4 3/3 `APPROVED`（共识 100%）**。
评审说对了的 two 条真实缺陷已整改并被测试锁住：

- **R1 CR-01**：初版用**文件名子串**判定"宿主依赖型失败"⇒ 本仓真缺陷也会命中共打印
  "CI 会绿"，**掩盖真实回归**（已用伪造 `FAILED ... repo bug` 实验复现）。
- **R3 CR-01**：R2 版按文件名归类 ⇒ **同一模块内**混有宿主差异与本仓缺陷时两条都被归错
  （实测复现）。最终判据改为**逐用例实测差分**：一条用例算宿主依赖当且仅当它在本机失败
  **且**在"PATH 去掉 xp-gate"（CI 同款）环境下不再失败；探测无效时保守归本仓。

另两条评审意见经核查**不成立**，已给出反驳证据：SIGPIPE（Windows 无此信号，实测
`hasattr=False`）、"差分探测要跑两遍完整套件"（实测只跑失败的那几条，1 条 7.3 秒）。

### fix(delphi): 席位守卫补 runner 可执行形状校验（第三次外部改写事故）

`~/.config/xp-gate/.delphi-config.json` 于 **12:21:23 第三次被外部进程改写**：
`experts` 由**对象**变成**数组**。`delphi-external-review.cjs:157` 用
`Object.entries(profile.experts)` ⇒ 下标成了 role ⇒ 三次 Delphi 调用**全部失败**，
报 `Missing required expert role: architecture.`。

原守卫**只查"席位模型是不是本地"**，而这次改写没把模型换成海外（仍是本地）⇒ 判绿；
加上 `_pair_seats()` 对数组返回 `[]`，最终只报笼统的"未找到任何席位"，**掩盖真因**。

新增 `_shape_problem()`：在查模型**之前**先查形状，精确报出 `Object.entries` 的
真实行为、正确形状与重现的报错原文。顺序有讲究 —— 形状坏了时模型可能仍全是本地。

**危险面修正**：原记录只有"席位被指向海外贵模型（打穿配额）"一种；本次证明
**"形状被改成 runner 执行不了的样子（评审瘫痪）"**同样会发生，两者都不是本 agent 所为，
都落在同一个 xp-gate 侧写进程的活动窗口内。另存
`~/.config/xp-gate/.delphi-config.known-good.json` 作已知良好副本。

### chore(release): 补 v0.9.0 tag（CHANGELOG 声明发布但版本库无 tag）

`CHANGELOG.md` 有 `## [0.9.0] - 2026-10-15` 段、`pyproject` 曾是 `0.9.0`，但
`git tag` 序列从 `v0.8.0` 直接跳到 `v0.9.1` —— **`v0.9.0` 从未打过**。已补到发布提交
`bb49203`（`release(0.9.0): ...`），`git show v0.9.0:pyproject.toml` 确认为 `0.9.0`。
本次同时发布 `v0.9.1`（指向 `ddbb43f`）。

## [0.9.1] - 2026-10-16

### fix(delphi): 席位模型漂移事故排查 + 收敛为全局配置 + 新增本地模型守卫

**事故**：2026-10-03（国庆期间）`windows-residual-cleaner` 的 Delphi 评审，
architecture 席位配成 `b-claude-4.8-opus`、feasibility 配成 `gpt-5.5`，
**26 轮 × 3 席位 = 78 次调用**（逐文件实测：Claude 26 次 / GPT 26 次 / 网关 pro 26 次），
打穿当日 100 元配额，导致全平台无模型可用。该次评审记录显示 **4 轮未共识、最终 0/3
APPROVED**，但 `verdict` 因 Gate 11 硬要求被置为 `APPROVED` —— 花最贵的钱、跑 22 轮、
结论是"没通过"却以"通过"落库。详见 `docs/delphi-model-drift-incident.md`。

**为什么 DSH 侧清理拦不住（本次排查的核心发现）**：两条路径行为不同 ——
① xp-gate skill 的 `delphi-external-review.cjs` 把 `--config` 值原样 `fs.existsSync`
（相对路径按 `process.cwd()` 解析），**但 `--config` 是必需参数**，不主动找；
② DSH 插件 `plugins/dsh/src/index.ts:171`
`const cwd = args.cwd ?? exec.agent?.session?.header?.cwd ?? process.cwd()` →
`delphi-config.ts:198` `resolve(cwd, ".delphi-config.json")` ⇒ **配置随会话 cwd 漂移**。
两条路都**零模型白名单校验**（实测脚本内 `allowed|whitelist` 零命中），而网关
`/v1/models` 暴露 **203 个模型（含 49 个海外贵模型）** ⇒ 配置里写什么就能打到什么。
DSH 的白名单（现状 141 模型、海外族 0，用户已清理）只约束 DSH 自己的调用，**管不到这条直连路径**。
OpenCode / WorkBuddy 无此问题，因其 skill 走**显式 `--config`**，差别在调用形态而非宿主。

**处置**：
- **收敛为单一全局配置**（用户口径"子目录不该有 Delphi config"）：新建
  `~/.config/xp-gate/.delphi-config.json` 为唯一事实源，删除
  `Bug聚类分析/.delphi-config.json` 与 `windows-residual-cleaner/.delphi-config.json`
  （两份均未被 git 跟踪，删除不影响版本库；已备份至 `.delphi-work/subdir-config-backup-20261016/`）。
- **三席位一律本地模型**（实测网关解析互异，满足 Gate MW distinct 不变量）：
  `local-qwen3.8-flash`→`Qwen3_8-flash-next` / `local-deepseek-v4-flash`→`DeepSeek-V4-Flash-0731`
  / `local-qwen3.8-27b`→`Qwen3_8-27B`。已用全局配置跑通真实调用验证。
- **新增 `scripts/check_delphi_local_models.py`**（+ 21 条行为锁测试，接入 CI `lint` job）：
  判据是**白名单 default deny**（席位 model 须匹配 `^local[-/]` 或在显式允许清单内），
  非本地即 **exit 1**。**为什么不用黑名单**：实测网关已有 `gpt-6-astra`、`b-claude-5-fable`
  等**名字不含** `gpt-4`/`gpt-5` 的新贵模型，黑名单会漏。
  兼容 profile 与 flat 两种在野配置形状；JSON 解析失败/无席位一律 fail-closed。
  已用 10-03 事故配置验证：正确判红并点名 `b-claude-4.8-opus` 与 `gpt-5.5`。
- **已向上游提缺陷建议**（`@boyingliu01/xp-gate`，见报告 §5）：全局配置回退、
  发请求前模型守卫（非本地需显式 `--allow-cloud`）、回显实际模型、工具描述显式化
  "配置随 cwd 变"。

**与 Gate MW 的关系**：Gate MW 只校验 `.code-walkthrough-result.json` 的**结构不变量**
（三个 distinct 模型等），**不校验模型是不是本地的**——它不关心花了多少钱。两者互补。

### fix(lint): ruff format 门禁红修复——`ef99e55` 提交时未跑格式化（CI lint job 已红）

- `src/rules/engine.py` 两处 `re.search(...)` 调用与
  `tests/rules/test_issue72_engine_false_positives.py` 三处断言/字符串拼接**本可放进一行**，
  但保留着折行形态 ⇒ `ruff format --check src/ tests/ scripts/`（CI `lint` job 第 30 行）
  以 exit 1 失败。**该红灯自 `ef99e55` 起就在 `origin/master` 上**（脏文件不在本批未推送提交里），
  属"本地只跑 `ruff check`、未跑 `ruff format --check`"造成的漂移。
- 修复为**纯格式化**，零语义变化；判据：`ruff format --check src/ tests/ scripts/`
  → `380 files already formatted`（exit 0），`ruff check` 全通过，`tests/rules/` 57 passed。

### fix(gates): 补齐 `githooks/gate-{3,4,7,9}.sh` 的 `# shellcheck shell=bash` 指令

- 按 `AGENTS.md:187` 留的待办（"同族 `githooks/gate-{3,4,7,9}.sh` 同样缺该指令，
  本次未一并改，下次动它们时补"）补齐。`gate-8.sh` 早已有该指令，此前只有它被核过。
- 实测效果（逐文件 shellcheck 计数）：`gate-3.sh` 70→**1**、`gate-4.sh` 85→**4**、
  `gate-7.sh` 46→**1**、`gate-9.sh` 87→**1**，合计 **288→7**；**SC2148 全部消除**
  （4 份），剩余 7 条均为 info 级（SC2086 ×6 / SC1091 ×1），非 error。
- ⚠️ **本机 Gate 1 会因此判红，属基线口径问题、不是改动引入的告警**：`.xp-gate/lint-baseline.json`
  实测是空对象 `{}`（该目录被 `.gitignore:94` 覆盖，是本机状态、不入库），而 Gate 1 的判据是
  `CURRENT_WARNINGS > BASELINE_WARNINGS`（`pre-commit:1425`）⇒ 变更的 `.sh` 文件上任何非零计数
  都会阻断，**即便改动把计数从 288 降到 7**。处置口径：确认无新增 error 后
  `xp-gate baseline reset` 重建基线（钩子 `:1433` 的提示同此）。

### chore(desensitize): 修复脱敏脚本 CJK 相邻单号与客户中文简称残留

- **A-C2**：单号提取/替换/残差改用 `(?<![0-9])1\d{6,8}(?![0-9])` lookaround（替代 `\b`），
  兼容 CJK 相邻（如 `"同11834534"`），实测补抓此前漏掉的第 182 个真实单号 `11874684`。
- **A-C3**：新增 `新电信`/`新电` → `运营商A` 客户中文简称占位；中文 token 不做英文词边界
  （CJK 属 `\w`），拉丁 token 先于中文 `新电` 替换避免尾随占位卡左词边界漏替。
- 残差检查改为形态式扫描，任一敏感形态命中即硬失败（exit 1）不写出；内置残差 + 独立复扫均 CLEAN。
- **盲评重审（A-ARCH-1/2/3/4）追加修复**：
  - A-ARCH-1（Critical）：含真实单号明文的映射表从 `参赛材料/脱敏映射表/` 迁至
    `.sprint-state/脱敏映射表/`（delivery_policy.EXCLUDE_DIRS 已排除出交付代码包），
    脚本 `main()` 开头加机械断言，禁止映射表写入参赛提交载荷目录。
  - A-ARCH-2：8 个模块名拉丁 token 调整到中文 `新电` 之前，消除 `新电SIC→运营商ASIC` 顺序副作用。
  - A-ARCH-3：INC 替换弃用 `\b` 改 lookaround，修复 `INC3761127号`（数字后接 CJK）漏替。
  - A-ARCH-4（复评修正）：残差品牌检查**不再复用替换侧正则**——替换侧对拉丁 token 用词边界
    精确匹配（避免误替 `Music` 含 `sic` 类普通英文词），残差侧改为独立原始 token 清单的**裸
    substring 扫描**，捕获替换侧因词边界漏替的 `运营商ASIC` 类形态，恢复 fail-closed（宁可误
    报不可漏检）；实测本数据集无 `Music`/`basic` 类英文词，裸扫不产生假阳性，独立复扫 CLEAN。
  - m-B3：`新电` 无条件替换注释改为明确"残差只兜漏替、不兜误替"，纠正原注释"一旦误伤即硬失败"误导。
  - INC 残差左锚与替换侧对齐（`(?<![A-Za-z0-9])INC\s*(\d+)`），消除语义不对称。

### docs(roadmap): 更正 #18 文档漂移 + 登记两处上游 xp-gate 缺陷（v0.20.0）

- **#18 文档漂移更正**（`docs/ROADMAP.md` §7）：该行原写"剩两条仍开：无文本搜索入口、
  报告不可预览/下载"，但两条**均已实现**——`feat(#18)` 于 **0.8.0** 落地
  （`CHANGELOG.md:197`），实测 `src/ui/streamlit_app.py:668` 文本搜索框（纯数字按 urId
  精确匹配）、`:1045` 报告预览 expander、`:1062` `st.download_button`，并有
  `src/report/single_render.py` 作为 CLI 与 UI 的同源渲染链。原行会让"按面板清债"的人
  对着已完成的活重复开单。§7 该行已改为三条缺口**均已落地**并注明更正日期。
- **新增 `docs/ROADMAP.md` §8.2**：登记两项上游 npm 包缺陷（仓库内不可修，含根因与重启条件）——
  ① `xp-gate check-alignment` 静默失败（#57）**在 v0.20.0 复发**：实测
  `xp-gate check-alignment --spec <不存在> --output <路径>` 返回 **exit 0 + 零输出 + 无报告**，
  根因定位到 `bin/xp-gate.js:49-65` 退回 `npx tsx -e "<内联多行>"`（#57 要求的临时 `.mts`
  写法在包内 0 命中）⇒ `tests/test_gate_alignment_cli.py` 两条锁面测试同时判红
  （v0.5.1 时为"1 passed 1 skipped"，`CHANGELOG.md:363`）。**测试是对的，不要改它掩盖**；
  仓库侧补偿 `scripts/check_alignment_evidence.py` 不依赖它，CI 上两条按设计 skip。
  ② `pre-commit:240` source 的 `lib/python-test-selection.sh` **未随包发布**（包内
  `hooks/lib/` 只有 6 份，缺该文件及 `coverage-total.sh`/`python-incremental-typecheck.sh`）
  ⇒ 每次跑钩子都在 stderr 报 `No such file or directory`，且 `select_python_test_strategy`
  调用无 `|| true` 兜底（`:2422`），智能测试选择降级。
- **新增 `docs/ROADMAP.md` §8.3**：登记 **Delphi 走查席位模型与用户意图脱节**（用户现场发现）。
  2026-10-16 那次 code-walkthrough 实际调用的是**网关云端**三模型
  （`g-deepseek-v4-pro` / `doubao-seed-2.0-pro` / `g-qwen3.7-plus`），而用户意图是
  **三个本地 Flash**。根因：`.delphi-config.json` 是本机文件（gitignore，仓库内无第二份），
  由 2026-10-02 的上一轮 agent 写入云端三模型，此后**无任何机制比对"配置的模型"与
  "用户想要的模型"**——走查脚本只校验"三个 distinct model"这条结构不变量，对选型中立；
  实测 10-03 历史产物 `requested_model = g-deepseek-v4-pro` ⇒ 偏差至少自 10-03 持续。
  **风险不在"选错模型"，而在授权链**：Gate MW 是推送前唯一智能评审闸门，用非用户指定的
  席位出具放行结论，即便内容合理，批准人也是错的。**处置**：配置改为
  `local-qwen3.8-flash` / `local-deepseek-v4-flash` / `local-qwen3.8-27b`
  （实测网关解析 `Qwen3_8-flash-next` / `DeepSeek-V4-Flash-0731` / `Qwen3_8-27B`，三者互异），
  用错模型的证据**已作废重跑**。防复发方向见 §8.3（把用户意图变成可判假的结构断言）。

## [0.9.0] - 2026-10-15

### fix(improvements): 证据驱动改进分类，修复根因关键词错配 + 恢复 LLM 改进项消费

- **根因**：`improvement_recommender._categorize_root_cause` 原按根因文本关键词扫描定类，
  需求类含"遗漏/缺失/不明确"等通用词且排在性能/数据库类之前，导致真实 SQL 性能故障
  （12028333）被误归为"需求类"并给出无关的需求评审 checklist；同时 `pipeline.py` 从不消费
  LLM 生成的 `actionable_improvements`，LLM 分析结果被整体丢弃。
- **修复**：关键词扫描降级为**仅回退**（优先级：性能/数据库 > 违规 > 设计 > 代码 > 测试 >
  运维 > 需求，移除泛化词）；新增证据驱动覆盖路径（`evidence_override_category()`）——高信号
  证据（`database_design`、`security`、SQL 索引变更）覆盖整票分类，宽泛证据（`java_coding`）
  不覆盖；多原因票据（`multi_cause`）保留逐根因粒度，不使用 labels 弱证据折叠
  （DR-006/DR-010，粒度保护 AC4）。
- **恢复 LLM 改进项消费**（DR-002/003/004）：`regenerate_improvements` 接线 standard_matches /
  labels / actionable_improvements，在线消费 LLM 措辞、缺省/离线走证据模板兜底；此前丢弃的
  `actionable_improvements`（实测零消费点）现校验 action 非空 + priority ∈
  {high/medium/low/高/中/低} 后写回产物。
- **violations 前缀定类**（DR-009）：`_violation_to_internal` 按规则 ID 前缀（`SEC-`/`SEC_`
  → 违规类，`DB-`/`DB_` → 性能/数据库类）推导分类，修复生产 violations 无 `category` 键
  导致的死代码分支；`_build_db_measure_detail` 改按计数>0 判定索引/约束（修零计数误报，DR-008）。
- **确定性 DDL 解析**（REQ-5）：`sql_change_analyzer._CLASSIFY_RULES` 新增
  `ALTER TABLE ... ADD [UNIQUE] INDEX/KEY` → `CREATE_INDEX` 正则（有序先匹配优先），
  修复 #73 DB 强化拿不到索引信号的问题。
- **验证**：真实单 12028333 端到端 → 性能/数据库类（规则 ID `DB-00007/J000112/DB-00008`，
  优先级 high），措施落到 `mcc_offer_fulfill` 索引/SQL 访问路径；批量影响需求类 1→0、
  粒度保留（AC4）；12039738 多因粒度保留；VERIFY 受影响 73 条 + 回归 970 条
  全绿，完整套件 2718 条通过（3 条环境性无关）；契约测试按证据驱动重写 + 新增
  TestEvidenceOverrideCategory / TestLlmMeasureEnhancement / TestAlterAddIndex。

### feat(standards): 全量补充浩鲸在线规范库（bookId=299，59 篇 markdown → 11 份规范 JSON，841 条规则）

- 在线规范库每月迭代修订，此前仅导出部分规范供测试；现改为直接从研发云文档中心 API
  （`https://dev.iwhalecloud.com/openapi/doc.html`）拉取全量正式文档 markdown。
- 新增可复用刷新链路：`scripts/fetch_standards_online.py`（API 拉取 docs/*.md，可
  `--force` 重拉）→ `scripts/parse_online_standards.py`（解析 markdown →
  `*_standards.json`）→ `python scripts/gen_standards_provenance.py --write`（更新出处清单）。
- 数据：`data/standards/online-source/`（59 篇正式文档 markdown + docs_index.json，可复现
  输入入库）；`data/standards/production/` 新增 11 份规范 JSON（841 条）：sql_development(204)/
  database_ops(87)/database_design_online(22)/java_runtime(19)/cpp(94)/ios(146)/android(86)/
  rn(48)/react(60)/vue(40)/framework_dev(35)。
- 目标条款 `SQL-MYSQL-0010`（强制，禁止非同类型列等值查询——隐式转换致索引失效）已入库，
  工单 12032877 复盘回归命中（0.7154）。
- 仓库纪律对齐：`gen_standards_provenance.py` 的 `REGISTERED_INPUTS` 加入 online-source 并新增
  online_pipeline 复现核对；`standards_provenance.json` 重生成；`tests/knowledge` 的
  `MIN_RULES`/`STANDARDS_JSONS` 3→14、registered-input 支持目录输入；`pyproject.toml`
  force-include 3→14 份规范随 wheel 分发；`.gitignore` 放开 `data/standards/online-source/`。

### feat(#26 REQ-4/5/6): 独立自检入口 `fault-review-check` + whalecloud 预设 + 手册补全

- 新增 console script `fault-review-check`（独立 typer app，与 review 入口零耦合，
  不破坏 `fault-review <单号>` 的单命令直呼形态）：逐项探测 config 可加载 /
  DEVCLOUD_TOKEN 可拉数（复用 `verify_token()` 的凭据-连通异常分类）/ LLM 网关连通
  （GET /models，401/403=凭据类、5xx/超时=连通类、404 算可达）/ 嵌入端点（失败仅
  WARN 不阻断）。输出机器可读行 `ok/FAIL/WARN/skip <项> <子因> <详情>`；全部必需项
  通过退出码 0，任一失败退出码 2（同 review 的前置失败语义），失败时 stderr 附排查指引。
- whalecloud 预设：随包 `skill_profile.yaml` 内置公司网关缺省端点
  `llm.base_url`（内网地址、非凭据、可随 wheel 分发；`LLM_BASE_URL` 显式设置时
  按 env > 本档 > pydantic 默认的既有顺序覆盖，零新机制）。
- 手册补全（REQ-6）：§2.0 环境前置与凭据渠道表、§2.3 预设说明（local_ 前缀模型名）、
  §4.1 `fault-review-check` 用法（探测项/退出码表）、§5.1 键表加 stage_status、
  §7.1 配置档片段同步 llm 段。
- 锁面：tests/cli/test_review_check.py（分类判定表 6 条 + 集成契约 7 条 + 预设
  3 条，端点探针全程打桩不发真实请求）；test_skill_docs_sync 的 flag 锁扩展为
  双入口集合、参数表判据收紧（`| \`--` 起头）、配置档 snippet 锚定词改用 persona。

### feat(#26 REQ-3): stage_status 六阶段执行状态元信息进产物（JSON + HTML 徽标）

- `PipelineResult` 新增 `stage_status: dict[str, str]`：七键 `fetch / preprocess /
  rules / code_change / analysis / delphi_review / standards_match`，值 = `success /
  no_material / degraded / failed`（improvements 归 analysis，两处 Delphi 复审按
  "任一 failed→failed；均 no_material→no_material；任一 degraded→degraded；否则
  success"聚合为一键）。
- **采集点**：run_single 内各 Handler 调用边界 + 异常分支；辅助阶段（rules/
  code_change/standards_match 及两域 Delphi 复审）异常在边界**局部捕获只记
  failed**，不冒泡至顶层兜底——辅助阶段失败仍是"产物照出 + 标注 + exit 0"；
  degraded 的判定通道 = 该阶段边界内新增的 degradations（与降级登记 #32 同源）。
- stage_status 进唯一载荷 `build_single_report_payload`（JSON 同源携带）+ #67 写侧
  analysis_payload / 读侧 ANALYSIS_FIELDS（同一执行单一口径）；HTML 各章节头渲染
  阶段状态徽标（文件模板与内联兜底逐字节同步）。
- 锁面：SINGLE_PAYLOAD_KEYS 精确等值锁、manual §5.1 键表（test_section_table_
  equals_payload_keys）、analysis_payload 读写两侧映射测试、新增
  tests/analyzer/test_pipeline_stage_status.py（辅助阶段局部捕获/聚合规则/取值映射
  共 10 条）、HTML 徽标轻量渲染断言、快照基线重生。

### breaking(#26): 命令名迁移 `fault-review-single` → `fault-review`（deprecated 别名过渡）

- `[project.scripts]` 主入口更名为 `fault-review`（typer app name/`--help` 显示名同步）；
  实现零改动（review_entry.py 单实现，preflight/退出码/降级注记全部保持）。
- 旧名 `fault-review-single` 保留一个过渡版本作 deprecated 别名（同一入口对象），
  下个大版本移除（移除动作以独立 issue 追踪；别名断言留在
  test_dependency_hygiene，移除时同步删除）。
- 同步锁面：skills 目录改名 `skills/fault-review/`（SKILL.md/使用说明 命令名 26 处
  全量替换 + §1.3 命令名变更提示）、test_skill_docs_sync（SKILL_DIR/入口断言）、
  test_dependency_hygiene（入口注册断言 + 主名/别名双断言）、
  models.py/gen_sample_fixtures.py/skill_profile.yaml 的 docstring 与注释路径引用。

### breaking(#26): extra 更名 `[clustering]` → `[batch]`，UI 依赖迁出 dev 独立成 `[ui]`

- `[project.optional-dependencies]` 中 `clustering` 改名 `batch`（四个重依赖
  sentence-transformers/hdbscan/scikit-learn/umap-learn 原样保留，版本区间不动）——
  语义对齐"批量分析才需要"，不做兼容别名（两套语义重叠的 extra 长期并存比一次
  明确迁移更糟；内部工具早期用户少）。
- 新增 `ui` extra（streamlit + plotly，自 dev 迁出）：单故障复盘 CLI 与批量分析都
  不 import 它，只有本地 UI 需要。
- dev 改为双自查引用 `fault-review-analyzer[batch]` + `fault-review-analyzer[ui]`，
  CI `pip install -e ".[dev]"` 语义经自引用保持不变。
- **安装命令变更**：跑批量聚类改用 `pip install "fault-review-analyzer[batch]"`；
  跑 Streamlit 视图改用 `pip install "fault-review-analyzer[ui]"`；老写法
  `[clustering]` 将得到 `does not provide the extra 'clustering'`。
- 同步锁面：test_dependency_hygiene（extra 名断言 + dev 双自引用断言）、
  test_skill_docs_sync 依赖面断言、UI 提示串（streamlit_app/optional_deps 默认值）、
  使用说明 §1.2/§8/§10。

### feat(#17): 复发模式通知 + CLI 检测命令 + UI 统计面板

- `src/feedback/notifier.py`（AC3）：日志通知恒发（每模式一条 WARNING，含名称/次数/
  关联单/关键词）；webhook 可选（`--webhook-url` 或环境变量
  `RECURRENCE_WEBHOOK_URL`），失败只记日志不抛出（尽力而为，与 #67 写失败降级同纪律）。
- 新增 CLI `fault-analyzer recurrence detect`：从缓存拉全部任务跑
  RecurrenceDetector，rich 表格展示 + `recurrence_patterns_<时间戳>.json` 落盘 +
  通知；embedding 通道因 #38（每对样本单独 asyncio.run）暂不接入，keyword Jaccard
  是当前唯一诚实相似度。
- UI 复发模式统计面板（AC4）：复盘页新增 `🔁 复发模式统计` 区，与 API
  `/recurrences` 同一条 RecurrenceDetector（阈值语义一致）；不足 2 起或无模式
  给出明确空态，不造假面板。
- 新增 tests/feedback/test_notifier.py（8 条）、test_recurrence_command.py（4 条，
  真实 CacheManager + CliRunner）、tests/ui/test_recurrence_panel.py（3 条 AppTest）。

#### 走查评审 R1 修复（技术/可行性两位 REQUEST_CHANGES 意见）

- UI 面板性能：复发检测搬进 `st.cache_data` 渲染级缓存（键=特征内容元组+阈值），
  联动筛选触发的 rerun 不再全量重算。
- 通知异常面收窄：webhook 只捕 `httpx.HTTPError/TypeError/ValueError/OSError`，
  编程错误穿透（补穿透测试钉住）。
- CLI 阈值校验（0-1）+ **退出码语义**：0=检出 / 2=未检出（非错误）/ 1=缓存空或配置错。
- 阈值单一来源：detector 公开 `DEFAULT_SIMILARITY_THRESHOLD`，UI 与文案同源。
- webhook 去重语义：`pattern_id` 即内容指纹，接收方按它幂等去重（docstring 明示）。

#### 走查评审 R2 修复（可行性专家意见）

- webhook **本地防抖**（CI-02）：同一 pattern_id 在窗口内（默认 60 分钟，`--debounce-minutes`
  可调，0=关闭）只推一次，状态落盘 `output/.recurrence_webhook_state.json`；推送失败
  不武装防抖（失败后下次仍重试）。
- UI 检测缓存键改**内容 sha256**（CI-01/MC-03）：键稳定且不随批次体积膨胀，
  有界存储（最多 8 个批次，LRU 语义）。
- 退出码 2 的 CI 兼容性（MC-01）：保留区分语义（这是 R1 要求的），docstring/help
  明示"2=未检出非错误"，CI 使用方按需处理。

#### 走查评审 R3 修复（可行性专家意见）

- 防抖状态写入**原子化**（CI-02）：临时文件 + `Path.replace()`，多进程并发
  不会写坏状态文件。
- 缓存指纹改**逐条拼接哈希**（CI-01）：不再整体 JSON 序列化。
- `--exit-zero-on-no-patterns`（MC-01）：CI 流水线不想让"无复发"被当失败时
  显式启用；默认仍保留 2 的区分语义。
- webhook 超时可用环境变量 `RECURRENCE_WEBHOOK_TIMEOUT` 覆盖（MIN-02）。

### fix(#68): 对齐报告工具适配非 UI sprint

- `generate_alignment_report.py` REQ 抽取兼容结构化 YAML（requirements[].id 优先，
  `### REQ-*` markdown 标题兜底）——此前只认标题，真实 spec 全落空（reqs=0）。
- 测试扫描范围：spec `test_scan_dirs` 显式声明 > `test_plan` 可解析 .py 路径 >
  全 tests/ 递归——修复写死 tests/ui 导致非 UI sprint 永远落空。
- 防跨 sprint REQ-ID 撞车假 PASS：test_plan 限定扫描范围后，旧 sprint 留在
  tests/ui 的同名注解不再顶包（实测 #67 spec 曾被旧 UI 注解假 PASS）。
- 新增 tests/scripts/test_generate_alignment_report.py（12 条：结构化/兜底/可配置/
  撞车防护/JSON 形态）；真实 spec 端到端从假 PASS 修正为诚实 FAIL。

### feat(#18): UI 文本搜索 + 报告预览/下载

- 缺陷明细表新增搜索入口（#18a）：纯数字按 urId 精确匹配（防子串误伤），
  其他按标题关键字不区分大小写子串；不存在的 urId 给出明确空态提示（issue 判据）。
- 单起详情新增分析报告预览/下载（#18b）：新增 `src/report/single_render.py`
  作为 CLI `report generate` 与 UI 的**同源渲染链**（同 task_data + 同 analysis +
  同 generate_single ⇒ 字节级一致），UI 零渲染逻辑。
- `ReportGenerator.save_report` 落盘改 `newline=''`（平台无关字节；修复 Windows
  CRLF 翻译导致 CLI 文件与 UI 下载字节不一致）。
- CLI 单任务分支改走共享链（私有名别名保留，老测试 import 不破）；
  新增 tests/report/test_single_render.py（冻结时间戳后 markdown/html/json
  三格式逐字节比对 CLI 落盘）与 tests/ui/test_search_and_report.py。

## [0.8.0] - 2026-10-13

### breaking(#69): 移除 deprecated 别名 `fault-review-single` + stage_status 七键扩八键

- `[project.scripts]` 移除 `fault-review-single` 别名（v0.7.0 命令名迁移的过渡别名，
  按预告在本大版本移除）：主入口 `fault-review` 与自检入口 `fault-review-check`
  不变。脚本/CI/文档请统一使用 `fault-review <单号>`。
- `stage_status` 七键扩八键：新增 `sql_evidence` 键（fetch / preprocess / rules /
  code_change / **sql_evidence** / analysis / delphi_review / standards_match），
  取值语义不变（`success / no_material / degraded / failed`）。外部消费 stage_status
  的脚本需感知第八键。
- 分析产物新增载荷键：`sql_change_summary`（数据库脚本确定性解析事实）与
  `sql_probe_chain`（三级回退取数留痕）进 JSON/HTML 产物与 #67 读写两侧载荷；
  原始脚本内容不进外发载荷（脱敏边界）。

### feat(#51): 数据库模型变更脚本证据全链路 + 规范面 database_design

- **采集面**：`APIClient.get_task_sql(task_no)`（`/devspace/rpc/v3/task/{taskNo}/sql`，
  可选 `X-Operate-User-Code` 头，env `DEVCLOUD_OPERATE_USER_CODE`）；CLI
  `--sql-task-no` 人工兜底。三级回退链（故障单号 → 引入单号 → main-trunk-list
  主从单关系解析）逐级留痕 `sql_probe_chain`；全空时显式缺口（degradations +
  阶段 no_material）。
- **分析面**：新模块 `src/analysis/sql_change_analyzer.py`——确定性 DDL 解析器
  （注释剥离 + 字符串字面量遮蔽 + 按 `;` 切分），语句类别 11 枚举
  （add_column/modify_column/alter_type/drop_column/create_index/drop_index/
  add_constraint/update_backfill/create_table/drop_table/other），输出
  `SqlChangeSummary`（类别计数/涉及表列/回滚脚本计数）；isRollBack=Y 的脚本
  排除出引入变更解析、单独计数。
- **类目表达**：`CAUSE_TYPES` 新增 `database_model_change`（根因轴）；reasoning/
  labeling prompt 注入数据库脚本证据段（sql_change_summary 摘要 + 每脚本头部
  2000 字符原文，无脚本不注入）；Delphi 结论复审材料同步携带该段并进反证锚定面。
- **报告**：single.md/single.html 新增「数据库脚本证据」节（渲染
  sql_change_summary；载荷含新键时报告必渲染对应节）。
- **规范面**：新增 `data/standards/production/database_design_standards.json`
  （12 条，rule ID 前缀 `DB-`，每条 `applies_to` 引用解析器 11 枚举）；
  `standards_provenance.json` 登记 hand_authored 出处（研发云开放API文档 +
  人工拟定）；`database_ops` 类目常量保留未用（本期违规轴不动）。
- 手册同步：§2.0 凭据表 `X-Operate-User-Code`、§3.1 `--sql-task-no`、§5.1 键表
  `sql_evidence` 行、§4.1/§9 排障衔接。

## [0.6.0] - 2026-10-10

### test(pyramid): 子进程型测试归位 + worksteal 并行策略 + 分层规范成文

- **子进程型测试归位接口层**：`tests/test_sprint_gate.py` → `tests/integration/`（20 条"临时 git 仓库 + 子进程跑门禁脚本"的真实集成用例），单元层恢复"纯进程内、零子进程"口径；修正迁层后 `parents[1]`→`parents[2]` 的静默坏点（模块级 `_REPO_ROOT`）；交付台账同步新路径。
- **xdist 分布策略 loadfile → worksteal**（pyproject addopts 固化）：同机同 HEAD 背靠背实测 171.8/174.3s vs **145.0s（↓16%）**——loadfile 尾部被单文件最重者钉死（sprint_gate ~64s、umap JIT ~30-50s 各占一个 worker 空转），worksteal 按单条分发填充空闲 worker；门禁等价验证 `pytest --cov=src` 2555 passed，覆盖率 90.77% ≥ 82%。代价（同文件用例可跨 worker 并行）已写入 CONTRIBUTING 与 pyproject 注释。
- **分层测试规范成文 `CONTRIBUTING.md`**：四层目录口径表 + 各层硬约定（单元层纯进程内/零真 sleep、接口层只 mock 出站边界、UI 层 AppTest 真渲染禁 mock、e2e 走内网本地模型）+ 并行策略注意事项。
- **mock 路径守卫常驻化**：新增 `tests/mock_path_guard.py`（幂等 `install()`，与 `.workbuddy/` 诊断版互为镜像），conftest 在 CI 环境自动启用（本机 `MOCK_PATH_GUARD=1` 可显式开），「MagicMock 被当路径使用」在 CI 上从静默污染变为确定性红灯 + 元凶栈。
- 体检报告同步（`output/test-pyramid-audit.md` §六/§八）：analyzer 目录实测 0.05s/条无需瘦身；umap JIT 磁盘缓存实测无效（`NUMBA_CACHE_DIR` 热冷差异在噪声内，umap 0.5.11 `cache=True` 仅 1 处），属结构性成本；e2e 进 CI 定时通道按裁定不做（runner 无法访问公司内网端点），本地 `pytest -m e2e` 为准。

### test(pyramid): 盲等清除 + 扫描去重 + e2e 接通本地模型（金字塔体检修复轮）

- 单元层 xdist 总耗时 681.6s → 97.5s（↓7 倍）：清除 cache/TTL/熔断真 sleep 盲等（回填时间戳/patch 时钟，语义等价零等待）；修复 `test_request_timeout_handling` 漏 patch `asyncio.sleep` 的 3.7s 真退避；`test_zero_reader_assets.py` 5 条测试共享单次全树扫描（150s → 32s，退出码语义经核实由 blocking 字段等价判定）。
- **e2e 层接通执行**（此前双重排除从未跑过）：conftest 强制 LLM 走 whalecloud 本地免费模型 `local-qwen3.8-27b`（用户指定 3.6-27b 已从网关下线；`E2E_LLM_MODEL` 可覆盖），101 条（92 非 UI + 9 playwright UI）全部实跑通过，含真实研发云 fetch → analyze → report 冒烟。
- 修复 #67 方案 A 的 e2e 夹具连带：CLI 工作流夹具补灌 `save_analysis`（此前 `report generate` 走 v0.5.1 止血路径 exit 1）。
- 体检报告 `output/test-pyramid-audit.md` 入库为质量保证凭据（gitignore 白名单放行）。

### chore(oss): 内部开源准备与测试夹具卫生

- 补 `LICENSE`（MIT，与 README License 段对齐）；`CONTRIBUTING.md` 自 `docs/` 移至仓库根（GitHub 惯例位），交付台账 INTENTIONAL_DIFF 同步新路径。
- 测试夹具卫生：离线冒烟测试改用 tmp 副本——此前**真实链路**（CacheManager WAL 打开 + checkpoint）直接指向被跟踪的 `sample_data/cache.db`，每次全量跑都把夹具弄脏（git status 恒 `M`）。
- 样本库 `journal_mode` WAL→DELETE：journal_mode 是**持久属性**，只清 -wal/-shm 边车没用，任何后续打开（含 `mode=ro` 只读）都会再生；`gen_sample_fixtures.py` 生成收尾显式转换，`_rows()` 只读 URI 加 `immutable=1` 双保险。

### fix(gate): 证据/枚举类 git 调用剥离 hook 泄漏的 GIT_* 仓库上下文

2026-10-09 在 sprint worktree 里跑门禁实测（#67 sprint 期间）：git 向 pre-commit
hook 导出 `GIT_DIR` 等 GIT_* 变量，xp-gate 钩子的 pytest 调用（2181 行）未包
`run_without_git_context` ⇒ 测试子进程全体继承。两类后果：

- **真实仓库被污染**：tmp 仓库夹具的 `git add/commit` 无视 cwd 落到真实仓库，
  first/second/orphan 测试提交打进 sprint 分支（orphan 线还短暂顶掉了 HEAD）；
- **红判据失灵**：`check_alignment_evidence` 在非仓库目录也能"成功"取到 HEAD
  （"无法确定当前 HEAD"永不触发）；`gen_secrets_baseline` 的"非 git 目录"判定
  失灵（`git ls-files` 在临时目录里枚举到了真实仓库）。

修复（证据与枚举面必须锚定传入 root，不被环境劫持——#45 fail-closed 同精神）：

- `scripts/check_alignment_evidence.py`：新增 `_clean_git_env()`（剥离
  GIT_DIR/GIT_WORK_TREE/GIT_INDEX_FILE 等 15 个 hook 泄漏变量，名单与钩子的
  `run_without_git_context` 同源），`_git`/`_is_ancestor` 的 subprocess 全部带上；
- `scripts/gen_secrets_baseline.py`：`_git_lists_tracked_files` 同样剥离；
- `tests/scripts/test_check_alignment_evidence.py`：`_git` 测试 helper 同样剥离
  （临时仓库测试在门禁环境下不再可能写穿到真实仓库）。

判据：`GIT_DIR`/`GIT_WORK_TREE` 指向真实仓库的污染环境下，
test_check_alignment_evidence（15）+ test_gen_secrets_baseline_check（12）全绿；
干净环境同绿；ruff/mypy 干净。上游根治（钩子 pytest 调用包
`run_without_git_context`）属 xp-gate npm 包，另案处理。

### fix(chain,#67): analyze 产物落库——analyze→report 链路接通（方案 A）

写侧接线（"读取面存在、写侧为空"链路级断层，与 #65 同 failure class）：

- **CacheManager 新增 `analysis` 表**（`save_analysis`/`load_analysis`）：分析产物
  独立成表不混进原始工单记录；TTL 同 cache 表；invalidate/invalidate_all/
  cleanup_expired **双表联动 + 孤儿 GC**（`analysis.task_id NOT IN cache` ⇒ 删，
  分析行存在性以工单行存在性为前提——生命周期强绑定，R1-C CI-01 的升级处置）；
  save_analysis 参数校验 fail-fast（task_id 正 int / data dict）。
- **pipeline 写侧**：模块级 `analysis_payload(result)`（result→产物键的唯一映射，
  与读侧 `_ANALYSIS_FIELDS` 契约由测试对锁）；`run_single` 成功收尾
  `_persist_analysis`（single/batch/reuse 共同收尾点）；`--no-cache` 不落库；
  写失败降级不中断，warning 日志含 task_id 与异常类型。
- **report 读侧**：`generate` 单任务/批量分支改读 `load_analysis`；提示语按最终
  口径（不再引用 #67 未完成时态）；v0.5.1 止血行为原样保留（未 analyze ⇒
  `*_basic_report` 另名落盘 + exit 1，批量默认严格 / `--allow-partial` 宽松）。
- **文档同步**：AGENTS.md CLI 示例、`docs/ARCHITECTURE.md` 数据流补分析产物落点。

设计经外部 Delphi 三专家两轮评审 3/3 APPROVED（A=8/B=9/C=9，CI-01 升级孤儿 GC、
CI-02 核实为事实误报）。判据：tests/cache/test_analysis_store.py（11）、
tests/analyzer/test_analysis_payload.py（4）、tests/analyzer/test_pipeline_persist_analysis.py（5）、
tests/report/test_report_chain.py（3，AC3 双向锁）、output_surface 夹具迁移（7）；
ruff/mypy（src/+scripts/ 声明口径）干净。

### fix(review,#66): PUSH9 走查 C 意见落地（CI-02 结构化 unverified 面 + MN-01/MN-02 精确化）

- **CI-02**：`gen_standards_provenance.py` 新增 `UNVERIFIED_IDS` 常量（唯一登记点），
  manifest `files[name]` 下展开结构化 `unverified_ids` 字段——消费方按列表判定未核实
  规则，不再对说明字符串做 `[unverified]` 前缀匹配；与说明前缀集合的一致性由
  `tests/knowledge/test_standards_provenance.py` 锁住。
- **MN-01**：回看窗口魔数 8 常量化为 `_ARRAY_LOOP_LOOKBACK = 10`（真实病灶 5 行循环
  取 2 倍余量），判红的第二步交叉检查（变量必须出现在 mypy args）兜住误收代价。
- **MN-02**：`.gitignore` 去掉过宽的裸 `.pytest-tmp*`，只留目录形态 `.pytest-tmp*/`。
- **CI-01/MC-01/MC-02 走 rebuttal**（详见 subject-PUSH9 附录）：CI-01 建议的
  「只有被 mypy 实际引用的数组才参与判红」即现有实现；MC-01 空 spec 行为契约是
  FAIL+exit 1 非静默成功；MC-02 冗余由单登记点+测试锁一致性兜住。

判据：36 passed 1 skipped（mypy_scope 29 + alignment 1s1p + version 6）；
`provenance --check` 绿；ruff/mypy（src/+scripts/ 声明口径）干净。

### fix(standards,#66): J000129/131/134 降级登记为 `[unverified]`（处置裁定的可执行路）

三选一路径的裁定落地：溯源已到头（2026-10-09 pdftotext 独立复核——Java 版 PDF 文本层
J0001xx 全集不含这 3 条、全库版最高 J000127、内容关键词零命中），无源可考；不删数据
（MIN_RULES=143/40 实测口径不变），状态从「一句话说明」升级为正式 `[unverified]` 终局
登记 + 复核证据，消费方可据此决定是否放行；业务方后续提供原件可重新核实。

登记表说明升级 ⇒ provenance 清单 `--write` 重生成；`--check` / `--stability` 均绿；
AGENTS.md #63 条目同步。

判据：`tests/knowledge/test_standards_provenance.py` 17 passed；ruff/mypy 干净。

### fix(gate,#58,#57): 判据盲区补丁（MYPY_ARGS 数组形态）+ check-alignment CLI 行为锁

- **#58 判据补盲区**：npm 0.19.5+ 把「变更清单→mypy」改写成 while-read 数组循环
  （`MYPY_ARGS`），既有两信号（`$( )` 赋值形态 / 变量名 files-targets）双双失明。
  `scripts/sync_xp_gate.py` 新增第三信号：`done <<< "$CHANGED_FILES"` 回看窗口
  （`_ARRAY_LOOP_LOOKBACK`）内数组填充名 × mypy args 变量引用交叉判红；反向锁 ruff/fmt 数组不误伤。
  钩子体本体已按声明口径手改（`mypy src/` + `mypy scripts/`，见 #58 结案评论）。
- **#57 锁面**：`tests/test_gate_alignment_cli.py` 钉 check-alignment CLI 行为契约
  （spec 缺失必须 exit≠0 且 stderr 可读；报告未产出必须 exit≠0），宿主无 CLI 时 skip。
  CLI 修复本体在 npm 包（四层 Windows 根因：反斜杠转义 / ESM 盘符路径 / cmd 引号地狱 /
  testDirs=null），见 #57 结案评论。

判据：`tests/test_gate_mypy_scope.py` 29 passed (+2)；alignment 锁 1 passed 1 skipped；
ruff/mypy 干净。

## [0.5.1] - 2026-10-09

### fix(report,#67 止血 follow-up): 批量分支同口径 exit 1 + 失败路径不再先打绿色成功行（PUSH7 走查 A/B 两条 Major 当场落地）

### fix(report,#67 止血 follow-up): 批量分支同口径 exit 1 + 失败路径不再先打绿色成功行（PUSH7 走查 A/B 两条 Major 当场落地）

走查批 PUSH7（绑 `62af125`）Round 1 架构角与技术角**各自独立**提出两条 Major，意见一致：

- **批量分支没有对应的 exit 1**：单任务分支无分析产物时 exit 1，批量分支却恒 exit 0——
  CI/脚本无法识别批量产物里的空壳报告，与"未知即红"口径冲突。现批量同样收集
  `no_analysis_ids`，落盘汇总后非零退出，警告逐单点名并指向 `analyze`（issue #67）。
- **"先报成功再报失败"语义冲突**：原实现先打绿色"报告已生成"再 `exit 1`。现失败路径
  **不打印**绿色成功行，改为黄色"已落盘基本信息版（exit 1，不作为成功交付）"；
  绿色成功行只出现在有分析产物的成功路径。

另按 Minor 落一条：`_has_analysis` 的四个实质键提为模块常量 `_ANALYSIS_SUBSTANCE_FIELDS`，
子集关系（⊆ `_ANALYSIS_FIELDS`）由 `TestAnalysisFieldAlignment` 锁住，防渲染面与判据面各自演化错位。

**PUSH7b Round 2（B/C 两条 Major）同批落地**：

- **批量退出策略缺宽松出口**：新增 `--allow-partial` 旗标——默认严格（任一任务无分析
  产物即 exit 1，未知即红），显式传旗标时仍逐单警告但整体 exit 0。宽松必须是显式选择
  （`TestCliBatchAllowPartial::test_default_is_strict` 反向锁）。
- **测试 YAML 模板重复**：`test_success_batch_still_exits_zero_when_all_analyzed` 手抄
  config.yaml 与 `cli_config` 夹具漂移风险——抽出 `_write_cli_config()` 单点维护。

判据：`tests/report/test_output_surface.py` **39 passed**（+6：批量全空壳 exit 1、混合批量
exit 1 但分析单仍走正式名、全分析批量必须回到 exit 0 的反方向锁、字段子集锁、
`--allow-partial` 宽松放行、默认严格反向锁）；ruff check/format、mypy 干净。

### fix(report,#67 止血): `report generate` 无分析产物时**另名落盘 + exit 1**，不再覆盖 analyze 的产物

#2 端到端冒烟（真单号 / 内网 / 真 token，HEAD `b886a05`）实测抓出：`analyze single <TID> -o DIR`
落盘 **5392 字节**的分析报告（规范匹配/分类标签/根因分析/改进建议六节齐全），紧接着
`report generate <TID> -o DIR` 打印一句 yellow 警告，就**用同一个文件名** `task_<TID>_report.md`
把它重写成 **854 字节**的基本信息版，然后 **exit 0**。⇒ 警告不阻断 + 文件名相同 = 覆盖发生后
没有任何痕迹，而 AGENTS.md 教的正是"先 analyze 再 report 渲染"这条走不通的路。

根因不在渲染层：`src/cli/commands/report.py` 的读取面（`_ANALYSIS_FIELDS`）早就按分析产物设计好了，
但**写侧从来没人写那些键**——全仓只有 3 处 `save_task`，写的都是 `TaskInfo.model_dump()`
（`src/analyzer/handlers/fetch.py:92`、`src/cli/commands/fetch.py:59,129`）。落库接线属链路契约变更，
按裁定**另留 #67 跟进**；本批只做止血两件事：

- `_single_stem()`：有分析产物 ⇒ 正式名 `task_<id>_report`；无 ⇒ `task_<id>_basic_report`。
  名字里保留 `report`，`report list` 的 `*report*.md` 通配仍看得见它（否则止血会把产物变成隐形文件）。
  批量分支同样走该判据。
- 无分析产物 ⇒ 落盘后 `exit 1`（"空壳报告"不等于"成功交付一份复盘报告"，与本仓"未知即红"同口径），
  警告文案改为如实说明**产物不落库**并指向 `analyze single <id> -o <目录>`。

锁面 `tests/report/test_output_surface.py::TestCliNoAnalysisMustNotClobber`（三条，双向）：
预置正式名文件内容后跑 `report generate` ⇒ 内容必须**逐字不变**且基本信息落在 `_basic_report` 名；
无分析必须 exit 1；反方向"真有分析产物 ⇒ 正式名 + exit 0 + 正文含标签"也钉住，防止止血变成误伤。
夹具新增 `900002`（带 labels/root_causes 的缓存记录——写侧目前没有任何东西会产出它，
所以它只能由测试直接 `save_task` 造出来，这本身就是那条断层的证据）。
**红→绿实测**：改动前三条全红（其中一条报 `assert 0 == 1`、一条报正式名文件被覆盖）；
改动后 `tests/report` + 三份报告相关套件 **148 passed**，`tests/report/test_output_surface.py` 33 passed。


### fix(scan,#65): 走查第二轮——路径面不再登记 import 别名（那行是惰形的，且已被误读成幽灵读者）

第二轮走查里**两位专家各自**把 `_resolve_import()` 的 `paths.add(alias.asname)` 读成
"别名也算读者 ⇒ 别的模块会被幽灵顶命"。查下来：那条登记**结构上惰形**——读者面里每个模块路径
都带点（最小形 `src.x`），而 `import a.b.c as d` 的别名 `d` 永不含点，所以它匹配不上任何判据面。
真正的读者证据来自同一行的 `paths.add(alias.name)`。

处置=删，不解释：一条"看起来在做something"的行留在判据里，代价就是下一轮再被误读一次
（本仓对零读者代码的口径同构）。新锁
`TestBlindSpotFixes::test_aliased_module_import_credits_the_module_not_the_alias` 锁两面：

- 行为面：只有 `import src.pkg.live as L` 这种写法时，`live.py` 必须判活（删掉 `alias.name`
  那条登记会误伤真实读者）。
- 结构面：`_resolve_import("import src.pkg.live as L")` 的路径集合**恰好**是 `{src.pkg.live}`。
  **红→绿实测**：把别名重新塞回路径面后该测试当场失败（差集里多出一个 `'L'`），删掉后
  `tests/test_zero_reader_assets.py` 19 passed。真实树扫描结果不变（exit 0 / 存量 0 / 上限 0），
  与"惰形"的判定一致。

同轮另两条**判为非缺陷、未改代码**：
- `_entry_source()` 每条红项重跑一次 `_project_scripts_modules()`：它只在**报告文案**里用
  （不在判据路径上），且红项数量本身就是 0；缓存它是性能洁癖，不是缺陷。
- "`from . import b` 把 `pkg.b` 登记成路径可能是假路径"：只有当 `pkg/b.py` **不存在**时才是假的，
  而那种情况下压根没有名为 `pkg.b` 的判据对象，登记不上任何读者 ⇒ 惰形而非误判（与上面 F1 同一机理）。

### fix(scan): #65 走查 follow-up——启动证据按**整词**命中，子串前缀不再买到入口豁免

push 走查（批 G，Round 1 由可行性专家提出 F2）指出 `_entry_point_modules()` 的"被启动面按路径记载"
用的是**子串**匹配，于是 `src/boot.py`（模块路径 `src.boot`）会因为文档写着
`python -m src.boot_ext`（另一个文件）而买到豁免。方向要紧：**误豁免 = 漏报**，正是 #65 要收的那一面。

- **本仓当前无实例**：改前后豁免面逐条相同（`src.api.server` / `src.cli.main` /
  `src.cli.review_entry` 走 `[project.scripts]`，`src.ui.streamlit_app` 走文档路径），
  所以这条是**预防面**而不是事故面——`test_entry_point_face_stays_small_on_real_tree` 继续盯着真实面。
- 新锁 `TestBlindSpotFixes::test_launch_evidence_must_not_be_a_substring`（合成仓库，双向）：
  只记载邻居入口时本模块必须判死；补上整词记载后必须放行。
  **红→绿实测**：把 `_mentions` 退回 `needle in text` 后该测试当场失败
  （`assert 'src/boot.py' in set()`），恢复实现后 7 passed。
- 界判两侧都管（`_TOKEN_BOUNDARY = [A-Za-z0-9_/]`）：只禁尾界的话 `xsrc.boot` 这类
  "更长名字的尾部"照样能买到豁免。文档里 `src.ui.streamlit_app.main` 这种成员写法仍然算记载。

同批走查的 **F1**（"`from . import b` 若 `b` 是 `__init__.py` 里的符号而非子模块，解析出的
`pkg.b` 是假路径"）**判为非缺陷、未改代码**：CPython 的 `_handle_fromlist` 对 `from . import b`
**总会**先尝试导入 `pkg.b` 子模块（属性遮蔽只影响绑定到的值，不影响该导入是否发生），
所以"这条 import 读到了 `pkg/b.py`"是成立的事实而非误记；且扫描器把 `<base>.<alias>` 登记成
路径时同时登记 `(base, alias)` 对，判"模块被 import"看路径、判"符号被引用"看对，两条互不冒充。
真实仓库实测：`__init__.py` 之外共 5 条相对 import，解析出的 16 条路径**全部**对应真实存在的模块，
或就是该条 import 自己登记的 `(模块, 符号)` 对（零孤儿）。

### chore(coverage): 覆盖率**实测基线**换数——裸 `pytest --cov` 现为 90.71%

只改注释与文档里的实测值，`fail_under = 82` **没动**（阈值是决定，基线是测量，两者不是一件事）。

10-02 记录的 88.07% 到今天已隔 8 个批次，`AGENTS.md` 那一行更旧（2026-09-30 / 88.99%）。
本次在当前 HEAD 实测：

```
python -m pytest -q --cov          # 2516 passed, 2 skipped, 93 deselected, 7 snapshots
TOTAL  7726 stmts / 577 miss / 2196 branch / 241 partial  →  90.71%
Required test coverage of 82.0% reached.
```

⚠️ 三点口径，写给下一个核这个数的人：
- **+2.64pp 不归因于 #65**。删掉的全覆盖死码会把比值往下拉（10-02 那批实测 −0.92pp），
  而同窗期内 #54/#57/#58/#59/#60/#61/#63/#64 同时在加测试与加源码；要拆开只能逐批重跑。
  基线行的职责是"当前 HEAD 的实测值"，不是"某一批的净效应"。
- **90.71% 与本地 Gate 5 报的 84.33% 不是同一件事**，不要互相"修正"。同一笔提交的两份日志
  给的用例集合**完全相同**（2516 passed / 2 skipped / 93 deselected），差别只在分母与阈值来源：
  钩子那次的 TOTAL 是 **9974 条语句**（把 `tests/` 一起算进覆盖率面），而仓库口径的
  `[tool.coverage.report] source=["src"]` 是 **7726 条**；钩子那次还打印
  "Required test coverage of **80%**"——命令行硬编码，没读 pyproject 的 82（#45 的病灶，
  实际执行的又是全局层那份，见 `python scripts/sync_xp_gate.py --check` 现 exit 1）。
  更重的一条：那次钩子自己的百分比解析报 `Could not determine Python coverage percentage`
  **却仍然判 PASS**——即"从未真正核过百分比"的老形态回来了。
- 分母（7726 条语句）比 10-02 少 1137 条，正是 #65/#60 两批清面的直接结果。

判据/复核命令：`python -m pytest -q --cov`（阈值由 pytest-cov 自动从 pyproject 读取，
命令行**不要**再传 `--cov-fail-under`）。基线由来与历史读数写在 `pyproject.toml`
`[tool.coverage.report]` 上方的注释里。

### fix(scan): #65 AC1–AC3——零读者判据从"名字 token 撞上了"升级为"可归因证据"

`scripts/scan_zero_reader_assets.py` 原来只要 `src/` 里任何位置出现过模块的公开符号**名**，
就判该模块"有读者"。名字越通用越判活，于是长期门禁的**漏报面没有任何锁**——"存量账 0 / 上限 0"
给的是虚假完成感。现改为三轨**可归因**证据，任一成立才算读者：

1. **import 证据**：`_resolve_import()` 把 import 语句解析成绝对模块路径 + `(模块, 名字)` 对，
   覆盖 `import a.b` / `from a import b` / `from . import b` / `from ..o import c` 四种写法。
   相对导入必须解析——`src/rules/engine.py` 写的是 `from .models import Rule`，只认绝对写法会让
   整个 `src/rules/` 集体误报（收紧判据第一版的实测反例）。
2. **唯一定义面**：符号在全仓只有这一个定义处，**且读者文件自己没有绑定这个名字**
   （`_bound_names` 收集 def/class、形参、赋值/增赋/注解目标、for、comprehension、with-as、
   `except as`、import alias、global/nonlocal）。缺这半条会把"某函数有个叫 `widget` 的参数"
   当成对 `src/i18n` 的引用——`language` 正是 translations.py 自己的形参。
3. **进程入口豁免**：`[project.scripts]` 声明的模块，或带 `if __name__ == "__main__"` 守卫
   **且**路径/模块路径被启动面（docs/ scripts/ skills/ .github/ README/AGENTS/CLAUDE/pyproject/
   Docker*/Makefile）按文字记载的模块。守卫单独不够——那只是自测代码，必须有"怎么启动它"的记载。

旧口径的 token 命中**降级成提示**仍随 A 类结论输出（"旧口径曾靠这些通用名顶命，请复核有无动态
派发"），因为 getattr/字符串路由这类形态 AST 看不到；它不参与判定。`__init__.py` 的 re-export
既不算读者也不算定义面（#33/#60 的藏法）。

新增 6 条双向夹具（`tests/test_zero_reader_assets.py::TestBlindSpotFixes`）：`validate` 撞名必红、
真 `from … import validate` 后必绿；形参撞名必红；相对导入必绿；`[project.scripts]` 声明必绿；
只有 `__main__` 守卫先红、补上启动记载后转绿；真实树上入口豁免面逐个自证（既不在
`[project.scripts]` 就必须同时有守卫与启动记载）。**先红后绿**已在 HEAD 版扫描器上验过：
5 红 1 绿（唯一那条绿的本来就是防误判方向的相对导入）。

判据/复核命令：`python scripts/scan_zero_reader_assets.py`（exit 0；JSON 字段面不变，
`new_dead_module_count`/`stale_known_modules` 均为空）、
`python -m pytest tests/test_zero_reader_assets.py`（17 passed）、
`ruff check src/ tests/ scripts/` 与 `mypy src/ scripts/` 全绿。

### chore(dead-code): #65 零读者清面——5 簇从未接线的实现退场（src 1849 行 / 测试 1416 行 / 146 条用例）

判据收紧（下一笔提交）后实测暴露的 5 簇"实现+测试齐全、生产零引用"资产，按 #60 先例全删
（用户裁定）：

| 簇 | 删除面 | 过去怎么"看起来有人用" |
|---|---|---|
| LLM 增强分析 | `src/analysis/enhanced_llm_analyzer.py`(205) | `analyze` 是全仓高频名；在产 LLM 链路是 `src/analyzer/` |
| 国际化 | `src/i18n/{__init__,manager,translations}.py`(370) | `get`/`t`/`language` 顶命——`dict.get` 也算读者；唯一"读者"是包内自己 |
| 增强规则引擎 | `src/rules/{engine_enhanced,advanced_models,condition_evaluator}.py`(686) | 簇内三个文件互相 import，簇外零读者；在产装载入口只有 `RulesEngine`（#36） |
| Prompt 注入防护 | `src/security/{__init__,prompt_guard}.py`(221) | `validate`/`guard` 撞名；注入正则从未对研发云真实载荷标定，无任何 CLI/API 入口可达 |
| 根因可落地性验证 | `src/analysis/root_cause_validator.py`(367) + `src/core/models.py` 的 `RootCauseValidation`/`LLMAnalysisResult` | 唯一读者是 `tests/analysis/conftest.py` 的 fixture；在产建议生成是 `improvement_recommender`（经 `src/analyzer/pipeline.py` 接线）。这三件套是 v4 设计稿从未接线的残留 |

配套退场：`[rules-watch]` extra 与 watchdog 的 mypy override（#44 判据的同一把尺——
"为不存在的调用点声明依赖"；#60 当时判 watchdog"有真实调用点"，拿的正是本批删掉的
`engine_enhanced.py` 自己的 import）；`src/rules/__init__.py`、`src/analysis/__init__.py`
的 re-export 收回；`tests/analysis/conftest.py` 里只为验证器服务的两个 fixture 一并删。

交付台账同步换面：`MAINLINE_DELETED` +16 条（10 src + 6 tests，逐条带理由），
`INTENTIONAL_DIFF` 删掉 `src/rules/engine_enhanced.py` 与 `src/security/__init__.py`
（主线已无该路径，不再是"两侧都在、内容不同"）；
`tests/analysis/test_watchdog_extra_hint.py` 同批删除但**不登记**——oracle `a0aedc7`
从未含它，登记会被 A2 双向核对判陈旧。

判据/复核命令：`python scripts/scan_zero_reader_assets.py`（exit 0，存量账 0 / 上限 0）、
`python -m pytest tests/test_zero_reader_assets.py tests/scripts/test_delivery_policy_consistency.py
tests/analysis tests/test_dependency_hygiene.py tests/test_scripts_type_scope.py`（244 passed）、
`mypy src/ scripts/`（167 files clean）。重启条件写在 `docs/ROADMAP.md`（根因验证器 §1，
统计图表与归因 §9 为 #60 那批）。

### chore(dead-code): #36 的空包壳退场——`src/rules/{builtin,custom}/__init__.py`

YAML 在 #36 就删完了，两个目录只剩一行 docstring 的 `__init__.py`。后果不是 25 字节，而是
**目录树继续宣称"内置规范住在 `src/rules/builtin/`"**（`CLAUDE.md` 的规则面至今这么写），
而事实源是 `src/rules/engine.py::BUILTIN_RULES`。这条长期门禁**扫不出来**：扫描器按设计排除
`__init__.py`（re-export 不算读者，空包也就无人查）。实测 `git grep` 三面（`src/`、`tests/`、
`scripts/`）零 import 引用，外部规则目录一律是 `data/rules/custom/`
（`.env.example:80`、`config/config.yaml:39`、`src/rules/models.py:62`）⇒ 删除并把两条登记进
`MAINLINE_DELETED`（oracle `a0aedc7` 含这两条，F1 前提成立）。文档面随下一笔 docs 提交退出。

判据/复核命令：`python scripts/scan_zero_reader_assets.py`（exit 0，存量账 0 / 上限 0）、
`python -m pytest tests/scripts tests/rules`（203 passed）。

### fix(delivery): #65 交付台账补登 2 条——A1 双向核对当场抓到的清单外差异

`INTENTIONAL_DIFF` 补 `src/rules/__init__.py` 与 `tests/analysis/conftest.py`。
两条都是清面后**才**产生的内容差：包门面的 docstring 记下了三件套为何退场，conftest 删掉了
只为验证器服务的 fixture。A1 是双向的（清单外不等=FAIL、条目回等/消失=陈旧），所以
"改了却没登记"在 `verify_delivery.py` 当场判红而不是留到分发时——实测 exit=2、
`A1 清单外 blob 不等（2）`，其余 A2–A6 全 ✓（466 files，diff 148）。

判据/复核命令：`python scripts/verify_delivery.py`（补登后须"全部断言通过"）。
⚠️ 本机跑法：`TMPDIR`/`TEMP`/`TMP` 必须指到**仓内目录**再跑，否则 `%TEMP%` 里那次
`TemporaryDirectory` 清理会被宿主 safe-delete 守卫拦杀——表现是构建行打印完就 `exit 1`
且**没有任何断言行**，容易被误读成"构建失败"（与 pytest 需要 `--basetemp=<仓内目录>` 同一条病灶）。

### fix(delivery): 走查批 E 两条 follow-up 当场落地（F1 台账↔oracle 前提、F2 票号表形态锁）

批 E（绑 `0d145d6`，2 轮 100% 共识）Round 1 由可行性专家提出、Round 2 共识放行的两条，
按"小改直接落地"口径即刻处置：

- **F1**：`build_delivery_tree.ledger_violations_against_oracle()` 在构建阶段核
  `MAINLINE_DELETED` / `ORACLE_ONLY_ALLOWED` / `INTENTIONAL_DIFF` 三个面的共同前提——
  **条目必须在当前 oracle 树里**，不符即 `_fail`（构建 exit 2 ⇒ verify 的 A4 判红）。
  此前这类腐烂只有跑到 `verify_delivery.py` 才报，且报的是"陈旧记账"这类结果描述，
  看不出根因往往是 oracle 指针被移动/重建过（本批 22 条即此形态）。消息点名面名、
  语义与逐条路径。测试含"三面集合恰好如此"（漏一面=无人核对，多一面=把 T' 侧的账
  当 oracle 侧判红）与"`main()` 真的接了这条线"（否则又是零读者自检，#60 同族形态）。
- **F2**：`TICKET_MAP` 此前**一条测试都没有**，而它是手工分配的号表。四条纯文本锁：
  ① 键值位数必须相等（`1757372→9000016` 这类定宽字段，改写宽度一变就与 oracle 不一致）；
  ② 键不得互为前缀、合成号不得再当键（构建器把键拼成一条正则，前缀关系会让同一段文本
  在不同表序下产出不同交付物）；③ 一槽多号的共用必须写进新增的 `SHARED_SYNTHETIC_SLOTS`
  并附 oracle 依据；④ 残扫正则（`11[0-9]{6}`）**盖不到**的键必须逐条登进新增的
  `TICKET_KEYS_UNSCANNED`——那部分漏登不会有任何报警，只能靠声明显式化；
  ④ 的集合按 `RESIDUAL_PATTERNS` 现算，正则口径一变声明就得跟着变。

判据：`tests/scripts/test_build_delivery_tree.py` 11 passed（+4）、
`tests/scripts/test_delivery_policy_consistency.py` 18 passed（+4）；
`python scripts/build_delivery_tree.py --quiet` exit 0、`python scripts/verify_delivery.py`
A1–A6 全 ✓（计数以当场输出为准）。

走查批 F（绑 `bd4b942`，2 轮 100%）的 F1-1 又就地修一处测试脆弱性：
锁 `main()` 接线的测试原先直接替换 `DeliveryBuilder.__init__`，等于绕过真实构造
（token 正则预编译、report 容器），构造器此后新增的副作用一条都不会被走到。
现改为注入 `ls_tree`（三棵树皆空 ⇒ oracle 为空的最强情形）并保留 `build()` 拦停。
变异核过：摘掉 `main()` 里那两行接线，该测试即红。

### chore(delivery): 分发前交付重基线——登记 40 条主线演进差异，A2 的 22 条陈旧账销账

`python scripts/verify_delivery.py` 恢复 A1–A6 全绿（exit 0，计数以当场输出为准）：

- **A1 重基线**：a0aedc7 之后主线一个月演进的 40 个未登记路径按目录分组登进
  `INTENTIONAL_DIFF`（裁定同 2026-09-29 #41 重基线——T' 随包取主线新版，敏感面由
  构建器残扫兜底，本次重基线残扫 0 命中）。
- **A2 销账 22 条**（`MAINLINE_DELETED` 43 → 21）：#34 的 18 个根目录一次性脚本、
  2 个寄生测试与 `.code-walkthrough-result.json` 登记的是"oracle 有、主线已无"，
  但实测当前 oracle `a0aedc7`（单次提交历史）**从未含这些路径**——两侧都无的条目
  不构成比对面，留着就是 A2 双向核对点名的"陈旧记账"（本次即被它当场抓红）。
  处置史以 `output/issue-34-acceptance.md` 与 git log（37353cc/4adf590）为准。
- **TICKET_MAP 补 `11802887 → 90000038`**：构建器残扫在续跟踪文档里命中该真实单号
  （#52 的整文件假删除失真案例，见 4adf590），按既有映射表合成化。
- 政策文件注释同步改为如实口径（EXCLUDE_FILES / MAINLINE_DELETED / MUST_INCLUDE 三处
  "已移入 MAINLINE_DELETED"的旧说法，其中两条指向的条目本次已销账）。

一致性锁 `tests/scripts/test_delivery_policy_consistency.py` 14 条全绿；
`tests/` 未改（oracle 比对需要 `internal-open-source` ref，CI 的 fresh clone 拿不到，
按该文件既有设计继续由 `verify_delivery.py` 承担这一侧）。

### fix(review): 走查批 C 三条非阻塞 finding 当场处置（A1/B2/B3），B1 立 #66

走查（批 A/B/C）记录的 follow-up 按"小改直接落地"原则处置：

- **A1（批 A）**：`scripts/check_alignment_evidence.py` 的 `_is_ancestor()` 把
  git 本身出错（OSError / exit 128 等）与"exit 1 = 真不是祖先"混成一个 False，
  `_git()` 取不到 HEAD 时还会掉进"证据已过时"的消息分支——读的人会把环境故障
  误当陈旧证据去修。现三态化：True / False（仅 exit 1）/ None（未知），
  None 与 rev-parse 失败各自点名"未知状态按红，#45 AC2 同口径"。测试侧：
  "不相关提交"改用**真孤儿提交**（exit 1 路径，原来的 `"0"*40` 其实走的是
  git exit 128——正好掩盖了这条缺陷）；新增"提交不存在"与"畸形 `.git` 取不到
  HEAD"两条锁，后者用畸形 `.git` 文件保证 rev-parse **确定性**失败，不依赖
  临时目录是否恰好位于某个真仓库之下（又一个宿主依赖盲区）。
- **B2（批 B）**：清单 `registered_inputs`/`unregistered_inputs` 与脚本
  `REGISTERED_INPUTS`/`UNREGISTERED_INPUTS` 常量加一一对应核对
  （`test_input_lists_come_from_the_script_registry`）。fresh-build 比对虽已
  传递性盖住它，但那条测试若被削弱，登记表与清单可以静默漂移——直接钉一条。
- **B3（批 B）**：`tests/test_e2e_env_exemption.py` 的探针文件名加 pid 后缀，
  并发跑两份 pytest 不再互相覆写探针内容。探针**不能**搬去 `tmp_path`——
  它必须落在仓库 `tests/` 下根 conftest 才参与 fixture 解析（搬走就测不到
  隔离本身）；残留安全性靠命名兜底：`_probe_*.py` 不匹配 pytest 默认收集模式。
- **B1（批 B）**：J000129/131/134 三条"来源未定位"规范的处置属数据决策
  （溯源 / 降级登记 / 删除），涉及 `MIN_RULES` 实测口径，立 [issue #66] 跟踪。

实测：`tests/scripts/test_check_alignment_evidence.py` 14 passed、
`tests/knowledge/test_standards_provenance.py` 17 passed、
`tests/test_e2e_env_exemption.py` 2 passed；ruff / mypy（4 个改动文件）干净。

### fix(ci): Linux 上两条"开发机才绿"的测试——provenance 哈希没归一换行、sprint-gate 夹具被 `pathsep` 劈碎

推送 f865bbb 后 CI run 37453395766：lint/type/secret/smoke 全绿，test job 在 3.10/3.11/3.12
（Linux）**同一批用例全红**，而本机 Windows 全绿——正是走查专家点名的"宿主依赖"类的现行犯。两条根因：

- **`gen_standards_provenance.py::_sha256` 对工作区原始字节取哈希**：`docs/规范库内容.txt`
  在 Windows 检出是 CRLF、在 Linux 检出是 LF ⇒ 清单里记的 sha256 换机必不等，
  `test_committed_manifest_matches_a_fresh_build` 与逐条复核双双判红。现先 `replace(b"\r\n", b"\n")`
  再哈希——哈希标识"内容"而非"检出字节"。清单已按新口径 `--write` 重生成（唯一变化 =
  那份 CRLF 输入的哈希值；产物 JSON 本就是 LF 不受影响）。**测试侧不再另写哈希**：
  `test_registered_input_is_tracked_and_hashed` 复用 importlib 加载的 `module._sha256`，
  归一规则单点维护——本地再抄一份裸 `read_bytes()` 就是下一次换机分叉的种子。
- **`tests/test_sprint_gate.py` 的 PATH 夹具用 `os.pathsep.join` 拼 Windows 盘符路径**：
  Linux 的 pathsep 是 `:`，`C:\Users\x\...` 被劈成 `C` 与 `\Users\x\...` 两段 ⇒
  `assert "C:\\some\\dir" in parts` 恒假。改为按平台给**同构**夹具
  （win32 用 Windows 路径，其余用 `/home/x/.../WindowsApps` + `/some/dir`），
  剔除判据（`WindowsApps` 子串）在两侧语义不变；相邻的另一条同款夹具一并修。

实测：`tests/knowledge/test_standards_provenance.py` + `tests/test_sprint_gate.py` 36 passed；
`python scripts/gen_standards_provenance.py --check` 绿；ruff / mypy（3 个改动文件）干净。
Linux 侧正确性由 CI 复验（本机无法构造 pathsep=`:` 的环境）。

### fix(report,deps): Excel 缺件提示指向了一个**从未声明过**的 `[excel]` extra

#60 核对文档事实时顺手实测了 `src/report/generator.py` 的 Excel 导出面，发现两件事：

- **提示不可执行**：`_export_excel` 的 ImportError 分支让用户
  `pip install 'fault-review-analyzer[excel]'`，而 `pyproject.toml` 的 extras 只有
  `clustering / dev / e2e / rules-watch`——**`[excel]` 从不存在**，且 openpyxl 一直是
  **核心依赖**（`pyproject.toml:65`）。照敲只会得到 `does not provide the extra 'excel'`：
  包没装上，用户也不知道该装什么。更隐蔽的是那条分支带 `# pragma: no cover`（缺件场景），
  **没有任何测试会因为名字拼错而变红** ⇒ 这类字符串以前无人核对。
  现改为点名真动作（`pip install openpyxl` / 重装本项目），并说明"能走到这里说明安装不完整"。
- **同类形态一次性上锁**：`tests/test_dependency_hygiene.py::TestExtraNamesInHintsAreDeclared`
  扫 `src/` 里"给用户看的 extra 名"，两种形态都覆盖——字面量 `fault-review-analyzer[<name>]`
  与**动态拼装**的 `extra=` 实参/带注解默认值（`optional_deps` 用 f-string 插值，只扫字面量
  会漏掉它）。非空性守卫在前：全仓 0 命中即判红，防止退化成恒绿空扫描。另加一条**方向性自证**
  （夹具文本证明 `[excel]` 这类编造名字确实会被抓）与一条正向锁（Excel 提示不得再出现 `[excel]`、
  必须点名 `pip install openpyxl`）。
- 同批清掉 `pyproject.toml` 里一处会随删除腐烂的注释：`[clustering]` 的理由原写
  "`src/analysis/clustering.py` 与 `src/clustering/analyzer.py` 直接 import sklearn"，前者已在
  #60 删除 ⇒ 改为只点名在产的调用点，并注明历史。

实测：`tests/test_dependency_hygiene.py` 36 passed；`tests/test_exception_wiring.py` +
`tests/feedback/test_gap_fixes_g10_g13.py` + `tests/report` 124 passed；
`mypy src/report/generator.py tests/test_dependency_hygiene.py` 干净；ruff 干净。

### chore(dead-code,#60): 零读者存量账 6 → 0——1 个接线、5 个删除，上限同时降到 0

`scripts/scan_zero_reader_assets.py` 的 `KNOWN_DEAD_MODULES` 里挂着 6 条"实现完整 + 测试齐全 +
`src/` 生产零引用"的模块，每条都靠 `__init__.py` 的 re-export 看起来像能力（#33 的同款藏法）。
本批逐条处置，判据是**当场复跑的 `git grep` 与调用点实测**，不是回忆：

- `src/utils/atomic_io.py` → **接线，没删**。它一直有 **13 处** `scripts/*.py` 真实调用，只是扫描器
  按口径只认 `src/` 读者，于是被记成"生产零引用"。现补进两处 src 调用点，选的都是
  **"重算要付钱"的缓存**：`src/analyzer/image_evidence.py::_save_evidence`（视觉模型读图结果）与
  `src/analysis/standards_matcher.py::_save_embedding_cache`（已付费 embedding 结果）——裸
  `write_text` 被中断留下的半截 JSON 会让下一次加载静默失败并**重跑全部付费调用**，正是这个模块
  的立模块动机。同时给 `atomic_write_json` 加 `indent=None`（紧凑单行）：embedding 缓存的体积由
  数字数组决定，`indent=2` 会把文件放大数倍——"体积"与"原子"必须是同一件事。
- `src/analysis/clustering.py` → **删除**。与在产的 `src/clustering/analyzer.py` 是同族重复实现
  （都产 `ClusterResult`），全仓读者只有 re-export。聚类能力唯一事实源现在是 `src.clustering`。
- `src/analysis/explainability.py` → **删除**。616 行 SHAP/plotly 归因，`src/` 内零读者且
  **没有任何 CLI/API 入口可达**；`shap`/`matplotlib` 本机与 CI 均未安装 ⇒ 恒走降级分支。
  同批删掉只服务于它的 `[explain]` extra 与两条 mypy override。**这是对 #44 路线 1 的改判**：
  当时选"保留 extra"的前提是"有真实调用点"，实测该前提不成立（判据命令见下）。
- `src/visualization/charts.py` → **删除**。9 个符号零读者；同目录 `cluster_scatter.py` 有 UI 读者、
  报告侧另有自己在用的 chart 数据面（`src/report/generator.py`）——两者恰好说明这条不是被漏接，是没人要。
- `src/security/input_validator.py` → **删除**。`7-10 位数字`/`10-200 字符`两条规则从未对着研发云
  真实格式核实过，硬接进配置校验只会造出新的误拒面。
- `src/security/token_manager.py` → **删除**。它需要"token 创建时间"，而本仓 token 只走
  `.env`/环境变量、从不记录落盘时间 ⇒ 没有真实调用方可接。

随删的 6 个测试文件与两处 re-export 一并清理（`src/analysis/__init__.py`、`src/security/__init__.py`
的 docstring 记下"为什么删"，避免下次有人照旧文档重建）。

账目与判据：

- `_MAX_KNOWN_DEAD_MODULES` 6 → **0**。以后新长大的零读者模块**只能当场处置**，不许往账上加数字。
- `tests/test_dependency_hygiene.py` 的"单任务链路不许拖进聚类依赖栈"探针重写：原先钉的是
  "`src/analysis/clustering.py` 不许 import hdbscan"，那个文件已删 ⇒ 判据会变空转。现改成
  **行为判据**（`import src.clustering` 之后 `sys.modules` 里不许出现 `hdbscan`，另加一条
  "真跑 `ClusterAnalyzer` 之后必须在"的反向锁），对未来的改动仍然判假。
- `tests/analysis/test_watchdog_extra_hint.py` 删掉 `TestG5GapRegistryIsNowBidirectional`：
  那条元锁去读 `tests/analysis/test_explainability_optional_deps.py`（本批已删）而 FileNotFoundError。
  **删的是宿主，不是判据**——同文件内的四条方向锁继续守同一契约，已在 docstring 里记明这次改判。
- 交付政策同步：`src/analysis/clustering.py` 从 `INTENTIONAL_DIFF` 移到 `MAINLINE_DELETED`
  （A1 双向，留在原处会因"条目回等失败"判红），5 个 src 模块 + 6 个测试文件逐条登记理由。
- 新增三处原子写测试（`tests/utils/test_atomic_io.py`、`tests/analyzer/test_image_evidence.py`、
  `tests/knowledge/test_standards_matcher.py`）：用注入"写一半再抛"的方式证明目标文件**仍是旧内容**。
  已用反证核对过——把同一注入打在裸 `write_text` 的目标上，旧内容确实被覆盖 ⇒ 这批测试不是恒真。
  ⚠️ 其中一条草稿写成 `assert ... or True`（恒真），已删。

判据命令：`python scripts/scan_zero_reader_assets.py`（打印 `存量账：0 / 上限 0` 并 exit 0）。

全量回归：`2642 passed, 2 skipped, 93 deselected`，覆盖率 **89.83%**（阈值 82）。

🔎 同批实测发现一条**扫描器盲区**（本批未处理，值得单独立项）：`src/security/prompt_guard.py`
是事实上的第 7 个零读者模块（5 个公开符号、17 个测试、只有 `src/security/__init__.py` re-export），
但它没进账——扫描器按 AST 名字 token 匹配读者，而 `validate`/`guard` 是全仓高频通用名，
于是被"假读者"判活。**零读者判据的可信度受名字常见度限制**这一点目前没有任何锁。

### fix(standards,#63): 规范库出处变成可判假的清单——条数下界不再是"盖住缩水的余量"

入库的 `data/standards/production/java_coding_standards.json` 有 **143** 条，而用
`scripts/parse_standards.py` 从**唯一登记的输入** `docs/规范库内容.txt` 重跑只得 **132** 条。
此前对这个事实的防护只有"条数下界 135"—— 余量正是病灶本身：**143→132 这种缩水落在 135 以上，
下界看不见，也没人说清那 11 条从哪来**（规范库是安全规则的下界，出处不可审计 = 下界不可审计）。

源 PDF（212 页）**未入库**且文本层严重交错（`4.1.1. J000128""` 这类，只有 id 可辨认），
"全自动重抽"做不到 ⇒ 走 AC4：把出处变成**入库的、可判假的清单**。

- `scripts/gen_standards_provenance.py`：逐条 provenance（可复现 / 字段漂移分 `whitespace`↔`text` /
  仅入库 / 可由登记输入推出但库里没有）。"仅入库"的每一条**强制要求一条登记理由**，缺理由即
  **拒绝写清单**（fail-closed：宁可拦人，不放一条说不清来源的规则进库）。三种模式：
  `--check`（清单==现实）、`--stability`（AC1 的"重跑两次 byte 一致"，真跑 `parse_standards.py`
  的 CLI 两遍以覆盖 `main()` 的序列化口径，不只是覆盖函数）、`--write`。脚本落在 `scripts/`
  且**不进 ruff exclude**（AC2）。
- 清单产物 `data/standards/production/standards_provenance.json` 入库。文件名**故意不匹配**
  `*_standards.json` —— 那个 glob 既是 `StandardsManager` 的运行时装载面也是测试取证面，
  匹配上就等于把一份审计产物当规则库装载。
- **实测事实（进清单，不进散文）**：11 条仅入库里 8 条的 id 只在未入库 PDF 的文本层可辨认、
  3 条（`J000129`/`J000131`/`J000134`）在登记输入和两份本机 PDF 里都找不到 ⇒ 来源**未定位**；
  132 条交集里 **116** 条字段漂移（`content` 112 / `title` 62，其中 **79** 条去掉全部空白仍不等，
  不是"多半只是空格"）；**8** 条入库规则的标题/正文带 PDF 页脚串（"版权所有"/"科技股份有限公司"，
  登记输入 0 命中）⇒ 入库那份出自更早的"直接吃 PDF 文本层"的管道，**不是**当前脚本的产物。
  security 那一份则相反：40 条全部可由登记输入复现且**零字段漂移**。
- 清单里**不许出现宿主状态**：曾记 `present_on_this_machine`（本机有没有那两份 PDF），它会让
  fresh checkout 上 `--check` 必然不等 ⇒ 把真门禁做成依赖开发机的假门禁
  （同 `NO_PROXY`、`core.hooksPath` 的教训）。现只记 `git_tracked`。
- 测试：`MIN_RULES` 135/35 → **实测 143/40**；`test_standards_data_contract.py` 里三个抄写常量
  （孤儿 id 集、143、132）改为"从清单取 + 当场重算核对"—— 三个数都由同一份文件抄写时，
  那个等式恒真、等于没判。`_git_ls_files` 的取证 pattern 收到 `*_standards.json`（新的审计
  产物不该进契约面）。
- 顺带把 `scripts/parse_standards.py` 移出 ruff exclude：它是这套安全规则下界的**唯一生成链路**，
  被排除等于"产出它的代码从不被静态检查"。移出后修 5 条 `E741`/`F841`，重跑产物 sha256 **逐字节不变**。

判据：`tests/knowledge/test_standards_provenance.py`（16 条，三组 —— ①清单与现实逐字节相等 /
条数账实相符 / 登记输入哈希与 `git_tracked` 相符 / 不含宿主状态字段；②`--stability` 与
in-process 双次序列化；③临时树里的红路径：孤儿没理由拒写、补理由即绿、库里无声删一条即红、
清单陈旧即红、缺登记输入判红而非 traceback、缺入库文件判红）。
**变异验证**：给入库清单尾部加一个换行 ⇒ 恰好 1 条测试红（陈旧能报，且不误伤别处）。

默认集合全量（2026-10-06，`pytest -q --cov=src`）：**2721 passed / 2 skipped /
93 deselected / 89.20%**。这批里唯一一条红本身就是"移出 exclude"的连带：
`tests/test_ruff_exclude_lock.py` 的等值断言要求删条目时把上限常量一起调小
（61 → 60），否则"只减不增"留出的余量会被慢慢吃掉。

### fix(scripts,gates,#58): `sync_xp_gate --check` 新增第四判——钩子体的 mypy 扫描面不得按变更文件跑

同一缺陷在 npm 包里有**两份实现，2026-10-01 只修了一份**：`githooks/adapters/python.sh` 早已
逐字对齐 CI 口径（`mypy src/` + `mypy scripts/`，由 `tests/test_gate_mypy_scope.py` 锁住），
而 `hooks/pre-commit` 里那条**并列分支**仍把"本次变更的每个 `.py`"喂给 mypy
（`PY_MYPY_FILES=$(echo "$CHANGED_FILES" | grep "\.py$")` → `mypy --ignore-missing-imports $PY_MYPY_FILES`），
扫描面因此含 `tests/` —— 而 `tests/` 从未被仓库声明进类型门禁面
（`pyproject [tool.mypy] exclude` 注释原文「CI 从不跑 `mypy tests/`」）。

**当场代价（2026-10-06，提交 #64 时实测）**：`❌ BLOCKED - MYPI TYPE ERRORS detected`，
5 条全是 `tests/` 里在 HEAD 上逐字存在的 `unused-ignore`（临时 worktree 复核确认非本批引入），
同一时刻 `mypy src/` 与 `mypy scripts/` 各自 exit 0 ⇒ 任何改到 `tests/**` 的提交都会被
一条 CI 从不执行的判据拦住。

按既定处置口径（**只改仓库面、不动全局层**）落仓库侧可判假的这一半：

- `scripts/sync_xp_gate.py::_mypy_scope_problems` 接进 `hook_body_problems()`，`--check` 现在
  同时判四件事（副本内容漂移 / 钩子目录不可达 / 覆盖率分支双向断言 / **mypy 扫描面**）。
  两种红：①mypy 消费"来自变更清单的变量"；②`mypy .`（本文件开头那条老缺陷的钩子体形态）。
  判据取**清单来路 + 变量命名形态**两个独立信号，而不是 npm 0.19.3 的确切字节 ——
  后者是单版本 canary，上游改个名就永久假绿。
- 不判红清单（第三向的意义所在）：委托给适配器的钩子、直接跑声明口径的钩子、
  没有 mypy 分支的钩子、只探测 `command -v mypy` 的钩子、参数走变量但目标仍是 `src/` 的钩子、
  变更清单只喂 `grep` 不喂 mypy 的钩子、只在注释里提到病灶写法的钩子。
  把合法委托也判红的检查，人的标准处置是给它加 `|| true` ⇒ 变成摆设。

判据：`tests/test_gate_mypy_scope.py::TestHookBodyMypyScope`（11 条：3 种红形态 + 7 种合法形态
反向 + 跨行赋值那条专门挣"命名信号"）+ `tests/scripts/test_sync_xp_gate.py::TestHookBodyMypyScopeEndToEnd`
（2 条端到端：`--check` 的退出码与输出）。全部用夹具文本构造，**不读宿主那份钩子**
（对着宿主文件写"它现在必须红"会造出依赖环境的假门禁，同 `NO_PROXY` 教训）。
变异验证：判据不接线 ⇒ 4 红；去掉"清单来路"信号 ⇒ 改名用例红；去掉"命名形态"信号 ⇒ 跨行用例红；
去掉 `mypy .` 断言 ⇒ 裸点用例红。本机实测 `--check` 现在对真实全局钩子报出这条新红（第 4 条）。

默认集合全量（2026-10-06，`pytest -q --cov=src`）：**2705 passed / 2 skipped / 89.20%**。

**遗留（上游侧，本批未做）**：钩子体那份真正的修复是让 mypy 分支复用适配器函数，
而 `hooks/pre-commit` 被 `xp-gate.json` 的 manifest 以 sha256 登记，手改会破坏完整性校验、
`setup-global`/升级还会覆盖回来 ⇒ 应提给 `@boyingliu01/xp-gate`。AC3（"产品决定把 `tests/`
纳入 mypy 面"）未选：那需要一次性清完测试域既有 error 并同步 CI type job，三处口径一致才算，
只让钩子更严正是本项要防的。

### fix(scripts,gates,#57): Phase 4 对齐证据不再接受"历史文件"——新增可判假的核对脚本并接进 Gate MS

上游 `xp-gate check-alignment` 在**没写出报告时也 `exit 0`**（`bin/xp-gate.js` 把
`runFullAlignment` 包在 `execSync` 里吞掉异常），"要求产出但没产出"与"通过"同外观；
而 Phase 4 转 completed 必需 `test-alignment-report.json` ⇒ 静默失败时门禁读的是
**上一轮的旧文件**。本仓留有一条活证据：`sprint-state.json` 记 sprint-20261003-43 的
Phase 4 = completed，磁盘上那份报告却是 2026-09-04、`head_commit=145fbf0…`。

AC1-3 的根因在 npm 包里（本机之外的面），本批只落**仓库侧可判假的这一半**：

- `scripts/check_alignment_evidence.py`：缺文件 / 非 JSON / `head_commit` 为 `unknown`
  或不在当前提交线上 / `spec_hash` 与现算规范不符 / `alignment_status != PASS`
  **一律红**（#45 AC2 同口径：未知状态当红），每条红都点名下一步（重跑生成脚本）。
  判"新不新"用**祖先关系**而不是 `head_commit == HEAD`：严格相等会让 Phase 4 之后的正常
  提交全部推不动 ⇒ 把真门禁做成恒红门禁；"证据属于哪一轮"改由 `spec_hash` 判。
- `githooks/sprint-gate.sh` 加 Check 4：仅在声称 ≥4 个 phase completed 时核对，
  报警**暂不阻断**（翻红的决定要同时裁定历史 sprint 的旧证据怎么办，记在 #57）。
  核对脚本本身缺失时也出声——静默跳过就是 #57 的原病灶。
- 顺带用掉一处 `SPRINT_STATUS`（提取了却从不使用，shellcheck SC2034；`.xp-gate/lint-baseline.json`
  是空基线，所以只要 stage 这个 .sh 就必须是 0 条）。

判据：`tests/scripts/test_check_alignment_evidence.py`（12 条，含"证据在先、HEAD 在后
仍算新鲜"的反向判据与 CLI 双向退出码）+ `tests/test_sprint_gate.py::TestPhase4AlignmentEvidence`
（4 条：无证据必报警且给出重跑命令、新鲜证据不报警、未到 Phase 4 不产生噪音、脚本缺失也报警）。
变异验证：删掉 Check 4 ⇒ 这 4 条红。临时仓库夹具沿用 #54 的 `GIT_CONFIG_GLOBAL` 隔离。

默认集合全量（2026-10-06，`pytest -q --cov=src`）：**2692 passed / 2 skipped / 89.20%**；
`shellcheck -x githooks/sprint-gate.sh` 0 条（`.xp-gate/lint-baseline.json` 是空基线，
stage 这个 .sh 就必须是 0）。

### fix(feedback,#61): `pattern_id` 语义定为内容指纹——此前每次 uuid4() 让它无法作复发跟踪主键

`src/feedback/models.py` 的 `pattern_id` 原本是 `default_factory=lambda: str(uuid.uuid4())`，
字段名叫"模式标识"、行为却是"实例标识"——**能骗人的字段**（与 #28 已删的 `llm.provider`
同族）。#38 当时只把 `name` 改成内容派生，并在注释里点破了"id 同样不能作跟踪键"，却没动它。

真实后果：`GET /recurrences` 每次调用都现场重算（`routes/feedback.py:191`），同一族故障
每请求拿一个新 id ⇒ 面板/告警按 id 去重必然把一族散成 N 条，跨批次跟踪（#51）以它为 join
键必然失效。

处置（AC1 选"模式指纹"，非改名）：新增 `pattern_fingerprint(task_ids)` = **排序后**成员集合
的 SHA-256 前 12 位，`pattern_id` 默认留空、由 `model_validator(mode="after")` 补齐（调用方
显式给值不覆盖）；`RecurrenceDetector._pattern_name` 改为复用同一函数，删掉它自带的那份
`hashlib` 计算——id 与 name 从此同一个来源，`name == f"复发模式 #{pattern_id}"`。
成员集合是同一性：与输入顺序无关（#38 的顺序不变性锁继续成立），加一个成员即换指纹。

判据（`tests/feedback/test_pattern_id_fingerprint.py`，10 条，双向）：同族两次构造必同值、
成员顺序不影响、成员集合不同必不同值、形态必须是 12 位十六进制（uuid 是 36 位带连字符）、
显式 id 不被覆盖、跨 detector 实例/跨顺序一致、name 与 id 同后缀，外加一条文本锁
"检测器内不得再出现 hashlib/sha256"。变异验证：把默认值改回 uuid4 ⇒ 6 条判据红。

默认集合全量（2026-10-06，`pytest -q --cov=src`）：**2676 passed / 2 skipped / 89.20%**。

### fix(report,#64): 单故障报告两处"缺失与空外观一致"——同名根因标题重复 + 规范匹配为空时整节消失

真实链路实测（任务 `11748712`，2026-10-05）暴露渲染层两处：

- **A**：`{% for cause in root_causes %}### {{ cause.cause_type }}` 每条根因各起一个标题，
  同一类别两根因 ⇒ 两个一模一样的 `###`（Markdown/HTML 的目录与侧边导航按标题生成，同名锚点
  互相覆盖；读者会误读成两类根因）。现按 `cause_type` 分组渲染，同类别一个标题。
  **分组放在 Python 侧**（`group_root_causes`）：实测否决了模板里直接 `| groupby('cause_type')`
  ——jinja 的 `groupby` 内部先 `sorted()`，`测试遗漏`(U+6D4B) 会排到 `设计遗漏`(U+8BBE) 前面，
  把模型给出的排序悄悄换成 Unicode 码点序。
- **B**：`{% if standard_matches %}` 让空结果**整节消失**，于是"向量召回确实无相关规范""结论
  不足以构成查询""关键词降级恒空"（#56）三种状态在报告里长得一模一样。#56 已在数据层用
  `match_mode` 分开，渲染层却把它抹平。现在 `match_mode` 一路带到载荷，只要匹配跑过该节必须在，
  并按成因说明"这个空是怎么来的"。

实现面：`StandardsHandler.match()` 返回 `(条款, match_mode)`（此前只回条款，模式在 handler
里被丢掉）；`PipelineResult.standards_match_mode` → `rerender_result_report` →
`_generate_report` → `ReportHandler.generate_report` → `build_single_report_payload`
→ 两份模板 + 两份内联兜底常量；`_ANALYSIS_FIELDS`（缓存重渲染）与 `_CONCLUSION_FIELDS`
（异步作业结论）各补一个键，否则真实产物仍拿不到成因。

措辞单点：新增 `src/report/standards_wording.py`。四份渲染面只渲染 `standards_match_note`
变量，不各抄一份文案（同 #34/#49 的单一事实源口径）；`report` 侧不 import 匹配器，避免把
numpy/embedding 绑进离线的 `report generate`，模式清单改由**文本锁**核对（漏登记即红）。

判据（`tests/report/test_single_report_quality.py` 等，全部双向）：
- 同类别两根因 ⇒ 标题恰好 1 个、两条描述都在、首次出现顺序不变（含分组函数的直接断言）；
- `keyword_degraded_no_match` 与 `no_candidates` 的空**读起来必须不同**；两者与"整节消失"也不同；
- `match_mode=None`（开关关闭 / 老缓存）仍不渲染该节 —— 不许凭空造一条"没匹配到"的假结论；
- 向后兼容面：只给条款不给成因的老调用点（老缓存）仍必须渲染出条款，不因新判据被吞；
- 变异验证：删掉 `pipeline.py` 的传参行、删掉 `_ANALYSIS_FIELDS` 的键，两条锁分别变红。

真实产物复验（`analyze single 11748712 --no-llm`，2026-10-06）：报告出现"## 规范匹配"节，
说明为"本次仅有向量相似度召回、未经 LLM 精排 … 本次召回的候选没有达到相似度阈值（0.55），
故本节无条款——这是判定结果，不是没能力判定。"

默认集合全量（2026-10-06，`pytest -q --cov=src`）：**2666 passed / 2 skipped / 89.19%**。


### fix(tests,#59): e2e 面此前**结构上跑不到**——根 conftest 把云凭据从每条用例抹掉

真实验收（内网 + 有效 `DEVCLOUD_TOKEN`）跑 `run_e2e_tests.py --cli`，9 failed 全部是
`503 CloudConfigInvalid`、`required_env=[API_BASE_URL, DEVCLOUD_TOKEN]`。查穿的根因不是
门禁写错，而是 `tests/conftest.py` 的 autouse `_isolate_config_env` 对**每一个**测试
（含 e2e）删掉全部配置环境变量，而 `tests/e2e/conftest.py` 只看 `os.getenv` 决定跳过
⇒ #27 的 fail-closed 云门禁在 e2e 里永远看到"没配凭据"。整条 API e2e 面因此**必然全红**，
与网络、令牌有效性无关——也就是"改了 `src/api/` 必须联网验收"这条规定实际上无法执行。

- `tests/conftest.py`：autouse 清理对带 `e2e` 标记的用例**豁免**（e2e 的定义就是打真环境）；
  另新增可显式索取的 `clean_config_env` fixture（环境变量清单仍只有 `_CONFIG_ENV_VARS` 一份）。
- 反向锁 `tests/test_e2e_env_exemption.py`（嵌套真跑 pytest，不用桩）：带标记必须看得到凭据、
  **摘掉标记必须看不到**。只锁前一边等于把"单元测试与宿主环境无关"这条更重要的隔离扔掉。
- 豁免之后暴露出**三处本来靠"全局抹掉"蒙对的用例**（这才是这次的真收获）：
  - `tests/e2e/api/test_user_workflows.py` 的 fixture 只覆盖了 `get_config_manager`，
    而 #27 之后 `/analyze`、`/analyze/batch` 吃的是 `get_cloud_config_manager`
    ⇒ 覆盖**等于没覆盖**，5 条工作流用例静默打到真实研发云（假单号 70001 必然不存在）。
    这是 #27 落地时没被任何离线判据发现的接缝破坏，现已两档都覆盖。
  - `tests/e2e/cli/test_cli_workflow.py` 两条 `*_without_credentials_prints_checklist`
    的**前提**是"缺凭据"，此前由宿主抹掉环境代为成立 ⇒ 改为显式 `clean_config_env`。
  - `config set api.timeout 0` 的越界拒绝被 `.env` 的 `API_TIMEOUT=30` 顶掉（env 覆盖赢过
    文件值），同因同治。
- **把这类接缝破坏变成可判假**：`tests/api/test_config_gate.py::TestOverrideSurfaceTracksTiering`
  锁"配置依赖清单 ↔ 消费者覆盖面"两侧同步（依赖清单从 `src/api/dependencies.py` 当场枚举，
  不写死）。已验证它**不是摆设**：把 fixture 退回"只覆盖一档"的历史形状，判据立刻报出
  缺 `get_cloud_config_manager`——这正是 #27 落地时任何离线判据都看不见的那一刀。
- **实测结果**：`--cli` **74 passed / 0 failed**（含真端点 `test_token_verification`、
  `test_fetch_real_task`、`test_full_pipeline_smoke`）；`--pipeline` **58 passed / 0 failed**；
  全量回归 **2638 passed / 2 skipped / 89.17%**。
- 业务信封判定在真端点上复验通过：失败形态 `code=ZCM-AGILE-TASK-00002` + `data=null`
  → 正确分类为 `NotFoundError`（`_unwrap_envelope:387` 现场日志），成功形态仍是 `code=9999`。

### test(gates): #54 的"随机 flaky"真因是宿主 PATH，`tests/test_sprint_gate.py` 现在自洽

基线实测（本批开工第一次全量）：`2630 passed / 3 failed`，三条红**全部**在
`tests/test_sprint_gate.py`，且**单独连跑 20 次每次同样这三条红**——与 issue #54 记的
"4 跑 3 绿 1 红、失败名随机"不是同一形态，于是把机理查穿了：

- 判据来源：`githooks/sprint-gate.sh:21-31` 开局探测可用的 `python3`/`python`，
  探不到就 `❌ Gate MS: working python/python3 not found in PATH.` 并 `exit 1`。
- 测试用 `os.environ` 起子进程 ⇒ 结论取决于**这次怎么启动 pytest**：未激活 venv 时
  三条断言 `returncode == 0` 的用例必红（本批即此形态，失败集合因此是确定的）。
- 第二条宿主因素：Windows「应用执行别名」目录里的 `python.exe`/`python3.exe` 是
  **指向 Store 的存根**，`--version` 能否探到它取决于 PATH 顺序 ⇒ 换一种启动方式就换
  一批失败用例，看起来才像"名字随机的 flaky"。
- 处置（**只改测试面，不动门禁行为**）：`_clean_git_env()` 在原有 `GIT_*` / 全局 gitconfig
  隔离之外新增 **PATH 隔离**——把测试解释器目录**置顶**（追加无效：`python3` 仍会先命中
  Store 存根），并按"该目录里有没有 `python.exe`/`python3.exe`"剔除存根目录，
  **不写死目录名**（写死就变成一条只在本机成立的假设）。
- 反向判据 `test_gate_blocks_by_naming_missing_python`（#54 AC3）：注入"PATH 上无任何
  python"的污染 ⇒ 必须**确定地**红且输出点名原因；组不出该环境则 `skip`，不给假绿。
  这条的价值在于：下次再看到这类红，能一眼分辨"宿主没解释器"与"测试真抖动"。
- 另加两条纯函数锁（置顶、剔存根、不误删无关目录），以及"宿主 PATH 三种形态下环境构造
  结果同构"的变体锁。
- **验收**：同一文件连跑 **20 次全绿**（16 passed × 20），另跑一次把 `WindowsApps`
  置于 PATH 首位的变体同样全绿。

### docs: CLAUDE.md 的缓存路径是错的，按文档查缓存会得出"缓存是空的"

跑真实验收链路时踩到：CLAUDE.md「Data Storage」写 `./data/cache.db`，而代码默认值
（`src/config/models.py:147`）与实际生效路径都是 **`./data/cache/cache.db`**。
实测两者是两个不同的文件：字面路径下 12 KB / **0 条任务**，真库 60 MB / 11 条。

后果不是"文档不够准"而是**会把人引向错误结论**——照文档去核对缓存的人会看到空库，
进而以为整条链路没取到数据。已改为指向 `config.cache.db_path` 这个唯一事实源，
并保留一条"别信文档里的字面路径"的提醒（同 `AGENTS.md` 对易漂移计数的一贯口径）。

### fix: 未关联代码分支的单号会让整次 fetch 白做（可选子资源掀翻主流程）

跑真实验收链路时实测发现：`fetch single 11748712` / `11743724` **直接报错退出**，而
`11745664` 正常。三个单号的差别只是"有没有关联代码分支"。

- 病灶：研发云对未关联代码分支的单号返回业务失败信封 `code=ZCM-AGILE-TASK-BRANCH-00004`
  （msg「单号[…]还未关联代码分支！」）。`_classify_business_failure` 的 not_found/auth 关键词
  都不命中 ⇒ 回落到裸 `APIError`，而 `get_full_task()` 给"代码变更"这个**可选子资源**准备的
  降级元组是 `(NotFoundError, APIConnectionError, ServerError)`——**不含 `APIError`**。
- 后果：任务主体数据此刻**已经取到了**（实测 `get_task(11748712)` 单独成功、仅 `get_commits`
  抛错），却因一个可选输入缺失而整次 fetch 抛异常退出。样本里 3 个单号有 2 个中招——
  "大部分故障单都取不到"这种误判就是这么来的。
- 修法：只认"**未关联代码分支**"这一种业务态（新增 `_is_no_linked_code_branch()`，按业务码前缀
  `ZCM-AGILE-TASK-BRANCH` / 文案「还未关联代码分支」识别），其余一律向上抛；命中则记 info 后按
  "无代码变更"继续。报告面自然退化为"无 diff 版"（实测仍产出完整根因分析与建议，且会写
  「修复前…证据不足，待确认」而不是编造代码证据）。
  ⚠️ **第一版写成裸 `except APIError`，是错的并已自纠**：`APIError` 是本模块异常体系的**基类**
  （NotFound/Authentication/RateLimit/Server/Connection 全都继承它，实测）⇒ 裸 catch 会把
  "令牌过期""被限流"一并吞成"这个单没有代码变更"，运维永远不知道该重新登录——正是本仓反复
  定性的"失败伪装成成功"。故改为按具体业务态识别。
- 判据：`tests/test_api_client.py`
  - `test_get_full_task_commits_business_error_degrades_not_aborts`（喂真实形态的业务码信封，
    断言任务照常返回且 `development is None`；修复前必红）
  - `test_get_full_task_does_not_swallow_other_errors[authentication/rate_limit/unrelated_api_error]`
    **反向锁**：这三类必须照旧抛出。**变异验证**：把谓词删掉退回裸 `except APIError` ⇒ 三条立刻变红，
    即这条锁真能拦住我自己第一版的写法（不是装饰性断言）。
  - `test_is_no_linked_code_branch_matches_only_that_state`：判据函数自身可判假（认码、认文案、
    大小写不敏感，且五个无关文本必须不认）。

**按 Delphi 评审修订**（本批共识 **1/2 → 3/3**，2 轮）：
- ✅ **F1（High）采纳**：谓词原用裸子串 `"ZCM-AGILE-TASK-BRANCH" in text.upper()`——异常文本里若
  碰巧出现该字样（同族标识符、文档引用、堆栈路径），会被误判成"未关联代码分支"而**静默降级**，
  比不修更糟。改为锚定完整码形态 `(?<![A-Z0-9_])ZCM-AGILE-TASK-BRANCH-\d+(?![A-Z0-9_-])`。
  判据 `test_is_no_linked_code_branch_does_not_overmatch_substrings`；**变异验证**：退回裸子串 ⇒ 立刻 RED。
- ⏸️ **F2（Medium）记录不改**：CJK 兜底文案「还未关联代码分支」仍是子串匹配，文案改字即失效。
  但**失效方向是向上抛**（安全侧：该单报错、可复现可排查），比误判降级的代价低，故保留并显式注释。
- ⚠️ 第 1 轮 architecture 专家因 `finish_reason=length` 输出被截断（记为 ERROR、不计票），
  第 2 轮正常给出 APPROVED——计票只取有效票，未把截断当反对也未当赞成。

### feat/fix: #48 规范库随 wheel 分发 + #56 关键词降级不再谎称已匹配 + #62 温度越界警告（用户裁定三项）

用户在"剩余需决策项"上一并裁定方案，本批落地三条：

- **feat #48（方案 A）**：`packages = ["src"]` 曾意味着 **wheel 里没有 `data/`** ⇒ 外部团队
  `pip install` 完按包位置推出的 `<site-packages>/data/standards` 必然不存在，规范匹配整块
  **静默为空**（只一行 WARNING）。现把两份 production `*_standards.json` 用 hatchling
  `force-include` 打进 `src/data/standards/production/`，`.gitignore` 逐层放开祖先目录让这两份
  可入库（`cache.db` / `mock` 仍忽略），并把 `security_standards.json` 一并纳入跟踪。
  `_get_default_data_dir()` 新增"包内路径"候选。**实测**：仓库外装的纯 wheel venv 里
  `StandardsManager().rule_count == 183`、`data_dir` 落在 `site-packages/src/data/...`。
  判据：`tests/knowledge/test_standards_packaging.py`（跟踪面精准性 + wheel 内容 + 安装态回落）。
- **fix #56（方案②）**：`SIMILARITY_THRESHOLD=0.55` 在关键词路径结构性不可达（实测上限 0.0833），
  旧行为是**恒返回空 matches 却报 `keyword_only`**，调用方无法区分"跑过但没匹配到"与"确实无相关规范"。
  现滤光后报显式降级态 `keyword_degraded_no_match`；`review_entry.py` 的提示语从谎称"仍会有值"
  改为明说"实际恒为空、不得据此断定不违反规范"。阈值本身未动（属产品语义，与 #38 合并裁定的选项保留）。
  判据：`test_standards_matcher.py`（三处断言改正向 + "零候选 vs 降级滤光"必须可区分）。
- **fix #62（方案 B）**：文档写"temperature 必须 < 0.2"而代码只卡 `[0,1]`——与已删的 `llm.provider`
  （#28）同族的"能骗人的配置面"。保留 `[0,1]` **不阻断**既有部署，但 `LLMConfig`/`ReviewerConfig`
  validator 对 `>= 0.2` 发 `UserWarning`（用 `warnings` 不用 loguru，遵守 #35）。AGENTS.md 措辞由
  "必须"降为"建议"。判据：`tests/config/test_temperature_warning.py`（越界必警告 / 默认值必静默 /
  `[0,1]` 外仍报错，双向）。

**按 Delphi 评审收紧测试**（本批共识 **3/3，1 轮**）：
- ✅ **F1**：`test_standards_packaging.py` 的回落测试在 editable 安装下恒命中 candidate #1、从不执行
  candidate #2 ⇒ 用 monkeypatch 把 `manager.__file__` 指向假布局，按四象限隔离驱动两条分支，拆成
  "仓库根优先" + "仓库根缺失时回落包内"两条，candidate #2 现被真实执行。
- ✅ **A2**：wheel fixture 原对"`build` 在场却构建失败"打 skip（会伪装打包回归为"没验到"）⇒ 改为只有
  工具缺失才 skip，构建失败一律判红并附 stderr。
- ✅ **A3**：`test_security_json_tracking_state_is_recorded` 的 skip 文案与已收紧契约不符 ⇒ 指明
  "缺失的判红在 packaging 测试"。

### fix: #55 解析器哨兵缺陷 + #54 sprint-gate 测试的共享状态隔离（两处"未知与成功同外观"）

- **fix(scripts) #55**: `parse_security_standards` 用 `start_idx = 0` **同时**充当"初值"与
  "未找到" ⇒ 安全章节标记**恰好落在下标 0** 时，被 `if start_idx == 0:` 回退分支当成没找到，
  **整章静默解析成 0 条**（返回结构合法、不报错），与 #7/#45 同族。现哨兵改 `None`（定义域之外）。
  当前产线不受影响（真实源文本该标记在第 5219 行），属"输入边界一变即静默丢整章"的地雷。
  判据：`test_security_marker_at_line_zero_is_lost` 从"钉住现状"改为**正向断言**（修复前必红）。
- **test #54**: `test_sprint_gate.py` 的真 flaky（随机换名失败）最可能通道是 git 子进程会读
  **宿主全局配置** `~/.gitconfig`（随机器而变 ⇒ 症状正是"这次绿那次红"）。
  `_clean_git_env()` 现设 `GIT_CONFIG_NOSYSTEM=1` + `GIT_CONFIG_GLOBAL=os.devnull` 做 hermetic 隔离。
  ⚠️ **诚实登记**：本机连跑 5 次全绿、**未能复现原 flaky**，故本条是"**关闭最可能的共享状态
  通道**"而非"已证实根因"；反向判据已实测成立——植入敌意全局配置（`core.hooksPath=/nonexistent/hooks`）
  时，旧 env 读到它、新 env 读到空（`.delphi-work/probe_git_isolate.py`）。

**按 Delphi 评审修订**（本批 **1/3 → 3/3**，2 轮）：

- ✅ **采纳 A1**：`GIT_CONFIG_GLOBAL` 原指 `os.devnull` —— Windows 下它是设备名 `'nul'`，
  git 各版本对"把设备名当配置文件读"的处理不保证一致。本机 git 2.54 实测可用，但
  **"本机可用"≠"跨平台可用"** ⇒ 改指一个**真实存在的空文件**。
- ✅ **采纳 F2**：把"这是一条脆弱的**外部**依赖"显式登记进代码注释 —— 研发云 OpenAPI 对 `code`
  零语义（实测 621 个 `ResponseMessage*` 信封 schema，无一定义 enum），故该集合**无契约可依据、
  只有观测**；对方若改掉 `9999`，会以**完全相同的症状**再次静默失效。复验判据写成命令
  （跑真端点），并注明 **CI 绿不代表它仍成立**（CI 五个 job 全是 `-m "not e2e"`，见 #59）。
- ❌ **否证 A3**（称回退分支缺 `break` ⇒ 多次命中时最后一次赢）：**实测第 194 行就有 `break`**，
  两个循环都是首次命中即停。未改。
- ❌ **否证 A2**（称缺"`ZCM-AGILE-TASK-00002` 仍须被拒"的反向测试）：`TASK_NOT_FOUND_ENVELOPE`
  已被 3 条既有测试用于断言拒绝，另有 `TestFailureCodeBeatsPresenceOfData`。判据早已存在。
- ⏸️ **F1 记录不改**：主张"标记存在但位置语义不对时仍可能抓到垃圾内容"。观察成立，但它要的是
  **另一件事**（校验标记的结构有效性），既超出 #55 的哨兵缺陷范围，也无语料可判定何为"有效标记"；
  现由 `test_real_source_places_security_marker_off_line_zero` 钉住承重事实。

### fix(api): 真实研发云成功码是 `9999`，不是猜的 `0` —— e2e 真端点必现

e2e（真实 `DEVCLOUD_TOKEN` + 真端点）**2 failed / 50 passed**，真因是一条**锁面测试测不到、
只有跑真端点才暴露**的缺陷：

研发云 `work-item/{taskNo}/detail` **成功响应**返回 `code="9999"` + `msg="Operation success!"`
+ `data` 有真实数据；**失败响应**返回 `code="ZCM-AGILE-TASK-00002"` 等 + `data=null`。
而 `_ENVELOPE_SUCCESS_CODES = {"0","200","0000","00000"}` 里的 `"0"` 是**猜的**（#50 用合成信封
造的假象），真实研发云用 **`9999`** ⇒ 真实成功被 `_unwrap_envelope` 误判成业务失败，
一个任务都取不到。

- **不是研发云 API 的 bug**：接口文档（swagger）对 `code` 只定义 `type: string`、**没有枚举语义**，
  接口是沉默的；实测 3 个真实单号一致返回 `9999`+成功，是稳定行为，不是偶发。
- **是我们代码的错误假设**：成功码集合来自合成测试的"合理猜测"，没有一次真端点取证。
- 修复：成功码集合加 `"9999"`，并**实测取证**（不是猜）；保留 `"0"/"200"/"0000"/"00000"`
  兼容其它端点与合成测试。
- 新增回归判据：`REAL_SUCCESS_ENVELOPE`（真实研发云形状）→ `_request` 必须放行。
- **验证**：单测 83 passed；e2e CLI+pipeline **52 passed / 0 failed**（真实 token）。

⚠️ 这正是 #59（改过 `src/api/` 必须跑真端点）要抓的类：本地 2603 条锁面测试全绿
**根本测不到**它，因为合成信封从没出现过 `9999`。

### v0.5.0 发版后修 CI 三红：两条"只在本机绿、fresh checkout 红"的判据

推送 v0.5.0 后 CI 全红（test 3.10/3.11/3.12 各 4 failed + Secret Scanning 1 failed），
而**本地全量 2597 passed 一条都没抓到** —— 三处病灶都依赖"本机工作区有我文件、CI 没有"。

- **fix(tests)**: 契约测试要求了一份**仓库里根本没有的文件**。`data/` 被 `.gitignore:51`
  覆盖，`security_standards.json` **从未入库**（该文件自己的 docstring 就写着这件事，属 #48），
  而下界被写死成两份之和（170/183）⇒ fresh checkout 只有 java 一份（135 条）恒红，
  且报错措辞指向"装载链路没读库文件"——与真因毫无关系。
  ⚠️ 更值得记的是**自相矛盾**：同一文件 docstring 已声明 security 那份"只断言
  『若在工作区存在则必须满足契约』"，但实现是硬 `>= 2`。**注释是对的，断言是错的。**
  现下界按"当前存在哪几份"求和 + 保留非空守卫；`test_production_files_exist` 按
  已声明的口径分开判（入库那份用 `git ls-files` 判必须存在，未跟踪那份若存在必须被契约覆盖）。
- **fix(ci)**: 交付政策清单的**陈旧记账**——`EXCLUDE_FILES` 里的
  `.code-walkthrough-result.json` 被移出版本库后，该清单"条目必须在 git 索引里"的锁当场判红。
  ⚠️ 这是**同一条教训在本仓第三次复发**（"按工作区残留判存在性 ⇒ 本机绿、CI 红"）。
- **fix(ci)**: detect-secrets **基线比它守护的文件旧**。基线最后更新 2026-10-02，
  被判红的测试文件由 2026-10-03 的 v0.5.0 提交新增。8 处 finding **逐条人工核对全是
  测试占位符**（形如 `"test-key-not-real"`、`api_key=` 后接短占位值、赋值给 password 的
  合成强口令串 …），
  重生成后 79 findings / 46 files，非测试文件的 16 条全是环境变量**名字面量**
  （`"LLM_API_KEY"`）与文档占位符。**独立交叉验证**：gitleaks 8.30.1 全历史
  254 commits / 22.75 MB → no leaks found / exit 0。
  ⚠️ 本条**更正了我自己的一个误判**：我此前把该红归因于 #46 的 detect-secrets 版本差异，
  实测本机 `--check` 同样 exit 1 ⇒ 真因是基线陈旧，与版本无关。

### 按 Delphi 两轮评审（两轮均 0/3 → 3/3）重构上述判据

- **三位专家各自独立**指出 `MIN_RULES` 被抄成两份（我一边写"唯一事实源"一边抄了一份）
  ⇒ 抽出 `tests/knowledge/standards_fixtures.py` 作唯一事实源，实测全目录只剩 1 处定义。
- 非空守卫用 `assert`，**实测在 `python -O` 下被整条剥离**、下界退化成 0
  ⇒ 改用 `pytest.fail`（实测 `-O` 下仍能 FIRED）。
- 存在性判据"近乎同义反复"（与 `present` 同源 glob）⇒ 改为断言它进了取证的 fixture。
- 台账改为**点名**入库那份，而非"随便有一份 tracked 就算过"。
- 一条意见被**实测否证**（担心下界随环境变化 ⇒ 但三种替代方案都在某个方向静默）
  ⇒ 不改代码，把权衡写进 docstring 诚实登记。

**三种环境条件都验过**：两份都在 66 passed／藏掉未跟踪那份（= CI）66 passed／
两份都藏掉 ⇒ 守卫报错（非静默绿）。**反向变异**：java 砍到 3 条 ⇒ 17 failed；
security 砍到 2 条 ⇒ 2 failed。全量 **2597 passed / 0 failed / 89.17% / exit 0**。

**可复现判据**：藏掉未跟踪文件后 `pytest tests/knowledge/` 必须仍全绿 ——
任何依赖"工作区恰好有我 gitignored 文件"的测试都该用它自查。

### 修 3.10 兼容回归：`tomllib` 缺陷的**全部**实例（5 文件 / 8 处）

CI `test (3.10)` 报 `ModuleNotFoundError: No module named 'tomllib'`。`tomllib` 是
**3.11+** 标准库而本仓最低支持 3.10，本仓此前已就此定案（`5d6a919`），但 v0.5.0 新增的
测试文件又踩了同一个坑，且存在**三种形态**，后果各不同：

| 形态 | 3.10 上的后果 |
|---|---|
| 模块头 `import tomllib` | 整文件**收集期报错**（pytest 报 collection error） |
| 模块头 `pytest.importorskip("tomllib")` | 整文件**静默消失**（skip 算绿 ⇒ 锁在最需要它的版本上不存在） |
| **函数内 `import tomllib`** | 文件照常收集，但**该条用例失败**（最隐蔽：同文件其它用例照常绿） |

现全部改为**函数内** `pytest.importorskip`（唯一正确形态）。⚠️ 中途我只修了自己引入的
2 个文件就推了，CI 复跑**仍红 4 条** —— 教训是"修完这个缺陷类"必须**先按形态全仓枚举**
（`import tomllib` 全仓 8 处命中），而不是修完眼前几处就当作完事，否则白跑一整轮 CI。
`test_skill_docs_sync.py` 的类级 `importorskip` 经实测确认成立（整类都依赖 `tomllib`），保留。

**双向证据**（探针 `.delphi-work/probe_py310.py` 覆盖全部 5 文件）：修好后
**41 passed / 20 skipped / 0 errors**；反向变异任一文件回函数内 `import tomllib` ⇒
**1 failed**（与 CI 同形态）。

⚠️ 探针本身第一版是**假的**，值得记：patch `builtins.__import__` 屏蔽 `tomllib` 报
**16 passed**，看似"3.10 没问题"，实则什么都没测 —— `pytest.importorskip` 走
`importlib.import_module` 即 `sys.meta_path`，**绕过 `__import__`**。改用 MetaPathFinder
才生效；且必须避开 pytest 自己读 `pyproject.toml` 的时机（从进程启动就屏蔽会让 pytest 崩）。
**"我复现了 CI 的失败"与"我的复现真的能失败"是两件事**，故每版探针都做反向变异自证。

### 修 `--version` 单独调用失效 + 版本三处漂移

发版核对实测发现"版本"这一个事实上有**两个独立**缺陷：

- **`fault-analyzer --version` 单独调用一律 exit 2（"Missing command"）**：`@app.callback()`
  少了 `invoke_without_command=True` ⇒ `--help` 里宣传了该选项，但它单独用**永远不可用**
  （只有 `--version cache` 这种带子命令的写法生效）。此前无人发现，是因为既有用法都是
  `--help` 或带子命令，**没有任何测试单独调用过它**。
- **同一个版本三个读数**：`pyproject.toml` = 0.5.0、`src/__init__.py` 硬编码 = 0.1.0
  （`--version` 实际打印的）、editable 安装的 dist 元数据 = 0.4.0。即 v0.5.0 发行版
  `--version` 报 0.1.0。形态与 `fail_under` 双写漂移同族。现 `__version__` 运行时从
  **已安装元数据**解析（唯一事实源），未安装时回落常量并由测试钉住与 `pyproject` 同值。
  ⚠️ 本仓**没有** `scripts/sync-version.cjs`（Gate 0 提示里提到它，但文件不存在），
  "跑同步脚本消分歧"走不通，只能让读取端指向唯一事实源。

新增 `tests/test_version_consistency.py`（4 条），其中 `--version` 那条**必须写成"单独调用"**
—— 写成"带个子命令"正好绕开缺陷 1。

**按 Delphi 评审去掉回落常量（第二轮）**：初版用硬编码常量 `_FALLBACK_VERSION` 兜底，
feasibility 专家指出那等于**把双写漂移请回来**（改 `pyproject` 漏改常量 ⇒ 未安装环境报旧版本）；
"加测试钉住常量"只让漂移可检、没消除它。现未安装时**就地解析 `pyproject.toml`**，
⇒ 两条取值路径**都不含第二个版本字面量**，漂移在结构上不可能发生。判据随之改强为
"`src/__init__.py` 的代码里不许出现任何版本字面量"（哨兵 `0.0.0+unknown` 豁免），
**反向变异**：改回硬编码 `0.9.9` ⇒ 当场红。哨兵值刻意"明显不是正常版本"，避免被误读成事实。

两条评审意见的实测处置（均写进代码 docstring）：**F2「路径假设」**已在代码覆盖
（`except OSError` ⇒ 落哨兵值，不影响 `import src`）；**F1「正则非完整 TOML 解析器」**
观察正确但结论不成立 —— 实测内联表形态下正则返回 `None` ⇒ 落哨兵值，
即**失败时响亮地失败、不给错版本**；改用 `tomllib` 会让 3.10 上整包不可导入，
引 `tomli` 则是为读一个版本号给运行时加依赖，两条都更差。
⚠️ 另记一条自查教训：做过反向变异后 **必须清 `__pycache__` 再读结论** ——
我曾因陈旧 `.pyc` 误以为出现了新缺陷（实为变异残留的 0.1.0）。

### 修"无参帮助"断言：它测的是 rich 渲染，故本机绿、CI 红

CI 三 job 全红的真凶是上一笔**新加的断言**（`无参帮助里应仍列出 --version`）：
`--help` 面板由 rich 渲染，而 **rich 按终端宽度裁剪** —— 实测 20 列时 Options 面板被压成
`-…  …`，字面量 `--version` 根本不在输出里。CI 的终端宽度与本机不同 ⇒ 本机绿、CI 红。
这与本批前几笔**同族**（判据依赖"本机恰好如此"），只是变量换成了**终端宽度**。

现只断言真正的契约（`exit 0` + 输出含 `Usage`），并把"不要用『输出含某选项名』测帮助面"
写进 docstring。另**实测**五种宽度确认 `--version` 那条与本条不同类、不受宽度影响
（它打印纯字符串，不走表格布局），故只修脆弱的那一条，没有顺手放宽别的。

## [0.5.0] - 2026-10-03

### 清理 open issue 面板 A 类债务（22 条，sprint-20261003-43）

用户裁定只处置 **A 类**（可判假的债与缺陷，22 条）；B 类人工验收（#3–#6）、
C 类外部阻塞（#1/#2/#26）、D 类产品决策（#17/#18/#48/#51）共 11 条**只给处置意见、不动代码**。
按写面切成 6 个互不重叠的工作流，每条 issue 独立全量回归 + 独立验证者复核。

- **fix(api)**: `_unwrap_envelope` —— HTTP 200 但业务 `code` 为失败时，原先被静默吞成**空
  `TaskInfo`**（调用方看到"查不到"而不是"服务端拒绝"）。现按失败处理并抛异常，消息用服务端
  `msg` 原文（那是给人看的可读信息，不是 #9 要掩蔽的意外细节）。(#50)
- **fix(api)**: 假删除不再静默入库 —— `operType=modify` 而 `latestContent` 为空时，原先会把
  空串当成"整文件删除"合成进 diff。现记 warning + 在产物上标 `diff_unreliable` 与原因；
  新增 `diff_scope` 常态标注 diff 基线口径（分支聚合 vs 单提交）。(#52)
- **fix(analyzer)**: 拆开两个 diff 门槛 —— 违规初筛保持 `if all_diff_content:`**不放宽**；
  LLM 语义分析改为 `has_raw_diff()`，使**纯删除型变更**也能进语义分析（原先被整段跳过）。(#29)
- **feat(core)**: `PipelineResult.degradations`（`DegradationNote`：step/reason/impact）——
  四个降级点显式登记"这条结论缺了哪个环节的证据"，reason 不含 URL/SQL/异常消息本体；
  缺省为 `[]` 而非 `None`，老缓存读出来不会炸。(#32) 唯一渲染载荷
  `build_single_report_payload` 带上该字段，**四个导出格式同源**。(#49)
- **fix(analyzer)**: 兜底路径保留"文件:行号+函数+异常类型"**脱敏摘要** + correlation_id，
  且**未反转既有掩蔽不变式**（哨兵测试继续绿）。(#31)
- **fix(api)**: API 面**按端点分级**接配置校验（不是 `lifespan` 一刀切）——真访问研发云/触发
  LLM 的端点 fail-closed 返 **503** 并在 `detail.required_env` 写明缺哪个变量；只读端点无云凭据
  仍可用。`create_app(validate_config=…)` 把"本进程要不要云凭据"变成**部署声明**。(#27)
- **refactor(config)**: 删 `llm.provider` —— 它**从不影响行为**（端点只由 `base_url` 决定），
  却能骗人（配一个不存在的 provider 照跑）。实测证据比 issue 更硬：`scripts/analyze_faults_v2.py`
  曾按它分支，同一份配置在 CLI 与脚本上**指向不同端点**。(#28)
- **fix(config)**: 校验器**零日志**，错误只经 `ConfigValidationError.errors` 交给渲染层 ——
  消除"校验期日志形态不受 `LOG_FORMAT` 约束"的矛盾，信息没少（逐项清单比计数更全）。(#35)
- **refactor(rules)**: 规则装载面接线 —— 内置规则**唯一事实源 = `BUILTIN_RULES` 常量**
  （6→15 条），删除三份零读者 YAML。**实测否决了"改读 YAML"**：`yaml.safe_dump(BUILTIN_RULES)`
  抛 `RepresenterError: cannot represent re.IGNORECASE`，且 YAML 表达不了 `security-001` 的
  `flags`/`options`（丢了会让误报率反弹）；两份 YAML 与常量的 **id 零重叠**，改读等于静默换掉
  整个规则集。(#36)
- **refactor(deps)**: 删除 `src/utils/metrics.py`、`src/feedback/trigger.py` 及其测试/示例 ——
  实现完整 + 测试齐全 + **生产零引用**（近两迭代无任何采集端）。`re-export 不算读者`，
  这正是它们藏了三年的方式。(#33, #39)
- **fix(ui)**: `ClusterScatter` **接线**而非删除（`src/ui/` 真实调用），并新增 **UI 层**接线断言 ——
  只测组件本身是假绿。(#43)
- **chore(scripts)**: 根目录 18 个脚本逐条处置（删 16 + 收编 1）；`[tool.ruff].exclude` 根目录
  条目 **18→0**，并加"只减不增"的等值/上限锁。`playwright.config.py` 走删：它用了
  `@pytest.fixture` 却没 import pytest，**从未被 pytest 加载**（`--browser` 实来自
  pytest-playwright 插件），修 F821 只是给死文件做美容。新增可长期运行的判据
  `scripts/scan_zero_reader_assets.py`。(#34)
- **fix(gates)**: `.gitleaks.toml` 补 `openai-prefix-key` 规则（RE2-safe，无 lookahead）覆盖
  **裸 key 形态**，**allowlist 未放宽**。机制更正：issue 说的"无关键字上下文即漏"不成立，
  真判别子是**值熵 ≥ 3.5**。(#40)
- **fix(gates)**: detect-secrets 基线生成与 `--check` **共用一条扫描路径** —— 根因不是
  "walkthrough 重新生成了文件"，而是**重新跟踪了一个 gitignored 产物**（finding 哈希含行号 ⇒
  每次重跟踪必报"新密钥"，**每笔提交都被拦**）。(#46)
- **fix(ci)**: 删除失效的 codecov 步骤（无 token 对 private 仓库恒失败），覆盖率门禁仍在。(#47)
- **fix(deps)**: 各可选依赖**独立降级**，告警点名缺失包与该装的 extra。(#44)
- **fix(types)**: 清理 9 条失效 `type: ignore` 并打开 `warn_unused_ignores`；**刻意不引入
  `strict`**（会让既有生产配置起不来），且保留 `generator.py` 的活体 ignore（禁掉会逼出真实
  类型错误）。(#42)
- **refactor(core)**: 异常类逐类裁定 —— 接线 3（`ClusteringError`/`EmbeddingError`/
  `ReportGenerationError`）+ 删类 7，**12→5**；`_EXEMPT_NO_RAISE_SITE` 清空。判据以**行为锁**
  为主（纯文本锁抓不到 `raise` 写在永不执行分支里）。删除安全性由 **AST 遍历 133 个受跟踪
  文件**证明无残留引用。(#30)
- **test(knowledge)**: 补 `data/standards/production/*.json` 的**数据契约测试** ——
  此前 **183 条生产数据零测试加载**（fixture 全是 tmp_path 下自写的复刻品）；另补解析脚本
  切片级单测与 `StandardsMatcher` 最小单测。(#37)
- **fix(feedback)**: 复发检测**顺序不变性** —— 内容派生canonical 排序后才贪心成簇，模式名改为
  排序后 `task_ids` 的稳定哈希（原为输入下标 + 每次 `uuid4()`）。**RED→GREEN 已交付**（修复前
  5 failed）。⚠️ `pattern_id` 仍为 `uuid4()`，本批**只保证 `name` 可作去重键**。(#38)

**门禁与回归**：全量（全员静止、Lead 亲跑）**2555 passed / 0 failed / 89.13% / exit 0**
（基线 2299 passed / 88.99%）；`ruff` 全绿；`mypy src/` 134 files + `mypy scripts/` 45 files 无错。

**诚实登记（未做/未验证，不夸大）**：`tests/e2e/**` **未跑**（需内网 + 真实 `DEVCLOUD_TOKEN`），
而本批改了 `src/api/`，按 AGENTS.md 属"**发版前必须补跑 `-m e2e`**"的情形；
两条门禁证据用审计型 `--skip-evidence`（Phase 2 `requirements-reviewed.json`、Phase 4
`test-alignment-report.json` —— 两者都是**上一 sprint 的产物**，`head_commit` 不符且本 sprint
无语义对应，**拒绝伪造**）；6 个与 #33/#39 同形的零读者存量**未处置**，已由等值断言锁住增长。

- **fix(tests)**: `TestFilterwarningsAreParseableInEverySupportedEnv` 的 `tomllib` 读取改走
  **函数内** `pytest.importorskip`。前一笔把 `filterwarnings` 判据加进来时直接在函数里
  `import tomllib`，而它是 3.11+ 标准库 ⇒ CI 的 **test (3.10)** job 上该两条以
  `ModuleNotFoundError: No module named 'tomllib'` **报错**（`2 failed, 2242 passed`）。
  这正是同文件另一类刚修过的形态（模块头 `importorskip` 会让整文件静默消失），本次是它的镜像：
  漏了 skip 会报错、放错位置会假绿，两者都由"3.10 上没有 tomllib"这一条事实驱动。
  实测 3.10 等价条件（屏蔽 `tomllib`）：**5 passed / 11 skipped / 0 failed**；3.12 上 16 passed。
  ⚠️ 屏蔽 `tomllib` 复现时**必须同时 `sys.modules.pop("tomllib")`**，否则它已在 `sys.modules`
  里，meta-path 拦截形同虚设，会得到"16 passed"的假结论（本次踩过）。

### Delphi code-walkthrough 评审（三专家三模型，148 文件拆两批）查出的 5 处真缺陷

发版前的 Gate MW 代码走查**不是走形式**：它查出的缺陷**全量回归（2497→2555 passed）一条都没抓到**，
因为既有测试锁的是"诚实形态"（`data=null`），而缺陷活在**不常见但真实**的形态里。
**"测试全绿"与"没有缺陷"是两件事。**

- **fix(api)**: `_unwrap_envelope` 的"`data` 存在即放行"——**同一处判据、被两位专家在互不可见的
  Round 1 各自提出**。实测 `{"code":"ZCM-AGILE-TASK-00002","data":{"fallback":true}}` 以及
  `data=0`/`False`/`"error details"`/`[]`/`{}` **全部被当成业务成功透传**，下游自己撞
  `AttributeError`。这正是本 sprint 立论要消灭的"失败与成功外观一致"，而且**与本批自己写的
  测试注释相矛盾**（`test_business_envelope.py` 早写明"失败信号是 code，`data` 有无不是"）。
  现改为 code 非成功码即抛，与 `data` 无关。（#50）
- **fix(api)**: **同一缺陷的侧门**（第二轮 architecture 提出）——`_looks_like_envelope` 还要求
  `msg`/`message` 存在，于是 `{"code":"500","data":{…}}`（非成功码但**没带文案**）被判成
  "不是信封"而直接放行。即**服务端少给一个文案字段 = 这次调用成功了**。现判形只看 `code`；
  数字码 `{"code":0}` 与无 code 的裸响应仍放行（该形态从未实测，**有意不猜**）。（#50）
- **fix(api)**: `_classify_business_failure` 裸子串匹配使 `author name is invalid`、
  `token_count mismatch`、`tokenizer failed to init` 全被判成 `AuthenticationError`
  ⇒ 会触发**错误的**换令牌/重试。⚠️ 首版用 `\b` 词边界**不够**：`(?<![a-z0-9])token(?![a-z0-9])`
  仍命中 `token_count`，因为 `_` 是词字符 —— 改用精确短语表。
- **fix(ui)**: `streamlit_app.py` 两处把异常原文插值进 `st.warning`/`logger.error`，
  违反**同批自己确立**的 #31 掩蔽不变量（`preprocess.py` 已正确只写类别）。现只上屏类别、
  日志只记 `type(e).__name__`；`OptionalDependencyError` 分支**保留原文**——那是本仓精心构造的
  安装指引，不含 URL/密钥，与泛化兜底不同类。
- **fix(analysis)**: `explainability.py` 三处文案称 plotly 属"核心安装面（在 `dependencies` 里）…
  修复：`pip install -e .`"，**实测 plotly 只在 `[dev]`、不在 `dependencies`** ⇒ 照做修不好。
  与同文件"plotly/matplotlib 不在其列"的注释自相矛盾。已更正为点名真实 extra。

**评审中我自己引入并修正的回归（值得记）**：按专家建议收紧 `_has_image_placeholders`
（裸 `.png`/`.jpg` 子串会让"参见 wiki 上的 screenshot.png"这类散文**多报**降级）时，
首版写成 `![](` —— 而真实故障单的形状是 `![image.png](url)`（括号内是**文件名**，非空串）
⇒ **恒不命中**，对确实有截图的单**漏报**。**教训：专家说"过宽"时不能只往窄改，
必须同时问"真实数据长什么样"**——只做单向收紧，会把误报换成漏报，而漏报在本仓（#32）同样是缺陷。

**锁**：新增 42 条（`TestFailureCodeBeatsPresenceOfData`、
`TestEnvelopeShapeDoesNotRequireMessage`、`TestFailureClassificationPrecision`、
`TestImagePlaceholderDetectionIsTwoWay`），**全部带反向变异证明**
（还原旧实现 ⇒ 9/7/2/1 failed；还原修复后 sha256 逐字节一致）。

**回归与门禁**：全量 **2597 passed / 2 skipped / 0 failed / 89.17% / exit 0**；
`ruff check` + `format --check` 全绿；`mypy src/` 134 files 无错。
第二轮重新评审（从 Round 2 起步，用 `addressed` 参数回传改动）**3 轮达成 100% 共识**，
三专家全 APPROVED（置信度 8/9/10）。评审记录：`output/delphi-code-walkthrough-review.md`。

## [0.4.1] - 2026-10-01

- **fix(ci)**: `pyproject.toml [tool.pytest.ini_options] filterwarnings` 里那条
  `"ignore::starlette.exceptions.StarletteDeprecationWarning"` 会让 **CI 的 lint job 与整个 test 矩阵
  全红，且 0 条测试被执行**。该类是 starlette **1.2.0** 才引入的（逐版本核对：0.46.0 / 0.52.1 /
  1.0.0 / 1.1.0 均无），而本仓 starlette 下界是 0.46.0 ⇒ CI 全新解析可能装到 <1.2.0，此时 pytest
  解析 warning filter 在**跑任何测试之前**以 `exit 4 (usage error)` 失败：
  `AttributeError: module 'starlette.exceptions' has no attribute 'StarletteDeprecationWarning'`。
  本机因 venv 里恰好是 1.3.1 而完全看不出来（本机 2297 passed 全绿）。改为**按消息文本匹配**
  （`ignore:Using \`httpx\` with \`starlette.testclient\` is deprecated`），不引用任何可能不存在的类。
  新增 `TestFilterwarningsAreParseableInEverySupportedEnv` 双向锁住：用 pytest 自己的
  `parse_warning_filter` 逐条实测可解析，并禁止 filter 绑定到任何第三方**带点/第三方顶层**的类名上
  （内置异常如 `DeprecationWarning` 无点、永远存在，显式放行）。实测注入原条目即判红。
- **ci(#45)**: 把两条"只活在本机"的门禁口径判据接进 `lint` job —— `tests/scripts/test_sync_xp_gate.py`
  （钩子体 fail-closed 标记的正/反向判据）与 `tests/test_gate_mypy_scope.py`（钩子 mypy 作用域 == CI）。
  起因是 2026-10-02 Delphi 走查 architecture 专家指出：文档声称"CI 是唯一事实源"，而防回退判据
  却只在人记得跑的时候才跑，属自相矛盾。
  **刻意不把 `sync_xp_gate.py --check` 放进 CI**：它比对 `$HOME/.config/xp-gate/` 下的全局层，
  runner 上无该目录时会报"✅ 一致（0 份副本）"并退 0，即**检查了零个对象**——放进 CI 只会新增一条
  假绿。CI 跑的是**仓库侧逻辑**（判据本身能否识别病灶，用临时 fixture，不依赖本机状态）；
  真·跨机复验仍以在目标机跑 `--check` 为准。
- **fix(gates,#45)**: `sync_xp_gate.py` 的钩子体判据改成**双向**。原先只断言"旧病灶没有被写回来"
  （`grep -o '[0-9]*%'` 那条），防不住"新修复被整段抹掉且不带旧病灶"——npm 升级/setup-global 若
  把 Python 覆盖率分支换成"仅警告"的版本，`--check` 仍判绿而 #45 AC2 已静默回退（**这正是 2026-10-02
  Delphi 走查 architecture 专家提的 Major：修复只活在不受版本控制的全局层**）。现新增正向断言：
  钩子体**在核 Python 覆盖率时**（判据取 `coverage report` 调用或 `"python")` 分支，不是取我们自己的
  文案）必须带 fail-closed 标记，否则判红。判据刻意**不做**全文比对（那是 125KB 外部文件）；
  也刻意不误伤不含 Python 覆盖率分支的钩子体。三条新测试锁住：修复在位的绿、修复被抹的红、
  无该分支的不误报。实测 `--check` 在本机仍退 0。
- **fix(gates,#45)**: 覆盖率门禁**解析不到就判红**（原为"⚠️ + PASSED"），并把成功行的阈值读数同源化。
  AC2 要求"解析失败 ⇒ 非零退出"，原实现两处只打警告就继续（`Could not determine Python coverage
  percentage`、`coverage.py not available`），于是"coverage launcher 静默失败"与"通过"外观完全一致——
  这正是 issue 里 `"coverage": "N/A"` 却判绿的成因。现两处 `exit 1`（与 Gate 8 的 M4 同口径：
  未知状态一律当红），提示指向 `pyproject.toml [tool.coverage.report] fail_under`。
  另修一处误导性读数：成功行写死字面量 `(≥ 80%)`，而比较用的是 `$COVERAGE_THRESHOLD`
  （实测解析为 82）⇒ 读输出的人会以为阈值是 80，现改为 `(≥ ${COVERAGE_THRESHOLD}%)`。
  实测判据：干净树 `coverage report --format=total` 输出裸数字 `89` 且 exit 0；删掉 `.coverage` 后
  门禁 `❌ BLOCKED` 且 exit 1。**改动落在全局层 `~/.config/xp-gate/hooks/pre-commit`**
  （npm 包升级会覆盖回去，复验用 `python scripts/sync_xp_gate.py --check`）。
- **docs(#45)**: 补 AC3 裁决——`docs/release-runbook.md` 新增「本地门禁绿能否当交付证据」，
  结论是**不能单独作证据**，须同时满足钩子可达、`sync_xp_gate.py --check` 退 0、并附命令原文三条；
  `AGENTS.md` 记入 AC2 的落地口径与复验判据。

- **fix(tests)**: `tests/test_gate_mypy_scope.py` 的 `tomllib` skip 从**模块头移进函数体**——
  本仓最低支持 Python 3.10 而 `tomllib` 是 3.11+ 标准库，原先写在模块头会让**整文件 14 条**
  在 3.10 上静默跳过（CI 矩阵含 3.10 ⇒ 这一层门禁在 3.10 上等于不存在）。
  本文件的存在理由正是"防假绿"，自己却是假绿，性质更坏。实测：改前 3.10 上 0 条可跑，
  改后 9 条可跑（只有 3 条真正读 `pyproject.toml` 的仍 skip）。
  同仓既有范例是 `tests/test_dependency_hygiene.py:70-73`（skip 放函数里并写明理由），
  本次照该口径改。**由 2026-10-01 的 Delphi 代码走查发现**（Expert B / technical），
  是本批唯一由评审抓出的真实缺陷。

- **fix(gates)**: 门禁口径与 CI 对齐——**三类"钩子跑的命令从未被声明为口径"**导致的假红/假绿。
  起因是提交被 pre-commit 拦住，而拦的理由与本次改动**无关**：钩子的 Python 适配器跑 `mypy .`，
  而 CI type job 跑的是 `mypy src/` + `mypy scripts/`。实测三者差异：`mypy src/` 136 文件 exit 0、
  `mypy scripts/` 42 文件 exit 0，而 **`mypy .` 在干净 HEAD 上有 87 条 error**（本批改动后 33 条）——
  即当时钩子会阻断**任何**提交，包括纯文档改动。
  ① **mypy 口径（`githooks/adapters/python.sh`）**：`mypy .` → `mypy src/ || return 1` + `mypy scripts/`，
  与 CI 逐字一致。`|| return 1` 是**必需的**：函数末尾是 `return $?`，只写两条裸命令时
  "src/ 失败而 scripts/ 通过"会把真实红吞成 0。同时给 `[tool.mypy] exclude` 补上与
  `[tool.ruff] exclude` **同源**的排除面（根目录历史脚本 + `tests/`），使 `mypy .` 也得 0 error。
  ⚠️ 排除表达式**必须根锚定**：写成不带 `^` 的 `(^|/)(…|[^/]+\.py$|…)` 会让 `[^/]+\.py$` 命中
  **任意** .py 的 basename（`src/api/client.py` 命中 `client.py`）⇒ `mypy .` 报
  `There are no .py[i] files in directory '.'`，**src/ 整个被掏空却"通过"**（实测非锚定式命中
  178/191 个 tracked 文件，锚定式命中 0）。这与本文件 219 行记录的 ruff `/*.py` 教训同源。
  ② **覆盖率口径（全局钩子体 `~/.config/xp-gate/hooks/pre-commit`）**：两条病灶一起修——
  `pytest --cov=. --cov-fail-under=80` → `pytest --cov=src`（`--cov=.` 把 `tests/` 算进分母，
  实测 **76.42% 假红**，而同树按 pyproject 的 `source=["src"]` 是 88.99%；阈值**不在命令行传**，
  唯一事实源是 pyproject 的 `fail_under`）；以及 `coverage report --format=total | grep -o '[0-9]*%'`
  → 取前导数字（`--format=total` 输出**不带 `%` 的裸数字**，实测 `89`，旧 grep 恒空 ⇒ 该阶段
  **从未真正核过百分比**，只打警告——就是报告里 `"coverage": "N/A"` 的由来，issue #45 第二条病灶）。
  修后特征行 = `Python coverage: 89% ✅ (≥ 82%)`；实测钩子覆盖率阶段首次打出真实数字。
  ③ **shellcheck（`githooks/adapters/python.sh`）**：3 条 info 级告警**全部是 HEAD 上既有的**
  （同一文件同一形态，只是行号因本次 +16 行而位移），本次一并清掉：`source` 加
  `# shellcheck source=/dev/null`；mutmut 那行加 `# shellcheck disable=SC2086` 并注明
  `$MUTMUT_CMD`/`$file_list` 是**故意按空白分词**（前者可能是 `python3 -m mutmut` 两个词，
  加引号不是修 bug 而是造 bug）。
  **锁面**：新增 `tests/test_gate_mypy_scope.py`（14 条）——口径**从适配器与 CI 各抽一次再比对**
  （不把命令字符串在测试里重抄，免得变成第二份会漂移的事实源），双向验证成立（改回 `mypy .`
  ⇒ 4 条失败）。本测试首次运行即抓到作者自己的一处 bug（正则不允许尾随 `|| return 1`，
  把口径误抽成 `['scripts/']`），已修并记入注释。
  **全局层已同步**：`python scripts/sync_xp_gate.py --sync`（覆盖前逐份进
  `~/.config/xp-gate/backup/auto-20261001T150852Z/` 与 `…T151520Z/`，钩子体原件在
  `~/.config/xp-gate/backup/pre-covfix-20261001/`；**不改 git config**），修后 `--check` 转绿
  （9 份副本一致）。⚠️ 钩子体**不在** `TRACKED_FILES` 内（仓库没有该副本），故那两处只能手改
  实际执行的那一份——`xp-gate` 升级/`setup-global` 会把它覆盖回旧口径。
  **结果**：12 门禁 9 PASS / 3 SKIP（semgrep 运行时错误、build-integrity 无 npm 面），
  **errors 0 / warnings 0**，Gate 5 由假红转为 `PASS (coverage: 89%)`。
  ⚠️ **如实记账**：`tests/test_gate8_secret_gate.py::test_staged_secret_blocks_commit` 观察到
  **1/3 次全量运行偶发失败**（3 次全量：1 次 `1 failed / 2294 passed`、2 次 `2295 passed`；
  单跑 12 次全绿、`-k` 组合 52 条全绿）。**与本批改动无关**（本批未触及 `gate-8.sh`、
  `.gitleaks.toml` 或该测试文件），初步归因在"临时 git 仓库 + 外部 gitleaks 进程"这条链上，
  **未定位到根因、未修**，留作独立事项。

- **fix(api,embedding)**: 铲掉"畸形 `NO_PROXY` 打死客户端构造"这一类缺陷的**两处实例**，并给依赖面补上
  防御性上界。这是接手 Qoder 未完成工作时**先撞上**的问题：全量回归实测 `3 failed / 2278 passed`，
  其中 2 条（`tests/api/routes/test_reviews.py` 37 条红、`tests/embedding/test_generator_extended.py`
  2 条红）同源，且**都不是**测试或业务逻辑的问题。
  **根因**：`NO_PROXY` 含 `[::1]` 这个 token 时，`httpx._utils.get_environment_proxies()` 会产出畸形键
  （实测 `{'all://*[::1]': None}`，畸形点是把 `*` 与方括号拼在一起），该键在 **`httpx.AsyncClient()`
  构造期**就被当 URL 解析 ⇒ `httpx.InvalidURL: Invalid port: ':1]'`。因为是**构造期**抛错，
  影响不是"某次请求失败"而是**对象根本建不出来**。
  ① **`src/api/server.py:357`**（原 `:353`）：`create_app()` 里给回调通知器传的是裸 `httpx.AsyncClient()`，
  于是 `create_app()` 整体不可用（`tests/api/routes/test_reviews.py` 实测 37 failed / 1 passed → **38 passed**）。
  ② **`src/embedding/generator.py`**：两处 `AsyncOpenAI(...)` 未显式传 `http_client=`，而 OpenAI 兼容 SDK
  会**自建**一个 `trust_env=True` 的 httpx client，撞同一个坑（该文件单测 2 failed / 29 passed → 全绿）。
  两处都不是为本机环境打的补丁，而是**收敛到本仓既有惯例**：`src/api/client.py:70,97` 与
  `src/analyzer/llm_provider.py:86-91` 早已显式 `trust_env=False` 并写明理由（后者注释记的正是"同类通道"
  的既有案例），上面两处是漏网的第 3、4 处。
  **`trust_env` 的取值判据（从本批提炼，已写进 `AGENTS.md`）**：**构造期必须显式给出代理来源**
  （`trust_env=False`，或显式传 `proxy=`/`transport=`），**不能把决定权留给宿主环境变量**。
  ⚠️ 一个**容易记反**的点：`trust_env=True` 的危险与"目标是不是内网"**无关**——只要该进程会构造
  client，畸形 `NO_PROXY` 就让它崩，**公网 SaaS 目标一样崩**。本条目初稿曾写作"确定内网关掉、
  可能是公网 SaaS 保留 `True`"，那是**错的口径**，已更正（实测四种取值的命中矩阵见 `AGENTS.md`）。
  `src/analyzer/image_evidence.py` 的 COS 通道是**唯一有意保留 `trust_env=True`** 的例外：它**依赖**
  企业出口代理访问公网，改它属行为变更（会断开走代理的部署），需单独立项，本批未动。
  ③ **依赖面上界（防御性，非本批红的解药）**：`pyproject.toml` 的 `httpx>=0.25.0` → `httpx>=0.25.0,<1.0`，
  另把 `starlette` 显式列为直接依赖 `>=0.46.0,<1.0`——它是 fastapi 的传递依赖，而 fastapi 自身只声明
  `starlette>=0.46.0`（无上界），只约束 fastapi 表达不了对 starlette 的约束。实测 `pip index versions starlette`：
  最新 1.7.0、最后一个 0.x = **0.52.1**，1.0.0 起为 breaking 线；`pip install --dry-run` 实测解析到 **0.52.1**。
  锁面 `tests/test_dependency_hygiene.py::TestStarletteUpperBound`（4 条，含"starlette 不得抄进 extra"
  与"理由注释必须留存"），双向验证 6 个方向全部成立（含"删上界 → 失败"）。
  🚫 **一处已纠正的错误归因，留作反面教材**：本批起初把 37 条红归因于"starlette 1.x 改了
  `TestClient.__init__` 的 `base_url` 默认值 ⇒ 本仓测试全红"，并据此准备改 15 个测试文件。实测**不成立**——
  实装 starlette 1.3.1 上该默认值仍是 `'http://testserver'`，`TestClient(app)` 正常返回 200；
  真因是上面的 `NO_PROXY`/`trust_env` 问题，触发点在 `httpx.AsyncClient()` 构造，**与 starlette 版本无关**。
  该错误归因已作为警告写进 `pyproject.toml` 的对应条目注释，防止后人重蹈。
  **收尾（原"未做"三项的最终状态）**：① `trust_env` 判据**已写进 `AGENTS.md`**（含四种取值的实测矩阵与
  "公网目标同样会崩"的反例更正）；② `src/embedding/generator.py` 那处裸 `httpx.AsyncClient()`
  （`_embed_volcengine_vision`）**已修**——实测它同样在构造期被畸形 `NO_PROXY` 打死，属同族第 5 处，
  另补 client 级 `timeout=60.0`（原先只在请求级给 30s，连接建立阶段仍吃 httpx 默认 5s）；
  ③ "造畸形 `NO_PROXY`"的单测**仍未写**，且理由已独立复核：它锁的是 httpx 的解析行为而非本仓
  "是否显式传参"的决定，httpx 一升级就可能假红；真复现判据仍是目标测试文件本身。

- **fix(gates,ci,#53,#45)**: Delphi R2 处置——三条都落在**"复验脚本自己的判据面"**上，病灶与 R1 同族
  （#45 的全局层漂移复验、#53 的"钩子到底跑没跑"），但这次修的是 `scripts/sync_xp_gate.py` 里**枚举面**
  与**入口失败面**的假绿。① **列举式枚举 ⇒ 假绿（B-1）**：`global_copies()` 原按登记表 `GLOBAL_SUBDIRS`
  逐个 `home/sub/name` 试 `is_file()`，于是只有"登记位置且已存在"的副本进入比对面——npm 换目录布局后陈旧
  副本落在登记位置之外就**永远看不见**（而这正是本脚本存在的理由：抓 npm 覆盖），且返回空列表**不**产生
  任何消息，复验照样绿。现改为 `home_config.rglob(name)` 全枚举（`scripts/sync_xp_gate.py:69`）并显式
  排除 `backup/` 子树（`:64-68`；那是脚本自己写的历史副本，比对它会让 `--sync` 完立刻自判漂移），
  未登记位置的副本以 `未登记位置的副本` 单独标名（`:157-160`），**至少不再无声**。② **"目录在、文件不在"
  双向逃逸（B-1 同族）**：新增 `registered_paths()`（`:82`）——父目录已存在即说明 xp-gate 确实用到该位置，
  此时文件缺失是"部分同步"，`--check` 判红、`--sync` 补建（`:161-172`、`:191`）。修前这条既不报红也永不
  被补建，复验恒绿。③ **`datetime.UTC` 是 3.11+（B-2）**：`datetime.datetime.now(datetime.UTC)` 让
  `--sync` 在 3.10 上 `AttributeError`，而 `pyproject.toml:6` 是 `requires-python >=3.10`、
  `.github/workflows/ci.yml:52` 矩阵含 `'3.10'`——即 CI 那条 job 一跑 `--sync` 就崩。已改
  `datetime.timezone.utc`（`:256`）。本机 venv 是 3.12.10，`hasattr(datetime, "UTC")` 为真，这个 bug
  **在本机永不可见**；且本机 `py -0p` 只有 3.12，无法当场复现 3.10，故判据以 CI 矩阵为准。④ **别造恒红
  检查（B-4）**：全局层零副本且钩子走项目层时**不得判红**（`:146`、`:164`、`:173` 三处都以
  `global_layer_in_use = _is_under(hooks_dir, home_config)` 为前提）——那会造出一条恒红检查，而人对此的
  标准处置是加 `|| true`，正是本仓在清理的"摆设检查"生成机制。⑤ **`--ignore` 累积且不可取消（C2-1）**：
  `tests/e2e/run_e2e_tests.py` 抽出 `build_cmd()` 纯函数（`:21`）并加 `-o addopts=`
  （`:33`）——这是**必须的**，不是风格：`pyproject.toml` 的 `addopts` 带 `--ignore=tests/e2e/ui`，而
  `--ignore` 在 pytest 里**累积且无法被命令行取消**（不同于 `-m`，命令行可覆盖 addopts 的
  `-m "not e2e"`）。本批实测同一条收集命令：**不重置 0 条 / 重置后 49 条（含 9 条 UI）**；若不重置，
  `--ui` 支永远收不到 UI 用例、只剩退出码（即 R1 那条"`--ui` 分支改用 ignore 收窄"在 CHANGELOG 里
  写着修好、代码里其实没有）。⑥ **exit 5 不再静默（M1）**：`run_tests()` 对 `returncode == 5`
  （收集 0 条）打印指向根因的错误（`:71-80`）——exit 5 是最危险的一种"绿"：非零退出却没有任何失败信息，
  看输出的人会以为"跑了并且没挂"。⑦ **锁面**：`tests/scripts/test_sync_xp_gate.py` 新增
  `TestEnumerationIsNotAnAllowlist`（未登记位置判红且 `--sync` 覆盖、部分同步判红且补建、`backup/`
  不参与比对）与 `TestProjectOnlyHookLayout`（项目层零副本**不得**判红 / 全局层零副本且钩子在全局层
  则判红 双向）；新文件 `tests/scripts/test_run_e2e_tests.py`（四支都重置 addopts、四支都自带 `-m e2e`、
  `--ui` 支不把自己 ignore 掉、exit 5 打印诊断、用真实 `--collect-only` 量一次 UI 支收集数）。两个文件
  合跑 19 passed。⑧ **同批修一条机器依赖**：`tmp_path / "E:/gone/.git/hooks"` 在 Windows 上被绝对路径
  吞掉，`pathlib` 实测解析到**真实 `E:\gone\.git\hooks`**，于是该锁依赖"作者机恰好没有 E 盘"这一机器
  事实；改用 `tmp_path` 下的相对名。⑨ **`_KNOWN_BAD_COVERAGE_RE` 标为单版本 canary**：它对准 npm 包
  0.19.3 的确切字节，上游若改变量名/换引号/加续行反斜杠就会**静默失配**，故在
  `scripts/sync_xp_gate.py:42-45` 就地写明"升级后必须人工复核一次钩子体，不能只信 `--check` 绿"。
  **本机实测（`--check`，只读）仍红，且红的原因与本批无关**：stash 掉本批 diff 后同一条命令输出逐字
  相同（`钩子体的覆盖率解析退回已知病灶 ×2` + `内容漂移 adapters/gate-8.sh`）⇒ 本批只把 `内容漂移`
  改标为 `内容漂移（全局副本）`；那条漂移恰恰因为落在**未登记布局**才只报漂移、不报"未登记位置"，即
  B-1 的两条路径在真机上各有一次实证。⑩ **本批未做**：`global_copies()` 里 `GLOBAL_SUBDIRS` 已无读者，
  docstring 与 `:33` 的 `discover_copies()` 指向的函数名也已不存在（实际叫 `global_copies`）——留作
  清理项，未碰。⑪ **对 ① 的自我更正（复核时改的）**：`python.sh` 在全局层实有 **5** 份、
  `GLOBAL_SUBDIRS` 只登记 4 个位置（多出 `~/.config/xp-gate/hooks/adapters/adapters/python.sh`，内容与
  仓库版同哈希），**旧代码也会比对它**（第 5 份恰好落在登记位置 `hooks/adapters/` 的下一层），故
  "漏比对"不成立；rglob 在判据面带来的真实变化只有两个：`backup/` 子树改由显式代码排除（旧代码是因为
  登记表里没有它才不匹配），以及未登记位置的副本**改标名**、从"只报漂移"变成"明说这是未登记布局"。
  上面 ① 已按此更正。

- **fix(gates,ci,#53,#45)**: Delphi R1 的 Major 处置，三条都指向同一个病灶——**判据必须能在别人的机器上
  判假**，否则只是作者本机的叙述。① **CI 假绿**：`tests/test_gate8_secret_gate.py` 在 gitleaks 缺失时
  整域 skip，而 skip 在 CI 算绿 ⇒ 那条主防线的双向锁此前从未在 CI 执行过。新增
  `.github/actions/install-gitleaks`（固定 8.30.1 装进 PATH），`test` job 使用它并紧跟一步
  `command -v gitleaks`（PATH 没接通时 pytest 依旧全绿，这里把它变成硬失败），`security` job 改用同一
  action，版本号不再写两遍。② **全局层漂移无判据**：xp-gate 解析顺序是 global flat → global nested →
  project，改完仓库 `githooks/gate-8.sh` 后本机执行的仍是 `~/.config/xp-gate` 那份旧副本。新增
  `scripts/sync_xp_gate.py`：`--check` 同时判**全局副本内容漂移**、**钩子目录不可达**（#53 原始症状）、
  **钩子体里 `COVERAGE_PERCENT=$(… | grep -o '[0-9]*%')` 这条已知病灶被 npm 覆盖回来**
  （`--format=total` 输出裸数字 ⇒ grep 永不匹配，就是 #45 的 `"coverage": "N/A"` 仍判绿的由来；判据只看
  赋值行，修复说明的注释里合法出现该字符串不算红）；`--sync` 覆盖前逐份进 `backup/auto-<UTC>/`，
  且**绝不改 git config**（不可达只打印 `git config --unset core.hooksPath` 交人执行）。
  锁面 `tests/scripts/test_sync_xp_gate.py`（6 条，含"该绿会绿"的注释误报回归）。本机已 `--sync`，
  `--check` 现输出 8 份副本一致。③ **同批小改动**：Gate 8 报告路径可用 `GITLEAKS_REPORT_PATH` 覆盖
  （不再多个临时仓库抢 `/tmp/gitleaks-report.json`）；`run_e2e_tests.py` 的 `--ui` 分支改用 ignore 收窄，
  并对 pytest exit 5（0 collected）明确报错——漏传 `-m e2e` 时"跑了 0 条"与"全绿"在输出上无法区分；
  `tests/ui/test_streamlit_app.py` 的 `default_timeout` 10 → 30（同数据探针实测 warm run 1.79s、
  进程内首次约 5s 且 `at.exception` 为空 ⇒ 冷启动导入预算不足而非渲染缺陷，断言未放宽）。
  **两个覆盖率数字的口径**：上面第 ④ 条记的 **89.01%** 是钩子那条
  `pytest --exitfirst --tb=short --cov=src -m "not e2e"`，**88.99%** 是裸 `pytest --cov`（全套 2258 passed
  / 93 deselected）；分母同为 `src`，差别在 `-x` 与用例集合，不是同一命令的两次读数。
- **fix(gates,secrets,#53)**: 抓到**第四个假门禁**（比 #53 本身更严重）：Gate 8 主防线用
  `gitleaks git --pre-commit`，而 gitleaks 8.30.1 下该旗标扫的是 **`git diff`（未暂存内容）**，不是
  待提交的暂存区。把真·随机高熵值写入 `LLM_API_KEY`（前缀 `sk-proj-`）并 `git add` 后实测：`--pre-commit`
  **扫 0 字节 / no leaks found / exit 0**，`--staged` **扫 125 字节 / leaks found: 1 / exit 1**
  （同一份内容、同一份 `.gitleaks.toml`）。⇒ 仓库三层副本（`githooks/gate-8.sh`、
  `~/.config/xp-gate/{adapters,hooks}/gate-8.sh`、`@boyingliu01/xp-gate@0.19.3` 包内）都是这一个旗标，
  此前 AGENTS.md 宣称的"本地暂存面已闭环"不成立，密钥只能等 CI 全历史扫描（push 之后）才发现。
  仓库侧改为 `git --staged`，锁面 `tests/test_gate8_secret_gate.py`：用临时 git 仓库 + 真 gitleaks
  跑真实 `githooks/gate-8.sh`，双向验证（暂存密钥必须 `exit 1` BLOCK / 干净暂存必须 PASS），
  外加只判调用行的文本锁（注释里允许出现旧旗标名）。
- **fix(gates,env,#53)**: 修好"本仓库一条钩子都不执行"（issue #53）并顺带清掉 E→D 迁移的两处后遗症，
  四条判据都可重跑。① `.git/config` 本地 `core.hooksPath` 指向已消失的 `E:/…/.git/hooks`，git 在目录
  不存在时**静默找不到钩子**（`git hook run pre-commit` 报 `cannot find a hook named pre-commit`）——
  已 `git config --unset core.hooksPath` 回落全局 xp-gate，原值备份 `/tmp/git-config.before-unset.bak`，
  现 `git rev-parse --git-path hooks` 输出 `C:\Users\think\.config\xp-gate\hooks`；
  ② `.venv/Scripts/pytest.exe`、`mypy.exe` 内嵌旧 E: 解释器路径，执行时**无输出、exit 1**
  （`python -m pytest` 却能跑，故极易误判），已 `pip install --force-reinstall --no-deps pytest mypy`
  重生成 launcher；③ `C:\Program Files\nodejs` 从未登记进用户 PATH（`Roaming\npm` 已在），
  导致 Gate 4/6/9 的 `npx tsx` 全 SKIP 且 `xp-gate` 命令本身不可用（`doctor` 报
  `Environment: Node.js: Not found`）——已追加，回滚文件 `C:\Users\think\user-path-before-nodejs.txt`；
  ④ #45 的本机处置：全局层实际执行的 `gate-8.sh`/`adapters/python.sh` 覆盖为仓库口径（原件备份
  `~/.config/xp-gate/backup/pre-sync-20260930/`）。这条修掉的是**假红**：过期适配器用
  `pytest --cov=. --cov-fail-under=80` 把 `tests/` 与根脚本算进分母，实测 **76.49% 阻断提交**
  （14.5 分钟白跑）且报告记 `"coverage": "N/A"`，而仓库口径（`--cov=src`，阈值由 `pyproject` 单源）
  实测 89.01%。**未修的是上游**：npm 包内仍是旧旗标与旧适配器，任何 `setup-global`/升级都会覆盖回去，
  复验方法写进 AGENTS.md 质量门禁段（看钩子输出是否出现 `gitleaks + detect-secrets` 特征行）。
- **fix(gates,#53,#45)**: 补掉同批遗留的**第三条假门禁与第二条假红**，并把 #53 的双向证据补齐。
  ① **假红**：钩子跑的是裸 `pytest --cov`（不带 `-m`），而 `tests/e2e/*` 需内网 + 真实
  `DEVCLOUD_TOKEN`——离线机器上 `tests/e2e/cli/test_fetch.py` 两条 `getaddrinfo failed`
  使套件 2258 passed 也 exit 1，Gate 5 恒拦。已把 `-m "not e2e"` 收进
  `[tool.pytest.ini_options] addopts`（单一事实源，命令行 `-m e2e` 可覆盖），并给
  `tests/e2e/run_e2e_tests.py` 各分支补显式 `-m e2e`（否则默认排除后它收集 0 条仍看似"跑过了"）。
  ② **假门禁**：全局钩子 Stage 2 用 `coverage report --format=total | grep -o '[0-9]*%'` 取百分比，
  而该命令输出的是**不带 `%` 的裸数字**（本机 `89`）⇒ grep 恒空 ⇒ 每次都只警告
  `Could not determine Python coverage percentage`，**该阶段从未真正核对过百分比**（正是 #45 的
  `"coverage": "N/A"`）。同批触发因素还有第三个坏 launcher：`.venv/Scripts/coverage.exe` 内嵌死路径、
  执行静默 exit 1，而钩子只用 `command -v coverage` 判可用。已改：取前导数字 + 阈值改读本仓库
  `pyproject` 的 `fail_under`（读不到才回落 80）+ `pip install --force-reinstall --no-deps coverage`；
  原件备份 `~/.config/xp-gate/backup/pre-covfix-20260930/`，**npm 包内同款未修**（`setup-global`/升级会覆盖回来）。
  ③ **双向证据**（均为真实 `git commit` / `git hook run pre-commit` 集成态，非单测模拟）：
  **该红会红** = 暂存面放真·随机高熵假 key → Gate 8 `leaks found: 1`、`❌ BLOCKED`、exit 1；
  **该绿会绿** = 撤下探针后 `129eccd` 走完 Gate 0–12 全 PASS，含
  `Python coverage: 89% ✅ (≥ 82%)` 与 Gate 8 `✅ PASSED - No secrets detected`。
  ④ 文案侧：AGENTS.md 文档中引述的假 key 形态改写成"`LLM_API_KEY`（前缀 `sk-proj-`）"，
  因为 `KEY="值"` 这种写法会被 detect-secrets 的 Secret Keyword 判为基线外新密钥（本轮实测 2 处）。

- **chore(delivery,#41)**: 交付验收清单重基线（issue #41 收口）——四件事把"验收通过"从拿不到
  变成可重复拿到。① **61 条 A1 清单外差异逐条定性**（全部是「主线前进、交付清单没跟上」，裁定
  T' 随包取主线新版），每条带 `# 提交号：理由` 尾注，另有 2 条陈旧条目（已回等却还挂在账上）
  删除；② 4 条主线删除项（`src/analyzer/orchestrator.py`、`src/rules/pdf_parser.py`、
  `tests/test_logger_enhanced.py`、`tests/test_pdf_parser.py`）从 A2 拆出，新立
  `delivery_policy.MAINLINE_DELETED` 面——与「排除面」**机器可辨**：排除描述"存在但主动不放行"
  （条目被锁"必须在 git 索引里"），已删除描述"索引里根本没有"，写进排除面会直接判红；
  ③ A1/A2 由单向子集升级为**双向相等**（清单条目回等/消失 = 陈旧记账，同样 FAIL——本清单就是从
  48 静默漂到 61 而无人报错的）；④ 新增 **A6**（见下条）。
- **fix(delivery,secrets,#41)**: 交付树密钥基线自洽（A6）——实测发现交付仓 CI 的 security job
  **开盒即红**（4 处基线外 finding）。根因不是真密钥，而是**基线来源错了**：T' 沿用主线
  `.secrets.baseline`，而交付侧 token 改写改变了 finding 的哈希（同一条误报、不同占位文本，
  实测有 `src/rules/engine.py` 与 `tests/rules/test_security001_regression.py` 的配置键常量）。
  基线属**生成物**，唯一正确来源就是 T' 自身内容，故由 `build_delivery_tree.regen_secrets_baseline`
  重生成，三处 fail-closed（缺文件 / 被 `OVERRIDE_FILES` 占用 / detect-secrets 版本与仓库锁定
  不符均拒绝构建）；`verify_delivery.py` 的 A6 在导出的 T' 上跑交付版 `--check` 常驻兜底。
  **首版漏掉的确定性坑**：重生成会把 detect-secrets 的墙钟 `generated_at` 一并写进 T'，于是
  同源树两次构建产出不同 tree hash（实测 `2a1c2c8e…` ≠ `9693dfc9…`，文件数与差异数全同），
  **A5 幂等当场判红**；现取"被重生成那份"的时间戳消掉该变量（该字段只写不读，不影响比对），
  锁面 `test_build_delivery_tree.py::test_regen_is_byte_stable_across_scan_timestamps`。
- **fix(scripts,secrets,#41)**: 同批抓到**第二个假门禁**：detect-secrets 默认只枚举 `git ls-files`，
  在非 git 目录（重生成用的临时目录、A6 用的临时 staging）里仅往 stderr 警告一句就产出
  **空 results 并 exit 0**——照默认实现会得到"空基线 + 永远绿的比对"，重生成与 A6 双双变摆设。
  现由 `gen_secrets_baseline.scan_tree` 的 `_git_lists_tracked_files` 判据自动补 `--all-files`
  （仓库根口径不变、既有基线不动；顺带修掉"库内未跟踪目录只扫到与跟踪文件同名的那些"的漏扫），
  A6 另加非空性守卫（基线非空却报 0 处扫描即判红）。`_find_detect_secrets` 改为"解释器同目录
  优先于 PATH"，避免本机 PATH 上另一份 1.5.47 与锁定的 1.5.0 不同源（issue #46 的本地表现）。
  锁面：`tests/scripts/test_build_delivery_tree.py`（重生成 fail-closed + 成功路径）、
  `tests/scripts/test_verify_delivery_a6.py`（A6 判定与非空性）、
  `tests/scripts/test_gen_secrets_baseline_check.py`（枚举面判据）、
  `tests/scripts/test_delivery_policy_consistency.py`（`MAINLINE_DELETED` 与索引/其他面互斥）。
- **fix(scripts,secrets,#41)**: 同批抓到**第三个假门禁**：`core.quotepath` 默认把非 ASCII
  路径转义成八进制（`"docs/\\347\\240\\224..."`），detect-secrets 拿它与遍历时的真实路径对不上 →
  **名字含中文的文件永远进不了扫描面**（实测 4 个中文名文件整库漏检、单文件扫描却能抓到；
  旧基线 39 个键零非 ASCII 即旁证）。现由 `gen_secrets_baseline._scan_env()` 注入
  `GIT_CONFIG_COUNT/KEY_0/VALUE_0`（git ≥ 2.31）关闭该转义，`scan_tree` 的 scan 子进程统一携带；
  基线随之重生成（71 → 75 findings / 39 → 43 files，+4/-0 全为合成占位与样例）。
  同批把 `.git` 加进 `DIR_EXCLUDE`：`--all-files` 路径下没有 git 的枚举面兜底，否则
  `.git/` 内部会被整体走进扫描面（含可能写着远端凭据的 `.git/config`）。
- **docs(runbook,#41)**: 修掉两条**与实物对不上的验收口径**（同批实测）：① runbook 前置验证
  第 4 步的敏感面残扫原本写"预期均 0 命中"却对**主线**执行——主线本就含内部词（实测
  `iwhalecloud` 相关 47 文件、浩[鲸] 12 文件，全部落在构建器的排除/改名/改写面内），该条判据
  拿来判主线**恒红**；现改述为"判据在 T'，机器化等价 = `verify_delivery.py` A4"，核对清单同行
  同步。② `docs/研发云集成改造方案.md` M0 验收记的同一句话加更正块（日期 + 实测数字 + 改述后判据）。
  另记 environment 事实：本仓库**当前一条 git 钩子都不执行**（`.git/config` 的本地
  `core.hooksPath` 指向 E→D 迁移后的死路径，git 静默找不到钩子），故本批全部门禁为手工补跑，
  已立 issue #53 并在 `AGENTS.md` 的质量门禁段写明自检命令（`git hook run pre-commit`）。
- **chore(secrets)**: `.secrets.baseline` 收编 v0.4.0 批次新增的 2 处测试夹具假 token
  （`tests/test_review_entry.py` 的 `test-token`/`placeholder-offline-smoke`，CI 检出
  hash 经 sha1 反推逐一对应，均为合成值）——CI Secret Scanning job 在发版 push 上变红，
  build job 被 needs 挡住。重生成时踩到引擎漂移坑：`gen_secrets_baseline.py` 用
  `shutil.which` 探测可执行文件，本机未激活 venv 时命中全局 1.5.47，产出的基线多收
  32 条跨版本发现并触发 pin-vs-baseline 锁冲突；第一版已丢弃，改用 `.venv\Scripts`
  置前（与 CI 同为 pin 的 1.5.0）重生成——diff 精确为 +2/-0，`--check` exit 0，
  `test_dependency_hygiene`/入口/文档同源 58 passed。

## [0.4.0] - 2026-09-20

### Added

- **feat(cli,report,deps,#26)**: 单故障复盘能力封装为可分发 skill（issue #26）——新独立入口
  `fault-review-single <urId>`（`src/cli/review_entry.py`，与 `python -m src.cli.review_entry`
  等价），一条命令产出 `review_<单号>.json`（给 LLM 读）+ `.html`（给人读）。本批四件事：
  ① **依赖面瘦身**：聚类族（`sentence-transformers`/`hdbscan`/`scikit-learn`/`umap-learn` +
  传递来的 torch）从核心集下沉进 `[clustering]` extra，`dev` 用 PEP 685 自查引用
  `fault-review-analyzer[clustering]` 保证版本区间只有一份事实源；缺件时报错走
  `src/utils/optional_deps.py::import_optional`（说清缺哪个包、装哪个 extra）。
  干净 venv 装 wheel 实测：`pip list` 48 包、零 torch。
  ② **渲染映射只留一份**：`PipelineConfig.extra_report_formats` + `PipelineResult.reports`，
  全部出自 `AnalysisPipeline._generate_result_report` 的一次 `render(fmt)`；产物后缀由
  `src/report/generator.py::REPORT_FILE_EXTENSIONS` 单表推导（此前 `--format html` 会产出
  装着 HTML 的 `.md`）。边界声明 `REVIEW_DISCLAIMER` 写进 `metadata.disclaimer` 与 HTML 页脚
  ——产物会被单独转发，手册不跟着走。
  ③ **默认值即复盘全链路**：随包 `src/cli/skill_profile.yaml` 打开两处 Delphi 复审，reviewer
  的 `model` 故意留空（写死公司网关模型名等于给别的团队埋一条"复审全 diverged 其实一次没跑"
  的静默失败）。凭据缺配在启动就拦：`_preflight_or_exit` 对"要 LLM 没 key""`--no-llm` 却
  显式点 `--delphi-review`"给退出码 2，不给"跑完十几分钟拿一份哑产物"的余地。
  ④ **交付文档 + 同源锁**：`skills/fault-review-single/{SKILL.md,使用说明.md}`（含无令牌时的
  离线自检路径 §4、产物 15 键解读 §5.1、排障对照表 §9、T1~T12 手工清单 §11）；
  新 `tests/test_skill_docs_sync.py`（27 条）把手册里的 flag/环境变量名/退出码/格式词表/
  产物顶层键/依赖面声明/抄录的配置档逐一对到代码上，新 `tests/test_review_entry.py`（19 条）
  锁入口契约。新锁全部做过反证（定向破坏 → 逐条 RED → 文档 SHA256 还原 True）；其中
  "变量改名成 `STANDARDS_DATA_DIRX`" 第一次破坏只被 env 锁抓到，据此把 §2 的承诺断言从
  子串改成词边界。非 e2e 口径 2234 passed / 93 deselected。
- **feat(knowledge,cli,#26)**: 补上干净 venv 实测抓到的交付缺陷——`packages = ["src"]` 使
  wheel 不含 `data/`，pip 装完规范库目录必然不存在，而修前只有一行 WARNING 便照常产出
  `standard_matches` 空白的产物（"没有规范可比"被伪装成"这单没违规"）。现由
  `StandardsManager._get_default_data_dir` 优先读 `STANDARDS_DATA_DIR`（新增 `data_dir`/
  `rule_count` 两个只读属性），入口 `_preflight_standards_or_exit()` 在规则数为 0 时退出码 2
  并留可执行指引（实测安装态 exit 2 且不落任何文件；指向规范目录后 exit 0）。**有意不加绕过
  开关**：少了章节的产物不会因为命令行多一个 flag 就变诚实。规范库本身怎么对外分发属数据
  治理决策，已另立 **#48**（方案 A/B/C 与各自代价见该单）；"降级状态写进产物本体"另立
  **#49**（本批只在回显与退出码上降级，产物本身不带降级标记——手册 §12 已把这两条列为
  已知限制，别当 bug 报）。
- **test(scripts,#26)**: `sample_data/cache.db` 的 commits 此前只有 `diff` 字段，任何经
  `TaskInfo(**cached)` 的读取都死在 pydantic 必填校验上——于是"新团队没拿到 token 时先自检"
  这条路一直是断的，且报错长得像代码坏了。补齐形状并由
  `tests/test_review_entry.py::TestOfflineSmokeFixture` 锁住（只读 URI 打开，跑完样本库
  SHA256 不变）。

- **test(deps)**: `tests/test_dependency_hygiene.py` +1 用例（全量 2181 → 2182）：
  `TestSecretsPinMatchesBaseline::test_detect_secrets_pin_equals_baseline_version`——
  pyproject 里的 `detect-secrets==X` 必须等于 `.secrets.baseline` 的 `version` 字段，
  守"升级只改一边"这半边漂移（不一致时 CI 的 `--check` 直接 exit 2）。反证已做：把锁改成
  `9.9.9` 即红并打印两侧版本对照。该用例的 docstring 明写自己**抓不到**本次真正的形态
  （"锁了公共索引上不存在的版本"只有 CI 的 `pip install` 能发现），免得后来人把它当全宇宙门禁。

- **test(scripts)**: `tests/test_scripts_type_scope.py` +1 用例（该文件 6 → 7，全量 2180 → 2181）：
  `TestScriptsDeclaredDependencies::test_no_undeclared_third_party_import`——tracked `scripts/*.py`
  的第三方 import 必须落在 pyproject 声明面内。判据用 `importlib.metadata.packages_distributions()`
  反查"模块由哪个包提供"，而不是手写 module→包名别名表（`dotenv`→python-dotenv、
  `sklearn`→scikit-learn 这类表写一次就开始腐烂）；未安装的模块反查为空，同样判未声明。
  这是 type job 的**互补面**：`mypy scripts/` 只保证类型可检查，不保证依赖存在。
  反证已做：往 `resolve_cos_images.py` 追加 `import requests` → 该用例精确红并点名
  `['requests']`（**首次反证是无效的**：PowerShell 的 `-replace '^import httpx$'` 未开
  multiline，模式没匹配上、文件没被改，于是"注入后仍绿"——改用 `Add-Content` 追加并先
  `Select-String` 确认改动真的落盘，才拿到这次的红）。

- **docs(roadmap)**: 新建 `docs/ROADMAP.md`——面板处置判据表（§0：七种情形 → 动作映射，关单必须留
  逐条 AC 的判据注释、人工验收类永不因"看起来测过了"而关）+ 收纳 6 条从未开工的特性（§1~§6，
  每条写「当前代码已具备什么（实测 `file:line`）/ 缺口 / 重启条件」）+ §7 刻意不关清单。
  立此文档时顺带纠偏三处"面板里的假现状"：**#16 的图片读图早已在生产链路**
  （`src/analyzer/image_evidence.py:118`/`:163`，调用点 `preprocess.py:88` 与 `analyze.py:272`），
  未开工的只是"入向量空间"；**#25 的异步作业子系统已存在**（`src/api/routes/reviews`、
  `job_runner`/`job_store`/`notifier`/`worker_lease`），关掉后重启须以 #36 的装载面为硬前置。
- **issue(chore)**: 批次 12 面板处置——**关 8 条**（#11/#8/#10/#15/#16/#23/#24/#25，每条附逐条 AC
  判据注释，其中 #8 的"删除行语义"缺口以注释指向已另立的 #29）、**收窄 1 条**（#18 四条 AC 实测
  1 达成 3 未达成，UI 只有帕累托 `go.Scatter` 折线、无 `download_button`，故改标题换正文成剩余缺口）、
  **加注 2 条**（#1/#2 写明边界与阻塞源）、**新立 2 条**：#42（`src/` 内 17 处 `# type: ignore`
  实跑 `--warn-unused-ignores` 抓到 **8 处已失效**，配置未开该开关所以无人报错）、
  #43（`ClusterScatterVisualizer` 含 UMAP 与 `_build_hover_text` **生产零引用**，只有自身 9 个测试
  在用——它正是 #18 AC1 未达成的真因）。面板 open 32 → 26。

- **test(scripts,ci)**: 批次 11（M2 CI 拆五 job + M1.3 runbook 脚本化）锁面 **+3 文件 / +24 用例**
  （非 e2e 口径 2180 passed / 93 deselected、覆盖率 88.89%；含 e2e 为 2273，与上批 2249 的差 24
  即本批新增）。① 新 `tests/test_scripts_type_scope.py`（6）：`mypy scripts/` 转硬门禁后的豁免边界——
  条目数只准变短（上限 2）、只准豁免 `scripts/` 直属模块、条目指向的文件必须仍存在、豁免文件必须同时
  在 `[tool.ruff] exclude` 内（让 pyproject 那句"与 ruff 同一批文件"成为可验证命题而不是注释许愿）、
  `scripts/temp/` 必须在 mypy `exclude`（未跟踪草稿只存在本机，不排除就是"本地红 / CI 绿"）。
  反证两次：复制一条既有豁免 → 精确红在"条目从 2 涨到 3"；把条目换成 `scripts.*` → **起初漏过
  "禁止通配"那条断言**（去掉 `scripts.` 前缀后只剩 `*`，不含点），只被"文件必须存在"以
  "指向不存在的 scripts/*.py" 的误导性报错顺带拦下，据此把通配拆成独立判据（字符集 `*?[`）并复跑到
  该当的用例报红。② 新 `tests/scripts/test_gen_secrets_baseline_check.py`（7）：`--check` 五条契约
  （基线外新 finding → 1 且点名文件；全已知 → 0；**同 `(filename, hashed_secret)` 只挪行号仍为 0**；
  基线缺失 → 2；工具版本与基线版本不一致 → 2 且不得报成"新密钥"；`--check` 必须在写盘前短路）。
  反证：把版本比对改成恒假 → 版本用例立即红且 stdout 打印"✅ 基线核对通过"——正是本门禁要防的静默放行。
  ③ 新 `tests/scripts/test_delivery_policy_consistency.py`（11）：交付账本自一致性——必须入包的面
  （`MUST_INCLUDE`/`REINSTATE_FILES`/`OVERRIDE_FILES`）不得同时被排除、`INTENTIONAL_DIFF` 不得含被排除
  路径、**`OVERRIDE_FILES ∩ INTENTIONAL_DIFF = ∅`**（锁住本批真实踩到的耦合：把某路径从覆盖里摘掉就
  立刻制造一条新差异，必须同步登记）、两个 oracle 对照面互斥、例外放行仍对应一条真实排除、清单路径
  仍存在（`OVERRIDE_FILES` 与 `ORACLE_ONLY_ALLOWED` 不参与存在性检查，理由写进 docstring——前者含
  主线本就不有的交付专属文件）。反证：把 `.secrets.baseline` 加回 OVERRIDE → 互斥用例精确报红。
- **ci(actions)**: 新增 `.github/actions/setup-env/` composite action——五个 job 此前各抄一份
  "装 Python + 装依赖 + 缓存"，版本与安装参数一旦漂移就会出现"lint 用的解释器和 test 不是同一个"
  这类无从解释的红；pin 的解释器版本与依赖安装参数从此只有一处。

- **test(api,feedback)**: #17 批次 **+1 文件 / +7 用例**（含参数化展开；全量 2249 passed、
  覆盖率 89.09%、7 条基线不变）。① 新 `tests/api/test_route_shadowing.py`：
  遍历 app 全部路由，任何**后续**的纯静态路径都不得被**前面**的参数化路径匹配到——这类缺陷不锁住
  就会在每次加路由时重演。展开路由必须兼容新版 FastAPI 的惰性 `include_router`（实测
  `len(app.routes) == 13`，其中 12 个是 `_IncludedRouter` 占位，直接遍历一条业务路由都看不到，
  守护测试会**静默空转**），因此按能力而非类型筛选，并加 `_MIN_ROUTES` 兜底断言。
  ② `TestGetRecurrences` **+3**：`/recurrences` 此前**零测试**；happy path（两条同标题 → 1 个模式、
  `occurrence_count == 2`）、不相似 → 0 模式、`test_detection_does_not_block_the_event_loop`
  （把 `detect` 换成 0.4s `time.sleep` 并数心跳；反证：退回同步调用时 `ticks == 0`）。
  ③ `test_embedding_unusable_inside_event_loop_warns_once`：断言**级别必须是 WARNING** 且恰好一条
  （降级成 DEBUG 仍等于静默；两两比较是 O(n²)，逐对刷会淹掉日志），反证为把 warning 改 debug 立即红。
- **test(report,analyzer)**: #14 快照批次 **+11**（全量 2250 passed、覆盖率 88.78%、7 条基线
  入库）。① `tests/test_snapshots.py` **整体重写**（8 用例 / 7 条基线，替掉原 3 用例）：单故障
  报告的 markdown / HTML / JSON 三形态 + 空产物 + 批量报告，输入是**生产真实形状**（segments /
  improvements / violations / code_change_analysis / standard_matches / conclusion_review /
  delphi_review 逐章节覆盖），而不是旧测试手工拼的最小 dict；`LabelGenerationResult` 与
  `RootCauseAnalysisResult` 各锁**整个 `dataclasses.asdict(result)`**（AC#3 此前完全不存在，旧
  labeling 快照只挑 4 个字段——结果模型加字段、改名、换语义都测不出来）。时间戳改为**冻结
  `ReportGenerator._get_timestamp`**，不用事后正则洗：故障单正文本身就含日期，洗时间戳会连真漂移
  一起洗掉。② `tests/report/test_output_surface.py::TestRootCauseEvidenceShape` **+5**：str→单条、
  多行按行拆、list 保序去空白、None→`[]`、**归一不得改写调用方 dict**、violations 的证据刻意
  **不**归一（`violation_detector` 有意 join 成整段，模板已兼容，越界即双份口径）。
  ③ 行为锁用断言而非快照：`test_string_evidence_renders_as_one_bullet`——要防的正是"快照把
  缺陷认成基线"。
- **test(utils)**: #12 收尾后由本批全量回归抓回的死 handler 补锁
  `tests/utils/test_logger.py::TestSetupLoggingContract::test_sink_survives_the_stream_it_was_configured_under`
  **+1**：装配之后把当时的 `sys.stderr` 关掉再打日志，输出必须落在**写入时**的流上且不得出现
  `Logging error`。实测把 sink 换回 `sys.stderr` 该用例立即失败，症状与生产一模一样。
- **test(utils,analyzer,api)**: #12 日志接线批次的测试面 **+44**、作废旧用例 21（全量 2239 passed、
  覆盖率 88.78%）。① `tests/utils/test_logger.py` **整体重写**（34 用例，替掉原 11 条"调用一下不抛
  异常"式断言——那种写法正是"JSON 形态写了三年从未生效"没人发现的直接原因）：contextvar 的绑定 /
  继承 / 异常还原 / asyncio 任务隔离；console 行里 grep 得到 correlation_id、JSON 行可
  `json.loads`、`logger.exception` 保住完整 traceback；配置层与装配层的取值集合同源（`LOG_FORMAT`
  env → `LoggingConfig` → `setup_logging` → stderr 与文件**两侧**都按 PROD JSON 出字；
  `load_logging_config()` 与 `load().logging` 两条读法必须相等；无关段脏值不得拦住日志装配；
  `LOG_FORMAT=yaml` 必须当场拒）。② **三道防复发结构锁一律走 AST**：全仓只有 `src/utils/logger.py`
  触碰 loguru handler、只有 `server.py` / `config_entry.py` 两个进程入口调 `setup_logging()`、
  已删的 `setup_logger` / `get_logger` / `StructuredLogger` / `get_correlation_id` 不得复活。
  不能用文本正则：模块与模型的 docstring 本来就要写这些历史名字来解释取舍，扫文本会把
  "说明为什么删"判成"又有人用了一遍"（与 #9 门禁里 `# noqa` 误报同一类坑）。③ 跨模块传递只有站在
  别的模块里才证明得了，生产侧锁因此放在被接线的模块：
  `tests/analyzer/test_pipeline_refactored.py::TestCorrelationIdBinding` **+5**（三个 pipeline 入口
  各绑一个 id、`run_batch` 三单共用一个 id、外层已绑则继承不重置、pipeline 自己的日志行确实带 id；
  观测点站在**被委托出去的** `FetchHandler` 内读 `current_correlation_id()`，读到非空值同时证明
  "编排进了 with 块"与"字段跨模块可见"）、`tests/api/test_job_runner.py::TestCorrelationIdScope`
  **+2**（同作业两单与 job_runner 自己的 `"Job task crashed"` 行同 cid、两作业并行不串台）、
  `tests/api/test_middleware.py::TestRequestCorrelationId` **+3**（响应头 `X-Correlation-ID` 与日志
  同源、401 拒绝路径的 warning 归同一 id、两次请求各自成段）。④ 删 `tests/test_logger_enhanced.py`
  （8 用例，全部围绕已删 API）与 `tests/test_utils.py::TestLogger`（2 用例）——同一职责留两份测试
  就是留第二份事实源，改 API 时它们只会互相打脸。
- **test(analyzer)**: #9 异常体系批次新增 `tests/test_broad_except_hygiene.py` **+8** 与
  `tests/test_llm_provider.py` 的 `TestGenerateFailureSemantics` **+6**（全量 2216 passed、
  覆盖率 88.70%）。① 卫生门禁三条：`src/analyzer/**` 的 24 处 blind except 逐个必须带
  `# noqa: BLE001` **加非空理由**（数量还锁等值 24——加一处就得写理由，减一处要下调基线）；
  接住的异常必须被"处置"——就地 `raise`、记日志、或把异常对象存下来交出去（`close()` 的
  "关完全部资源再上抛首个错误"属第三种）；降级消息串不得混用 `{}` 与 `{name}` 占位符
  （loguru 会把整条日志吞成 handler 内部错误，本批新增告警时真踩过）。② **异常类必须挣到
  自己的位置**：`src/core/exceptions.py` 每个类要么在 `src/`+`scripts/` 有 raise 点，要么进
  豁免表并写明"失败当前怎么表现"；豁免表只减不增，再建一个没人抛的装饰类会直接失败
  （#30 跟踪清账）。③ `LLMError` 的失败语义用例：可重试故障试满 3 次后 `raise ... from`
  保留原异常、不可重试故障 1 次即上抛不烧配额、一次失败后成功不得报成失败、连续空响应降级
  但必须留告警、`choices` 为空的畸形响应等同空响应、错误消息与 context 不含 prompt 正文。
- **test(analyzer)**: #13 收口第四步的测试面 **+49**（全量 2195 passed、覆盖率 88.58%）。① 新增
  `tests/analyzer/test_handlers_review_reuse_standards.py`（25 用例，满足 #13 AC「每个 Handler
  有独立单元测试」）——不经过 pipeline 直接驱动三个新 handler：复审两域的四种结局（无复审器→
  返回 `None` 让调用方原样保留、共识误报→撤销并落 `review["revoked"]` 审计、全单撤销→
  `pending_rebuild`、部分撤销→保留其余并附 `deep_impact`）、证据入口逐位锚定（`build_violation_fault_info(task_data)`
  与 `build_conclusion_fault_info(task_data, image_evidence)` 的实参断言，INV-3 锚定面与脚本侧同源）、
  `reviewer_error` 的可观测性（全专家失败才标注，掺进一条真实意见即消警）、缓存清单三态（无缓存 /
  读失败降级空列表 / 工厂每次重解析）、复用命中回传四字段与 `reused_from.source == "issue_no"`、
  主单结论缺失不复用、空查询不建 matcher、规范查询文本由**结论**构成且不足 100 字才补描述。②
  `test_pipeline_delegation.py` +24：`_build_standards_query` 进委托表；新增
  `TestOrchestrationOnlyDelegates`——四个"handler 返回 None 或需解包写回"的委托逐个锁「调用确实
  发生 + 字段落点正确 + 门控不误触依赖」（`_DELEGATES` 的结果透传断言对它们不适用）；
  `_UNIQUE_STAGE_MARKERS` 加 3 条新 handler 专属文案；反孪生锁 +4：pipeline 源码不得再出现
  `DuplicateDetector`/`candidate_from_task`/`FAILURE_REASON_PREFIXES` 与各步指纹、`recommend_measures(`
  在 `src/` 与 `scripts/` 的唯一读者就是 `regenerate_improvements` 自己、
  `_get_improvement_recommender`/`_get_cache_tasks` 不再存在、三个校正脚本必须复用唯一口径。
- **test(analyzer)**: 新增 `tests/analyzer/test_pipeline_delegation.py` **+24**——#13 双实现回归锁，
  分两层。①行为层：7 个步骤方法逐个在 handler 实例上挂 spy，断言调用真的转发过去；②结构层：用
  AST 统计 pipeline 侧方法体的**代码行数**（签名/docstring/注释不计）≤20 且必须同时出现
  `_get_*_handler()` 与目标 handler 方法名——实现被复制回 pipeline（就是本批修掉的那种做法）
  立即变红；③全仓唯一性：`src/analyzer/orchestrator.py` 不存在且不可导入、pipeline 模块不再自带
  `_LLMClientAdapter`、复盘结论映射与报告兜底填充句按 `rglob` 计数各只有一份；④注入契约：先委托
  再替换 `pipeline._root_cause_analyzer` 等字段，下一次委托必须把新实例推进 handler（时序不能反）；
  ⑤需求链三用例：采集被调用且 ctx 透传进 `FaultAnalysisInput`、API 不可用时渲染出"证据缺失声明"
  而非"（无关联记录）"、采集异常降级不阻断分析。
- **test(analyzer)**: #13 收口第二步的测试面 **+35**。① 新增 `tests/analyzer/test_handlers_preprocess_cluster.py`
  （22 用例，满足 #13 AC「每个 Handler 有独立单元测试」）——**不经过 pipeline** 直接驱动两个 handler：
  图片证据的三条路径（有证据须同时追加 `image_evidence` 段并同步 `combined_text`、无证据不得改动
  任务、读图异常降级为空串而非向上抛）、`to_result_dict` 的键集合契约、`build_cluster_texts`
  的"有提交但 diff 全空不得谎报 `code_change_enhanced`"、commits 字段映射逐键核对、
  `assign_clusters` 必须收到 `np.ndarray`、簇标签的 summary/labels 兜底与"单簇失败不牵连其他簇"、
  `build_result` 的完整键集合与 `text[:200]` 有界回传、依赖未装配时 `_build` 立即报错。
  ② `test_pipeline_delegation.py` +13：`_enrich_with_image_evidence`/`_generate_cluster_labels`
  进委托表；三条**步骤专属文案**（`"source": "cos_images"`、`[代码变更分析]`、噪声点文案）按
  `rglob` 断言全仓唯一且必须住在 handler 文件；`_prepare_task_data` 的四步写入顺序锁；
  `ClusterHandler` 依赖工厂的"先建 handler、后 patch"时序锁（正是上面判据 ② 的复发防护）。
- **test(analyzer)**: #13 收口第三步的测试面 **+33**（全量 2146 passed）。① 新增
  `tests/analyzer/test_handlers_code_analysis.py`（24 用例，#13 AC「每个 Handler 有独立单测」）——
  不经过 pipeline 直接驱动 `CodeAnalysisHandler`：8 键提交映射逐键核对（含 `time=None` 落空串而
  非字符串 `"None"`）、业务规则 1 的四象限（`is_commit_code` × 有无 commits）、新增行证据口径、
  `build_analysis` 的"LLM 文本既并进人读摘要又单列机器可读键"、`rule_details` 逐规则对齐与
  `violated_rules` 兜底拆分（`"J000066:empty_catch"` / 裸标签两种形态）、LLM 的四条降级路径
  （无 provider / 无 diff / 结果截 500 字 / 调用异常只记 warning）、依赖未装配立即 `RuntimeError`、
  provider 只建一次（每次新建会把连接泄漏给 `close()` 收不到的地方）。② 委托表补
  `_detect_violations`/`_llm_analyze_code_diff`（行为 + 结构两层锁各 2 条），新增
  `TestCodeAnalysisOrchestration` 4 条：pipeline 侧不再出现 `extract_added_lines` 与
  `_collect_diff_content`、门控为假时**不触碰任何分析依赖**（`_code_change_analyzer` 仍为 None）、
  两个步骤注入点必须仍走 pipeline 方法名、纯删除 diff 不得送初筛；`_UNIQUE_STAGE_MARKERS` 加
  `"files_changed": commit.changes` 与 diff 分析 system prompt 两条文案唯一性锁。③
  `test_material_parity.py` +1：初筛证据文本 == 违规域 `code_snippet`（rank-5 只收敛了复审侧，
  初筛侧漏网的那一份从此有锁）。
- **feat(scripts)**: M1.2 正式验收落地——新增 `scripts/verify_delivery.py` 执行差分证明断言
  A1–A5（A1 diff ⊆ `INTENTIONAL_DIFF`、A2 oracle-only ⊆ `ORACLE_ONLY_ALLOWED`、
  A3 `MUST_INCLUDE` ∪ `REINSTATE_FILES` ⊆ T'、A4 构建器 fail-closed 残扫、A5 两次构建同
  tree hash）；`scripts/delivery_policy.py` 入库三份清单（48/4/1，全部带理由注记）并自排除
  三件交付工程脚本（policy 含全量真实单号映射表，"映射表不随包"口径，同
  `sanitize_output.py`）。实测（方案文档 §M1.2）：tree `962d6124…` 433 文件；equal 364 /
  diff 48 / T'-only 21 / oracle-only 4 与 M1.1 实测完全一致，清单零越界零陈旧，A1–A5 全绿。
  另：构建器 `git hash-object` 失败时改带 path/bytes/stderr 上下文报错。
- **feat(scripts)**: M1.1 脱敏构建脚本化——新增 `scripts/build_delivery_tree.py` + 唯一政策输入
  `scripts/delivery_policy.py`，以**入库显式清单**（排除 105 / 改名 4 / token 改写 81 / 版本覆盖 8，
  全部带 oracle 证据注记）驱动构建脱敏交付树 T'，取代不可重放的"两树 diff + 手工改写"。
  fail-closed 自检：MUST_INCLUDE 20 功能文件齐备（含 §1.1 🚨 异步作业子系统）、未知真实单号 0
  （含票号正则扫不到的非 11×8 形态）、敏感词残扫 0 命中、重跑同 tree hash（临时 index +
  `git write-tree`，无时间戳）。实测 tree `287c9020…` 433 文件；vs oracle `a0aedc7`：
  equal 364 / diff 48（master 演进 27 + 交付侧结构性重构 21）/ T'-only 21 / oracle-only 4，
  差异全部落 §M1.2 二次改判后的有意差异清单。顺带修复 oracle 缺陷：T' 补回
  `scripts/regenerate_improvements.py`（oracle 漏带，否则 fresh clone 的 pytest 收集期
  ImportError）。同步更新方案文档 §M1.1（✅ 已落地）与 §M1.2 验收口径（改写集 109 =
  60 硬相等 + 48 清单 + 1 个 AGENTS.md 按脱敏清单 §2 排除）。
- **feat(analyzer)**: M1.0 hunk 级回并 pre-share 前置修复（rank-2/4/5）+ githooks 可执行位——按
  `docs/研发云集成改造方案.md` §M1.0 从 `fix/pre-share-blockers`（5f2b16b）的两笔混合提交
  （`e1a962c`/`4760237`）摘取 rank-2/rank-5 文件集：**18 文件整取 + `pipeline.py`/
  `rerun_conclusions.py` 手合并**，门禁面（`githooks/gate-8.sh`、`.gitleaks.toml`、
  `.secrets.baseline`、`src/config/*`、`src/analyzer/llm_provider.py`、`pyproject.toml`）零夹带
  （收口断言①：staged 内容 diff = 0，`gate-8.sh` 仅权限位变化），`image_evidence.py` 未随迁
  （`material.py` 只把它当入参，避免 +253/-83 及其 236 行测试的范围膨胀）。**rank-2 原子写**：
  新增 `src/utils/atomic_io.py`（临时文件 + `os.replace` + 可选写前备份），11 个批量脚本统一
  `atomic_write_json` 落盘（断言② `grep -l atomic_write_json scripts/*.py` = 11），裸
  `open("w")+json.dump` 在进程中断/磁盘满时半截 JSON 被静默当"未完成"重跑并无备份覆盖的持久化
  通道缺陷就此关闭；附 `tests/utils/test_atomic_io.py`、`tests/scripts/test_run_all_parallel.py`。
  **rank-5 证据同源**：新增 `src/analyzer/review/material.py` 单一入口，`pipeline.py` 违规域/
  结论域两处 fault_info 组装改调 `build_violation_fault_info`/`build_conclusion_fault_info`
  （结论域透传 `result.image_evidence`），`rerun_conclusions.build_fault_info` 收敛为薄封装，
  附 `tests/analyzer/test_material_parity.py`——消除"pipeline 结论域只取新增行、缺 image_evidence，
  INV-3 锚定面偏小把 refuted 降级为 insufficient_evidence 而静默误撤有效结论"的结构性分叉
  （仓库自身测试曾实证 88 条/次误撤）。**rank-4 退出码**（随 `rerun_conclusions` 同文件带回）：
  无输入/有失败退出码非零，`--out-dir`/`--cache-db` 参数化；`extract_product_line_map` 移除个人
  机器绝对路径（改 CLI 位置参数/`PRODUCT_LINE_SRC_DIR` 环境变量）。**两条刻意不取**：分支侧
  `tests/scripts/test_rerun_conclusions.py` 是把主线已修的三键写回契约倒退回两键（`improvements`
  随新结论重算保留，主线上测试文件未动）；`pipeline.py` 真实单号注释 11964851 的占位化属交付面
  动作，主线保留原文。**githooks 权限位（改造方案 §4-8 收口）**：`githooks/` 20 个 `.sh`
  100644→100755（断言③，content 零变化；runbook"hook 可执行位"核对项；当前不致断——钩子以
  `source`/显式 `bash` 加载——但按路径直调的 CI/fork 调用方需要它）。同批验证 **M0 落地**：
  gitleaks 8.30.1（winget 便携包）入会话 PATH 后 **Gate 8 首次真跑扫描**（"No secrets detected"），
  先前"本机缺 gitleaks"前提失效。验收：ruff + mypy 全绿；material_parity/test_rerun_conclusions/
  test_atomic_io/test_run_all_parallel/test_conclusion_reviewer 共 72 passed；全量门禁 Gate 5
  结果见本提交流水。同批记录：§6-7 go 兑现、§6-8 裁定落地（用户："docs 目录下的信息不要删除，
  而是归档留存"——`docs/task-api-specs/*` 改名留存与 `docs/规范库内容.txt` 保留改写按保留处理，
  计入 M1.2 oracle 集与有意差异清单）、删除 `复盘数据归档-20260907/` 旧归档（仅留 20260908）、
  清理已合并/过期 worktree。**交付专属文件 10 → 5**（实测：4 条 `docs/task-api-specs/*` 改名路径 +
  `githooks/pre-commit`；方案原预估"降至 4"漏数了 pre-commit，已按实测更正），
  两树改写集 122 → **109**（13 个整取文件与交付 blob 恰同而收敛、18 个仅权限位归零，
  M1.2 比对集以现算 109 为准）。
- **docs(plan)**: `docs/研发云集成改造方案.md`（v2）——把"研发云集成改造"从意向拆成 M0–M5 六个带验收标准的里程碑，全部结论按 `file:line` 实测取证。核心判定：`src/api/` 的异步作业子系统（幂等接单/两层进度/lease 门控崩溃恢复/CAS 取消/质量门/原子终态导出 + 7 个 HTTP 端点）已足以承载平台自动触发，改造不需新写作业框架，缺的是部署形态、入站通道与写回授权。
  **v2 对 v1 的两处改判均由新增实测触发**：① v1 称"交付分支 `internal-open-source` 已彻底脱敏，故可按 `docs/release-runbook.md` 直接重建单提交"——脱敏内容经复核**大体成立但有例外**（内网域名 0 命中；`11[0-9]{6}` 仅命中脱敏正则本体与两个合成号；`swagger.json`/`生产环境api.txt`/`config/config.yaml`/`.env`/`task_117*.json` 均不在树内；例外见下"自我更正"清单之 `docs/task-api-specs/*`），但**构建流程不成立**：交付树与主线为**双向分叉**（主线有而交付无 127 条路径、交付有而主线无 10 条路径（6 净新增 + 4 改名且改写）、406 个同名文件里 **122 个内容被改写**、另 18 个仅权限位不同），而 runbook 构建第一步写的是 `TREE=$(git rev-parse HEAD^{tree})`、核对清单「树与主线差异受控」一项还要求两树"相等"，即 runbook 记载的流程**从未产生过当前这棵交付树**。照它重建会把 A 类数据（含 3.25 MB `swagger.json`、真实客户故障 JSON）整体带回交付包，同时丢掉主线尚未持有的 `atomic_io.py` 等修复——现有干净树实为一次手工脱敏的**孤儿提交**。故 M1 由"跑一遍 runbook（1 天）"改为"先把脱敏构建脚本化"（M1.1 新增 `scripts/build_delivery_tree.py`，M1.2 以"与已知良好树 `a0aedc7` 逐 blob 相等 + 重跑幂等"作硬验收，2–3 天；**该 M1.2 口径随后又被改判，见 Fixed 节的"交付分支缺整个异步作业子系统"条目**）。② 硬阻塞由一个变两个：本机缺 gitleaks ≥8.19（卡门禁三件套）＋脱敏构建未脚本化（卡 M1 建仓）。
  同步更正 v1 自身的**四处**断言（`docs/研发云集成改造方案.md` §1.1"自我更正"清单 + 方法论收口；
  该清单现为**五处**，第 5 处更正的是 v2 自己的 M1.2 验收基准，见本节"M1.2 原验收口径作废"条目）：曾记"`docs/规范库内容.txt` 不在交付树中"，实为**在树内但 blob 与主线不同**（`a57484f` vs `41863c4`，改写形态分发），脱敏清单 §2 该项风险未消除；`data/**` 整目录"不在树内"亦不成立（`java_coding_standards.json` 在树内且被改写）；**新增**——曾记 `docs/研发云API/*` 不在树内，实测**按路径成立、按内容不成立**：同一 4 份规格以改名后的 `docs/task-api-specs/*` 留存（各 1 端点、约 23 KB），脱敏仅置空 `host`/`schemes` 并替换文档域名，端点路径/`operationId`/参数名/内部请求头原样保留。三处同源皆为"否定式断言未经 `ls-tree` 逐项核验"，故收口规则改为**按 blob 而非按路径判定交付面**。另查明 6 个交付专属文件**横跨两笔混合提交**——`e1a962c`（38 文件/+3201）与 `4760237`（47 文件），且两笔都把 rank-2 原子写、rank-5 证据同源与**门禁三件套**（`githooks/gate-8.sh`、`.gitleaks.toml`、`.secrets.baseline`）捆在同一提交里，故 M1.0 既不能整笔 cherry-pick 也不能按文件拷，须 **hunk 级摘取**（rank-2 实为 11 个脚本的原子写收敛，非单点），并列入 §6 新增待裁决项：要求先落地 M0（装 gitleaks）以便机器证明摘取未夹带门禁面。phase-6 的 `1892 passed/9 skipped` 与门禁 `1862 passed/85 deselected` 口径不同（是否含 e2e），不可据此断言测试数漂移，"固定基线命令"列入 M2。另含自动触发前必须修的缺陷清单（缺 LLM key 静默假成功、11 个脚本原子写契约不一致、`config/config.yaml` 零读者与 `.env` 按 cwd 解析导致配置面为假、`ConfigValidator` 死代码、`.gitleaks.toml` 免扫 `.env` 本身、`.secrets.baseline` 空壳），及脱敏清单 §6 三项待裁决的处置建议 + 新增第 7 项（M1.0 的 go/no-go，建议排在 M0 之后）。另在 `参赛材料/核心代码提交包脱敏清单.md` §2 就地标注**两项"判排除、实际未执行"的偏差**（上述 4 份 API 规格、`docs/规范库内容.txt`）并附实测数据，改造方案 §6 相应新增第 8 项待裁定、§8 关键路径由三条增至四条——这两处的收录政策必须先定，才能确定它们是否进入 M1.2 的 122 改写 blob oracle 集与有意差异清单，否则等于用验收锁死一个未经批准的收录范围。runbook 流程与实物不符单独记为流程文档债 **D-R1**，不混入"自动触发前必须修"的结论库污染清单。同批补交 `.sprint-state-archive/sprint-20260902-77/`（19 个文件）——该 sprint 审计记录此前只移动未提交，与已入库的 sprint-20260826-62 形成断档。

- **chore(repo)**: 参赛材料与归档脚本入库，复盘数据本体永久排除——`参赛材料/` 5 份文档（对比分析报告、参赛陈述、核心代码提交包脱敏清单、演示环境与数据说明、视频简介脚本）纳入版本跟踪；`scripts/export_review_archive.py`（归档导出：xlsx 9 sheet + 单单 HTML + manifest 校验和 + zip 分发包）与 `scripts/compare_ai_vs_manual_review.py`（AI 与产品线复盘结论口径对比）此前是工作区散落文件，归档产物与对比结论均无版本依据，现补入。`复盘数据归档-20260907/`、`复盘数据归档-20260908/` 数据本体（真实客户故障数据，脱敏清单第 1 节 A 类）与两个 ~47MB zip 改为 `.gitignore` 排除，仅例外保留各目录的《归档说明.md》作为数据来源与再生成步骤的凭据；排除规则写为 `复盘数据归档-*/*` 而非 `复盘数据归档-*/`——目录级排除会阻止 git 下降进目录，使 `!` 例外规则静默失效。入库前逐份扫描结论：内网域名仅 1 处且出现在脱敏清单自身的描述行、无凭据明文（Gate 8 因本机未装 gitleaks 而 SKIP，故以人工正则扫描补足）。真实单号的分布经复查**比初判更宽**：除对比报告的案例标题（清单第 70 行认定内部材料可保留）外，两份《归档说明.md》自身即含真号（`progress_11757372.json` 文件名引用、`11820145`、`11843609`），同批入库的 sprint 归档 `design.md` 亦含 `11955497`/`11757372`。本仓 GitHub 为 private，此分布属已知可接受范围，但意味着这些路径**全部落入交付分支重建的排除面**——已在改造方案 M1.1 的排除清单中逐项显式列出，不得凭"说明文档"之名默认放行。两个脚本按项目风格 `ruff format`（纯排版，0 行为变更，`--help` 冒烟通过）。已知遗留：`compare_ai_vs_manual_review.py` 默认源仍是 `E:\work\...` 本机绝对路径（清单第 2 节 B 类待办"本机绝对路径改为默认相对路径"未做，改了会使 `output/ai_vs_manual_comparison.json` 无法凭默认参数复现，需先落地路径配置）；6 处 mypy `Value of type "object" is not indexable` 已在入库时修掉（`summary` 补 `dict[str, Any]` 注解）——注意 xp-gate 对**暂存 .py 文件**跑 mypy 且 fail-closed，"CI 只查 `mypy src/`、脚本可不修"的判断是错的，本条目首次提交即被该门禁拦下；两脚本无配对测试，Gate 5 仅出 WARNING（一次性导出/对比脚本，暂不补测）。

- **chore(security)**: 从 `fix/pre-share-blockers` 甄别回并安全治理资产（非整枝合并）——`scripts/sanitize_output.py` + 27 项测试（`output/` 分享前脱敏：单号一致性映射/邮箱/私网 IP 打码，内网域与客户名经 `SANITIZE_INNER_DOMAINS`/`SANITIZE_CUSTOMER_NAMES` 注入，脚本零硬编码机密，把 AGENTS.md 原有"分享前需脱敏"从承诺变成可执行）、`scripts/gen_secrets_baseline.py`（跨平台生成 `.secrets.baseline`）、`sample_data/` + `scripts/gen_sample_fixtures.py`（**合成** fresh-clone 冒烟 fixture，令"禁止提交生产故障数据"有可替代品；离线链路实测 `align_duplicate_conclusions --dry-run` 复用 1 对 900001/900002）、`.gitattributes`（`*.sh text eol=lf` 等——CRLF 会让 xp-gate shell 钩子在 Linux/macOS 因 `\r` 整体失效）、`docs/release-runbook.md`（交付分支构建流程）、dev 依赖补 `detect-secrets>=1.4.0`。**刻意未回并**：Gate 8 fail-closed、`.gitleaks.toml` allowlist 收紧、CI `security` 全历史扫描 job 三件套——三者互相牵连且以主线现状为前置（本机未装 gitleaks，fail-closed 会阻断每次提交；收紧后不再免扫的 `docs/` 仍含内网域与真实单号，全历史扫描必红），随研发云交付流水线改造一并落地。整枝合并同样未采用：该分支会删除 `.sprint-state/` sprint 审计记录并与 `scripts/rerun_conclusions.py` 冲突。

- **feat(ui)**: 改进措施帕累托图与按措施筛选缺陷明细——Streamlit 复盘页新增"🎯 改进措施帕累托"区块（`review_data.build_improvement_summary_df` 按措施文本聚合、单内去重的"覆盖缺陷数"口径、帕累托降序 + 累计占比线终点 100%）；点选柱体联动明细表（`_improvement_selected_measure` 提取、curve_number==0 过滤累计线误触），明细筛选区扩为 5 列并新增"按改进措施筛选"控件（摘要列 `regex=False` contains 匹配，措施文本完整包含于摘要无截断误漏）；`_pareto_selected_cause` 同步加固为 `getattr` 容错（事件对象缺 selection 属性不再抛 AttributeError）。真实数据验证：181 单 6 类措施，前两项（强化代码审查 40.8% / 需求评审机制 40.4%）累计覆盖 81.2%（此组数字测于下述"改进建议跟随结论"缺陷修复之前，已失效，当前口径见该条目）。测试 +13（UI 全量 50 passed，全量 1617 passed）。

- **ci(security)**: CI 新增 `security` 密钥扫描 job + offline 冒烟步骤（回并 `fix/pre-share-blockers` 的 rank-3/4 流水线防线）——`security` job 以 `fetch-depth: 0` 全量检出后跑双扫描：detect-secrets `--baseline .secrets.baseline` 审计 + gitleaks 8.18.4 固定版本二进制全历史 `detect`（`--redact --exit-code 1`，用仓库 `.gitleaks.toml` 规则；固定版本避免供应链漂移，无需 action license），补齐此前"本地 Gate 8 之外 CI 侧无 secret-scan job"的缺口；本机全历史实测 205 commits / no leaks found，硬门禁不引入历史误报。test job 末尾新增 offline smoke 步骤（rank-4）：`gen_sample_fixtures.py --out /tmp/...` 验证生成器可运行 + `align_duplicate_conclusions.py --dry-run` 用已提交合成样本跑通重复单校正链路，全程无需 API key。两脚本参数链路已本地实测。

### Changed

- **test(snapshots,#26)**: `tests/__snapshots__/test_snapshots.ambr` 基线 +9 行——**全部**是
  边界声明入产物造成的必然漂移（markdown 尾注 2 处、HTML 的 `.disclaimer` 样式 3 行与页脚 1 行、
  JSON 的 `metadata.disclaimer` 1 键）。逐行核对过 diff 只含这一项，没有夹带别的内容变化。
- **docs(#26)**: `.env.example` 补两行缺口——`CACHE_DB_PATH`（此前根本不在样例里，而缓存库位置
  正是离线自检要改的键）与注释掉的 `STANDARDS_DATA_DIR`（并写明它**不走** config 的 env 映射表、
  由 `src/knowledge/manager.py` 直读进程环境）。

- **docs(agents,claude,runbook,plan,scripts)**: 从 AGENTS.md、`docs/release-runbook.md`、
  `docs/研发云集成改造方案.md`（两处）、`scripts/delivery_policy.py`（仅注释）系统性**移除钉死的
  计数**（`verify_delivery.py` 的 A1 条数、equal/diff/T'-only 计数）——构建源是 HEAD，每个改到未登记
  文件的提交都会推高这些数字，写进文档就是自埋一条会腐烂的事实源；改为指向脚本当场输出，并在
  AGENTS.md 新增「Issue 面板与功能路标」节把该判据固化。同批复核 `CLAUDE.md` 的 Known Issues
  四条：**三条是假的**——"Duplicate ClusteringResult"（全仓 `class ClusteringResult` 0 命中）、
  "Pre-commit 需要 API key"（`githooks/` 全目录 0 命中，Gate 8 是扫描密钥、方向相反）、
  "test_excel 依赖真实 xlsx"（`tests/test_excel.py:14` 自建 temp 工作簿，实测 collect 3 tests）；
  仅 E2E 依赖一条成立，四条全部改写为带证据的结论。
- **ci**: `.github/workflows/ci.yml` 从"单 job 串所有步骤"重写为**五个能独立失败的 job**
  （lint / type / test / smoke / security）+ 一个 `build`（`needs` 全部五个、只在
  main/master push 时跑）。合并成单 job 时 PR 页面只见"CI 红了"不见哪一面红，且前面步骤超时会让
  后面的密钥扫描**压根不跑**——security 被 test 挡住等于密钥门禁形同虚设。三处口径改判并写明理由：
  ① type job **不做"先告警"**（warn-only 与本仓正在铲的摆设是同一类东西），`mypy src/` + `mypy scripts/`
  双硬，本机实测 134 / 41 个源文件零错（**此半句已失效**：e13 复跑 `mypy scripts/` 抓到 1 条
  红项，`requests` 是未声明依赖，见 Fixed 节"幽灵依赖"条目）；② 覆盖率阈值**不在 CI 命令行重抄**，唯一事实源是
  `pyproject [tool.coverage.report] fail_under`（现 82），写两份必然漂移；③ lint 补上 `scripts/`
  （`ruff check` + `ruff format --check` 同范围），test 排除 e2e。security 一面 gitleaks 固定 8.30.1
  与本机 Gate 8 对齐（版本不锁死则本地绿 / CI 红的规则差异无从解释），另一面换成
  `python scripts/gen_secrets_baseline.py --check`。smoke 消费已入库的 `sample_data/` 合成 fixture
  跑离线链路并**断言内容而非退出码**（`--dry-run` 返回 0 却识别出 0 对重复单这种红不算红）。
- **docs(release,scripts)**: M1.3 ——`docs/release-runbook.md`「构建」小节的 `TREE=$(git rev-parse
  HEAD^{tree})` 系命令换成两段式脚本流程：第 1 步只读 `build_delivery_tree.py --verify` +
  `verify_delivery.py`（A1–A5），第 2 步才匿名提交并移动交付分支指针，`TREE` 改取**构建报告里的 tree**
  而不再取主线树。⛔ 告警**没有撤，只是换了理由**：构建本体早已不会把真实数据带回交付包，现在的阻断项
  是**验收清单未重基线**——`verify_delivery.py` 对 HEAD（`2080fb96…`）实测 A1 清单外不等 **53** 条、
  A2 意外缺失 **4** 条（批次 5/9 主动删的死代码），均系主线正当演进但未逐条登记，已立 **issue #41**
  并同步 `delivery_policy` 头部告警、AGENTS.md ⛔ 段、方案文档 D-R1（标"已闭合 + 换了阻断理由"）。
  同时把两处"照做会出错"的机制写进 runbook：verify 的构建源是 **HEAD 已提交树**（工作区改动不可见，
  计数会随提交漂移，不能引用上次粘贴的数字）；A1 只查单向（`diff ⊆ 清单`），**清单里的陈旧项不判红**、
  只打一条"提示（非违例）"，本次清单就是这么静默腐化的。
- **chore(delivery)**: 交付政策的 no-op 覆盖改为 **fail-closed**。`OVERRIDE_FILES` 8 条里实测 **3 条是
  no-op**（`.gitleaks.toml`、`githooks/gate-8.sh`、`.github/workflows/ci.yml` 与 pre-share 分支逐字节
  相同），`git diff` 为空却在构建时仍从那条不跟随主线的分支取内容——**M2/M4 的门禁改进永远进不了交付包
  且无人报错**。处置：4 条覆盖全部摘除（`.secrets.baseline` 是真差异，摘除后交付面改用主线版），
  `build_delivery_tree.py` 遇到"覆盖后内容与源树相同"直接 `_fail` 退出非零（正控 clean build `exit 0 /
  override 4`；反控把 `.gitleaks.toml` 加回去 → `BUILD_EXIT=2` 并打出完整理由文案）；
  `INTENTIONAL_DIFF` 48→51 各带理由；`is_excluded()` 从私有方法提为模块级**唯一事实源**，让
  自一致性测试与构建主循环验证同一套排除语义（测试另写一份就是在检查一个构建根本不用的规则）。
- **docs(security)**: **推翻并重记本批自己先写下的一条结论**。批次 11 首跑 gitleaks 复现时用的是
  `LLM_API_KEY=sk-proj-TESTONLYaBcDeFg…`，未命中便记成"M2 验收按字面未达成、门禁抓不到该形态"。
  二次逐形态实测（8.30.1，规则原文取自 v8.30.1 默认配置）证明**判别器是值的熵而不是 key 的名**：
  高熵随机值配 `*_API_KEY=` 上下文由 `generic-api-key` 命中、旧式 `sk-<20>T3BlbkFJ<20>` 与新式
  `sk-proj-<74>T3BlbkFJ<74>` 由 `openai-api-key` 命中；真正漏的是**无 `key=` 上下文的裸 key**
  （默认规则把 `T3BlbkFJ` 同时用作 keywords 预筛与正则必需片段，现发行的 `sk-proj-<40位随机>` 不含它）
  与**低熵值**。M2 验收原文据此判定**已达成**，AGENTS.md / 方案文档落地实况 ③ 三处错判文案已改写，
  残余缺口与"验证样本必须用真随机高熵值、扫描目录在别的 git 仓工作区内时必须加 `--no-git`"
  两条方法论教训记入 **issue #40**。

- **docs(gap-analysis,feedback)**: `docs/FUNCTIONAL_GAP_ANALYSIS.md:148` 原称"…Excel 导出、
  反馈复发检测等输出产物**现均可通过流水线/API/CLI 产生**"——复发检测部分与事实相反：全仓生产代码里
  `RecurrenceDetector` 只有一个构造点（`src/api/routes/feedback.py:186`），流水线与 CLI 都不产生该
  产物，且修复前那个唯一出口不可达。改为如实口径并保留 §六 更正块（"标记为复发"也未落地：结果只作为
  HTTP 响应返回，不落库、不打标签，`src/ui`/`src/report`/`src/cli` 对"复发"零引用），G10 行同步加注。
  算法级缺陷（结果不可复现、模式名不能当主键、字符级 Jaccard 基线偏高、embedding 接线前必须先批量化）
  另立 **#38**；`src/feedback/trigger.py` 的 `RetrainingTrigger` 生产零构造、"触发"只返回文案另立
  **#39**。#17 逐条 AC 核对后**保持 OPEN**。
- **docs(rules,config)**: #7 核对装载链路时铲掉三处与事实相反的说法（**本批只改口径，接线另案
  #36**）：① `docs/ARCHITECTURE.md` §5 规范检查整段重写，画出真实链路（客户 PDF 被 `.gitignore`
  排除 → 已入库的 `docs/规范库内容.txt` → `parse_standards.py` → 已入库的 production standards
  JSON → `StandardsManager`（production 优先、mock 回退）→ 检测与匹配），并写明 `AppConfig.rules`
  在 `src/` 内零读者；② `src/rules/custom/example_custom_rules.yaml` 第 2 行原承诺"复制到
  `data/rules/custom/` 后 RulesEngine 会自动加载"是假的（`load_custom_rules()` 需显式传目录，
  产线从不调用；唯一会 hot-reload 的 `EnhancedRulesEngine` 零构造），改为如实说明并指向 #36；
  ③ `.env.example` 的 `RULES_*` 两项补"当前不生效"标注（`RULES_CUSTOM_PATH` 连 env 映射表都没
  进，`manager.py` 只列 `RULES_BUILTIN_ENABLED`）。同时建 **#36** 记规则装载面债务：配置面、数据
  文件、文档三样都在，唯独装载路径是假的（含 `BUILTIN_RULES` 常量与两份 builtin YAML 三份事实源、
  `RuleEngine` 单数包装的 `register_rule()` 从不喂给内部引擎）。同时建 **#37** 记规范链路另一侧的
  无锁面：`data/standards/production/*.json`（实测 183 条）从未被任何测试加载过
  （`tests/knowledge/conftest.py` 用的是 `tmp_path` 下手工复刻的 mock）、`parse_standards.py` 与
  `StandardsMatcher` 零专属测试。
- **refactor(utils,analyzer,report)**: #14 建基线时牵出的归一化收口——**唯一实现早就存在，只是
  没人复用**：`normalize_evidence()`（兼容 list / str / None）写在 `src/analyzer/review/base.py`，
  只有 Delphi 复审的两个 reviewer 在用。① 搬到 `src/utils/helpers.py`：消费方现在是两个域
  （复审组装材料、报告渲染载荷），留在 analyzer 会让 `src/report` 反向依赖 `src/analyzer`；
  `review/base.py` 直接删定义（**不留转发 wrapper**——那等于把"两种写法"换个形式留下），
  两个 reviewer 改从 utils 导入，`delphi_reviewer.__all__` 与 `review/__init__` 的公开面不变、
  其测试零改动。② 归一一点放在 `src/report/generator.py::build_single_report_payload` 的
  `root_causes[].evidence` 上：四种格式都从这一份载荷出，历史缓存里的脏形状因此一并覆盖，
  不必在 markdown / HTML 两份模板 + 两份内联常量各写一遍 string 判断。

- **refactor(utils)**: #12 结构化日志收口——取证结论同样是"能力早就写好、生产面零接线"：JSON
  输出、`StructuredLogger`、`get_correlation_id` 三年前就在、也配了单测，但唯一装配点
  `src/api/server.py::main` 从不传 `json_format`（于是 JSON 形态从未生效），`correlation_id` 在
  `src/` 与 `scripts/` 的产线代码里零使用，`AppConfig.logging`（level/format/file）零读者。收敛为
  三条判据并全部落地（判据与理由记在 `src/utils/logger.py` 模块 docstring）。① **单一装配入口**
  `setup_logging()`，旧 `setup_logger()` 删除——两个装配函数并存等于"日志格式由谁定"有两种答案。
  ② **correlation_id 走 contextvar + loguru 全局 patcher**，不沿调用链传 logger 对象（后者要给每个
  函数加参数，与刚收口的"pipeline 只留编排"直接相冲）；patcher 在 **import 时**装好而不是等
  `setup_logging()`——把"块内所有模块都带上它"的承诺挂在装配上，遇到"没走进程入口直接当库用"的路径
  就静默失灵（绑了字段、没人注入）。③ 不再提供 `StructuredLogger` / `get_logger`：loguru 的
  `logger.bind(**fields)` 就是同一件事，且实测调用点 kwargs 也会进 `record["extra"]`，留两套写法
  只会让字段名在两处漂移。④ JSON 形态改用 loguru 原生 `serialize=True`（旧自带序列化器丢
  traceback，见 Fixed）。⑤ **绑定点 4 处**：`run_single` / `run_batch` / `run_clustering`
  （**已绑定则继承不重置**，所以一次批量执行仍是一条链路——这是对 AC#2 "每个 Pipeline 执行生成唯一
  id" 的有意偏离，取舍记在关单验收 comment 里）；`JobRunner.submit`（**cid 直接用 `job_id`**：它已
  是该作业的对外标识，日志与 API 响应不需要对照表就能 join；绑在 `submit` 而非 `_run_task`，因为
  `asyncio.create_task` 在创建时复制当前上下文，worker / supervisor / finalize / 终态导出的全部日志
  都归到同一个 id 下，逐单粒度仍由 `task_id` 字段承载）；`logging_middleware`（一次请求一个 id 并
  回写 `X-Correlation-ID`；它注册在 auth 之后即最外层，因此 401/403/429 的 warning 也归同一条链路，
  且**不采纳**调用方自带的 id —— 接受任意输入等于给日志开注入口）。⑥ 配套新增
  `ConfigManager.load_logging_config()`：API 入口要读 logging 段，但**不该**为此构造整棵
  `AppConfig`——一个 `LLM_TEMPERATURE=not-a-number` 的无关脏值就让服务起不来，等于让日志装配替 #27
  做决定。这条被我自己的注释写反（"日志装配不该决定服务生死"却实现成决定生死），是既有契约测试
  `tests/config/test_default_config_sources.py::test_bootstrap_injects_but_does_not_validate`
  当场抓出来的，不是事后复盘发现的。
- **refactor(config)**: `LoggingConfig.format` 的取值从"一串裸 loguru 格式串"（默认值即
  `<green>{time:YYYY-MM-DD HH:mm:ss}</green> | {message}`，且整个 logging 段零读者）改成受校验的
  形态开关 `console` | `json` + `field_validator` 白名单；`ConfigManager._apply_env_overrides` 补
  `LOG_FORMAT → ("logging", "format")` 映射（`LOG_LEVEL` / `LOG_FILE` 本就在表里，但从未被任何
  消费者读过）；`config/config.yaml` 的 `logging` 段补 `format` / `file` 及注释、`.env.example` 补
  `LOG_FORMAT`。文档同步：`docs/observability_guide.md` 的 Logger 章节按新 API 重写（含 `serialize`
  的真实行形状、"完整 traceback 在顶层 `text` 而非 `record.exception.text`"这类实测事实、以及
  metrics 段"模块可用但产线零读者"的现状说明）；`docs/DEPLOYMENT.md` 日志 env 表补 `LOG_FORMAT`，
  并把 `LOG_FILE` 的默认值从 `./logs/app.log` 纠正为"空（不设则只写 stderr）"；
  `docs/TROUBLESHOOTING.md`"日志级别不生效"的解法从"自己 `logger.remove()` / `logger.add()`"改为
  走 `setup_logging()`（照原文做就是给全仓再造一个装配点），并列出今天真会踩的两种原因（env 覆盖
  yaml、绕过进程入口直接 import 时无人装配）。
- **refactor(analyzer)**: #9 异常体系收口——先取证再动手，结论是"体系早就建了，债在没人用"。
  ① 事实核对：`src/core/exceptions.py`（11 类、配套 `tests/test_exceptions.py` 20 用例）自 #9 立项即在，AC#5 的
  "携带 task_id/operation/details" 由基类 `error_code`/`context`/`to_dict()` 满足；AC#3 点名的
  `labeling`/`reasoning` 已是窄 except（`(json.JSONDecodeError, KeyError, ValueError)`）；
  `ChromaDBError` 无组件可绑（全仓 `import chromadb` 零命中）。② **不新建 `src/exceptions.py`**：
  同一职责不留第二份事实源（#13 的教训），判据写进模块 docstring 并由
  `tests/test_exceptions.py::TestSingleSourceOfTruth` 锁死。③ **只补有真实抛出点的 `LLMError`，
  不建 `PipelineError`**：pipeline 唯一的 broad catch 是 `run_single` 的刻意掩蔽且从不上抛，
  为它建类只是把"零抛出点装饰类"从 9 个加到 10 个。④ 24 处 blind except 逐条分类并就地标注理由（编排兜底 1、
  资源清理暂存后统一上抛 4、真缺陷 2 已修、刻意降级 17）。⑤ 三条超范围发现另立 issue：
  #30 零抛出点类接线或删类、#31 兜底丢 traceback 的代价、#32 降级标记未贯通到对外产物。

- **refactor(analyzer)**: #13 收口第四步（本 issue 收口）——**把最后四块步骤实现搬出 pipeline**
  （1092 → 971 行）。收口后 pipeline 只剩三类东西：编排（`run_single` 40 行、`run_clustering` 31、
  `_analyze_with_llm` 31）、依赖装配（`__init__` 与 9 个 `_get_*`）、生命周期（`close`）。搬出内容：
  ① Delphi 双域复审 → 新建 `handlers/review.py`（`ReviewHandler`：裁决 + `pending_rebuild`/
  `deep_impact`/`reviewer_error` 三类人工甄别标注）；② 重复单识别与主单结论复用 → 新建
  `handlers/reuse.py`（`ReuseHandler`：三层识别、`_cache_tasks` 读失败降级）；③ 规范查询构造与
  条款召回 → 新建 `handlers/standards.py`（`StandardsHandler`）；④ 改进建议组装改调
  `regenerate_improvements`（见本次 Fixed）。两处**不设 handler** 并写明判据：向量化已在
  `src/embedding/generator.py`（pipeline 侧只剩 1 行调用）、改进建议已在
  `src/analysis/improvement_recommender.py`——#13 要的是"pipeline 只留编排"，不是"每步配一个壳"。
  复审器与 matcher 的**创建权仍留 pipeline**（`_get_delphi_reviewer`/`_get_conclusion_reviewer` 要把
  LLM provider 登记进 `_llm_providers` 交给 `close()` 收尾，属依赖装配而非步骤实现），handler 只按
  工厂取用；工厂一律写成 `lambda: self._get_xxx()` / `lambda: self._cache_manager` 而非绑定方法或
  构造期取值——`pipeline._cache_manager = None`、`pipeline._conclusion_reviewer = fake` 这类既有注入
  发生在委托**之后**，冻结取值会让注入静默失效（退回真实 LLM/SQLite）。5 个既有测试注入点
  （`_review_conclusions_with_delphi` 被 patch 9 次、`_get_delphi_reviewer` 3 次等）保留方法名与
  签名改为一行转发，200+ 处 `patch.object(pipeline, ...)` 不破。
- **refactor(analyzer)**: #13 收口第一步——**每个流水线步骤只留一份实现**，`AnalysisPipeline`
  退化为编排与依赖装配。取证：`1f7826e refactor(analyzer): split pipeline into Orchestrator +
  Handlers (#13)` 是 **752 insertions / 0 deletions** 的纯加法——把步骤代码**复制**进
  `handlers/*` 却从不切换调用方（`git grep FetchHandler|AnalyzeHandler|ReportHandler` 显示
  pipeline 对三个 handler 零引用，只有 `scripts/rerun_deep_analysis.py` 与测试在用），两份同源码
  随后**双向腐烂**：handler 侧 `analyze_root_cause`/`analyze_root_cause_deep` 缺
  `incident_context` 注入（S6 当时只加在 pipeline 一侧）、`fetch_introduce_task_diff` 缺 API
  不可用降级、深链路 `except` 把 analyze 异常吞成 `{}`；pipeline 侧 `_analyze_root_cause_deep`
  缺需求-测试传导链采集（见本次 Fixed）。本批按 strangler 收敛：9 对孪生方法逐对比对、双向补齐
  漂移后以 handler 为唯一实现，pipeline 侧 7 个方法改为一行委托——**保留方法名与签名**，
  200+ 处 `patch.object(pipeline, "_xxx")` 与字段直塞的既有测试注入契约不破（每次委托前把
  `pipeline._label_generator/_root_cause_analyzer/_deep_root_cause_analyzer/`
  `_image_evidence_extractor` 同步推进 handler，None 表示尚未创建、交 handler 懒建）。依赖改为
  注入**工厂**（`api_client_factory`/`llm_provider_factory`/`cache_manager_factory`）：提前构造
  APIClient 会打开 httpx 连接，让"纯离线读缓存"也付网络初始化代价，且 provider 的关闭权必须
  留在 pipeline 的 `close()`。逐字重复的 `_LLMClientAdapter`（pipeline 那份已删）与
  `_convert_api_to_existing_analysis` 收敛为单份（新增 `ExistingFaultAnalysis.from_api_response()`
  作唯一映射实现）。报告兜底填充句由两份减为一份（批次 4 点名留给本批的
  `handlers/report.py:72-79` 重复实现）。
- **refactor(analyzer)**: #13 收口第二步——**预处理与聚类的实现搬进 handler**（搬家，不是再复制
  一份）。新增 `src/analyzer/handlers/preprocess.py`（`process`/`process_batch`/`to_result_dict`/
  `enrich_with_image_evidence`）与 `cluster.py`（`build_cluster_texts`/`assign_clusters`/
  `generate_cluster_labels`/`build_result`/`has_code_analysis`），pipeline 侧对应改为委托：
  `run_clustering` 从 114 行降到 56 行、只剩"限流取数 + `use_llm`/`generate_labels` 开关判断 +
  逐步交棒"，`_prepare_task_data` 只剩结果字段的写入顺序（那顺序本身是契约：证据段必须先注入
  再展平，否则 `preprocessed.segments` 少一段而 `image_evidence` 有内容），
  `_has_code_analysis` 在 pipeline **零读者**故直接删除（迁为 handler 的
  `has_code_analysis`）。pipeline 随之卸下 `import numpy as np` 与 `TextSegment` import，
  1297 → 1205 行。两处判据：① 向量化一步**不设 handler**——实现本就在
  `src/embedding/generator.py`，pipeline 只有 1 行调用，再包一层是空壳（#13 要的是"pipeline
  只留编排"，不是"每步配一个壳"）；② `ClusterHandler` 的依赖工厂一律写成
  `lambda: self._get_xxx()` 而非捕获绑定方法——`patch.object(pipeline, "_get_cluster_analyzer")`
  换的是实例属性，传绑定方法会把 patch 之前的旧实现冻在建 handler 那一刻，那批既有注入点会
  **静默失效**并退回"用真实 hdbscan 跑真 embedding"。同批把 `_label_generator` 的懒建连同
  LLM provider 创建权抽成 `AnalysisPipeline._ensure_label_generator()`：provider 必须登记进
  `_llm_providers` 由 `close()` 收尾，这段装配不能下沉给 handler。
- **refactor(analyzer)**: #13 收口第三步——**代码变更分析与违规初筛搬进 handler**。新增
  `src/analyzer/handlers/code_analysis.py`（242 行：模块级 `to_analysis_commits()` + `CodeAnalysisHandler`
  的 `has_code_changes`/`build_commits_data`/`collect_diff_content`/`build_analysis`/
  `detect_violations`/`llm_analyze_code_diff`），pipeline 侧 `_detect_violations`（58 行）与
  `_llm_analyze_code_diff`（64 行）改为单行委托、`_analyze_code_changes` 从 65 行降到 36 行
  （其中代码 21 行）且只剩
  "该不该做 + 顺序 + 结果并入 `PipelineResult`"，1204 → 1092 行，随之卸下 `extract_added_lines`
  import。三处重复实现的收口：① `CommitInfo` → 分析器 dict 的 8 键映射曾在 pipeline 与聚类侧
  **逐字各一份**（`changes` → `files_changed` 这类改名要在两处同改），现唯一实现 `to_analysis_commits()`
  且 `ClusterHandler.build_cluster_texts` 改为调它——聚类的"代码变更增强文本"与代码分析本就该看
  同一份提交视图；② `_collect_diff_content` 与 `review/material.py` 的违规域 `code_snippet` 是
  同语义两份实现（rank-5 只把复审侧收敛到单一入口、初筛侧漏网），新增
  `build_violation_diff_content()` 作两者的唯一入口，初筛与复审看到的证据文本不再可能分叉；
  ③ `ViolationDetection` → violation dict 的逐规则对齐转换只留 handler 一份。一处刻意**不**下沉：
  `_analyze_code_changes` 仍经 `self._llm_analyze_code_diff`/`self._detect_violations` 交棒而不是
  直调 handler——这两个方法名是 `tests/analyzer/test_gap_fixes.py:309` 的注入点，直调会让 patch
  静默失效并把真实 `ViolationDetector` 连带 `StandardsManager` 的磁盘加载拉进单测。LLM provider 的
  创建权留在 pipeline（新增 `_get_code_analysis_llm_provider()` 保住"无 api_key 不建连接"门槛并登记
  进 `_llm_providers`），工厂一律写成 `lambda: self._get_xxx()` 以保住既有 patch 时序。搬家过程中
  发现的"纯删除型变更从未被 LLM 分析"属既存语义、不属本批范围，记为 **issue #29**。
- **feat(report)**: 输出面补全——**一份载荷渲染三种格式**，关闭"报告只出分析结果的一小半"这组债。
  ① `generate_single` 的 markdown/HTML/JSON 全部改由新增的 `build_single_report_payload()` 供数，
  JSON 此前只 `dump` 5 个键，`improvements`、`delphi_review`、`conclusion_review`、`code_change_analysis`、
  `standard_matches`、`violations` 六类分析产物**从未进过机器可读输出**；删掉 `_render_single_markdown`
  （35 行、与 payload 各列一份字段清单的第二事实源），`generate_cluster`/`generate_batch` 同样收口为
  `_cluster_report_payload`/`_batch_report_payload`（顺带补上此前 markdown 与 JSON **两边都不出**的
  `overall_summary`，`CLUSTER_TEMPLATE` 补 tasks 表）。② 包内 `src/report/templates/*.j2` 从"从来不被
  加载的死文件"变为默认真实路径，内联常量降级为兜底——实测三份 `.j2` 与常量**早已漂移**
  （`single.md.j2` 缺上述四段、`root_causes` 多一行"置信度"，+113/-2），迁移后以
  `tests/report/test_output_surface.py` 的**逐字节相等契约测试**钉住，防止再次分叉。
  ③ `pipeline` 把 `result.improvements`（带 priority/验收标准/关联规范的真实行动项）与
  `result.delphi_review` 传进报告生成；此前报告里的"改进建议"是 `_generate_report` 现造的填充句
  （"针对 X 类型问题，建议加强相关环节的质量把控"），且把规范违规混进建议列表——violations 自有章节。
  ④ CLI `report` 的 `--format` 从**收下即丢弃**的假选项变为真正生效：新增
  `REPORT_FILE_EXTENSIONS`/`parse_report_format()`（`src/report` 公开面）按格式定后缀，
  不合法格式 `typer.BadParameter`，`list_reports` glob 扩到 md/html/json。
  ⑤ `analyze batch --output` 不再写 `f"# 批量分析报告\n\n共分析 N 个任务"` 的占位假报告（pipeline
  产物已生成却从不落盘，`--output` 是唯一出口）：非聚类分支逐单落盘真 `result.report` 并如实汇报
  跳过数，聚类分支用 `run_clustering` 的真产物构造 `BatchReport` 渲染（噪声簇 cid=-1 单独成段）。
- **feat(config)**: M5-3 配置面收口——把写好的 `ConfigValidator` 真接进 `ConfigManager.load()`
  （默认 `validate=True`，两层一次报全：validator 管必填/跨字段一致性，pydantic 管区间/枚举）。
  接线前三项都是"看起来有、实际不生效"：① `validator.py` 全仓零引用（仅自身测试）；
  ② `DEFAULT_CONFIG_PATH`/`DEFAULT_CONFIG_CANDIDATES` 零读者，24 处无参 `ConfigManager()` 的
  config_path 恒为 None，仓库那份策展配置（`review.enabled`、`llm.provider`、`min_cluster_size`、
  `temperature`）**从来没被读过**；③ `.env` 只按 `Path.cwd()` 找且 `override=True`，换目录启动静默
  丢配置、陈旧 `.env` 反向压过显式导出的环境变量。现统一为"仓库根优先、cwd 次之"，
  `override=False` 落实"环境变量是唯一事实源"。空凭据由 fail-open 改 fail-closed，但**按能力分级**：
  `api` 段无条件必填，`llm`/`embedding` 向量通道 key 留空 = 显式禁用（不分级就会把纯规则模式与离线
  模式判成非法，这正是校验器过去不敢接进 `load()` 的原因）。据此把确实不碰研发云的入口显式降为
  `validate=False`：`report generate`、`cache` 子命令、`image_evidence`。新增
  `ConfigManager.load_env_for_entrypoint()`（与 `_apply_env_overrides` 共用同一份 `_load_env_file`，不双写），
  `python -m src.api.server` 的 `main()` 先引导 `.env` 再读 `API_HOST`/`API_PORT`/`API_VALID_TOKENS`/
  `LOG_LEVEL` 这组不在 `AppConfig` 里的开关——此前该入口从不触发 dotenv，`.env.example` 文档化的整组
  开关只对 CLI 生效。测试：新增 `tests/config/test_default_config_sources.py` **+12**（候选优先级、
  开关隔离、显式 `-c` 不被顶、override 方向、API 入口吃到 `.env`）、
  `tests/config/test_repo_config_contract.py` **+5**（在库配置全凭据/纯规则两种形态合法、抹掉
  `LLM_BASE_URL` 必须被拦、抽查曾经不生效的关键值确实流入、**凭据必须全为空串**守着
  "`config/config.yaml` 仍在版本库内"那个坑）、重写 `tests/config/test_validator.py`（新语义 +
  `TestRangeChecksDelegateToPydantic` 契约测试双向钉死"区间/枚举不由 validator 报、pydantic 必须报"，
  避免 `fail_under` 式双写漂移）；`tests/conftest.py` 加 `LOAD_DEFAULT_CONFIG = False` 保持测试隔离。
- **refactor(cli)**: 9 处逐字重复的"加载配置 + 打错误"try/except 收口为
  `src/cli/config_entry.load_config_or_exit()`（返回已 load 过的 manager，`analyze` 系列把它交给
  pipeline，只要字段的命令用 `.get_config()` 取 memoized `AppConfig`，不重读文件也不重复校验）。
- **docs(config)**: `LLMConfig.temperature` 默认 0.2 → **0.1**，与 AGENTS.md / `.env.example` /
  `config/config.yaml` / `llm_provider.py` 四处口径对齐（不配 llm 段时曾静默用高一度）。
  同批改三处文档失真：`CLAUDE.md` 的 `min_cluster_size` "default: 3" → 5（`ge=2`）、
  README 的 `LLM_PROVIDER` 标注为"当前仅记录用途"（`create_llm_provider()` 无视 provider，一律走
  OpenAI 兼容客户端，端点只由 `LLM_BASE_URL` 决定；`EMBEDDING_PROVIDER` 才真实分发 → issue #28）、
  README 补 `DEVCLOUD_TOKEN`（原先"主要配置项"里根本没有这项必填凭据）。
- **test(config)**: 本批验证口径——全量 **2031 passed**（其中 93 个 e2e；`-m "not e2e"` 口径 **1938**，
  批次 2 末为 1897，+41 全部落在本批改动的 config / CLI 测试文件内（本批未碰其他测试模块），覆盖率 **86.83%**
  （阈值 82）；`ruff check src/ tests/ scripts/` 通过、`ruff format --check src/ tests/` 296 files
  clean、`mypy src/` 130 files Success。遗留：`scripts/sanitize_output.py:43` 在 HEAD 里就是
  unformatted（`ruff format --check scripts/` 1/33 挂），本批未碰该文件，随 M2 CI 把 lint 范围
  扩到 `scripts/` 时一并处理。

- **chore(coverage)**: 覆盖率门禁收归**单一事实源**并纠正口径——阈值此前双写且互相矛盾：
  `pyproject.toml` 是 `fail_under = 79.9`、`githooks/adapters/python.sh:89` 另硬编码
  `--cov-fail-under=79.9`（改 pyproject 门禁不跟着变，属假配置），而 `AGENTS.md` 宣称"80%"、
  `CLAUDE.md`/`CONTRIBUTING.md`/`TROUBLESHOOTING.md`/`.speckit/*` 写 79.9、
  `code-review-checklist.md`/`review/code_review.md` 写 80。实测（方案文档 M5-7 口径债）：
  pytest-cov **自动读取** `[tool.coverage.report] fail_under`（无 `--cov-fail-under` 时输出
  `Required test coverage of 79.9% reached`），故删除适配器中的重复传参，pyproject 提为 `82` 并就地
  记录基线。基线为实测 `pytest tests/ -m "not e2e" --cov=src` = **86.45%**（8823 stmts / 993 miss /
  2524 branch / 347 partial）；CI 侧 e2e 因无 `DEVCLOUD_TOKEN` 在 `tests/e2e/conftest.py:29` 全部
  skip，86.45% 是下界，取 82 为后续重构批次留余量。同步改写 AGENTS.md / CLAUDE.md /
  docs/CONTRIBUTING.md / docs/TROUBLESHOOTING.md / code-review-checklist.md / .speckit 五份，
  统一指向 pyproject；历史日期快照（`docs/项目重启评估报告_2026-07-13.md`、`review/*`）保持原样不改写。

### Removed

- **refactor(rules)**: #7 要求的"PDF 规范解析"没有接线，而是**删除** `src/rules/pdf_parser.py`
  （180 行）与 `tests/test_pdf_parser.py`（8 用例，全量 2250 → **2242 passed**、覆盖率
  88.78% → 88.89%、7 条基线不变）——它要的**能力**早已由另一条
  真正在跑的链路满足（`docs/规范库内容.txt` → `scripts/parse_standards.py` →
  `data/standards/production/*_standards.json` → `StandardsManager` →
  `ViolationDetector`/`StandardsMatcher`），而 `PDFRuleParser` 是同一职责的第二份实现且**从未被
  任何生产代码调用**（`git grep PDFRuleParser|pdf_parser` 只命中自身与它的测试）。决定性证据：用
  `fitz` 抽仓库内两份真实规范库 PDF 的正文（160,119 + 232,394 字符）喂它的
  `_parse_rules_from_text`，返回 **rules=0**；它原有 8 条测试全部喂它自己假定的
  `规则名称:/描述:/严重级别:` 排版，属自证式测试。接线等于交付一个"AC 全部打勾、规则数 0"的假
  集成，还要为这条死路径引入未声明的重依赖（`pymupdf` 不在 `dependencies`，`fitz` 只出现在
  `pyproject.toml` 的 mypy overrides —— 与批次2 的 scikit-learn 同类问题），故连同该 override
  一并删除。要接入新的规范来源，请扩 `scripts/parse_standards.py`，理由与链路图记在
  `docs/ARCHITECTURE.md` §5。删除的连带效应由 #9 门禁**当场抓出**：`DataProcessingError` 的 3 个
  `raise` 全在该文件里，删后即成全仓零抛出点，`test_each_class_is_raised_or_exempt_with_reason`
  立即变红；按门禁指引把它记入 `_EXEMPT_NO_RAISE_SITE` 并写明"分组基类 + 两个子类同样零抛出"，
  计数变化已回记 #30。
- **refactor(utils)**: #12 删掉日志侧的四个"第二种答案"：`setup_logger`（与 `setup_logging`
  并存 = 装配入口有两个）、`get_logger`（loguru 全局 logger 本来就够）、`StructuredLogger`
  （`logger.bind(**fields)` 是同一件事）、`get_correlation_id`（"未绑定即自动生成"会把一次
  `run_batch` 打散成 N 段 id，与 AC#3 要的"串得起来"相反）。全仓唯一残留调用点是根目录
  `example_observability.py` —— 它不 lint、不测、CI 不看（成因与处置见 issue #34），已改写到新
  API 并实测跑通（console 与 json 两态各出一行、cid 在 `extra` 里）。
- **refactor(analyzer, scripts)**: 删除三处"看起来在用、其实是被替换掉的第二份"：①
  `scripts/rerun_improvements.py::compute_improvements`（44 行，pipeline stale 副本的复制，
  改调 `regenerate_improvements`，见本次 Fixed）；② `AnalysisPipeline._get_improvement_recommender`
  与它持有的 `ImprovementRecommender` 实例（口径唯一实现不需要流水线养一份推荐器）；③
  `AnalysisPipeline._get_cache_tasks`（缓存清单读取由 `ReuseHandler._cache_tasks` 承接，异常降级
  语义不变）。三者删后 `git grep` 全仓零读者。同步删掉 pipeline 侧随实现搬走的 9 个 import
  （`DuplicateDetector`/`candidate_from_task`/`apply_reused_conclusion`/`apply_review`/
  `apply_conclusion_review`/`build_*_fault_info`/`FAILURE_REASON_PREFIXES`/`ImprovementRecommender`）——
  留着它们就是"pipeline 还管这些"的假信号。
- **refactor(analyzer)**: 删除 `src/analyzer/orchestrator.py`（`PipelineOrchestrator`，92 行）——
  #13 复制出来的第二份"平行流水线"，**生产零读者**（`git grep orchestrator` 只命中它自己的测试）。
  它的 `run_single` 只覆盖 fetch/preprocess/labels/root_cause/deep/rules/report 7 步，**缺**图片
  证据增强、引入单 diff、规范匹配、改进建议、Delphi 双复审与重复单复用，且 `except Exception:
  result.error = str(e)` 把异常消息直写对外结果（pipeline 那份是批次 6 要区分保留的**刻意安全
  掩蔽**）——留着等于留一条"看着能用、其实少跑六个步骤还漏敏感信息"的假入口。同步删除
  `tests/analyzer/test_handlers.py::TestPipelineOrchestrator`（4 用例，全部只测该孤儿类）。
- **refactor(analyzer)**: 删除 `AnalysisPipeline._collect_diff_content`（8 行）——证据文本在
  `build_violation_diff_content()` 收口后它**零读者**（`_analyze_code_changes` 改调 handler）。
  留一个没人调的私有别名，就是下一次"两份各改一半"的起点：本批之前它正是与复审侧同语义不同代码
  的那一份。同批删掉 pipeline 的 `from src.utils.diff_utils import extract_added_lines` import。
- **chore(deps)**: 依赖瘦身——`src/` 内**零引用**的 `langchain>=0.1.0`、`langchain-openai>=0.0.5`
  从 `dependencies` 与 mypy overrides 一并删除（`git grep "import langchain\|from langchain"`
  覆盖 src/tests/scripts = 0 命中；`langsmith`/`LANGCHAIN` 亦零引用，删除不影响 pytest 插件面）。
  同时补上被直接 import 却从未声明的 **`scikit-learn>=1.3.0`**：`src/analysis/clustering.py` 与
  `src/clustering/analyzer.py` 都 `from sklearn...`，此前仅靠 `Required-by: hdbscan, pynndescent,
  sentence-transformers, umap-learn` 的传递依赖侥幸可解析。
- **perf(import)**: 切断单任务复盘链路的聚类依赖传导——`src/analysis/__init__.py:3` eager
  re-export `ClusteringAnalyzer`，使任何 `from src.analysis.<x> import ...`（`pipeline.py:9` 即是）
  都会先执行包 `__init__`，叠加 `src/analysis/clustering.py` 顶层的 `import hdbscan` /
  `from sklearn.cluster import ...`，导致**单故障复盘也被拖进聚类依赖栈**。子进程实测
  `import src.analyzer` 后 sys.modules 含 hdbscan 全家族 + sklearn 数百子模块（此前误记为
  `pipeline.py:35 → src/clustering/analyzer.py` 所致，该处 hdbscan 已在 `_fit_hdbscan` 内懒加载、
  sklearn 已在 `_fit_sklearn` 内懒加载，不是问题边）。改法与 `src/clustering/analyzer.py` 同范式：
  `hdbscan`/`KMeans`/`AgglomerativeClustering` 各自下沉到唯一使用它的方法内（三个符号各只在一处
  使用，已逐一核对），保持 `from src.analysis import ClusteringAnalyzer` 公开面不变、不破坏
  `tests/analysis/test_clustering.py`。新增 `tests/test_dependency_hygiene.py` **+5**
  （子进程断言 `import src.analyzer`/`import src.analysis` 不含 hdbscan/sklearn/umap/
  sentence_transformers/torch；反向保险按需聚类仍可用；锁死 langchain 不回流与 sklearn 必声明）——
  必须在子进程测，pytest 同进程内其他模块早已载入这些包，同进程断言恒为假阴性。
  全量 1897 passed（原 1892 + 5）。

### Fixed

- **fix(cli,docs,#26)**: 分发工具自己的失败提示写错了方向——`review_entry` 的掩蔽回显说
  "日志关联 id…（含 `exception_type` 与 `task_id`）"，实测默认 console 格式**不渲染** loguru
  的 extra，照这句话去 grep 日志文件的人什么也找不到（`pipeline.py` 掩蔽处的注释同样只说了
  一半）。现改为"设 `LOG_FORMAT=json` 重跑，同一 id 的那行才会带出这两个字段"，手册 §2.4
  `LOG_FORMAT` 行、§9 排障行与新增的 T12 同步按实测口径写。
  同批修掉的还有 §9 的一条不可达指引（"`Task not found`＝单号不存在"：真实取数失败根本走不到
  那句，服务器已返回的 `msg='单号[1]不存在，请检查输入'` 被 `_parse_task` 的 `None.get()`
  炸成掩蔽内部错误，取证与修法另立 **issue #50**）。另补 §1.1 一条真实安装陷阱：改了
  `[project.scripts]` 后，已有 venv 必须重跑一次安装才拿得到 `fault-review-single` 命令。
- **docs(skill,#26)**: 自查掉的两个**假事实**（写文档时顺手造的口径，实测后纠正）——
  ① `SKILL.md` 原写"必要时加 `--fresh`，否则命中的是旧缓存里的分析结果"：实测 `CacheManager`
  只有 `cache` 一张表、只存故障单**原始数据**，分析从不落缓存，每次运行都重算；`--fresh`
  只解决"单子在研发云上被改过、本地快照还旧"。② 退出码表把 `1`/`2` 写窄了：`1` 还含配置校验
  未通过（`load_config_or_exit` 的 `✗` 清单），`2` 还含 click 的参数用法错误（实测 `-f pdf`
  同样是 2，不是"凭据问题"）与规范库为空的启动预检。两处都进了
  `tests/test_skill_docs_sync.py` 的退出码锁（三条来路必须逐项点名，且指回章节）。
- **fix(tests,skill,#26)**: 文档同源锁首跑 4 红全部定性后落地，两条是**锁自己太钝**：整篇扫
  flag 会把 `gen_sample_fixtures.py --out`、`git status --short` 当成入口参数（改为只认"含命令名
  的行 + §3.1 参数表行"）；`REPORT_FILE_EXTENSIONS` 与环境变量同形被 env 锁误抓（改为减去
  `src/` 里的模块级大写常量，而不是加硬编码白名单）。另两条是真文档缺陷，按上文修。

- **fix(tests,policy)**: 上一条把 CI 五 job 解锁之后，CI 第一次跑到内容层，抓到 **3 条"本机恒绿 / Linux 恒红"**
  （`test (3.10)`、`test (3.12)` 各 3 failed，同一组）。三条都不是新代码写错，是**判据的域选错了**：
  1. `tests/utils/test_logger.py::TestSingleAssemblyPoint` 两条——防复发锁的常量侧写死了
     `"src\\api\\server.py"`，实际侧用 `str(path.relative_to(...))`（平台形态）。Windows 两侧同为反斜杠恒绿，
     Linux 实际侧变成 `src/api/server.py` 就红。改：两侧统一 `as_posix()`。
     反证不是"在 Windows 上再跑一遍"，而是直接断言实际侧产出的形态
     （`_files_calling({'setup_logging'}) == ['src/api/server.py', 'src/cli/config_entry.py']`，
     与平台无关，Linux 上同值）。
  2. `tests/scripts/test_delivery_policy_consistency.py::test_ledger_entries_point_at_existing_paths[EXCLUDE_FILES]`
     ——账本一致性锁按 `Path.exists()`（**工作树**）判，而构建器只按 git 树遍历、从不看工作树。
     本机有两个 `.gitignore` 排除的残留（`replacements.txt`、`故障单列表.xlsx`）把它喂绿了；
     fresh checkout 里它们不存在 → 红。改判据为 **git 索引**（`git ls-files -z`，必须 `-z`：
     默认 `core.quotePath` 会把中文路径转义成八进制，会把 `生产环境api.txt` 这类**已跟踪**路径误判成死账——
     本批第一次探路就踩了这个假阳性）。随后按新判据清出账本里真正的死账 2 条（HEAD/a0aedc7/
     internal-open-source 三棵树的 `ls-tree` 都没有这两个路径，它们在任何构建源里排除不了任何东西）。
     反证：把两条死账塞回 `EXCLUDE_FILES`，新判据在 Windows 本机即红并点名它们——**判据换域之后，
     这类缺陷本机就能复现，不必等 CI**。
  同一次 CI 的正面数据：`lint` / `type` / `smoke` / `Secret Scanning` 全绿，`test (3.12)` 覆盖率
  **88.96% ≥ 82.0%**（阈值这次由 CI 自己读到，与 #45 里本机那个不可追溯的 79.9% 无关）。

- **fix(ci,deps)**: 批次 11 钉的 `detect-secrets==1.5.47` 让 **CI 五个门禁 job 全部死在 `setup-env`**
  （2026-09-18 推送后首跑实测：`ERROR: No matching distribution found for detect-secrets==1.5.47; extra == "dev"`，
  而公共 1.5.x 最高只到 `1.5.0`）。红的位置尤其误导——lint/type/test 的内容一步都没跑到，
  五个 job 共用那个 composite action，装不上就整条链路哑火。根因是**把个人机器状态写进了依赖声明**：
  1.5.47 来自 `AppData\Roaming\Python\Python312\site-packages` 一份**无 dist-info 的手工拷贝**
  （`importlib.metadata.version("detect-secrets")` 抛 `PackageNotFoundError`），任何纯净环境都装不出来。
  修法以"CI 装得到的版本为唯一基准"：锁改 `==1.5.0`，`.secrets.baseline` 用真实 1.5.0（临时 venv，用完即删）
  重生成，`--check` 现场复跑退出 0。换版本的代价已逐条查证：本机那份多报 31 条，全部是合成值
  （`X-API-Token: "test-token-123"`、`API_TOKEN = "your-token"`、GitHub 文档里那个众所周知的假
  `ghp_16C7e42F…`），而 1.5.0 多 5 个真凭据 detector（OpenAI/PyPI/GitLab/Telegram/公网 IP）——
  检测面净增不减。**曾考虑把两版工具的 finding 取并集塞进基线，已拒绝**：基线必须可被锁定的工具重生成，
  否则下次重跑就静默退回子集。本机那份拷贝仍在（本地 `--check` 恒 exit 2、Gate 8 的 hook 用的也不是
  锁定工具）→ **issue #46**。顺带纠一条假话：`gen_secrets_baseline.py:167` 注释称"与
  `.gitattributes(.secrets.baseline eol=lf)` 一致"，实测 `.gitattributes` 无此规则（git 当时正报
  `LF will be replaced by CRLF`）→ 补规则而不是删注释。

- **fix(scripts,deps)**: e13 全量回归抓到的一条**幽灵依赖**，并据此纠偏批次 11 的一条记录。
  `mypy scripts/` 对 HEAD 实跑判红 1 条
  （`scripts/resolve_cos_images.py:29` `Library stubs not installed for "requests"`），
  追下去发现 `requests` **既不在 `dependencies` 也不在任何 extras**：本机因别的包传递装上
  才跑得起来，新克隆/CI 环境不保证——即"本地绿 / CI 红"与"脚本在新环境 ImportError"同源。
  改用已声明的 `httpx`（本脚本用到的 `get/status_code/headers/content` 与 requests 同构），
  `follow_redirects=True` **显式写出**（requests 恒跟随跳转，httpx 各版本默认值变过），
  `--help` 冒烟通过。**批次 11 的"本机实测 134 / 41 个源文件零错"不成立**，
  当时该文件早已是这个 import，红的是我的核对方式（没独立复跑那条命令就把两次的结论合成了一句）。
  同判据推到 `src/` 又得 3 条未声明依赖（`shap`、`matplotlib`、`watchdog`），并顺带抓到
  `src/analysis/explainability.py:16-24` 把 matplotlib 与**已声明的** plotly 捆在同一个
  `try`：本机 plotly 装好但 `px`/`go` 仍是 `None`（连带告警"Plotting libraries not installed"
  在这台机器上是假话）→ issue #44。另记录一条门禁债：本地 Gate 5 的覆盖率阈值不可追溯
  （打 79.9%，pyproject 是 82）且报告记 `coverage: N/A` 仍判绿 → issue #45。
- **fix(ci,scripts)**: 两处"跑绿了但什么都没检查"的门禁。① CI security 旧步骤写的是
  `detect-secrets scan --baseline .secrets.baseline`——该命令只把**更新后的基线打到 stdout**、
  恒退出 0（1.5.x 还删了 `diff` 子命令），所以基线早已落后 4 处（批次 3/7 新写的
  `src/cli/commands/config.py` 里 3 个 `"llm.api_key": "LLM_API_KEY"` 环境变量名字面量 +
  `docs/observability_guide.md` 的日志样例）而 CI 一直全绿。改为 `gen_secrets_baseline.py --check`
  （出现基线外 finding 退 1、版本不一致退 2）并重生成基线；**首跑即以 exit 1 点名那 4 处**，
  重生成后 exit 0。② `scripts/test_api_server.py` 的"路由校验"既无断言、又踩新版 FastAPI 惰性
  `include_router`（遍历 `app.routes` 只拿到 `_IncludedRouter` 占位），无论对错都打印成功——
  删掉该段并在 docstring 写明它为什么曾经是假的。
- **fix(api,feedback)**: #17 取证把复发检测的唯一产线出口从"看起来存在"修成真的可用，三处缺陷
  各配能当场失败的锁面：① **路由遮蔽**——`src/api/routes/feedback.py` 里
  `GET /{feedback_id}` 写在 `GET /recurrences` **之前**，匹配按声明顺序首个命中即返回，于是
  `GET /feedback/recurrences` 被当成 `feedback_id="recurrences"` 去查库，产线上是个干净的 404；
  通配路由移到文件末尾并写明"顺序即语义"。② **事件循环阻塞**——该 route 是 `async def` 却在循环里
  同步调 O(n²) 的 `detect`（实测 181 单 0.2s / 16290 对 ≈ 12.5µs/对，外推到本 route 的输入上限
  10000 条约 **14.7 分钟**，期间整个 API 停摆），改为 `await asyncio.to_thread(...)`，与
  `handlers/fetch.py`、`job_runner.py` 同范式。③ **静默退化**——`RecurrenceDetector` 在事件循环内
  用不了 embedding 时一声不响地改用关键词 Jaccard（与"我接了向量相似度"的期望阈值语义根本不可比），
  改为 `detect()` 入口一次性 WARNING。
- **test(report)**: 批次4 自己埋的**时间 flake**，由提交门禁抓出（本地全量那轮恰好没撞上）。
  `tests/report/test_output_surface.py::TestTemplateSourceContract::test_default_template_is_only_fallback`
  断言"包内 `.j2`"与"内联兜底常量"渲染结果**全等**，而报告正文带着
  `*报告生成时间: {{ metadata.generated_at }}*`（`generator.py:286` ← `_get_timestamp()` 的
  `%H:%M:%S`）：两次 `generate_single()` 之间只要跨过一秒边界就不等，症状是同一份代码"一轮红一轮绿"。
  修法与 #14 同范式——**冻结源头**（新增文件级 autouse fixture `_frozen_generated_at`），不做输出
  正则洗：本文件比的是模板单一事实源，时钟不该进判据。反证已做：把夹具换成"每次调用递增"的假时间戳，
  该用例立即以 `TICK-1` vs `TICK-2` 的差异失败，证明红的确实是时间字段而非模板漂移。
  同类排查：全仓 `tests/` 再无"两次渲染结果互相比较"的用例（`git grep` 逐条核对），快照侧已冻结。
- **fix(report)**: 根因证据被**逐字符**渲染成 bullet（#14 建快照基线时抓回，非新代码引入）。
  `RootCause.evidence` 注解是 `list[str]`，但 LLM 常按 prompt 里"证据列表"的字面理解输出一整段
  字符串，`dataclass` 不做运行时校验，字符串便一路传到模板的
  `{% for ev in cause.evidence %}` —— 报告里出现 `- 第` / `- 4` / `- 2` / `- 行`…一条一行。
  链路取证：`reasoning/generator.py:204` 原样透传 → `analyze.py:188` → `handlers/report.py:107`
  → markdown 与 HTML 两份模板 + 两份内联常量全部受影响。修复点见本批 Changed 的载荷层归一。
  ⚠️ **旧的 `TestReportSnapshot.test_single_report_snapshot` 基线把这个渲染当成了正确结果**，
  等于用快照给缺陷盖章；三份旧基线因此**整体删除并重建**（`--snapshot-update` 的 prune 输出里
  可见被删名字），不是静默覆盖。
- **fix(utils)**: `setup_logging()` 把 sink 绑在**装配那一刻**的 `sys.stderr` 对象上（#12 接线引入，
  由本批全量回归抓回）。此后任何人换掉或关闭该流——重定向日志的库用户、每用例换一对捕获流的
  pytest——都会让这个 handler 撞在已关闭流上，loguru 把整段 `Logging error + Traceback` 打进
  **当时的** stderr。实跑症状：CLI 的 fail-closed 配置清单后面挂一坨 traceback，
  `tests/e2e/cli` 两条用例红（`load_config_or_exit` 在校验失败时还没装配日志，那条
  `validator.py:56` 的 warning 于是用的是别人留下的死 handler）。改成写入时取流的 sink；
  `docs/DEPLOYMENT.md` 与 `docs/DEVELOPMENT.md` 里手抄 `logger.add(sys.stderr, ...)` 的两段
  配方同步换成 `setup_logging()`，否则文档在教人复现这个坑。
- **fix(utils,api)**: #12 取证挖出的三处"配置面/文档面说有、实际不生效"。① `src/api/server.py`
  的日志装配是 `os.getenv("LOG_LEVEL")` 旁路 + 从不传 JSON 开关，于是 `config/config.yaml` 的整个
  `logging` 段永不被读、AC#1 要的"生产 JSON 输出"从写下那天起从未生效过一次；现在两入口都经
  `ConfigManager` 取 `logging` 段并按 `log_format` 装配。② `LOG_FORMAT` 此前根本不存在（不在 env
  映射表、`.env.example` 未文档化、`setup_logging` 无对应参数），DEV/PROD 切换只能改代码；现在
  env > yaml > 字段默认 三级都真接通并有读者。③ 旧自带 JSON 序列化器把异常压成
  `str(exception)` —— **traceback 整体丢失**，线上排障拿不到栈；换 loguru 原生 `serialize=True`
  后 `record.exception` 给 `{type, value, traceback: true}`（可聚合）、完整栈在顶层 `text` 尾部
  （采集端按这个形状取）。防复发锁：`test_exception_keeps_the_full_traceback`。
- **fix(analyzer)**: `OpenAILLMProvider.generate` 的失败语义三处缺陷（#9 取证的 C/D 类真缺陷，
  原码 `for attempt in range(3)` + `except Exception: if attempt == 2: raise`）。① **无差别重试**：
  鉴权 401、请求非法 400、以及 `AttributeError` 一类代码缺陷都被当"网络/限流"重试满 3 次——
  这类故障重试永远不会有不同结果，却把单次失败的暴露时间放大三倍、对配额受限的网关额外烧掉
  两次调用。② **零日志**：前两次失败走 `except` 后直接 `continue`，一条都不记，运维只看到第三次
  抛出的裸异常；连续 3 次空响应也是静默 `return ""`——"模型通道断了"与"模型返回空"在日志上
  完全不可区分。③ **未类型化 + 畸形响应混水**：最后一次 `raise` 抛的是 openai 内部异常，调用方
  只能按 broad catch 处理；而 `response.choices[0]` 在 `choices` 为空时抛的 `IndexError` 也被同一个
  `except Exception` 顺手吃掉，按传输故障重试。现按类型判定可重试性
  （`APIConnectionError`/`RateLimitError`/`InternalServerError` + `httpx.TransportError`，
  用函数惰性取类型以免 openai 缺失时 import 期炸），不可重试立即上抛；两条出路各有专属
  `logger.warning`；`_content_of` 显式把畸形响应归一为空串（等同空响应，不当通道故障）；
  失败统一以 `LLMError(...) from e` 保留 `__cause__`。context 只带
  `model/attempts/exception_type/retryable`——**不带 base_url**，免内网网关地址随错误序列化外流。
- **fix(analyzer)**: `image_evidence._load_cached_evidence` 把"缓存坏了"伪装成"这张单没截图"
  （#9 取证 C 类）。原码 `except Exception: return ""` 无任何日志：缓存 JSON 被截断/权限不可读时，
  返回值与"该单本就无证据"逐字节相同，复盘时无法归因，只会得到一句"这单缺图片证据"。
  同函数另一处更硬：`except` 只挡 JSON 解析失败，**文件合法但顶层是 list/str**（历史版本格式或
  人工改过）时照样往下走，`data.get("description_hash")` 立刻 `AttributeError`，被
  `handlers/preprocess.py:109` 的兜底接住后只剩 `'list' object has no attribute 'get'` 这 100 字，
  不带 urid 与缓存路径——现场无从定位是哪个文件。现两处各自 `logger.warning`（带 urid、路径、
  异常类型）并显式 `isinstance(data, dict)` 守卫后按无证据重提取。
- **fix(analyzer)**: **改进建议组装有三份实现，pipeline 那份从未拿到"证据不足不参与映射"的策略
  修正**——同一单在线复盘与离线校正会给出**不同的** improvements，且在线版会把人工引向错误的整改
  方向。取证链：`regenerate_improvements` 的 `INSUFFICIENT_CAUSE` 过滤由 `08ddb95`(2026-09-04) 引入，
  pipeline 的 `_generate_improvements` 那份来自更早的 `97cc92e`，`git log -S INSUFFICIENT_CAUSE`
  限定 `src/analyzer/pipeline.py` 结果为空（修正从未同步过来）；第三份是
  `scripts/rerun_improvements.py` 里自称"复现 pipeline._generate_improvements" 的
  `compute_improvements`。缺陷后果（逐环核对）：
  复盘结论 `cause_type="证据不足"` 不是可行动根因，却被当根因送进映射 →
  `_categorize_root_cause` 关键词全不命中 → 落 `DEFAULT_CATEGORY = "代码类"` → 产出
  「强化代码审查，引入静态代码分析工具」这类与结论内容毫无关系的建议；离线脚本自 `08ddb95` 起
  已按"宁缺毋滥"（全单只剩证据不足就返回空）规避。本批收敛为 `regenerate_improvements` 唯一实现，
  pipeline 只保留两条编排判断：已被复用结论填充过就不覆盖、结果写回 `result.improvements`。
  `rerun_improvements.py` 随之与权威校正脚本同口径（副作用：单内结论全为「证据不足」时不再产出
  错配建议，而是清空）。
- **fix(analyzer)**: **"需求-测试传导链例行检查"整条特性此前在生产链路从未运行**，而深度根因分析的
  prompt 因此**断言了一个从未查证的事实**。取证：`fetch_requirement_context`
  （`src/analyzer/requirement_context.py`，90 行 + prompt 槽 + analyzer 渲染函数配套完成）全仓
  **唯一**调用者是 `src/analyzer/handlers/analyze.py` 那份没人引用的副本，
  `git log -S "fetch_requirement_context" -- src/analyzer/pipeline.py` 结果为空（从未有过）。
  而 `requirement_context` 是 `ROOT_CAUSE_ANALYSIS_PROMPT` 的**必填** format 键，
  `FaultAnalysisInput.requirement_context` 又有默认值 → 探针实测生产 prompt 每次都输出
  `- 故障单关联测试用例: （无关联记录）`，真实含义却是"从未查过"：**误导性证据比缺特性更糟**
  （LLM 会据此认定"测试未覆盖"是既成事实）。随本批委托改造，采集首次进入深度链路：取到就列
  用例 ID 与需求单原文，取不到就落 `证据缺失声明`（`data_gaps`），未查证的断言不再出现；
  采集自身异常降级为 gap 声明、不阻断分析。
- **fix(test)**: `tests/analyzer/test_incident_injection.py::_stub_deep_dependencies` 补齐
  `get_task_relationship`/`get_related_test_case_ids` 的返回值——真实客户端返回 dict/list，
  而裸 `AsyncMock()` 的子调用返回协程，使需求链采集稳定走"拉取失败"降级分支（测不到正常路径），
  并在套件里留下 3 条 `coroutine was never awaited` RuntimeWarning。
- **fix(analyzer)**: **初筛与复审读的其实不是同一段代码证据**（随 #13 第三步一并关闭）。
  `AnalysisPipeline._collect_diff_content` 用 `"\n".join(生成器)` 且**每个有 diff 的 commit 都留一个
  元素**——"某 commit 只删不加"会产生一个空字符串元素，证据里于是多出一个空行；而**全部** commit
  都只删不加且 commit 数 ≥2 时结果是 `"\n"`：非空的**空证据**，`if all_diff_content:` 判真，
  拿"没有任何新增代码"的单据去跑 `ViolationDetector`。它与 `review/material._build_code_snippet`
  （按段跳过空结果）同语义不同代码，两份的差集恰好落在"删除行不得混入初筛"这条边界上
  （11964851 误报的另一半）。现两者统一走新增的 `build_violation_diff_content()`，由
  `test_material_parity.py` 的同源锁与 `test_pure_deletion_diff_skips_violation_screening` 钉住。
- **fix(report)**: **HTML 报告此前根本不转义**——`Environment(autoescape=select_autoescape())` 的
  无参调用只按文件名**末段**扩展名判定，而我们用的是 `single.html.j2`，末段是 `.j2` → 落到
  `default=False`，故障单标题/描述/代码 diff 这些**不可信输入**原样注入 HTML（`<script>` 直接执行）。
  改为显式 `enabled_extensions=("html.j2", "htm.j2", "xml.j2")`；`.md.j2` 落回 `default=False`
  （Markdown 里 `&` `<` 必须原样出）。由 `test_html_escapes_untrusted_ticket_text` 暴露并守住。
- **fix(report)**: 兜底渲染路径与文件加载路径**逐字节不等**——文件模板用 `keep_trailing_newline=True`
  保留结尾换行，而裸 `Template()` 吞掉尾换行，导致 `.j2` 缺失时的降级输出少一个换行。兜底改用
  `Environment(autoescape=..., keep_trailing_newline=True).from_string()`，两条路径同一契约测试断言相等。
- **fix(report)**: PDF 的**扩展名撒谎**——无渲染依赖却调 `_generate_html` 生成 HTML 正文再以 `.pdf`
  落盘，文件打不开且内容被静默冒名。改为 `NotImplementedError` 并指向"用 `--format html`、浏览器
  可直接打印为 PDF"；同步在 CLI 的格式校验里把 pdf 单独提示，而不是当作可用格式。
- **fix(cli)**: `report generate` 对"缓存里只有原始工单、没有分析结果"的任务照常打印"报告已生成"，
  产出的是只含基本信息的**空壳报告**。现按 `labels/root_causes/violations/improvements` 四项判定，
  无分析结果时先 yellow 提示"请先执行 analyze 命令，再用 report 渲染"再落盘。
- **fix(report)**: 规范违规条目不带 `rule_id`，报告里看到的违规**无法回溯规范库**是哪一条。
  markdown 与 HTML 两处的 violations 列表及 Delphi 撤销项均补 `({{ violation.rule_id }})`。
- **fix(docs)**: 三处文档的 CLI 示例是**跑不通的假命令**——`fault-analyzer fetch --task-id 12345` /
  `analyze --task-id` / `report --task-id`（实测 `fetch`、`analyze` 是命令组，无 `--task-id` 选项）。
  按 `--help` 真实输出改写为 `fetch single <id>` / `analyze single|batch|clusters` /
  `report generate <id> --format markdown|html|json`（并标注 pdf 未实现）：README.md、AGENTS.md、
  docs/DEPLOYMENT.md 三处。
- **test(report)**: 本批验证口径——新增 `tests/report/test_output_surface.py` **+24**（JSON 键集相等、
  HTML 九章节齐全且 improvements 压掉填充句、转义/不转义双向、4 份 `.j2` 与常量逐字节相等、
  默认 generator 确实加载包内模板、文件与兜底两条路径输出相等、cluster/batch JSON 带 tasks 与
  `overall_summary`、CLI `--format` 决定后缀 / 未知格式 exit 2 / pdf 指向 html / 无分析结果如实提示）。
  全量 **2055 passed**，覆盖率 **86.99%**（阈值 82）；`ruff check src/ tests/` 通过、
  `ruff format --check` 297 files clean、`mypy src/` 130 files Success。Gate 1 把本批改动的
  测试文件纳入 mypy 范围后顺带抓出 3 处既存类型误用：两处 `ReportData(type=ReportFormat.MARKDOWN)`
  ——`type` 字段是"报告类型"（`ReportType`）却被填成"输出格式"，报告里渲染出的 type 一直是
  `"markdown"`，改 `ReportType.DETAILED`；第三处是刻意传枚举外值验证守卫的用例，加
  `# type: ignore[arg-type]` 并注明 CLI 侧会先经 `parse_report_format` 拦下。
  连带口径变更：syrupy 快照 `tests/__snapshots__/test_snapshots.ambr` **+6 行纯空行**（新增两块
  guarded 段落各带 1 个前置空行 + 尾换行 1 个），`-vv` 核对差异**不含任何文本变更**后
  `--snapshot-update` 收口。遗留（刻意不在本批动）：`src/analyzer/handlers/report.py:72-79`
  仍有一份重复的填充句实现，属批次 5（#13 pipeline 拆分）范围。
- **fix(config)**: 校验视图漏掉 pydantic 字段默认值，**接线首跑就把在库合法配置判成非法**——
  `ConfigValidator` 看的是 dict，而 `cache.db_path`、`api.api_path_prefix` 这类字段的合法值来自
  `AppConfig` 的字段默认值；仓库根 `config/config.yaml` 的 cache 段恰好省略了 `db_path`，于是
  "sqlite + 未写 db_path"被误报为非法。修法是 `_validated_dict()` 先取 `AppConfig().model_dump()`
  打底、再 deep-merge 用户配置、最后套环境变量覆盖（默认值只从 `AppConfig` 取一份，不在校验器里
  重复硬编码——同 `fail_under` 那条双写教训）。这条误判写进了
  `tests/config/test_repo_config_contract.py` 的用例注记，作为"首跑即抓到"的证据留存。
- **fix(cli)**: 配置校验失败时用户只看到 traceback——CLI 里 **9 处 `except ValueError` 从来接不到**
  `ConfigValidationError`（它继承 `Exception` 而非 `ValueError`），那些分支是死的。先用探针实测坐实
  （`exception type = ConfigValidationError`、输出里只有 loguru WARNING、没有面向用户的提示），
  再收口为 `load_config_or_exit()`：逐项打印待修清单 + 修复指引 + 退出码 1。配套给异常加
  `errors` property 与多行 `_format_message`，并在 docstring 写明"刻意继承 Exception、捕获方必须
  显式列它"。新增 e2e 用例覆盖失败关闭路径（缺 `DEVCLOUD_TOKEN` → exit 1 + 逐项清单）与
  离线命令绕过凭据检查。
- **fix(cli)**: `config set` 的两处假防护 + 一处新开的泄漏面。① 写 schema 里没有的键会被
  `AppConfig`（pydantic 默认 ignore extra）静默丢掉，原来的 `except KeyError` 是死分支，
  `config set llm.temp 0.1` 这种手误会拿到一句绿色的"已设置"而实际什么都没生效——改为 set 后
  按 `hasattr` 逐层回读验证键确实存在才 `save()`（存在性不能用"读回来是 None"判定：
  `logging.file` 的合法默认值就是 `None`，那样会把这条合法键误拒成手误，已补 e2e 用例钉住）；② 默认路径解析后 `config set api.api_key <真token>` 写的正是
  **仍在版本库内**的 `config/config.yaml`（`.gitignore` 从不让已跟踪文件脱管，AGENTS.md 已点名这个
  坑），这是 M5-3 让默认路径真生效时新开的风险面，现按凭据键（`*api_key`）拒绝写入并指向对应的
  环境变量；③ `config path` 未命中时改为打印探测过的候选路径，而不是只说一句"未找到"。
- **docs(release)**: `docs/release-runbook.md` 紧急更正——实测其「构建」小节第 1 步
  `TREE=$(git rev-parse HEAD^{tree})` **复现不了现存交付树**：交付分支与主线双向分叉（主线有交付无
  127 条路径 / 交付有主线无 10 条路径（6 净新增 + 4 改名且改写）/ 406 个同名文件里 122 个内容被改写、18 个仅权限位不同），照该命令重建会一次性
  把 `swagger.json`、`生产环境api.txt`、`task_117*.json` 等真实客户故障数据带回交付包（直接违反
  "禁止提交生产故障数据"），并丢掉主线尚未持有的 `src/utils/atomic_io.py` 等修复；核对清单原有
  "树与工作分支一致 = 相等"一项更与脱敏本身互相矛盾（相等恰说明未脱敏）。四处更正：文件开头加限定语、
  「构建」小节顶部加 ⛔ 禁止执行告警（写明回退点 `a0aedc7` 与解锁条件＝改造方案 M1.1 脚本化 +
  M1.2 三段式验收；该树"良好"的定性连同 M1.2 旧口径已由本节 docs(plan) 条目改判）、核对清单该项改为"预期不相等，差异须逐 blob 差分并归入三类可解释差异"、
  告警内追加 ⚠️ 一项提示 `docs/研发云API/*` 实为改名留存而非移除，**按路径核对脱敏会漏判，须按 blob 逐项核对**。
  构建命令本体未改写——其彻底重写属 M1.1 范围，此处只止血不越界。同步在 `AGENTS.md` §Security 加入同条
  ⛔ 禁令（该文件每次会话自动加载，是防照跑 runbook 的最后一道）并把"门禁三件套随改造落地"的指向从
  `release-runbook.md` 改到改造方案 M4——原指向恰与刚加进去的禁令自相矛盾。

- **docs(security)**: `AGENTS.md` 更正"`config.yaml` 已在 `.gitignore` 中"这一半失实的说法——
  `.gitignore:45` 的模式**确实覆盖**该名，但 `config/config.yaml` 在规则生效前就已提交，而忽略规则
  从不让已跟踪文件脱管，故它至今仍在索引内（`git ls-files` 可证，`git check-ignore` 默认不报已跟踪
  路径，因而更易被误判为已忽略）。实测其 3 处 `api_key` **全为空串**，不构成凭据泄漏；风险在于
  "在本机填入真实密钥即写入被跟踪文件"。指引改为先 `git rm --cached config/config.yaml`，并保留
  `.env` 未跟踪且被忽略的原结论（实测 `check-ignore` 命中 `.gitignore:44`）。

- **docs(plan)**: 交付树分叉计数重算并改用权威口径，附带发现 `githooks/` 权限位缺陷——先前自写
  `comm`/`join` 集合差分**既不可靠也不完整**：中文引号路径漏计 1 个改写文件（记 121，实为 122），
  且整类漏掉 18 个"内容相同、仅可执行位不同"的差异。改以
  `git diff --no-renames --name-status master internal-open-source` 重算得 **A 10 / D 127 / M 140**
  （M 按 blob 再拆 122 改写 + 18 仅权限），并以恒等式 `533 = 406 同名 + 127 剔除`、
  `416 = 406 同名 + 10 专属` 自校验；方案、runbook、本条目内的 121 旧口径全部更正为 122，
  §1.1 补记"计数方法"说明并注明自拼集合运算不再用于交付面核对。
  **顺带暴露新缺陷（改造方案 §4 第 8 条）**：`master: githooks/` 的 20 个 `.sh` 可执行位**全缺**
  （`100644`），交付树 21 个文件却**全部 `100755`**——又一次"交付物比主线更正确"。当前不致断：
  生成的 `.git/hooks/pre-commit` 以 `source`（`:27`）与显式 `bash`（`:221`）加载脚本，不依赖权限位，
  且 Windows `core.filemode=false` 使本机看不出差异；风险面是按路径直接执行脚本的调用方（CI 直调
  `./githooks/gate-8.sh`、xp-gate 安装器、fork 后改写加载方式）。修复成本一行
  `git update-index --chmod=+x`，已并入 M1.0 作收口断言 ③（做完后 `githooks/` 内非 755 的 `.sh` 计数 = 0）。

- **docs(plan)**: 重大改判——**现存交付分支缺整个异步作业子系统**，M1.2 原验收口径作废——按目录拆解
  §1.1 的 127 条"主线有、交付无"时发现：其中约 107 条确为主动脱敏排除，但 **20 条不是排除项，而是
  `internal-open-source` 切出之后主线新增的功能文件**——`src/api/` 的 `job_store.py`、`job_runner.py`、
  `job_notifier.py`、`worker_lease.py`、`file_parsers.py`、`routes/reviews.py` 6 个模块 + 14 个测试
  （实测 `git ls-tree internal-open-source -- src/api/` 14 个文件 vs 主线 20 个）。也就是说
  **交付树里根本没有本方案推荐作为集成骨架的那套作业框架**，"接口层已就绪"对主线为真、对这份交付包为假。
  连带推翻我上一轮亲手写的 M1.2 验收——"脚本产出的树必须与 `a0aedc7` 逐 blob 相等"：照它执行会
  **同时**做两件错事（禁止正确的重建、又放行一个不能提供 `POST /reviews/jobs` 的包），已改为三段式：
  ① 构建目标 = 主线现树 − M1.1(a) 排除 + (b) 改写；② 脱敏忠实性 = **仅对 122 个改写文件**与 `a0aedc7`
  按文件比 blob；③ 完整性 = 20 个功能文件齐备 + 残扫 0 命中；④ 幂等。`a0aedc7` 由此**从"良好交付树"
  降级为"脱敏映射 oracle"**（无秘钥/无内网域/无真实单号，但比主线旧），该定性已同步传播到
  `docs/release-runbook.md` 的 ⛔ 告警、`AGENTS.md` §Security 的 ⛔ 条目与项目记忆三处，并把
  M1.1(a)/§6-8/M1 验收里所有以"整树相等"为前提的措辞改为"纯收录政策裁定"。
  **落这条时自查出两处自己的错数，一并更正**：20 个文件里 `tests/api/` 记 9 个实为 **8** 个；
  "只有 1 处需脱敏"实为 **3 个文件 7 处真实单号**（`tests/api/test_file_parsers.py:262-263`=`11745664`×3、
  `tests/scripts/test_regenerate_improvements.py:63`=`11757373`×2、`tests/test_data_flow_validation.py:197-198`
  =`11743724`/`11745664`），其余 17 个按 `\b11[0-9]{6}\b` 与 `iwhalecloud` 双口径 0 命中。
  另记一条防误伤提示：这 20 个文件另有 5 个会被关键词式扫描误报（`valid_tokens=`、路径穿越用例的
  `secret.txt` 字面量、SSRF 用例的合成私网 `10.1.2.3`、`internal.example.com`、`api_key = "test-key"`），
  它们是测试夹具而非机密，M1.1 残扫须按权威口径计数。改判前已复核原表"内网域名 0 命中"仍然成立
  （主线 48 个文件命中 `iwhalecloud`，交付树 0，含树内的 `tests/e2e/E2E_SETUP.md` 已被改写）。

- **fix(duplicate)**: 改进建议跟随结论，存量 181 单重算——合并 `fix/improvement-reuse-consistency`（08ddb95）补齐增量链路：`reuser.apply_reused_conclusion` 复用清单扩至 `improvements`（深拷贝隔离）、`pipeline._try_reuse_related` 透传、`improvement_recommender.regenerate_improvements` 以 `_generate_improvements` 同口径重算（唯一根因为"证据不足"的单据不产出建议）、`rerun_conclusions` 复审写回契约由两键扩为三键。**该修复 09-04 曾就数据层应用过一次，但主线代码未合入，后续结论复审（旧两键契约）改根因不改建议，脱节原样复发**——本次合并后重算数字与 09-04 完全一致（`总计 181 | 更新 61 | 置空 1 | 无需变更 119`），即为该复发的直接证据。存量重算：措施明细 272 → 252 条、类别 6 → 5（"完善单元测试"归零）、有改进措施单据 180/181 不变（空单由 11843609 变为 11820145，其唯一根因为"证据不足"）；帕累托前两降为 强化代码审查 43.3% / 需求评审机制 39.7%（累计 82.9%）。幂等验证：二次 `--dry-run` 为 0 变更。归档随之重导至 `复盘数据归档-20260908/`（其余 7 个 sheet 逐单未变）。测试：受影响模块 69 passed，全量非 e2e 1835 passed。已知遗留：`pipeline._generate_improvements` 仍不过滤"证据不足"根因（仅混合场景才会错配，本批次 0 单命中），主线口径统一留待后续。

- **chore(security)**: 移除历史凭据替换清单 `replacements.txt` 出库——该文件记录了 3 个真实 API key 明文（研发云 token/LLM key/智谱 key，格式 literal==>REDACTED，自 0606906 起被 git 跟踪），且被 gitleaks allowlist 掩盖告警；`git rm` + `.gitignore` 永久排除 + 移除 allowlist 条目恢复扫描覆盖。全历史审计（169 提交，含 allowlist 盲区补扫）：3 个 key 仅存在于该清单文件本身，其余文件已被早前 filter-repo 历史重写清除；gitleaks 全部 123 命中逐条甄别均为误报（commit SHA/hash 字段命中 `[a-f0-9]{32}` 宽规则、security-001 回归测试伪造样本、文档 curl 占位符）。**凭据处置提醒：3 个 key 视同已泄漏，应立即轮换/吊销**。

- **fix(deps)**: 锁定 `openai>=1.0.0,<2.25`，阻断 3.x 迁移到 httpx2 引发的 CI 类型漂移——openai 3.7.0 把 HTTP 依赖从 httpx 改为 httpx2，`AsyncOpenAI(http_client=httpx.AsyncClient)` 在 CI（mypy 严格检查）下报 `expected "httpx2._client.AsyncClient | None"` 类型不匹配；上界与本地已验证版本（2.24.0，httpx 0.28.1）对齐。

### Security

- **fix(analyzer)**: LLM 出站改为 fail-closed（第二轮 hunk 级摘取，回并 `fix/pre-share-blockers` 的 rank-3 数据外送防护）——`OpenAILLMProvider.__init__` 此前在 `api_key` 非空而 `base_url` 为空时静默回落公网 `https://api.openai.com/v1`，会把内部生产故障载荷（真实客户名 / 内部用户 ID / 源码 diff / 截图 OCR）在**无任何错误与日志**的情况下送往公网 LLM，运行时不可察觉、事后不可撤回；现改为抛 `ValueError` 拒绝启动（清空 `LLM_API_KEY` 即为显式禁用），默认 `temperature` 0.2 → 0.1 以对齐"复盘分析类调用温度须低于 0.2"的口径。摘取面**不含**分支侧 `generate_vision()`：其唯一调用方 `image_evidence._vision_read` 在主线是分叉的另一实现，整取会引入死代码并回退主线已有逻辑。测试：`tests/test_llm_provider.py` 新增 fail-closed 双向断言（有 key 无 base_url 必须抛、无 key 允许空 base_url），`tests/analyzer/test_delphi_reviewer.py`、`tests/analyzer/test_review_base.py` 的 provider 构造补 `base_url`；全量非 e2e **1892 passed / 85 deselected**，`ruff` 与 `mypy src/analyzer/llm_provider.py` 全绿。
- **fix(security)**: Gate 8 密钥扫描改 fail-closed + detect-secrets 次要防线（回并 `fix/pre-share-blockers` 的 rank-3 门禁加固）——此前 gitleaks 未安装或运行出错时 Gate 8 **SKIP 放行**，未装工具的贡献者端到端无任何密钥防护；现改为缺失/错误一律 `exit 1` 阻断（附安装指引），并叠加 detect-secrets 基线比对层：`.secrets.baseline` 以 `scripts/gen_secrets_baseline.py` 跨平台重生成（94 findings / 45 文件，均为测试夹具占位符），仅拦截"基线之外的新增密钥"。`.gitleaks.toml` 同步收紧：原 bare 32-hex 规则会把 commit SHA / 内容哈希误报为 API token，改为要求 `api_token/access_token/auth_token` 关键字上下文；allowlist 从 20+ 条（含 `docs/.*` 全域豁免、`output/.*`、`__pycache__/.*` 等噪音）收缩为 3 组语义明确的豁免（夹具占位符文件、`.qoder/` 工具缓存、扫描基础设施自引用）。验证：全历史扫描 **205 commits / no leaks found / exit 0**（收紧不引入历史误报），暂存面实扫通过。

## [0.3.0] - 2026-09-03

### Added

- **feat(analyzer)**: 重复单识别与结论复用引擎（`src/analyzer/duplicate/`）——三层识别优先级：第〇层 issue no 相同（`issue_map.load_issue_map` 读泄漏缺陷复盘 Excel 的 urId→Issue No 映射，组内已有复审结论的主单存在即直接整体复用其结论与复审状态，不比对内容）、第一层平台显式 relationship（跳过标题门槛但仍过内容候选一致性）、第二层内容相似度（desc≥0.90 或 diff≥0.80 强一致自动复用；过 max(title,desc)≥0.75 候选门槛未达强一致 → borderline 出清单供人工确认）；主从裁决（已有复审结论优先→createdDate 更早→task_id 更小）；`reuser.apply_reused_conclusion` 深拷贝复用 root_causes/conclusion_review/deep_root_causes 并写 `reused_from` 审计（master_urId/source/三项相似度），从单自身字段零污染；pipeline 灰度挂接（`PipelineConfig.reuse_related_conclusion` 默认关闭 + `related_conclusion_provider`/`issue_no_provider` 注入，命中复用跳过根因 LLM 与结论域复审）。测试 +45（全量 1669 passed）。

- **feat(scripts)**: `scripts/align_duplicate_conclusions.py` 存量重复单结论一致性校正——对 `output/progress_*.json` 执行三层识别，strong 裁决的从单整体复用主单结论与复审状态（写回前备份 `duplicate_align_backup_<ts>/`、tmp+replace 原子写、主单无结论跳过、borderline 对出 `duplicate_borderline_<ts>.md` 清单）；幂等续跑：从单已含 reused_from 跳过、主从反转对（复用写回令从单继承复审状态后重跑主从重裁反转）同样跳过防审计链成环；支持 `--out-dir/--cache-db/--issue-map/--dry-run`。存量实跑：60 对复用写回、1 对 borderline 待人工确认。测试 +7（全量 1676 passed）。

- **fix(analyzer/scripts)**: 结论域复审 code-walkthrough 返工（1 critical + 3 major + 3 minor）——C1 `build_fault_info` 逐字符迭代 `extract_added_lines` 返回的 str（code_snippet 变单字符乱码 → 181 单批量重审将因无代码上下文批量误撤结论），改为整段拼接；M1 非数字 urId 抛 ValueError 未捕获中止整批，改为容错入失败清单；M2 全专家失败可观测标注盲区（unparseable_response/invalid_verdict/review_error 前缀不识别），新增基类 `FAILURE_REASON_PREFIXES` 常量供 pipeline 与批量脚本统一判定；M3 幂等续跑把全专家失败单据永久固化（重跑不自动重试），失败单不再写入跳过条件（续跑自动重试，正常单据仍跳过）；m1 progress 写回改原子（tmp + replace，中断不留半截 JSON）；m3 config.yaml 继承注释与实际语义对齐（凭据/网关继承主 llm，模型名为内置默认）；s1 反证门槛比较改 casefold（专家引用大小写变体不触发误降级）；s2 null description 不再把 "None" 字面量送进专家材料/审计。已知限制：HTML 报告暂不渲染 conclusion_review（违规域 delphi_review 同此既有模式）。测试 +7（全量 1606 passed）。

- **feat(scripts)**: `scripts/rerun_conclusions.py` 批量重审复盘结论（结论域 Delphi 复审批量入口，SLICE-5）——幂等续跑（已含 `conclusion_review.reviewed_at` 的单据跳过不重复消费 LLM，中断重跑零浪费；`--force` 强制重审且人工终裁 `manual_review` 迁移保留）；字段保护（读-改-写仅触 root_causes/conclusion_review 两键，violations/delphi_review/improvements 等其他字段零污染）；失败清单（缓存与 API 均无数据记 failed，原文件不被改动）；写回前自动备份至 `output/conclusions_rerun_backup_<ts>/`；`--fetch-api` 缓存 miss 时经 APIClient（读 config.api）重拉任务数据。INV-4 灰度：脚本编程传参 `ConclusionReviewConfig(enabled=True)` 不落 config.yaml；同步补齐 SLICE-2 遗漏的 `config.yaml` conclusion_review 配置段（enabled 默认 false）。测试 +9（tests/scripts/test_rerun_conclusions.py，全量 1599 passed）。

- **feat(ui/report)**: 结论域复审可视化与聚合层防静默消失（SLICE-4）——Markdown 报告新增"结论域复审"块（撤销项逐条列出附裁决理由、pending_rebuild 待人工重建显著提示、reviewer_error 复审失败待人工甄别标注），根因条目附裁决行（复审确认/专家分歧待人工裁决/复审撤销，diverged 与 confirmed 视觉区分）；Streamlit 详情页根因区顶部 pending_rebuild 警示与未复审标记、条目级裁决标注（reviewer_error 下的 diverged 标注"复审失败待人工"）、"🧠 结论域 Delphi 复审"expander（共识轮次/专家意见/撤销项删除线）；聚合层防丢单：批次推断对 pending_rebuild 空结论单显式保留（原来按 root_causes 非空过滤会静默剔除），统计口径区分"复审撤销待重建"与"本来无结论"；`generate_single`/`_generate_report` 增加 conclusion_review 参数（pipeline 报告链路透传）。测试 +11（全量 1590 passed，报告快照随模板空白调整更新）。

- **feat(analyzer)**: pipeline 接入结论域 Delphi 复审（`AnalysisPipeline._review_conclusions_with_delphi`）——固定插入 `_analyze_with_llm` 之后、`_match_standards` 之前（REQ-5）：被撤销的复盘结论不再传导至规范匹配与改进建议（两者读 `result.root_causes`）。撤销策略（REQ-4）：refuted/insufficient_evidence 移出主列表并记入 `conclusion_review.revoked` 审计（不静默清空）、全单撤销标记 `conclusion_status="pending_rebuild"` 待人工重建（不自动重算，用户裁决）；diverged/复审失败保守保留附 `conclusion_verdict` 待人工标记。可观测（REQ-8）：存在撤销且已有深度结论时附 `deep_impact` 标注、全专家连续失败（opinions 全为 reviewer_error 前缀兜底）时附 `reviewer_error=True` 供人工甄别。`scripts/rerun_violations.py` 行为同步修正：结论空单/pending_rebuild 单据照常重算 violations（结论域与违规域互不影响）。测试 +10（全量 1579 passed）。

- **feat(analyzer)**: 结论域 Delphi 复审器落地（`src/analyzer/review/conclusion_reviewer.py` `ConclusionReviewer` + `ConclusionReviewConfig`）——复盘根因结论经双模型交叉专家复核：fact_evidence_auditor@g-deepseek-v4-flash（事实断言逐条核对证据/diff 原文）与 fix_vs_intro_discriminator@g-qwen3.8-flash（判定问题是否本次变更引入，修复性变更/按设计展示不得定性为缺陷）；verdict 语义 confirmed/refuted/insufficient_evidence/diverged。不变量：INV-1 专家级失败兜底 diverged（严禁静默撤真因）、INV-3 refuted 反证门槛（key_evidence 前 60 字符须在证据/diff 原文子串命中，反证不得锚定故障标题/描述，解析层自动降级 insufficient_evidence）、INV-4 灰度（review.conclusion_review.enabled 默认 false，批量脚本编程传参显式启用）；基类新增 per-persona 指令键回退机制（无键回退共享 base_prompt，违规域行为不变）。测试 +18（全量 1569 passed）。

- **refactor(analyzer)**: Delphi 复审机制泛化为通用基类（`src/analyzer/review/base.py` `DelphiReviewerBase`）——providers 构造/多轮循环/匿名反方意见注入/全票共识判定/两级保守兜底不变量（专家级失败→`opinion_failure_verdict` 域钩子、候选级异常→`candidate_failure_verdict` 保守保留）与 verdict JSON 解析、上下文开窗工具下沉基类；`DelphiViolationReviewer` 改为继承实现（仅保留违规域 verdict 词表/persona/prompt/材料组装/撤销应用），行为零漂移（全量 1551 passed 含既有 19 违规复审测试与 6 项新基类不变量测试），为结论域 Delphi 复审（复盘结论 confirmed/refuted 复核）提供机制复用。顺带修复 `tests/test_sprint_gate.py` 在 git hook 环境下的环境污染：pre-commit 实跑注入的 GIT_DIR/GIT_INDEX_FILE 使 tmp repo 的 git 子进程操作被重定向到外层仓库（12 项门禁行为断言误判），子进程环境剔除 GIT_* 变量修复。

- **feat(analyzer)**: Delphi 多专家违规复审引擎固化——初筛（RulesEngine + ViolationDetector）全部违规候选经多专家匿名多轮共识复审（`src/analyzer/review/delphi_reviewer.py`）：strict_rule_checker（逐字对照条款要件）与 runtime_behavior_analyst（分析真实运行行为）独立会话评审，未达共识时注入匿名反方意见进入下一轮；共识误报/证据不足撤销（宁缺毋滥）、共识违规保留附依据、轮尽分歧 diverged 保留标记待人工 + 人工终裁可叠加。配置 `AppConfig.review`（config.yaml review 段），pipeline 在初筛后自动接入，Streamlit UI 与 Markdown 报告渲染复审记录，`scripts/run_delphi_review.py` 批量复审存档。实战：5 单 6 条候选经真实 LLM 复审全部共识撤销（保留集清零），测试 +22（全量 1554 passed / 覆盖率 85.19%）。

- **feat(analysis)**: 根因链路事实纪律强化与引入单号代码变更接入——根因分析 prompt 增加事实纪律七条款（区分修复变更与引入变更、禁止臆测未读代码、结论必须逐条对应证据原文）；引入单号（introduceTaskNo）代码变更接入根因两条链路（新增 `src/analyzer/introduce_diff.py`、`src/analyzer/requirement_context.py` 与配套测试）；LLM 空响应自动重试（本地模型约 20% 空响应概率）；缓存过期清理与 CLI 缓存路径支撑。

### Fixed

- **fix(duplicate)**: 内容层相似度剥离单据模板噪音，消除同项目单据误配对——同项目所有故障单共享的图片 markdown 占位符（`${tenantCosEndpoint}` 链接）、描述固定段落标题（重现步骤/测试结果/期望结果）与标题尾部产品版本号全角括号段（`ZSmart_*_R9.0_Singtel-xxxx`）把字符相似度撑过候选门槛（11832053~11796991 业务内容零匹配却达 t=0.67/d=0.75 误报回归）；新增 `_normalize` 清洗（图片 markdown/段落模板标题/版本号括号段正则剥离），title/desc 参与相似度前先剥离、desc 清洗后再切片。验证：误报对清洗后不再配对，5 对 content 来源存量复用复核全部为真重复（含"拷贝自缺陷"标注与同一 INC 单号）保持 strong，align 重跑 60 对幂等 skip、borderline 归零。测试 +3（全量 1679 passed）。

- **chore(reports)**: 基于修复后数据重跑《复盘分析报告.xlsx》《复盘分析汇总.md》《复盘综合分析报告.md》，规范违规统计（18 条/12 起检出）、产品线维度（数渠 89/BSS 83/电商 9）、改进建议去重（381 条/单内零重复）与 progress 数据三方完全同步。
- **fix(analysis)**: 改进措施重复罗列修复——`ImprovementRecommender.recommend_measures()` 按 `(category, priority)` 选模板，不同根因文本（如"边界条件未处理"/"异常处理不当"）命中同一模板时产生完全相同的措施条目（181 单中 93 单单内重复，最多同一条措施重复 3 遍）。新增 `_merge_duplicate_measures()`：同类别同优先级合并为一条，`root_cause` 顿号连接保留全部根因、`rule_ids` 去重合并、`expected_impact` 保留最高频根因占比；新增 `scripts/rerun_improvements.py` 从 progress 的 root_causes/violations 离线重算（备份至 `improvements_dedupe_backup_*`，不重跑 LLM）。重算后措施 488→381 条，单内重复归零，两份报告同步重跑。
- **fix(scripts)**: `generate_client_report.py` 产品线归属改用业务复盘"责任产品线"权威映射（`scripts/extract_product_line_map.py` 从三个产品线复盘xlsx提取，`output/product_line_map.json`，181 UR：数渠 89 / BSS 83 / 电商 9，与业务口径零冲突）；标题推断降级为映射未命中时的回退（历史错误率 34%）；新增电商产品线分类（原映射不存在，被并入数字渠道）。
- **fix(rules)**: 规范违规检测四项隐含缺陷修复（A1/A2/A3/A7）——① 新增 `src/utils/diff_utils.extract_added_lines()`，规则引擎与违规检测器只检测 diff 新增行（删除行/上下文行是历史或被移除代码，混入会被误判为本次引入，见 11964851）；`code_changes` 只检测 `new_content`，不再降级检测 `old_content`。② `security-001` 正则收紧为明确凭证词（password/secret/token/api_key 等），移除裸词 `key|token`（IGNORECASE 下 cacheKey/KEY 等普通变量名大量误报，修正前 41/181 单命中），要求值长度≥6 过滤占位符；evidence 从 `re.findall` 分组元组改为完整代码行（旧证据如 `['KEY','key',...]` 无法复核）。③ `J000025 非线程安全集合` 增加 `context_pattern` 多线程上下文前置检测（无 Thread/Executor/parallelStream 等特征不报）。④ `Rule` 模型支持规则级 `flags`（默认 IGNORECASE 保持兼容），与 `violation_detector` 的 per-pattern flags 机制对齐。修复后重算 181 单：违规 2→18 条（security-001×6、SEC-J00033×6、J000025×4、J000066×1、SEC-J00002×1），新增 `scripts/rerun_violations.py`（备份后仅重算 violations 字段，不重跑 LLM）。后续人工逐条复核 + Delphi 多专家复审双重确认：敏感信息类 12 条（security-001）及残留 6 条命中（J000025×4/J000066×1/SEC-J00002×1）全部为误报，撤销依据存档于各 progress 的 `violation_review`/`delphi_review` 审计记录。
- **fix(utils)**: `AdaptiveRateLimiter.acquire()` 改为 asyncio.Lock 锁内原子预约放行时刻 + 锁外 sleep，消除并发雷群效应；`get_running_loop()` 替代 3.12 已废弃的 `get_event_loop()`；删除 `src/embedding/generator.py` 中的旧副本，统一使用共享实现（重新导出保持测试导入兼容）。
- **fix(analyzer)**: 图片证据链路端到端贯通（`PipelineResult.image_evidence` 字段 → 赋值 → progress 持久化 → 读端生效）；图片下载 `httpx.Client` 改 `AsyncClient` + `follow_redirects`（消除事件循环阻塞与静默重定向失败）；深度根因链路复用 extractor 成员实例；恢复意外异常安全掩蔽（含敏感内容的异常详情不写入对外结果，排查走日志 `exception_type`+`task_id`）；根因推理日志 print→loguru 规范化。
- **fix(feedback)**: `recurrence_detector._parse_timestamp` 解析失败返回 `None`（不再伪造 `now()`），成功解析的 aware 时间戳统一归一化为 UTC naive 后返回，消除与 naive 值混排时 `min()/max()` 抛 `TypeError` 的崩溃风险。
- **fix(analysis)**: `weak_encryption` 弱加密检测误报修复（故障单 11964851）——旧正则缺少词头 `\b` 且全局 IGNORECASE，JS 的 `.includes()` 词尾 "des" 被误判为弱加密；改为双侧词边界 + 算法常量大小写敏感（md5/sha1 允许小写），`VIOLATION_PATTERNS` 支持 per-pattern `flags`，新增回归测试覆盖真实误报样本与真实弱加密用法。
- **fix(scripts)**: `reanalyze_with_images.py` 覆盖生产 progress json 前自动备份至 `output/reanalysis_backup/`（低质量重分析可随时恢复）；`run_all_parallel.py` 的 `_to_record` 补写 `image_evidence` 字段，打通图片证据到 progress 数据的持久化。
- **chore(architecture)**: `architecture.yaml` 清理 ChromaDB 移除后的悬空 `src/storage` 引用（cli/ui），feedback 层依赖修正为 core/utils/config、knowledge 层收窄为 core，消除重复层定义；CLAUDE.md/AGENTS.md 文档同步对齐；Delphi 三轮走查共识记录入库。
