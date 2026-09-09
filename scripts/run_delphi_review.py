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


def compute_violations(task_data: dict[str, Any]) -> list[dict[str, Any]]:
    """复现 pipeline 违规生成路径（规则引擎前置 + ViolationDetector 追加）。"""
    violations: list[dict[str, Any]] = [
        {
            "rule_id": v.rule_id,
            "rule_name": v.rule_name,
            "severity": v.severity,
            "message": v.message,
            "evidence": v.evidence,
        }
        for v in RulesEngine().check(task_data)
    ]
    dev = task_data.get("development") or {}
    diff_content = "\n".join(
        extract_added_lines(c.get("diff", "")) for c in dev.get("commits", []) if c.get("diff")
    )
    if diff_content:
        detection = ViolationDetector(StandardsManager()).detect(
            {
                "task_id": task_data.get("task_id", 0),
                "title": task_data.get("title", ""),
                "description": task_data.get("description", ""),
                "code_snippet": diff_content,
            }
        )
        if detection.is_violation:
            for detail in detection.rule_details:
                violations.append(
                    {
                        "rule_id": detail.get("rule_id", ""),
                        # rule_name 语义统一（rank 5）：对齐 pipeline._detect_violations
                        # 取 description（展示用可读名），而非 pattern_key
                        "rule_name": detail.get("description", ""),
                        "severity": "warning",
                        "message": detail.get("description", ""),
                        "evidence": detail.get("evidence", []),
                    }
                )
    return violations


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
    backup_created = False
    processed = 0
    missing: list[str] = []
    no_cache: list[str] = []

    for tid in targets:
        fp = out_dir / f"progress_{tid}.json"
        if not fp.exists():
            missing.append(tid)
            print(f"[{tid}] progress 文件不存在，跳过: {fp}")
            continue
        try:
            rec = json.loads(fp.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            missing.append(tid)
            print(f"[{tid}] progress 文件损坏，跳过: {e}")
            continue
        if not backup_created:
            backup_dir.mkdir(parents=True, exist_ok=True)
            backup_created = True
        shutil.copyfile(fp, backup_dir / fp.name)

        task_data = load_task_from_cache(int(tid), cache_db)
        if task_data is None:
            no_cache.append(tid)
            print(f"[{tid}] 缓存无数据，跳过")
            continue
        processed += 1

        # 1. 重算 violations（真实命中行 evidence，message 对齐）
        candidates = compute_violations(task_data)
        print(f"\n===== 任务 {tid}：初筛候选 {len(candidates)} 条 =====")
        if not candidates:
            rec["violations"] = []
            rec["delphi_review"] = {
                "reviewed_at": TS,
                "method": "delphi_multi_expert_consensus",
                "conclusion": "修正后引擎重算无命中，历史命中已随引擎修正消除",
            }
            atomic_write_json(fp, rec)
            continue
        for c in candidates:
            print(f"  候选: {c['rule_id']} {c['message'][:40]} evidence={len(c['evidence'])}行")

        # 2. Delphi 真实 LLM 复审（证据材料统一入口，与 pipeline 违规域同源）
        fault_info = build_violation_fault_info(task_data)
        review = await reviewer.review(fault_info, candidates)

        # 人工终裁叠加：LLM 专家分歧（diverged）但人工结论明确误报时撤销。
        # 专家都不认为违规成立（分歧仅在"误报"还是"证据不足"）+ 人工判误报
        # => 三方无一支持违规，不应保留违规标记；分歧事实保留在审计中。
        for item in review["items"]:
            manual_reason = MANUAL_REASONS.get(tid, {}).get(item.get("rule_id", ""))
            if item["final_verdict"] == "diverged" and manual_reason:
                item["final_verdict"] = "false_positive"
                item["reason"] = f"人工终裁（LLM专家分歧: {item['reason']}）: {manual_reason}"

        kept, revoked = apply_review(candidates, review)

        for item in review["items"]:
            print(
                f"  裁决: {item['rule_id']} -> {item['final_verdict']}"
                f"（共识={item['consensus']}，{item['rounds']}轮）{item['reason'][:80]}"
            )

        # 3. 写入 progress：保留集 + 复审记录（LLM 专家 + 人工结论）
        rec["violations"] = kept
        rec["delphi_review"] = {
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
        rec["delphi_reviewed_at"] = TS
        atomic_write_json(fp, rec)
        print(f"  -> progress_{tid}.json 已更新（保留 {len(kept)} 条，撤销 {len(revoked)} 条）")

    print(
        f"\n处理 {processed} 单；缺失/损坏 {len(missing)} 单: {missing}；"
        f"缓存无数据 {len(no_cache)} 单: {no_cache}"
    )
    if backup_created:
        print(f"备份目录: {backup_dir}")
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
