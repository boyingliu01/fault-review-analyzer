"""改进建议存量一致性重算（improvements 脱节修复，fix/improvement-reuse-consistency）。

背景：结论复用 / 复审撤销 / 重建曾只更新 root_causes 而不更新 improvements，
导致改进建议引用已不存在的根因（如复用从单残留"数据问题→强化代码审查"
旧建议，与复用后的"设计遗漏/测试遗漏"结论脱节）。reuser.apply_reused_conclusion
与 rerun_conclusions 已补齐增量链路；本脚本一次性校正存量。

行为契约（tests/scripts/test_regenerate_improvements.py 锁定）：
1. 重算口径：每单 improvements = regenerate_improvements(rec)（与流水线在线生成
   同一份实现；"证据不足"根因不参与映射），
   建议引用的根因始终 ⊆ 当前 cause_type 集合
2. 幂等：重算结果与现值相同（JSON 等价）→ 跳过不写，重跑零变更
3. 备份：写回前先复制原文件到 improvements_regen_backup_<ts>/
4. 原子写：tmp + replace，中断不留半截 JSON
5. --dry-run：只输出差异摘要，不写任何文件

用法:
    python scripts/regenerate_improvements.py                 # 实跑（默认 output/）
    python scripts/regenerate_improvements.py --dry-run       # 只看不改
    python scripts/regenerate_improvements.py --out-dir X     # 指定数据目录
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.analysis.improvement_recommender import regenerate_improvements

ROOT = Path(__file__).parent.parent
OUT_DIR = ROOT / "output"


def _measures(rec: dict[str, Any]) -> list[str]:
    """单内措施文本列表（保持顺序，用于差异对比展示）。"""
    return [str(i.get("measure", "")) for i in rec.get("improvements") or []]


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="改进建议存量一致性重算")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=OUT_DIR,
        help="progress_*.json 所在目录（默认 output/；可指向 worktree 数据副本）",
    )
    parser.add_argument("--dry-run", action="store_true", help="只输出差异，不写回")
    return parser


def _write_back(fp: Path, rec: dict[str, Any], backup_dir: Path) -> None:
    """备份原文后原子写回（中断不留半截 JSON）。"""
    shutil.copy2(fp, backup_dir / fp.name)
    tmp = fp.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(fp)


@dataclass
class RegenRun:
    """一次批处理的累计状态（统计 + 措施覆盖计数 + 变更样例）。"""

    dry_run: bool
    backup_dir: Path | None
    stats: dict[str, int] = field(
        default_factory=lambda: {
            "total": 0,
            "updated": 0,
            "skipped": 0,
            "cleared": 0,
            "failed": 0,
        }
    )
    measure_before: Counter[str] = field(default_factory=Counter)
    measure_after: Counter[str] = field(default_factory=Counter)
    changed_samples: list[str] = field(default_factory=list)


def _load_record(fp: Path) -> dict[str, Any] | None:
    """读单个 progress 记录；损坏返回 None（不阻断批量）。"""
    try:
        data: dict[str, Any] = json.loads(fp.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001 单据失败不阻断批量
        print(f"[{fp.stem}] 读取失败: {e}")
        return None
    return data


def _count_measures(rec: dict[str, Any]) -> list[str]:
    """单内去重后的措施文本（同一单内重复的不重复计数）。"""
    return list(dict.fromkeys(_measures(rec)))


def _record_change(
    fp: Path, rec: dict[str, Any], new_improvements: list[Any], run: RegenRun
) -> None:
    """累计变更统计、样例，并按需写回。"""
    run.stats["cleared" if not new_improvements else "updated"] += 1
    if len(run.changed_samples) < 15:
        run.changed_samples.append(
            f"[{rec.get('urId', fp.stem)}] {_measures_json_old(rec, fp)} -> "
            f"{_brief(new_improvements)}"
        )
    if not run.dry_run and run.backup_dir is not None:
        _write_back(fp, rec, run.backup_dir)


def _count_into(rec: dict[str, Any], counter: Counter[str]) -> None:
    """把单内去重后的措施计入给定计数器。"""
    for m in _count_measures(rec):
        counter[m] += 1


def _process_one(fp: Path, run: RegenRun) -> None:
    """处理单个 progress 文件，就地更新统计与措施覆盖计数。"""
    run.stats["total"] += 1
    rec = _load_record(fp)
    if rec is None:
        run.stats["failed"] += 1
        return

    _count_into(rec, run.measure_before)
    new_improvements = regenerate_improvements(rec)
    unchanged = new_improvements == (rec.get("improvements") or [])
    if not unchanged:
        rec["improvements"] = new_improvements
    _count_into(rec, run.measure_after)
    if unchanged:
        run.stats["skipped"] += 1
        return
    _record_change(fp, rec, new_improvements, run)


def _print_coverage(before: Counter[str], after: Counter[str]) -> None:
    """措施覆盖数变化（帕累托口径，单内去重）。"""
    print("\n措施覆盖数变化（帕累托口径，单内去重）:")
    for m in dict.fromkeys([*before.keys(), *after.keys()]):
        b, a = before.get(m, 0), after.get(m, 0)
        if b != a:
            print(f"  {b:4d} -> {a:4d} | {m[:44]}")


def _make_backup_dir(out_dir: Path) -> Path:
    backup_dir = out_dir / f"improvements_regen_backup_{datetime.now():%Y%m%d_%H%M%S}"
    backup_dir.mkdir(parents=True, exist_ok=True)
    return backup_dir


def _print_summary(run: RegenRun) -> None:
    """打印统计、变更样例与措施覆盖变化。"""
    print(
        f"\n总计 {run.stats['total']} | 更新 {run.stats['updated']}"
        f" | 置空 {run.stats['cleared']} | 无需变更 {run.stats['skipped']}"
        f" | 失败 {run.stats['failed']}"
        + ("（dry-run，未写任何文件）" if run.dry_run else f"（备份: {run.backup_dir}）")
    )
    if run.changed_samples:
        print("\n变更样例（前 15）:")
        for line in run.changed_samples:
            print(f"  {line}")
    _print_coverage(run.measure_before, run.measure_after)


def main() -> int:
    args = _build_parser().parse_args()
    out_dir: Path = args.out_dir
    files = sorted(out_dir.glob("progress_*.json"))
    if not files:
        print(f"[error] {out_dir} 下无 progress_*.json")
        return 1

    backup_dir = None if args.dry_run else _make_backup_dir(out_dir)
    run = RegenRun(dry_run=args.dry_run, backup_dir=backup_dir)
    for fp in files:
        _process_one(fp, run)
    _print_summary(run)
    return 0


def _measures_json_old(rec: dict[str, Any], fp: Path) -> str:
    """读取写回前的旧措施文本（仅用于展示）。"""
    try:
        old = json.loads(fp.read_text(encoding="utf-8"))
        return _brief(old.get("improvements") or [])
    except Exception:  # noqa: BLE001 展示用途，失败不阻断
        return "?"


def _brief(improvements: list[dict[str, Any]]) -> str:
    """措施列表的紧凑展示（measure 文本去重 + 截断）。"""
    texts = list(dict.fromkeys(str(i.get("measure", "")) for i in improvements))
    if not texts:
        return "（空）"
    return "; ".join(t[:24] for t in texts)


if __name__ == "__main__":
    raise SystemExit(main())
