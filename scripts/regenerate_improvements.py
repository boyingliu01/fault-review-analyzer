"""改进建议存量一致性重算（improvements 脱节修复，fix/improvement-reuse-consistency）。

背景：结论复用 / 复审撤销 / 重建曾只更新 root_causes 而不更新 improvements，
导致改进建议引用已不存在的根因（如复用从单残留"数据问题→强化代码审查"
旧建议，与复用后的"设计遗漏/测试遗漏"结论脱节）。reuser.apply_reused_conclusion
与 rerun_conclusions 已补齐增量链路；本脚本一次性校正存量。

行为契约（tests/scripts/test_regenerate_improvements.py 锁定）：
1. 重算口径：每单 improvements = regenerate_improvements(rec)（与
   pipeline._generate_improvements 同口径；"证据不足"根因不参与映射），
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


def main() -> int:
    parser = argparse.ArgumentParser(description="改进建议存量一致性重算")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=OUT_DIR,
        help="progress_*.json 所在目录（默认 output/；可指向 worktree 数据副本）",
    )
    parser.add_argument("--dry-run", action="store_true", help="只输出差异，不写回")
    args = parser.parse_args()

    out_dir: Path = args.out_dir
    files = sorted(out_dir.glob("progress_*.json"))
    if not files:
        print(f"[error] {out_dir} 下无 progress_*.json")
        return 1

    backup_dir: Path | None = None
    if not args.dry_run:
        backup_dir = out_dir / f"improvements_regen_backup_{datetime.now():%Y%m%d_%H%M%S}"
        backup_dir.mkdir(parents=True, exist_ok=True)

    stats = {"total": 0, "updated": 0, "skipped": 0, "cleared": 0, "failed": 0}
    measure_before: Counter[str] = Counter()
    measure_after: Counter[str] = Counter()
    changed_samples: list[str] = []

    for fp in files:
        stats["total"] += 1
        try:
            rec = json.loads(fp.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001 单据失败不阻断批量
            stats["failed"] += 1
            print(f"[{fp.stem}] 读取失败: {e}")
            continue

        for m in dict.fromkeys(_measures(rec)):
            measure_before[m] += 1

        new_improvements = regenerate_improvements(rec)
        if new_improvements == (rec.get("improvements") or []):
            stats["skipped"] += 1
            for m in dict.fromkeys(_measures(rec)):
                measure_after[m] += 1
            continue

        rec["improvements"] = new_improvements
        for m in dict.fromkeys(_measures(rec)):
            measure_after[m] += 1
        stats["cleared" if not new_improvements else "updated"] += 1
        if len(changed_samples) < 15:
            changed_samples.append(
                f"[{rec.get('urId', fp.stem)}] {_measures_json_old(rec, fp)} -> "
                f"{_brief(new_improvements)}"
            )
        if not args.dry_run and backup_dir is not None:
            shutil.copy2(fp, backup_dir / fp.name)
            tmp = fp.with_suffix(".json.tmp")  # 原子写：中断不留半截 JSON
            tmp.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(fp)

    print(
        f"\n总计 {stats['total']} | 更新 {stats['updated']} | 置空 {stats['cleared']}"
        f" | 无需变更 {stats['skipped']} | 失败 {stats['failed']}"
        + ("（dry-run，未写任何文件）" if args.dry_run else f"（备份: {backup_dir}）")
    )
    if changed_samples:
        print("\n变更样例（前 15）:")
        for line in changed_samples:
            print(f"  {line}")
    print("\n措施覆盖数变化（帕累托口径，单内去重）:")
    for m in dict.fromkeys([*measure_before.keys(), *measure_after.keys()]):
        b, a = measure_before.get(m, 0), measure_after.get(m, 0)
        if b != a:
            print(f"  {b:4d} -> {a:4d} | {m[:44]}")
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
