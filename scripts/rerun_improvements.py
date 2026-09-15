"""重算 181 单 improvements（改进措施去重）。

背景：ImprovementRecommender 按 (category, priority) 选模板，不同根因文本
命中同一模板时产生重复措施（93/181 单存在单内重复）。生成层已增加
_merge_duplicate_measures 合并逻辑，本脚本从 progress 中的 root_causes +
violations 离线重算 improvements 并就地更新（走 regenerate_improvements——
与流水线在线生成同一份口径，不在此复现映射逻辑），无需重跑 LLM。

用法:
    python scripts/rerun_improvements.py
"""

import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.analysis.improvement_recommender import regenerate_improvements  # noqa: E402
from src.utils import atomic_write_json  # noqa: E402

OUT = ROOT / "output"


def has_duplicate(imps: list[dict]) -> bool:
    keys = [(i.get("category"), i.get("priority"), i.get("measure")) for i in imps]
    return len(set(keys)) < len(keys)


def main() -> None:
    progress_files = sorted(OUT.glob("progress_*.json"))
    if not progress_files:
        print(
            f"[错误] {OUT} 下无 progress_*.json，无法重算 improvements。"
            "请先运行 fetch/分析流程生成数据（见 README『首次运行前置步骤』）。",
            file=sys.stderr,
        )
        raise SystemExit(1)

    backup_dir = OUT / f"improvements_dedupe_backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    backup_dir.mkdir(exist_ok=True)

    total = 0
    changed = 0
    dup_before = 0
    dup_after = 0
    count_before = 0
    count_dist: dict[int, int] = {}

    for fp in progress_files:
        rec = json.loads(fp.read_text(encoding="utf-8"))
        if not rec.get("root_causes"):
            continue
        total += 1

        old_imps = rec.get("improvements") or []
        count_before += len(old_imps)
        if has_duplicate(old_imps):
            dup_before += 1

        new_imps = regenerate_improvements(rec)
        if has_duplicate(new_imps):
            dup_after += 1

        if old_imps != new_imps:
            changed += 1
            shutil.copyfile(fp, backup_dir / fp.name)
            rec["improvements"] = new_imps
            rec["improvements_deduped_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            atomic_write_json(fp, rec)

        count_dist[len(new_imps)] = count_dist.get(len(new_imps), 0) + 1

    print(f"处理单数: {total}")
    print(f"improvements 有变化: {changed} 单（备份至 {backup_dir.name}）")
    print(f"条数: {count_before} -> {sum(k * v for k, v in count_dist.items())}")
    print(f"单内重复: {dup_before} 单 -> {dup_after} 单")
    print(f"重算后条数分布: {dict(sorted(count_dist.items()))}")


if __name__ == "__main__":
    main()
