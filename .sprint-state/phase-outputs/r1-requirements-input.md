# 需求陈述（canon 定稿，含 R3~R7 增量）：故障复盘结论回写研发云（仅当结论为空）

> 唯一规范文本；R3~R7 优先于早期段落。

## 背景与目标

`fault-review-analyzer` 产出单张故障单的根因结论与改进建议，仅落本地。本阶段把程序结论回写研发云作
初始结论，仅当研发云侧结论为空；人工仍是责任主体，不得覆盖人工内容，且须一眼看出是参考材料（Q5 首行）。

## 已裁决事项（勿重新讨论）

已裁决：Q1 双源空判据；Q2 写 `dev`；Q3 `--user-id` 必填（整数+int32）；Q4 8000 截断；
Q5 固定首行；Q6 独立 `publish`（默认 dry-run）；Q7 写失败不影响产物；Q8 已确认拒写。

## 范围边界

验收断言面 = CLI 可观察行为（stdout/审计/退出码/文件）与读写数据契约，含 Unicode 语义
（码点数、`U+3000`、`Cc`/`Cf`、截断与脱敏）与定量指标（如 AC-10 1MB 用例）。
测试替身层级、时钟注入、审计归档布局属 BUILD/VERIFY 计划；P0/P1、M1~M3、运维 SLA 与部署签字为流程门禁（人工核验，均不作 CLI 断言）。
服务端未声明字段只受「契约冻结」约束；其余按 AC-23 显式接受。

## 验收标准（可判假）

- **AC-1 空判据双源**：**国内**取 `dev/test/mgr` 三份 `taskAnalysis.conclusion`，**国际**取
  `api{Dev|Test|Mgr}TaskAnalysis.conclusion`；空判定一律 `str.strip()`（含全角空格 `U+3000`），
  `null`/缺失按空；国内 `data` 缺失/非对象、`conclusion`/`isConfirm` 非字符串 ⇒ `read_shape_invalid`，国际非字符串 ⇒ `inter_unavailable`；
- **AC-2 只在空时写**：**读侧放行条件 = 读成功 ∧ 未确认 ∧ 双源全空**（另需 R4 各步与 AC-7/11/14/20）；非空 ⇒ **零写**（mock 断言）、退出 `3`（格式见 R6）；读失败见 AC-3/AC-19。
- **AC-3 读失败不等于空（国内）**：任一失败 ⇒ `1`、**零写**（分级见 R6）；国际见 AC-19。
- **AC-4 内容来源可追溯**：`conclusion` 由本地产物（`root_causes`/`improvements`/`conclusion_review`）确定性生成，产物缺失 ⇒ `1`/`artifact_missing`、内容为空 ⇒ `1`/`empty_conclusion`（R5 规则 5）；
  审计记两 sha，`artifact_path` 区分来源（缓存源 `cache:analysis/` 前缀）。publish 只读产物（不改写；缓存过期删除显式接受）。
- **AC-5 默认只预览**：无 `--apply` 时执行 R4 第 1~6 步（1.5 仅读提示、不阻断）；命中按该步退出；
  全通过才打印正文与目标、退出 `0`、零写；前置失败不打印正文。dry-run 不因写开关拒写、
  不取锁、不二次读、不写（仅读开关提示）；第 6 步权限仍须通过（失败 `1`，不降级）。
  显式 `--dry-run` 与默认等价；与 `--apply` 同给 ⇒ `2`。
- **AC-6 最小写入面**：写体只含 `taskId`/`analysisRole`/`conclusion`；`userId` 仅 query；
  不写原因分类、责任人、改进措施单等。
- **AC-7 写入权限前置**：`task-analysis-priv` 按**固定顺序**（HTTP → 业务码 → 形状）判定：
  ① `data` 缺失/`null`/非对象 ⇒ `read_shape_invalid`；② `basicEdit`/`admin` 任一存在且非 `null`
  且非 JSON 布尔 ⇒ `read_shape_invalid`（即使另一为 `true`；字符串 `"true"` 不接受）；③ 任一为
  `true` ⇒ 允许；④ 其余 ⇒ `permission_denied`。①②④ `1` 不写，③ 继续；HTTP 失败按 R6、`1`。
  其余字段类型签核见 AC-13（CLI 不校验）。
- **AC-8 写不重试**：写失败不自动重试；读沿用现有重试。
- **AC-9 幂等与并发**：写前在单号级锁（`output/publish-locks/<规范单号>.lock`，`O_CREAT|O_EXCL`）内按 R4 第 8 步
  条件式重跑第 4~5 步（三次读、命中不读国际、含 `isConfirm`），仍为空才写；锁已存在 ⇒ `3`/`lock_held`
  （陈旧/非法见 AC-16）。预读只用于前置判定，不得复用为写决策或跳过锁内二次读。
- **AC-10 审计**：每次**进入命令体后的执行**（含 dry-run/skip/fail/**命令体内判定的用法错误**）
  必须尝试且至多一行（落盘成功即恰好一行；提前返回均经出口唯一落盘点；写入失败 ⇒ 0 行、不重试、不改退出码）追加到 `output/publish-audit/YYYY-MM.jsonl`，字段白名单恰好为：
  `ts / task_id / role / step / action / reason / user_id / artifact_path / artifact_sha256 /
  conclusion_sha256 / conclusion_chars / original_chars / truncated / http_status /
  business_code / message`。
  - `action ∈ {dry_run, write, skip, fail}`；`reason` 取值域与 R6 映射表 reason 列逐字一致
    （含 `none`），不得自造新值。
  - 用法错误（退出 `2`）同样审计（仅命令体内判定者）：`action="fail"`、`reason="usage_error"`。
    typer 层错误（缺位置参数、flag 不带值）⇒ `2`、不审计；其余（互斥、缺 `--user-id`、空白单号）命令体判定 ⇒ 审计；
    `--user-id` 为 `Optional[str]`、默认 `None`。固定：`step="1"`、`role="dev"`、`artifact_path`/两 sha/
    `http_status`/`business_code=null`、两 chars `0`、`truncated=false`、`message=<R6 固定短语，不含模板>`。
    `task_id`/`user_id` 各自独立按原文 `strip()` 匹配 `^[0-9]+$` ⇒ 记 JSON 整数（`0`/`00`→`0`，
    ≤0/超范围照记、不设上限；消费方按任意精度整数解析），否则 `null`（golden：`-1`/`abc`→`null`、
    `2147483648` 照记）。此清洗只服务审计字段，不改变 AC-18/AC-11 判定。
  - 审计落盘失败：stderr 强警告「审计落盘失败，请人工记录 task_id/ts」。
  - 未预期异常兜底（尚无终态时）：命令体内未捕获异常 ⇒ `action="fail"`、`reason="http_error"`、
    `step` 取显式状态变量当前值（未进入任何步默认 `1`；审计/脱敏异常取已进入的最后一步）、
    `message` = 异常类名（`type(exc).__name__`，不含异常文本；golden 只断言⑤后缀前部分匹配
    `^[A-Za-z_][A-Za-z0-9_]*$`，不钉具体类名），退出 `1`，仍尝试落审计行（落盘失败规则同上）；
    已有响应则保留该响应、否则双 `null`；reason 枚举不扩展：兜底异常与读超时/连接失败同记
    `http_error`、字段同形，
    消费方按 `message`（异常类名 vs 固定文案）与 `step` 人工区分（显式接受）。
  - 终态优先级：`write`/`skip`/命令体 `usage_error` 一旦固定，其后（审计组装/脱敏/序列化/stdout）异常
    不得改写 action/reason/退出码，只按落盘失败规则处理；兜底仅适用于尚无终态者。写成功后落盘仍可能 0 行，
    退出码不变 `0`（失败响应仍按 R6 记 `fail`）。
  - `http_status`/`business_code` = 终止判定所依据的响应；写超时/中断记 AC-17 复读响应；
    无响应（步骤 1/1.5、缺令牌、产物缺失/损坏、`empty_conclusion`、锁类、连接未建立、读超时/中断）⇒ 双 `null`；
    其余有响应则记该响应（步骤 2 的 401/5xx 照记）；dry-run 记权限、apply 成功记写、跳过记首个命中角色
    的读响应（`inter_unavailable` 记国际读）。`business_code` 见 R6。
  - 字段取值（其余见 R7）：`role` 恒 `dev`；结论未生成（`1`/`1.5`/`2`）⇒ `conclusion_sha256=null`、两 chars `0`、
    `truncated=false`、产物两项 `null`；`step=3`/`3c` ⇒ 同上但 `artifact_path` 按 R7、`artifact_sha256=null`；
    `3b` 及第 4~8 步（含锁类）⇒ 记产物哈希与该结论哈希/长度/标记（`3b` 结论两项同未生成）；
    `conclusion_sha256` 恒为本地产物生成的结论（不取读回内容）。
    读失败：多角色取第一个失败角色、单角色取末次响应（见 R4 第 4 步）；两字段随该响应。读类失败的 `message` 以 `source=<端点>；` 开头
    （端点 ∈ `adAnalysis`/`inter-analysis`/`task-analysis-priv`，不带角色后缀；权限读的
    `read_shape_invalid`/`permission_denied` 亦带 `source=task-analysis-priv；`；skip 见 R6）；
    401 例外：message 逐字用 AC-11 令牌文案、不加前缀（国际 401 见 AC-19）；AC-17「读失败」行
    同样逐字固定、不加前缀；令牌探测、写、产物、锁类失败不带。
  - 脱敏规则（编号即执行序，②③ 同阶段）：
    ① 正文剥离（仅 `action="fail"` 且结论已生成非空）：作用域 = `source=<端点>；` 前缀之后的正文（无前缀即整条；
       前缀不参与匹配/替换）；作用域含结论全文或任一 `min(20,len)` 码点滑窗（`len<20` 即全文；固定首行 ≥20）
       ⇒ 整体替换为 `<server-msg-withheld>`；空结论 ⇒ 跳过；只在 `msg[:200+len(结论)]` 内判定（结论取实际发送正文）：
       全文 `find` 一次 + 滑窗起点 0..200 共 201 个（各 ≤20 码点，覆盖 ④ 输出面）；
       1MB 用例 = 服务端 `message` 前 1MB UTF-8，须 ≤1s、无 OOM；
    ② task_id 保护（只作用于 `message`）：仅当前 `task_id` 的原文串/去零规范值、前后均非 ASCII 字母数字 ⇒ `<task_id>`；②③ 同阶段：
       先标记 ③ 长串区间，② 仅在区间外生效（长 hex/base64 整体归 ③）；
    ③ 脱敏：`(?i)bearer\s+\S+` 与长度 ≥ 20 的 `[A-Za-z0-9+/=_.\-]` 连续串 ⇒ `<redacted>`；
       长标识（UUID/request-id/长 hex/base64）同被替换属显式接受；`DEVCLOUD_[A-Z_]+`/`GITHUB_ACTIONS`/`CI`
       变量名整词豁免（值照换，见 golden）；
    ④ 截断至 200 码点（②③ 在 `msg[:8192]` 上执行、先于 ④）；
    ⑤ 后缀（仅 `action="fail"` 且 reason≠`usage_error`）：`message` 非 `null` 且单号已知 ⇒
       追加 ` task_id=<id>`（去零规范值；`skip`/`dry_run`/`write` 不带）；在 ①~④ 之后拼接
       （上限 = 200 + 后缀）；① 命中照常追加；后缀只进审计。
    ②③ golden：规范单号 `1234567890123456789`（19 位）⇒ `<task_id>`；前导零补至 ≥20 位归 ③；
    `Bearer sk-proj-…` 整段、UUID、≥20 位 hex ⇒ `<redacted>`；`DEVCLOUD_ACCESS_TOKEN=<值>` 以 `=`
    分段，变量名整词豁免、值仍按 ③ 替换。
    尽力而为：① 只拦可命中形态；改写/分段可能漏，漏检不在断言面。
  - 字段类型：`task_id`/`user_id`/`http_status` 为 `int|null`；两 chars 为 `int`；`truncated` 为 `bool`；
    其余（含 `step`/`business_code`）为 `string|null`。16 键齐全，缺值 `null`（两 chars 无结论记 `0`）。
- **AC-11 凭据 fail-closed**：缺 `DEVCLOUD_ACCESS_TOKEN` ⇒ `1` 并附可执行提示；`--user-id`
  缺失/非纯十进制数字（`strip()` 后 `^[0-9]+$`，`+5`/全角/空串均拒）/≤0/超 int32（2147483647）
  属用法错误 ⇒ `2`（命令体判定并审计；字段照 AC-10）；
  上述 401（探测/国内读/权限/写 `write_auth_failed`）的 `message` 固定为本仓文案
  `令牌无效或已过期，请重新申请令牌后重跑`（不取服务端 `msg`；国际 401 归 `inter_unavailable`，见 AC-19；
  AC-17 复读 401 见该表）。
- **AC-12 退出码**：`0` 成功（含 dry-run 预览）/ `1` 失败 / `2` 用法错误（typer 层或命令体）/ `3` 跳过。

## R3 补充（针对第 2 轮残留缺口）

- **AC-13 已确认拒写（fail-closed）**：`isConfirm` **逐份检查 dev/test/mgr**；`null`/缺失 ⇒ 未确认；
  字符串 `strip()` 后小写属否定集合 `{"n","false","0","no",""}` ⇒ 未确认，其余非空字符串一律视为
  已确认（确认路径 ⇒ `3`/`confirmed`，即使结论为空也拒写）；非字符串 ⇒ `1`/`read_shape_invalid`（不写）。
  国际侧不参与。`isConfirm` 运行时必判类型：非字符串且非 `null`/缺失（含 JSON 布尔）⇒ `read_shape_invalid` 永久拒写。
  其余 DTO 字段类型签核属 `--apply` 准入（流程门禁，CLI 不校验，不新增 reason）。
- **AC-14 令牌探测**：命令体**早期调一次** `verify_token()`（`work-item/1/detail`，不再探测）；
  失败 ⇒ `1`、不发写，分级见 R7。
- **AC-15 截断口径**：8000 为 **Unicode 码点数**（`len(text)`，非 UTF-16 码元），**含**首行声明；
  `len(text) > 8000` ⇒ 前 7994 码点 + `…（已截断）`（6 码点）= 8000；
  未截断时 `original_chars == conclusion_chars`；`original_chars` = 截断前码点数；
  `truncated` 当且仅当截断。`conclusion_sha256` =
  实际发送正文（dry-run 为将发送内容）的 UTF-8 SHA-256（小写 hex）；`artifact_sha256` 同算法、输入
  为产物。服务端拒绝超长 ⇒ 不吞错，按 R6
  `write_rejected`（`code` 进 `business_code`，`msg` 走 AC-10）。
- **AC-16 锁**：内容 `{pid,host,ts,lock_id}`（`lock_id`=`uuid4().hex`，释放前比对，不匹配不删）；`age = now - ts`；
  `age < 1800s`（未来按未陈旧）或 `age >= 1800s`（恰好 30 分钟算陈旧）均 `3`/`lock_held`；陈旧仅在 stdout 追加 ` stale=true 确认后手动删除`（不自动删、不写；审计只记 ` stale=true`）。
  取锁分类固定：`EEXIST`（含锁文件不可读/半写/内容非法）⇒ `3`/`lock_held`、`acquired=false`（内部布尔），
  停发锁内请求（二次读/国际读/写）、不删、`holder=<unreadable>`（原文 stdout ≤200、不追加 `stale`）；
  建锁阶段 `OSError`（`EEXIST` 外：目录不可建/写、路径解析失败、符号链接循环）⇒ `1`/`lock_error`。
  内容非法 = 非法 JSON/空/未写完/缺键/`ts` 非 ISO-8601/`pid` 非正整数/`host` 非非空字符串/`lock_id` 非 32 位小写 hex。
  取锁成功才锁内二次读（R4 4~5），`finally` 释放。`O_CREAT|O_EXCL` 后立即 `os.write` 并循环写完 + 校验字节数；
  短写/写失败/关失败 ⇒ `acquired=true`、`finally` 删自己的文件、`1`/`lock_error`、不发写；
  读方容忍半写窗口（AC-23）。自删失败：已有终态 ⇒ 仅警告、不改终态、不重发；无终态 ⇒ `lock_error`（`1`）+ stderr。锁 `ts` 与审计同格式（`Z`/毫秒等变体一律非法锁）、同时钟、不做偏移容忍（AC-23）；绝不删他人锁。
- **AC-17 写超时不确定态**：写请求超时/连接中断**不重试**；立即再读一次**国内 dev**（不走重试、
  `timeout=30s`；持锁期间完成，`finally` 在复读后释放锁）。终态固定为：

  | 复读结果 | reason | 退出码 | `http_status` / `business_code` | `message` 值（套 R6 失败模板） |
  |---|---|---|---|---|
  | 已有结论 | `write_timeout` | `1` | 复读响应 | `可能已写入，请人工核对` |
  | 仍为空 | `write_timeout` | `1` | 复读响应 | `写入结果未知（服务端可能已落库、页面可能延迟），已阻断再次 --apply，请人工核对页面后删除未确认标记` |
  | 读失败 | `read_failed` | `1` | 复读失败响应（无响应则双 `null`） | `写入结果未知，且复核读失败，已阻断再次 --apply，请人工核对页面后删除未确认标记` |

  复读仅对该次 dev 响应按 AC-13 判：已有结论 = 已确认或 `conclusion` 去空白非空；`data` 缺失/`null`/
  非对象、`isConfirm` 非字符串、业务码非成功或缺 `code` ⇒ 归「读失败」（两字段记该响应）。
  **不确定态标记**：「仍为空」「读失败」两行终态在**释放锁前**创建
  `output/publish-locks/<规范单号>.uncertain`（内容同 AC-16 的 `{pid,host,ts,lock_id}`，
  `O_CREAT|O_EXCL`，已存在不覆盖），成功后才释放锁。创建失败 ⇒ **不删自己的锁**（后续 `--apply`
  落 `lock_held` 兜底）、stderr 强警告「未确认标记写入失败，请人工核对后勿直接重跑」、退出码与审计字段不变；
  标记存在时任何 `--apply` 在 1.5④ 直接 `3`/`write_uncertain`（只判存在：
  `lstat` 成功即阻断，内容不解析、不可读也算存在，fail-closed）；dry-run 照常执行，仅 stderr 提示路径；`ts` 仅在标记内容可解析（合法 JSON 且 `ts` 为字符串）时附带。

  标记**无自动过期**，人工页面核对后手工删除；删除后重跑 `--apply` 恢复。标记决策（唯一判据，先建后放锁、失败留锁）：
  | 终态 | 建标记 |
  |---|---|
  | AC-17「仍为空」「读失败」 | 建 |
  | 写 3xx / 非 200 的 2xx / HTTP 200 无成功码 | 建（写响应判定后立即） |
  | 「已有结论」/ `write_rejected` / `write_auth_failed` / 写 403/404/5xx / 成功 | 不建 |

  stdout 三条文案即待核对提示；双人核对签字仍为 SHIP 材料。
- **AC-18 单号映射**：同一 urId 作国内 `taskId`（int64）与国际 `taskNo`（字符串），不二次换算。
  清洗：`strip()` → 匹配 `^[0-9]+$`（`+`/负号/空格等均非法）→ `int`，范围
  `1..9223372036854775807`；前导零允许并消掉。不合法/≤0/溢出 ⇒ 用法错误、退出 `2`、不发请求。
  `taskNo`、国际路径与产物文件名一律用 `str(int(arg))`，路径 `output/review/review_<taskNo>.json`；锁文件名、产物路径、审计 `task_id`
  统一用去零后规范值。CLI 单号声明为 `str`（同 `--user-id`），空白/`abc` 由命令体判定并审计（AC-10）。
- **AC-19 两侧读失败分级**：**国内**失败 ⇒ `1`；**国际**失败（含形状异常、业务码
  非成功或缺 `code`、401）⇒ `3`/`inter_unavailable`，绝不在不可确认时写入；stdout/审计 message 均为
  `国际不可用 source=inter-analysis`（审计取「跳过：」后全文），不套 AC-11 令牌文案；`read_shape_invalid` 只用于国内。
  国际 `api*TaskAnalysis` 缺失/`null` 按空（R6「非 null 且非对象」互补）。
- **AC-20 产物来源**：默认读 AC-18 产物路径；**仅文件不存在**才回退
  `CacheManager.load_analysis(int(task_id))`（`null` 按无产物；不建表/不迁移）。两处皆无
  ⇒ `1`、`artifact_missing`（先跑 `fault-review <单号>`）。
  文件 JSON 非法/顶层非对象/结构不符/不可读、缓存缺列或读异常 ⇒ `1`/`artifact_invalid`、
  `artifact_sha256=null`；文件损坏不回退缓存。`artifact_sha256` 文件源取原始字节（含 BOM/尾换行）；
  缓存源输入 = `load_analysis(int(task_id))` 返回值原样（非 dict ⇒ `artifact_invalid`；仅 JSON 可序列化类型），
  取其 canonical JSON 字节（`ensure_ascii=False, sort_keys=True, separators=(",", ":")`、无行尾 `\n`；
  BOM/空白/键序无关；两源不可跨源比较，来源靠 `artifact_path` 前缀区分）。
  缺失键不算损坏（按空处理）；"结构不符"仅指顶层非对象或两条列表键存在但非列表；
  `conclusion_review` 异常按 R5 规则 3（视为无复核内容）；缓存读异常（DB 锁/IO/连接）⇒ `artifact_invalid`。
- **AC-21 输出面**：正文只进 stdout（**不进 loguru**）；审计行只记哈希/长度，日志不得含可命中正文（同 AC-10 ①）。dry-run stdout 不脱敏（接受人 = 复盘管理员）。
- **AC-22 回退**：无删除端点 ⇒ 管理员页面手工删除。定位依据须页面可核对：审计 `task_id`/`ts`/`conclusion_chars` + 正文（写成功 stdout 无正文，取同产物 dry-run 预览或本地重建的首行后前 60 码点）；
  `conclusion_sha256` 仅本地对账、不作前提。删除后先 dry-run 确认双源为空再决定是否重跑。
- **AC-23 残余风险（显式接受）**：`--user-id` 与令牌身份不可校验；跨机并发不可消除；半写/非法/未来
  `ts` 的锁阻塞至人工删除；网络盘锁语义失效（无服务端幂等键，显式接受）；POSIX 网络挂载与无法识别的
  绑定挂载按本地处理（部署签字，显式接受）；复读仍空按「结果未知」并由标记阻断重跑；`role` 恒 `dev`、`source` 无角色后缀（多角色失败靠 `step` 定位）。设计文档/SOP 同步。

## 纪律约束（用户 2026-11-03 明确要求，高于普通 AC）

- 测试期不得直接改生产数据：单测/集成必须 mock HTTP，禁止向
  `/adAnalysis/created/task-analysis` 发真实请求；断言请求与报文。适用 = 自动化测试/CI。
- 真实写入只允许一种形态：用户指定测试单并显式授权后，人工手跑 `--apply`；否则只允许
  dry-run。授权记录（单号、时间、操作人、授权人、审计 `ts`）登记联调单/issue，不新增审计字段；
  双人核对与部署签字同归档。
- 自动流程强制阻断：CI 不设 `DEVCLOUD_WRITEBACK_ALLOW`；`CI`/`GITHUB_ACTIONS` 为真 ⇒
  `write_disabled`（`1`、step `1.5`、零请求）；脚本先报备并取得许可。
- 不猜环境：无可靠租户/环境判据，边界由指定单号 + 授权记录承担。

## R4 定稿：执行管线与响应形状

管线固定顺序（mock 按序断言）：

1. 参数校验：按固定顺序 ① `--apply`/`--dry-run` 互斥 → ② 单号（AC-18）→ ③
   `--user-id`（缺失 → 非整数/≤0 → 超 int32，范围 `1..2147483647`），`message` 取第一条命中；
   任一不满足 ⇒ `2`、`usage_error`。
1.5. 写开关（仅 `--apply`，按序判定，命中即零请求）：
   ① `CI` 或 `GITHUB_ACTIONS` 为真（`strip()` 后小写，非空且非 `0`/`false`）⇒ `1`/`write_disabled`；
   ② `DEVCLOUD_WRITEBACK_ALLOW != "1"` ⇒ `1`/`write_disabled`；
   ③ 锁目录为网络路径 ⇒ `1`/`write_disabled`。判定面 = 字面路径与 `os.path.realpath` 结果
   （先解符号链接；目录不存在时用字面路径）任一命中 `\\` 或 `//` 前缀；Windows 另查
   `REPO_ROOT` 卷类型，`DRIVE_REMOTE` 判网络，查询异常按网络（fail-closed）；分支按「前缀 → 卷类型」
   顺序命中即停；POSIX 网络挂载不可检出 ⇒ 不声称 CLI 自检，由 AC-23 部署阻断。`realpath` 自身抛错 ⇒ 留第 8 步 `lock_error`；
   卷类型查询抛错 ⇒ `write_disabled`（R6「无法确认卷类型」）。
   ④ 存在不确定态标记 `output/publish-locks/<规范单号>.uncertain`（AC-17）⇒ `3`/`write_uncertain`。
   dry-run 不因这四项阻断：只读 ①② 与 `lstat` ④ 用于提示（不改结果）；不求值 ③（不调 `realpath`/卷查询）、
   不建锁目录、不取锁（见 AC-5/AC-17）。
2. 令牌探测 `verify_token()`：失败 ⇒ `1`（分级见 R7）。
3. 读取本地产物（AC-20）：缺失 ⇒ `1`/`artifact_missing`；损坏 ⇒ `1`/`artifact_invalid`（`step=3c`）；
   无可写内容 ⇒ `1`/`empty_conclusion`（`step=3b`）。
4. 国内读三次（`analysisRole = dev / test / mgr`，各一次 `POST /adAnalysis/task-analysis`），
   三次都读完再判定（不提前退出），判定优先级固定为：
   a. 任一读失败 ⇒ `1`；形状异常（`data` 非对象、`conclusion`/`isConfirm` 非字符串且非
   `null`/缺失）⇒ `read_shape_invalid`，其余按 R6；a > b > c；多角色同时失败取 dev→test→mgr
   第一个失败角色（`reason`/`http_status`/`business_code` 取它；`source` 按 AC-10 不带角色后缀）；
   单角色任一次成功即算读成功，全部尝试失败才取最后一次响应；
   b. 任一 `isConfirm` 已确认 ⇒ `3`，`reason=confirmed`（口径见 AC-13，fail-closed；多个命中只报第一个，
   顺序 dev→test→mgr；a 优先属显式接受：不可确认时不写，失败角色靠 `source` 定位）；
   c. 任一 `conclusion` 去空白后非空 ⇒ `3`，`reason=existing_conclusion`。
5. 国际读一次：`APIClient.get_fault_analysis(taskNo)`（复用其超时/重试；不得自建 URL/改签名）：
   失败 ⇒ `3`/`inter_unavailable`；任一 `conclusion` 去空白非空 ⇒ `3`/`existing_conclusion`。
6. 权限检查（AC-7）：不满足 ⇒ `1`（reason 见 R6）。
7. dry-run（默认）：打印正文与目标（含 `task_id/role/user_id`），退出 `0`；不取锁、不二次读、不写。
8. apply：取锁（AC-16）→ 锁内重跑第 4 步三次（同序判定），命中 a/b/c ⇒ 不读国际；全空才读
   第 5 步 → **写前权限复查**（同第 6 步 AC-7 判定，失败按 R6 第 6 行映射、`step="8"`）→
   一次写请求（不重试）→ 审计。写响应分级见 R6 第 8 行；超时/连接中断 ⇒ AC-17 复读
   （`write_timeout`）；成功 ⇒ `0`/`none`，不做写后复读（只看写响应信封）。

AC-24 生产写入双钥匙：同 R4 第 1.5 步（`--apply` ∧ `DEVCLOUD_WRITEBACK_ALLOW == "1"`，精确比较：
区分大小写、不 `strip`）。

补充口径：

- 权限检查尽力而为：第 6 步查一次，锁内二次读后、写前再复查一次
  （失败 `step="8"`）；权限 `true` 但写 403 ⇒ 运维暂停 `apply`，CLI 仍按 R6 第 8 行记
  `permission_denied`（不建标记）；残余风险显式接受（AC-23）。锁内二次读沿用默认重试：最坏持锁 6~7 分钟，远小于 30 分钟。

## R5 定稿：正文模板（确定性，可逐字断言）

`conclusion` 由本地产物按固定模板渲染，不含时间戳、不含模型自评置信度，顺序稳定：

```
【本结论由 AI 生成，仅供复盘参考，最终以人工复盘结论为准】
根因：
- {cause_type}：{description}
  （证据：{evidence}）
改进建议：
- {type}：{action}
复核：{verdict}
```

证据行两空格缩进，其余无缩进；`复核：`行仅在规则 3 成立时出现且为末行。

渲染规则（逐条可单测）：

1. `root_causes` 跳过非法/空条目后按序取前 5 条；`evidence` 缺失/`null`/空列表/空串
   ⇒ 不跳过条目，只不输出证据行。
   类型规则：条目非 dict ⇒ 跳过；dict 内标量 `str(value)`，除 `evidence` 外 dict/list 值跳过该条；
   `evidence` 非列表时标量视为单元素、dict 为空；元素 dict/list 跳过；关键字段（`cause_type`/`description`/
   `type`/`action`）为 `None`/缺失/清洗后为空 ⇒ 跳过该条；输出前同走清洗。
   证据渲染顺序：逐元素 `str()` → 清洗（`Cc`/`Cf` 含 `\n\r\t` → 空格 → `strip()` → 连续空白
   （含 `U+3000`）合一）→ 丢空 → `；` 连接 → 直切 300 码点；无剩余 ⇒ 不输出证据行。
2. `improvements` 同样取前 5 条有效条目，格式 `- {type}：{action}`。
3. `conclusion_review.verdict` 先按规则 1 清洗（不含证据连接与 300 截断），非空才追加 `复核：{verdict}`；
   `verdict` 为 `null`/缺失/空串/纯空白/非字符串、或 `conclusion_review` 非对象 ⇒ 无复核内容。
4. 段标题后无条目则整段省略（连同标题）；按 `\n` 连接，无尾随空行。
5. 两条列表都空且 `conclusion_review` 无内容 ⇒ 拒写（`1`/`empty_conclusion`，提示"本次分析没有可写入的结论"）。

## R6 定稿：退出码/审计映射、输出措辞与读写契约

### 步骤 → (退出码, action, reason) 映射（逐字断言）

| # | 条件 | 退出码 | action | reason |
|---|---|---|---|---|
| 1 | 单号非法 / `--user-id` 缺失、非整数、≤0 或超 int32 / `--apply` 与 `--dry-run` 同用 | 2 | fail | usage_error |
| 1.5 | apply 且（`CI`/`GITHUB_ACTIONS` 为真 或 `DEVCLOUD_WRITEBACK_ALLOW != "1"` 或 锁目录命中可检出的 UNC/Windows 网络卷 或 卷类型不可判） | 1 | fail | write_disabled |
| 1.5 | apply 且存在不确定态标记（AC-17） | 3 | skip | write_uncertain |
| 2 | 缺 `DEVCLOUD_ACCESS_TOKEN`（构造客户端前失败，`http_status=null`）/ `verify_token()` 401 / 连接 / 超时 | 1 | fail | token_invalid |
| 2 | `verify_token()` 5xx | 1 | fail | http_error |
| 3 | 产物缺失（文件与缓存都没有） | 1 | fail | artifact_missing |
| 3b | 产物存在但无可写内容（R5 规则 5） | 1 | fail | empty_conclusion |
| 3c | 产物/缓存不可读、JSON 非法或结构不符 | 1 | fail | artifact_invalid |
| 4 | 国内读 401 / 403 / 404 | 1 | fail | token_invalid / permission_denied / task_not_found |
| 4 | 国内读业务码非成功（含缺 `code`/null/类型异常）/ 超时或连接失败 | 1 | fail | http_error |
| 4 | 国内读 `data` 缺失/非对象、`taskAnalysis` 非 null 且非对象、`conclusion`/`isConfirm` 非字符串且非 null/缺失 | 1 | fail | read_shape_invalid |
| 4 | 任一 `isConfirm` 为确认 | 3 | skip | confirmed |
| 4 | 任一 `conclusion` 非空 | 3 | skip | existing_conclusion |
| 5 | 国际读失败 / `data` 非对象 / `api*TaskAnalysis` 非 null 且非对象 / `conclusion` 非字符串且非 null/缺失 / 业务码非成功或无法判定 | 3 | skip | inter_unavailable |
| 5 | 国际任一 `conclusion` 非空 | 3 | skip | existing_conclusion |
| 6 | 权限不足（AC-7：无 `basicEdit/admin=true`） | 1 | fail | permission_denied |
| 6 | 权限接口 401/403/404/5xx/超时或连接中断 | 1 | fail | token_invalid / permission_denied / task_not_found / http_error / http_error |
| 6 | 权限 HTTP 200 但业务码非成功（含缺 `code`） | 1 | fail | http_error |
| 6 | 权限 `data` 为 null/非对象，或字段存在且非 null 且非布尔 | 1 | fail | read_shape_invalid |
| 7 | dry-run 全部前置通过 | 0 | dry_run | none |
| 8 | 锁存在（含陈旧）/ 锁内容非法 | 3 | skip | lock_held |
| 8 | 取锁 `OSError` | 1 | fail | lock_error |
| 8 | 锁内二次读 → 完全同第 4/5 行（审计 `step` 仍记 `8`） | 1 或 3 | fail 或 skip | 同第 4/5 行 |
| 8 | 写前权限复查失败（同第 6 行判定，审计 `step` 记 `8`） | 1 | fail | 同第 6 行 |
| 8 | 写 401 | 1 | fail | write_auth_failed |
| 8 | 写 403 / 404 / 5xx | 1 | fail | permission_denied / task_not_found / http_error |
| 8 | 写其余 4xx / HTTP 200 且业务码明确非成功 | 1 | fail | write_rejected |
| 8 | 非 200 的 2xx（201/204 等，不看 body）/ HTTP 200 但无明确成功码（缺/null/类型异常/空体/非 JSON） | 1 | fail | http_error |
| 8 | 写超时/连接中断（按 AC-17 复读，命中与否都退出 1） | 1 | fail | write_timeout |
| 8 | 写后复读（AC-17）本身读失败 | 1 | fail | read_failed |
| 8 | 写请求返回成功（不做写后复读） | 0 | write | none |
| 任一 | 命令体内未捕获异常（含审计/脱敏/序列化阶段；step 取已进入的最后管线步） | 1 | fail | http_error |

> 单响应内判定顺序：HTTP 状态 → 业务码 → `data`/字段形状，取首个即停。
> `lock_held` 的 `message`：holder 原文过 R5 清洗 + ③ + ④截 200，再拼 `holder=`
> （含 `原文=` 时两者合计 ≤200）；`stale=true` 在 200 之后追加、不计入上限；不带 `task_id=` 后缀；
> `holder` 不豁免 ③（host 命中长串同样替换）；
> `step` 为字符串，取管线编号原样（dry-run 记 `7`；`1`/`1.5`/`2`/`3`/`3b`/`3c`/`4`~`8`）。
> `reason` 全量 21 项（唯一枚举，逐字）：`none`、`existing_conclusion`、`confirmed`、
> `lock_held`、`inter_unavailable`、`token_invalid`、`permission_denied`、`artifact_missing`、
> `write_rejected`、`write_timeout`、`write_auth_failed`、`http_error`、`read_failed`、
> `write_disabled`、`write_uncertain`、`usage_error`、`empty_conclusion`、`task_not_found`、
> `read_shape_invalid`、`lock_error`、`artifact_invalid`。表内 `/` 表示同一行不同条件的对应取值，按条件取一。
> 业务码口径：成功码固定为 `0/200/0000/00000/9999`（`_ENVELOPE_SUCCESS_CODES`）。`code` 只接受字符串或整数（布尔按类型异常）；比较前 `str(code)` 原文精确匹配，
> 不做大小写/空白/数值归一（`"00"` ≠ `"0"`）；审计 `business_code` 一律 JSON 字符串（整数转十进制、
> 原文保留，类型异常 ⇒ `null`）。

### 固定输出措辞（可正则断言，全部打印到 stdout）

- dry-run 通过：首行 `预览：task_id=<id> role=dev user_id=<id> chars=<n> sha256=<hex>`（`chars`=`conclusion_chars`）；
  次行 `提示：DEVCLOUD_WRITEBACK_ALLOW=<已开启|未开启>`（精确等于 `1`；仅枚举态、不显原值、不改退出码，见 AC-5）；
  空行后打印正文。
- 写成功：`已写入：task_id=<id> role=dev chars=<n> sha256=<hex>`。
- 跳过（已有结论）：`跳过：已有结论 source=<source>`；`source` ∈
  `adAnalysis|inter-analysis` 的 `{dev|test|mgr}`；已确认优先，同类多个报首个（dev→test→mgr，国内先于国际）。
- 跳过（已确认）：`跳过：已确认 source=<source> isConfirm=<值>`；`<值>` = 去控制字符截 50
  （仅 stdout；审计截 200；见 AC-13）。
- 跳过（国际不可用）：`跳过：国际不可用 source=inter-analysis`（不带角色后缀）。
- 跳过（锁）：`跳过：锁已存在 lock=<path> holder=<pid>,<host>,<ts>`（三值过 R5 清洗后逗号拼接、无键名空格；清洗后仍含 `,` ⇒ 按非法锁 `holder=<unreadable>`）；
  陈旧追加 ` stale=true 确认后手动删除`；空/非法/缺键 `holder=<unreadable> 原文=<≤200 码点>`。
- 跳过（未确认标记）：`跳过：存在未确认写入标记 path=<path>`（`path` 为仓内相对路径，不脱敏；受 ④ 截 200）。
- 失败统一模板：`失败：step=<n> reason=<reason>[ code=<business_code>] message=<脱敏后文案>`；
  `business_code` 为 null 时省略 `code=`；读类失败的 `message` 以 `source=<端点>；` 开头（不带
  角色后缀；不新增 JSON 键）。逐字固定面：AC-17 三条 `message`；写 2xx 无成功码
  （`写入结果未知（未取得成功业务码），已阻断再次 --apply，请人工核对页面后删除未确认标记`）；用法错误六条
  （`缺少 --user-id` / `--user-id 必须为正整数` / `--user-id 超出 int32 范围` / `单号必须为正整数` /
  `单号超出 int64 范围` / `--apply 与 --dry-run 不能同时使用`；多错并存按 R4 第 1 步优先级取首条）。用法错误 stdout 同样套本模板
  （`step=1`、`reason=usage_error`），审计 `message` 只存上述短语。写禁用四条：
  `写入已被禁用（CI 环境）` / `写入已被禁用（未设置 DEVCLOUD_WRITEBACK_ALLOW=1）` /
  `写入已被禁用（锁目录位于网络路径）` / `写入已被禁用（无法确认锁目录卷类型）`；
  不确定态审计 message 一条（stdout 用上面的跳过行）：`存在未确认写入标记，请人工核对页面后删除标记再重跑`。
  以上固定短语为 ⑤ 后缀前原文；`fail` 且单号已知时按 AC-10 ⑤ 追加 ` task_id=`（`skip`/`write`/`dry_run` 不追加）。
- 其余失败套统一模板（`message` 取服务端 `msg` 或本仓文案），每类 1 条 golden。
- stdout 与审计同源：message 先过 AC-10 ①②③④（两处同截 200）；审计 `fail` 另拼 ⑤ 后缀
  （上限 200+后缀），`skip` 按 ④ 截 200（`skip` 取「跳过：」后全文；锁审计只存
  `holder=<…>`，陈旧追加 ` stale=true`，不含 `lock=`/`原文=`；`isConfirm` 审计独立按 200 截断、
  不复用 stdout 的 50）；锁原文只进 stdout（过 ②③④ 后 ≤200）。

### 读写接口契约（唯一事实来源）

- 前缀：`{devspace_api_prefix}`/`{api_path_prefix}`/`{code_api_prefix}` = `APIClient` 既有属性
  （默认 `/portal/ai-gateway/devspace`、`…/rpc/v3/work-item`、`…/rpc/v3`），publish 不覆盖。
- 国内读：`POST {devspace_api_prefix}/adAnalysis/task-analysis`，body
  `{"taskId": <int>, "analysisRole": "<dev|test|mgr>"}`（不传 `taskNo`）。成功判据：HTTP 200 且
  `code ∈ _ENVELOPE_SUCCESS_CODES`；`data` 须为对象，`data.taskAnalysis` 为对象或 `null`（无结论）。
  结论字段 `.conclusion`（`string|null`）；确认字段 `.isConfirm`（AC-13，非字符串 ⇒ `read_shape_invalid`）。
- 国内写：`POST {devspace_api_prefix}/adAnalysis/created/task-analysis?userId=<int>`，
  body 仅 `{"taskId": <int>, "analysisRole": "dev", "conclusion": "<text>"}`。成功判据只看
  HTTP 200 + 成功码，`data` 不参与判定（null/对象/其他均不构成失败）；
  HTTP 200 但缺 `code`/`null`/类型异常 ⇒ `http_error`（`business_code=null`，文案见「结果未知」）；
  非 200 的 2xx（201/204 等）一律 `http_error`、结果未知、不重试（不看 body；业务码判定只在 HTTP 200 进行）。
- 国际读：复用 `APIClient.get_fault_analysis(taskNo)`（`POST {code_api_prefix}/{taskNo}/inter-analysis`，
  body `{}`）；`data` 必须为对象，结论取 `data.api{Dev|Test|Mgr}TaskAnalysis.conclusion`。
- 权限：`GET {devspace_api_prefix}/task/{taskId}/task-analysis-priv`。
- 令牌探测：复用 `work-item/1/detail`（`POST {api_path_prefix}/1/detail`），30s + `APIClient`
  默认重试；判据与分级见 R7。
- 超时与重试：读沿用默认（30s、≤3 次、退避 1s/2s），仅连接错误/超时/5xx 重试；
  4xx/业务码非成功/形状异常不重试。写仅 1 次、同 timeout，超时按 AC-17不得重发；
  复读单次、不走重试。
- 调用次数（按区间断言，命中即停；断言层 = mock `APIClient` 方法，内部 HTTP 重试不计入）：
  探测 1（缺令牌 0）；
  国内读固定 3/次判定（命中 a/b/c 仍读完）；国际 0~1/次判定；权限 0~2（dry-run 全通过恒为 1；apply 写前复查再 1）；写 dry-run
  0、apply 至多 1。dry-run 全通过 `1+3+1+1+0`、前置失败更少；apply 成功 `1+6+2+2+1`；
  锁内命中 `1+6+1+1+0`；锁失败 `1+3+1+1+0`；
  AC-17 额外国内 dev 读 1 次。

## R7 定稿：输入清洗、空判据边界、HTTP 分级与审计落盘

### HTTP 状态分级（R6 未列项）

- 令牌探测：401/连接/超时 ⇒ `token_invalid`；5xx ⇒ `http_error`；其余（含 403/404）⇒ 可用
  （403/404 不证明令牌无效，权限由后续读暴露）。
- 写请求：按 R6；其余 4xx（含 400/409/422）⇒ `write_rejected`；3xx ⇒ `http_error`
  （结果未知、不重试；按 AC-17 建标记，文案同 2xx 无成功码）；超时/中断 ⇒ `write_timeout`（AC-17 复读）。
### 审计落盘（可逐字断言）

- 序列化：`json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))` + `"\n"`，
  UTF-8 追加。`ts` = `datetime.now(timezone(timedelta(hours=8)))`，格式 `YYYY-MM-DDTHH:MM:SS+08:00`
  （到秒、无毫秒、不接受 `Z`、不读宿主 `TZ`）；`YYYY-MM` 取 `ts` 年月。
- 并发：`os.open(path, O_APPEND|O_CREAT|O_WRONLY)` + `os.write` 写一行并校验返回字节数
  （短写 ⇒ 循环写完），`finally` 关 fd；`OSError`（含 ENOSPC）按 AC-10。跨进程交错与
  短写后失败残留的半行显式接受（消费方按 `\n` 切分、跳过末行非法 JSON）。
- `message`：`dry_run`/`write` ⇒ `null`；`skip`/`fail` 见 AC-10；`business_code` 为 `string|null`。
- `artifact_path`：文件源记实际路径（含 `3c`）；缓存回退记 `cache:analysis/<task_id>`；缺失记默认路径；
  尚未读取（用法错误、`write_disabled`、缺令牌、探测失败）⇒ `null`。
- 目录创建：两目录以 `src.config.manager.REPO_ROOT`（不随 cwd）为基准，`mkdir(parents=True, exist_ok=True)`；锁目录失败 ⇒
  `lock_error`（`1`）。审计目录创建/打开/写/关任一失败 ⇒ 同一 stderr 警告
  「审计落盘失败，请人工记录 task_id/ts」、不重试、不改退出码（已写入的半行按上条容忍）。
  落盘异常矩阵：组装/脱敏/序列化异常 ⇒ 0 行、不改终态与退出码；`os.open`/`os.write`/关 fd 异常
  ⇒ 0 行或半行（上条容忍）、不改退出码；已写完整一行 ⇒ 成功。dry-run 不建锁目录；写前不探测审计可写性。

### 其余口径

- stderr 仅审计落盘、锁自删失败、标记写入失败与 dry-run 标记提示（typer 错误除外；未预期异常只打印类型名、不含 message）。
- 逐字断言面 = stdout 的 R6 固定措辞 + AC-17 三条；审计 `fail` 行另含 ① 剥离与 ⑤ 后缀，按 AC-10 断言；其余用包含/正则。
- 缺令牌提示固定为：
  `失败：step=2 reason=token_invalid message=缺少 DEVCLOUD_ACCESS_TOKEN，请设置环境变量后重试`。
- 产物 schema 与 `analysis` 表不改。

## 已知事实与约束

- `TaskAnalysisAddReqDto` 必填/长度未在 swagger 声明：按最小集实现。契约冻结 = 三项同过：① 真实令牌
  dry-run 全通过并签核字段路径/类型；② 授权测试单 `--apply` 成功且页面可见；③ 报文回归（body 恰 3 键、
  query 仅 `userId`）。任一未过 ⇒ 只交付 dry-run、不进 SHIP；签核证据 = 联调记录 + 页面截图 + 抓包（缺证=未签核）。
  测试单/令牌/权限缺失 ⇒ 停在 VERIFY；3 工作日不过升级负责人；5 工作日仍未过 ⇒ dry-run-only（书面裁定）。
- 首次实写门禁：删除演练 + 双人复核 + 单次限额（1 个 `task_id`，禁批量）；齐备才人工 `--apply`；
  联调前只读，真实写仅 1 次。代码侧防护 = 锁 + 二次读 + 审计。
- 残留锁：自删失败 ⇒ 审计行 + stderr 即定位；下次 `lock_held` 属预期，按 SOP 删。
- 无服务端唯一约束 ⇒ 本地锁 + 写前二次读；锁/审计依赖本地时钟与文件系统（跳变不处理）。
- 测试分层：P0 = 空判据/权限/锁/审计脱敏/退出码；P1 = 模板逐字、HTTP 分级、调用次数、审计 golden；
  均不可裁剪。里程碑：M1 dry-run-only（第 1~7 步）→ M2 锁 + 审计 golden → M3 apply（含 AC-17），独立验收。
- 运维闭环：`inter_unavailable` 连续 3 工作日 ⇒ 建单（2 工作日响应 SLA）并保持跳过；一次成功读取即恢复；不得单侧降级（需变更评审）；陈旧/非法锁 ⇒ 人工删锁 + 重跑 dry-run（1 工作日）；
  误写 ⇒ 页面删除 + dry-run 复核，删不掉即暂停；联调首日 403 或核对不一致 ⇒ 暂停 `--apply` + 数据修复；
  写成功当日页面核对、审计失败当日补记；责任人 = 复盘管理员/发布负责人。
- 部署阻塞：锁目录须本机可写；多副本/NFS 禁 `--apply`，违反单实例属发布阻断（CLI 不自检）；
  `docs/DEPLOYMENT.md` 发布前逐条签字，缺签字阻断 `--apply`。
