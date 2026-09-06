"""Job worker 文件锁租约（design §10, M2r 修复）。

对 data/jobs-worker.lock 获取独占租约：fcntl.flock（POSIX）/ msvcrt.locking
（Windows）双路径。抢到租约才 enable job worker；未抢到（另一进程在运行
worker）→ 保持 released，health 上报 job_worker_lease: held|released
（S8 lifespan 消费）。机制保证替代 uvicorn --workers 启发式自检。
"""

import sys
from pathlib import Path
from typing import BinaryIO, Final

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl  # type: ignore[import-not-found,unused-ignore]

_LOCK_BYTES: Final = 1
_STATE_RELEASED: Final = "released"
_STATE_HELD: Final = "held"


class WorkerLease:
    """data/jobs-worker.lock 独占租约（跨进程互斥，单实例部署红线兜底）。"""

    def __init__(self, lock_path: Path) -> None:
        self.lock_path = Path(lock_path)
        self._state: str = _STATE_RELEASED
        self._fh: BinaryIO | None = None

    @property
    def state(self) -> str:
        """当前租约状态: held | released（health 上报语义）。"""
        return self._state

    def acquire(self) -> bool:
        """尝试获取独占租约。

        成功返回 True 并置 held；锁被其他进程持有时返回 False（保持 released）。
        同一实例重复 acquire 幂等。
        """
        if self._state == _STATE_HELD:
            return True
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        fh = self.lock_path.open("a+b")
        try:
            fh.seek(0)
            if sys.platform == "win32":
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, _LOCK_BYTES)
            else:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            self._state = _STATE_RELEASED
            return False
        self._fh = fh
        self._state = _STATE_HELD
        return True

    def release(self) -> None:
        """释放租约并关闭句柄（幂等，未持有时调用为空操作）。"""
        if self._fh is None:
            return
        try:
            self._fh.seek(0)
            if sys.platform == "win32":
                msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, _LOCK_BYTES)
            else:
                fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
        finally:
            self._fh.close()
            self._fh = None
            self._state = _STATE_RELEASED
