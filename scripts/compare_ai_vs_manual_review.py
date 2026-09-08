"""AI 复盘结论 vs 产品线人工复盘结论 对比分析脚本。

对比口径（唯一量化主口径：引入阶段一致性）:
    人工侧: 业务复盘xlsx『Bug引入阶段』(Code/SRS-PRD/HLD/TestCase/流程/环境)
    AI 侧: progress_*.json labels 中 name ∈ 六环节枚举且 confidence 最高的『主故障来源标签』
    映射: Code→编码环节, SRS/PRD→需求环节, HLD→设计环节, TestCase→测试环节,
          环境→运维环节|发布环节(任一命中即一致), 流程→不参与映射(语义为安全测试流程)
    未判定: 人工阶段为空 / 人工为流程类 / AI 无阶段标签, 均不计入一致率分母

辅助口径（不做机械语义打分，仅输出结构化事实供报告引用）:
    deep_root_causes.problem_category / root_causes.cause_type / conclusion_review 复核结论 /
    人工泄漏原因与改进措施缺失率 / processing_time / 重复原因组

输出:
    output/ai_vs_manual_comparison.json  (单据级明细 + 汇总统计)

用法:
    python scripts/compare_ai_vs_manual_review.py [业务xlsx路径]
"""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from statistics import mean, median
from typing import Any

import openpyxl  # type: ignore[import-untyped]

ROOT = Path(__file__).parent.parent
OUT_DIR = ROOT / "output"
DEFAULT_XLSX = Path(
    r"E:\work\产品研发管理部\005-专项改进推进\2026.08 新电故障复盘"
    r"\泄漏缺陷复盘\新电泄漏缺陷完整复盘结论.xlsx"
)

STAGE_LABELS = {"编码环节", "设计环节", "测试环节", "需求环节", "发布环节", "运维环节"}
MANUAL_STAGE_TO_AI: dict[str, set[str]] = {
    "Code": {"编码环节"},
    "SRS/PRD": {"需求环节"},
    "HLD": {"设计环节"},
    "TestCase": {"测试环节"},
    "环境": {"运维环节", "发布环节"},
}
NON_COMPARABLE_STAGES = {"流程"}  # 语义为安全测试流程，不参与阶段映射


def find_col(header: list[str], *names: str) -> int:
    """按候选名顺序查找列索引（精确匹配优先）。"""
    for name in names:
        for i, h in enumerate(header):
            if h == name:
                return i
    return -1


def load_manual(xlsx_path: Path) -> dict[str, dict[str, str]]:
    """读取业务复盘xlsx defect sheet，返回 urId → 字段字典。"""
    wb = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
    manual: dict[str, dict[str, str]] = {}
    for ws in wb.worksheets:
        if not ws.title.startswith("defect"):
            continue
        rows = list(ws.iter_rows(values_only=True))
        if len(rows) < 2:
            continue
        header = [str(c).strip() if c is not None else "" for c in rows[0]]
        idx = {
            "urId": find_col(header, "urId"),
            "泄漏原因": find_col(header, "泄漏原因"),
            "改进措施": find_col(header, "改进措施"),
            "有效预防措施": find_col(header, "有效预防措施"),
            "Bug引入阶段": find_col(header, "Bug引入阶段"),
            "责任产品线": find_col(header, "责任产品线"),
            "urTitle": find_col(header, "urTitle"),
        }
        if idx["urId"] < 0:
            continue
        for row in rows[1:]:
            urid_raw = row[idx["urId"]] if idx["urId"] < len(row) else None
            if urid_raw is None or str(urid_raw).strip() == "":
                continue
            urid = str(int(urid_raw)) if isinstance(urid_raw, float) else str(urid_raw).strip()
            manual[urid] = {
                k: (str(row[i]).strip() if i >= 0 and i < len(row) and row[i] is not None else "")
                for k, i in idx.items()
                if k != "urId"
            }
    wb.close()
    return manual


def load_ai(progress_dir: Path) -> dict[str, dict]:
    """读取 progress_*.json，返回 urId → 精简AI结论结构。"""
    ai: dict[str, dict] = {}
    for fp in sorted(progress_dir.glob("progress_*.json")):
        try:
            data = json.loads(fp.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            print(f"[warn] 非法JSON已跳过: {fp.name}")
            continue
        urid = str(data.get("urId", "")).strip()
        if not urid:
            continue
        stage_labels = [
            (str(lb.get("name", "")).strip(), float(lb.get("confidence") or 0.0))
            for lb in data.get("labels", []) or []
            if str(lb.get("name", "")).strip() in STAGE_LABELS
        ]
        stage_labels.sort(key=lambda x: -x[1])
        deep = data.get("deep_root_causes") or {}
        review = data.get("conclusion_review") or {}
        ai[urid] = {
            "title": str(data.get("title", "")),
            "processing_time": data.get("processing_time"),
            "main_stage": stage_labels[0][0] if stage_labels else "",
            "stage_labels": [name for name, _ in stage_labels],
            "cause_types": [
                str(rc.get("cause_type", "")).strip()
                for rc in data.get("root_causes", []) or []
                if str(rc.get("cause_type", "")).strip()
            ],
            "problem_category": str(deep.get("problem_category", "")).strip(),
            "has_deep": bool(deep),
            "n_improvements": len(data.get("improvements", []) or []),
            "n_violations": len(data.get("violations", []) or []),
            "n_standard_matches": len(data.get("standard_matches", []) or []),
            "verdicts": [
                str(it.get("final_verdict", "")).strip()
                for it in review.get("items", []) or []
                if str(it.get("final_verdict", "")).strip()
            ],
        }
    return ai


def judge_match(manual_stage: str, ai_main: str) -> str | None:
    """返回 '一致' / '不一致' / None(不可比)。严格口径：AI 主标签命中映射集合。"""
    if manual_stage in NON_COMPARABLE_STAGES:
        return None
    allowed = MANUAL_STAGE_TO_AI.get(manual_stage)
    if allowed is None:  # 人工阶段为空
        return None
    if ai_main == "":
        return None  # AI 未给出阶段标签
    return "一致" if ai_main in allowed else "不一致"


def judge_match_lenient(manual_stage: str, ai_labels: list[str]) -> str | None:
    """宽容口径：人工映射阶段出现在 AI 任一来源标签中即视为一致。"""
    if manual_stage in NON_COMPARABLE_STAGES:
        return None
    allowed = MANUAL_STAGE_TO_AI.get(manual_stage)
    if allowed is None:
        return None
    if not ai_labels:
        return None
    return "一致" if allowed & set(ai_labels) else "不一致"


def main() -> None:
    xlsx_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_XLSX
    manual = load_manual(xlsx_path)
    ai = load_ai(OUT_DIR)
    pmap = json.loads((OUT_DIR / "product_line_map.json").read_text(encoding="utf-8"))["map"]

    all_urids = sorted(set(manual) | set(ai), key=int)
    detail: list[dict] = []
    for urid in all_urids:
        m = manual.get(urid, {})
        a = ai.get(urid, {})
        manual_stage = m.get("Bug引入阶段", "")
        ai_main = a.get("main_stage", "")
        ai_labels = a.get("stage_labels", [])
        match = judge_match(manual_stage, ai_main)
        match_lenient = judge_match_lenient(manual_stage, ai_labels)
        detail.append(
            {
                "urId": urid,
                "title": m.get("urTitle", "") or a.get("title", ""),
                "product_line": pmap.get(urid, m.get("责任产品线", "")),
                "manual_stage": manual_stage,
                "manual_reason": m.get("泄漏原因", ""),
                "manual_improvement": m.get("改进措施", ""),
                "ai_main_stage": ai_main,
                "ai_stage_labels": a.get("stage_labels", []),
                "ai_cause_types": a.get("cause_types", []),
                "ai_problem_category": a.get("problem_category", ""),
                "ai_verdicts": a.get("verdicts", []),
                "stage_match": match,
                "stage_match_lenient": match_lenient,
                "processing_time": a.get("processing_time"),
                "has_deep": a.get("has_deep", False),
                "n_improvements": a.get("n_improvements", 0),
                "n_violations": a.get("n_violations", 0),
                "n_standard_matches": a.get("n_standard_matches", 0),
            }
        )

    # ---- 汇总统计 ----
    comparable = [d for d in detail if d["stage_match"] is not None]
    matched = [d for d in comparable if d["stage_match"] == "一致"]
    comparable_l = [d for d in detail if d["stage_match_lenient"] is not None]
    matched_l = [d for d in comparable_l if d["stage_match_lenient"] == "一致"]
    by_line: dict[str, dict[str, int]] = defaultdict(
        lambda: {"可比": 0, "一致": 0, "可比L": 0, "一致L": 0}
    )
    for d in comparable:
        by_line[d["product_line"]]["可比"] += 1
        if d["stage_match"] == "一致":
            by_line[d["product_line"]]["一致"] += 1
    for d in comparable_l:
        by_line[d["product_line"]]["可比L"] += 1
        if d["stage_match_lenient"] == "一致":
            by_line[d["product_line"]]["一致L"] += 1

    manual_blank = [d for d in detail if d["manual_stage"] == ""]
    manual_flow = [d for d in detail if d["manual_stage"] == "流程"]
    ai_cover_blank = [d for d in manual_blank if d["ai_main_stage"] != ""]

    # 重复原因组（人工泄漏原因完全相同且单数>=2）
    reason_groups: dict[str, list[str]] = defaultdict(list)
    for d in detail:
        if d["manual_reason"]:
            reason_groups[d["manual_reason"]].append(d["urId"])
    dup_groups = {r: ids for r, ids in reason_groups.items() if len(ids) >= 2}

    times = [d["processing_time"] for d in detail if isinstance(d["processing_time"], (int, float))]
    all_verdicts = [v for d in detail for v in d["ai_verdicts"]]

    summary: dict[str, Any] = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "source_xlsx": str(xlsx_path),
        "total": len(detail),
        "stage_consistency": {
            "strict": {
                "comparable": len(comparable),
                "matched": len(matched),
                "rate": round(len(matched) / len(comparable), 4) if comparable else None,
            },
            "lenient": {
                "comparable": len(comparable_l),
                "matched": len(matched_l),
                "rate": round(len(matched_l) / len(comparable_l), 4) if comparable_l else None,
            },
            "by_product_line": {
                line: {
                    "strict_comparable": v["可比"],
                    "strict_matched": v["一致"],
                    "strict_rate": round(v["一致"] / v["可比"], 4) if v["可比"] else None,
                    "lenient_comparable": v["可比L"],
                    "lenient_matched": v["一致L"],
                    "lenient_rate": round(v["一致L"] / v["可比L"], 4) if v["可比L"] else None,
                }
                for line, v in sorted(by_line.items())
            },
            "confusion": {
                f"{manual_stage}->{ai_stage}": count
                for (manual_stage, ai_stage), count in sorted(
                    Counter(
                        (d["manual_stage"], d["ai_main_stage"])
                        for d in comparable
                        if d["stage_match"] == "不一致"
                    ).items()
                )
            },
        },
        "manual_stage_blank": {
            "count": len(manual_blank),
            "ai_covered": len(ai_cover_blank),
        },
        "manual_flow_stage": len(manual_flow),
        "manual_reason_blank": sum(1 for d in detail if not d["manual_reason"]),
        "dup_reason_groups": {
            "count": len(dup_groups),
            "units": sum(len(v) for v in dup_groups.values()),
        },
        "ai_problem_category": dict(
            Counter(d["ai_problem_category"] for d in detail if d["ai_problem_category"])
        ),
        "ai_cause_types_top": dict(
            Counter(t for d in detail for t in d["ai_cause_types"]).most_common(10)
        ),
        "ai_verdicts": dict(Counter(all_verdicts)),
        "ai_has_deep": sum(1 for d in detail if d["has_deep"]),
        "ai_processing_time": {
            "count": len(times),
            "mean_sec": round(mean(times), 1) if times else None,
            "median_sec": round(median(times), 1) if times else None,
        },
    }

    out = {"_summary": summary, "detail": detail}
    out_file = OUT_DIR / "ai_vs_manual_comparison.json"
    out_file.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"总单据数: {summary['total']}")
    sc = summary["stage_consistency"]
    print(
        f"阶段一致率-严格口径(主标签): {sc['strict']['matched']}/{sc['strict']['comparable']} = {sc['strict']['rate']}"
    )
    print(
        f"阶段一致率-宽容口径(标签集合): {sc['lenient']['matched']}/{sc['lenient']['comparable']} = {sc['lenient']['rate']}"
    )
    for line, v in sc["by_product_line"].items():
        print(
            f"  {line}: 严格 {v['strict_matched']}/{v['strict_comparable']} = {v['strict_rate']}"
            f" | 宽容 {v['lenient_matched']}/{v['lenient_comparable']} = {v['lenient_rate']}"
        )
    print(
        f"人工阶段缺失: {summary['manual_stage_blank']['count']} 单, 其中AI给出判定: {summary['manual_stage_blank']['ai_covered']} 单"
    )
    print(f"人工泄漏原因缺失: {summary['manual_reason_blank']} 单")
    print(
        f"重复原因组: {summary['dup_reason_groups']['count']} 组 / {summary['dup_reason_groups']['units']} 单"
    )
    print(f"AI problem_category: {summary['ai_problem_category']}")
    print(f"AI 复核verdict: {summary['ai_verdicts']}")
    print(f"AI 单均耗时: {summary['ai_processing_time']}")
    print(f"不一致混淆矩阵: {json.dumps(sc['confusion'], ensure_ascii=False)}")
    print(f"明细已写入: {out_file}")


if __name__ == "__main__":
    main()
