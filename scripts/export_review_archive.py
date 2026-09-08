"""复盘数据归档导出脚本：将 181 单 AI 复盘结论永久归档，防范重构期间数据丢失。

产物结构（默认输出至工作区根 `复盘数据归档-YYYYMMDD/`）:
    复盘数据汇总.xlsx        8 个 sheet 的全量结构化数据（总览/根因/证据/深度根因/
                             改进措施/规范关联/人工对比/汇总统计）
    html/index.html          181 单索引总表（含统计卡与产品线/复核状态筛选）
    html/reports/*.html      每单完整复盘报告（含证据链、分层根因、复核意见）
    json/*.json              progress_*.json 备份 + 汇总 JSON（已剔除自评打分字段）
    cos_images/              图片证据本地副本
    批次汇总报告/            批次级 md 汇总报告副本
    manifest.tsv             全部文件 sha256 清单（完整性校验）

数据清洗纪律: LLM 自评置信度/similarity 打分（labels.confidence、
standard_matches.confidence/similarity）已被确认未校准、易产生反向误导，
全部产物（Excel/HTML/JSON）一律剔除，只保留经过 Delphi 复核验证的结论。

用法:
    python scripts/export_review_archive.py [--output-dir DIR] [--no-zip] [--no-html]
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import shutil
from collections import Counter
from datetime import datetime
from pathlib import Path

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).parent.parent
OUT_DIR = ROOT / "output"
ARCHIVE_JSONS = [
    "ai_vs_manual_comparison.json",
    "product_line_map.json",
    "clustering_result.json",
    "batches.json",
]
SUMMARY_MDS = ["复盘分析汇总.md", "复盘综合分析报告.md", "泄漏缺陷复盘总结报告（交叉校验版）.md"]
CELL_LIMIT = 30000
ILLEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


CONFIDENCE_KEYS = {"confidence", "similarity"}


def strip_scores(node: object) -> object:
    """递归剔除 LLM 自评打分字段（confidence/similarity）。

    依据既有结论：自评置信度未经校准、易产生反向误导，不视为验证过的信息。
    """
    if isinstance(node, dict):
        return {k: strip_scores(v) for k, v in node.items() if k not in CONFIDENCE_KEYS}
    if isinstance(node, list):
        return [strip_scores(x) for x in node]
    return node


def clean(s: object, limit: int = CELL_LIMIT) -> str:
    """清洗为 Excel/HTML 安全文本：去控制字符、超长截断。"""
    text = ILLEGAL.sub("", "" if s is None else str(s))
    if len(text) > limit:
        text = text[:limit] + f"…[已截断,原文{len(text)}字符]"
    return text


def sha256_of(fp: Path) -> str:
    digest = hashlib.sha256()
    with fp.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_data() -> tuple[dict[str, dict], dict[str, dict]]:
    """读取 progress 明细与对比明细，返回 (ai: urId->data, comp_detail)。"""
    ai: dict[str, dict] = {}
    for fp in sorted(OUT_DIR.glob("progress_*.json")):
        try:
            data = json.loads(fp.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            print(f"[warn] 跳过非法JSON: {fp.name}")
            continue
        urid = str(data.get("urId", "")).strip()
        if urid:
            ai[urid] = data
    comp_file = OUT_DIR / "ai_vs_manual_comparison.json"
    detail: dict[str, dict] = {}
    if comp_file.exists():
        comp = json.loads(comp_file.read_text(encoding="utf-8"))
        detail = {d["urId"]: d for d in comp.get("detail", [])}
    return ai, detail


def verdict_summary(verdicts: list[str]) -> str:
    if not verdicts:
        return ""
    counts = Counter(verdicts)
    return "，".join(f"{k}×{v}" for k, v in counts.most_common())


# ---------------------------------------------------------------------------
# Excel 导出
# ---------------------------------------------------------------------------

HEADER_FILL = PatternFill("solid", fgColor="D9E2F3")
HEADER_FONT = Font(bold=True)
WRAP = Alignment(wrap_text=True, vertical="top")


def _write_sheet(
    wb: openpyxl.Workbook, name: str, headers: list[str], rows: list[list], widths: list[int]
) -> None:
    ws = wb.create_sheet(name)
    ws.append(headers)
    for cell in ws[1]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
    for row in rows:
        ws.append(row)
    for cell in ws[1]:
        cell.alignment = WRAP
    for i, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions


def export_excel(ai: dict[str, dict], detail: dict[str, dict], xlsx_path: Path) -> None:
    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    # Sheet1 总览
    rows = []
    for urid, d in ai.items():
        c = detail.get(urid, {})
        rows.append(
            [
                urid,
                clean(c.get("title") or d.get("title")),
                c.get("product_line", ""),
                c.get("ai_main_stage", ""),
                "，".join(c.get("ai_stage_labels", [])),
                c.get("manual_stage", ""),
                c.get("stage_match") or "—",
                c.get("stage_match_lenient") or "—",
                "，".join(c.get("ai_cause_types", [])),
                c.get("ai_problem_category", ""),
                verdict_summary(c.get("ai_verdicts", [])),
                len(d.get("improvements") or []),
                len(d.get("standard_matches") or []),
                "是" if d.get("deep_root_causes") else "否",
                "，".join(
                    sorted({str(lb.get("category", "")).strip() for lb in d.get("labels") or []})
                ),
                d.get("processing_time", ""),
                d.get("deep_analyzed_at", ""),
            ]
        )
    _write_sheet(
        wb,
        "总览",
        [
            "urId",
            "标题",
            "产品线",
            "AI主阶段",
            "AI全部阶段标签",
            "人工引入阶段",
            "阶段一致-严格",
            "阶段一致-宽容",
            "AI根因类型",
            "问题大类",
            "复核结论",
            "改进措施数",
            "规范关联数",
            "深度分析",
            "标签category清单",
            "处理耗时秒",
            "深度分析时间",
        ],
        rows,
        [10, 40, 8, 9, 22, 11, 12, 12, 26, 10, 20, 9, 9, 8, 24, 9, 18],
    )

    # Sheet2 根因明细
    rows = []
    for urid, d in ai.items():
        for rc in d.get("root_causes") or []:
            rows.append(
                [
                    urid,
                    clean(detail.get(urid, {}).get("title") or d.get("title")),
                    clean(rc.get("cause_type")),
                    clean(rc.get("description")),
                    clean(rc.get("conclusion_verdict")),
                    clean(rc.get("conclusion_reason")),
                ]
            )
    _write_sheet(
        wb,
        "根因明细",
        ["urId", "标题", "根因类型", "根因描述", "初判", "复核理由"],
        rows,
        [10, 30, 12, 80, 12, 60],
    )

    # Sheet3 证据明细
    rows = []
    for urid, d in ai.items():
        for rc in d.get("root_causes") or []:
            for i, ev in enumerate(rc.get("evidence") or [], start=1):
                rows.append([urid, clean(rc.get("cause_type")), i, clean(ev)])
    _write_sheet(
        wb, "证据明细", ["urId", "根因类型", "证据序号", "证据原文"], rows, [10, 14, 8, 110]
    )

    # Sheet4 深度根因
    rows = []
    for urid, d in ai.items():
        deep = d.get("deep_root_causes") or {}
        if not deep:
            continue
        base = [urid, clean(deep.get("problem_category")), clean(deep.get("initial_cause"))]
        checklists = "；".join(str(x) for x in deep.get("checklist_recommendations") or [])
        req = deep.get("requirement_check") or {}
        layers = deep.get("deep_root_causes") or []
        if not layers:
            rows.append(base + ["", "", "", clean(checklists), clean(req.get("conclusion"))])
        for layer in layers:
            rows.append(
                base
                + [
                    clean(layer.get("layer")),
                    clean(layer.get("root_cause")),
                    clean(layer.get("why_reason")),
                    clean(layer.get("evidence")),
                    clean(checklists),
                    clean(req.get("conclusion")),
                ]
            )
    _write_sheet(
        wb,
        "深度根因",
        [
            "urId",
            "问题大类",
            "初始根因",
            "分析层面",
            "层根因",
            "追问链",
            "层证据",
            "checklist建议",
            "需求/测试核查结论",
        ],
        rows,
        [10, 10, 50, 10, 50, 70, 50, 40, 50],
    )

    # Sheet5 改进措施
    rows = []
    for urid, d in ai.items():
        for imp in d.get("improvements") or []:
            rows.append(
                [
                    urid,
                    clean(imp.get("root_cause")),
                    clean(imp.get("measure")),
                    clean(imp.get("acceptance_criteria")),
                    clean(imp.get("expected_impact")),
                    clean(imp.get("priority")),
                    clean(imp.get("category")),
                    "，".join(str(r) for r in imp.get("rule_ids") or []),
                ]
            )
    _write_sheet(
        wb,
        "改进措施",
        ["urId", "对应根因", "措施", "验收标准", "预期影响", "优先级", "类别", "关联规则"],
        rows,
        [10, 20, 40, 40, 30, 8, 10, 12],
    )

    # Sheet6 规范关联（剔除 confidence/similarity 自评打分列）
    rows = []
    for urid, d in ai.items():
        for sm in d.get("standard_matches") or []:
            rows.append(
                [
                    urid,
                    clean(sm.get("rule_id")),
                    clean(sm.get("rule_title")),
                    clean(sm.get("category")),
                    clean(sm.get("subcategory")),
                    clean(sm.get("level")),
                    clean(sm.get("relation")),
                    clean(sm.get("evidence")),
                ]
            )
    _write_sheet(
        wb,
        "规范关联",
        ["urId", "规则号", "规则标题", "类别", "子类", "级别", "关系", "关联证据"],
        rows,
        [10, 10, 34, 12, 12, 8, 9, 50],
    )

    # Sheet7 人工对比
    rows = []
    for urid, c in detail.items():
        rows.append(
            [
                urid,
                clean(c.get("title")),
                c.get("product_line", ""),
                clean(c.get("manual_stage")),
                clean(c.get("manual_reason")),
                clean(c.get("manual_improvement")),
                c.get("ai_main_stage", ""),
                "，".join(c.get("ai_stage_labels", [])),
                "，".join(c.get("ai_cause_types", [])),
                c.get("ai_problem_category", ""),
                verdict_summary(c.get("ai_verdicts", [])),
                c.get("stage_match") or "—",
                c.get("stage_match_lenient") or "—",
            ]
        )
    _write_sheet(
        wb,
        "人工对比",
        [
            "urId",
            "标题",
            "产品线",
            "人工引入阶段",
            "人工泄漏原因",
            "人工改进措施",
            "AI主阶段",
            "AI阶段标签",
            "AI根因类型",
            "AI问题大类",
            "AI复核",
            "一致-严格",
            "一致-宽容",
        ],
        rows,
        [10, 30, 8, 11, 70, 50, 9, 22, 26, 10, 18, 11, 11],
    )

    # Sheet8 图片证据
    rows = []
    for urid, d in ai.items():
        ev = d.get("image_evidence") or ""
        if ev:
            rows.append([urid, clean(d.get("title")), len(ev), clean(ev)])
    _write_sheet(
        wb, "图片证据分析", ["urId", "标题", "文本长度", "图片取证分析全文"], rows, [10, 30, 9, 110]
    )

    wb.save(xlsx_path)
    print(f"Excel 已生成: {xlsx_path.name}（sheets={len(wb.sheetnames)}）")


# ---------------------------------------------------------------------------
# HTML 导出
# ---------------------------------------------------------------------------

CSS = """
body{font-family:'Microsoft YaHei',system-ui,sans-serif;margin:0;background:#f5f6f8;color:#24292f}
.wrap{max-width:1200px;margin:0 auto;padding:16px}
h1{font-size:20px} h2{font-size:16px;border-left:4px solid #4a6fa5;padding-left:8px;margin:24px 0 8px}
table{border-collapse:collapse;width:100%;background:#fff;font-size:13px}
th,td{border:1px solid #d0d7de;padding:6px 8px;text-align:left;vertical-align:top}
th{background:#eef2f7;position:sticky;top:0}
.badge{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;margin-right:4px}
.b-line{background:#eaeef2}.b-confirmed{background:#d4edda;color:#155724}
.b-diverged{background:#fff3cd;color:#856404}.b-insuff{background:#f8d7da;color:#721c24}
.card{display:inline-block;background:#fff;border:1px solid #d0d7de;border-radius:8px;padding:10px 18px;margin:4px;text-align:center}
.card b{display:block;font-size:22px}
ol.ev li{margin:4px 0}
pre{background:#f6f8fa;border:1px solid #d0d7de;border-radius:6px;padding:10px;white-space:pre-wrap;word-break:break-word;font-size:12px}
details{margin:6px 0} summary{cursor:pointer;color:#4a6fa5}
.filters button{margin:2px;padding:3px 10px;border:1px solid #d0d7de;background:#fff;border-radius:4px;cursor:pointer}
.filters button.on{background:#4a6fa5;color:#fff}
"""


def _esc(s: object) -> str:
    return html.escape(clean(s, limit=CELL_LIMIT))


def _table(headers: list[str], rows: list[list[object]]) -> str:
    parts = [
        "<table><thead><tr>"
        + "".join(f"<th>{_esc(h)}</th>" for h in headers)
        + "</tr></thead><tbody>"
    ]
    for row in rows:
        parts.append(
            "<tr>"
            + "".join(
                f"<td>{v if isinstance(v, str) and v.startswith('<') else _esc(v)}</td>"
                for v in row
            )
            + "</tr>"
        )
    parts.append("</tbody></table>")
    return "".join(parts)


def render_report(urid: str, d: dict, c: dict) -> str:
    t = d.get("title") or c.get("title", "")
    sec: list[str] = []

    labels = d.get("labels") or []
    sec.append(
        "<h2>技术标签</h2>"
        + _table(
            ["名称", "类别", "说明"],
            [[lb.get("name"), lb.get("category"), lb.get("description")] for lb in labels],
        )
    )

    rcs = d.get("root_causes") or []
    rc_html: list[str] = []
    for i, rc in enumerate(rcs, start=1):
        verdict = str(rc.get("conclusion_verdict") or "")
        cls = (
            "b-confirmed"
            if verdict == "confirmed"
            else ("b-diverged" if verdict == "diverged" else "b-insuff")
        )
        ev_items = "".join(f"<li>{_esc(e)}</li>" for e in rc.get("evidence") or [])
        rc_html.append(
            f"<div class='card' style='width:100%;text-align:left'><b style='font-size:14px'>"
            f"根因{i}：{_esc(rc.get('cause_type'))} <span class='badge {cls}'>{_esc(verdict)}</span></b>"
            f"<p>{_esc(rc.get('description'))}</p>"
            f"<p><b>证据：</b></p><ol class='ev'>{ev_items}</ol>"
            f"<p><b>复核理由：</b>{_esc(rc.get('conclusion_reason'))}</p></div>"
        )
    sec.append("<h2>根因结论</h2>" + ("".join(rc_html) or "<p>无</p>"))

    deep = d.get("deep_root_causes") or {}
    if deep:
        layers = deep.get("deep_root_causes") or []
        sec.append(
            "<h2>深度分层根因</h2>"
            f"<p><b>问题大类：</b>{_esc(deep.get('problem_category'))}｜<b>初始根因：</b>{_esc(deep.get('initial_cause'))}</p>"
            + _table(
                ["层面", "层根因", "追问链", "证据"],
                [
                    [
                        lb.get("layer"),
                        lb.get("root_cause"),
                        lb.get("why_reason"),
                        lb.get("evidence"),
                    ]
                    for lb in layers
                ],
            )
            + "<h3>防复发 checklist 建议</h3><ol class='ev'>"
            + "".join(f"<li>{_esc(x)}</li>" for x in deep.get("checklist_recommendations") or [])
            + "</ol>"
        )
        req = deep.get("requirement_check") or {}
        if req:
            sec.append(
                _table(
                    ["需求源头核查", "测试覆盖核查", "结论"],
                    [
                        [
                            req.get("rule_defined_in_requirement"),
                            req.get("test_covered"),
                            req.get("conclusion"),
                        ]
                    ],
                )
            )

    imps = d.get("improvements") or []
    sec.append(
        "<h2>改进措施</h2>"
        + (
            _table(
                ["对应根因", "措施", "验收标准", "预期影响", "优先级"],
                [
                    [
                        im.get("root_cause"),
                        im.get("measure"),
                        im.get("acceptance_criteria"),
                        im.get("expected_impact"),
                        im.get("priority"),
                    ]
                    for im in imps
                ],
            )
            if imps
            else "<p>无</p>"
        )
    )

    sms = d.get("standard_matches") or []
    sec.append(
        "<h2>研发规范关联</h2>"
        + (
            _table(
                ["规则号", "规则标题", "级别", "关系", "关联证据"],
                [
                    [
                        sm.get("rule_id"),
                        sm.get("rule_title"),
                        sm.get("level"),
                        sm.get("relation"),
                        sm.get("evidence"),
                    ]
                    for sm in sms
                ],
            )
            if sms
            else "<p>无</p>"
        )
    )

    cca = d.get("code_change_analysis") or {}
    if cca:
        s = cca.get("summary") or {}
        sec.append(
            "<h2>代码变更分析</h2>"
            f"<p>提交 {s.get('total_commits')} 次｜文件 {s.get('total_files_changed')} 个｜新增 {cca.get('diff_stats', {}).get('total_added')} 行｜删除 {cca.get('diff_stats', {}).get('total_removed')} 行</p>"
            f"<details><summary>变更分析文本</summary><pre>{_esc(cca.get('analysis_text'))}</pre></details>"
        )

    img_ev = d.get("image_evidence") or ""
    if img_ev:
        sec.append(
            f"<h2>图片证据取证</h2><details><summary>展开图片分析全文</summary><pre>{_esc(img_ev)}</pre></details>"
        )

    cr = d.get("conclusion_review") or {}
    if cr:
        ops_rows = []
        for it in cr.get("items") or []:
            for op in it.get("opinions") or []:
                ops_rows.append(
                    [
                        it.get("cause_type"),
                        op.get("reviewer"),
                        f"第{op.get('round')}轮",
                        op.get("verdict"),
                        op.get("reason"),
                        op.get("key_evidence"),
                    ]
                )
        if ops_rows:
            sec.append(
                "<h2>多专家复核意见</h2>"
                + _table(["根因", "复核角色", "轮次", "判定", "理由", "关键证据"], ops_rows)
            )

    badges = ""
    vs = verdict_summary(c.get("ai_verdicts", []))
    if vs:
        badges += f"<span class='badge b-line'>复核：{_esc(vs)}</span>"
    if c.get("stage_match"):
        badges += f"<span class='badge b-line'>人工阶段：{_esc(c.get('manual_stage'))}｜一致(严格)：{_esc(c.get('stage_match'))}</span>"
    return (
        f"<!DOCTYPE html><html lang='zh'><head><meta charset='utf-8'>"
        f"<title>{_esc(urid)} {_esc(t)}</title><style>{CSS}</style></head><body><div class='wrap'>"
        f"<h1>[{_esc(urid)}] {_esc(t)}</h1>"
        f"<p><span class='badge b-line'>产品线：{_esc(c.get('product_line') or '—')}</span>"
        f"<span class='badge b-line'>AI主阶段：{_esc(c.get('ai_main_stage') or '—')}</span>{badges}"
        f"<span class='badge b-line'>分析耗时：{_esc(d.get('processing_time'))}s｜{_esc(d.get('deep_analyzed_at'))}</span></p>"
        + "".join(sec)
        + "</div></body></html>"
    )


def render_index(ai: dict[str, dict], detail: dict[str, dict], stats: dict) -> str:
    all_verdicts = [v for c in detail.values() for v in c.get("ai_verdicts", [])]
    vc = Counter(all_verdicts)
    total_v = sum(vc.values()) or 1
    cards = (
        f"<div class='card'><b>{stats['total']}</b>故障单</div>"
        f"<div class='card'><b>{stats['lines']}</b>产品线</div>"
        f"<div class='card'><b>{vc.get('confirmed', 0) / total_v:.0%}</b>结论复核confirmed</div>"
        f"<div class='card'><b>{stats['deep']}</b>深度分析覆盖</div>"
        f"<div class='card'><b>{stats['imps']}</b>改进措施条数</div>"
    )
    filters = sorted({c.get("product_line", "") for c in detail.values()})
    btns = "<button class='on' onclick='flt(this,\"all\")'>全部</button>" + "".join(
        f"<button onclick='flt(this,\"{_esc(f)}\")'>{_esc(f)}</button>" for f in filters if f
    )
    rows = []
    for urid in sorted(ai, key=int):
        c = detail.get(urid, {})
        vs = verdict_summary(c.get("ai_verdicts", []))
        rows.append(
            [
                f"<a href='reports/progress_{urid}.html'>{urid}</a>",
                c.get("title") or ai[urid].get("title", ""),
                c.get("product_line", ""),
                c.get("ai_main_stage", ""),
                "，".join(c.get("ai_cause_types", [])),
                c.get("ai_problem_category", ""),
                vs,
                c.get("stage_match") or "—",
            ]
        )
    table = _table(
        [
            "单号",
            "标题",
            "产品线",
            "AI主阶段",
            "根因类型",
            "问题大类",
            "复核结论",
            "与人工一致(严格)",
        ],
        rows,
    )
    return (
        f"<!DOCTYPE html><html lang='zh'><head><meta charset='utf-8'><title>新电泄漏缺陷 AI 复盘归档索引</title>"
        f"<style>{CSS}</style></head><body><div class='wrap'>"
        f"<h1>新电泄漏缺陷专项复盘 · AI 归档索引</h1>"
        f"<p>生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}｜数据源：output/progress_*.json 快照</p>"
        f"<div>{cards}</div>"
        f"<p class='filters'>按产品线筛选：{btns}</p>"
        f"{table}"
        f"<script>function flt(btn,key){{document.querySelectorAll('.filters button').forEach(b=>b.classList.remove('on'));"
        f"btn.classList.add('on');document.querySelectorAll('tbody tr').forEach(tr=>{{"
        f"tr.style.display=(key==='all'||tr.cells[2].textContent===key)?'':'none';}});}}</script>"
        f"</div></body></html>"
    )


def export_html(ai: dict[str, dict], detail: dict[str, dict], html_dir: Path) -> None:
    reports = html_dir / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    for urid, d in ai.items():
        page = render_report(urid, d, detail.get(urid, {}))
        (reports / f"progress_{urid}.html").write_text(page, encoding="utf-8")
    total = len(ai)
    deep = sum(1 for d in ai.values() if d.get("deep_root_causes"))
    imps = sum(len(d.get("improvements") or []) for d in ai.values())
    stats = {"total": total, "deep": deep, "imps": imps, "lines": 3}
    (html_dir / "index.html").write_text(render_index(ai, detail, stats), encoding="utf-8")
    print(f"HTML 已生成: index.html + {total} 个单据详情")


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


def write_manifest(archive_dir: Path) -> None:
    lines = ["file\tsize_bytes\tsha256"]
    for fp in sorted(archive_dir.rglob("*")):
        if fp.is_file() and fp.name != "manifest.tsv":
            lines.append(
                f"{fp.relative_to(archive_dir).as_posix()}\t{fp.stat().st_size}\t{sha256_of(fp)}"
            )
    (archive_dir / "manifest.tsv").write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="复盘数据归档导出")
    parser.add_argument("--output-dir", default=str(ROOT / f"复盘数据归档-{datetime.now():%Y%m%d}"))
    parser.add_argument("--no-zip", action="store_true", help="不生成 zip 分发包")
    parser.add_argument("--no-html", action="store_true", help="跳过 HTML 导出")
    args = parser.parse_args()
    archive = Path(args.output_dir)
    archive.mkdir(parents=True, exist_ok=True)

    ai, detail = load_data()
    print(f"载入 progress: {len(ai)} 单；对比明细: {len(detail)} 单")

    # 1. JSON 备份（写入前剔除自评打分字段，output/ 原始文件不受影响）
    json_dir = archive / "json"
    json_dir.mkdir(exist_ok=True)
    n_json = 0
    for fp in OUT_DIR.glob("progress_*.json"):
        try:
            data = json.loads(fp.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            print(f"[warn] 跳过非法JSON: {fp.name}")
            continue
        (json_dir / fp.name).write_text(
            json.dumps(strip_scores(data), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        n_json += 1
    for name in ARCHIVE_JSONS:
        fp = OUT_DIR / name
        if fp.exists():
            try:
                data = json.loads(fp.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                print(f"[warn] 跳过非法JSON: {name}")
                continue
            (json_dir / name).write_text(
                json.dumps(strip_scores(data), ensure_ascii=False, indent=2), encoding="utf-8"
            )
    print(
        f"JSON 备份: progress×{n_json} + 汇总×{len(ARCHIVE_JSONS)}（confidence/similarity 已剔除）"
    )

    # 2. 图片证据
    cos_src = OUT_DIR / "cos_images"
    if cos_src.exists():
        shutil.copytree(cos_src, archive / "cos_images", dirs_exist_ok=True)

    # 3. 批次汇总 md
    md_dir = archive / "批次汇总报告"
    md_dir.mkdir(exist_ok=True)
    for name in SUMMARY_MDS:
        fp = OUT_DIR / name
        if fp.exists():
            shutil.copy2(fp, md_dir / name)
        else:
            print(f"[warn] 批次汇总不存在: {name}")

    # 4. Excel
    export_excel(ai, detail, archive / "复盘数据汇总.xlsx")

    # 5. HTML
    if not args.no_html:
        export_html(ai, detail, archive / "html")

    # 6. manifest
    write_manifest(archive)
    n_files = sum(1 for p in archive.rglob("*") if p.is_file())
    print(f"归档完成: {archive}（共 {n_files} 个文件，manifest.tsv 已生成）")

    # 7. zip 分发包（生成于工作区根，与归档目录平级）
    if not args.no_zip:
        zip_path = shutil.make_archive(
            str(archive.parent / archive.name),
            "zip",
            root_dir=archive.parent,
            base_dir=archive.name,
        )
        print(f"zip 分发包: {zip_path}")


if __name__ == "__main__":
    main()
