"""Sprint BUILD 验证：对 batch-20261013 真实单据重算 improvements（AC1/AC2/AC4）。

只读真实 review_*.json，调用 worktree 内 src 的 regenerate_improvements，
对比"持久化的旧类目"与"重算新类目"，并断言 AC1（12028333）与粒度（12039738）。
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

WT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WT))

from src.analysis.improvement_recommender import regenerate_improvements  # noqa: E402

BATCH = Path("D:/Study/LLM/Bug聚类分析/output/batch-20261013")

REC_KEYS = (
    "root_causes",
    "violations",
    "standard_matches",
    "labels",
    "sql_change_summary",
    "actionable_improvements",
)


def load(tid: str) -> dict:
    p = BATCH / tid / f"review_{tid}.json"
    return json.loads(p.read_text(encoding="utf-8"))


def rec_of(doc: dict) -> dict:
    return {k: doc.get(k) for k in REC_KEYS if k in doc}


def old_categories(doc: dict) -> list[str]:
    return [i.get("category", "?") for i in (doc.get("improvements") or [])]


def new_improvements(doc: dict) -> list[dict]:
    return regenerate_improvements(rec_of(doc))


def main() -> int:
    tickets = sorted(p.name for p in BATCH.iterdir() if p.is_dir())
    old_all: Counter = Counter()
    new_all: Counter = Counter()
    print(f"{'单号':<10} {'旧类目':<34} {'新类目':<34}")
    print("-" * 80)
    for tid in tickets:
        doc = load(tid)
        old = sorted(set(old_categories(doc)))
        new = sorted({i["category"] for i in new_improvements(doc)})
        old_all.update(old)
        new_all.update(new)
        print(f"{tid:<10} {','.join(old):<34} {','.join(new):<34}")

    print("\n=== 类目分布（旧 → 新）===")
    keys = sorted(set(old_all) | set(new_all))
    for k in keys:
        print(f"  {k:<16} {old_all.get(k, 0)} → {new_all.get(k, 0)}")

    # ---- AC1: 12028333 ----
    doc = load("12028333")
    imps = new_improvements(doc)
    assert imps, "12028333 重算为空"
    cats = {i["category"] for i in imps}
    measures = " ".join(i["measure"] for i in imps)
    rule_ids = {r for i in imps for r in i.get("rule_ids", [])}
    assert cats == {"性能/数据库类"}, f"AC1 类目失败: {cats}"
    assert "索引" in measures, f"AC1 措施未含索引: {measures}"
    assert "需求评审" not in measures, f"AC1 仍出现需求评审: {measures}"
    assert {"DB-00007", "J000112", "DB-00008"} <= rule_ids, f"AC1 rule_ids 缺: {rule_ids}"
    print("\n[AC1] 12028333 ✓ 类目=性能/数据库类, 措施含索引, 无需求评审, rule_ids 齐备")

    # ---- AC4/粒度: 12039738 ----
    doc = load("12039738")
    cats = {i["category"] for i in new_improvements(doc)}
    assert len(cats) >= 2, f"12039738 粒度丢失: {cats}"
    print(f"[AC4] 12039738 ✓ 多因粒度保留: {sorted(cats)}")

    # ---- AC2: 需求类不再误配（旧有需求类，新应无/显著下降）----
    print(f"[AC2] 需求类计数: {old_all.get('需求类', 0)} → {new_all.get('需求类', 0)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
