"""批量复盘输出物渲染：markdown / html / xlsx 汇总导出。

从 `src/report/generator.py` 拆出（2026-12-17，Gate 4 `large-file`）：S8 批量复盘
的三种渲染对 `BatchReviewReport` 工作，不依赖 generator 的单故障链路，整段搬出后
generator 降到千行以内。

⚠️ 读法已更新：`src/api/job_runner.py` 与 `tests/report/test_batch_review_report.py`
改为从本模块导入这两个函数（generator 不再有它们）。
"""

from __future__ import annotations

import html
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from pathlib import Path

    from .models import BatchReviewReport, BatchReviewTaskEntry

# ---------- 批量复盘输出物（S8, design §6, AC-7.1/7.2）----------

_PASSTHROUGH_COLUMN_MD: str = "透传列（来自复盘文件）"


def _format_passthrough(passthrough: dict[str, Any]) -> str:
    """透传列渲染：key=value 拼接（列名标注"来自复盘文件"，AC-7.2）。"""
    if not passthrough:
        return ""
    return "; ".join(f"{key}={value}" for key, value in passthrough.items())


def _totals_line(report: BatchReviewReport) -> str:
    return ", ".join(f"{key}={report.totals[key]}" for key in sorted(report.totals))


def _escape_markdown_cell(value: str) -> str:
    """markdown 表格单元格转义：| 与换行会破坏表格结构（透传列来自上传文件）。"""
    return value.replace("|", "\\|").replace("\n", " ").replace("\r", " ")


def _or_dash(value: str | None) -> str:
    """空值显示 `-`（明细表里"没有"和"空串"一律当缺失）。"""
    return value or "-"


def _joined_or_dash(values: list[str]) -> str:
    """名称列表用顿号连接；空列表显示 `-`。"""
    return "、".join(values) or "-"


def _task_detail_row(task: BatchReviewTaskEntry) -> list[str]:
    """单个任务 → 明细表一行（缺失值显示 -）。"""
    return [
        str(task.task_id),
        task.status,
        _or_dash(task.conclusion_source),
        _or_dash(task.conclusion_quality),
        _joined_or_dash(task.labels_summary),
        _joined_or_dash(task.root_causes_summary),
        _or_dash(task.error),
        _or_dash(_format_passthrough(task.passthrough)),
    ]


def _task_detail_rows(report: BatchReviewReport) -> list[list[str]]:
    """任务明细行（渲染与导出共用）：缺失值显示 -。"""
    return [_task_detail_row(task) for task in report.tasks]


#: 批量复盘明细表的列名（markdown 与 html 共用）。
_BATCH_DETAIL_HEADERS: Final = (
    "task_id",
    "状态",
    "结论来源",
    "结论质量",
    "标签",
    "根因",
    "错误",
    _PASSTHROUGH_COLUMN_MD,
)


def _elapsed_text(report: BatchReviewReport) -> str:
    """耗时显示：`None` → `-`，否则 `%g`（去掉无意义的尾零）。"""
    if report.elapsed_seconds is None:
        return "-"
    return f"{report.elapsed_seconds:g}"


def _batch_meta_lines(report: BatchReviewReport) -> list[tuple[str, str]]:
    """头部元信息 `(标签, 值)`：两种格式同一份事实、同一顺序。"""
    return [
        ("job_id", report.job_id),
        ("批次名称", report.batch_name or "-"),
        ("状态", report.status),
        ("耗时(秒)", _elapsed_text(report)),
        ("识别模板", report.detected_template or "-"),
        ("统计", _totals_line(report)),
    ]


def _render_batch_markdown(report: BatchReviewReport, detail_rows: list[list[str]]) -> str:
    """markdown 形态：元信息列表 + GFM 明细表。"""
    lines = ["# 批量复盘报告", ""]
    lines += [f"- {label}: {value}" for label, value in _batch_meta_lines(report)]
    lines += [
        "",
        "## 任务明细",
        "",
        "| " + " | ".join(_BATCH_DETAIL_HEADERS) + " |",
        "|" + "---|" * len(_BATCH_DETAIL_HEADERS),
    ]
    lines += [
        "| " + " | ".join(_escape_markdown_cell(value) for value in row) + " |"
        for row in detail_rows
    ]
    lines.append("")
    return "\n".join(lines)


def _render_batch_html(report: BatchReviewReport, detail_rows: list[list[str]]) -> str:
    """html 形态：元信息 `<ul>` + 明细 `<table>`（所有文本都 html.escape）。"""
    head_cells = "".join(f"<th>{html.escape(name)}</th>" for name in _BATCH_DETAIL_HEADERS)
    body_rows = [
        "<tr>" + "".join(f"<td>{html.escape(value)}</td>" for value in row) + "</tr>"
        for row in detail_rows
    ]
    meta_items = "".join(
        f"<li>{html.escape(label)}: {html.escape(value)}</li>"
        for label, value in _batch_meta_lines(report)
    )
    return (
        "<html><head><meta charset='utf-8'><title>批量复盘报告</title></head><body>"
        "<h1>批量复盘报告</h1>"
        f"<ul>{meta_items}</ul>"
        "<h2>任务明细</h2>"
        "<table border='1'>"
        f"<thead><tr>{head_cells}</tr></thead>"
        f"<tbody>{''.join(body_rows)}</tbody>"
        "</table>"
        "</body></html>"
    )


def render_batch_review_report(report: BatchReviewReport, fmt: str) -> str:
    """渲染批量复盘报告（S8）：markdown 或 html，透传列标注"来自复盘文件"。"""
    if fmt not in ("markdown", "html"):
        raise ValueError(f"unsupported format: {fmt}")
    detail_rows = _task_detail_rows(report)
    if fmt == "markdown":
        return _render_batch_markdown(report, detail_rows)
    return _render_batch_html(report, detail_rows)


def export_batch_summary_xlsx(report: BatchReviewReport, path: Path) -> None:
    """导出批量复盘汇总 xlsx（S8）：任务明细 + 汇总双 sheet（m8 原子写）。"""
    from openpyxl import Workbook

    workbook = Workbook()
    detail = workbook.active
    detail.title = "任务明细"
    detail.append(
        [
            "task_id",
            "status",
            "conclusion_source",
            "conclusion_quality",
            "labels",
            "root_causes",
            "error",
            "透传列(来自复盘文件)",
        ]
    )
    for task in report.tasks:
        detail.append(
            [
                task.task_id,
                task.status,
                task.conclusion_source,
                task.conclusion_quality,
                "、".join(task.labels_summary),
                "、".join(task.root_causes_summary),
                task.error,
                _format_passthrough(task.passthrough),
            ]
        )

    summary_sheet = workbook.create_sheet("汇总")
    summary_sheet.append(["key", "value"])
    summary_sheet.append(["job_id", report.job_id])
    summary_sheet.append(["batch_name", report.batch_name])
    summary_sheet.append(["status", report.status])
    summary_sheet.append(["elapsed_seconds", report.elapsed_seconds])
    summary_sheet.append(["detected_template", report.detected_template])
    for key in sorted(report.totals):
        summary_sheet.append([key, report.totals[key]])

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    workbook.save(tmp_path)
    tmp_path.replace(path)
