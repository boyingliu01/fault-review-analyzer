"""结论复用器：从单记录整体替换为主单结论 + 复审状态。

复用语义（用户裁定）：主单结论已通过 Delphi 复审，从单直接取用相同结论
与复审状态并标记 reused_from 审计，保证重复单复盘结论完全一致。
"""

from __future__ import annotations

import copy
from datetime import datetime
from typing import Any

from src.analyzer.duplicate.detector import RelatedPair  # noqa: TC001


def _reuse_audit(master_rec: dict[str, Any], pair: RelatedPair) -> dict[str, Any]:
    """conclusion_review.reused_from 的审计字段（主单号、来源、证据、时间）。"""
    return {
        "master_urId": master_rec.get("urId") or pair.master_id,
        "source": pair.source,
        "title_sim": pair.title_sim,
        "desc_sim": pair.desc_sim,
        "diff_sim": pair.diff_sim,
        "reused_at": datetime.now().isoformat(timespec="seconds"),
    }


def _merge_deep_root_causes(out: dict[str, Any], master_rec: dict[str, Any]) -> None:
    """主单有深度结论时才带过来（缺省时不写该键，避免凭空多出 None 字段）。"""
    deep = master_rec.get("deep_root_causes")
    if deep:
        out["deep_root_causes"] = copy.deepcopy(deep)


def apply_reused_conclusion(
    slave_rec: dict[str, Any],
    master_rec: dict[str, Any],
    pair: RelatedPair,
) -> dict[str, Any]:
    """把主单结论与复审状态复用到从单，返回新记录（纯函数，不改入参）。

    - root_causes / conclusion_review / deep_root_causes / improvements
      整体取自主单（深拷贝隔离，后续从单操作不串扰主单）；
      improvements 必须跟随结论——否则从单残留旧建议，与复用后
      的结论脱节（如"数据问题→强化代码审查"这类错配残留）
    - conclusion_review.reused_from 记录复用审计（主单号、识别来源、
      相似度证据、复用时间）
    - violations / image_evidence 等从单自身字段零污染
    """
    out = dict(slave_rec)
    out["root_causes"] = copy.deepcopy(master_rec.get("root_causes") or [])
    out["improvements"] = copy.deepcopy(master_rec.get("improvements") or [])
    review = copy.deepcopy(master_rec.get("conclusion_review") or {})
    review["reused_from"] = _reuse_audit(master_rec, pair)
    out["conclusion_review"] = review
    _merge_deep_root_causes(out, master_rec)
    return out
