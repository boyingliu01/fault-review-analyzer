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


class _Tally:
    """一次重算的计数。"""

    def __init__(self) -> None:
        self.total = 0
        self.changed = 0
        self.dup_before = 0
        self.dup_after = 0
        self.count_before = 0
        self.count_dist: dict[int, int] = {}

    def observe_before(self, old_imps: list[dict]) -> None:
        self.count_before += len(old_imps)
        if has_duplicate(old_imps):
            self.dup_before += 1

    def observe_after(self, new_imps: list[dict]) -> None:
        if has_duplicate(new_imps):
            self.dup_after += 1
        self.count_dist[len(new_imps)] = self.count_dist.get(len(new_imps), 0) + 1


def _write_record(fp: Path, rec: dict, new_imps: list[dict], backup_dir: Path) -> None:
    """备份后覆盖 improvements 并落盘。"""
    shutil.copyfile(fp, backup_dir / fp.name)
    rec["improvements"] = new_imps
    rec["improvements_deduped_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    atomic_write_json(fp, rec)


def _rerun_one(fp: Path, backup_dir: Path, tally: _Tally) -> None:
    """重算一份 progress 的 improvements；有根因才处理。"""
    rec = json.loads(fp.read_text(encoding="utf-8"))
    if not rec.get("root_causes"):
        return
    tally.total += 1

    old_imps = rec.get("improvements") or []
    tally.observe_before(old_imps)

    new_imps = regenerate_improvements(rec)
    tally.observe_after(new_imps)

    if old_imps != new_imps:
        tally.changed += 1
        _write_record(fp, rec, new_imps, backup_dir)


def _print_summary(tally: _Tally, backup_dir: Path) -> None:
    print(f"处理单数: {tally.total}")
    print(f"improvements 有变化: {tally.changed} 单（备份至 {backup_dir.name}）")
    total_after = sum(k * v for k, v in tally.count_dist.items())
    print(f"条数: {tally.count_before} -> {total_after}")
    print(f"单内重复: {tally.dup_before} 单 -> {tally.dup_after} 单")
    print(f"重算后条数分布: {dict(sorted(tally.count_dist.items()))}")


def _require_files() -> list[Path]:
    """progress 文件列表；一个都没有就直接报错退出。"""
    progress_files = sorted(OUT.glob("progress_*.json"))
    if progress_files:
        return progress_files
    print(
        f"[错误] {OUT} 下无 progress_*.json，无法重算 improvements。"
        "请先运行 fetch/分析流程生成数据（见 README『首次运行前置步骤』）。",
        file=sys.stderr,
    )
    raise SystemExit(1)


def main() -> None:
    progress_files = _require_files()
    backup_dir = OUT / f"improvements_dedupe_backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    backup_dir.mkdir(exist_ok=True)

    tally = _Tally()
    for fp in progress_files:
        _rerun_one(fp, backup_dir, tally)

    _print_summary(tally, backup_dir)


if __name__ == "__main__":
    main()
