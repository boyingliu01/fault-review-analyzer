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


def _strip_mapping(node: dict) -> dict:
    """dict 分支：逐值递归，键在打分字段集合里则整条丢弃。"""
    return {k: strip_scores(v) for k, v in node.items() if k not in CONFIDENCE_KEYS}


def strip_scores(node: object) -> object:
    """递归剔除 LLM 自评打分字段（confidence/similarity）。

    依据既有结论：自评置信度未经校准、易产生反向误导，不视为验证过的信息。
    dict 与 list 各走一条分支，其它类型（含 None/数字/字符串）原样返回。
    """
    if isinstance(node, dict):
        return _strip_mapping(node)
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
        data = _read_json(fp)
        if data is None:
            continue
        urid = str(data.get("urId", "")).strip()
        if urid:
            ai[urid] = data
    return ai, _load_comparison_detail()


def _read_json(fp: Path) -> dict | None:
    """读 JSON；非法时打警告返回 None。

    与 `_read_json_or_warn` 的唯一区别是**解析失败必须打 `[warn]` 这一条**（progress
    明细来自分析流水线，坏文件要能被运维看到），文件不存在的情形由调用方的 glob 兜住。
    返回值声明成 dict：调用处都按 dict 用（`.get("urId")`），JSON 顶层不是对象属于
    数据损坏，交给后续 `.get` 抛 AttributeError 暴露问题，不在这里吞掉。
    """
    try:
        data: dict = json.loads(fp.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        print(f"[warn] 跳过非法JSON: {fp.name}")
        return None
    return data


def _load_comparison_detail() -> dict[str, dict]:
    """读 ai_vs_manual_comparison.json 的 detail 列表，按 urId 建索引（文件不存在返回空）。"""
    comp_file = OUT_DIR / "ai_vs_manual_comparison.json"
    if not comp_file.exists():
        return {}
    comp = json.loads(comp_file.read_text(encoding="utf-8"))
    return {d["urId"]: d for d in comp.get("detail", [])}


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
    wb: openpyxl.Workbook,
    name: str,
    headers: list[str],
    rows: list[list],
    widths: list[int],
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


# 每个 sheet 的 (表名, 表头, 列宽)；顺序即写入顺序，改顺序会改变 Excel 的 sheet 次序。
_OVERVIEW_COLS = [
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
]
_OVERVIEW_WIDTHS = [10, 40, 8, 9, 22, 11, 12, 12, 26, 10, 20, 9, 9, 8, 24, 9, 18]

_ROOT_COLS = ["urId", "标题", "根因类型", "根因描述", "初判", "复核理由"]
_ROOT_WIDTHS = [10, 30, 12, 80, 12, 60]

_EVIDENCE_COLS = ["urId", "根因类型", "证据序号", "证据原文"]
_EVIDENCE_WIDTHS = [10, 14, 8, 110]

_DEEP_COLS = [
    "urId",
    "问题大类",
    "初始根因",
    "分析层面",
    "层根因",
    "追问链",
    "层证据",
    "checklist建议",
    "需求/测试核查结论",
]
_DEEP_WIDTHS = [10, 10, 50, 10, 50, 70, 50, 40, 50]

_IMP_COLS = ["urId", "对应根因", "措施", "验收标准", "预期影响", "优先级", "类别", "关联规则"]
_IMP_WIDTHS = [10, 20, 40, 40, 30, 8, 10, 12]

_STD_COLS = ["urId", "规则号", "规则标题", "类别", "子类", "级别", "关系", "关联证据"]
_STD_WIDTHS = [10, 10, 34, 12, 12, 8, 9, 50]

_MANUAL_COLS = [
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
]
_MANUAL_WIDTHS = [10, 30, 8, 11, 70, 50, 9, 22, 26, 10, 18, 11, 11]

_IMG_COLS = ["urId", "标题", "文本长度", "图片取证分析全文"]
_IMG_WIDTHS = [10, 30, 9, 110]


def _label_categories(d: dict) -> str:
    """标签 category 去重排序后以「，」连接。"""
    return "，".join(sorted({str(lb.get("category", "")).strip() for lb in d.get("labels") or []}))


def _deep_flag(d: dict) -> str:
    """是否做过深度分析。"""
    return "是" if d.get("deep_root_causes") else "否"


def _title_of(d: dict, c: dict) -> str:
    """标题：对比明细优先，回退 progress 原始标题。"""
    return clean(c.get("title") or d.get("title"))


def _overview_row(urid: str, d: dict, c: dict) -> list:
    """Sheet1 总览的一行。列序必须与 `_OVERVIEW_COLS` 一致。"""
    return [
        urid,
        _title_of(d, c),
        c.get("product_line", ""),
        c.get("ai_main_stage", ""),
        "，".join(c.get("ai_stage_labels", [])),
        c.get("manual_stage", ""),
        c.get("stage_match") or "—",
        c.get("stage_match_lenient") or "—",
        "，".join(c.get("ai_cause_types", [])),
        c.get("ai_problem_category", ""),
        _verdict_or_empty(c),
        len(d.get("improvements") or []),
        len(d.get("standard_matches") or []),
        _deep_flag(d),
        _label_categories(d),
        d.get("processing_time", ""),
        d.get("deep_analyzed_at", ""),
    ]


def _verdict_or_empty(c: dict) -> str:
    """复核结论摘要；无 verdicts 时 `verdict_summary` 已返回空串，这里只是明示。"""
    return verdict_summary(c.get("ai_verdicts", []))


def _sheet_overview(wb: openpyxl.Workbook, ai: dict[str, dict], detail: dict[str, dict]) -> None:
    """Sheet1 总览。"""
    rows = [_overview_row(urid, d, detail.get(urid, {})) for urid, d in ai.items()]
    _write_sheet(wb, "总览", _OVERVIEW_COLS, rows, _OVERVIEW_WIDTHS)


def _sheet_root_causes(wb: openpyxl.Workbook, ai: dict[str, dict], detail: dict[str, dict]) -> None:
    """Sheet2 根因明细。"""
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
    _write_sheet(wb, "根因明细", _ROOT_COLS, rows, _ROOT_WIDTHS)


def _evidence_rows(urid: str, d: dict) -> list[list]:
    """Sheet3 的该单所有行（每条根因的每条证据一行）。"""
    return [
        [urid, clean(rc.get("cause_type")), i, clean(ev)]
        for rc in d.get("root_causes") or []
        for i, ev in enumerate(rc.get("evidence") or [], start=1)
    ]


def _sheet_evidence(wb: openpyxl.Workbook, ai: dict[str, dict]) -> None:
    """Sheet3 证据明细。"""
    rows = [_evidence_rows(urid, d) for urid, d in ai.items()]
    _write_sheet(wb, "证据明细", _EVIDENCE_COLS, [r for sub in rows for r in sub], _EVIDENCE_WIDTHS)


def _layer_row(base: list, layer: dict, tail: list) -> list:
    """一条分层根因的行（前 3 列是 base，后 2 列是 checklist/需求核查）。"""
    return (
        base
        + [
            clean(layer.get("layer")),
            clean(layer.get("root_cause")),
            clean(layer.get("why_reason")),
            clean(layer.get("evidence")),
        ]
        + tail
    )


def _deep_tail(deep: dict) -> list[str]:
    """Sheet4 每行末尾两列：checklist 建议（「；」连接）+ 需求/测试核查结论。"""
    checklists = "；".join(str(x) for x in deep.get("checklist_recommendations") or [])
    req = deep.get("requirement_check") or {}
    return [clean(checklists), clean(req.get("conclusion"))]


def _deep_base(urid: str, deep: dict) -> list:
    """Sheet4 每行开头三列：urId + 问题大类 + 初始根因。"""
    return [urid, clean(deep.get("problem_category")), clean(deep.get("initial_cause"))]


def _layer_rows(base: list, layers: list, tail: list) -> list[list]:
    """有分层：每条分层一行。"""
    return [_layer_row(base, layer, tail) for layer in layers]


def _deep_rows(urid: str, d: dict) -> list[list]:
    """Sheet4 的该单所有行：无分层时也要出一行（层相关列留空）。"""
    deep = d.get("deep_root_causes") or {}
    if not deep:
        return []
    base = _deep_base(urid, deep)
    tail = _deep_tail(deep)
    layers = deep.get("deep_root_causes") or []
    if not layers:
        return [base + ["", "", "", *tail]]
    return _layer_rows(base, layers, tail)


def _sheet_deep(wb: openpyxl.Workbook, ai: dict[str, dict]) -> None:
    """Sheet4 深度根因。"""
    rows: list[list] = []
    for urid, d in ai.items():
        rows.extend(_deep_rows(urid, d))
    _write_sheet(wb, "深度根因", _DEEP_COLS, rows, _DEEP_WIDTHS)


def _imp_row(urid: str, imp: dict) -> list:
    """Sheet5 的一行（列序与 `_IMP_COLS` 一致）。"""
    return [
        urid,
        clean(imp.get("root_cause")),
        clean(imp.get("measure")),
        clean(imp.get("acceptance_criteria")),
        clean(imp.get("expected_impact")),
        clean(imp.get("priority")),
        clean(imp.get("category")),
        "，".join(str(r) for r in imp.get("rule_ids") or []),
    ]


def _sheet_improvements(wb: openpyxl.Workbook, ai: dict[str, dict]) -> None:
    """Sheet5 改进措施。"""
    rows = [_imp_row(urid, imp) for urid, d in ai.items() for imp in d.get("improvements") or []]
    _write_sheet(wb, "改进措施", _IMP_COLS, rows, _IMP_WIDTHS)


def _sheet_standards(wb: openpyxl.Workbook, ai: dict[str, dict]) -> None:
    """Sheet6 规范关联（剔除 confidence/similarity 自评打分列）。"""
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
    _write_sheet(wb, "规范关联", _STD_COLS, rows, _STD_WIDTHS)


def _sheet_manual(wb: openpyxl.Workbook, detail: dict[str, dict]) -> None:
    """Sheet7 人工对比。"""
    rows = [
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
        for urid, c in detail.items()
    ]
    _write_sheet(wb, "人工对比", _MANUAL_COLS, rows, _MANUAL_WIDTHS)


def _sheet_image_evidence(wb: openpyxl.Workbook, ai: dict[str, dict]) -> None:
    """Sheet8 图片证据（无证据的单子不出行）。"""
    rows = []
    for urid, d in ai.items():
        ev = d.get("image_evidence") or ""
        if ev:
            rows.append([urid, clean(d.get("title")), len(ev), clean(ev)])
    _write_sheet(wb, "图片证据分析", _IMG_COLS, rows, _IMG_WIDTHS)


def export_excel(ai: dict[str, dict], detail: dict[str, dict], xlsx_path: Path) -> None:
    """导出 8 个 sheet 的 Excel。

    sheet 的**顺序即输出顺序**，不要重排：`wb.sheetnames` 的次序就是这个列表的次序。
    """
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    _sheet_overview(wb, ai, detail)
    _sheet_root_causes(wb, ai, detail)
    _sheet_evidence(wb, ai)
    _sheet_deep(wb, ai)
    _sheet_improvements(wb, ai)
    _sheet_standards(wb, ai)
    _sheet_manual(wb, detail)
    _sheet_image_evidence(wb, ai)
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


def _cell(value: object) -> str:
    """已是 HTML 片段的字符串原样透传（徽标等），其余按文本转义。"""
    if isinstance(value, str) and value.startswith("<"):
        return value
    return _esc(value)


def _row_html(row: list[object]) -> str:
    return "<tr>" + "".join(f"<td>{_cell(v)}</td>" for v in row) + "</tr>"


def _table(headers: list[str], rows: list[list[object]]) -> str:
    head = "<tr>" + "".join(f"<th>{_esc(h)}</th>" for h in headers) + "</tr>"
    body = "".join(_row_html(row) for row in rows)
    return f"<table><thead>{head}</thead><tbody>{body}</tbody></table>"


_VERDICT_CLASS = {
    "confirmed": "b-confirmed",
    "diverged": "b-diverged",
}


def _rc_badge_class(verdict: str) -> str:
    """复核结论 → 徽标样式；未知结论一律按"证据不足"上色（原实现的 else 分支）。"""
    return _VERDICT_CLASS.get(verdict, "b-insuff")


def _rc_card(idx: int, rc: dict) -> str:
    """单条根因的卡片 HTML。"""
    verdict = str(rc.get("conclusion_verdict") or "")
    ev_items = "".join(f"<li>{_esc(e)}</li>" for e in rc.get("evidence") or [])
    return (
        f"<div class='card' style='width:100%;text-align:left'><b style='font-size:14px'>"
        f"根因{idx}：{_esc(rc.get('cause_type'))} "
        f"<span class='badge {_rc_badge_class(verdict)}'>{_esc(verdict)}</span></b>"
        f"<p>{_esc(rc.get('description'))}</p>"
        f"<p><b>证据：</b></p><ol class='ev'>{ev_items}</ol>"
        f"<p><b>复核理由：</b>{_esc(rc.get('conclusion_reason'))}</p></div>"
    )


def _rep_labels(d: dict) -> str:
    """技术标签小节。"""
    labels = d.get("labels") or []
    return "<h2>技术标签</h2>" + _table(
        ["名称", "类别", "说明"],
        [[lb.get("name"), lb.get("category"), lb.get("description")] for lb in labels],
    )


def _rep_root_causes(d: dict) -> str:
    """根因结论小节（无根因时显示"无"）。"""
    rcs = d.get("root_causes") or []
    cards = [_rc_card(i, rc) for i, rc in enumerate(rcs, start=1)]
    return "<h2>根因结论</h2>" + ("".join(cards) or "<p>无</p>")


def _rep_deep_layers(deep: dict) -> str:
    """深度分层根因小节。"""
    layers = deep.get("deep_root_causes") or []
    return (
        "<h2>深度分层根因</h2>"
        f"<p><b>问题大类：</b>{_esc(deep.get('problem_category'))}｜"
        f"<b>初始根因：</b>{_esc(deep.get('initial_cause'))}</p>"
        + _table(
            ["层面", "层根因", "追问链", "证据"],
            [
                [lb.get("layer"), lb.get("root_cause"), lb.get("why_reason"), lb.get("evidence")]
                for lb in layers
            ],
        )
        + "<h3>防复发 checklist 建议</h3><ol class='ev'>"
        + "".join(f"<li>{_esc(x)}</li>" for x in deep.get("checklist_recommendations") or [])
        + "</ol>"
    )


def _rep_requirement_check(deep: dict) -> str | None:
    """需求/测试核查小节；无该字段时返回 None（不输出空表）。"""
    req = deep.get("requirement_check") or {}
    if not req:
        return None
    return _table(
        ["需求源头核查", "测试覆盖核查", "结论"],
        [
            [
                req.get("rule_defined_in_requirement"),
                req.get("test_covered"),
                req.get("conclusion"),
            ]
        ],
    )


def _rep_deep(d: dict) -> list[str]:
    """深度根因相关小节（主体 + 可选的需求核查表）。"""
    deep = d.get("deep_root_causes") or {}
    if not deep:
        return []
    extra = _rep_requirement_check(deep)
    return [_rep_deep_layers(deep)] + ([extra] if extra is not None else [])


def _rep_improvements(d: dict) -> str:
    """改进措施小节。"""
    imps = d.get("improvements") or []
    return "<h2>改进措施</h2>" + (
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


def _rep_standards(d: dict) -> str:
    """研发规范关联小节。"""
    sms = d.get("standard_matches") or []
    return "<h2>研发规范关联</h2>" + (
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


def _rep_code_change(d: dict) -> str | None:
    """代码变更分析小节；无该字段时返回 None。"""
    cca = d.get("code_change_analysis") or {}
    if not cca:
        return None
    s = cca.get("summary") or {}
    stats = cca.get("diff_stats", {})
    return (
        "<h2>代码变更分析</h2>"
        f"<p>提交 {s.get('total_commits')} 次｜文件 {s.get('total_files_changed')} 个｜"
        f"新增 {stats.get('total_added')} 行｜删除 {stats.get('total_removed')} 行</p>"
        f"<details><summary>变更分析文本</summary>"
        f"<pre>{_esc(cca.get('analysis_text'))}</pre></details>"
    )


def _rep_image(d: dict) -> str | None:
    """图片证据取证小节；无证据时返回 None。"""
    img_ev = d.get("image_evidence") or ""
    if not img_ev:
        return None
    return (
        f"<h2>图片证据取证</h2><details><summary>展开图片分析全文</summary>"
        f"<pre>{_esc(img_ev)}</pre></details>"
    )


def _review_opinion_rows(cr: dict) -> list[list]:
    """多专家复核意见的行（按 items × opinions 展平）。"""
    return [
        [
            it.get("cause_type"),
            op.get("reviewer"),
            f"第{op.get('round')}轮",
            op.get("verdict"),
            op.get("reason"),
            op.get("key_evidence"),
        ]
        for it in cr.get("items") or []
        for op in it.get("opinions") or []
    ]


def _rep_review(d: dict) -> str | None:
    """多专家复核意见小节；无条目时返回 None（不输出空表）。"""
    cr = d.get("conclusion_review") or {}
    if not cr:
        return None
    ops_rows = _review_opinion_rows(cr)
    if not ops_rows:
        return None
    return "<h2>多专家复核意见</h2>" + _table(
        ["根因", "复核角色", "轮次", "判定", "理由", "关键证据"], ops_rows
    )


def _report_badges(c: dict) -> str:
    """页首徽标：复核结论 + 人工阶段一致性（各自缺省则不出现）。"""
    badges = ""
    vs = verdict_summary(c.get("ai_verdicts", []))
    if vs:
        badges += f"<span class='badge b-line'>复核：{_esc(vs)}</span>"
    if c.get("stage_match"):
        badges += (
            f"<span class='badge b-line'>人工阶段：{_esc(c.get('manual_stage'))}"
            f"｜一致(严格)：{_esc(c.get('stage_match'))}</span>"
        )
    return badges


def _report_sections(d: dict) -> list[str]:
    """按顺序收集全部可选小节（None 的跳过）。

    顺序即 HTML 里的段落顺序，改动会改变报告结构。
    """
    sections = [_rep_labels(d), _rep_root_causes(d)]
    sections.extend(_rep_deep(d))
    sections.append(_rep_improvements(d))
    sections.append(_rep_standards(d))
    sections.extend(
        sec for sec in (_rep_code_change(d), _rep_image(d), _rep_review(d)) if sec is not None
    )
    return sections


def render_report(urid: str, d: dict, c: dict) -> str:
    """单张故障单的完整 HTML 报告。"""
    t = d.get("title") or c.get("title", "")
    sec = _report_sections(d)
    badges = _report_badges(c)
    return (
        f"<!DOCTYPE html><html lang='zh'><head><meta charset='utf-8'>"
        f"<title>{_esc(urid)} {_esc(t)}</title><style>{CSS}</style></head>"
        f"<body><div class='wrap'>"
        f"<h1>[{_esc(urid)}] {_esc(t)}</h1>"
        f"<p><span class='badge b-line'>产品线：{_esc(c.get('product_line') or '—')}</span>"
        f"<span class='badge b-line'>AI主阶段：{_esc(c.get('ai_main_stage') or '—')}</span>{badges}"
        f"<span class='badge b-line'>分析耗时：{_esc(d.get('processing_time'))}s"
        f"｜{_esc(d.get('deep_analyzed_at'))}</span></p>" + "".join(sec) + "</div></body></html>"
    )


def _index_cards(detail: dict[str, dict], stats: dict) -> str:
    """顶部统计卡。"""
    vc = Counter(v for c in detail.values() for v in c.get("ai_verdicts", []))
    total_v = sum(vc.values()) or 1
    return (
        f"<div class='card'><b>{stats['total']}</b>故障单</div>"
        f"<div class='card'><b>{stats['lines']}</b>产品线</div>"
        f"<div class='card'><b>{vc.get('confirmed', 0) / total_v:.0%}</b>结论复核confirmed</div>"
        f"<div class='card'><b>{stats['deep']}</b>深度分析覆盖</div>"
        f"<div class='card'><b>{stats['imps']}</b>改进措施条数</div>"
    )


def _index_filter_buttons(detail: dict[str, dict]) -> str:
    """产品线筛选按钮（空产品线不出按钮）。"""
    filters = sorted({c.get("product_line", "") for c in detail.values()})
    return "<button class='on' onclick='flt(this,\"all\")'>全部</button>" + "".join(
        f"<button onclick='flt(this,\"{_esc(f)}\")'>{_esc(f)}</button>" for f in filters if f
    )


def _index_row(urid: str, d: dict, c: dict) -> list:
    """索引表的一行。"""
    return [
        f"<a href='reports/progress_{urid}.html'>{urid}</a>",
        c.get("title") or d.get("title", ""),
        c.get("product_line", ""),
        c.get("ai_main_stage", ""),
        "，".join(c.get("ai_cause_types", [])),
        c.get("ai_problem_category", ""),
        verdict_summary(c.get("ai_verdicts", [])),
        c.get("stage_match") or "—",
    ]


def render_index(ai: dict[str, dict], detail: dict[str, dict], stats: dict) -> str:
    cards = _index_cards(detail, stats)
    btns = _index_filter_buttons(detail)
    rows = [_index_row(urid, ai[urid], detail.get(urid, {})) for urid in sorted(ai, key=int)]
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


def _html_stats(ai: dict[str, dict]) -> dict:
    """索引页统计卡的数据。`lines` 恒为 3 是既有硬编码，不是按数据算出来的。"""
    return {
        "total": len(ai),
        "deep": sum(1 for d in ai.values() if d.get("deep_root_causes")),
        "imps": sum(len(d.get("improvements") or []) for d in ai.values()),
        "lines": 3,
    }


def export_html(ai: dict[str, dict], detail: dict[str, dict], html_dir: Path) -> None:
    reports = html_dir / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    for urid, d in ai.items():
        page = render_report(urid, d, detail.get(urid, {}))
        (reports / f"progress_{urid}.html").write_text(page, encoding="utf-8")
    total = len(ai)
    stats = _html_stats(ai)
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


def _backup_jsons(json_dir: Path) -> int:
    """第 1 步：progress_*.json + 汇总 JSON 备份（写入前剔除自评打分字段）。"""
    json_dir.mkdir(exist_ok=True)
    n_json = 0
    for fp in OUT_DIR.glob("progress_*.json"):
        data = _read_json_or_warn(fp)
        if data is None:
            continue
        _dump_clean(data, json_dir / fp.name)
        n_json += 1
    for name in ARCHIVE_JSONS:
        data = _read_json_or_warn(OUT_DIR / name)
        if data is not None:
            _dump_clean(data, json_dir / name)
    return n_json


def _read_json_or_warn(fp: Path) -> dict | list | None:
    """读 JSON；**文件不存在时静默**返回 None，解析失败时打警告后返回 None。

    两种"拿不到数据"在原实现里是不同处理：progress 循环靠 glob 保证文件存在，
    汇总 JSON 循环 `if fp.exists()` 不成立时**不打印任何东西**；只有解析失败才 warn。
    """
    if not fp.exists():
        return None
    try:
        data: dict | list = json.loads(fp.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        print(f"[warn] 跳过非法JSON: {fp.name}")
        return None
    return data


def _dump_clean(data: object, fp: Path) -> None:
    """把剔除打分字段后的 JSON 写入目标文件。"""
    fp.write_text(json.dumps(strip_scores(data), ensure_ascii=False, indent=2), encoding="utf-8")


def _copy_images(archive: Path) -> None:
    """第 2 步：图片证据本地副本（源目录不存在就跳过）。"""
    cos_src = OUT_DIR / "cos_images"
    if cos_src.exists():
        shutil.copytree(cos_src, archive / "cos_images", dirs_exist_ok=True)


def _copy_summary_mds(archive: Path) -> None:
    """第 3 步：批次汇总 md 副本（缺失的打警告后跳过）。"""
    md_dir = archive / "批次汇总报告"
    md_dir.mkdir(exist_ok=True)
    for name in SUMMARY_MDS:
        fp = OUT_DIR / name
        if fp.exists():
            shutil.copy2(fp, md_dir / name)
        else:
            print(f"[warn] 批次汇总不存在: {name}")


def _make_zip(archive: Path) -> None:
    """第 7 步：zip 分发包（生成于归档目录的同级）。"""
    zip_path = shutil.make_archive(
        str(archive.parent / archive.name),
        "zip",
        root_dir=archive.parent,
        base_dir=archive.name,
    )
    print(f"zip 分发包: {zip_path}")


def _parse_args() -> argparse.Namespace:
    """命令行参数。"""
    parser = argparse.ArgumentParser(description="复盘数据归档导出")
    parser.add_argument("--output-dir", default=str(ROOT / f"复盘数据归档-{datetime.now():%Y%m%d}"))
    parser.add_argument("--no-zip", action="store_true", help="不生成 zip 分发包")
    parser.add_argument("--no-html", action="store_true", help="跳过 HTML 导出")
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    archive = Path(args.output_dir)
    archive.mkdir(parents=True, exist_ok=True)

    ai, detail = load_data()
    print(f"载入 progress: {len(ai)} 单；对比明细: {len(detail)} 单")

    n_json = _backup_jsons(archive / "json")
    print(
        f"JSON 备份: progress×{n_json} + 汇总×{len(ARCHIVE_JSONS)}（confidence/similarity 已剔除）"
    )
    _copy_images(archive)
    _copy_summary_mds(archive)

    export_excel(ai, detail, archive / "复盘数据汇总.xlsx")
    if not args.no_html:
        export_html(ai, detail, archive / "html")

    write_manifest(archive)
    n_files = sum(1 for p in archive.rglob("*") if p.is_file())
    print(f"归档完成: {archive}（共 {n_files} 个文件，manifest.tsv 已生成）")
    if not args.no_zip:
        _make_zip(archive)


if __name__ == "__main__":
    main()
