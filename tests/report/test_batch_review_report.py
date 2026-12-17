"""S8: BatchReviewReport 模型与批量输出物渲染测试（design §6, REQ-7 AC-7.2）。

BatchReviewReport（src/report/models.py）与聚类批量报告 BatchReport 并存（m11）；
render_batch_review_report 渲染 markdown/html；export_batch_summary_xlsx 导出
"任务明细 + 汇总" 双 sheet。透传列（含人工结论列）标注"来自复盘文件"（AC-7.2）。
"""

from pathlib import Path

from openpyxl import load_workbook

from src.report.batch_render import export_batch_summary_xlsx, render_batch_review_report
from src.report.models import BatchReviewReport, BatchReviewTaskEntry


def _make_report(**overrides: object) -> BatchReviewReport:
    entry_done = BatchReviewTaskEntry(
        task_id=101,
        status="completed",
        conclusion_source="fresh",
        conclusion_quality="full",
        labels_summary=["内存泄漏"],
        root_causes_summary=["未关闭连接"],
        error=None,
        passthrough={"泄漏原因": "人工结论X", "备注": "备注文本"},
    )
    entry_failed = BatchReviewTaskEntry(
        task_id=102,
        status="failed",
        conclusion_source="fresh",
        conclusion_quality="empty",
        error="boom",
    )
    data: dict[str, object] = {
        "job_id": "job-1",
        "batch_name": "6月例行复盘",
        "status": "completed_with_errors",
        "totals": {"total": 2, "completed": 1, "failed": 1, "skipped": 0, "empty_conclusion": 1},
        "elapsed_seconds": 61.5,
        "detected_template": "B",
        "tasks": [entry_done, entry_failed],
    }
    data.update(overrides)
    return BatchReviewReport(**data)  # type: ignore[arg-type]


class TestBatchReviewReportModel:
    """模型默认值与并存关系（m11）。"""

    def test_task_entry_defaults(self) -> None:
        entry = BatchReviewTaskEntry(task_id=1, status="completed")
        assert entry.labels_summary == []
        assert entry.passthrough == {}
        assert entry.conclusion_source is None
        assert entry.conclusion_quality is None
        assert entry.error is None

    def test_report_defaults(self) -> None:
        report = BatchReviewReport(
            job_id="j",
            batch_name=None,
            status="completed",
            totals={"total": 0, "completed": 0, "failed": 0, "skipped": 0, "empty_conclusion": 0},
            elapsed_seconds=None,
            detected_template=None,
        )
        assert report.tasks == []


class TestMarkdownRendering:
    """markdown 渲染：头部统计 + 任务明细 + 透传列标注。"""

    def test_contains_header_and_totals(self) -> None:
        text = render_batch_review_report(_make_report(), "markdown")
        assert "批量复盘报告" in text
        assert "job-1" in text
        assert "6月例行复盘" in text
        assert "completed_with_errors" in text

    def test_lists_each_task(self) -> None:
        text = render_batch_review_report(_make_report(), "markdown")
        assert "101" in text
        assert "102" in text
        assert "内存泄漏" in text
        assert "未关闭连接" in text
        assert "boom" in text

    def test_passthrough_annotated_as_from_review_file(self) -> None:
        """AC-7.2: 透传列（含人工结论列）标注"来自复盘文件"。"""
        text = render_batch_review_report(_make_report(), "markdown")
        assert "来自复盘文件" in text
        assert "人工结论X" in text
        assert "备注文本" in text

    def test_elapsed_and_template_rendered(self) -> None:
        text = render_batch_review_report(_make_report(), "markdown")
        assert "61.5" in text
        assert "B" in text


class TestHtmlRendering:
    """html 渲染：表格结构 + 透传列标注。"""

    def test_contains_table_and_annotation(self) -> None:
        text = render_batch_review_report(_make_report(), "html")
        assert "<table" in text
        assert "job-1" in text
        assert "来自复盘文件" in text
        assert "人工结论X" in text


class TestXlsxExport:
    """xlsx 导出：任务明细 + 汇总双 sheet（design §6）。"""

    def test_has_detail_and_summary_sheets(self, tmp_path: Path) -> None:
        path = tmp_path / "batch_summary.xlsx"
        export_batch_summary_xlsx(_make_report(), path)
        workbook = load_workbook(path)
        assert len(workbook.sheetnames) == 2

    def test_detail_rows_match_tasks(self, tmp_path: Path) -> None:
        path = tmp_path / "batch_summary.xlsx"
        export_batch_summary_xlsx(_make_report(), path)
        workbook = load_workbook(path)
        sheet = workbook.worksheets[0]
        # 1 表头 + 2 任务行
        assert sheet.max_row == 3
        first_row = [cell.value for cell in sheet[2]]
        assert 101 in first_row
        assert "completed" in first_row

    def test_summary_sheet_contains_totals(self, tmp_path: Path) -> None:
        path = tmp_path / "batch_summary.xlsx"
        export_batch_summary_xlsx(_make_report(), path)
        workbook = load_workbook(path)
        summary = workbook.worksheets[1]
        values = {str(cell.value) for row in summary.iter_rows() for cell in row}
        assert "total" in values
        assert "detected_template" in values
