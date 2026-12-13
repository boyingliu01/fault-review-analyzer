"""S7: Job worker 文件锁租约测试（design §10, REQ-6 AC-6.2 原语）。

data/jobs-worker.lock 独占租约：fcntl.flock（POSIX）/ msvcrt.locking（Windows）
双路径互斥。抢到租约 → state="held"（lifespan 据此 enable job worker）；
未抢到 → state="released"（health 上报 lease 状态，S8 消费）。
"""

from pathlib import Path

from src.api.worker_lease import WorkerLease


class TestWorkerLease:
    """文件锁租约原语测试。"""

    def test_initial_state_is_released(self, tmp_path: Path):
        lease = WorkerLease(tmp_path / "jobs-worker.lock")
        assert lease.state == "released"

    def test_acquire_sets_held(self, tmp_path: Path):
        lease = WorkerLease(tmp_path / "jobs-worker.lock")
        assert lease.acquire() is True
        assert lease.state == "held"
        lease.release()

    def test_second_lease_blocked(self, tmp_path: Path):
        """AC-6.2 原语: 租约独占——持有期间第二个 WorkerLease 无法获得。"""
        path = tmp_path / "jobs-worker.lock"
        first = WorkerLease(path)
        second = WorkerLease(path)

        assert first.acquire() is True
        assert second.acquire() is False
        assert second.state == "released"
        first.release()

    def test_release_allows_reacquire(self, tmp_path: Path):
        """释放后其他 WorkerLease 可重新获得租约。"""
        path = tmp_path / "jobs-worker.lock"
        first = WorkerLease(path)
        second = WorkerLease(path)

        first.acquire()
        first.release()
        assert second.acquire() is True
        assert second.state == "held"
        second.release()

    def test_release_is_idempotent(self, tmp_path: Path):
        lease = WorkerLease(tmp_path / "jobs-worker.lock")
        lease.acquire()
        lease.release()
        lease.release()
        assert lease.state == "released"

    def test_repeated_acquire_same_instance_is_idempotent(self, tmp_path: Path):
        lease = WorkerLease(tmp_path / "jobs-worker.lock")
        assert lease.acquire() is True
        assert lease.acquire() is True
        assert lease.state == "held"
        lease.release()

    def test_creates_missing_parent_directories(self, tmp_path: Path):
        """锁文件父目录不存在时自动创建（对齐 data/ mkdir(parents=True) 约定）。"""
        path = tmp_path / "data" / "jobs-worker.lock"
        lease = WorkerLease(path)

        assert lease.acquire() is True
        assert path.exists()
        lease.release()

    def test_release_returns_to_released_state(self, tmp_path: Path):
        path = tmp_path / "jobs-worker.lock"
        lease = WorkerLease(path)
        lease.acquire()
        lease.release()
        assert lease.state == "released"
        assert not lease._fh  # 句柄已关闭
