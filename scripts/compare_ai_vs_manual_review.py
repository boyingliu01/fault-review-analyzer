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
from typing import TYPE_CHECKING, Any

import openpyxl

if TYPE_CHECKING:
    from collections.abc import Callable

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


# 人工表需要的列 → 候选表头名（顺序即 `find_col` 的优先级）
_MANUAL_COLUMNS: dict[str, tuple[str, ...]] = {
    "urId": ("urId",),
    "泄漏原因": ("泄漏原因",),
    "改进措施": ("改进措施",),
    "有效预防措施": ("有效预防措施",),
    "Bug引入阶段": ("Bug引入阶段",),
    "责任产品线": ("责任产品线",),
    "urTitle": ("urTitle",),
}


def _normalize_header(raw_row: tuple) -> list[str]:
    """表头行 → 去空白的字符串列表（None 变空串）。"""
    return [str(c).strip() if c is not None else "" for c in raw_row]


def _column_index(header: list[str]) -> dict[str, int]:
    """按 `_MANUAL_COLUMNS` 求每列的索引（找不到为 -1）。"""
    return {key: find_col(header, *names) for key, names in _MANUAL_COLUMNS.items()}


def _cell_text(row: tuple, index: int) -> str:
    """取某列文本：越界/None 都给空串，否则去空白。"""
    if index < 0 or index >= len(row):
        return ""
    value = row[index]
    return "" if value is None else str(value).strip()


def _normalize_urid(raw: object) -> str:
    """urId 归一化：openpyxl 把纯数字读成 float，要还原成不带 `.0` 的整数串。"""
    if isinstance(raw, float):
        return str(int(raw))
    return str(raw).strip()


def _urid_of_row(row: tuple, index: int) -> str | None:
    """取该行的 urId；缺失/空白返回 None（调用方跳过该行）。"""
    raw = row[index] if index < len(row) else None
    if raw is None or str(raw).strip() == "":
        return None
    return _normalize_urid(raw)


def _manual_row(row: tuple, idx: dict[str, int]) -> dict[str, str]:
    """一行的非 urId 字段。"""
    return {k: _cell_text(row, i) for k, i in idx.items() if k != "urId"}


def _load_manual_sheet(ws: Any, manual: dict[str, dict[str, str]]) -> None:
    """读一个 defect sheet 并并入 `manual`（表头不合法就整片跳过）。"""
    rows = list(ws.iter_rows(values_only=True))
    if len(rows) < 2:
        return
    idx = _column_index(_normalize_header(rows[0]))
    if idx["urId"] < 0:
        return
    for row in rows[1:]:
        urid = _urid_of_row(row, idx["urId"])
        if urid is not None:
            manual[urid] = _manual_row(row, idx)


def load_manual(xlsx_path: Path) -> dict[str, dict[str, str]]:
    """读取业务复盘xlsx defect sheet，返回 urId → 字段字典。

    只吃 sheet 名以 `defect` 开头的表；同一 urId 在多个 sheet 出现时**后读的覆盖先读的**
    （openpyxl 的 worksheets 顺序即工作簿里的顺序）。
    """
    wb = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
    manual: dict[str, dict[str, str]] = {}
    for ws in wb.worksheets:
        if ws.title.startswith("defect"):
            _load_manual_sheet(ws, manual)
    wb.close()
    return manual


def _stage_labels(data: dict) -> list[tuple[str, float]]:
    """六环节枚举内的 (标签名, 置信度)，按置信度降序。

    置信度缺失按 0.0 参与排序——**不是丢弃**，所以没有置信度的阶段标签仍可能成为
    主标签（同分时靠 `sort` 的稳定性保留原始顺序）。
    """
    pairs = [
        (str(lb.get("name", "")).strip(), float(lb.get("confidence") or 0.0))
        for lb in data.get("labels", []) or []
        if str(lb.get("name", "")).strip() in STAGE_LABELS
    ]
    pairs.sort(key=lambda x: -x[1])
    return pairs


def _non_empty(values: list) -> list[str]:
    """逐个 strip，丢掉空串（`cause_types` / `verdicts` 都按这个口径）。"""
    return [v for v in (str(x).strip() for x in values) if v]


def _list_of(data: dict, key: str) -> list:
    """取 data[key] 并保证是 list（缺失/None 都给空 list，其它类型原样返回）。"""
    return data.get(key) or []


def _dict_of(data: dict, key: str) -> dict:
    """取 data[key] 并保证是 dict（缺失/None 都给空 dict）。"""
    return data.get(key) or {}


def _count_of(data: dict, key: str) -> int:
    """取 data[key] 的长度（缺失/None 记 0）。"""
    return len(_list_of(data, key))


def _ai_summary(data: dict) -> dict:
    """把一份 progress JSON 压成对比用的精简结构。"""
    stage_labels = _stage_labels(data)
    deep = _dict_of(data, "deep_root_causes")
    review = _dict_of(data, "conclusion_review")
    return {
        "title": str(data.get("title", "")),
        "processing_time": data.get("processing_time"),
        "main_stage": stage_labels[0][0] if stage_labels else "",
        "stage_labels": [name for name, _ in stage_labels],
        "cause_types": _non_empty(
            [rc.get("cause_type", "") for rc in _list_of(data, "root_causes")]
        ),
        "problem_category": str(deep.get("problem_category", "")).strip(),
        "has_deep": bool(deep),
        "n_improvements": _count_of(data, "improvements"),
        "n_violations": _count_of(data, "violations"),
        "n_standard_matches": _count_of(data, "standard_matches"),
        "verdicts": _non_empty([it.get("final_verdict", "") for it in _list_of(review, "items")]),
    }


def _read_progress(fp: Path) -> dict | None:
    """读一份 progress JSON；坏 JSON 打警告返回 None（无 urId 由调用方另判）。"""
    try:
        data: dict = json.loads(fp.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        print(f"[warn] 非法JSON已跳过: {fp.name}")
        return None
    return data


def load_ai(progress_dir: Path) -> dict[str, dict]:
    """读取 progress_*.json，返回 urId → 精简AI结论结构。"""
    ai: dict[str, dict] = {}
    for fp in sorted(progress_dir.glob("progress_*.json")):
        data = _read_progress(fp)
        if data is None:
            continue
        urid = str(data.get("urId", "")).strip()
        if urid:
            ai[urid] = _ai_summary(data)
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


def _detail_row(urid: str, m: dict, a: dict, pmap: dict) -> dict:
    """单条对比明细。"""
    manual_stage = m.get("Bug引入阶段", "")
    ai_main = a.get("main_stage", "")
    ai_labels = a.get("stage_labels", [])
    return {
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
        "stage_match": judge_match(manual_stage, ai_main),
        "stage_match_lenient": judge_match_lenient(manual_stage, ai_labels),
        "processing_time": a.get("processing_time"),
        "has_deep": a.get("has_deep", False),
        "n_improvements": a.get("n_improvements", 0),
        "n_violations": a.get("n_violations", 0),
        "n_standard_matches": a.get("n_standard_matches", 0),
    }


def build_detail(manual: dict[str, dict[str, str]], ai: dict[str, dict], pmap: dict) -> list[dict]:
    """两侧 urId 取并集后逐单建对比明细（按 urId 数值升序）。"""
    all_urids = sorted(set(manual) | set(ai), key=int)
    return [_detail_row(u, manual.get(u, {}), ai.get(u, {}), pmap) for u in all_urids]


def _rate(matched: int, comparable: int) -> float | None:
    """一致率；分母为 0 时返回 None（不是 0.0，JSON 里能区分"没数据"与"全错"）。"""
    return round(matched / comparable, 4) if comparable else None


def _bump(
    by_line: dict[str, dict[str, int]],
    line: str,
    key_comparable: str,
    key_matched: str,
    verdict: str | None,
) -> None:
    """某产品线的可比数 +1；判定为"一致"时一致数也 +1。verdict 为 None 表示不可比。"""
    if verdict is None:
        return
    by_line[line][key_comparable] += 1
    if verdict == "一致":
        by_line[line][key_matched] += 1


def _by_product_line(detail: list[dict]) -> dict[str, dict[str, int]]:
    """按产品线累计两套口径的可比/一致数。"""
    by_line: dict[str, dict[str, int]] = defaultdict(
        lambda: {"可比": 0, "一致": 0, "可比L": 0, "一致L": 0}
    )
    for d in detail:
        _bump(by_line, d["product_line"], "可比", "一致", d["stage_match"])
        _bump(by_line, d["product_line"], "可比L", "一致L", d["stage_match_lenient"])
    return by_line


def _line_stats(v: dict[str, int]) -> dict[str, Any]:
    """单条产品线的统计块（键名是 JSON 的对外契约）。"""
    return {
        "strict_comparable": v["可比"],
        "strict_matched": v["一致"],
        "strict_rate": _rate(v["一致"], v["可比"]),
        "lenient_comparable": v["可比L"],
        "lenient_matched": v["一致L"],
        "lenient_rate": _rate(v["一致L"], v["可比L"]),
    }


def _confusion(detail: list[dict]) -> dict[str, int]:
    """不一致单据的 人工阶段→AI主阶段 混淆矩阵。"""
    counter = Counter(
        (d["manual_stage"], d["ai_main_stage"]) for d in detail if d["stage_match"] == "不一致"
    )
    return {f"{m}->{a}": c for (m, a), c in sorted(counter.items())}


def _consistent(detail: list[dict], key: str) -> list[dict]:
    """该口径下"可比"的单据。"""
    return [d for d in detail if d[key] is not None]


def _matched(detail: list[dict], key: str) -> list[dict]:
    """该口径下判定为"一致"的单据。"""
    return [d for d in detail if d[key] == "一致"]


def _dup_reason_groups(detail: list[dict]) -> dict[str, list[str]]:
    """人工泄漏原因完全相同且单数 >= 2 的组。"""
    groups: dict[str, list[str]] = defaultdict(list)
    for d in detail:
        if d["manual_reason"]:
            groups[d["manual_reason"]].append(d["urId"])
    return {r: ids for r, ids in groups.items() if len(ids) >= 2}


def _processing_times(detail: list[dict]) -> list[float]:
    """参与耗时统计的样本（只取数值型）。"""
    return [d["processing_time"] for d in detail if isinstance(d["processing_time"], (int, float))]


def _time_stats(times: list[float]) -> dict[str, Any]:
    """耗时统计块。"""
    return {
        "count": len(times),
        "mean_sec": round(mean(times), 1) if times else None,
        "median_sec": round(median(times), 1) if times else None,
    }


def _stage_block(detail: list[dict]) -> dict[str, Any]:
    """ "阶段一致性"整块（严格/宽容/分产品线/混淆矩阵）。"""
    comparable = _consistent(detail, "stage_match")
    comparable_l = _consistent(detail, "stage_match_lenient")
    matched = _matched(detail, "stage_match")
    matched_l = _matched(detail, "stage_match_lenient")
    by_line = _by_product_line(detail)
    return {
        "strict": {
            "comparable": len(comparable),
            "matched": len(matched),
            "rate": _rate(len(matched), len(comparable)),
        },
        "lenient": {
            "comparable": len(comparable_l),
            "matched": len(matched_l),
            "rate": _rate(len(matched_l), len(comparable_l)),
        },
        "by_product_line": {line: _line_stats(v) for line, v in sorted(by_line.items())},
        "confusion": _confusion(detail),
    }


def _count_where(detail: list[dict], pred: Callable[[dict], bool]) -> int:
    """满足条件的单据数。"""
    return len([d for d in detail if pred(d)])


def _blank_block(detail: list[dict]) -> dict[str, int]:
    """人工阶段缺失块：缺失单数 + 其中 AI 仍给出判定的单数。"""
    blank = [d for d in detail if d["manual_stage"] == ""]
    return {
        "count": len(blank),
        "ai_covered": len([d for d in blank if d["ai_main_stage"] != ""]),
    }


def _dup_block(detail: list[dict]) -> dict[str, int]:
    """重复原因组块：组数 + 涉及单数。"""
    groups = _dup_reason_groups(detail)
    return {"count": len(groups), "units": sum(len(v) for v in groups.values())}


def _problem_category_counts(detail: list[dict]) -> dict[str, int]:
    """问题大类分布（空串不计）。"""
    return dict(Counter(d["ai_problem_category"] for d in detail if d["ai_problem_category"]))


def _ai_distribution(detail: list[dict]) -> dict[str, Any]:
    """AI 侧的三组分布统计（问题大类 / 根因类型 Top10 / 复核结论 / 深度覆盖 / 耗时）。"""
    return {
        "ai_problem_category": _problem_category_counts(detail),
        "ai_cause_types_top": dict(
            Counter(t for d in detail for t in d["ai_cause_types"]).most_common(10)
        ),
        "ai_verdicts": dict(Counter(v for d in detail for v in d["ai_verdicts"])),
        "ai_has_deep": _count_where(detail, lambda d: d["has_deep"]),
        "ai_processing_time": _time_stats(_processing_times(detail)),
    }


def build_summary(detail: list[dict], xlsx_path: Path) -> dict[str, Any]:
    """整体汇总统计（`_summary` 字段）。"""
    summary: dict[str, Any] = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "source_xlsx": str(xlsx_path),
        "total": len(detail),
        "stage_consistency": _stage_block(detail),
        "manual_stage_blank": _blank_block(detail),
        "manual_flow_stage": _count_where(detail, lambda d: d["manual_stage"] == "流程"),
        "manual_reason_blank": _count_where(detail, lambda d: not d["manual_reason"]),
        "dup_reason_groups": _dup_block(detail),
    }
    summary.update(_ai_distribution(detail))
    return summary


def _print_summary(summary: dict[str, Any], out_file: Path) -> None:
    """控制台摘要（顺序与文案是既有输出契约）。"""
    sc = summary["stage_consistency"]
    print(f"总单据数: {summary['total']}")
    print(
        f"阶段一致率-严格口径(主标签): {sc['strict']['matched']}/{sc['strict']['comparable']}"
        f" = {sc['strict']['rate']}"
    )
    print(
        f"阶段一致率-宽容口径(标签集合): {sc['lenient']['matched']}/{sc['lenient']['comparable']}"
        f" = {sc['lenient']['rate']}"
    )
    for line, v in sc["by_product_line"].items():
        print(
            f"  {line}: 严格 {v['strict_matched']}/{v['strict_comparable']} = {v['strict_rate']}"
            f" | 宽容 {v['lenient_matched']}/{v['lenient_comparable']} = {v['lenient_rate']}"
        )
    print(
        f"人工阶段缺失: {summary['manual_stage_blank']['count']} 单, "
        f"其中AI给出判定: {summary['manual_stage_blank']['ai_covered']} 单"
    )
    print(f"人工泄漏原因缺失: {summary['manual_reason_blank']} 单")
    print(
        f"重复原因组: {summary['dup_reason_groups']['count']} 组 / "
        f"{summary['dup_reason_groups']['units']} 单"
    )
    print(f"AI problem_category: {summary['ai_problem_category']}")
    print(f"AI 复核verdict: {summary['ai_verdicts']}")
    print(f"AI 单均耗时: {summary['ai_processing_time']}")
    print(f"不一致混淆矩阵: {json.dumps(sc['confusion'], ensure_ascii=False)}")
    print(f"明细已写入: {out_file}")


def main() -> None:
    xlsx_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_XLSX
    manual = load_manual(xlsx_path)
    ai = load_ai(OUT_DIR)
    pmap = json.loads((OUT_DIR / "product_line_map.json").read_text(encoding="utf-8"))["map"]

    detail = build_detail(manual, ai, pmap)
    summary = build_summary(detail, xlsx_path)
    out_file = OUT_DIR / "ai_vs_manual_comparison.json"
    out_file.write_text(
        json.dumps({"_summary": summary, "detail": detail}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    _print_summary(summary, out_file)


if __name__ == "__main__":
    main()
