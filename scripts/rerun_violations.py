"""重算全部 progress 的 violations 字段（不重跑 LLM）。

背景：A1/A2/A3/A7 修复（diff 新增行过滤、security-001 正则收紧、
J000025 多线程上下文检测、规则级 flags）后，progress 数据中的
violations 基于旧检测逻辑，需用修复后逻辑重算；root_causes 等其他
字段保持不变。

数据源: data/cache.db（原始 task 数据，含 commit diff）
输出:   就地更新 output/progress_<urId>.json（更新前整目录备份）

用法:
    python scripts/rerun_violations.py
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.analysis.violation_detector import ViolationDetector
from src.knowledge.manager import StandardsManager
from src.rules.engine import RulesEngine
from src.utils import atomic_write_json
from src.utils.diff_utils import extract_added_lines

ROOT = Path(__file__).parent.parent
OUT_DIR = ROOT / "output"
# 真实缓存库位于 data/cache/（config.cache.storage 指向该目录）
CACHE_DB_CANDIDATES = [ROOT / "data" / "cache" / "cache.db", ROOT / "data" / "cache.db"]


def _db_path() -> Path | None:
    """真实缓存库位置（data/cache/ 优先，其次 data/）；都没有返回 None。"""
    return next((p for p in CACHE_DB_CANDIDATES if p.exists()), None)


def _query_data(db_path: Path, task_id: int) -> str | None:
    """查 cache 表里该 task 的 data 列原文。"""
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute("SELECT data FROM cache WHERE task_id = ?", (task_id,)).fetchone()
    finally:
        conn.close()
    return None if row is None else str(row[0])


def load_task_from_cache(task_id: int) -> dict[str, Any] | None:
    """直接读 cache.db 原始数据（绕过 TTL 过期检查）。"""
    db_path = _db_path()
    if db_path is None:
        return None
    raw = _query_data(db_path, task_id)
    if raw is None:
        return None
    data: dict[str, Any] = json.loads(raw)
    return data


def _rule_violations(task_data: dict[str, Any]) -> list[dict[str, Any]]:
    """RulesEngine 命中（pipeline 违规域的第一段）。"""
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
    """ViolationDetector 输入与 pipeline._analyze_code_changes 一致：新增行拼接。"""
    dev = task_data.get("development") or {}
    parts: list[str] = []
    for commit in dev.get("commits", []):
        diff = commit.get("diff", "")
        if diff:
            parts.append(extract_added_lines(diff))
    return "\n".join(parts)


def _detector_input(task_data: dict[str, Any], code: str) -> dict[str, Any]:
    """ViolationDetector 的入参（与 pipeline 同源）。"""
    return {
        "task_id": task_data.get("task_id", 0),
        "title": task_data.get("title", ""),
        "description": task_data.get("description", ""),
        "code_snippet": code,
    }


def _by_rule_details(details: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """逐规则对齐输出（rule_details 与 pipeline._detect_violations 一致）：

    旧实现所有规则共用 violation_types[0]，多规则命中时 message 错位。
    """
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
        for detail in details
    ]


def _label_parts(rule_label: str) -> tuple[str, str]:
    """把 `rule_id:rule_name` 拆成两段；不含冒号时 id 为空、name 取整串。"""
    if ":" not in rule_label:
        return "", rule_label
    rule_id, rule_name = rule_label.split(":", 1)
    return rule_id, rule_name


def _by_rule_labels(detection: Any) -> list[dict[str, Any]]:
    """老格式回退：只有 violated_rules 文本标签时按标签逐条输出。"""
    out: list[dict[str, Any]] = []
    for rule_label in detection.violated_rules:
        rule_id, rule_name = _label_parts(rule_label)
        out.append(
            {
                "rule_id": rule_id,
                "rule_name": rule_name,
                "severity": "warning",
                "message": detection.violation_type or "",
                "evidence": [detection.evidence] if detection.evidence else [],
            }
        )
    return out


def _detector_violations(
    task_data: dict[str, Any], detector: ViolationDetector
) -> list[dict[str, Any]]:
    """ViolationDetector 追加的那批违规；未命中给空列表。"""
    code = _diff_content(task_data)
    if not code:
        return []
    detection = detector.detect(_detector_input(task_data, code))
    if not detection.is_violation:
        return []
    if detection.rule_details:
        return _by_rule_details(detection.rule_details)
    return _by_rule_labels(detection)


def compute_violations(
    task_data: dict[str, Any], detector: ViolationDetector
) -> list[dict[str, Any]]:
    """复现 pipeline 的违规生成路径：RulesEngine.check + ViolationDetector.detect。

    顺序与 pipeline 一致：规则引擎违规在前，ViolationDetector 违规追加在后。
    """
    return _rule_violations(task_data) + _detector_violations(task_data, detector)


def _target_progress(rec: dict[str, Any]) -> int | None:
    """这条 progress 要不要重算；返回 int(urId) 或 None。

    结论空单/pending_rebuild 的单据照常重算 violations（结论域与违规域互不影响），
    但 `error` 的和没有 urId 的跳过。
    """
    urid = rec.get("urId")
    if not urid or rec.get("error"):
        return None
    return int(urid)


class _Tally:
    """一次重算的计数与分布（避免 main 里堆局部变量）。"""

    def __init__(self) -> None:
        self.updated = 0
        self.changed = 0
        self.before_total = 0
        self.after_total = 0
        self.rule_counter: dict[str, int] = {}
        self.no_cache: list[int] = []

    def record_rules(self, violations: list[dict[str, Any]]) -> None:
        for v in violations:
            rid = v["rule_id"]
            self.rule_counter[rid] = self.rule_counter.get(rid, 0) + 1


def _rerun_one(
    fp: Path,
    rec: dict[str, Any],
    urid: int,
    detector: ViolationDetector,
    backup_dir: Path,
    ts: str,
    tally: _Tally,
) -> None:
    """备份 → 重算 → 比对 → 落盘（缓存缺失时保留原值、不写盘）。"""
    shutil.copyfile(fp, backup_dir / fp.name)
    task_data = load_task_from_cache(urid)
    if task_data is None:
        tally.no_cache.append(urid)
        return
    old = rec.get("violations") or []
    tally.before_total += len(old)
    new_violations = compute_violations(task_data, detector)
    tally.after_total += len(new_violations)
    tally.record_rules(new_violations)
    if new_violations != old:
        tally.changed += 1
    rec["violations"] = new_violations
    rec["violations_recomputed_at"] = ts
    atomic_write_json(fp, rec)
    tally.updated += 1


def _print_summary(tally: _Tally, backup_dir: Path) -> None:
    print(f"更新 {tally.updated} 个 progress；violations 有变化的 {tally.changed} 个")
    print(f"违规总数: {tally.before_total} -> {tally.after_total}")
    print(f"规则分布: {tally.rule_counter}")
    if tally.no_cache:
        print(f"缓存缺失（保留原值）: {tally.no_cache}")
    print(f"备份目录: {backup_dir}")


def main() -> None:
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dir = OUT_DIR / f"violations_rerun_backup_{ts}"
    backup_dir.mkdir(parents=True, exist_ok=True)

    detector = ViolationDetector(StandardsManager())
    tally = _Tally()

    for fp in sorted(OUT_DIR.glob("progress_*.json")):
        rec = json.loads(fp.read_text(encoding="utf-8"))
        urid = _target_progress(rec)
        if urid is None:
            continue
        _rerun_one(fp, rec, urid, detector, backup_dir, ts, tally)

    _print_summary(tally, backup_dir)


if __name__ == "__main__":
    main()
