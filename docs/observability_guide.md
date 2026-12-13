# 可观测性功能使用指南

本指南覆盖两块：结构化日志（已全链路接线）与性能指标（模块可用但**尚未接入任何产线路径**，
见下文"性能指标收集"开头的现状说明）。

## 结构化日志记录 (Logger)

日志侧只有一个事实源 `src/utils/logger.py`：全仓只有它触碰 loguru 的 handler，也只有
`setup_logging()` 这一个装配入口（`tests/utils/test_logger.py` 用 AST 锁住这两条）。

### 基本使用

```python
from loguru import logger
from src.utils.logger import setup_logging, use_correlation_id

# 装配由进程入口负责（CLI / API 各调一次），业务代码只 import logger 直接用
setup_logging(level="INFO", log_format="console")

# 绑定一次执行的关联 id：块内任意模块的日志都自动带上它
with use_correlation_id() as cid:
    logger.info("Request received", task_id="12345")
    logger.bind(endpoint="/api/tasks", method="GET").info("still the same cid")
```

`logger` 就是 loguru 的全局 logger，不需要 `get_logger("name")` 取——命名信息由 record 的
`name`/`function`/`line` 自动带出。固定字段用 `logger.bind(**fields)`，一次性字段直接当 kwargs
传（两条都会进 `record["extra"]`）。

### correlation_id 的语义

- **绑定用 `with`，不用传参**：cid 存在 contextvar 里，由 loguru 的全局 patcher 注入每条
  record。跨模块零侵入——这是 AC#3（"在所有模块的日志中传递"）的实现方式。
- **已绑定则继承、不重置**：`use_correlation_id()` 不带参数时，若外层已绑定就复用外层值。
  一次 `run_batch` 处理 100 个单仍是同一条链路。要为某个子步骤另起一段，显式传参。
- **未绑定时占位 `-`**：console 格式引用该列，缺字段会让整条日志渲染失败。
- **patcher 在 import 时装**，不挂在 `setup_logging()` 上：装配 handler 属进程入口职责、
  可能根本没被调用（把本仓当库用的脚本、单测直接 import）。挂在装配上就会"绑了字段却无人
  注入"地静默失灵。

生产链路的绑定点（`grep -rn use_correlation_id src/` 的完整答案）：

| 位置 | cid 来源 | 粒度 |
| --- | --- | --- |
| `AnalysisPipeline.run_single` / `run_batch` / `run_clustering` | 自造（或继承外层） | 一次 pipeline 执行 |
| `src/api/job_runner.py::JobRunner.submit` | **直接用 `job_id`** | 一个异步作业 |
| `src/api/middleware.py::logging_middleware` | 自造，回写 `X-Correlation-ID` 头 | 一次 HTTP 请求 |

请求面这层不能省：它是最外层中间件，包住了鉴权/限流的早退分支，所以 401/403/429 的 warning
也归到同一个 id；响应头回写让调用方能引用这个 id 报障。中间件**不采纳**调用方自带的 id——
接受任意输入等于给日志开一个注入口，而跨服务串同一条链路属分布式追踪范畴。

作业侧拿 `job_id` 当 cid 是刻意的取舍：`job_id` 已是该作业的对外标识（状态端点、结果下载 URL
都用它），日志带同一个字符串就能直接和 API 响应 join，不需要对照表。逐单粒度仍由 `task_id`
字段承载。作业提交发生在请求上下文内，`submit()` 显式传 `job_id` 会覆盖当次请求的 id（显式
压过继承，见上）。

### 配置项（必须真被读）

装配由进程入口取配置，三个旋钮都有读者：

| 配置 | env | 默认 | 作用 |
| --- | --- | --- | --- |
| `logging.level` | `LOG_LEVEL` | `INFO` | loguru 级别名 |
| `logging.format` | `LOG_FORMAT` | `console` | `console`（DEV 彩色单行）/ `json`（PROD 每行一条 JSON） |
| `logging.file` | `LOG_FILE` | `null` | 额外的文件 sink，形态与 stderr 一致，10 MB 轮转、保留 7 天 |

取值集合的校验在 `LoggingConfig.validate_format`，`setup_logging()` 自己也会拒绝未知值——
拼错配置不该静默退回默认形态。旧版本的 `format` 是一串裸 loguru 格式串且零读者，已作废。

两个入口取值的写法不同，但同源（`test_section_read_and_whole_tree_read_agree` 锁相等）：
CLI 走 `load_config_or_exit()`，它本来就跑完整校验，直接用校验后的 `AppConfig.logging`；
API 走 `ConfigManager().load_logging_config()`——只取本段、不构造整棵 `AppConfig`，因为
`LLM_TEMPERATURE` 之类的无关脏值不该让一个只为装配日志的调用起不来（服务面的校验口径是
#27 要定的事）。

装配点只有两处：`src/cli/config_entry.py::load_config_or_exit`（CLI）与
`src/api/server.py::main`（API）。`tests/utils/test_logger.py::TestSingleAssemblyPoint` 用 AST
锁住这条约束（并锁住 `setup_logger` / `get_logger` / `StructuredLogger` /
`get_correlation_id` 四个已删符号不得复活）。

### 输出格式

> ⚠️ **样本说明（2026-10-02）**：下面两份样本来自已删除的 `example_observability.py`
> （根目录一次性示例，随 #34 处置）。**形状仍然成立**，但模块名/行号不再对得上，
> 故只作为格式示意。要拿到**当场可复现**的样本，跑：
>
> ```bash
> python -c "from src.utils.logger import setup_logging; from loguru import logger; \
> setup_logging(); logger.info('Request received')"
> ```
>
> 该命令实测输出（2026-10-02）：
> `2026-10-03 12:22:40 | INFO     | - | __main__:<module>:1 - Request received`。
> 注意 correlation_id 位是 `-`——**没有绑定上下文时它就是空的**，绑定后才有值
> （见下面"高级功能"的 `use_log_fields` / `new_correlation_id`）。

**console（DEV）:**
```
2026-09-15 21:32:56 | INFO     | 231bd470ce5b | __main__:<module>:1 - Request received
```
列为：时间 | 级别 | correlation_id | `name:function:line` | 消息。

**json（PROD，loguru 原生 `serialize=True`）:**
```json
{"text": "2026-09-15 21:32:56 | INFO     | 58ac2d41024d | __main__:<module>:1 - machine readable line\n", "record": {"elapsed": {"repr": "0:00:00.016032", "seconds": 0.016032}, "exception": null, "extra": {"task_id": "12345", "correlation_id": "58ac2d41024d"}, "file": {"name": "<string>", "path": "<string>"}, "function": "<module>", "level": {"icon": "ℹ️", "name": "INFO", "no": 20}, "line": 1, "message": "machine readable line", "module": null, "name": "__main__", "process": {"id": 27480, "name": "MainProcess"}, "thread": {"id": 29896, "name": "MainThread"}, "time": {"repr": "2026-09-15 21:32:56.779149+08:00", "timestamp": 1789479176.779149}}}
```
上下文字段在 `record.extra`；`file.path` 是运行机的绝对路径。

异常日志（`logger.exception(...)`）的栈分两处：`record.exception` 只有
`{type, value, traceback: true}`，**完整 traceback 在顶层 `text` 尾部**。采集端要按这个形状取，
不要去找 `record.exception.text`（不存在）。换掉自带序列化器的原因就在这：旧实现把异常压成
`str(exception)`，栈直接丢了。

### 高级功能

```python
from src.utils.logger import use_log_fields, new_correlation_id

# 给一段代码内的所有日志附加字段（同样跨模块生效）
with use_log_fields(task_id="12345", phase="clustering"):
    logger.info("Clustering started")

# 只要一个 id、不绑定（例如把 id 塞进对外响应体）
cid = new_correlation_id()
```

## 性能指标收集 (Metrics) — **已于 #33 删除，本仓库不再提供**

> **裁定（#33，2026-10-02）**：`src/utils/metrics.py` 曾是"实现完整 + 单测齐全 + 产线零调用点"
> 的资产：没有 `/metrics` 端点、没有请求计时、没有任何读者。判据是**近两个迭代内是否真有采集端
> （Prometheus/Grafana 或运维侧拉取作业）落地**——没有，故按该 issue 的 B 案删除
> （模块 + 单测 + `src/utils/__init__.py` 的 re-export + `example_observability.py` 的两个 metrics
> 函数）。
>
> **不要**因为"以后可能会用到"把这段重新加回来：本仓 #12 的 JSON 输出用"以后可能会用到"用了三年。
> 要恢复指标能力，重启条件是**先有采集端**（谁抓、抓去哪、谁看板/告警），再按
> `docs/ROADMAP.md` §0 立一条可判假的实现 issue——届时 `MetricsCollector` 的形态应当由那个采集端
> 的契约决定，而不是照抄这段历史文本。
>
> 本节只保留**仍然有效**的部分：日志侧的 correlation_id 与结构化字段。

字段值直接当 kwargs 传即可（进 `record["extra"]`）；同一段代码内反复使用的字段用
`logger.bind(...)` 或 `use_log_fields(...)`。

### 异步作业的全链路追踪

异步作业靠 `job_id` 当 correlation_id：于是 `GET /api/jobs/{job_id}` 的响应值
和日志里的 `correlation_id` 列是同一个字符串。**这段不依赖任何指标设施**，
`JobRunner.submit` 侧已由 `tests/api/test_job_runner.py -k CorrelationId` 锁住。

## 测试

```bash
pytest tests/utils/test_logger.py -v      # 装配/形态/contextvar 语义/单一装配点结构锁
```

correlation_id 的**生产侧**锁不在 utils 里，而在被接线的模块（跨模块传递只有站在别的模块里
才证明得了）：

```bash
pytest tests/analyzer/test_pipeline_refactored.py -k CorrelationId -v   # pipeline 三个入口绑 + 继承
pytest tests/api/test_job_runner.py -k CorrelationId -v                 # 作业 cid = job_id、并发不串台
```

## 开发规范

- **日志记录原则：**
  - 使用有意义的消息；异常用 `logger.exception(...)`，别把栈压成 `str(e)`
  - correlation_id 在**执行入口**绑定（pipeline 方法 / `JobRunner.submit`），调用点不要手写它
  - 新代码不需要为传日志对象加参数：直接 `from loguru import logger`，字段走上下文
  - 避免在高频代码路径中记录过多调试日志

- **没有指标（Metrics）这一节**：见上文 #33 裁定。要加回指标，先有采集端，
  并同时给出"谁读它"的判据——**不可读的指标等于没有指标**。

