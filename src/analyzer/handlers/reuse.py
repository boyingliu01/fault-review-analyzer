"""ReuseHandler — 重复单结论复用的唯一实现。

Issue: #13 — Pipeline 拆分重构（Stage E）
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from loguru import logger

from src.analyzer.duplicate.detector import DuplicateDetector, candidate_from_task
from src.analyzer.duplicate.reuser import apply_reused_conclusion

if TYPE_CHECKING:
    from collections.abc import Callable


class ReuseHandler:
    """复盘前的"是不是重复单、能不能直接取主单结论"判定。

    `AnalysisPipeline` 保留的是灰度开关判断（`reuse_related_conclusion` 关掉就整步
    跳过）与四个结果字段的写回；本类负责识别、裁决与复用记录组装。

    缓存管理器以**工厂**注入而不是构造期取实例：调用方（含测试）会在 pipeline 上
    直接替换或清空 `_cache_manager`，构造期取值会把那次替换冻在 handler 里；
    同时缓存只在开启复用时才用得上，不该为它提前打开 SQLite 连接。
    """

    def __init__(
        self,
        cache_manager_factory: Callable[[], Any] | None = None,
    ) -> None:
        self._cache_manager_factory = cache_manager_factory

    def _cache_tasks(self) -> list[dict[str, Any]]:
        """读取缓存任务清单供重复单识别（无缓存或读取失败时空列表降级）。"""
        cache = self._cache_manager_factory() if self._cache_manager_factory else None
        if cache is None:
            return []
        try:
            return list(cache.get_all_tasks() or [])
        except Exception as e:  # noqa: BLE001 缓存清单读不到时整步跳过（可能是未建库/文件锁），重复单识别本就依赖缓存存在
            logger.warning("读取缓存任务清单失败，重复单识别跳过: {}", str(e)[:100])
            return []

    async def try_reuse(
        self,
        task_dict: dict[str, Any],
        *,
        conclusion_provider: Callable[[int], dict[str, Any] | None] | None = None,
        issue_no_provider: Callable[[int], str | None] | None = None,
    ) -> dict[str, Any] | None:
        """识别关联主单，命中 strong 即返回可直接复用的结论记录；否则返回 None。

        三层识别优先级见 DuplicateDetector：issue no 相同（确定性，不比对内容）、
        显式 relationship、内容相似度。主单须已有复盘结论方可作为复用来源；
        borderline 仅记录不自动复用（由批量校正脚本出清单人工确认）。返回 None 时
        调用方照常走根因 LLM。
        """

        def _record(tid: int) -> dict[str, Any] | None:
            if conclusion_provider is None:
                return None
            try:
                return conclusion_provider(tid)
            except Exception as e:  # noqa: BLE001 provider 由调用方注入、异常面不可控；查不到关联结论即无候选
                logger.warning("urId={} 关联结论查询失败: {}", tid, str(e)[:100])
                return None

        def _issue_no(tid: int) -> str:
            if issue_no_provider is None:
                return ""
            try:
                return str(issue_no_provider(tid) or "")
            except Exception as e:  # noqa: BLE001 provider 由调用方注入、异常面不可控；缺 issue no 只关掉第〇层确定性关联
                logger.warning("urId={} issue no 查询失败: {}", tid, str(e)[:100])
                return ""

        task_id = int(task_dict.get("task_id", 0) or 0)
        target = candidate_from_task(task_dict, None, _issue_no(task_id))
        candidates = [
            candidate_from_task(t, _record(tid), _issue_no(tid))
            for t in self._cache_tasks()
            if (tid := int(t.get("task_id", 0) or 0)) != target.task_id
        ]
        pair = DuplicateDetector().find_related(target, candidates)
        if pair is None or pair.verdict != "strong":
            return None
        master_rec = _record(pair.master_id)
        if not master_rec or not master_rec.get("root_causes"):
            # 主单结论缺失（如缓存清理过）：宁可重盘不空转
            return None
        reused = apply_reused_conclusion({}, master_rec, pair)
        logger.info(
            "urId={} 复用关联单 {} 的复盘结论（source={}，跳过根因 LLM 与结论域复审）",
            task_id,
            pair.master_id,
            pair.source,
        )
        return reused
