# 三场景复盘 API 适配 — 设计文档 v5 (sprint-20260904-37)

状态: v4 + Delphi Round 2 修复（2 major + minors 全吸收）→ 待 Round 3 终审
日期: 2026-09-04

## 0.2 v4 → v5 修订（Delphi Round 2 修复记录）

| # | 来源 | 问题 | v5 修复 |
|----|------|------|---------|
| M1r | A+B（共识） | 幂等键无存储载体：§2.5 键定义完整但 §4.2 jobs 表无对应列/索引，create-or-get 无法落地 | §4.2：jobs 表新增 `idempotency_key TEXT` 列（canonical 规则：sorted+去重 task_ids → JSON(sort_keys) → sha256，拼接 conclusion_mode + options_digest 后再 sha256）+ **部分唯一索引** `CREATE UNIQUE INDEX ... WHERE status IN ('pending','running')`，原子性由唯一索引保证 |
| M2r | A（C 降 minor 但吸收） | 多 worker 自检对 uvicorn CLI --workers N 失明（启发式不可靠） | §10：升级为**文件锁租约互斥**——data/jobs-worker.lock 独占租约（fcntl.flock/msvcrt.locking 双路径），抢到租约才 enable job worker；未抢到 → enable_job_worker=False + health 上报 `job_worker_lease: held|released`。机制保证替代启发式检测 |
| m1 | B | §4.2 未写受理时预插 job_tasks 行（恢复逻辑依赖完整单列表） | §4.2 补：受理事务内预插全部 job_tasks 行（status=pending） |
| m2 | A | deep_root_causes 非空判定细则（asdict 后的 dict 恒非空） | §4.7 质量闸明确：deep_root_causes 判定取 `deep_root_causes["deepRootCauses"]` 列表非空（实现时以实际 asdict 结构为准，测试固化） |
| m3 | A+C | 2MB 降级 report_path 悬空窗口（单条 report 现状不落盘） | §4.7：降级时**同步落盘**单条 report 至 output/jobs/{job_id}/reports/{task_id}.md 再写 report_path；§7 补该落盘职责 |
| m4 | B | §5 表述冲突（SYSTEM_PROMPT 占位符 vs 纪律条款入变量） | §5 收敛：SYSTEM_PROMPT/模板静态文本**均不改动**；incident 区块整体（标题行+纪律条款+元数据）位于 incident_block **变量值内**，context=None → 空串，字节级不变；字节级不变固化为单测断言 |
| m5 | B | .xls 声明与 openpyxl 能力不符 | §2.2 收窄为 .xlsx |
| m6 | A | cancel 与 Semaphore 竞态窗口 | §4.1：semaphore 获取后**复查一次取消标志** |
| m7 | A | options_digest 规范化算法未定义 | §4.7：sha256(canonical JSON, sort_keys=True) |
| m8 | A+C | 终态导出原子性 | §4.3/§6：导出采用临时文件+os.replace 原子替换 |
| m9 | B+C | 回调收敛/at-least-once | §4.4：恢复重发最大 5 轮后置 give_up；API 文档标注回调为 at-least-once、调用方需幂等处理 |
| m10 | C | X-RateLimit-Limit 头语义 | §4.6：Limit 头 ÷5 返回等效 POST 配额（60），文档标注 GET 加权语义 |
| m11 | A | BatchReviewReport 与现有 BatchReport 命名并存 | §6 注明二者并存关系（聚类批量报告 vs 复盘批量报告） |
| m12 | B+C | DNS rebinding TOCTOU 残余 | §4.4 标注 known limitation（校验后连接间再解析风险；彻底防需 IP 直连，本期不做） |
| m13 | A | pipeline 惰性创建 | §4.1：worker 首次领取任务时惰性创建实例 |
| m14 | A | 占位符空行破坏字节级不变 | §5/m4：incident_block 变量值承载全部文本（含空行控制），单测断言兜底 |
| m15 | A | job_store 锁内禁重活 | §4.2：RLock 临界区内禁止 JSON 反序列化等重操作 |

## 0.1 v3 → v4 修订（Delphi Round 1 修复记录）

| # | 来源 | 问题 | v4 修复 |
|----|------|------|---------|
| C1 | B | 深度根因链路注入机制描述错误：`_analyze_root_cause_deep` 不用 segments，走 `FaultAnalysisInput`（src/analysis/root_cause/models.py）+ 独立 prompt 体系（src/analysis/root_cause/prompts.py），v3 模块清单遗漏 → 深度链路收不到 incident 注入 | §5 重写：普通链路 segment 注入 + 深度链路 FaultAnalysisInput 字段 + prompts.py 模板块（对齐 introduceTaskNo 实际双机制）；§7 补两文件 |
| C2 | B | §5 自相矛盾：SYSTEM_PROMPT 无条件增补 vs "context=None prompt 完全不变"零回归声明 | §5 统一为**条件化注入**：纪律条款与 incident 段经 format 占位符注入，context=None 时占位符渲染为空/原文，prompt 字节级不变 |
| C3 | B | §4.1 伪代码串行 await（并发恒 1），Semaphore(10) 失效，1000 单 = 3.5-10 天 | §4.1 重写：N 个 worker 从 asyncio.Queue 拉取、拉取前查取消标志、全局 Semaphore 限流；定义 cancel 时在途/已领取未启动/未领取三类状态归属 |
| M1 | A/B/C | options_digest 存而不用，reuse 命中规则未定义 | §4.7：reuse 命中要求 options_digest 一致（受理时按实际 options 计算）；不匹配视为未命中（宁重算不误用，准确性优先） |
| M2 | A/B | result_json 遗漏 delphi_review / conclusion_review 复审字段 | §4.7 序列化清单补全 |
| M3 | A/B | 受理幂等键不含 conclusion_mode/options；upload 幂等未定义；TOCTOU 竞态 | §2.5：幂等键 = task_ids 集合 + conclusion_mode + options_digest；upload 每次新建 job（文件内容不参与幂等）；create-or-get 单事务原子 |
| M4 | A/C | 单实例部署红线未显性化（--workers N 误配静默失效） | 新增 §10 部署要求：workers=1、reload 禁止、启动自检（检测多 worker 记 ERROR 并拒绝启动 job worker）、health 暴露 worker 状态 |
| M5 | A/B | pipeline 实例生命周期未定义 | §4.1：每 job 独立 AnalysisPipeline 实例（不同 PipelineConfig 必须隔离），lifespan shutdown 统一 close |
| M6 | B | 结论库污染：run_single 从不抛异常，LLM 静默失败产生空结论入库被 reuse 复用 | §4.7 质量闸：写入条件 = error=="" 且 report 非空 且（root_causes 非空 或 deep_root_causes 非空）；不过闸不入库，单标 completed 但 summary 标 conclusion_quality="empty" |
| M7 | B | Excel 合并单元格/表头偏移/float64 混排未处理 | §3 补解析规则：表头行定位（跳过全空行）、合并单元格策略（eDo 样例无合并表头，但防御：非首行表头探测 + urId 列 to_numeric(errors="coerce") → 失败行入 skipped_rows，不崩溃） |
| M8 | B/C | 恢复范围不完整：pending job 滞留；全部完成但终态导出前崩溃的窗口 | §4.3：恢复覆盖三态——pending→入队；running→断点续跑；"job_tasks 全终态而 job=running"→补终态导出+回调 |
| M9 | B | cancel 时未领取/已领取单状态归属未定义 | §4.1 cancel 三类规则 |

Minor 修复：result_digest 改名 result_summary（conclusions 反查）；upload 有效单 >1000 → 422；GET 折扣=加权计数（0.2/次，整数化 ×5 权重）；reuse 读取走 to_thread；回调持久化（jobs.callback_state，恢复时未成功回调重发）+ 独立 notifier 模块 + DNS rebinding（解析 hostname 校验全部地址）+ 独立 asyncio task；task_id str→int 规范化（受理层）；单条 result_json 上限 2MB 超限降级（剔除 report 正文保留摘要）；enable_job_worker 生产缺省→启动日志 + health 暴露；drain() 经 TestClient portal 触发（写明调用方式）；BatchReviewReport 归属 src/report/models.py；data/ mkdir(parents=True)（对齐 CacheManager）；/analyze 与 /reviews 结论域隔离说明。

## 0. v2 修订记录（保留）

| 项 | v1 声明（错误） | v2 修正 |
|----|----------------|---------|
| C1 | "重复触发命中缓存不重复 LLM 调用" | 现有 cache 仅缓存 task_data。v2 幂等语义改为：受理层幂等 + job 内断点续跑；v3 按用户需求升级为 conclusion_mode 双模式 |
| C2 | prompt 注入改 handlers/analyze.py | 该文件不在生产链路；v3 修正为 pipeline + reasoning/generator；v4 进一步修正深度链路（见 0.1 C1） |
| C3 | options 默认值未定义 | Job options 显式默认 = 完整复盘（§2.4） |
| M1-M7 | 测试策略/限流/并发/报告复用/SSRF/终态/常量复用 | 见 §4/§3/§6 各节 |

## 1. 用户确认的决策

| # | 决策点 | 用户选择 |
|---|--------|----------|
| D1 | 任务模型 | 统一异步 + 单任务可选同步 |
| D2 | Incident 信息 | 进 LLM 分析输入 + 报告展示 |
| D3 | Excel 适配 | 内置模板 + 灵活列映射 |
| D4 | 批量输出物 | JSON 汇总 + 报告文件 |
| D5 | eDo 列结构 | 以用户样例文件为准 |
| D6 | 非缺陷类 | 分析所有关联了 urId 的单子；无单号的跳过并记录 |
| D7 | 完成通知 | 轮询 + 可选回调 |
| D8 | 单耗时量级 | 5-15 分钟/单 |
| D9 | conclusion_mode | force（默认，重算并覆盖）/ reuse（已有结论直接返回），用户明确要求 |
| DR-007 | 防锚定 | 人工结论列不进 LLM，仅报告对照（用户确认） |

## 2. 三场景 → API 映射

### 2.1 场景一：单个故障复盘（研发云集成）
- 同步模式: 继续使用现有 `POST /analyze`（不新增重复端点）。文档标注: 同步阻塞 5-15 分钟/单，网关超时（60-300s）场景不可用，仅限内网直连；推荐异步模式。
- 异步模式: `POST /api/v1/reviews/jobs` body `{"task_ids": ["12345"], "callback_url": "..."}` → 202 + {job_id}
- 结论获取: `GET /api/v1/reviews/jobs/{job_id}`。
- `/analyze`（同步）与 `/reviews`（异步）结论域隔离: 同步端点不写 conclusions 表（不改现有契约）；reuse 只命中经 /reviews 链路产生的结论。文档明示。

### 2.2 场景二：一批故障单集中复盘（Excel）
- `POST /api/v1/reviews/jobs/upload` multipart: `file`（**仅 .xlsx**（m5，openpyxl 不支持 .xls），≤10MB，≤5000 行，≤100 列）+ `batch_name` + 可选 `column_mapping`
- 解析出单号列表（去重保序）；**有效单号 >1000 → 422 拒绝**（与 batch 上限一致）；urId 缺失/非数字行入 skipped_rows。
- upload 不做跨请求幂等去重（每次上传 = 新 job；重复上传由调用方控制）。

### 2.3 场景三：一批 Incident 集中复盘（eDo / 客户自定义格式）
- 同 upload 端点，自动识别文件形态（模板 A/B）。
- 模板 B: `defect-*` sheet 主清单 + `Incident` sheet 元数据；跳过 `明细数据*`、`数据透视表*`、`Sheet\d+`。
- 校验（D6）: 无 urId 行 → skipped_rows（行号+原因）；整文件无有效 urId → 422。

### 2.4 Job options 默认值
`ReviewJobOptions` 显式默认 = 完整复盘: use_llm=True, generate_labels=True, analyze_root_cause=True, analyze_root_cause_deep=True, check_rules=True, generate_report=True。调用方可显式降配；不提供 use_llm=False 默认路径。

### 2.5 异步任务端点族、幂等与终态
- `POST /api/v1/reviews/jobs` — body: task_ids（str 数组，受理层规范化为 int，非数字→400）、conclusion_mode（"force"|"reuse"，默认 force）、options、callback_url、batch_name
- **受理幂等键** = (task_ids 集合, conclusion_mode, options_digest)；进行中同键请求 → 返回既有 job_id + 202。**create-or-get 在单事务内原子完成**（SQLite 同连接），杜绝 TOCTOU。
- `POST /api/v1/reviews/jobs/upload` — 同上 + multipart
- `GET /api/v1/reviews/jobs?status=&page=` — 分页列表（20/页）
- `GET /api/v1/reviews/jobs/{job_id}` — 状态 + 两层进度
- `POST /api/v1/reviews/jobs/{job_id}/cancel`
- `GET /api/v1/reviews/jobs/{job_id}/result`、`GET .../files/{name}`（resolve 校验防穿越）
- 终态: completed / completed_with_errors / failed / cancelled；四终态均触发回调。
- 每单标注 `conclusion_source: "fresh"|"reused"`；不入结论库的空结论单标注 `conclusion_quality: "empty"`。
- 现有 `/analyze`、`/analyze/batch`、`/tasks/{id}/result` 契约不动。

## 3. Excel 解析（内置模板 + 灵活列映射）

新增 `src/api/file_parsers.py`（纯函数 + dataclass），复用 `src/analyzer/duplicate/issue_map.py` 常量。

### 解析健壮性规则（M7 修复）
- 表头定位: 逐行扫描前 5 行，取首个"非空单元格 ≥2 且含 urId 或单号关键词"的行作为表头行（防御标题行/空行偏移）。
- 合并单元格: openpyxl 读取时 `merged_cells` 区域值取左上格填充（eDo 样例无合并表头，防御性支持）。
- urId 规范化: 单元格值 → str.strip() → `pd.to_numeric(errors="coerce")` → int；NaN/失败行入 skipped_rows（原因="urId 无效"），**不抛异常**。
- 数字/文本混列: 禁止依赖 pandas 列 dtype 推断（读入时整列按原始值处理，逐单元格转换）。

### 模板 A/B 探测顺序
- 先探测模板 B（eDo）: 任意 sheet 同时含 `urId` 与 `Issue No` 列 → 模板 B（防模板 A 模糊关键词误命中多列 eDo 表）。
- 未命中 → 模板 A: 沿用 `excel_reader._find_id_column` 模糊匹配，任一 sheet 命中即可。

### 模板 B 列映射
- 必需: urId；元数据: Issue No/Title/Request Type/Classification/Status/linkFeatureDescription；其余列透传报告。
- 灵活兜底: 模板列缺失 → 关键词词典 → 仍失败且调用方给了 column_mapping → 显式映射。

### 防锚定（DR-007 已确认）
人工结论列（泄漏原因/改进措施/有效预防措施）不进 LLM 输入，仅透传报告展示（标注"来自复盘文件"）。Incident 客观信息进 LLM 输入。

## 4. 异步任务基础设施

### 4.1 执行模型（C3/M3/M5 修复）
- **Worker-pool 语义**: 每个 job 受理后创建 `asyncio.Queue[task_id]`；N 个 worker task（N = job_max_concurrency，默认 10）循环 `queue.get()`；**全局 `asyncio.Semaphore(job_max_concurrency)`** 跨 job 限流 LLM 资源。worker 取到单后先查取消标志，`async with semaphore`（获取后**复查一次取消标志**，m6 修复竞态窗口），再 `await pipeline.run_single(...)`。
- **每 job 独立 AnalysisPipeline 实例**（不同 PipelineConfig 必须隔离 provider 状态）；**惰性创建**（worker 首次领取任务时创建，m13——防大量 pending job 累积实例）；job 结束/取消后关闭；lifespan shutdown 统一 close 全部活跃实例。
- **cancel 三类状态归属**: 在途单（run_single 执行中）→ 跑完按正常结果处理；已领取未启动（worker 已 get 未执行）→ 置 skipped；未领取（仍在 queue）→ 置 skipped。job 终态 = cancelled。
- 复用 `run_single`（不用 run_batch——一次性 gather 无法取消）。

### 4.2 持久化
- `src/api/job_store.py`：SQLite（`data/jobs.db`，WAL + busy_timeout，单连接+RLock，模式参照 CacheManager；**启动时 mkdir(parents=True)**——data/ 被 .gitignore 排除，新部署目录不存在）。RLock 临界区内禁止 JSON 反序列化等重操作（m15）。
- 表: `jobs(job_id, idempotency_key, status, total, done, options_json, options_digest, conclusion_mode, callback_url, callback_state, batch_name, created_at, updated_at)` + `job_tasks(job_id, task_id, status, result_summary, error, conclusion_source, updated_at)` + `conclusions(task_id, ...)`（§4.7）。
- **幂等键落地（M1r 修复）**: `idempotency_key = sha256(sorted(unique task_ids) 经 canonical JSON(sort_keys, ensure_ascii=False) → 再拼接 conclusion_mode + options_digest → sha256)`（canonical 参数与 §4.7 options_digest 对齐）；**部分唯一索引** `CREATE UNIQUE INDEX uq_jobs_idem ON jobs(idempotency_key) WHERE status IN ('pending','running')`——create-or-get 的原子性由唯一索引保证（INSERT 冲突即查回既有 job）。
- task_id 一律 INTEGER（受理层 str→int 规范化）。
- **受理事务内预插全部 job_tasks 行（status=pending）**（m1 修复——恢复逻辑依赖完整单列表枚举）。每单完成即更新对应行。

### 4.3 服务重启恢复（M8 修复）
lifespan 启动时执行顺序固定为：**抢锁（§10）→ enable_job_worker 判定 → 恢复**（恢复仅由租约持有者单点执行；恢复动作幂等、无删除副作用）。恢复规则:
1. `pending` job → 全部重新入队
2. `running` job → job_tasks 已完成单保留，未完成单重新入队
3. `running` 且 job_tasks 全部终态（崩溃于终态导出前）→ 直接补执行终态导出 + 回调。**终态导出采用临时文件 + os.replace 原子替换**（m8，消除半写状态）
4. 有 `callback_state != 'delivered'` 的终态 job → 重发回调
恢复动作只读 job_tasks / 重置状态 / 补导出，**无删除副作用**。

### 4.4 回调（notifier 模块，独立 `src/api/job_notifier.py`）
- 校验: http(s) + 解析 hostname 后**校验全部解析地址**拒绝私网/环回/链路本地（防 DNS rebinding）；config.yaml 白名单可覆盖。
- 触发: 四终态 POST `{job_id, status, total, done, result_url}`（无明细，防信息外发）；**独立 asyncio task** 执行，不阻塞 job runner 收尾。
- 持久化: jobs.callback_state（pending/delivered/failed/give_up）；2s/4s/8s 指数退避 3 次；**恢复时对未 delivered 的终态 job 重发，累计 5 轮仍失败置 give_up**（m9 收敛，不无限重试）。回调语义 = at-least-once，API 文档标注调用方需幂等处理回调。DNS rebinding 校验-连接间 TOCTOU 为 known limitation（m12，彻底防需 IP 直连，本期不做）。

### 4.5 测试策略
- job_store: 真实 SQLite + tmp_path（db_path 构造注入）。
- job_runner: mock pipeline 注入；**drain() 钩子经 TestClient portal 调用**（同步测试线程内 `client.portal.call(runner.drain)`，或经显式测试端点触发）。
- 路由测试: create_app(enable_job_worker=False) 默认关闭（现有 test_analyze.py 模式兼容）。
- 时序类必测用例（TDD 易低估面）: cancel 竞态（在途/已领取/未领取三态断言）、回调重试中崩溃、恢复三态（pending/running/终态导出窗口）、conclusion_mode force/reuse 与幂等键组合。
- 严禁测试连接真实 data/jobs.db。

### 4.6 限流
- RateLimiter 改**加权计数**: 现整数时间戳列表 → `weight × 5` 整数记账（GET 每次 +1，POST/UPLOAD 每次 +5，阈值 300/60s ≈ 现语义 60 POST/min），remaining 头按 ÷5 取整返回。X-RateLimit-Limit 响应头固定返回等效 POST 配额 60（内部阈值 300，GET 加权），API 文档标注 GET 加权语义（m10）。向后兼容语义（POST 配额不变）。

### 4.7 结论持久化与 conclusion_mode（M1/M2/M6 修复）
- `conclusions(task_id INTEGER PRIMARY KEY, concluded_at, options_digest, result_json)`。
- **options_digest 规范化（m7）**: `sha256(json.dumps(options, sort_keys=True, ensure_ascii=False))`。
- **序列化字段完整清单**: labels, root_causes, deep_root_causes, violations, standard_matches, improvements, code_change_analysis, delphi_review, conclusion_review, image_evidence, cluster_id, report。
- **单条上限 2MB**: 超限降级——剔除 report 正文与 image_evidence，**降级时同步落盘单条 report** 至 `output/jobs/{job_id}/reports/{task_id}.md`（m3 修复悬空窗口）再写 report_path，result_json 加 `"truncated": true`。
- **质量闸（M6）**: run_single 返回后，`error=="" 且 report 非空 且 (root_causes 非空 或 deep_root_causes["deepRootCauses"] 列表非空)`（m2 修复判定细则，asdict 后的 dict 本身恒非空，判定取内部列表；实现时以实际结构为准、测试固化）才写 conclusions；不过闸单在 job 内标 completed + conclusion_quality="empty"，不入库（LLM 静默失败的空结论不得被 reuse 复用）。
- **reuse 命中规则（M1）**: 受理时按请求 options 计算 options_digest；命中条件 = task_id 存在 **且** options_digest 一致。不匹配视为未命中（该单重算），宁重算不误用降配结论。
- 写入: 每单成功后覆盖式写（单版本，对齐用户"覆盖"语义）；force 重算覆盖旧结论。
- reuse 受理流程: 命中单直接置 completed（source=reused，不产生 LLM 调用）；未命中单正常入队。
- 读取: 批量 result_json 反序列化走 `asyncio.to_thread`（防事件循环阻塞）。
- 语义边界（API 文档明示）: 单版本无历史；reuse 返回最近一次完整复盘结论；单据复盘后更新不自动失效结论，由调用方判断 force。

## 5. Incident 信息注入分析链路（C1/C2 修复）

- `run_single(task_id, *, incident_context: dict | None = None)`；PipelineConfig 不加字段。
- **普通/浅层根因链路**: `pipeline.py _analyze_root_cause` 向 segments 追加 `incident` 段（单段遵守 2000 字符截断）。
- **深度根因链路（C1 修复）**: `_analyze_root_cause_deep` 不用 segments——经 `FaultAnalysisInput`（src/analysis/root_cause/models.py）新增可选 `incident_context` 字段传递；`src/analysis/root_cause/prompts.py` 的深度链路 **USER 模板**新增 `{incident_block}` 占位符（ROOT_CAUSE_SYSTEM_PROMPT 静态文本不动）。
- **条件化注入（C2 修复，m4 收敛）**: SYSTEM_PROMPT 与模板静态文本**均不改动**——incident 区块整体（标题行"## 关联 Incident 信息"+ 纪律条款 + 元数据）位于 incident_block **变量值内**（含空行控制，m14），两链路 prompt 均经 format 占位符 `{incident_block}` 注入；context=None 时占位符渲染为空串，**prompt 字节级与现状一致**（零回归固化为单测断言）。注入通道互斥：普通链路仅经 segments（introduce_task_diff 同款）、深度链路仅经 {incident_block} 占位符——**注入唯一性单测断言**（context!=null 时 incident 文本在 prompt 中恰好出现一次，防双通道重复注入）。
- 纪律条款内容: "复盘文件附带关联 Incident 信息（来源标注）；Incident 性质可能为软件缺陷/配置错误/客户补充需求，结论必须区分根因性质，需求类不得臆测为技术缺陷；人工结论列不可作为分析依据"。温度 ≤0.2 既有约束不变。
- 报告: generator.py 新增 Incident 区块（元数据 + 透传人工结论列）。

## 6. 输出物

- job 终态时落盘 `output/jobs/{job_id}/`（数据源=job_store job_tasks + conclusions）:
  - `summary.json`: totals（total/completed/failed/skipped/empty_conclusion）、每单 {task_id, status, conclusion_source, conclusion_quality, labels 摘要, root_causes 摘要, error}、耗时、detected_template
  - `batch_report.html` / `.md`: 新增 BatchReviewReport 模型（**定义于 src/report/models.py**，与现有聚类批量报告 BatchReport 并存、职责不同——m11 注明）+ 渲染模板
  - `batch_summary.xlsx`: 新增导出（每单一行 + 汇总 sheet）
- 终态导出崩溃窗口由恢复逻辑补齐（§4.3.3）。
- `output/jobs/` 可整目录清理（状态在 data/jobs.db）。

## 7. 模块改动清单（v4 补全）

| 模块 | 变更 |
|------|------|
| `src/api/routes/reviews.py` | 新增: jobs 端点族 + upload + files 下载 |
| `src/api/job_store.py` | 新增: SQLite 存储（jobs/job_tasks/conclusions） |
| `src/api/job_runner.py` | 新增: worker-pool 执行器（Queue+Semaphore+cancel 三态）+ 2MB 降级时单条 report 落盘（m3 归属） |
| `src/api/job_notifier.py` | 新增: 回调（SSRF 校验+持久化重试） |
| `src/api/file_parsers.py` | 新增: 模板 A/B 探测解析（复用 issue_map 常量） |
| `src/api/server_models.py` | 修改: ReviewJobOptions/Job 模型 |
| `src/api/middleware.py` | 修改: RateLimiter 加权计数 |
| `src/api/server.py` | 修改: 注册路由 + lifespan 恢复 + worker 启动自检 |
| `src/analyzer/pipeline.py` | 修改: run_single 增 incident_context，两条链路透传 |
| `src/analyzer/reasoning/generator.py` | 修改: prompt 占位符化 incident_block（条件化） |
| `src/analysis/root_cause/models.py` | 修改: FaultAnalysisInput 增 incident_context 字段 |
| `src/analysis/root_cause/prompts.py` | 修改: 深度链路 prompt 增 incident 区块占位符 |
| `src/report/models.py` | 修改: 新增 BatchReviewReport 模型 |
| `src/report/generator.py` | 修改: Incident 区块 + 批量报告渲染 + xlsx 导出 |
| `tests/api/...` `tests/analyzer/...` `tests/analysis/...` | 新增: 镜像结构单测 |

## 8. 风险与缓解

| 风险 | 缓解 |
|------|------|
| prompt 变更影响结论质量 | 条件化注入，context=None 时 prompt 字节级不变；场景三独立分支；VERIFY 对比验证 |
| 长任务服务重启 | SQLite 持久化 + 恢复三态覆盖 + 无删除副作用 |
| 重复触发 LLM 成本 | conclusion_mode 双模式（用户确认）；reuse 命中免 LLM |
| 空结论污染结论库 | 质量闸（§4.7），不过闸不入库 |
| options 降配结论被误用 | options_digest 一致性命中 |
| 回调 SSRF/信息外发 | 全解析地址私网拒绝 + 白名单 + 仅摘要回调 |
| Excel 恶意/异常文件 | 大小/行数/列数上限 + 表头定位 + 合并单元格防御 + to_numeric 逐格转换 |
| 多 worker 误配静默失效 | §10 部署红线 + 启动自检拒绝 |
| 轮询被限流 | 加权计数 GET 折扣 |

## 9. 明确不做（本期范围外）

- 研发云侧按钮/流转环节改造；分布式队列/多实例；修改现有 /analyze 系契约；格式模板运行时注册；跨触发结论历史版本（单版本覆盖）；/reviews/sync 新增；/analyze 同步链路写 conclusions。

## 10. 部署要求（M4/M2r 修复）

- **单进程强制**: `uvicorn src.api.server:app --workers 1`；**--workers N（N>1）与 --reload 禁止**。
- **文件锁租约互斥（M2r 修复，机制保证替代启发式）**: lifespan 启动时对 `data/jobs-worker.lock` 获取独占租约（`fcntl.flock` POSIX / `msvcrt.locking` Windows 双路径）；**抢到租约才 enable job worker**；未抢到（说明另一进程在运行 worker）→ enable_job_worker=False，health 上报 `job_worker_lease: held|released`。uvicorn CLI --workers N 的子进程间无环境特征可检测，文件锁是唯一可靠的跨进程互斥手段。
- 生产启动脚本（scripts/start_api_server.py）默认单进程已验证；文档标注部署红线。
- 长任务正面事实: pipeline 全链路异步（await provider + to_thread 缓存），单事件循环承载数小时任务可行。
- 数据目录: data/ 与 output/ 需存在于部署机（应用启动 mkdir 兜底）；数据目录落盘位置固定不随 CWD 漂移（config 相对路径按项目根解析，与现状一致）。
