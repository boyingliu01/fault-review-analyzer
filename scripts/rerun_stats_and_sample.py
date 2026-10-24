"""复盘结论批量重审：结果统计 + UAT 抽样比对材料生成（手动调试脚本）。

直接运行: python scripts/rerun_stats_and_sample.py

扫描 output/progress_*.json 的 conclusion_review 段：
1. 汇总三口径（已复审 / 跳过 / 全专家失败）与撤销分布
2. 按确定性规则抽取 5 单（用户点名案例 + 撤销条数最多全撤x2 + 部分撤x1
   + 全保留x1），生成人工比对材料 output/uat_sample_<日期>.md，
   并对撤销条目做复审前备份原文一致性校验
"""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIR = ROOT / "output"
SAMPLE_REPORT = OUTPUT_DIR / f"uat_sample_{datetime.now().strftime('%Y%m%d')}.md"
BREAKDOWN_REPORT = OUTPUT_DIR / f"revoke_reason_breakdown_{datetime.now().strftime('%Y%m%d')}.md"
FORCED_SAMPLE_IDS = [11757372]
SAMPLE_SIZE = 5

# 撤销理由证据缺口分类——信号词取自 219 条撤销理由原文逐条归纳。
# 「缺修复前代码」「无代码证据」「diff覆盖不全」「图片证据未入材料」四类
# 属于裁决基准错位：引入单号非必填、图片证据客观存在，缺失辅助信息不构成
# 「证据不足」判据，应按故障单本身能提供的信息裁决（用户裁定口径）。
GAP_PATTERNS: list[tuple[str, str]] = [
    ("证据矛盾", r"(矛盾|不存在结论所述|原文中不存在|本就不参与|结论与证据不符|并非直接)"),
    (
        "缺修复前代码",
        r"(未提供修复前|无.{0,10}修复前|未含修复前|未展示.{0,16}修复前"
        r"|仅(展示|显示|含)修复后"
        r"|无法(确认|证明|核对|验证|直接证明|直接核对|直接验证).{0,14}修复前|修复前.{0,8}原文)",
    ),
    (
        "无代码证据",
        r"(代码 ?diff ?(上下文(窗口)?)?为空|无(任何)?代码 ?diff|未提供(任何)?代码 ?diff"
        r"|无代码(变更|证据|依据))",
    ),
    (
        "diff覆盖不全",
        r"(证据(上下文)?窗口|diff ?上下文(窗口)?(仅|未|不完整|全部为)"
        r"|未包含.{0,25}(的)?(diff|内容|代码)|diff.{0,4}未(展示|包含|涉及)"
        r"|未涉及|与结论无直接(关联|对应)|非代码证据|无法在代码层面验证|不在(提供|证据)"
        r"|diff ?(中|里)无|代码diff中无)",
    ),
    (
        "测试证据缺失",
        r"(测试用例|测试记录|测试报告|测试计划|测试覆盖|测试执行|未(包含|提供)?(任何)?测试)",
    ),
    (
        "图片证据未入材料",
        r"(截图.{0,18}(无法核实|未在|未提供|不在)|截图未提供|截图内容未在"
        r"|(未提供|未在).{0,4}截图(原文|内容)?)",
    ),
    (
        "运行时数据缺失",
        r"(执行计划|性能数据|性能测试|实测|运行(数据|证据|记录)|日志原文|扫描范围|资源占用)",
    ),
    ("文档依据缺失", r"(设计文档|需求原文|评审记录|设计(说明|阶段).{0,12}(原文|记录|评审))"),
]
# 主缺口判定顺序（ cause_type 含「测试」时测试证据缺失优先——验证测试类
# 结论的决定性证据是测试数据而非代码）
GAP_PRIORITY = [
    "证据矛盾",
    "缺修复前代码",
    "无代码证据",
    "diff覆盖不全",
    "测试证据缺失",
    "图片证据未入材料",
    "运行时数据缺失",
    "文档依据缺失",
]
# 三大类归属：裁决基准错位（按用户口径属误撤）/ 数据源缺口 / 正当撤销
GAP_GROUPS: dict[str, str] = {
    "证据矛盾": "正当撤销",
    "测试证据缺失": "数据源缺口",
    "运行时数据缺失": "数据源缺口",
    "文档依据缺失": "数据源缺口",
    "缺修复前代码": "裁决基准错位",
    "无代码证据": "裁决基准错位",
    "diff覆盖不全": "裁决基准错位",
    "图片证据未入材料": "裁决基准错位",
}


def load_records() -> list[dict[str, Any]]:
    files = sorted(OUTPUT_DIR.glob("progress_*.json"))
    return [json.loads(fp.read_text(encoding="utf-8")) for fp in files]


def classify(
    records: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[int], list[int]]:
    """按 conclusion_review 状态分为已复审 / 跳过 / 全专家失败三口径。"""
    reviewed: list[dict[str, Any]] = []
    skipped: list[int] = []
    errored: list[int] = []
    for rec in records:
        review = rec.get("conclusion_review") or {}
        if review.get("reviewer_error"):
            errored.append(int(rec["urId"]))
        elif not review.get("reviewed_at"):
            skipped.append(int(rec["urId"]))
        else:
            reviewed.append(rec)
    return reviewed, skipped, errored


def find_backup_dir() -> Path | None:
    candidates = sorted(OUTPUT_DIR.glob("conclusions_rerun_backup_*"))
    return candidates[-1] if candidates else None


def _revoked_of(rec: dict[str, Any]) -> list[dict[str, Any]]:
    """该单被撤销的结论条目（缺失/None 给空 list）。"""
    return (rec.get("conclusion_review") or {}).get("revoked") or []


def _backup_descriptions(backup: dict[str, Any]) -> set[str]:
    """备份里原始结论的 description 集合。"""
    return {c.get("description", "") for c in backup.get("root_causes") or []}


def _backup_file(rec: dict[str, Any], backup_dir: Path | None) -> Path | None:
    """该单的备份文件路径；目录缺失或文件不存在都返回 None。"""
    if backup_dir is None:
        return None
    fp = backup_dir / f"progress_{rec['urId']}.json"
    return fp if fp.exists() else None


def _backup_mismatch(revoked: list[dict[str, Any]], orig: set[str]) -> int:
    """撤销条目里原文不在备份中的条数。"""
    return sum(1 for r in revoked if r.get("description", "") not in orig)


def _verify_text(mismatch: int, n_revoked: int) -> str:
    """把不一致条数换成文案。"""
    return f"不一致 x{mismatch}" if mismatch else f"一致 x{n_revoked}"


def verify_backup(rec: dict[str, Any], backup_dir: Path | None) -> str:
    """校验撤销条目原文与复审前备份一致（防撤销时篡改原文）。

    返回的五种文案是报告里的既有契约（顺序也是）：
    「未找到备份目录」/「备份缺失」/「无撤销条目」/「不一致 xN」/「一致 xN」。
    """
    if backup_dir is None:
        return "未找到备份目录"
    fp = _backup_file(rec, backup_dir)
    if fp is None:
        return "备份缺失"
    revoked = _revoked_of(rec)
    if not revoked:
        return "无撤销条目"
    orig = _backup_descriptions(json.loads(fp.read_text(encoding="utf-8")))
    return _verify_text(_backup_mismatch(revoked, orig), len(revoked))


def gaps_of(reason: str) -> list[str]:
    """撤销理由命中的全部证据缺口标签（多标签，可空）。"""
    return [label for label, pattern in GAP_PATTERNS if re.search(pattern, reason)]


def primary_gap(reason: str, cause_type: str) -> str:
    """单标签主缺口：测试类结论优先看测试数据，其余按 GAP_PRIORITY，兜底纯推理缺口。"""
    test_pattern = dict(GAP_PATTERNS)["测试证据缺失"]
    if "测试" in cause_type and re.search(test_pattern, reason):
        return "测试证据缺失"
    for label in GAP_PRIORITY:
        pattern = dict(GAP_PATTERNS)[label]
        if re.search(pattern, reason):
            return label
    return "纯推理缺口"


def problem_category_dist(records: list[dict[str, Any]]) -> Counter[str]:
    """故障单业务特征分布（深度根因链路 problem_category，未复审，参考口径）。"""
    counter: Counter[str] = Counter()
    for rec in records:
        deep = rec.get("deep_root_causes") or {}
        counter[str(deep.get("problem_category") or "无深度根因")] += 1
    return counter


def _gap_samples(revocations: list[dict[str, Any]], label: str, n: int = 2) -> list[str]:
    picked = [r for r in revocations if r["primary"] == label][:n]
    return [f"- [{r['urId']}][{r['cause_type']}] {r['reason'][:90]}…" for r in picked]


_GROUPS = ["正当撤销", "数据源缺口", "裁决基准错位"]
_PURE_REASONING = "纯推理缺口"


def _breakdown_counters(revocations: list[dict[str, Any]]) -> dict[str, Counter[str]]:
    """三套计数器：主缺口 / 多标签命中 / 三大类。"""
    primary: Counter[str] = Counter(r["primary"] for r in revocations)
    multi: Counter[str] = Counter()
    group: Counter[str] = Counter()
    for r in revocations:
        multi.update(r["gaps"])
        group[r["group"]] += 1
    return {"primary": primary, "multi": multi, "group": group}


def _breakdown_head(
    revocations: list[dict[str, Any]], counters: dict[str, Counter[str]], total: int
) -> list[str]:
    """标题 + 裁决口径 + 三大类分布。"""
    lines: list[str] = [
        "# 撤销理由证据缺口细分报告",
        "",
        f"> 生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M')} ｜ 撤销条目 {len(revocations)} 条",
        "",
        "## 裁决口径",
        "",
        "引入单号非必填，引入单信息（含修复前代码）只是辅助证据；缺失时应按故障单",
        "本身能提供的信息（描述、截图证据、修复 diff 新增行）裁决，而不是跳过。",
        "据此将撤销理由归为三大类：",
        "",
        "- **正当撤销**：结论与材料内事实矛盾，或断言超出材料所能支撑（宁缺毋滥）；",
        "- **数据源缺口**：验证结论需要测试/监控/文档数据，当前数据源未接入；",
        "- **裁决基准错位**：以「缺修复前代码 / 无代码 diff / diff 覆盖不全 / 截图未入材料」",
        "  这类辅助信息缺失为由撤销——按上述口径属误撤，应通过补全复审材料解决。",
        "",
        "## 三大类分布",
        "",
        "| 大类 | 条数 | 占比 |",
        "|------|------|------|",
    ]
    for group in _GROUPS:
        n = counters["group"].get(group, 0)
        lines.append(f"| {group} | {n} | {n / total:.0%} |")
    return lines


def _breakdown_primary(
    revocations: list[dict[str, Any]], counters: dict[str, Counter[str]], total: int
) -> list[str]:
    """主缺口分布表（空计数不输出行）。"""
    lines = [
        "",
        "## 主缺口分布（单标签）",
        "",
        "| 主缺口 | 条数 | 占比 | 归属 |",
        "|--------|------|------|------|",
    ]
    for label in [*GAP_PRIORITY, _PURE_REASONING]:
        n = counters["primary"].get(label, 0)
        if n:
            lines.append(
                f"| {label} | {n} | {n / total:.0%} | {GAP_GROUPS.get(label, '正当撤销')} |"
            )
    return lines


def _breakdown_multi(counters: dict[str, Counter[str]], total: int) -> list[str]:
    """信号词多标签命中分布（空计数不输出行）。"""
    lines = ["", "## 信号词命中分布（多标签，一条理由可命中多个）", ""]
    for label, _ in GAP_PATTERNS:
        n = counters["multi"].get(label, 0)
        if n:
            lines.append(f"- {label}: {n} 次 ({n / total:.0%})")
    return lines


def _breakdown_samples(
    revocations: list[dict[str, Any]], counters: dict[str, Counter[str]]
) -> list[str]:
    """各主缺口样例。"""
    lines = ["", "## 各主缺口样例（供核验分类质量）", ""]
    for label in [*GAP_PRIORITY, _PURE_REASONING]:
        if not counters["primary"].get(label):
            continue
        lines.append(f"### {label}")
        lines += _gap_samples(revocations, label)
        lines.append("")
    return lines


def _breakdown_reasoning(revocations: list[dict[str, Any]]) -> list[str]:
    """纯推理缺口全量清单。"""
    reasoning_all = [r for r in revocations if r["primary"] == _PURE_REASONING]
    lines = ["## 纯推理缺口全量清单（未命中任何数据缺口信号词）", ""]
    if reasoning_all:
        for r in reasoning_all:
            lines.append(f"- [{r['urId']}][{r['cause_type']}] {r['reason']}")
    else:
        lines.append("-（无）")
    return lines


def _breakdown_categories(
    full_categories: Counter[str],
    all_categories: Counter[str],
    n_full_revoked: int,
    n_records: int,
) -> list[str]:
    """全撤单 vs 全体的 problem_category 对比表。"""
    lines = [
        "",
        "## 全撤单业务特征（深度根因链路 problem_category，未复审，参考口径）",
        "",
        f"全撤 {n_full_revoked} 单 vs 全体 {n_records} 单：",
        "",
        "| problem_category | 全撤单 | 占比 | 全体 | 占比 |",
        "|------------------|--------|------|------|------|",
    ]
    for cat in sorted(set(full_categories) | set(all_categories), key=lambda c: -all_categories[c]):
        f_n = full_categories.get(cat, 0)
        a_n = all_categories.get(cat, 0)
        lines.append(
            f"| {cat} | {f_n} | {f_n / max(n_full_revoked, 1):.0%} "
            f"| {a_n} | {a_n / max(n_records, 1):.0%} |"
        )
    return lines


def _breakdown_tail() -> list[str]:
    """固定文案：改进指向。"""
    return [
        "",
        "## 改进指向（按影响面排序）",
        "",
        "1. **复审材料补删除行**：build_fault_info 仅喂 extract_added_lines（+ 行），",
        "   修复前代码（- 行）从未进入材料——「缺修复前代码」类缺口的系统性根因。",
        "2. **复审材料补 image_evidence**：截图 OCR 文本在 progress 中存在但未进材料，",
        "   「截图无法核实」类撤销可直接消除。",
        "3. **裁决纪律进 prompt**：CONCLUSION_SYSTEM_PROMPT 明确——引入单信息缺失不是",
        "   证据不足的理由，按故障单信息裁决；结论断言超出材料支撑或与材料矛盾时才撤。",
        "4. **数据源建设（长期）**：测试用例/执行记录、性能监控数据接入后，",
        "   「测试证据缺失」「运行时数据缺失」类结论可重审。",
        "",
    ]


def build_breakdown_md(
    revocations: list[dict[str, Any]],
    full_categories: Counter[str],
    all_categories: Counter[str],
    n_full_revoked: int,
    n_records: int,
) -> str:
    """撤销理由证据缺口细分报告（含三类归属、主缺口分布、纯推理缺口全量清单）。"""
    total = max(len(revocations), 1)
    counters = _breakdown_counters(revocations)
    lines = _breakdown_head(revocations, counters, total)
    lines += _breakdown_primary(revocations, counters, total)
    lines += _breakdown_multi(counters, total)
    lines += _breakdown_samples(revocations, counters)
    lines += _breakdown_reasoning(revocations)
    lines += _breakdown_categories(full_categories, all_categories, n_full_revoked, n_records)
    lines += _breakdown_tail()
    return "\n".join(lines)


def _by_revoked_count(rec: dict[str, Any]) -> tuple[int, int]:
    """抽样排序键：撤销条数降序，同数按 urId 升序（保证确定性）。"""
    return (-len(_revoked_of(rec)), int(rec["urId"]))


def _by_item_count(rec: dict[str, Any]) -> tuple[int, int]:
    """抽样排序键：裁决条目数降序，同数按 urId 升序。"""
    items = (rec.get("conclusion_review") or {}).get("items") or []
    return (-len(items), int(rec["urId"]))


def pick_sample(
    reviewed: list[dict[str, Any]],
    full_revoked: list[dict[str, Any]],
    partial: list[dict[str, Any]],
    kept: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """确定性抽样：点名案例 + 全撤x2 + 部分撤x1 + 全保留x1，共 SAMPLE_SIZE 单。"""
    by_id = {int(r["urId"]): r for r in reviewed}
    sample: list[dict[str, Any]] = []
    seen: set[int] = set()

    def take(recs: list[dict[str, Any]], n: int) -> None:
        for rec in recs:
            if n <= 0 or len(sample) >= SAMPLE_SIZE:
                return
            urid = int(rec["urId"])
            if urid in seen:
                continue
            sample.append(rec)
            seen.add(urid)
            n -= 1

    take([by_id[u] for u in FORCED_SAMPLE_IDS if u in by_id], len(FORCED_SAMPLE_IDS))
    take(sorted(full_revoked, key=_by_revoked_count), 2)
    take(sorted(partial, key=_by_revoked_count), 1)
    take(sorted(kept, key=_by_item_count), 1)
    return sample


def _sample_head(sample: list[dict[str, Any]]) -> list[str]:
    """UAT 材料的标题与比对要点（固定文案 + 抽样单数）。"""
    return [
        "# 复盘结论重审 UAT 抽样比对材料",
        "",
        f"> 生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M')} ｜ 抽样 {len(sample)} 单",
        "> 抽样规则: 用户点名 11757372 + 撤销条数最多全撤 x2 + 部分撤 x1 + 全保留 x1",
        "",
        "## 比对要点",
        "",
        "1. 撤销是否误撤——原结论所引证据是否其实足以支撑结论；",
        "2. 撤销理由是否成立——理由是否指出结论中缺乏原文依据的具体断言；",
        "3. 保留条目是否本应撤销——结论是否同样存在无证据支撑的推断成分；",
        "4. 撤销仅标记 pending_rebuild 待人工重建，原结论已存备份，可随时恢复。",
        "",
    ]


def _verdict_table(items: list[dict[str, Any]]) -> list[str]:
    """裁决摘要表。"""
    lines = [
        "### 裁决摘要",
        "",
        "| # | 结论类型 | 最终裁决 | 共识 | 轮数 |",
        "|---|----------|----------|------|------|",
    ]
    for j, it in enumerate(items, 1):
        lines.append(
            f"| {j} | {it.get('cause_type', '?')} | {it.get('final_verdict', '?')} "
            f"| {it.get('consensus', '?')} | {it.get('rounds', '?')} |"
        )
    lines.append("")
    return lines


def _evidence_lines(ev: list[Any]) -> list[str]:
    """ "原结论所引证据"清单；无证据返回空列表（整段不输出）。"""
    if not ev:
        return []
    return ["- 原结论所引证据:", *(f"  {k}. {e}" for k, e in enumerate(ev, 1))]


def _revoked_block(revoked: list[dict[str, Any]]) -> list[str]:
    """被撤销结论段（原文 + 撤销理由 + 所引证据）。空入参返回空列表。"""
    if not revoked:
        return []
    lines = ["### 被撤销的结论（原文 + 撤销理由）", ""]
    for j, rev in enumerate(revoked, 1):
        lines.append(f"**{j}. [{rev.get('cause_type', '?')}] 原结论**")
        lines.append("")
        lines.append(str(rev.get("description", "")))
        lines.append("")
        lines.append(f"- 复审裁决: {rev.get('conclusion_verdict', '?')}")
        lines.append(f"- 撤销理由: {rev.get('conclusion_reason', '')}")
        lines += _evidence_lines(rev.get("evidence") or [])
        lines.append("")
    return lines


def _confirmed_reasons(items: list[dict[str, Any]]) -> list[str]:
    """保留理由列表。"""
    confirmed = [it for it in items if it.get("final_verdict") == "confirmed"]
    return [f"- 保留理由[{it.get('cause_type', '?')}]: {it.get('reason', '')}" for it in confirmed]


def _kept_block(kept_causes: list[dict[str, Any]], items: list[dict[str, Any]]) -> list[str]:
    """被保留结论段。空入参返回空列表。"""
    if not kept_causes:
        return []
    lines = ["### 被保留的结论（原文 + 保留理由）", ""]
    for j, c in enumerate(kept_causes, 1):
        lines.append(f"**{j}. [{c.get('cause_type', '?')}] 结论（保留）**")
        lines.append("")
        lines.append(str(c.get("description", "")))
        lines.append("")
    lines += _confirmed_reasons(items)
    lines.append("")
    return lines


def _sample_block(idx: int, rec: dict[str, Any], backup_dir: Path | None) -> list[str]:
    """单个样本的整段。"""
    review = rec.get("conclusion_review") or {}
    items = review.get("items") or []
    revoked = review.get("revoked") or []
    lines = [f"## 样本 {idx}: {rec['urId']} {rec.get('title', '')}", ""]
    lines.append(
        f"- 复审状态: {review.get('conclusion_status', '?')} ｜ "
        f"裁决 {len(items)} 条 / 撤销 {len(revoked)} 条 ｜ "
        f"备份原文校验: {verify_backup(rec, backup_dir)}"
    )
    lines.append("")
    lines += _verdict_table(items)
    lines += _revoked_block(revoked)
    lines += _kept_block(rec.get("root_causes") or [], items)
    lines += ["---", ""]
    return lines


def build_sample_md(sample: list[dict[str, Any]], backup_dir: Path | None) -> str:
    """UAT 抽样比对材料全文。段落顺序即输出结构。"""
    lines = _sample_head(sample)
    for idx, rec in enumerate(sample, 1):
        lines += _sample_block(idx, rec, backup_dir)
    return "\n".join(lines)


def _revocation_entry(rec: dict[str, Any], rev: dict[str, Any]) -> dict[str, Any]:
    """一条撤销记录（供细分报告用）。"""
    reason = str(rev.get("conclusion_reason", ""))
    cause_type = str(rev.get("cause_type", ""))
    primary = primary_gap(reason, cause_type)
    return {
        "urId": rec["urId"],
        "cause_type": cause_type,
        "reason": reason,
        "gaps": gaps_of(reason),
        "primary": primary,
        "group": GAP_GROUPS.get(primary, "正当撤销"),
    }


def _bucket_of(items: list[Any], revoked: list[Any]) -> str:
    """按撤销比例给单据分桶：全撤 / 部分撤 / 全保留。"""
    if items and len(revoked) == len(items):
        return "full"
    return "partial" if revoked else "kept"


def _merge_record(
    rec: dict[str, Any],
    buckets: dict[str, list[dict[str, Any]]],
    verdicts: Counter[str],
    statuses: Counter[str],
    revocations: list[dict[str, Any]],
) -> tuple[int, int]:
    """把一条已复审单据并入各累加器，返回它的 (条目数, 撤销数)。"""
    review = rec["conclusion_review"]
    items = review.get("items") or []
    revoked = review.get("revoked") or []
    statuses[str(review.get("conclusion_status", "unknown"))] += 1
    for it in items:
        verdicts[str(it.get("final_verdict", "unknown"))] += 1
    buckets[_bucket_of(items, revoked)].append(rec)
    for rev in revoked:
        revocations.append(_revocation_entry(rec, rev))
    return len(items), len(revoked)


def collect_stats(reviewed: list[dict[str, Any]]) -> dict[str, Any]:
    """遍历已复审单据，统计条目数/裁决分布/撤销明细与三种分桶。

    分桶键 `full` / `partial` / `kept` 的顺序不影响输出，但**分类判据不能改**：
    `items` 为空时既不算全撤也不算部分撤，会落进 `kept`（原实现即如此）。
    """
    buckets: dict[str, list[dict[str, Any]]] = {"full": [], "partial": [], "kept": []}
    verdicts: Counter[str] = Counter()
    statuses: Counter[str] = Counter()
    revocations: list[dict[str, Any]] = []
    totals = [_merge_record(rec, buckets, verdicts, statuses, revocations) for rec in reviewed]
    return {
        "buckets": buckets,
        "verdicts": verdicts,
        "statuses": statuses,
        "revocations": revocations,
        "total_items": sum(n_items for n_items, _ in totals),
        "total_revoked": sum(n_rev for _, n_rev in totals),
    }


def _print_counts(
    records: list[dict[str, Any]],
    reviewed: list[dict[str, Any]],
    skipped: list[int],
    errored: list[int],
    stats: dict[str, Any],
) -> None:
    """控制台：条目级统计。顺序与文案是既有输出契约。"""
    total_items = stats["total_items"]
    total_revoked = stats["total_revoked"]
    ratio = total_revoked / total_items if total_items else 0.0
    buckets = stats["buckets"]
    print(f"progress 文件总数: {len(records)}")
    print(f"已复审: {len(reviewed)}")
    print(f"跳过(无结论/未复审): {len(skipped)} {skipped}")
    print(f"全专家失败: {len(errored)} {errored}")
    print(
        f"结论条目: {total_items} ｜ 撤销 {total_revoked} 条 ({ratio:.0%}) ｜ "
        f"保留 {total_items - total_revoked} 条"
    )
    print(
        f"全撤单: {len(buckets['full'])} ｜ 部分撤单: {len(buckets['partial'])} "
        f"｜ 全保留单: {len(buckets['kept'])}"
    )
    print(f"final_verdict 分布: {dict(stats['verdicts'])}")
    print(f"conclusion_status 分布: {dict(stats['statuses'])}")


def _print_groups(revocations: list[dict[str, Any]]) -> None:
    """控制台：撤销理由三大类分布。"""
    group_counter: Counter[str] = Counter(r["group"] for r in revocations)
    n_rev = max(len(revocations), 1)
    print(
        "撤销理由三大类: "
        + " ｜ ".join(f"{g} {n}条({n / n_rev:.0%})" for g, n in group_counter.most_common())
    )


def write_reports(
    records: list[dict[str, Any]],
    reviewed: list[dict[str, Any]],
    stats: dict[str, Any],
) -> None:
    """落盘两份 md：缺口细分报告 + UAT 抽样材料。"""
    revocations = stats["revocations"]
    buckets = stats["buckets"]
    full_revoked = buckets["full"]
    BREAKDOWN_REPORT.write_text(
        build_breakdown_md(
            revocations,
            problem_category_dist(full_revoked),
            problem_category_dist(records),
            len(full_revoked),
            len(records),
        ),
        encoding="utf-8",
    )
    print(f"细分报告: {BREAKDOWN_REPORT}")
    sample = pick_sample(reviewed, full_revoked, buckets["partial"], buckets["kept"])
    SAMPLE_REPORT.write_text(build_sample_md(sample, find_backup_dir()), encoding="utf-8")
    print(f"UAT 抽样材料: {SAMPLE_REPORT}")


def main() -> None:
    records = load_records()
    reviewed, skipped, errored = classify(records)
    stats = collect_stats(reviewed)
    _print_counts(records, reviewed, skipped, errored, stats)
    _print_groups(stats["revocations"])
    write_reports(records, reviewed, stats)


if __name__ == "__main__":
    main()
