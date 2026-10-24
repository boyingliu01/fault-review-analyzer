"""生成复盘分析报告（Excel + Markdown 汇总）。

数据来源: output/progress_*.json（每起分析结果）
输出:
  - output/复盘分析报告.xlsx   (多 sheet)
  - output/复盘分析汇总.md     (管理层摘要)
"""

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pandas as pd

OUT_DIR = Path(__file__).parent.parent / "output"


def load_all_records() -> dict[int, dict]:
    recs = {}
    for fp in sorted(OUT_DIR.glob("progress_*.json")):
        with fp.open(encoding="utf-8") as fh:
            rec = json.load(fh)
        recs[rec["urId"]] = rec
    return recs


def primary_cause(rec: dict) -> str:
    rcs = rec.get("root_causes", [])
    if not rcs:
        return "无根因"
    return str(rcs[0].get("cause_type", "未知"))


def _root_summary(rcs: list) -> str:
    """根因摘要（前 2 条，`类型:描述前50字`）。"""
    return "; ".join(
        f"{rc.get('cause_type', '')}:{rc.get('description', '')[:50]}" for rc in rcs[:2]
    )


def _imp_summary(imps: list) -> str:
    """改进建议摘要（前 3 条，`[优先级]措施前40字`）。"""
    return "; ".join(
        f"[{imp.get('priority', '')}]{imp.get('measure', '')[:40]}" for imp in imps[:3]
    )


def _deep_summary(deep: dict) -> str:
    """深度根因摘要（前 2 条，`[层] 根因前40字`）。"""
    return "; ".join(
        f"[{rc.get('layer', '')}] {rc.get('root_cause', '')[:40]}"
        for rc in deep.get("deep_root_causes", [])[:2]
    )


def _detail_row(u: int, rec: dict) -> dict:
    """缺陷明细表的一行。"""
    # 根因摘要（首要 + 数量）
    rcs = rec.get("root_causes", [])
    imps = rec.get("improvements", [])
    viols = rec.get("violations", [])
    # 深度分析（5层追问）
    deep = rec.get("deep_root_causes") or {}
    return {
        "urId": u,
        "标题": rec.get("title", ""),
        "首要根因": rcs[0].get("cause_type", "") if rcs else "",
        "根因数": len(rcs),
        "根因摘要": _root_summary(rcs),
        "问题分类(deep)": deep.get("problem_category", ""),
        "初步归因(deep)": str(deep.get("initial_cause", ""))[:80],
        "深层根因摘要(deep)": _deep_summary(deep),
        "Checklist建议数(deep)": len(deep.get("checklist_recommendations", [])),
        "规范违规": "; ".join(v.get("rule_id", "") for v in viols),
        "违规数": len(viols),
        "改进建议数": len(imps),
        "改进建议摘要": _imp_summary(imps),
        "有代码变更": "是" if rec.get("has_code_change") else "否",
        "耗时(秒)": round(rec.get("processing_time", 0), 1),
    }


def build_detail_df(recs: dict) -> pd.DataFrame:
    """缺陷明细表。"""
    return pd.DataFrame([_detail_row(u, rec) for u, rec in recs.items()])


def _group_rules(members: list[int], recs: dict) -> Counter[str]:
    """组内规范违规计数。"""
    rules: Counter[str] = Counter()
    for u in members:
        for v in recs[u].get("violations", []):
            rules[v.get("rule_id", "")] += 1
    return rules


def _group_row(cause: str, members: list[int], recs: dict) -> dict:
    """缺陷模式分组表的一行。"""
    rules = _group_rules(members, recs)
    return {
        "缺陷模式": cause,
        "涉及缺陷数": len(members),
        "占比(%)": round(len(members) / len(recs) * 100, 1),
        "代码变更缺陷数": sum(1 for u in members if recs[u].get("has_code_change")),
        "主要规范违规": "; ".join(f"{r}({c})" for r, c in rules.most_common(5)),
        "缺陷单号": ", ".join(str(m) for m in members[:10]),
    }


def build_group_df(recs: dict) -> pd.DataFrame:
    """缺陷模式分组表（按首要根因类型）。"""
    groups = defaultdict(list)
    for u, rec in recs.items():
        groups[primary_cause(rec)].append(u)
    ordered = sorted(groups.items(), key=lambda x: -len(x[1]))
    return pd.DataFrame([_group_row(cause, members, recs) for cause, members in ordered])


def build_violation_df(recs: dict) -> pd.DataFrame:
    """规范违规分布表。"""
    rules: Counter[str] = Counter()
    for rec in recs.values():
        for v in rec.get("violations", []):
            rules[v.get("rule_id", "")] += 1
    return pd.DataFrame(
        [{"规范条款": r, "违规次数": c} for r, c in rules.most_common()],
        columns=["规范条款", "违规次数"],
    )


def _head_lines(recs: dict, group_df: pd.DataFrame) -> list[str]:
    """标题 + 一、总体结论 + 二、缺陷模式分布表。"""
    lines = [
        "# 研发泄漏缺陷复盘分析汇总",
        "",
        f"**分析范围**: {len(recs)} 起研发泄漏缺陷",
        "**分析方法**: AI 自主分析（聚类 + 根因分析 + 规范匹配 + 改进建议）",
        "",
        "## 一、总体结论",
        "",
        f"共分析 {len(recs)} 起软件缺陷，识别出 {len(group_df)} 种主要缺陷模式。",
        "根因集中在**设计缺陷**、**编码错误**、**需求理解偏差**等环节。",
        "",
        "## 二、缺陷模式分布",
        "",
        "| 缺陷模式 | 缺陷数 | 占比 | 主要规范违规 |",
        "|---------|--------|------|-------------|",
    ]
    for _, row in group_df.iterrows():
        lines.append(
            f"| {row['缺陷模式']} | {row['涉及缺陷数']} | {row['占比(%)']}% | {row['主要规范违规']} |"
        )
    return lines


def _viol_lines(viol_df: pd.DataFrame) -> list[str]:
    """三、规范违规 Top 分布（前 10）。"""
    lines = [
        "",
        "## 三、规范违规 Top 分布",
        "",
        "| 规范条款 | 违规次数 |",
        "|---------|---------|",
    ]
    for _, row in viol_df.head(10).iterrows():
        lines.append(f"| {row['规范条款']} | {row['违规次数']} |")
    return lines


def _imp_category_counts(recs: dict) -> Counter[str]:
    """改进建议按类别计数。"""
    imp_cat: Counter[str] = Counter()
    for rec in recs.values():
        for imp in rec.get("improvements", []):
            imp_cat[imp.get("category", "未知")] += 1
    return imp_cat


def _imp_lines(recs: dict) -> list[str]:
    """四、改进建议类别分布。"""
    lines = ["", "## 四、改进建议类别分布", ""]
    for cat, cnt in _imp_category_counts(recs).most_common():
        lines.append(f"- **{cat}**: {cnt} 条")
    return lines


def _focus_lines(group_df: pd.DataFrame) -> list[str]:
    """五、重点改进方向（取最大的 4 个模式）。"""
    lines = ["", "## 五、重点改进方向", ""]
    for _, row in group_df.head(4).iterrows():
        lines.append(f"### {row['缺陷模式']}（{row['涉及缺陷数']} 起，占比 {row['占比(%)']}%）")
        lines.append(f"- 规范违规重点: {row['主要规范违规']}")
        lines.append("")
    return lines


def _deep_distribution(recs: dict) -> tuple[Counter[str], int]:
    """深度分析问题分类分布 + 已覆盖单数。"""
    deep_cat: Counter[str] = Counter()
    deep_covered = 0
    for rec in recs.values():
        d = rec.get("deep_root_causes")
        if d and isinstance(d, dict) and d.get("problem_category"):
            deep_covered += 1
            deep_cat[d["problem_category"]] += 1
    return deep_cat, deep_covered


def _deep_lines(recs: dict) -> list[str]:
    """六、深度分析·问题分类分布（没有深度数据时整段不出现）。"""
    deep_cat, deep_covered = _deep_distribution(recs)
    if not deep_covered:
        return []
    lines = [
        "",
        "## 六、深度分析·问题分类分布",
        "",
        f"已完成 {deep_covered}/{len(recs)} 起的 5 层深度根因分析。",
        "",
        "| 问题分类 | 数量 | 占比 |",
        "|---------|------|------|",
    ]
    for cat, cnt in deep_cat.most_common():
        lines.append(f"| {cat} | {cnt} | {round(cnt / len(recs) * 100, 1)}% |")
    return lines


def build_summary_md(recs: dict, group_df: pd.DataFrame, viol_df: pd.DataFrame) -> str:
    """生成管理层摘要 Markdown（六节，顺序固定）。"""
    lines = _head_lines(recs, group_df)
    lines += _viol_lines(viol_df)
    lines += _imp_lines(recs)
    lines += _focus_lines(group_df)
    lines += _deep_lines(recs)
    return "\n".join(lines)


def main() -> None:
    recs = load_all_records()
    print(f"加载 {len(recs)} 起分析结果")

    detail_df = build_detail_df(recs)
    group_df = build_group_df(recs)
    viol_df = build_violation_df(recs)
    summary_md = build_summary_md(recs, group_df, viol_df)

    # 写 Excel
    excel_path = OUT_DIR / "复盘分析报告.xlsx"
    with pd.ExcelWriter(excel_path, engine="openpyxl") as writer:
        group_df.to_excel(writer, sheet_name="缺陷模式分组", index=False)
        viol_df.to_excel(writer, sheet_name="规范违规分布", index=False)
        detail_df.to_excel(writer, sheet_name="缺陷明细", index=False)
    print(f"Excel 报告已生成: {excel_path}")

    # 写 Markdown
    md_path = OUT_DIR / "复盘分析汇总.md"
    md_path.write_text(summary_md, encoding="utf-8")
    print(f"Markdown 汇总已生成: {md_path}")


if __name__ == "__main__":
    main()
