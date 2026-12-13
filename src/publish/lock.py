"""单号级互斥锁（AC-9 / AC-16 / AC-23）。

`O_CREAT|O_EXCL` 只覆盖单机；跨机/共享卷由部署阻断（AC-23）。锁内容里的 `lock_id` 是
归属令牌：释放前比对，不一致就不动文件——宁可留一把陈旧锁让人确认，也不删别人的。
"""

from __future__ import annotations

import json
import os
import re
import socket
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, TypeGuard, cast

from src.publish.template import clean_text

if TYPE_CHECKING:
    from collections.abc import Callable

STALE_SECONDS = 1800
#: 生产锁目录（相对仓库根）：runner 与 `scripts/check_publish_lock_root.py` 共用同一事实源。
DEFAULT_LOCK_DIR = "output/publish-locks"
_BEIJING = timezone(timedelta(hours=8))
_TS_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+08:00")
_LOCK_ID_RE = re.compile(r"[0-9a-f]{32}")
_OPEN_FLAGS = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)


@dataclass(frozen=True)
class LockState:
    state: str  # free | held | error
    stale: bool = False
    holder: str = ""
    raw: str = ""
    error: str = ""
    path: Path | None = None


def _invalid(raw: str, path: Path) -> LockState:
    return LockState(state="held", holder="<unreadable>", raw=raw, path=path)


def _fstat_quiet(fd: int) -> os.stat_result | None:
    try:
        return os.fstat(fd)
    except OSError:
        return None


def _close_quiet(fd: int) -> OSError | None:
    try:
        os.close(fd)
    except OSError as e:
        return e
    return None


def _write_all(fd: int, payload: bytes) -> None:
    written = 0
    while written < len(payload):
        chunk = os.write(fd, payload[written:])
        if chunk <= 0:
            raise OSError("短写：锁内容未完整落盘")
        written += chunk


def _unlink_quiet(path: Path) -> bool:
    """删文件：不存在算成功（已无残留），其他 OSError 算失败。"""
    try:
        path.unlink()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return True


def _still_ours(path: Path, expected: os.stat_result) -> bool | None:
    """文件是否仍是 `expected` 那一个；None = 判断不了（stat 失败）。"""
    try:
        current = path.stat()
    except FileNotFoundError:
        return False
    except OSError:
        return None
    return (expected.st_dev, expected.st_ino) == (current.st_dev, current.st_ino)


def _lock_id_of(raw: bytes) -> object:
    """从锁内容里取 lock_id；内容不是合法 JSON 对象时返回 None。"""
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    return data.get("lock_id") if isinstance(data, dict) else None


def _valid_pid(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _valid_host(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and bool(value.strip())


def _valid_ts(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and _TS_RE.fullmatch(value) is not None


def _valid_lock_id(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and _LOCK_ID_RE.fullmatch(value) is not None


def _fields_ok(pid: object, host: object, ts: object, lock_id: object) -> bool:
    return all((_valid_pid(pid), _valid_host(host), _valid_ts(ts), _valid_lock_id(lock_id)))


def _parsed_fields(raw: str) -> tuple[int, str, str, str] | None:
    """解析并校验锁内容；任一项不合格返回 None（调用方统一判 <unreadable>）。"""
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    pid, host, ts, lock_id = (data.get(key) for key in ("pid", "host", "ts", "lock_id"))
    if not _fields_ok(pid, host, ts, lock_id):
        return None
    return cast("tuple[int, str, str, str]", (pid, host, ts, lock_id))


def _moment_or_none(ts: str) -> datetime | None:
    try:
        return datetime.fromisoformat(ts)
    except ValueError:
        return None


class TaskLock:
    def __init__(self, lock_root: Path, *, clock: Callable[[], datetime] | None = None) -> None:
        self.root = Path(lock_root)
        self._clock = clock if clock is not None else (lambda: datetime.now(_BEIJING))
        self.path: Path | None = None
        self._lock_id = ""
        self._acquired = False
        self._keep = False
        self._released = False

    def acquire(self, task_no: str) -> LockState:
        if self._acquired and not self._released:
            # 同一实例重复 acquire 而未释放：保留原锁状态，否则会把已持有的锁变成无主文件。
            return LockState(state="error", error="lock instance already acquired", path=self.path)
        self._acquired = False
        self._released = False
        self._keep = False
        self._lock_id = ""
        path = self.root / f"{str(int(task_no))}.lock"
        self.path = path
        try:
            self.root.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            return LockState(state="error", error=str(e), path=path)
        return self._establish(path, uuid.uuid4().hex)

    def _establish(self, path: Path, lock_id: str) -> LockState:
        """创建锁文件并写入内容；已存在的锁交给 `_inspect` 判定。"""
        # 先算好内容再开文件：clock 抛异常时不留空文件（与重构前顺序一致）。
        payload = self._payload_bytes(lock_id)
        try:
            fd = os.open(path, _OPEN_FLAGS, 0o644)
        except FileExistsError:
            return self._inspect(path)
        except OSError as e:
            return LockState(state="error", error=str(e), path=path)

        self._acquired = True
        self._lock_id = lock_id
        st_fd, error = self._persist(fd, payload)
        if error is None:
            return LockState(state="free", path=path)
        # 自删失败时文件可能仍在，`_released` 不能置位（否则 release() 误报已释放）。
        self._released = self._self_delete(path, st_fd)
        return LockState(state="error", error=str(error), path=path)

    def _persist(self, fd: int, payload: bytes) -> tuple[os.stat_result | None, OSError | None]:
        """写入锁内容并关闭 fd：返回 (用于自删的 stat, 首个错误)。

        fd 必须无条件关闭——Windows 上开着句柄时 unlink 会 WinError 32，自删静默失败
        会把锁文件留成 30 分钟的阻断。
        """
        st_fd = _fstat_quiet(fd)
        error = self._write_locked(fd, payload, st_fd)
        if st_fd is None:
            # 首次 fstat 失败时重试一次：拿不到 (st_dev, st_ino) 就无法安全自删，
            # 留下的无主锁会把后续运行挡 30 分钟（fail-closed 但需要人工清理）。
            st_fd = _fstat_quiet(fd)
        close_error = _close_quiet(fd)
        return st_fd, error or close_error

    def _payload_bytes(self, lock_id: str) -> bytes:
        # 时间戳格式由 REQ-5 钉为北京时间 +08:00；注入的 clock（测试/调用方）可能是任意时区，
        # 先归一化再落盘，否则自己写出的锁会被 `_inspect` 判成 <unreadable> 永久阻断。
        moment = self._clock().astimezone(_BEIJING)
        return json.dumps(
            {
                "pid": os.getpid(),
                "host": socket.gethostname(),
                "ts": moment.isoformat(timespec="seconds"),
                "lock_id": lock_id,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")

    @staticmethod
    def _write_locked(fd: int, payload: bytes, st_fd: os.stat_result | None) -> OSError | None:
        """把 payload 写满 fd 并核对字节数；失败返回那次 OSError（调用方负责自删）。"""
        try:
            _write_all(fd, payload)
            if st_fd is not None and os.fstat(fd).st_size != len(payload):
                raise OSError("锁内容字节数与预期不符")
        except OSError as e:
            return e
        return None

    def keep(self) -> None:
        """保留锁作为持久阻断（`release()` 不再 unlink）。"""
        self._keep = True

    def release(self) -> bool:
        """幂等释放；_keep、非本进程锁、不可读内容都不删。

        返回 `False` = **本进程持有的锁文件仍在**（读不出内容/归属不符/unlink 失败）：
        调用方必须据此告警或判错，不能把"没删掉"报成"已释放"。`_released` 只在确实
        无需再删时置位，unlink 失败后仍可重试。
        """
        if self._released or not self._acquired:
            return True
        if self._keep or self.path is None:
            self._released = True
            return True
        self._released = self._unlink_if_owned()
        return self._released

    def _unlink_if_owned(self) -> bool:
        """归属校验后删除锁文件；返回"本进程是否已无残留"。"""
        path = self.path
        if path is None:
            return True
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            # 文件已被外部删除：本进程确实没有残留，不能报成"锁文件仍在"。
            return True
        except OSError:
            return False
        if _lock_id_of(raw) != self._lock_id:
            return False
        return _unlink_quiet(path)

    @staticmethod
    def _self_delete(path: Path, st_fd: os.stat_result | None) -> bool:
        """写入失败时只删**自己刚创建的那个文件**；返回"本进程是否已无残留"。"""
        if st_fd is None:
            return False
        ours = _still_ours(path, st_fd)
        if ours is None:
            return False
        if not ours:
            return True
        return _unlink_quiet(path)

    def _inspect(self, path: Path) -> LockState:
        try:
            raw = path.read_bytes().decode("utf-8", errors="replace")
        except OSError:
            return _invalid("", path)
        fields = _parsed_fields(raw)
        if fields is None:
            return _invalid(raw, path)
        pid, host, ts, _lock_id = fields
        moment = _moment_or_none(ts)
        if moment is None:
            return _invalid(raw, path)
        age = (self._now() - moment).total_seconds()
        holder = ",".join((str(pid), clean_text(host), ts))
        return LockState(
            state="held", stale=age >= STALE_SECONDS, holder=holder, raw=raw, path=path
        )

    def _now(self) -> datetime:
        now = self._clock()
        if now.tzinfo is not None:
            return now
        # 注入的 clock 返回 naive datetime 时按本机时区解释；直接相减会抛 TypeError，
        # 让"检查已有锁"变成未捕获异常。
        return now.astimezone()
