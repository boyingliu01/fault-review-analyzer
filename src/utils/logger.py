"""结构化日志装配与全链路 correlation_id —— 日志侧的唯一事实源。

Issue: #12 — 结构化日志完善（JSON 输出 + correlation ID）

取证结论（本模块为何被重写成这样）：JSON 输出、`StructuredLogger`、`get_correlation_id`
早就写好、也配了单测，但**生产面一处没接**：唯一的装配点 `src/api/server.py::main` 从不传
`json_format`（于是 JSON 形态从未生效），`correlation_id` 在 `src/` 与 `scripts/` 的产线代码里
零使用，`AppConfig.logging`（level/format/file）零读者。所以 #12 缺的不是能力，是接线与"只留
一条通路"。本模块因此收敛为三条判据：

1. **单一装配入口** `setup_logging()`：旧 `setup_logger()` 删除。两个装配函数并存，等于
   "日志格式由谁定"有两种答案（#13 的教训）。
2. **correlation_id 走 contextvar + loguru 全局 patcher**，不沿调用链传 logger 对象：后者要给
   每个函数加参数（与刚收口的"pipeline 只留编排"相冲），前者让任意模块的裸 `logger.info(...)`
   自动带上同一个 id，跨模块零侵入。patcher 由本模块 import 时装好（不挂在 `setup_logging()`
   上）——否则"没走进程入口就直接用库"的路径会绑了字段却无人注入，静默失灵。
3. **不再提供 `StructuredLogger` / `get_logger`**：loguru 的 `logger.bind(**fields)` 就是同一件事，
   且实测调用点 kwargs 也会进 `record["extra"]`（loguru 0.7 行为，`TestFieldRouting` 锁住）。
   留两套写法只会让字段名在两处漂移。

JSON 形态改用 loguru 原生 `serialize=True`，不再自带序列化器：旧序列化器把异常压成
`str(exception)`（丢 traceback），原生序列化输出完整 record（含 backtrace、调用者、extra 全量）。
"""

from __future__ import annotations

import sys
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

from loguru import logger

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from loguru import Record

# --- 日志上下文字段（correlation_id 等）的传递 --------------------------------

#: 上下文缺位时的占位值：console 格式引用该字段，不留空列
NO_CONTEXT: Final = "-"

#: 空字段的默认值。必须是不可变映射：`ContextVar` 的 default 跨任务共享，
#: 可变的 `{}` 一旦被就地改写就会污染所有上下文。
_EMPTY_FIELDS: Final[Mapping[str, str]] = MappingProxyType({})

_log_fields: ContextVar[Mapping[str, str]] = ContextVar("log_fields", default=_EMPTY_FIELDS)


def new_correlation_id() -> str:
    """一次执行的关联 id。

    取 uuid4 的前 12 个十六进制字符（48 bit）：它只需在单次运行内唯一，而日志里的这个字段
    要人眼可读、能整段 grep —— 完整 UUID 的 36 字符会把 console 一行挤满。
    """
    return uuid.uuid4().hex[:12]


def current_correlation_id() -> str | None:
    """当前上下文的 correlation_id；未绑定返回 None。

    不自动生成：一次 `run_batch` 里自动生成会把一个逻辑执行打散成多段 id。
    """
    return _log_fields.get().get("correlation_id")


@contextmanager
def use_log_fields(**fields: str) -> Iterator[None]:
    """在 with 块内给所有日志附加字段，退出时按 contextvar token 精确还原。

    asyncio 在创建任务时复制上下文，因此并发 worker / 并发 HTTP 作业互不污染；
    与外层同名的字段在块内被覆盖，退出后恢复。
    """
    merged = {**_log_fields.get(), **fields}
    token = _log_fields.set(merged)
    try:
        yield
    finally:
        _log_fields.reset(token)


@contextmanager
def use_correlation_id(correlation_id: str | None = None) -> Iterator[str]:
    """绑定一次执行的 correlation_id，块内所有模块的日志都带上它；返回生效的 id。

    **已绑定则继承不重置**——这是"一次批量执行仍能用一个 id 串联"的前提：外层绑过，
    内层再各自新建就会把链路切断。要为某个子步骤另起一段的，显式传参即可。
    """
    cid = correlation_id or current_correlation_id() or new_correlation_id()
    with use_log_fields(correlation_id=cid):
        yield cid


def _inject_log_fields(record: Record) -> None:
    """loguru patcher：把上下文字段补进 ``record["extra"]``。

    用 ``setdefault`` 而不是 ``update``：调用点显式写的字段（``logger.bind(...)`` 或
    ``logger.info(msg, correlation_id=...)`` 的 kwargs）在 patcher 之前就已进入 extra
    （loguru `_log` 中 kwargs→extra 的合并早于 patcher 调用），显式意图必须压过上下文默认值。
    """
    for key, value in _log_fields.get().items():
        record["extra"].setdefault(key, value)
    record["extra"].setdefault("correlation_id", NO_CONTEXT)


# patcher 在 **import 时** 装好，而不是等 `setup_logging()`：`use_correlation_id()` 承诺的是
# "块内所有模块的日志都带上它"，而装配 handler 属进程入口的职责、可能根本没被调用（把本仓当
# 库用的脚本、单测直接 import 的路径）。把承诺挂在装配上就会静默失灵——绑了字段、没人注入。
logger.configure(patcher=_inject_log_fields)


# --- 输出形态（DEV console 彩色 / PROD JSON） --------------------------------

CONSOLE: Final = "console"
JSON: Final = "json"

_CONSOLE_FORMAT: Final = (
    "<green>{time:YYYY-MM-DD HH:mm:ss}</green> | "
    "<level>{level: <8}</level> | "
    "<magenta>{extra[correlation_id]}</magenta> | "
    "<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> - "
    "<level>{message}</level>"
)


def _write_to_current_stderr(message: object) -> None:
    """写进**写入时**的 `sys.stderr`，而不是装配时的哪一个。

    `logger.add(sys.stderr, ...)` 把 sink 绑死在调用那一刻的流对象上。任何后续换掉或关掉
    `sys.stderr` 的人（重定向日志的库用户、每次测试换一对捕获流的 pytest）都会让这个 handler
    撞在已关闭的流上，loguru 于是把整段「Logging error」traceback 打进当时的 stderr ——
    实测会污染 CLI 的 fail-closed 清单输出（#14 全量回归抓到，`config_entry.py` 在校验失败时
    尚未装配日志，那条 warning 就用了别人留下的死 handler）。改成运行时取流，handler 就对
    流的生死免疫。
    """
    sys.stderr.write(str(message))


def setup_logging(
    *,
    level: str = "INFO",
    log_format: str = CONSOLE,
    log_file: str | None = None,
) -> None:
    """装配全局 loguru：级别 + DEV/PROD 形态 + 可选文件落盘。

    幂等：先 `remove()` 再装，重复调用（多入口、测试）不会叠加 handler。

    Args:
        level: loguru 级别名（DEBUG/INFO/WARNING/ERROR/CRITICAL）。
        log_format: `console`（彩色单行，含 correlation_id 列）或 `json`（每行一条 JSON）。
            取值集合与 `LoggingConfig.format` 一致——配置项必须真被读，这是 M5-3 的口径。
        log_file: 额外的文件 sink；形态与 stderr 一致，10 MB 轮转、保留 7 天。

    Raises:
        ValueError: `log_format` 不在取值集合内（拼错配置不该静默退回默认形态）。
    """
    if log_format not in (CONSOLE, JSON):
        raise ValueError(f"未知 log_format: {log_format!r}（可选 {CONSOLE} / {JSON}）")

    serialize = log_format == JSON

    logger.remove()
    # 只装 handler，不碰 patcher：字段注入在模块 import 时就装好了（见 `_inject_log_fields`
    # 处注释），`remove()` 不动 core 配置，因此这里重复 configure 只会造出第二个装配点。

    logger.add(
        _write_to_current_stderr,
        level=level,
        format=_CONSOLE_FORMAT,
        colorize=not serialize,
        serialize=serialize,
    )

    if log_file:
        logger.add(
            log_file,
            level=level,
            format=_CONSOLE_FORMAT,
            colorize=False,
            serialize=serialize,
            rotation="10 MB",
            retention="7 days",
            encoding="utf-8",
        )
