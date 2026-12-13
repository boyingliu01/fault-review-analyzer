"""存量重复单结论一致性校正（sprint-20260902-77 R9）。

对 output/progress_*.json 的存量记录执行三层重复单识别（issue no 相同 /
显式关系 / 内容相似度，见 src/analyzer/duplicate），strong 裁决的从单整体
复用主单结论与复审状态（reused_from 审计入案）；borderline 对出清单供
人工确认，不自动写回。

行为契约（tests/scripts/test_align_duplicate_conclusions.py 锁定）：
1. 幂等跳过：从单 conclusion_review.reused_from 已存在 -> 跳过不重写；
   主从反转对（原主单在对方 reused_from 中登记）同样跳过，审计链防环
2. 字段保护：从单 violations/improvements/image_evidence 等自身字段零污染
   （仅 root_causes/conclusion_review/deep_root_causes 取自主单）
3. 主单保障：master 记录无 root_causes -> 该对 skipped，不写回
4. 备份：写回前复制原文件到 duplicate_align_backup_<ts>/
5. borderline 清单：output/duplicate_borderline_<ts>.md，原文件不改动
6. dry-run：只统计不写回不备份不出清单文件

用法（worktree 引擎 + 主仓库数据，路径参数指向主仓库）:
    python scripts/align_duplicate_conclusions.py \
        --out-dir <主仓库>/output --cache-db <主仓库>/data/cache/cache.db \
        --issue-map <泄漏缺陷复盘映射.xlsx> --dry-run
    python scripts/align_duplicate_conclusions.py ...   # 去掉 --dry-run 实际写回
    # --issue-map 可选：Incident sheet 的 urId->Issue No 映射 Excel；缺省仅走内容层
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.analyzer.duplicate.detector import (
    DuplicateDetector,
    TaskCandidate,
    candidate_from_task,
)
from src.analyzer.duplicate.issue_map import load_issue_map
from src.analyzer.duplicate.reuser import apply_reused_conclusion
from src.utils import atomic_write_json

ROOT = Path(__file__).parent.parent

CacheLoader = Callable[[int], dict[str, Any] | None]


def _load_cache_task(cache_db: Path) -> CacheLoader:
    """构造 cache 任务 loader（与 rerun_conclusions 同一数据源）。"""

    def loader(task_id: int) -> dict[str, Any] | None:
        import sqlite3

        if not cache_db.exists():
            return None
        conn = sqlite3.connect(cache_db)
        try:
            row = conn.execute("SELECT data FROM cache WHERE task_id = ?", (task_id,)).fetchone()
        finally:
            conn.close()
        return json.loads(row[0]) if row else None

    return loader


def _candidate_for(
    urid: int,
    rec: dict[str, Any],
    cache_loader: CacheLoader,
    issue_map: dict[int, str] | None,
) -> TaskCandidate:
    """组装识别候选：任务数据（缓存）+ progress 记录 + issue no。

    缓存 miss 时用 progress 自身 title 兜底（issue 层不依赖内容，仍可
    命中；内容层因描述缺失相似度趋低，安全降级为不命中）。
    """
    task_data = cache_loader(urid) or {"task_id": urid, "title": rec.get("title") or ""}
    issue_no = (issue_map or {}).get(urid, "")
    return candidate_from_task(task_data, rec, issue_no)


def _load_records(
    out_dir: Path,
) -> tuple[dict[int, tuple[Path, dict[str, Any]]], list[str]]:
    """读全部 progress 记录，返回 ({urId: (路径, 记录)}, 解析失败的文件名)。"""
    records: dict[int, tuple[Path, dict[str, Any]]] = {}
    failed: list[str] = []
    for fp in sorted(out_dir.glob("progress_*.json")):
        try:
            rec = json.loads(fp.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 损坏文件不阻断批量流程
            failed.append(fp.name)
            continue
        urid = rec.get("urId")
        if isinstance(urid, int):
            records[urid] = (fp, rec)
    return records, failed


def _is_already_reused(slave_rec: dict[str, Any], master_rec: dict[str, Any], pair: Any) -> bool:
    """该对是否已校正过（幂等，重跑安全）。"""
    if (slave_rec.get("conclusion_review") or {}).get("reused_from"):
        return True
    master_rf = (master_rec.get("conclusion_review") or {}).get("reused_from") or {}
    # 幂等（主从反转）：复用写回令从单继承复审状态，重跑时 resolve_master 重裁致
    # 方向反转，原主单被误判为新从单；该对第一轮已按相反方向校正，二次写回会令
    # 审计链成环。
    return bool(master_rf.get("master_urId") == pair.slave_id)


def _borderline_entry(pair: Any) -> dict[str, Any]:
    return {
        "master_id": pair.master_id,
        "slave_id": pair.slave_id,
        "title_sim": pair.title_sim,
        "desc_sim": pair.desc_sim,
        "diff_sim": pair.diff_sim,
        "verdict": pair.verdict,
        "source": pair.source,
    }


def _apply_pair(
    pair: Any,
    slave_fp: Path,
    slave_rec: dict[str, Any],
    master_rec: dict[str, Any],
    backup_dir: Path,
) -> None:
    """备份从单、写回复用结论。"""
    backup_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(slave_fp, backup_dir / slave_fp.name)
    aligned = apply_reused_conclusion(slave_rec, master_rec, pair)
    atomic_write_json(slave_fp, aligned)  # 原子写：中断不留半截 JSON
    print(
        f"[{pair.slave_id}] 复用主单 {pair.master_id} 结论"
        f"（source={pair.source}，t={pair.title_sim:.2f}/d={pair.desc_sim:.2f}/"
        f"f={pair.diff_sim:.2f}）"
    )


def _write_borderline(
    out_dir: Path, ts: str, borderline: list[dict[str, Any]], dry_run: bool
) -> None:
    """把 borderline 清单落成 Markdown 供人工确认（空清单 / dry-run 不落盘）。"""
    if not borderline or dry_run:
        return
    lines = [
        "# 重复单 borderline 清单（人工确认）",
        "",
        "| 从单 | 主单 | source | title_sim | desc_sim | diff_sim |",
        "|---|---|---|---|---|---|",
    ]
    lines.extend(
        f"| {b['slave_id']} | {b['master_id']} | {b['source']} "
        f"| {b['title_sim']:.2f} | {b['desc_sim']:.2f} | {b['diff_sim']:.2f} |"
        for b in borderline
    )
    (out_dir / f"duplicate_borderline_{ts}.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )


PairVerdict = Literal["skip", "borderline", "apply"]


def _is_actionable(pair: Any, master_rec: dict[str, Any]) -> str:
    """主单可否写回：`apply` / `borderline` / `skip`（主单结论缺失时宁可重盘不空转）。"""
    if pair.verdict == "borderline":
        return "borderline"
    if pair.verdict == "strong" and master_rec.get("root_causes"):
        return "apply"
    return "skip"


def _pair_state(
    pair: Any, records: dict[int, tuple[Path, dict[str, Any]]]
) -> tuple[str, Path | None, Any]:
    """判定单对去向，并带回 apply 所需的三元组 (去向, 从单路径, 主单记录)。

    去向为 skip/borderline 时后两项可能为 None。所有"不能写回"的情形
    （缺记录 / 已复用 / 主单结论缺失）都在这里一次判完，`align` 只做分发。
    """
    slave_entry = records.get(pair.slave_id)
    master_entry = records.get(pair.master_id)
    if slave_entry is None or master_entry is None:
        return "skip", None, None
    slave_fp, slave_rec = slave_entry
    master_rec = master_entry[1]
    if _is_already_reused(slave_rec, master_rec, pair):
        return "skip", slave_fp, master_rec
    return _is_actionable(pair, master_rec), slave_fp, master_rec


def _dispatch_pair(
    pair: Any,
    records: dict[int, tuple[Path, dict[str, Any]]],
    backup_dir: Path,
    dry_run: bool,
) -> str:
    """处理单对，返回去向（`skip` / `borderline` / `apply`）。

    写回成功与否由 `dry_run` 决定，但**去向**不变 —— 调用方据此统计。
    """
    verdict, slave_fp, master_rec = _pair_state(pair, records)
    if verdict == "apply" and not dry_run and slave_fp is not None:
        slave_rec = records[pair.slave_id][1]
        _apply_pair(pair, slave_fp, slave_rec, master_rec, backup_dir)
    return verdict


def _build_candidates(
    records: dict[int, tuple[Path, dict[str, Any]]],
    cache_loader: CacheLoader,
    issue_map: dict[int, str] | None,
) -> list[Any]:
    return [
        _candidate_for(urid, rec, cache_loader, issue_map)
        for urid, (_, rec) in sorted(records.items())
    ]


def align(
    out_dir: Path,
    cache_loader: CacheLoader,
    issue_map: dict[int, str] | None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """全量扫描 progress 记录并执行一致性校正，返回统计。

    reused/skipped 为 (master_urId, slave_urId) 元组列表；borderline 为
    RelatedPair 关键字摘要；failed 为解析失败文件名。
    """
    records, failed = _load_records(out_dir)
    pairs = DuplicateDetector().find_all_pairs(_build_candidates(records, cache_loader, issue_map))

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dir = out_dir / f"duplicate_align_backup_{ts}"
    borderline: list[dict[str, Any]] = []
    reused: list[tuple[int, int]] = []
    skipped: list[tuple[int, int]] = []

    for pair in pairs:
        verdict = _dispatch_pair(pair, records, backup_dir, dry_run)
        # 去向互斥：borderline 只进清单，apply/skip 才进主从元组桶。
        if verdict == "borderline":
            borderline.append(_borderline_entry(pair))
        elif verdict == "apply":
            reused.append((pair.master_id, pair.slave_id))
        else:
            skipped.append((pair.master_id, pair.slave_id))

    _write_borderline(out_dir, ts, borderline, dry_run)

    return {
        "reused": reused,
        "skipped": skipped,
        "borderline": borderline,
        "failed": failed,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="存量重复单结论一致性校正")
    parser.add_argument("--out-dir", type=Path, default=ROOT / "output")
    parser.add_argument("--cache-db", type=Path, default=ROOT / "data" / "cache" / "cache.db")
    parser.add_argument(
        "--issue-map",
        type=Path,
        default=None,
        help="泄漏缺陷复盘映射 Excel（Incident sheet，urId->Issue No）；缺省仅内容层",
    )
    parser.add_argument("--dry-run", action="store_true", help="只统计不写回")
    return parser


def _no_input_guard(out_dir: Path) -> bool:
    """空输入守卫（rank 4）：无 progress_*.json 时非零退出，避免空转被读作成功。"""
    if any(out_dir.glob("progress_*.json")):
        return False
    print(
        f"[错误] {out_dir} 下无 progress_*.json，无可校正记录。"
        "请先运行 fetch/分析流程生成数据（见 README『首次运行前置步骤』）。",
        file=sys.stderr,
    )
    return True


def _print_stats(stats: dict[str, Any], dry_run: bool) -> None:
    mode = "（dry-run）" if dry_run else ""
    print(f"\n复用 {len(stats['reused'])} 对{mode}: {stats['reused']}")
    print(f"跳过 {len(stats['skipped'])} 对: {stats['skipped']}")
    print(f"borderline {len(stats['borderline'])} 对（见清单）")
    for b in stats["borderline"]:
        print(
            f"  - 从单 {b['slave_id']} ~ 主单 {b['master_id']}（source={b['source']}, "
            f"t={b['title_sim']:.2f}/d={b['desc_sim']:.2f}/f={b['diff_sim']:.2f}）"
        )


def _report_failed(failed: list[str]) -> int:
    """退出码（rank 4）：failed>0 → 非零，显式暴露解析失败而非静默成功。"""
    if not failed:
        return 0
    print(f"解析失败 {len(failed)} 文件: {failed}")
    print(f"[错误] {len(failed)} 个文件解析失败，退出码非零以显式暴露。", file=sys.stderr)
    return 1


def main() -> int:
    args = _build_parser().parse_args()
    if _no_input_guard(args.out_dir):
        return 1

    issue_map = load_issue_map(args.issue_map) if args.issue_map else None
    stats = align(args.out_dir, _load_cache_task(args.cache_db), issue_map, args.dry_run)
    _print_stats(stats, args.dry_run)
    return _report_failed(stats["failed"])


if __name__ == "__main__":
    raise SystemExit(main())
