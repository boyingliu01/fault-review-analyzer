"""ReuseHandler — 重复单结论复用的唯一实现。

Issue: #13 — Pipeline 拆分重构（Stage E）
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, TypeGuard

from loguru import logger

from src.analyzer.duplicate.detector import (
    DuplicateDetector,
    RelatedPair,
    candidate_from_task,
)
from src.analyzer.duplicate.reuser import apply_reused_conclusion

if TYPE_CHECKING:
    from collections.abc import Callable


def _has_conclusion(master_rec: dict[str, Any] | None) -> TypeGuard[dict[str, Any]]:
    """主单是否已有可复用的复盘结论（无记录或无 root_causes 都不算）。"""
    return bool(master_rec and master_rec.get("root_causes"))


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

    def _safe_record(
        self,
        conclusion_provider: Callable[[int], dict[str, Any] | None] | None,
        tid: int,
    ) -> dict[str, Any] | None:
        """查关联结论；provider 缺失或抛异常都当作"没有结论"（即无候选）。"""
        if conclusion_provider is None:
            return None
        try:
            return conclusion_provider(tid)
        except Exception as e:  # noqa: BLE001 provider 由调用方注入、异常面不可控；查不到关联结论即无候选
            logger.warning("urId={} 关联结论查询失败: {}", tid, str(e)[:100])
            return None

    def _safe_issue_no(
        self,
        issue_no_provider: Callable[[int], str | None] | None,
        tid: int,
    ) -> str:
        """查 issue no；provider 缺失或抛异常都返回空串（只关掉第〇层关联）。"""
        if issue_no_provider is None:
            return ""
        try:
            return str(issue_no_provider(tid) or "")
        except Exception as e:  # noqa: BLE001 provider 由调用方注入、异常面不可控；缺 issue no 只关掉第〇层确定性关联
            logger.warning("urId={} issue no 查询失败: {}", tid, str(e)[:100])
            return ""

    def _build_candidates(
        self,
        target: Any,
        conclusion_provider: Callable[[int], dict[str, Any] | None] | None,
        issue_no_provider: Callable[[int], str | None] | None,
    ) -> list[Any]:
        """缓存里的其它单各建一个候选（带各自的结论与 issue no）。"""
        return [
            candidate_from_task(
                t,
                self._safe_record(conclusion_provider, tid),
                self._safe_issue_no(issue_no_provider, tid),
            )
            for t in self._cache_tasks()
            if (tid := int(t.get("task_id", 0) or 0)) != target.task_id
        ]

    def _seek_master(
        self,
        task_dict: dict[str, Any],
        conclusion_provider: Callable[[int], dict[str, Any] | None] | None,
        issue_no_provider: Callable[[int], str | None] | None,
    ) -> tuple[RelatedPair, dict[str, Any]] | None:
        """跑三层识别，只返回"strong 且主单确有复盘结论"的 (pair, 主单记录)。

        主单记录随 pair 一起返回，**不重复调 provider**——两次调用可能得到不同结果
        （缓存可能在中途变），那样 apply_reused_conclusion 用的就不是判定时看到的那份。
        """
        task_id = int(task_dict.get("task_id", 0) or 0)
        target = candidate_from_task(
            task_dict, None, self._safe_issue_no(issue_no_provider, task_id)
        )
        candidates = self._build_candidates(target, conclusion_provider, issue_no_provider)
        pair = DuplicateDetector().find_related(target, candidates)
        if pair is None or pair.verdict != "strong":
            return None
        master_rec = self._safe_record(conclusion_provider, pair.master_id)
        return (pair, master_rec) if _has_conclusion(master_rec) else None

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
        found = self._seek_master(task_dict, conclusion_provider, issue_no_provider)
        if found is None:
            return None
        pair, master_rec = found
        reused = apply_reused_conclusion({}, master_rec, pair)
        logger.info(
            "urId={} 复用关联单 {} 的复盘结论（source={}，跳过根因 LLM 与结论域复审）",
            task_dict.get("task_id", 0),
            pair.master_id,
            pair.source,
        )
        return reused
