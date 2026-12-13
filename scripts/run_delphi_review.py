"""对指定违规单执行 Delphi 多专家复审（真实 LLM）并更新 progress。

流程：
1. 用修正后引擎重算 violations（真实命中行 evidence）
2. Delphi 多专家（strict_rule_checker / runtime_behavior_analyst，独立会话
   匿名，最多 2 轮共识）真实 LLM 复审
3. progress 更新：violations = 共识保留集；delphi_review 记录 LLM 专家意见

用法:
    python scripts/run_delphi_review.py --tasks <单号> [<单号> ...]  # 指定单号（必填）
    python scripts/run_delphi_review.py --tasks <单号> --out-dir <dir> --cache-db <db>
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.analysis.violation_detector import ViolationDetector
from src.analyzer.review import DelphiViolationReviewer, apply_review, build_violation_fault_info
from src.config.manager import ConfigManager
from src.knowledge.manager import StandardsManager
from src.rules.engine import RulesEngine
from src.utils import atomic_write_json
from src.utils.diff_utils import extract_added_lines

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "output"
CACHE_DB = ROOT / "data" / "cache" / "cache.db"
TS = datetime.now().strftime("%Y%m%d_%H%M%S")

# 目标单号由 --tasks 传入；本工具不内置任何真实单号（缺省为空时 run() 明确报错并非零退出）。
TASKS: list[str] = []

# 人工终裁覆盖（可选扩展点）：当 LLM 专家分歧（diverged）但人工已明确判定误报时，
# 可按 {单号: {rule_id: 撤销理由}} 在此提供人工结论，叠加进 delphi_review 审计记录。
# 默认空——不内置任何具体单据的人工核查内容（尤其是客户生产代码片段）；
# 需要时由使用者按实际复核结论填充，或改造为从外部文件加载。
MANUAL_REASONS: dict[str, dict[str, str]] = {}


def load_task_from_cache(task_id: int, cache_db: Path = CACHE_DB) -> dict[str, Any] | None:
    import sqlite3

    if not cache_db.exists():
        return None
    conn = sqlite3.connect(cache_db)
    try:
        row = conn.execute("SELECT data FROM cache WHERE task_id = ?", (task_id,)).fetchone()
    finally:
        conn.close()
    return json.loads(row[0]) if row else None


def _rule_violations(task_data: dict[str, Any]) -> list[dict[str, Any]]:
    """规则引擎前置的那批违规。"""
    return [
        {
            "rule_id": v.rule_id,
            "rule_name": v.rule_name,
            "severity": v.severity,
            "message": v.message,
            "evidence": v.evidence,
        }
        for v in RulesEngine().check(task_data)
    ]


def _diff_content(task_data: dict[str, Any]) -> str:
    """把所有 commit 的新增行拼成一段代码（只有带 diff 的 commit 参与）。"""
    dev = task_data.get("development") or {}
    return "\n".join(
        extract_added_lines(c.get("diff", "")) for c in dev.get("commits", []) if c.get("diff")
    )


def _detector_input(task_data: dict[str, Any], code: str) -> dict[str, Any]:
    """ViolationDetector 的入参（与 pipeline 违规域同源）。"""
    return {
        "task_id": task_data.get("task_id", 0),
        "title": task_data.get("title", ""),
        "description": task_data.get("description", ""),
        "code_snippet": code,
    }


def _detected_violations(code: str, task_data: dict[str, Any]) -> list[dict[str, Any]]:
    """ViolationDetector 追加的那批违规；未命中给空列表。"""
    detection = ViolationDetector(StandardsManager()).detect(_detector_input(task_data, code))
    if not detection.is_violation:
        return []
    return [
        {
            "rule_id": detail.get("rule_id", ""),
            # rule_name 语义统一（rank 5）：对齐 pipeline._detect_violations
            # 取 description（展示用可读名），而非 pattern_key
            "rule_name": detail.get("description", ""),
            "severity": "warning",
            "message": detail.get("description", ""),
            "evidence": detail.get("evidence", []),
        }
        for detail in detection.rule_details
    ]


def compute_violations(task_data: dict[str, Any]) -> list[dict[str, Any]]:
    """复现 pipeline 违规生成路径（规则引擎前置 + ViolationDetector 追加）。

    注意顺序：规则引擎的命中**永远在前**，检测器追加的在后（与原实现一致）。
    """
    violations = _rule_violations(task_data)
    code = _diff_content(task_data)
    if not code:
        return violations
    return violations + _detected_violations(code, task_data)


def _load_progress(fp: Path) -> tuple[dict[str, Any] | None, str]:
    """读 progress JSON，返回 (记录, 失败说明)。失败说明为空串表示成功。"""
    try:
        return json.loads(fp.read_text(encoding="utf-8")), ""
    except json.JSONDecodeError as exc:
        return None, str(exc)


def _no_hits_record() -> dict[str, Any]:
    """ "引擎重算零命中"时写进 progress 的 delphi_review。"""
    return {
        "reviewed_at": TS,
        "method": "delphi_multi_expert_consensus",
        "conclusion": "修正后引擎重算无命中，历史命中已随引擎修正消除",
    }


def _apply_manual_verdicts(review: dict[str, Any], tid: str) -> None:
    """人工终裁叠加：LLM 专家分歧（diverged）但人工结论明确误报时撤销。

    专家都不认为违规成立（分歧仅在"误报"还是"证据不足"）+ 人工判误报
    => 三方无一支持违规，不应保留违规标记；分歧事实保留在审计中。
    """
    for item in review["items"]:
        manual_reason = MANUAL_REASONS.get(tid, {}).get(item.get("rule_id", ""))
        if item["final_verdict"] == "diverged" and manual_reason:
            item["final_verdict"] = "false_positive"
            item["reason"] = f"人工终裁（LLM专家分歧: {item['reason']}）: {manual_reason}"


def _print_verdicts(items: list[dict[str, Any]]) -> None:
    """逐条打印裁决。"""
    for item in items:
        print(
            f"  裁决: {item['rule_id']} -> {item['final_verdict']}"
            f"（共识={item['consensus']}，{item['rounds']}轮）{item['reason'][:80]}"
        )


def _review_payload(
    review: dict[str, Any], revoked: list[dict[str, Any]], tid: str
) -> dict[str, Any]:
    """写进 rec["delphi_review"] 的完整复审记录（LLM 专家 + 人工结论）。"""
    return {
        **review,
        "revoked": revoked,
        "manual_review": {
            "reviewer": "复盘引擎维护（人工逐条核查，依据缓存 diff 上下文）",
            "items": [
                {"rule_id": rid, "conclusion": "false_positive", "reason": reason}
                for rid, reason in MANUAL_REASONS.get(tid, {}).items()
            ],
        },
    }


def _print_candidates(candidates: list[dict[str, Any]]) -> None:
    """初筛候选清单。"""
    for c in candidates:
        print(f"  候选: {c['rule_id']} {c['message'][:40]} evidence={len(c['evidence'])}行")


async def _review_one(
    tid: str, rec: dict[str, Any], fp: Path, task_data: dict[str, Any], reviewer: Any
) -> None:
    """对一单做「重算 → 复审 → 回落盘」，最后原子写回 progress。"""
    candidates = compute_violations(task_data)
    print(f"\n===== 任务 {tid}：初筛候选 {len(candidates)} 条 =====")
    if not candidates:
        rec["violations"] = []
        rec["delphi_review"] = _no_hits_record()
        atomic_write_json(fp, rec)
        return
    _print_candidates(candidates)

    # Delphi 真实 LLM 复审（证据材料统一入口，与 pipeline 违规域同源）
    review = await reviewer.review(build_violation_fault_info(task_data), candidates)
    _apply_manual_verdicts(review, tid)
    kept, revoked = apply_review(candidates, review)
    _print_verdicts(review["items"])

    rec["violations"] = kept
    rec["delphi_review"] = _review_payload(review, revoked, tid)
    rec["delphi_reviewed_at"] = TS
    atomic_write_json(fp, rec)
    print(f"  -> progress_{tid}.json 已更新（保留 {len(kept)} 条，撤销 {len(revoked)} 条）")


async def _process_target(
    tid: str,
    out_dir: Path,
    cache_db: Path,
    reviewer: Any,
    backup_dir: Path,
    backup_state: list[bool],
    tally: dict[str, list[str]],
) -> bool:
    """处理一个目标单；返回是否计为"已处理"。

    `backup_state` 用单元素列表当可变标志（原实现的 backup_created 语义：
    只在第一次真正有可处理的 progress 时建目录）。
    """
    fp = out_dir / f"progress_{tid}.json"
    if not fp.exists():
        tally["missing"].append(tid)
        print(f"[{tid}] progress 文件不存在，跳过: {fp}")
        return False
    rec, err = _load_progress(fp)
    if rec is None:
        tally["missing"].append(tid)
        print(f"[{tid}] progress 文件损坏，跳过: {err}")
        return False
    if not backup_state[0]:
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup_state[0] = True
    shutil.copyfile(fp, backup_dir / fp.name)

    task_data = load_task_from_cache(int(tid), cache_db)
    if task_data is None:
        tally["no_cache"].append(tid)
        print(f"[{tid}] 缓存无数据，跳过")
        return False
    await _review_one(tid, rec, fp, task_data, reviewer)
    return True


def _print_summary(
    tally: dict[str, list[str]], processed: int, backup_dir: Path, backup_created: bool
) -> None:
    """末屏统计。"""
    print(
        f"\n处理 {processed} 单；缺失/损坏 {len(tally['missing'])} 单: {tally['missing']}；"
        f"缓存无数据 {len(tally['no_cache'])} 单: {tally['no_cache']}"
    )
    if backup_created:
        print(f"备份目录: {backup_dir}")


async def run(
    out_dir: Path = OUT_DIR,
    cache_db: Path = CACHE_DB,
    tasks: list[str] | None = None,
) -> int:
    """对目标单执行 Delphi 违规复审并更新 progress。

    返回退出码：0=至少成功处理一单；1=无任何可处理单（progress 缺失/损坏或缓存无
    数据）。fresh clone（output/ 为空、cache.db 未 tracked）不再崩溃，而是明确报告
    并以非零退出，避免 CI/agent 把空转读作成功。
    """
    targets = list(tasks) if tasks is not None else list(TASKS)
    config = ConfigManager().get_config()
    reviewer = DelphiViolationReviewer(config.llm, config.review)

    backup_dir = out_dir / f"delphi_review_backup_{TS}"
    backup_state = [False]
    processed = 0
    tally: dict[str, list[str]] = {"missing": [], "no_cache": []}

    for tid in targets:
        done = await _process_target(
            tid, out_dir, cache_db, reviewer, backup_dir, backup_state, tally
        )
        processed += done

    _print_summary(tally, processed, backup_dir, backup_state[0])
    if processed == 0:
        print(
            "[错误] 无任何单据被成功处理（progress 缺失/损坏，或 cache.db 无对应任务数据）。"
            "请先运行 fetch/分析流程生成数据（见 README『首次运行前置步骤』）。",
            file=sys.stderr,
        )
        return 1
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="对违规单执行 Delphi 多专家复审并更新 progress")
    parser.add_argument("--out-dir", type=Path, default=OUT_DIR, help="progress_*.json 所在目录")
    parser.add_argument("--cache-db", type=Path, default=CACHE_DB, help="任务缓存 sqlite 路径")
    parser.add_argument("--tasks", nargs="*", default=None, help="目标单号列表（缺省用内置 TASKS）")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(run(args.out_dir, args.cache_db, args.tasks)))


if __name__ == "__main__":
    main()
