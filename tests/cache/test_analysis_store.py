"""CacheManager.analysis 表存取测试（#67 方案 A，design.md §2）。

锁的行为契约：
- save/load roundtrip；TTL 同 save_task
- 惰性过期：过期行在 load 时被删并返回 None（与 get_task 同模式）
- 生命周期强绑定：invalidate 双表联动；cleanup_expired 的孤儿 GC
  （analysis.task_id NOT IN cache ⇒ 删）
- 参数校验：task_id 正 int、analysis 必须 dict（写侧 bug 当场炸，不静默入库）
- 构造无删除副作用（11955497 纪律，间接由"建表后立刻 load 返回 None"覆盖）
"""

from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING

import pytest

from src.cache.manager import CacheManager

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "cache.db"


@pytest.fixture
def manager(db_path: Path):
    with CacheManager(db_path=db_path, ttl=3600) as m:
        yield m


ANALYSIS = {
    "labels": [{"name": "系统稳定性", "confidence": 0.85}],
    "root_causes": [{"description": "未检查空值", "confidence": 0.9}],
    "improvements": [{"action": "补空值校验"}],
}


class TestAnalysisRoundtrip:
    def test_save_then_load_returns_payload(self, manager: CacheManager) -> None:
        manager.save_task(50001, {"task_id": 50001, "title": "t"})
        manager.save_analysis(50001, ANALYSIS)
        assert manager.load_analysis(50001) == ANALYSIS

    def test_load_missing_returns_none(self, manager: CacheManager) -> None:
        assert manager.load_analysis(404) is None

    def test_overwrite_keeps_single_row(self, manager: CacheManager) -> None:
        manager.save_task(50001, {"task_id": 50001})
        manager.save_analysis(50001, ANALYSIS)
        updated = {**ANALYSIS, "labels": [{"name": "新标签"}]}
        manager.save_analysis(50001, updated)
        assert manager.load_analysis(50001) == updated


class TestLazyExpiry:
    def test_expired_row_deleted_and_returns_none(self, db_path: Path) -> None:
        with CacheManager(db_path=db_path, ttl=-1) as manager:
            manager.save_task(50001, {"task_id": 50001})
            manager.save_analysis(50001, ANALYSIS)
            assert manager.load_analysis(50001) is None
            # 行已被惰性删除（不是留着下次再判）
            with sqlite3.connect(db_path) as conn:
                count = conn.execute(
                    "SELECT COUNT(*) FROM analysis WHERE task_id = 50001"
                ).fetchone()[0]
            assert count == 0


class TestLifecycleBinding:
    """分析行的存在以对应工单行的存在为前提（design.md §2.2，回应 R1-C CI-01）。"""

    def test_invalidate_removes_both_tables(self, manager: CacheManager) -> None:
        manager.save_task(50001, {"task_id": 50001})
        manager.save_analysis(50001, ANALYSIS)
        manager.invalidate(50001)
        assert manager.get_task(50001) is None
        assert manager.load_analysis(50001) is None

    def test_invalidate_all_clears_both_tables(self, manager: CacheManager) -> None:
        for tid in (1, 2):
            manager.save_task(tid, {"task_id": tid})
            manager.save_analysis(tid, ANALYSIS)
        manager.invalidate_all()
        assert manager.load_analysis(1) is None
        assert manager.load_analysis(2) is None

    def test_cleanup_expired_collects_orphan_analysis(self, manager: CacheManager) -> None:
        # 工单在、分析在 ⇒ 存活
        manager.save_task(50001, {"task_id": 50001})
        manager.save_analysis(50001, ANALYSIS)
        # 工单不在、分析在 ⇒ 孤儿，GC 删
        manager.save_analysis(50002, ANALYSIS)
        manager.cleanup_expired()
        assert manager.load_analysis(50001) == ANALYSIS
        assert manager.load_analysis(50002) is None


class TestParamValidation:
    @pytest.mark.parametrize("bad_task_id", [0, -1, "50001", None])
    def test_save_analysis_rejects_bad_task_id(
        self, manager: CacheManager, bad_task_id: object
    ) -> None:
        with pytest.raises(TypeError):
            manager.save_analysis(bad_task_id, ANALYSIS)  # type: ignore[arg-type]

    def test_save_analysis_rejects_non_dict(self, manager: CacheManager) -> None:
        with pytest.raises(TypeError):
            manager.save_analysis(50001, ["not", "a", "dict"])  # type: ignore[arg-type]

    def test_save_task_unchanged_by_validation(self, manager: CacheManager) -> None:
        # 原始工单写入面不受新校验影响（回归锁）
        manager.save_task(50001, {"task_id": 50001})
        assert manager.get_task(50001) == {"task_id": 50001}
