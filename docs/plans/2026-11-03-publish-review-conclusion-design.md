# 设计文档：故障复盘结论回写内部平台（`fault-review publish`）

- 状态：R2 Delphi 复核中（初版已批；三席 ≥90% 才进 BUILD）
- 需求事实源：`.sprint-state/phase-outputs/r1-requirements-input.md`（AC-1~AC-24 + R4~R7；
  R1 canon sha256 `a49993244bcdb91ff6ce72d2a1685bc6b426d4f982b1afc3cd39748283273457`）
- 上游接口：`swagger.json` → `POST /adAnalysis/created/task-analysis?userId=<int32>`
- 写入开关：`--apply`（默认 dry-run）× `DEVCLOUD_WRITEBACK_ALLOW=1`（双钥匙）

## 1. 目标与边界

把本地分析产物按固定模板渲染成**初始复盘结论**，在内部平台该单**结论为空且未确认**时写入
`dev` 页签，供人工复盘参考。只写 `taskId`、`analysisRole="dev"`、`conclusion` 三个字段
（`userId` 仅 query）；不覆盖人工内容、不替人工签收（`isConfirm` 已确认即拒写）；写回失败
**不影响**分析产物，publish 只有自己非零退出。
**非目标**：批量回写、跨单迁移、自动删除/回滚、CI 触发真实写入。

## 2. 关键设计决策（方案对比）

### D1 CLI 接线：如何在不破坏 `fault-review <单号>` 的前提下加子命令

选 **A**：`main()` 预处理 argv，首参非已知命令时注入 `review`，保住 `fault-review 123` 与
`publish 123`。B（独立 script）违反 Q6「独立子命令」；C（第二个 `@app.command()`）**破坏**
`<单号>` 直呼。
**不依赖** typer 的 `resolve_command`/`cls=` 钩子（版本差异不影响回落规则）：

```python
KNOWN_COMMANDS = {"review", "publish"}
GROUP_OPTIONS = {"--help", "--install-completion", "--show-completion"}

def _normalize_argv(argv: list[str]) -> list[str]:
    if not argv:
        return ["review"]                # 无参数：保持改造前「缺 TASK_ID ⇒ 2」
    first = argv[0]
    if first in KNOWN_COMMANDS or first in GROUP_OPTIONS:
        return argv                      # 已知命令 / 组级帮助原样
    return ["review", *argv]             # 其余一律把 review 注入到首位
```

**注入固定在首位**：若插在选项后，`--apply 123` 变 `--apply review 123`、`--user-id 7 123`
会把 `7` 当命令位（R2 TECH-C1）。**新增带值组级选项**必须先登记 `GROUP_OPTIONS` 并补矩阵。

| 输入 | 归一化后 | 期望 |
|---|---|---|
| `fault-review` | `review` | 与改造前一致：缺 TASK_ID ⇒ 退出 2 |
| `fault-review 123` | `review 123` | 与改造前一致 |
| `fault-review publish 123 --user-id 7` | 不变 | 直达 publish |
| `fault-review --help` | 不变 | 命令组帮助，列出 `publish` |
| `fault-review --apply 123` | `review --apply 123` | review 不认识 `--apply` ⇒ 退出 2（不误写） |
| `fault-review --user-id 7 123` | `review --user-id 7 123` | review 不认识 `--user-id` ⇒ 退出 2（不吞值） |
| `fault-review publsh 123` | `review publsh 123` | Click 层多位置实参 ⇒ 退出 2；`_normalize_argv` 在首参编辑距离 ≤2 时向 stderr 提示「是否想用 publish？」，不改退出码/reason |

矩阵进 `test_cli_compat.py`；`KNOWN_COMMANDS` 与注册命令的一致性由单测锁住（忘记登记即判红）。

### D2 HTTP 扩展：在哪里加写接口

选 **A：扩展 `APIClient`**，新增"原始响应"入口（返回 `status_code` + 解析后的 body，不做信封
判定）。理由：令牌、`trust_env=False`、超时、重试、路径前缀已在该类闭环，另起 client 会复制
配置并漂移（AGENTS.md 代理规则）；审计需要**失败请求自己的** `http_status`/
`business_code`，而 `_request()` 业务失败即抛异常、拿不到响应元数据。信封判定上移到
`src/publish/cloud.py`。备选 B（`PublishClient`）被否决：重复代理/重试配置与信封消费逻辑。

`request_raw()` 契约（**不允许把传输层异常抛给 CLI**）：

```python
@dataclass(frozen=True)
class RawResponse:
    status_code: int | None        # 连接未建立/超时 ⇒ None
    body_json: Any | None          # 非 JSON / 空体 ⇒ None
    parse_error: bool              # body_json is None（空体/非 JSON/解码失败/字面 null）
    transport_error: str | None    # "timeout" | "connect" | "other"（其余传输异常）| None

async def request_raw(self, method: str, endpoint: str, *, json_body=None,
                      params=None, timeout: float | None = None,
                      allow_retry: bool, follow_redirects: bool = False) -> RawResponse
```

- **读**：`allow_retry=True`，复用 `_request` 的退避参数；**写**：`allow_retry=False`，单次、绝不重试（AC-8）。
  重试循环只在 `request_raw` 内，`_request` 不叠加第二层重试。
- `parse_error=True`（代理 502 HTML、空体、非 UTF-8）**不抛异常**：读/写侧均映射 `http_error`；
  写侧属**结果未知**，message 明示"请人工核对"、不得提示可重跑，并按 AC-17 建 `.uncertain`。
- `transport_error` 由调用方按动作映射；`status_code=None` 时审计双 `null`（写超时例外，
  取 AC-17 复读响应）。
- **读取与解析**：`client.stream` 分块读取，累计 ≤ **8MiB**（超限即停读、`parse_error=True`，
  内存与响应体大小无关）；仅对完整文本 `json.loads`，字面 `null` 同样记 `parse_error`（无法构成信封）。
- **写请求逐请求 `follow_redirects=False`**（R1 FC-04 / R2 TECH-M1）：httpx 默认即 False，但
  不依赖默认——`request_raw` 接受该参数并逐请求传给 httpx；**只对写请求显式置 `False`**，
  读请求保持既有行为（`APIClient` 构造未传该参数，httpx 默认 `False` ⇒ 3xx 可观测）。契约测试锁：替身返回 302 时 `status_code=302`、
  不发起第二次请求，写侧 `http_error` + 建 `.uncertain`；读侧 3xx 按 `http_error`。

### D3 代码组织

选 **A：新包 `src/publish/` + CLI 薄层**。publish 与 analyze 共享的只有 `APIClient`、
`CacheManager` 和报告载荷 schema，其余都是新逻辑；塞进 `src/analyzer/` 会让"分析"与"写回"
两条生命周期互相牵连。

### D4 审计落盘

选 **A**：`os.open(O_APPEND|O_CREAT|O_WRONLY)` + 循环 `os.write` 并校验字节数（短写重试，
与锁同口径）+ `finally: os.close(fd)`（`fd` 先置 `None` 防 NameError），一行一条 JSON。
不引入文件锁：AC-10 只要求"一行一条"；循环写不保证跨进程原子性（短写重试已放弃单次写
语义），交错窗口由 AC-23 显式接受，消费端跳过畸形/交错行。NFS/共享卷 O_APPEND 语义不保证，
故审计目录与锁目录一样**只支持本地盘**（同 §8）。

## 3. 模块设计

新包 `src/publish/`：`models.py`（枚举与结果类型）、`template.py`（R5/R7 渲染与 8000 码点）、
`artifact.py`（产物定位与 sha256）、`cloud.py`（四个云端动作与分级）、`audit.py`（16 字段与脱敏）、
`lock.py`（TaskLock + `.uncertain`）、`runner.py`（R4 编排与退出码）；`__init__.py` 只导出
`orchestrate`/结果类型（避免零读者 re-export）。另改 `src/cli/review_entry.py`（publish 薄壳 +
默认子命令 Group）与 `src/api/client.py`（+`request_raw()`，不脱信封）。

### 3.1 `models.py`

```python
class Action(str, Enum):
    DRY_RUN = "dry_run"; WRITE = "write"; SKIP = "skip"; FAIL = "fail"

class Reason(str, Enum):   # 与 AC-10 枚举逐一对应，共 21 项
    NONE="none"; EXISTING_CONCLUSION="existing_conclusion"; CONFIRMED="confirmed"; LOCK_HELD="lock_held"
    INTER_UNAVAILABLE="inter_unavailable"; TOKEN_INVALID="token_invalid"; PERMISSION_DENIED="permission_denied"
    ARTIFACT_MISSING="artifact_missing"; WRITE_REJECTED="write_rejected"; WRITE_TIMEOUT="write_timeout"
    WRITE_AUTH_FAILED="write_auth_failed"; HTTP_ERROR="http_error"; READ_FAILED="read_failed"
    WRITE_DISABLED="write_disabled"; WRITE_UNCERTAIN="write_uncertain"; USAGE_ERROR="usage_error"
    EMPTY_CONCLUSION="empty_conclusion"; TASK_NOT_FOUND="task_not_found"; READ_SHAPE_INVALID="read_shape_invalid"
    LOCK_ERROR="lock_error"; ARTIFACT_INVALID="artifact_invalid"

@dataclass(frozen=True)
class RenderedConclusion:
    text: str; original_chars: int; truncated: bool

@dataclass(frozen=True)
class ReadResult:
    ok: bool; payload: dict | None; http_status: int | None
    business_code: str | None; reason: Reason | None; detail: str = ""

@dataclass(frozen=True)
class PublishResult:
    action: Action; reason: Reason; exit_code: int
    terminal_http_status: int | None; terminal_business_code: str | None
    stdout_lines: list[str]; message: str = ""
    source: str | None = None      # 读类失败端点：adAnalysis / inter-analysis / task-analysis-priv
```

`write_conclusion()` 另返回中间结果 `WriteResult(create_marker: bool, terminal_status, terminal_code)`；
`PublishResult` 是终态。`PublishResult` 同时供审计与 stdout：**只有一个渲染函数**
`render_message(result) -> (stdout_message, audit_message)`（差异仅 ⑤ 后缀），runner/audit
不得自拼措辞（FC-14）。`write_timeout` 的"疑似已写入/仍为空"
只体现在固定文案，不新增审计字段（16 字段白名单不变）。

### 3.2 `template.py`（R5/R7）

```python
def render_conclusion(payload: Mapping[str, Any]) -> RenderedConclusion
```

- 首行声明固定且**恒输出**（不计入判空）；根因条 `description` 为空/缺失/结构型 ⇒ 跳过该条，
  改进条 `measure` 同法（字段见 `src/report/generator.py:344-357`）；其余标量 `str()` 后清洗，不填 `未知`。
- 上述字段与 `verdict` 清洗：`\r\n`/`\r`/`\n`/`\t` → 空格，去掉其余 C0，`strip()` 后单空格归一。
- `evidence`：仅 str 与 list[str]（复用 `normalize_evidence`），其余类型按空；多条以 `；` 连接，
  整体截断至 300 码点；空列表/空串 ⇒ 不输出证据行。
- `root_causes`/`improvements` 遍历全部条目、跳过非法条目后各取前 5 条。
- 章节：`根因：`/`改进建议：` 无有效条目则整段省略；`conclusion_review` 缺失/非 dict 或
  `verdict` 非 str ⇒ 按空；非空时追加 `复核：{verdict}`；最终 `"\n".join(lines)`，无尾随空行。
- **正文（首行之外）`strip()` 为空** ⇒ 抛 `EmptyConclusionError`（`empty_conclusion`，退出 1）；
  首行恒在、不参与判空，**evidence/verdict 任一有内容即非空**。
- 截断：`len(text) > 8000` ⇒ 前 7994 码点 + `…（已截断）`（6 码点）= 8000；`original_chars`
  记**截断前码点数（含首行）**；未截断时 `original_chars == conclusion_chars`。

### 3.3 `artifact.py`（AC-20）

```python
def load_artifact(task_no: str, cache: CacheManager | None) -> LoadedArtifact
```

- 文件：`<output_root>/review/review_<task_no>.json`（`task_no = str(int(arg))`；`output_root`
  默认 `REPO_ROOT/output`）。**命名契约已锚定**：`review` 写 `review_{task_id}.json` 且
  `task_id: int`（`src/cli/review_entry.py:353`），去零口径一致；若用 `-o` 写到别处，
  文件不存在 ⇒ 回退缓存。读到**原始字节**先算 `sha256`，再 `json.loads`；非法 JSON / 顶层非对象 /
  `root_causes`/`improvements` 键存在但非列表 ⇒ `ArtifactInvalidError`（**键缺失按空**，交给
  模板层落到 `empty_conclusion`）。
- 缓存回退：**输入 = `load_analysis(int(task_id))` 返回值原样**（`None` 按无产物；非 dict、含非 JSON
  可序列化类型、或 `root_causes`/`improvements` 键存在但非列表 ⇒ `artifact_invalid`，与文件同口径）。
  取其 canonical JSON 字节算 `sha256`：
  `json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))` 的 UTF-8
  编码（**BOM/空白/键序无关**）；审计 `artifact_path="cache:analysis/<str(int(task_no))>"`
  （与文件名同口径，去前导零，TECH-m3）。
- 两处都没有 ⇒ `ArtifactMissingError`（`artifact_missing`；`artifact_path` 记默认尝试路径，
  `artifact_sha256=null`）。**从未分析**时 `load_analysis` 返回 `None`（走 missing）；`analysis`
  表在 `CacheManager` 初始化即 `CREATE IF NOT EXISTS`，故**缺表只可能是缓存损坏** ⇒
  `ArtifactInvalidError`（与 `data` 非法 JSON 同类），`artifact_sha256=null`（TECH-MC-05）。
- **文件损坏不回退缓存**：文件存在却非法说明本地状态已不一致，静默改用缓存会让
  "审计哈希"与"用户以为在读的文件"脱钩；响亮失败的 message 写明恢复动作：重跑
  `fault-review <单号>` 覆盖产物，或删除 `output/review/review_<单号>.json` 后重跑（缓存回退
  只在**文件不存在**时生效）。
- `artifact_sha256` 是**内容指纹**：文件对原始字节、缓存对 canonical JSON 取哈希，同一产物
  经两条路径**不保证相等**；审计按 `artifact_path` 区分，不做跨来源相等断言。

### 3.4 `cloud.py`

四个动作，全部返回结构化结果而非抛给 CLI：

| 方法 | 端点 | 失败映射 |
|---|---|---|
| `verify_token()` | **复用** `APIClient.verify_token()`（`POST {work-item}/1/detail`；404 视为可用，见 `src/api/client.py:724-738`） | 401→`token_invalid`；连接/超时→`token_invalid`（AC-14 canon）；5xx→`http_error`；其余（含 403/404/3xx）→视为可用 |
| `read_domestic(task_id, role)` | `POST {devspace}/adAnalysis/task-analysis` | 401→`token_invalid`；403→`permission_denied`；404→`task_not_found`；5xx/3xx/超时/连接失败→`http_error`；200+业务码非成功（含缺 `code`/`null`/类型异常）→`http_error`；`data` 缺失/非对象、`taskAnalysis` 非 `null` 且非对象、`conclusion`/`isConfirm` 非字符串且非 `null`/缺失→`read_shape_invalid` |
| `read_international(task_no)` | `POST {code_prefix}/{taskNo}/inter-analysis` | 任何失败→`inter_unavailable`（退出 3）；`api*TaskAnalysis` 缺失/`null` 按空，存在但非对象→`inter_unavailable`；`conclusion` 非字符串且非 `null`/缺失→`inter_unavailable` |
| `check_permission(task_id)` | `GET {devspace}/task/{taskId}/task-analysis-priv` | HTTP 级同上；HTTP 200 但业务码非成功（含缺 `code`）⇒ `http_error`；`data` 为 null/非对象，或字段存在且非 null 且非布尔 ⇒ `read_shape_invalid`（**形状校验先于"任一为 true"**）；无 `basicEdit/admin=true` ⇒ `permission_denied` |
| `write_conclusion(...)` | `POST {devspace}/adAnalysis/created/task-analysis?userId=` | 401→`write_auth_failed`；403→`permission_denied`；404→`task_not_found`；5xx→`http_error`；**HTTP 200 但缺 `code`/`null`/类型异常/空体/非 JSON**→`http_error`（结果未知，`business_code=null`，见下方文案②）；HTTP 200 且明确非成功 `code`→`write_rejected`（带 `code`/`msg`）；其余 4xx（含 429）→`write_rejected`（明确未写，可重跑）；**非 200 的 2xx**（201/204 等，不看 body）/ 3xx→`http_error`（结果未知，建 `.uncertain`；3xx 可观测见 D2）；超时/其他传输异常→`write_timeout`；connect→`http_error`（不建标记） |

信封判定复用 `_ENVELOPE_SUCCESS_CODES`；**`data` 有无不作成功判据**。国际读 401 一律
`inter_unavailable`（AC-19）：走到第 5 步时国内三读已成功，401 属端点级不可用，不映射
`token_invalid`（TECH-m4）；读沿用既有退避重试，写不重试（AC-8）。
`verify_token()` 返回 `bool` 并以异常表达失败（`AuthenticationError`/`APIConnectionError`/
`ServerError`，`src/api/client.py:674-693`）；`cloud.py` 统一翻译：前两者（含连接/超时）⇒
`token_invalid`，`ServerError` ⇒ `http_error`，`False` ⇒ `token_invalid`，异常不外抛（TECH-M4）。
探测连接/超时仍记 `token_invalid`（AC-14 canon），文案同 AC-14 网络文案；仅 401/`False` 用令牌文案。
写侧**状态码优先**，2xx 才读业务码；明确非成功码保留服务端 `msg`（`write_rejected`），
取不到成功码属**结果未知**、**不宣称被拒绝**。
`read_failed` **只用于 AC-17 的写后复读失败**，其他读失败按上表映射。写侧 `timeout`/`other`
（含 RemoteProtocolError/ReadError/WriteError/ConnectionResetError）⇒ `write_timeout`
（结果未知、建标记）；**`connect`（连接未建立、零字节发出）⇒ `http_error`、不建标记**，文案同 AC-14 网络文案；
读侧一律 `http_error`（TECH-M-01）。
读接口（国内三次/国际一次/权限）非 200 的 2xx 一律 `http_error`。探测仅作前置提示：探测判可用后，任一国内读/权限读/写返回 401 仍按各自映射，无需人工切换
（`test_cloud.py`；TECH-M-02）。
写超时三条固定文案（均退出 `1`；`http_status`/`business_code` 取复读响应，
无响应则双 `null`）：
① 复读已有结论 ⇒ `可能已写入，请人工核对`（`write_timeout`）；
② 复读仍为空 ⇒ `写入结果未知（服务端可能已落库、页面可能延迟），已阻断再次 --apply，请人工核对页面后删除未确认标记`（`write_timeout`）；
③ 复读本身失败 ⇒ `写入结果未知，且复核读失败，已阻断再次 --apply，请人工核对页面后删除未确认标记`（`read_failed`）。

**判定真值表（唯一口径，TECH-C3）**：其余 DTO 字段的类型签核属 `--apply` **流程门禁**，
CLI 不校验、不新增 reason。

| 字段 | 取值 | 判定 |
|---|---|---|
| `isConfirm` | `null`/缺失 | 未确认 |
| `isConfirm` | 字符串 `strip().lower()` ∈ `{"n","false","0","no",""}` | 未确认 |
| `isConfirm` | 其余非空字符串（如 `"true"`/`"1"`/`"y"`；否定集合仅上列 5 值，`"0.0"`/`"off"` 也在此行） | 已确认 |
| `isConfirm` | 非字符串且非 `null`/缺失（含 JSON 布尔） | `read_shape_invalid`（国际 `inter_unavailable`） |
| `conclusion` | `null`/缺失 | 空 |
| `conclusion` | 字符串 `strip()` 后为 `""`（含全角空格等 Unicode 空白） | 空 |
| `conclusion` | 其余字符串 | 非空 |
| `conclusion` | 非字符串且非 `null`/缺失 | `read_shape_invalid`（国际 `inter_unavailable`） |

同一响应内**已确认优先于已有结论**；三份国内读按 `dev→test→mgr` 取首个命中，国内先于国际。
`conclusion_sha256` = **实际发送正文**（截断后、dry-run 为将发送内容）的 UTF-8 SHA-256 小写 hex。

**`.uncertain` 标记决策表（AC-17）**——标记**必须在释放锁之前创建**，否则"释放后、建标记前"
的窗口允许第二个 `--apply` 进入：

| 终态 | 建标记 |
|---|---|
| AC-17「仍为空」「读失败」/ 写 timeout 或 other 后复读仍空或复读失败 | 建 |
| 写 3xx / 非 200 的 2xx / HTTP 200 无成功码（含缺/`null`/类型异常/空体/非 JSON） | 建（写响应判定后立即） |
| 写 timeout 或 other 后复读**已有结论**（文案①） | 不建（结论非空天然阻断，reason 仍 `write_timeout`） |
| 「已有结论」/ `write_rejected` / `write_auth_failed` / 写 connect/403/404/5xx / 成功 | 不建 |

该布尔由 `WriteResult.create_marker` 在写判定处显式给出，runner 只读它，**不**按 `reason`/
`http_status` 反推（connect 与 3xx 同为 `http_error`，反推会混判）。

建标记**失败**时**不删除自己的锁**：runner 调 `lock.keep()` 置内部 `_keep=True`，`finally` 的
`release()` **跳过 unlink**（不是"释放后由下次 lock_held 兜底"——锁若被删就什么都不剩，这正是
R2 技术评审 TECH-C2 指出的缺陷）。锁内容即持久阻断，后续 `--apply` 落 `lock_held`；stderr 强警告
`未确认标记写入失败，请人工核对后勿直接重跑`；审计与退出码不变。标记只判存在（`lstat` 成功即阻断，
不可读也算存在），**无自动过期**。

### 3.5 `audit.py`（AC-10/R7）

- 目录：`audit_dir` 为**构造参数**，生产默认 `REPO_ROOT/output/publish-audit`，测试注入 `tmp_path`；
  文件 `YYYY-MM.jsonl`（北京时间）。`.uncertain` 固定在 `<lock_root>/<规范单号>.uncertain`（见 §3.6）。
- 白名单 16 字段（`conclusion_chars`/`original_chars` 恒为整数，无结论记 `0`；`task_id`/`user_id`/
  `http_status` 为 `int|null`，单号不可解析时 `task_id=null`）：`ts / task_id / role / step / action /
  reason / user_id / artifact_path / artifact_sha256 / conclusion_sha256 / conclusion_chars /
  original_chars / truncated / http_status / business_code / message`；
  序列化 `json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))` + `"\n"`。
- `ts`：`datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")`（固定偏移、
  到秒，与锁同格式；**北京时间**）；分片取同一时区年月。
- `message` 执行顺序（编号是规则名，不代表次序）：**⓪ 单行归一**（`\r\n`/`\r`/`\n`/`\t` 与其余
  C0 → 空格，连续空白折叠、`strip()`）→ **②** `task_id` 原串替换为 `<task_id>` → **③** 脱敏
  （`(?i)bearer\s+\S+`、`[A-Za-z0-9+/=_.\-]{20,}` → `<redacted>`；`DEVCLOUD_[A-Z_]+`/
  `GITHUB_ACTIONS`/`CI` 整词豁免，否则固定文案的令牌名会被误打；长串规则**有意放宽**
  （宁可误伤可读性也不漏密钥）→ **① 正文剥离**（仅 `action="fail"` 且
  `len(conclusion) > 0`；`conclusion` 含全文或任意连续 `min(20, len(conclusion))` 码点子串 ⇒
  **作用域**替换为 `<server-msg-withheld>`；作用域 = `source=<端点>；` 前缀之后的正文，**前缀
  不参与匹配/不被替换**，无前缀即整条；**必须在 ②③ 缩短后的文本上扫**，否则原 200 码点外的
  内容会左移进窗口并泄漏结论子串，TECH-C-01）→ ④ 截断 200 码点 → ⑤ 仅 `action="fail"` 且
  reason≠`usage_error` 时追加 ` task_id=<id>`（后缀不参与 ⓪~④，只进审计、不进 stdout）；
  `lock_held` 的 `holder=` 属 skip message，不带后缀。
- **① 的扫描面（唯一次序）**：先截 ⓪ 后前 **1000** 码点，在这 1000 上执行 ②③（替换只在这段内生效），
  再对结果**每个起点** `0..len-20` 匹配并整体替换（含起点在 181–199、前半截跨 200 边界的匹配），
  最后 ④ 截 200。前 1000 内至多 50 处替换：缩短 ≤500、`<server-msg-withheld>` 膨胀 ≤50，故 1000 外
  内容不可能进入前 200；跨 1000 边界的半串随尾部一起丢弃，不进 ④ 窗口；
  1MB 用例须 `≤1s`、无 OOM，并覆盖多条长串同时缩短（TECH-MC-01/MC-03、FC-01）。
- **② 只替换当前单号**：仅 `task_id` 原串与去零规范值两形态，且必须是**独立数字 token**
  （`(?<!\d)…(?!\d)`）；时间戳/用户 ID/别的单号及更长数字里的子串（`1234` 中的 `123`）**不替换**
  （R2 TECH-M7）。
- **脱敏只作用于服务端文本**（`msg`、`holder` 原文）；`task_id=`/`user_id=`/`sha256=`/`lock=` 等
  结构化字段在脱敏**之后**由代码拼接，不经正则（避免固定契约字段被打成 `<redacted>`）。
  `lock_held` 锁原文进 stdout 前同样过 ⓪③ + ≤200。
- 落盘失败：捕获 `OSError`，stderr 打「审计落盘失败，请人工记录 task_id/ts」，**不改变**已发生
  结果、**不重发**写请求。异常矩阵（R7）：组装/脱敏/序列化异常 ⇒ **0 行**；`os.open`/`os.write`/
  关 fd 异常 ⇒ **0 行或半行**；两者都不改终态与退出码；已写完整一行 ⇒ 成功。消费端必须
  **跳过畸形尾行**（R2 TECH-m1）。dry-run 不建锁目录；写前**不**探测审计可写性。
- **写终态先定**（AC-10）：写响应判成功后立即固定终态 `write`；其后组装/脱敏/序列化异常
  **不得**改写为 `fail`（否则丢掉已发生的写记录并诱导二次写入），落盘仍可能 0 行，退出码不变
  `0`；写失败响应仍按 R6 记 `fail`。
- **stdout 与审计共用同一份处理后 message**（⓪~④ 同源，仅 ⑤ 只进审计）；AC-17 三条固定文案
  在 stdout 原样输出，审计侧为「固定文案 + ` task_id=<id>`」。

### 3.6 `lock.py`（AC-16）

```python
class TaskLock:
    def __init__(self, lock_root: Path)          # 可注入；生产默认 REPO_ROOT/output/publish-locks
    def acquire(self) -> LockState               # FREE | HELD(fresh) | HELD(stale) | ERROR
    def keep(self) -> None                       # 置 _keep=True；release() 不再 unlink
    def release(self) -> None                    # 幂等；_keep 或非本进程锁 ⇒ 不删
```

- 路径 `<lock_root>/<str(int(arg))>.lock`；`lock_root` 是**构造参数**，生产默认
  `src.config.manager.REPO_ROOT / "output/publish-locks"`，测试注入 `tmp_path`。`REPO_ROOT` 解析失败/符号链接循环/目录不可建或不可写 ⇒ `lock_error`；`realpath`
  抛错**留第 8 步**记 `lock_error`，不在 1.5 判 `write_disabled`。`O_CREAT|O_EXCL` 成功后**循环**
  `os.write` 写完 `{"pid":…, "host":…, "ts":…, "lock_id":"<uuid4().hex>"}` 并**校验字节数**。
  `ts` 与审计**同格式** `YYYY-MM-DDTHH:MM:SS+08:00`（到秒；`Z`/毫秒变体一律非法锁）；
  `age = now - parse(ts)`，未来时间按未陈旧，`age >= 1800s` 为陈旧；时钟同源、不做偏移容忍。
  `lock_id` 必须是 **32 位小写 hex**，否则按"内容非法"处理。`lock_id` 是**归属令牌**：
  `release()` 先读文件、比对 `lock_id`，一致才 `unlink`；不一致/不可读则**不动文件**。
- `release()` **幂等**：`_released` 位保证重复调用不重复 unlink；`_keep=True` 时直接返回，
  **不删自己的锁**（标记创建失败时的持久阻断，见 §3.4/AC-17）。**创建成功但写入/关闭失败**：
  `acquired` 保持 `True`；用 `os.fstat(fd)` 与 `os.stat(path)` 比对 `(st_dev, st_ino)` 确认仍是
  自己的文件后 `unlink`、置 `_released=True`，返回 `ERROR` ⇒ `lock_error`（退出 1，零写请求）；
  外层 `finally` 的 `release()` 是 no-op。此时 `lock_id` 可能未落盘，**不得**走 `release()` 的
  `lock_id` 比对（会残留锁；TECH-MC-04）。
- 已存在：读内容（容忍空/半写/非法 JSON ⇒ `holder=<unreadable>`）；`pid` 非正整数、`host`
  非非空字符串、`ts` 非本格式、`lock_id` 非 32 位小写 hex 同按非法锁；**非法锁不进入 stale
  分支**（无可靠 `ts`），只提示 `holder=<unreadable> 原文=<≤200>`；合法锁 `age >= 1800s` 标陈旧，
  但**同样退出 3**，只改提示文案，绝不自动删除；**未取到锁 ⇒ 不发起任何读/写请求、不二次读**。
- `age` 取锁文件**内容里的 `ts`**（跨主机时钟偏移由 AC-23 接受）；`ts` 不可解析按"非法锁"处理，
  不回退 mtime（网络盘/NFS 的 mtime 不可信）。
- `finally` 只删自己创建的锁；取锁 `OSError` ⇒ `lock_error`（退出 1）。**自删失败**：已有业务
  终态（`0`/`write`、`3`/skip）优先，仅警告；未发写时失败 ⇒ `lock_error`。
  锁内二次读只在取锁成功后按 R4 重跑第 4~5 步（国内三次 + 国际一次）。

### 3.7 `runner.py`（R4 管线）

```python
def orchestrate(*, task_arg: str, user_id_arg: str | None, apply: bool,
                dry_run_flag: bool, output_root: Path,
                lock_root: Path | None = None,     # 默认 REPO_ROOT/output/publish-locks
                audit_root: Path | None = None,    # 默认 REPO_ROOT/output/publish-audit
                clock, env) -> PublishResult
```

`lock_root`/`audit_root` 是**可注入基准路径**（TECH-M2/M3）：生产默认只在一处解析
（`src.config.manager.REPO_ROOT`），测试全传 `tmp_path`；锁与未确认标记必须同根，审计与锁
目录都只支持本地盘（部署门禁同 §8）。顺序与分支严格按 R4 第 1~8 步；第 8 步锁内重跑第 4~5 步
后**只发一次**写请求。所有分支返回 `PublishResult`，CLI 层统一 `typer.echo` +
`raise typer.Exit(code)`。

`--user-id` **没有任何缺省来源**：不读配置、不读环境变量、不从令牌推断。`None` ⇒ 第 1 步
`usage_error`（「缺少 --user-id」，退出 2）、**零请求**，命令体仍写审计（`user_id=null`）；
参数保持 `Optional[str]` 默认 `None` 只为让用法错误可审计（AC-10），不是允许省略。
**校验口径 = `strip()` 后 `^[0-9]+$` 且 `1 <= int(value) <= 2**31-1`**（`+5`、全角数字、空串、
`0`、负数、`>int32`、溢出 ⇒ `usage_error`，退出 2、零请求、审计 `user_id=null`），与审计清洗
同源，避免"能写入但审计记为 null"。`task_id` 同法校验 `int64` 正整数。

dry-run **允许只读** `DEVCLOUD_WRITEBACK_ALLOW` 生成提示行，但不因它拒写（AC-5）；未捕获异常
统一兜底为 `1`/`http_error`（`step` 记当前步），仍先尝试落审计行。审计**单次写入点**：所有终态
在命令体出口统一落盘一次（含异常路径），写入失败 ⇒ 0 行、不重试、不改退出码。

## 4. 执行管线（与 R4 逐条对应）

```
1  参数校验（单号十进制 int64、user_id int32>0、--apply/--dry-run 互斥）→ 2 用法错误
1.5 [apply] CI/开关未开/锁目录命中可检出的 UNC/Windows 网络卷/卷类型不可判 → 1 write_disabled
           （POSIX 网络挂载不可检出 ⇒ 由 AC-23 部署阻断；dry-run 只读 ①② 与 lstat ④ 提示，
           不求值 ③、不建锁目录、不取锁；realpath 自身抛错留第 8 步 lock_error）
           存在 <单号>.uncertain → 3 write_uncertain（零请求；dry-run 仅 stderr 提示）
2  令牌探测 → 1 token_invalid/http_error
3  读产物 → 1 artifact_missing
3c 产物/缓存损坏 → 1 artifact_invalid（**渲染之前**；命中即返回）
3b 渲染后无可写内容 → 1 empty_conclusion（**渲染之后**；与 3c 互斥）
   截断到 8000 码点（不改退出码）
4  国内 dev/test/mgr 三次读完 → a 失败(1) > b 已确认(3) > c 已有结论(3)
5  [国内全空] 国际读一次 → 失败 3 inter_unavailable；任一非空 → 3 existing_conclusion
6  权限检查 → 1 permission_denied/read_shape_invalid/...
7  [dry-run] 打印预览 + 开关状态 → 0
8  [apply] 取锁 → 锁内重跑 4~5（命中 a/b/c 或国际非空 ⇒ 释放锁、按该步终态退出，不写）→
      写前权限复查（失败 step=8，映射同第 6 行）→ 写一次 →
      401 write_auth_failed / 403 permission_denied / 404 task_not_found /
      5xx http_error / 2xx 无成功码或非 200 的 2xx http_error（结果未知 ⇒ 建 .uncertain）/
      2xx 明确失败码或其余 4xx write_rejected（带服务端 code/msg）/
      超时/其他传输异常 write_timeout（一次性 dev 复读，见 §3.4，均 exit 1）/
      连接失败 http_error（不建标记）/ 成功 0 none
      建 .uncertain 失败 ⇒ lock.keep()（finally 不删锁）+ stderr 强警告
```

`http_status`/`business_code` 取**终止判定的那个请求**；无 HTTP 响应时记 null。

第 4 步**必须三份读完再判**（TECH-M5）：优先级 `a 读失败 > b 已确认 > c 已有结论`；短路会让
后两份的读失败不可见、把 `fail` 误报成 `skip`，代价是已确认场景多两次只读请求（可接受）。

## 5. 输出契约（R6）

| 场景 | stdout（逐字/可正则断言） |
|---|---|
| dry-run 通过 | 首行 `预览：task_id=<id> role=dev user_id=<id> chars=<n> sha256=<hex>`；次行 `提示：DEVCLOUD_WRITEBACK_ALLOW=<已开启|未开启>`；空行后接正文 |
| 写成功 | `已写入：task_id=<id> role=dev chars=<n> sha256=<hex>` |
| 跳过（已有结论） | `跳过：已有结论 source=<adAnalysis.{dev\|test\|mgr}\|inter-analysis.{dev\|test\|mgr}>` |
| 跳过（已确认） | `跳过：已确认 source=<source> isConfirm=<值≤50>` |
| 跳过（国际不可用） | `跳过：国际不可用 source=inter-analysis` |
| 跳过（锁） | `跳过：锁已存在 lock=<path> holder=<pid>,<host>,<ts>`（三值过 R5 清洗后逗号拼接；陈旧追加 ` stale=true 确认后手动删除`，仅 stdout；审计只记 ` stale=true`；读不懂时 `holder=<unreadable> 原文=<≤200>`） |
| 跳过（未确认标记） | `跳过：存在未确认写入标记 path=<path>`（`path` 为仓内相对路径，不脱敏，受 ④ 截 200） |
| 失败 | `失败：step=<n> reason=<reason>[ code=<business_code>] message=<脱敏文案>`；`business_code=null` 时**省略** `code=` |

`step` 为字符串（`1/1.5/2/3/3b/3c/4/5/6/7/8`），同时写入审计。写禁用四条固定短语
（`step=1.5`、`reason=write_disabled`、退出 `1`）：`写入已被禁用（CI 环境）` /
`写入已被禁用（未设置 DEVCLOUD_WRITEBACK_ALLOW=1）` / `写入已被禁用（锁目录位于网络路径）` /
`写入已被禁用（无法确认锁目录卷类型）`。用法错误六条（`step=1`、`reason=usage_error`、退出 `2`，
多错并存按 R4 第 1 步取首条）：`缺少 --user-id` / `--user-id 必须为正整数` /
`--user-id 超出 int32 范围` / `单号必须为正整数` / `单号超出 int64 范围` /
`--apply 与 --dry-run 不能同时使用`。不确定态审计 message
（stdout 用上面的跳过行）：`存在未确认写入标记，请人工核对页面后删除标记再重跑`。
`fail` 行**读类失败**的 `message` 以 `source=<端点>；` 开头（端点名不带角色后缀、不新增 JSON
键；**权限读**的 `read_shape_invalid`/`permission_denied` 同样带 `source=task-analysis-priv；`）；
令牌探测、写、产物类失败不带。`skip` 的 stdout `source=`：`existing_conclusion`/`confirmed`
带角色后缀，`inter_unavailable` 不带；AC-17「读失败」行逐字固定、不加前缀；`task_id=`
后缀只进审计。`lock_held` 审计 `message` 只存 `holder=<…>`（陈旧加 ` stale=true`），**不含**
`lock=`/`原文=`；锁原文只进 stdout（过完整脱敏流水线、≤200）。`isConfirm` 审计按 200 截断，
不复用 stdout 的 50。**所有 401**（探测/国内读/权限/写 `write_auth_failed`）的 `message` 均含
「重新申请令牌后重跑」。dry-run 开关提示复用 **AC-24 精确比较**（区分大小写、不 `strip`、
`== "1"`），与 `--apply` 同函数，杜绝"提示已开启而 apply 判未开启"。

## 6. 测试策略（不碰生产）

- 全部 HTTP 走 `httpx.MockTransport` 替换 `APIClient._client`；**禁止**真实请求写端点。
  断言两类事实：**发不发请求**与**报文内容**。
- 注入：`clock` 固定覆盖 `age=1799/1800s`、跨月分片、`+08:00`；`output_root`/`lock_root`/
  `audit_root` 用 `tmp_path`。模板逐字断言（含换行）、emoji 截断、非法条目跳过、空结论拒写。
- 边界锁面：AC-7 **形状优先**；锁创建后写失败 ⇒ 自删 + `lock_error` + 零写请求；结论未生成时
  审计**不**做正文剥离；`lock_id` 不符 ⇒ 不删除；`release()` 重复调用幂等。
- `request_raw` 异常面：非 JSON/空体/非法 UTF-8（读⇒`http_error`；写 2xx⇒`http_error` +
  "结果未知"；写 5xx⇒`http_error`）；超大 `msg`（≥256KiB，含 1MB）审计 `≤1s`，
  并覆盖"结论在 200 码点外 ⇒ 不进入输出"。
- **FC-04**：写 302/307 保原值、零二次请求、`http_error`+`.uncertain`。**FC-06**：
  `trust_env=False`、`follow_redirects=False`、读写超时分离；写超时/连接零重试、读退避。
- **FC-07**：`msg` 含完整结论、19/20/21 码点子串、窗口外结论、`Bearer x`/40 位 hex/sha256、
  令牌名、`holder` 含逗号/不可读；断言 stdout/审计同源（⑤）且结构化字段不脱敏。
- CLI 用 `CliRunner` 断言退出码与 stdout，覆盖 D1 与 `--user-id` 缺失（2+零请求+审计 null）。
  输出契约用 **golden**（dry-run 两行、写成功、五种跳过、四类失败），漂移即判红；完整矩阵以
  `test_plan` 为准。

## 7. 兼容性与文档改动

- `fault-review <单号>` 行为不变（D1）；`--help` 增列 `publish`，
  但**不在 skill 中暴露**（避免自动化误触写回）。
- `docs/DEPLOYMENT.md`：改为"命令组 + 默认 review"；publish 节写默认 dry-run、双钥匙、
  **共享卷/网络盘禁用 `--apply`**、目录、误写四步处置。
- `CHANGELOG.md` 记 `publish <单号> --user-id <id> [--apply]`，明示默认 dry-run、不影响既有用法。
- DEPLOYMENT 排障：`artifact_sha256` 是**内容指纹**，跨来源不必相等，按 `artifact_path` 区分；
  `ts` 为北京时间；审计目录不可写仅 stderr 警告（追溯能力下降），生产应巡检可写性。
- SOP：出现 `.uncertain` 后必须**强制刷新页面**（必要时等一两个缓存周期），仍为空才删标记重跑。
- SOP（FC-08）：`stale=true`/`.uncertain` 当日登记工单并指定核对人，3 个工作日未清升级；禁止无核对删除。
- 文档/stdout 统一标注**北京时间**（`+08:00`），审计分片同时区（FC-13）。

## 8. 风险与回滚

| 风险 | 处置 |
|---|---|
| 误写无法删除 | 默认 dry-run + 双钥匙；按 `task_id`/`ts`/`conclusion_chars`+正文前 60 码点定位（用 dry-run 预览）⇒ 页面手工删除 ⇒ 重跑 dry-run 复核（见 R7，不实现自动回滚） |
| 跨机器并发 / 共享卷 | 本地锁只覆盖单机（AC-23）；**网络盘/容器共享卷不得 `--apply`**；同一 taskId 同一维护窗口一名操作者；靠 `lock_held` 的 `host` 与锁目录排障 |
| 写接口幂等语义未知 | 同 `taskId+role` 重复 POST 是更新还是新增**必须联调确认**；若为新增 ⇒ 重复写不可控 ⇒ **发布前阻断**，未签核只发 dry-run |
| `--user-id` 与令牌身份不一致 | 无 whoami 接口，显式接受；缺省/非法一律 `usage_error`，不从配置或令牌猜测 |
| 权限检查与真实写权限不一致 | 第 6 步查一次，锁内二次读后、写前再复查（失败 `step=8`）；写 403 按失败、不重试 |
| 令牌短时失效 | 写前 `verify_token()`；401 提示重新申请后重跑 |
| 令牌探测是启发式（固定 `1/detail`，404 视为可用） | 沿用现有实现与测试；联调用**过期令牌**验 401；探测仅前置提示，后续 401 按端点映射（§3.4） |
| 锁残留 | 30 分钟以上只提示不删除，人工确认后手动删 |
| 写结果未知（超时/复读仍空/无成功码） | **释放锁之前**建 `<单号>.uncertain`，失败 ⇒ `lock.keep()`；后续 `--apply` 落 `3 write_uncertain`、零请求，**无自动过期**，核对页面后删标记再重跑 |
| 锁目录 / 审计目录不可写 | 锁：`lock_error` 退出 1、不发写；审计：仅 stderr 警告，不改退出码/已有结果，dry-run 继续 |
| 国际接口长期不可用 | 保守跳过（`inter_unavailable`）并显式接受；发布说明标注，离线替代 = JSON 或 dry-run 正文 |
| 审计脱敏实现出错 | 规则集中在 `audit.py` 单点；每规则 2~3 个代表用例；脱敏不作用于结构化字段 |
| 8000 码点 vs 服务端字节上限 | AC-15 以码点为唯一口径；若服务端按字节拒绝 ⇒ **不私加第二重截断**，回写需求再改（发布前阻断项） |
| typer/click 升级破坏默认子命令 | D1 矩阵锁行为；失效时切 `main()` 预处理 argv |
| 响应体非 JSON（代理 502 页） | `request_raw` 不抛异常 ⇒ 读/写均 `http_error`；写侧文案明示"结果未知，请人工核对" |

回滚：代码回滚即 `git revert`；无数据库迁移、无服务端删除端点；云端误写按上表由人工处置。

### 8.1 发布前联调阻断项（缺一不可）

1. 写接口对同 `taskId+role` 为**更新**语义。**未签核前只发布 dry-run，不发布 `--apply`**。
2. 服务端接受 **8000 码点**（含声明行与截断标记）的 `conclusion`；**联调前取得上限（字节与码点）
   写进 DEPLOYMENT**，在测试单上发 7999/8000/8001 边界；拒绝时按 AC-15 走 `write_rejected`，
   不吞错、不私加字节截断。**未取得上限 ⇒ 不发布 `--apply`**。
3. `verify_token` / 权限接口在当前网关版本的实际返回与 R6 映射一致（含 403/404），
   并用过期令牌验 401；读接口 `isConfirm` 实际类型与取值集合与 swagger 的 `string`
  一致（布尔即 `read_shape_invalid`；`off`/`0.0` 归已确认需联调确认）。
4. typer/click 实测下 D1 矩阵全绿（`KNOWN_COMMANDS` 与注册命令一致）。
5. 在**测试单**上完成一次 `--apply` 全链路，确认页面显示与审计行一致；
   再人工删除该测试结论并确认可恢复。

### 8.2 `--apply` 的可执行硬门禁（R2 FC-01/FC-03）

| 门禁 | 判据（可自动化） | 失败后果 |
|---|---|---|
| CI 永不放行写入 | workflow 全文不含 `DEVCLOUD_WRITEBACK_ALLOW`（`test_release_gate.py` 文本断言） | 判红阻断合并 |
| 代码无自动开启 | 全仓仅 `runner` 读取该变量；无默认 `=1`、不由 `CI`/`GITHUB_ACTIONS` 推断 | 单测判红 |
| 联调签核 | §8.1 第 1 项在 CHANGELOG/发布清单留签核；未签核只发 dry-run | 不发布 `--apply` |
| 部署自检 | 发布前跑 `scripts/check_publish_lock_root.py`：比较 `REPO_ROOT` 与锁目录 `st_dev`，不一致/不可判即 `exit 1`；POSIX 非挂载网络路径由部署签字接受（AC-23） | 拒绝发布 `--apply` |
| 单操作者 | 同一 `taskId` 同一维护窗口一名操作者；锁只覆盖单机（AC-23） | 人工约束 |

## 9. 验收映射（摘要）

映射以 `test_plan` 为准；主要落点：
AC-1/2/3/5/19 → `test_runner_emptiness.py`；AC-13 → `test_runner_confirmed.py`；AC-4/15/20 →
`test_template.py`/`test_artifact.py`；AC-6/7/14/17 + FC-04 → `test_cloud.py`；AC-8/9/16 →
`test_lock.py`/`test_runner_apply.py`；AC-10/11/12/21 → `test_audit.py`/`test_cli.py`；
AC-18/24 + D1 矩阵 → `test_cli.py`/`test_cli_compat.py`；§8.2 发布硬门禁 → `test_release_gate.py`。
`request_raw` 异常面在 `tests/api/test_client_raw.py`。纪律：全部 mock，CI 不设
`DEVCLOUD_WRITEBACK_ALLOW`。

## 10. 实施顺序与工作量

切片 S1~S8（`models+template` → `artifact` → `audit` → `lock` → `request_raw+cloud` → `runner` →
CLI/脚本/文档 → 集成与验收）以 `test_plan` 与实施顺序为准。
合计 **7 人日基线**；按兼容层/审计/锁竞态/写超时文案/联调返工计 **50% 缓冲** ⇒ 计划
**10.5 人日**，另加**联调约 3 人日**（§8.1 五项）。
**授权等待**单列为发布前置，不计排期（TECH-m7）。
**BUILD 交付 dry-run-only**：§8.1 三项签核（幂等/长度上限/测试单演练）前不发布 `--apply`，
真实写入仅限用户指定测试单 + 显式授权（FC-01~03）。
