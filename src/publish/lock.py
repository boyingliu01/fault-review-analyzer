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
from typing import TYPE_CHECKING

from src.publish.template import clean_text

if TYPE_CHECKING:
    from collections.abc import Callable

STALE_SECONDS = 1800
#: 生产锁目录（相对仓库根）：runner 与 `scripts/check_publish_lock_root.py` 共用同一事实源。
DEFAULT_LOCK_DIR = "output/publish-locks"
_BEIJING = timezone(timedelta(hours=8))
_TS_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+08:00")
_LOCK_ID_RE = re.compile(r"[0-9a-f]{32}")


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
        normalized = str(int(task_no))
        self.path = self.root / f"{normalized}.lock"
        lock_id = uuid.uuid4().hex
        # 时间戳格式由 REQ-5 钉为北京时间 +08:00；注入的 clock（测试/调用方）可能是任意时区，
        # 先归一化再落盘，否则自己写出的锁会被 `_inspect` 判成 <unreadable> 永久阻断。
        moment = self._clock().astimezone(_BEIJING)
        payload = json.dumps(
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

        try:
            self.root.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            return LockState(state="error", error=str(e), path=self.path)
        try:
            fd = os.open(
                self.path,
                os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0),
                0o644,
            )
        except FileExistsError:
            return self._inspect(self.path)
        except OSError as e:
            return LockState(state="error", error=str(e), path=self.path)

        self._acquired = True
        self._lock_id = lock_id
        try:
            st_fd: os.stat_result | None = os.fstat(fd)
        except OSError:
            st_fd = None

        error: OSError | None = None
        try:
            written = 0
            while written < len(payload):
                chunk = os.write(fd, payload[written:])
                if chunk <= 0:
                    raise OSError("短写：锁内容未完整落盘")
                written += chunk
            if st_fd is not None and os.fstat(fd).st_size != len(payload):
                raise OSError("锁内容字节数与预期不符")
        except OSError as e:
            error = e
        if st_fd is None:
            # 首次 fstat 失败时重试一次：拿不到 (st_dev, st_ino) 就无法安全自删，
            # 留下的无主锁会把后续运行挡 30 分钟（fail-closed 但需要人工清理）。
            try:
                st_fd = os.fstat(fd)
            except OSError:
                st_fd = None
        try:
            os.close(fd)
        except OSError as e:
            error = error or e

        if error is not None:
            # 自删失败时文件可能仍在，`_released` 不能置位（否则 release() 误报已释放）。
            self._released = self._self_delete(st_fd)
            return LockState(state="error", error=str(error), path=self.path)
        return LockState(state="free", path=self.path)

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
        try:
            data = json.loads(self.path.read_bytes())
        except FileNotFoundError:
            # 文件已被外部删除：本进程确实没有残留，不能报成"锁文件仍在"。
            self._released = True
            return True
        except (OSError, ValueError):
            return False
        if not isinstance(data, dict) or data.get("lock_id") != self._lock_id:
            return False
        try:
            self.path.unlink()
        except OSError:
            return False
        self._released = True
        return True

    def _self_delete(self, st_fd: os.stat_result | None) -> bool:
        """写入失败时只删**自己刚创建的那个文件**；返回"本进程是否已无残留"。"""
        if self.path is None or st_fd is None:
            return False
        try:
            current = self.path.stat()
        except FileNotFoundError:
            return True
        except OSError:
            return False
        if (st_fd.st_dev, st_fd.st_ino) != (current.st_dev, current.st_ino):
            return True
        try:
            self.path.unlink()
        except FileNotFoundError:
            return True
        except OSError:
            return False
        return True

    def _inspect(self, path: Path) -> LockState:
        try:
            raw = path.read_bytes().decode("utf-8", errors="replace")
        except OSError:
            return _invalid("", path)
        try:
            data = json.loads(raw)
        except ValueError:
            return _invalid(raw, path)
        if not isinstance(data, dict):
            return _invalid(raw, path)

        pid = data.get("pid")
        host = data.get("host")
        ts = data.get("ts")
        lock_id = data.get("lock_id")
        if not (isinstance(pid, int) and not isinstance(pid, bool) and pid > 0):
            return _invalid(raw, path)
        if not (isinstance(host, str) and host.strip()):
            return _invalid(raw, path)
        if not (isinstance(ts, str) and _TS_RE.fullmatch(ts)):
            return _invalid(raw, path)
        if not (isinstance(lock_id, str) and _LOCK_ID_RE.fullmatch(lock_id)):
            return _invalid(raw, path)

        try:
            moment = datetime.fromisoformat(ts)
        except ValueError:
            return _invalid(raw, path)

        now = self._clock()
        if now.tzinfo is None:
            # 注入的 clock 返回 naive datetime 时按本机时区解释；直接相减会抛 TypeError，
            # 让"检查已有锁"变成未捕获异常。
            now = now.astimezone()
        age = (now - moment).total_seconds()
        stale = age >= STALE_SECONDS
        holder = ",".join((str(pid), clean_text(host), ts))
        return LockState(state="held", stale=stale, holder=holder, raw=raw, path=path)
