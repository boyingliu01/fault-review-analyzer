# Sprint Decisions (sprint-20261014-79)

## Decision DR-001
- **Phase**: 1/6 PREP
- **Question**: 规模评估与隔离方式
- **Options**: lightweight / standard / complex
- **Choice**: **complex**
- **Rationale**: 改动涉及改进措施生成核心路径（improvement_recommender / pipeline / analyzer / sql_change_analyzer）+ 冻结契约测试，且影响全部 181 单 improvements 输出，需回归重算；用户明确要求完整 sprint + 不可跳过头脑风暴。master 为保护分支，已建 worktree 隔离。
- **Timestamp**: 2026-10-14T11:54+08:00

## Decision DR-002
- **Phase**: 2/6 DESIGN（架构选型，用户裁定）
- **Question**: 改进建议「类目 + 措施」由什么驱动？
- **Options**:
  - A) 证据驱动确定性分类（standard_matches/labels/sql_change_summary/violations 级联，删除根因文本关键词扫描）
  - B) 纯 LLM 驱动（actionable_improvements 唯一来源）
  - C) 混合（LLM 主 + 证据兜底）
- **Choice**: **C 混合（LLM 主 + 证据兜底）**
- **Rationale**: 用户原始诉求"让 LLM 得出改进措施、而非根因关键词匹配"。但 181 单 review_*.json 未持久化 actionable_improvements/layer（仅在线瞬态存在），纯 LLM 会令离线重算全空且非确定。混合方案：①类目由证据确权（standard_matches.category / labels 环节 / sql_change_summary / violations），彻底消除"DB 证据却归需求类"自相矛盾；②措施文本在线消费 LLM actionable_improvements，缺省/离线走证据模板兜底；③一致性校验：LLM 类目与证据冲突时回退证据类目并告警。这样既让 LLM 产出改进、又保证离线可复现与自洽。
- **Timestamp**: 2026-10-14T12:10+08:00

## Decision DR-003
- **Phase**: 2/6 DESIGN（LLM 增强范围，用户裁定）
- **Question**: 在线是否消费 LLM actionable_improvements 作为措施措辞增强？
- **Options**: 纳入本 sprint / 严格仅证据驱动留待后续
- **Choice**: **纳入本 sprint**
- **Rationale**: 用户要求 LLM 主驱动，故在线（pipeline 实时跑）若有 actionable_improvements 且校验通过（action 非空、priority∈{高/中/低}）即用其措辞覆盖措施文本，类目仍以证据为准、rule_ids 以 standard_matches 为准。注意：本沙箱无 DEVCLOAD_TOKEN，该路径以单测注入假 deep_root_causes 验证映射，live 质量需用户环境实跑确认。
- **Timestamp**: 2026-10-14T12:10+08:00

## Decision DR-004
- **Phase**: 2/6 DESIGN（提交方式，用户裁定）
- **Question**: 本次修复的提交组织
- **Options**: 整体合一 PR / 拆「紧急止血」先行 PR
- **Choice**: **整体合一 PR**
- **Rationale**: 证据驱动分类 + SQL 解析修复 + 契约测试修正 + LLM 措辞增强 + 181 单重算核对，单 PR 闭环，review 聚焦。
- **Timestamp**: 2026-10-14T12:10+08:00

## Decision DR-005
- **Phase**: 2/6 DESIGN（评审纪律替代说明）
- **Question**: R1 需求评审 / R2 delphi 三模型共识在本环境如何执行？
- **Options**: 真实 3-model delphi（环境不支持）/ 本地 self-review + 用户 AskUserQuestion 裁定
- **Choice**: **本地 self-review（深度代码实证）+ 用户裁定（AskUserQuestion 已记录 DR-002/003/004）**
- **Rationale**: 本沙箱无 3 模型 delphi 能力、gh 未认证。以"读真实代码 + 实跑 12028333 数据"替代 R1 实证；用户通过 AskUserQuestion 的三项裁定即 R2 共识（≥90% 等效）。明确标注此为环境降级，非设计缺陷。
- **Timestamp**: 2026-10-14T12:10+08:00

## Decision DR-006
- **Phase**: 3/6 BUILD（设计精化，实测驱动）
- **Question**: 类目应由"整单单一证据类目"还是"逐根因分类 + 强证据覆盖"决定？
- **Options**: A) 整单单一证据类目（全部根因共享一类）；B) 逐根因关键词分类 + 具体强证据整单覆盖
- **Choice**: **B（逐根因 + 强证据覆盖）**
- **Rationale**: 实测 batch-20261013 发现方案 A 把多因单压成单一类——12039738 根因[性能问题/设计缺陷/测试不足] 被压成单一"性能/数据库类"，丢失设计/测试维度，违反 AC4"DB/设计/测试归位"。方案 B 保留逐根因粒度（12039738 → [性能/数据库类, 设计类, 测试类]，与旧一致且更自洽），同时用具体强证据修复错配。
- **Timestamp**: 2026-10-14T13:40+08:00

## Decision DR-007
- **Phase**: 3/6 BUILD（覆盖权边界）
- **Question**: 哪些证据具"整单覆盖权"？
- **Options**: 全部证据 / 仅具体高信号证据（database_design/sql/security + sql 索引）/ 仅 database_design
- **Choice**: **仅具体高信号证据：database_design/sql → 性能/数据库类，security → 违规类，sql 建/删索引 → 性能/数据库类；宽泛 java_coding 不覆盖**
- **Rationale**: database_design 是导致 issue 错配的最强具体信号（12028333 → DB，修复"DB 证据却归需求类"）。java_coding 几乎每单都有（宽泛），若覆盖会把多因单压成单类（同 DR-006 问题）。security→违规类按 spec REQ-1 保留。无任何 std/violation/sql 时，labels 环节作弱证据兜底。root_causes 自由文本仅经**已修正的关键词兜底**参与逐根因分类（不再有"需求类在性能类之前""遗漏/缺失泛化词"的旧病灶）。
- **Timestamp**: 2026-10-14T13:42+08:00

## Decision DR-008
- **Phase**: 3/6 BUILD
- **Question**: `_build_db_measure_detail` 判"含索引/约束动作"的判据？
- **Options**: 看 category_counts 的**键**是否存在 / 看**计数 > 0**
- **Choice**: **计数 > 0**
- **Rationale**: category_counts 恒含全部 11 个键（值多为 0），旧实现只看键存在 → 零计数也误报"脚本已含建索引/约束变更"。REQ-5 使 ALTER ADD INDEX 正确归 create_index 后，改按计数>0 判定才准确（12028333 存储数据 create_index=0 → 走表名提示分支，更诚实）。
- **Timestamp**: 2026-10-14T13:45+08:00

## Decision DR-009
- **Phase**: 3/6 BUILD（盲评 Issue 1 处置）
- **Question**: `evidence_override_category` 的 violations 分支持续读 `v["category"]`（生产恒 None）——删除还是实现？
- **Choice**: **实现**：新增 `_violation_to_internal()`，按规则 ID 确定性前缀推导（`SEC-`/`SEC_` → 违规类；`DB-`/`DB_` → 性能/数据库类），显式 category 仍优先
- **Rationale**: 生产 violations（code_analysis/report）只写 rule_id/rule_name/severity/message/evidence，无 category ⇒ 旧分支死代码，spec REQ-1 声称的"violations 的 security → 违规类"从未生效。安全规则 ID 有稳定 `SEC-J000xx` 约定（violation_detector.py 实锤），按前缀推导既让承诺可兑现，又不引启发式臆测。补 4 条单测锁定。
- **Timestamp**: 2026-10-14T14:46+08:00

## Decision DR-010
- **Phase**: 3/6 BUILD（盲评 Issue 2 处置）
- **Question**: labels 整单弱证据覆盖是否对多因单生效？
- **Choice**: **多因单不套用**：`evidence_override_category(rec, *, multi_cause=False)`，`multi_cause=True` 时跳过 labels 弱证据 → 逐根因兜底
- **Rationale**: labels（如"编码环节"）是**整单级**标签，无法对应到具体根因；对多因单套用会把 [性能/设计/测试] 压成单一代码类，直接违 DR-006/AC4 的粒度保护。仅保留单因单使用（无粒度风险）。补 2 条单测。
- **Timestamp**: 2026-10-14T14:47+08:00

## Decision DR-011
- **Phase**: 3/6 BUILD（盲评 Risk 1：REQ-4 范围裁定）
- **Question**: spec REQ-4（持久化 `deep_root_causes` 使离线重算走 LLM 主路径）本 sprint 交付还是延后？
- **Choice**: **延后（deferred）**
- **Rationale**: ① 非本 bug（改进建议错配/丢弃 LLM 项）修复所必需——在线路径已由 REQ-3 消费 LLM 措辞，离线由 REQ-2 证据兜底；② 实现需把 `deep_root_causes` 加入 `_ANALYSIS_PAYLOAD_RESULT_FIELDS`，而 `tests/analyzer/test_analysis_payload.py` 锁定 payload 键集 **==** `_ANALYSIS_FIELDS` 读/渲染契约，会连带扩散到渲染链与契约测试——正是本 sprint 刻意回避的敏感面；③ 单列 follow-up sprint，避免扩大爆破半径。REQ-4 已在 specification.yaml 标 `status: deferred`。
- **Timestamp**: 2026-10-14T14:48+08:00

## Decision DR-012
- **Phase**: 2/6 DESIGN（R1 门禁裁决）
- **Question**: R1 三席 2/3 APPROVED（可行性 REQUEST_CHANGES，0 critical / 6 major），门禁未全票时下一步？
- **Options**: 覆盖放行并继续 / 缩减为 dry-run-only（M1） / 停止
- **Choice**: **覆盖放行并继续**
- **Rationale**: 架构与技术席均 APPROVED（confidence 9）；可行性席已从 4 critical 降为 0 critical，6 条 major 中 FC-01/03/05 属已显式接受的流程/部署风险，FC-02 属 BUILD/VERIFY 计划，FC-06 为措辞固化，FC-04（3xx 重定向）以 `follow_redirects=False` 契约测试在 BUILD 锁定。覆盖不改变写入纪律：自动化全 mock；真实写入仍需指定测试单 + 显式授权后人工 `--apply`。
- **Timestamp**: 2026-11-04T09:22+08:00


## Decision DR-013
- **Phase**: 2/6 DESIGN（Phase 2 完成转换的证据口径）
- **Question**: `phase-transition 2 completed` 的证据校验要求 `requirements-reviewed.json` 呈现三席全 APPROVED，但 R1 的真实结果是 2/3（可行性 REQUEST_CHANGES，ratio 0.667）
- **Options**: 把 R1 记录改成三席 APPROVED 以满足门禁 / 用审计化的 `--skip-evidence` 如实说明并转换
- **Choice**: **`--skip-evidence`，不改写任何专家裁决**
- **Rationale**: R1 的两个非 APPROVED 事实（可行性席 REQUEST_CHANGES、consensus 0.667）是真实历史，改成全票即造假；门禁的 `verdict === 'APPROVED'` 硬条件与"用户已覆盖放行"这一事实无法在证据文件里同时表达。故按其官方旁路转换，理由如实写明：R1 2/3 + 用户 DR-012 覆盖；R2 设计评审 round 11 三席 3/3 APPROVED（0 critical）。跳过记录会进 retro 报告，可被审计。
- **Timestamp**: 2026-11-04T12:40+08:00

## Decision DR-014
- **Phase**: 4/6 VERIFY（批次 A code-walkthrough 依据处置）
- **Question**: 可行性席（分片提交）提出 `_protect_task_id` 边界与 `_LONG_TOKEN` 字符集不一致，以及 `release()` 先读后 unlink 的 TOCTOU，是否修复？
- **Options**: 两项都修 / 只修边界集 / 两项都按残余风险驳回
- **Choice**: **只修边界集**：`_TOKEN_CHARS = [A-Za-z0-9+/=_.\-]`，`_protect_task_id` 与 `_LONG_TOKEN` 共用同一字符类；TOCTOU 按 AC-23 残余风险接受，不改删锁路径
- **Rationale**: 边界集是真泄漏面——`sk-123-abcdefghijklm` 这类令牌在 ② 被切开后两段各 <20 码点，③ 无法再匹配 ⇒ 绕过脱敏；已补 3 条回归断言。`release()` 的读/删窗口只有锁主自己会触发（acquire 从不自动删锁、陈旧锁需人工删除），跨机/竞态属 AC-23 明示的残余风险；为微秒级窗口引入 rename 交换会让锁语义更复杂且难以测试。
- **Timestamp**: 2026-11-04T14:45+08:00

## Decision DR-015
- **Phase**: 4/6 VERIFY（Delphi 席位切换与有界重试终止）
- **Question**: 内部本地模型频繁调整导致评审不稳定；用户裁定改用 whalecloud 三席（arch=s-deepseek-v4.1-flash、tech=s-glm-5.3-flash、feas=g-ling-3.1-flash）并重跑。末轮仍有 5 份材料非 APPROVED，是否继续循环？
- **Options**: 继续逐条循环直到全票 / 按有界重试停止并交人工裁决 / 覆盖放行
- **Choice**: **按有界重试停止，交人工裁决**；末轮意见与规格原文的逐条对照见 `.sprint-state/phase-outputs/cw-final-adjudication.md`
- **Rationale**: 本轮真实修复了 3 处可判假缺陷（`_network_kind` 的 realpath 异常改为 fail-closed、`_audit_int` 去掉版本相关的全零漂移、`_run_apply` 删除不可达的 LOCK_ERROR 合成），测试 375 passed / 2 skipped、ruff/mypy 全绿。剩余阻塞意见均可由规格原文（AC-14/AC-17/AC-19、REQ-7/REQ-8）或代码不变式/既有测试反证，且架构、可行性两席每轮都会派生出新的次要意见，继续循环只会扩大噪声。按既有规则"集中修一轮后同文本重跑；仍非全票就停下"，不再自动迭代。
- **Timestamp**: 2026-11-04T19:10+08:00

## Decision DR-016
- **Phase**: 4/6 VERIFY（门禁状态）
- **Question**: `.code-walkthrough-result.json` 要求三席 APPROVED；当前为架构/可行性 REQUEST_CHANGES、技术 4/5 分片 APPROVED。
- **Options**: 伪造全票写入结果文件 / 保持门禁阻断并等待人工裁决 / 记录真实裁决后按旁路继续
- **Choice**: **保持门禁阻断，等待人工裁决**（不写 `.code-walkthrough-result.json`）
- **Rationale**: 写入 APPROVED 与事实不符，等同 DR-013 明确拒绝过的造假。若用户裁定覆盖，则按 DR-013 的做法记录真实裁决与理由后再转换；若要求继续修，则只针对被点名的具体条目，不再重跑全量分片。
- **Timestamp**: 2026-11-04T19:10+08:00

## Decision DR-017
- **Phase**: 4/6 VERIFY（code-walkthrough 门禁的人工裁决落地）
- **Question**: 用户选 A（记录式放行）。但读门禁实现后发现 A 的字面做法不可诚实执行：`hooks/lib/validate-code-walkthrough.cjs` 的 schema **没有 override 字段**，硬要求三席各自 `verdict=APPROVED`、`result_type=delphi_expert_result`、无 error/fallback 标记、`consensus_ratio>=0.90`、`expires-timestamp==3600000`、`commit==HEAD`、`branch==当前分支`，且逐席 `requested_model` 必须等于 `.delphi-config.json` 的席位。真实结果是架构/可行性 REQUEST_CHANGES、技术 4/5 分片 APPROVED。
- **Options**: ①把三席写成 APPROVED 以满足门禁 ②记录真实裁决与覆盖理由、**不写**证据文件，并披露 Gate MW 的残余阻断 ③继续重跑循环
- **Choice**: **②**（按 DR-016 事先承诺的"若用户裁定覆盖，则按 DR-013 的做法记录真实裁决与理由后再转换"执行）
- **Rationale**: ①即 DR-013 明确拒绝过的造假，且本次连"用户已覆盖"都无法在证据文件里表达——写进去的每一个字段都会与台账里的真实 JSON 矛盾。③已被实测否证：同一席同一材料重跑会改判（`cw-c-f1-tech-t1` r3/r4 APPROVED → r5 REQUEST_CHANGES；`cw-c-f2-tech-t2` r4 REQUEST_CHANGES → r5 APPROVED），继续循环只扩大噪声。②保留全部真实裁决（`cw-*.json` 台账 + `cw-final-adjudication.md` 的逐条规格引文反驳），Phase 4 的完成证据走**真实**的 `test-alignment-report.json`（#367，PASS，无需 --skip-evidence）。
- **残余阻断（必须披露，不得规避）**: Gate MW 在 **pre-push** 对非 main/master 分支硬阻断，本仓 `checkWalkthrough` 在 phase-transition 里只导出未调用 ⇒ Phase 4→5 转换不受它拦，但**本分支任何 push 都会被拦**，直到存在真实全票走查或用户另行裁定。不以"改推 master 以触发 MW 的 main_branch_push 跳过"来规避。
- **Timestamp**: 2026-11-12T20:57:26+08:00

## Decision DR-018
- **Phase**: 5/6 SHIP（分支完成决策，原生 4 选项）
- **Question**: publish 全部工作尚未提交（22 个已跟踪修改 + 25 个代码面新文件），且按 DR-017 未写 `.code-walkthrough-result.json` ⇒ Gate MW 会拦住 `sprint/2026-11-03-01` 的任何 push。如何完成分支？
- **Options**: ①提交后保留分支、暂不 push（唯一不被门禁阻断且无需规避的路径，我方推荐）②提交 + push + 建 PR（需用户先明确裁定 Gate MW 本次放行）③提交 + 本地合并到 master（随后 push master 会命中 `main_branch_push` 跳过）④丢弃分支（不可逆，需输入分支名确认）
- **Choice**: **③ 提交 + 本地合并到 master**。用户在选择时已看到该选项预览里明示的规避点：`git push origin master → Gate MW skipped (main_branch_push)`。
- **Rationale**: 这是用户以明确选择**推翻 DR-017 的"不以改推 master 规避 MW"承诺**，属人工裁定放行，不是我方自行规避。放行的实质依据仍是 DR-017 记录的那一套：末轮非全票的每条意见都有规格原文/代码不变式/既有测试的逐条反驳（`cw-final-adjudication.md` §3），停止循环有实测依据（同席同材料重跑会改判），Phase 4 的完成证据是**真实 PASS** 的 `test-alignment-report.json`（score 100、13 个测试文件、未用 `--skip-evidence`）。
- **不做的事（与 DR-013/DR-017 一致）**: 不伪造 `.code-walkthrough-result.json`、不用 `--no-verify`、不手改任何门禁脚本、不删改真实裁决台账。
- **残余披露**: 走查末轮非全票的事实**不因合并而消失**；master 上的这次合并未经 Gate MW 的走查校验，属人工裁定放行。真实裁决台账（112 份 `cw-*.json`，359 KB）随本次提交入库以便跨机复核；549 份分片材料 `.md`/`.err` 属可再生输入，未入库（本机留存）。
- **Timestamp**: 2026-11-12T23:01:16+08:00

## Decision DR-019
- **Phase**: 5/6 SHIP（Gate 11 拦死每笔提交）
- **Question**: 实际执行的全局钩子 `~/.config/xp-gate/hooks/pre-commit:5284` 调 `bash "$SPRINT_GATE_SCRIPT" --pre-commit`，而 `hook-module-resolution.sh` 生成的 `HOOK_ADAPTER_DIR_TIERS` 是 **project-first** ⇒ 胜出的是本仓 vendored 的 `githooks/sprint-gate.sh`，它只认 `--pre-push` ⇒ 打 usage 后 rc=1 ⇒ 钩子判 `❌ BLOCKED`，**任何提交都进不来**，且 `xp-gate doctor` 全绿。怎么修？
- **Options**: ①整体采用上游 0.37.3 那份脚本 ②只给仓库那份补 `--pre-commit` 模式（输出官方同形 JSON decision）+ 显式 UTF-8 读取，**保留现有严格分支语义** ③手改全局钩子体绕过 Gate 11
- **Choice**: **② 最小兼容修复**（用户选"最小兼容修复（推荐）"），独立一笔提交 `afb808d`，不混进 publish
- **Rationale**: ①已实测否决：上游那份 pre-push 对非 `sprint/*` 分支直接 `{"decision":"skip"}`，本仓 20 条既有契约测试 **16 failed / 4 passed**，等于把严格分支语义换掉。③违反"不手改门禁脚本"（DR-018）且 `hooks/pre-commit` 被 manifest 以 sha256 登记，升级会覆盖回来。②只补钩子实际调用的那个模式，判据语义比上游更严（状态文件读不懂 ⇒ **deny**，上游是 skip 放行）。
- **证据**: shellcheck 干净；两种模式在真仓上各跑一次；钩子 lib 解析到 `decision=allow` + `allow_reason=checks-passed`；deny 路径复现可读的 `❌ BLOCKED - Gate 11: Sprint Flow (delphi-review not APPROVED: …)`；新增 16 条测试对**修复前**的脚本全红；fail-open 逐行复核无"exit 0 却没有可识别 decision"的路径。
- **上游登记**: [#806](https://github.com/boyingliu01/xp-gate/issues/806)（vendored 脚本不认 `--pre-commit` + project-first 让旧副本胜出 + doctor 全绿）、[#807](https://github.com/boyingliu01/xp-gate/issues/807)（两处"未验证却背书"）。均 `bug` / `p1-should-do`，OPEN。
- **撤销条件**: 上游修好并发版后，先证明 `doctor delphi`/`doctor` 能报出这两类形态，再删本仓 `--pre-commit` 兼容块与 `TestPreCommitMode`，改回"只认上游"。**#807 的前半（上一个 sprint 的 APPROVED 仍判 checks-passed）本次并未修**——只把 verdict 时间戳打进 message 让它可见；实测本 sprint 的 Gate 11 就是拿 `2026-10-12T16:28:50Z` 的旧 verdict 判 PASS（比 sprint 开始早 22 天），这一条仍属未验证背书。
- **Timestamp**: 2026-11-13T00:05+08:00

## Decision DR-020
- **Phase**: 5/6 SHIP（提交过程中门禁抓出的三条本仓缺陷）
- **Question**: publish 这笔提交连续被拦三次，逐条定位后是：①`test_release_gate.py` 两条用例假设 `tmp_path` 与仓库同卷（本机仓库 D:、TEMP C:）②`test_audit.py` 的 1 MiB 脱敏用 1.0s **墙钟**上限，门禁 `-n auto --cov` 下插桩 + 抢占让它假红 ③Gate 8 的 gitleaks 把脱敏测试的两个合成令牌判成密钥。怎么处置？
- **Options**: ①放宽/删除断言让它过 ②修夹具与判据形态、保持功能断言强度，白名单按既有窄范围口径 ③用 `--no-verify` 跳过
- **Choice**: **②**，随 publish 同笔提交 `fe49a29`
- **Rationale**: ①等于把防护网剪断（AGENTS.md 明令"测试失败时改断言"是反模式）；③是 DR-018 明列不做的事。三条都不是业务代码缺陷：①②是**依赖宿主布局/负载的假门禁**，③是合成夹具与密钥规则的正常冲突。
- **处置与实测**:
  - ①同卷自检两个锚点同取 `tmp_path`，另新增"`DEFAULT_LOCK_DIR` 必须是相对路径"钉住缺省配对由构造同卷；默认 C: basetemp 下 11 passed。
  - ②改为**标度比 + 绝对 CPU 上限**双判（10 倍输入 ≤ 20 倍耗时；1 MiB < 5s CPU）。正向：裸跑 0.11s、coverage 0.63s、门禁 16 路 + 分支覆盖 1.27s 均过；反向：故意二次的实现 11.7s / 12.9s 被**两条判据各自**判红。原来的 1.0s 上限在插桩下判的是"机器多快"，不是复杂度。
  - ③`.gitleaks.toml` 新增白名单：**精确锚定** `tests/publish/test_audit.py` + `regexTarget="secret"` 的两条形态正则（`^[0-9]{3}=[a-z]{15}$`、`^(?:[A-Z][0-9][a-z][0-9]){6}$`），沿用 23632.md 那次"只写 paths 会整文件豁免"的实测教训。双向锁 `TestPublishAuditFixtureAllowlist`：夹具必须绿、同路径塞真形态 `ghp_` 高熵密钥必须仍红；夹具值在测试里运行时构造，避免门禁文件自指变红。detect-secrets 基线核对本来就通过（3 处 finding 全在基线内），未重生成基线。
- **复验**: `tests/publish` 在 `-n 16 --cov` 下 376 passed / 2 skipped；`test_gate8_secret_gate.py` 18 passed；提交时全量 **3354 passed / 21 skipped @ 93%**，Gate 8 暂存面 305 KB 扫描 no leaks。
- **Timestamp**: 2026-11-13T00:25+08:00

## Decision DR-021
- **Phase**: 5/6 SHIP（远端整合方式 + push 授权）
- **Question**: 2026-11-13 `git fetch origin master` 实测远端已由 `7116bcc` 前进到 `d19572c`（另一台机器 2026-11-04 的两笔 CI 修复 `c469732`/`d19572c`），本地 master **2 behind / 10 ahead** ⇒ DR-018 当时"推 master 即 fast-forward"的前提**已失效**，直接 push 会被拒（non-fast-forward）。如何整合远端并完成推送？
- **Options**: ①merge（保留本地 10 笔提交形状，多一个 merge commit）②rebase（线性，但改写本 sprint 全部 SHA，已归档台账引用的 `afb808d`/`8dc4577`/`fe49a29`/`233cb62`/`98380d5` 全部失效）③继续搁置不推
- **Choice**: 用户先裁定「**远端代码pull到本地之后和本地新开发的代码合并**」⇒ 取 **①merge**；随后「**提交推送合并**」⇒ **授权提交记录并 push master**
- **Rationale**: rebase 会让 112 份走查台账与 DR-018~DR-020 里引用的提交号全部指向不存在的对象，等于毁掉跨机复核能力；merge 保留形状且探针证明无冲突。发现前提变化时**先停下核对再动手**，未机械执行 DR-018 的 push。
- **实测**:
  - 只读探针 `git merge-tree --write-tree --name-only master origin/master` → rc=0、无冲突清单、结果树 `2314184a`；唯一双侧都改的 `pyproject.toml` 区域不重叠。
  - `git merge origin/master` → **`a6afb5d`**，双亲 `98380d5`（本地）+ `d19572c`（远端），`ort` 策略，4 文件 +18 行。
  - 合并后 `rev-list --left-right --count origin/master...master` → **`0  11`**；已跟踪面 0；`0.11.2` / `fail_under=82` / `lizard==1.21.3` / `src/publish/` 8 模块均保留。
  - **合并树全量回归**（合并前的 3354/21 不覆盖这 2 笔远端提交）：`3354 passed / 21 skipped / 16 warnings in 230.17s`，exit 0，`TOTAL 10820 stmts / 638 miss` ⇒ **92.72%**（阈值 82 达标），7 snapshots passed。用例数与合并前一致符合预期：远端两笔对 `src/` 零改动。
  - 合并提交**未跑 pre-commit 门禁链**（`git merge` 不触发 pre-commit；本机钩子目录只有 `pre-commit`/`pre-push`/`post-commit`/`post-merge`），其质量证据是上面那次合并后全量回归，不冒充"门禁全绿"。
- **Gate MW 披露（push 前第二次明示）**: 推 master 会命中 `main_branch_push` 跳过 ⇒ 本次推送**未经 Gate MW 的走查校验**；**走查末轮非全票的事实不因合并或推送而消失**（架构/可行性 REQUEST_CHANGES，逐条反驳见 `cw-final-adjudication.md` §3）。这是 DR-018 之后用户的**又一次显式授权**，不是我方自行规避。
- **URL 来源核对**: push 前重新执行 `git remote get-url --push origin` → `https://github.com/boyingliu01/fault-review-analyzer.git`，与"把合并后的 master 推回本仓"的当前目标同源；fetch/push 两侧一致，**无 routify 一类临时代理替换**。
- **本次未处置（留待裁定，不阻断推送）**: ①SHIP→CLOSE 门禁第 1 项仍 FAIL（DR-018 选本地合并，从未建 PR）、第 4 项 WARNING（最新 release 仅 `v0.8.0`，pyproject 已 `0.11.2`）②`lizard` 钉版 `1.21.3` 与本机 PATH 上的 `1.25.1` 漂移（venv 内未装），全仓无版本锁断言 ⇒ 门禁看不见，未擅自装包/降级改环境。
- **Timestamp**: 2026-11-13T07:35:38+08:00

## Decision DR-022
- **Phase**: 5/6 SHIP（push 被 Gate MS 硬阻断后的放行裁定 + 过期对齐证据修复）
- **Question**: 按 DR-021 执行 `git push origin master` 被 **Gate MS** 拦下（`githooks/sprint-gate.sh:222`「Branch mismatch：sprint 分支 `sprint/2026-11-03-01` vs 当前 `master`」），**不是** DR-018 预期的 Gate MW 跳过——Gate MS 在 pre-push 链里排在 MW 之前，这次 push 根本没走到 MW。Gate MS 自带豁免（`:214-217`）：`isolation.merged == true` ⇒ PASS。事实判据成立（`git merge-base --is-ancestor sprint/2026-11-03-01 master` → rc=0），但**没有任何 CLI 命令写该字段**（npm 包 lib 只读取，`sprint-init` 只在建 sprint 时写 isolation，本仓集成测试在夹具里直接赋值），而 sprint-flow 明令禁止手工写 `sprint-state.json`。同批 Gate MS 还报 Phase 4 对齐证据 `spec_hash` 失配（#57，警告级）。怎么处置？
- **Options**: ①授权手工写 `isolation.merged=true` 后 push ②只修证据、暂不 push ③不 push、保留本地
- **Choice**: 用户选 **①「授权写 merged 后 push」**，并对证据问题选 **「立即重生成并复核」**
- **Rationale**: 该字段是 Gate MS 为"已合并 sprint"设计的豁免键，写入的是**已用 git 判据验证的事实**，不是伪造进度；但它确实是解锁 push 的钥匙，且与 Gate MW 的 `main_branch_push` 跳过叠加 ⇒ 属**第二处人工放行面**，超出 DR-018 已明示范围，故必须先取得显式授权再动手。
- **实测**:
  - **对齐证据重生成**：`python scripts/generate_alignment_report.py --spec .sprint-state/specification.yaml` → rc=0，`alignment_status=PASS`、`score=100.0`、9 REQ / 13 个 `tests/publish` 测试文件、`misaligned=[]`、`anti_pattern_detected=False`、`errors=[]`；`spec_hash=11dfcafae5e2…` **与现算一致**，`head_commit=977b52e`，`timestamp=2026-11-13T01:41:21Z`。
  - **门禁侧复核**：`python scripts/check_alignment_evidence.py` → `✅ 对齐证据新鲜且 alignment_status=PASS`，rc=0 ⇒ #57 警告清除（不是改判据、不是跳过）。
  - **状态写入**：仅在 `isolation` 下新增 `"merged": true` 一个字段，其余状态仍由 CLI 管；写后 `json.load` 校验通过且 `isinstance(merged, bool)` 为真（Gate MS 对非布尔值 fail-closed）。
- **纠正前记录（必须披露）**: Phase 4/5 记录此前引用的对齐 PASS（`spec_hash=8d54cf95f381…`、`head_commit=df12e79`、`timestamp=2026-11-12T13:06:39Z`）**描述的不是当前这份规范**，作为本 sprint 证据不成立，已作废并由上述重生成报告取代。失配原因：规范在该报告生成后被改过，而报告未随之重生成。
- **两处人工放行（叠加，不因 push 成功而消失）**: ①Gate MS 豁免键 `isolation.merged=true` 手工写入（本次授权）②Gate MW 命中 `main_branch_push` 跳过（DR-018 选定、DR-021 授权）。**走查末轮非全票的事实依旧成立**，本次推送未经走查校验。
- **不做的事**: 不用 `--no-verify`、不手改任何门禁脚本、不伪造 `.code-walkthrough-result.json`、不放宽对齐判据。
- **另需披露**: Gate MP 因 `check-hook-mirror.sh` 不存在而 SKIP ⇒ 本次 push **未经镜像漂移核对**。
- **Timestamp**: 2026-11-13T09:42:06+08:00

## Decision DR-023
- **Phase**: 6/6 CLOSE（自动收尾范围 + 发版授权 + UAT 延后）
- **Question**: 用户先要求「尽可能把能自动完成的任务都完成掉，只有需要我手工处理的才停下来让我处理」
  （并说明准备把开发环境迁移到 **WSL + dsh**，想尽快收尾），随后明确指示「**把当前任务收尾后发一个新版本**」。
  但 Phase 6 的 USER ACCEPTANCE 必须人工且尚未执行，SHIP→CLOSE 门禁第 1 项（无 PR）形式不满足、
  第 4 项（无对应 release）为 WARNING。怎么收尾、怎么发版、Phase 6 标什么状态？
- **Options**: ①自动面全做完 + 发版，UAT 延后到迁移后，Phase 6 保持 `in_progress`
  ②等 UAT 做完再收尾发版 ③把 sprint 标 `completed` 以便拿到 CLI 返工指标
- **Choice**: **①**
- **Rationale**: ③等于谎称已验收，是 DR-013/DR-016/DR-017 明确拒绝过的造假形态，且
  `sprint-status --rework-check` 的指标不值得用假状态去换。②会把全部收尾卡在人工环节，
  与用户"尽快收尾以便迁移"的诉求冲突。①把**可自动的面全部做完**、把**人工面写成可执行指引**
  （`migration-handoff.md` §2：命令、前置条件、7 条判读要点），Phase 6 如实保持 `in_progress`，
  迁移后可直接接续。**UAT 可以在 WSL 里做**，它不绑定这台机器。
- **发版授权与范围**:
  - 用户「发一个新版本」是**明确指示**，满足 AGENTS.md / `docs/release-runbook.md`
    "未经用户明确指示不得执行发布动作"的前提。
  - 版本 `0.11.2` → **`0.12.0`**：publish 是**新功能**，按 semver 取 MINOR。
    CHANGELOG 的 `[Unreleased]` 段转为 `[0.12.0] - 2026-11-14`。
    版本单一事实源仍是 `pyproject.toml`（无 VERSION 文件、无 package.json、无 sync-version 链）。
  - 通道 = **GitHub release + tag**（本仓只有 `ci.yml`，**无 release workflow**，故手工
    `gh release create`）。仓库实测为 **PRIVATE**。
  - 🚫 **不动 `internal-open-source` 交付分支**：那是"内部开源脱敏交付包"另一条通道，
    runbook「构建」第 2 步仍需单独指示。本次发版与它无关，也未跑 `verify_delivery.py`
    ⇒ 交付账本可能因 publish 新增文件而需重基线，已登记为 A-8。
- **发版执行结果（实测，非计划）**: 收尾提交 **`6b00e20`**（166 files / +9270 / −187）→
  `git push origin master` = `e9b24c2..6b00e20`、`origin/master...master` = `0 0`；
  annotated tag **`v0.12.0`** = `a4f2c496a8b7d84ad18d02c099082a7751b7c632` → `6b00e20`，
  push 输出 `* [new tag]`，`git ls-remote` 与本地一致；
  `gh release create` → <https://github.com/boyingliu01/fault-review-analyzer/releases/tag/v0.12.0>，
  `gh release list` 实测标记 **Latest**（publishedAt `2026-11-14T14:22:51Z`）。
  两次 push 前都在**同一次调用内**核对 `git remote get-url --push origin` 并设"不等即 abort"守卫。
- **门禁如实读数（不冒充全绿）**: Gate 0 Version Consistency / Gate 1 ruff+mypy / Gate 7 IaC /
  **Gate 8 密钥（gitleaks + detect-secrets 双 PASS）** / Gate 11 均 PASS；
  🔴 **Gate 5 SKIP** —— `No code files changed (only docs/config/VERSION) — test run not needed.`
  ⇒ 门禁**没跑测试**（`coverage: N/A%`），版本 bump 被划出测试面，登记为 **A-12**；
  补偿是提交前手工 `test_version_consistency` 6 passed + 一次全量自跑（A-11）。
  Gate 12 **WARN**（`gate-12-file-hygiene.sh` 缺席）；pre-push Gate MW 判
  **`Documentation-only push (no source code files)` → `No code review required`**
  （`pyproject.toml` 算非源码）⇒ **A-2 不因发版而消失**。
- **SHIP→CLOSE 门禁处置（逐项，不含糊）**:
  - 第 2/3/5 项 ✓：`master`、收尾提交后已跟踪面干净、`origin/master...master` = `0 0`。
  - 第 4 项由 WARNING 转 ✓：本次创建 `v0.12.0`。
  - **第 1 项形式 ✗ / 实质 ✓**：从未建 PR（DR-018 用户选的就是本地合并），**结构性不可能满足**。
    该检查的目的是"工作已落 main，UAT 不会验错版本"，实质条件已用三条 git 判据证明：
    `merge-base --is-ancestor fe49a29 origin/master` rc=0、
    `merge-base --is-ancestor sprint/2026-11-03-01 origin/master` rc=0、`0 0`。
    故按 **DR-012 形态记录式放行**，**不补建一个空 PR 来凑门禁**。
    ⚠️ 这不消除 A-2：走查末轮非全票 + Gate MW 跳过 + Gate MS 豁免键手工写入，三件事依旧成立。
- **归档（MANDATORY）**: `.sprint-state/` → `.sprint-history/sprint-20261103-16/`，
  **151 份已跟踪记录**（顶层 13 + phase-outputs 138，含 112 份 `cw-*.json` 台账）+ `ARCHIVE-NOTES.md`。
  **刻意排除三类**：①`脱敏映射表/` 2 份——`.sprint-history/` **不在**
  `delivery_policy.EXCLUDE_DIRS` 内（该清单只排除 `.sprint-state`/`.sprint-state-archive`），
  把"真实值↔占位值"对照本体复制进去等于把脱敏密钥放到会被 token 改写且可能随包的路径上；
  先例 `sprint-20261014-79/` 同样不含它。②546 份未跟踪可再生评审输入（承 DR-018）。
  ③**`verify_batch.py`**——归档副本会被本机全局钩子的"逐个变更 `.py` 跑 mypy"面（#58）扫到并判红
  （`no-any-return`，`cmp` 证明与原件 byte 一致 ⇒ 原件既有缺陷，声明面 `mypy src/ scripts/` 看不见）。
  **不归档该脚本**（原件仍跟踪、历史可查），**不放宽 mypy exclude**、**不在发版提交里改无关 helper**；
  登记为 A-10。理由与陈旧残留登记写进 `ARCHIVE-NOTES.md`。
- **陈旧残留处置**: 实测 `phase-outputs/phase-6-summary.md` 与 `retro.md` 属 **sprint-20261014-79**、
  `emergent-issues.md` 属 **sprint-20260904-37**（同目录混着三个 sprint 的产物）。
  原件先保全进归档，再由本 sprint 新记录覆盖；新 `emergent-issues.md` 里留了指回原件的指针，
  避免更早 sprint 的延后项（E-2/E-3②/E-4）失去可发现性。
- **#369 返工指标**: `npx --no-install xp-gate sprint-status --rework-check` → rc=0，
  `No closed sprints within 7 days`（**它只统计已关闭的 sprint**）⇒ CLI 未写 `metrics.rework_rate`。
  改用 git 判据自算并标注来源：`merge_base_sha=df12e79c1366d7f79c1bb1c253c9644068b824ba`、
  `total_sprint_commits=4`、fix 提交 1（`afb808d`，修的是**门禁工具**不是功能）⇒ 25%，
  **功能面零返工提交**。**没有为了拿指标而提前关闭 sprint。**
- **sprint-audit**: rc=0，`PASS_WITH_WARNINGS`，**0 warning / 0 error**，Phase Coverage 5/6。
- **CLEANUP（按单工作树口径收窄）**: `git worktree list` 只有主仓 ⇒ **不执行任何目录删除**；
  本地分支 `sprint/2026-11-03-01`（tip `233cb62`）用 **`git branch -d` 安全变体**删除
  （未合并即拒绝），删除前 `merge-base --is-ancestor … origin/master` rc=0，SHA 已记入台账可恢复；
  该分支**从未推送** ⇒ 无远程分支可删，未执行 `git push --delete`；无遗留 OPEN PR；
  `.sprint-state/sprint.lock` **不存在** ⇒ 无需释放。状态刷新全部经 CLI `phase-transition`，
  **未手写 `sprint-state.json`**（唯一例外仍是 DR-022 授权的那一个布尔字段）。
- **发版前全量回归的 1 条红（A-11）**: `1 failed / 3356 passed / 18 skipped @ 92.72%`（401.78s）。
  唯一红是 `test_gate_alignment_cli` 的 `subprocess.TimeoutExpired`（`xp-gate check-alignment`，300s，gw10）。
  三个对照读数定性为**并行负载下的子进程预算超时**，非功能缺陷：同一条用例 `-n0` 隔离跑
  **13.59s → skipped**（命中该用例自己的"空 spec 也产出报告"分支）；CLI 直呼 ×2 **各 4s / rc=1 / 报告产出**。
  本次改动只有版本串 + CHANGELOG + markdown 记录，不触碰任何被测代码。
  **处置纪律**：不改断言、不删用例、不加 skip、**不把 `xp-gate` 从 PATH 藏起来**（那会让整份
  CLI 契约测试静默 skip = 假门禁，与 #45 同族）。门禁复跑读数回填进 A-11 后再定性是否开单。
- **不做的事**: 不伪造 UAT、不伪造 `.code-walkthrough-result.json`、不 `--no-verify`、
  不手改任何门禁脚本、不动交付分支、不在未授权下真实写回云端、不擅自装包/降级改环境
  （唯一例外：`pip install -e . --no-deps` 刷新**本仓** editable 元数据，是
  `test_version_consistency` 自己 docstring 指定的动作，不引入/升降任何第三方包）。
- **残余披露**: `emergent-issues.md` A-1~A-9（0 Critical / 3 Major / 6 Minor）。
  其中 **A-3 上游 `pre-push:1005` 的 `local: can only be used in a function`** 是新发现、
  **尚未开单**（开 issue 属对外可见动作，需用户授权；证据已留档可直接引用），
  它可能让 Gate ML 的 mock 密度恒为 0.0% 而看起来通过——与 #45 同族的"未知状态被当成通过"。
- **Timestamp**: 2026-11-14T22:00:32+08:00
