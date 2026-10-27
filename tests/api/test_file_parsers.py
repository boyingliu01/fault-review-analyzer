"""file_parsers 单元测试（S5: 模板 A/B 解析 + 健壮性规则, design.md §2.2/§2.3/§3）。

用 openpyxl 构造真实 xlsx（tmp_path），覆盖：
- AC-3.1 模板 A 单列"缺陷单号"解析（有序去重）
- AC-3.2 eDo 结构解析（task_ids + incident_meta + skipped_rows）
- AC-3.3 urId 空白/非数字行入 skipped_rows；无有效单号返回空列表
- AC-3.4 行/列上限、无法识别格式防御
"""

from pathlib import Path
from typing import Any

import pytest
from openpyxl import Workbook

from src.api.file_parsers import (
    FileTooLargeError,
    ParsedReviewFile,
    UnrecognizedFormatError,
    _coerce_task_id,
    parse_review_file,
)


def _add_sheet(wb: Workbook, name: str, matrix: list[list[Any]]) -> None:
    """新建一个 sheet 并按行写入矩阵。"""
    ws = wb.create_sheet(title=name)
    for row in matrix:
        ws.append(row)


def _apply_merges(wb: Workbook, name: str, ranges: list[tuple[int, int, int, int]]) -> None:
    """对指定 sheet 应用合并区域（历史用例里 merges 常缺省，故此处可传空列表）。"""
    ws = wb[name]
    for rng in ranges:
        ws.merge_cells(start_row=rng[0], start_column=rng[1], end_row=rng[2], end_column=rng[3])


def _write_workbook(
    path: Path,
    sheets: dict[str, list[list[Any]]],
    *,
    merge_ranges: dict[str, list[tuple[int, int, int, int]]] | None = None,
) -> Path:
    """构造 xlsx：sheets 为 {sheet_name: 矩阵}；merge_ranges 为 {(min_row,min_col,max_row,max_col)}。"""
    merges = merge_ranges or {}
    wb = Workbook()
    wb.remove(wb.active)
    for name, matrix in sheets.items():
        _add_sheet(wb, name, matrix)
        _apply_merges(wb, name, merges.get(name) or [])
    wb.save(path)
    return path


class TestTemplateA:
    def test_simple_id_column_dedup_preserving_order(self, tmp_path: Path) -> None:
        """AC-3.1: 单列"缺陷单号"解析出有序去重单号列表。"""
        path = _write_workbook(
            tmp_path / "a.xlsx",
            {
                "Sheet1": [
                    ["缺陷单号"],
                    [101],
                    [102],
                    [101],  # 重复
                    ["103"],  # 数字字符串
                ]
            },
        )
        parsed = parse_review_file(path)
        assert parsed.template == "A"
        assert parsed.task_ids == [101, 102, 103]

    def test_header_row_offset_tolerated(self, tmp_path: Path) -> None:
        """M7: 标题行/空行偏移——前 5 行扫描定位表头。"""
        path = _write_workbook(
            tmp_path / "offset.xlsx",
            {
                "Sheet1": [
                    ["XX项目故障复盘"],
                    [],
                    ["序号", "故障单号", "备注"],
                    [1, 201, "x"],
                    [2, 202, "y"],
                ]
            },
        )
        parsed = parse_review_file(path)
        assert parsed.task_ids == [201, 202]
        assert parsed.skipped_rows == []

    def test_invalid_values_skipped(self, tmp_path: Path) -> None:
        """AC-3.3: 非数字/空白单号行入 skipped_rows（记录 Excel 实际行号），不抛异常。"""
        path = _write_workbook(
            tmp_path / "invalid.xlsx",
            {
                "Sheet1": [
                    ["缺陷单号"],
                    [301],
                    ["abc"],
                    [None],
                    [" 302 "],
                ]
            },
        )
        parsed = parse_review_file(path)
        assert parsed.task_ids == [301, 302]
        skipped_reasons = {row.row: row.reason for row in parsed.skipped_rows}
        # Excel 行号 1-based：表头 1 + 数据行 2..5
        assert 3 in skipped_reasons  # "abc"
        assert 4 in skipped_reasons  # 空白


class TestTemplateB:
    def _edo_sheets(self) -> dict[str, list[list[Any]]]:
        return {
            "defect-20260901": [
                ["urId", "Issue No", "Title", "Request Type", "Classification", "Status"],
                [401, "defect-100", "服务崩溃", "Defect", "P1", "Resolved"],
                [402, "defect-101", "页面白屏", "Defect", "P2", "Open"],
                [401, "defect-100", "服务崩溃", "Defect", "P1", "Resolved"],
                [None, "defect-102", "无单号行", "Requirement", "P3", "Open"],
                ["not-a-number", "defect-103", "坏单号", "Defect", "P3", "Open"],
            ],
            "明细数据1": [["x", "y"], [1, 2]],
            "数据透视表1": [["p"], [1]],
            "Sheet2": [["s"], [1]],
        }

    def test_edo_detected_with_meta_and_skipped(self, tmp_path: Path) -> None:
        """AC-3.2: eDo 结构解析出 task_ids + incident_meta + skipped_rows。"""
        path = _write_workbook(tmp_path / "edo.xlsx", self._edo_sheets())
        parsed = parse_review_file(path)
        assert parsed.template == "B"
        assert parsed.task_ids == [401, 402]  # 去重保序；坏行跳过
        meta = parsed.incident_meta
        assert meta[401]["issue_no"] == "defect-100"
        assert meta[401]["title"] == "服务崩溃"
        assert meta[402]["request_type"] == "Defect"
        assert meta[402]["status"] == "Open"
        reasons = [row.reason for row in parsed.skipped_rows]
        assert reasons and all("urId" in reason for reason in reasons)

    def test_meta_sheets_are_skipped(self, tmp_path: Path) -> None:
        """§2.3: 明细数据*/数据透视表*/Sheet\\d+ 不参与探测与解析。"""
        sheets = self._edo_sheets()
        sheets["Sheet2"] = [["缺陷单号"], [999]]  # 即使含模板 A 关键词也不解析
        path = _write_workbook(tmp_path / "sheets.xlsx", sheets)
        parsed = parse_review_file(path)
        assert parsed.task_ids == [401, 402]
        assert parsed.detected_sheet == "defect-20260901"

    def test_incident_sheet_supplements_issue_no(self, tmp_path: Path) -> None:
        """复用 issue_map 常量语义：Incident sheet（urId+Issue No）补充主清单缺失元数据。"""
        sheets: dict[str, list[list[Any]]] = {
            "defect-main": [
                ["urId", "Title"],
                [501, "仅有标题"],
            ],
            "Incident": [
                ["urId", "Issue No"],
                [501, "defect-900"],
            ],
        }
        path = _write_workbook(tmp_path / "incident.xlsx", sheets)
        parsed = parse_review_file(path)
        assert parsed.task_ids == [501]
        assert parsed.incident_meta[501]["issue_no"] == "defect-900"
        assert parsed.incident_meta[501]["title"] == "仅有标题"

    def test_merged_cells_header_filled(self, tmp_path: Path) -> None:
        """M7: 合并单元格防御——区域值取左上格填充后可定位表头。"""
        path = _write_workbook(
            tmp_path / "merged.xlsx",
            {
                "defect-1": [
                    ["urId", None, "Title"],
                    [601, None, "合并区域行"],
                ]
            },
            merge_ranges={"defect-1": [(1, 1, 1, 2)]},  # A1:B1 合并为 "urId"
        )
        parsed = parse_review_file(path)
        assert parsed.template == "B"
        assert parsed.task_ids == [601]

    def test_other_columns_passed_through(self, tmp_path: Path) -> None:
        """§3: 元数据列之外的列透传报告（extra），人工结论列不进 LLM（S6 消费侧保证）。"""
        path = _write_workbook(
            tmp_path / "extra.xlsx",
            {
                "defect-2": [
                    ["urId", "Issue No", "自定义备注", "泄漏原因"],
                    [701, "defect-1", "备注文本", "内存泄漏(人工)"],
                ]
            },
        )
        parsed = parse_review_file(path)
        assert parsed.incident_meta[701]["issue_no"] == "defect-1"
        assert parsed.incident_meta[701]["extra"] == {
            "自定义备注": "备注文本",
            "泄漏原因": "内存泄漏(人工)",
        }


class TestFallbackAndLimits:
    def test_column_mapping_explicit_fallback(self, tmp_path: Path) -> None:
        """§3: 关键词词典与模板均未命中 → column_mapping 显式映射（标准名 → 实际列名）。"""
        path = _write_workbook(
            tmp_path / "mapping.xlsx",
            {"Sheet1": [["工单编号"], [801], [802]]},
        )
        with pytest.raises(UnrecognizedFormatError):
            parse_review_file(path)
        parsed = parse_review_file(path, column_mapping={"urId": "工单编号"})
        assert parsed.task_ids == [801, 802]

    def test_no_valid_ids_returns_empty(self, tmp_path: Path) -> None:
        """AC-3.3: 整文件无有效 urId → task_ids 为空（路由层转 422），不抛异常。"""
        path = _write_workbook(
            tmp_path / "empty.xlsx",
            {"defect-3": [["urId", "Issue No"], ["x", "defect-1"], [None, "defect-2"]]},
        )
        parsed = parse_review_file(path)
        assert parsed.task_ids == []
        assert len(parsed.skipped_rows) == 2

    def test_unrecognized_format_raises(self, tmp_path: Path) -> None:
        """AC-3.4: 无关键词列且无映射 → UnrecognizedFormatError。"""
        path = _write_workbook(tmp_path / "bad.xlsx", {"Sheet1": [["名称", "价格"], ["x", 1]]})
        with pytest.raises(UnrecognizedFormatError):
            parse_review_file(path)

    def test_row_and_column_limits(self, tmp_path: Path) -> None:
        """AC-3.4: 行/列上限校验（阈值由调用方注入，路由层传 5000/100）。"""
        rows: list[list[Any]] = [["缺陷单号"]] + [[i] for i in range(1, 6)]
        path = _write_workbook(tmp_path / "rows.xlsx", {"Sheet1": rows})
        with pytest.raises(FileTooLargeError):
            parse_review_file(path, max_rows=3)

        wide: list[list[Any]] = [["缺陷单号"] + [f"c{i}" for i in range(5)], [1] * 6]
        path2 = _write_workbook(tmp_path / "cols.xlsx", {"Sheet1": wide})
        with pytest.raises(FileTooLargeError):
            parse_review_file(path2, max_cols=3)

    def test_result_defaults(self, tmp_path: Path) -> None:
        """ParsedReviewFile 契约：模板 A 的 incident_meta/detected_sheet 缺省。"""
        path = _write_workbook(tmp_path / "min.xlsx", {"Sheet1": [["缺陷单号"], [901]]})
        parsed = parse_review_file(path)
        assert isinstance(parsed, ParsedReviewFile)
        assert parsed.template == "A"
        assert parsed.incident_meta == {}
        assert parsed.detected_sheet == "Sheet1"

    def test_sheet_number_pattern_not_skipped_for_named_sheets(self, tmp_path: Path) -> None:
        """跳过规则仅命中 Sheet\\d+ 字面模式，正常命名 sheet 不受影响。"""
        path = _write_workbook(
            tmp_path / "named.xlsx",
            {"SheetX": [["缺陷单号"], [911]]},
        )
        assert parse_review_file(path).task_ids == [911]


class TestCoerceTaskId:
    """delphi R1-C：单号转换防御（浮点静默截断会造成错单号入库）。"""

    def test_rejects_non_integer_numbers(self) -> None:
        assert _coerce_task_id("1.5") is None
        assert _coerce_task_id(1.5) is None
        assert _coerce_task_id("1e-3") is None

    def test_accepts_float_formatted_integer(self) -> None:
        """Excel 数字列导出常为 '11745664.0' 文本，整数值仍接受。"""
        assert _coerce_task_id("11745664.0") == 11745664


class TestLowercaseHeader:
    """delphi R1-C：表头大小写退化（小写 urid）仍识别模板 B，不静默丢 incident_meta。"""

    def test_lowercase_urid_recognized_as_template_b(self, tmp_path: Path) -> None:
        path = _write_workbook(
            tmp_path / "lower.xlsx",
            {
                "defect-20260901": [
                    ["urid", "issue no", "title"],
                    [501, "defect-200", "小写表头"],
                ],
            },
        )
        parsed = parse_review_file(path)
        assert parsed.template == "B"
        assert parsed.task_ids == [501]
        assert parsed.incident_meta[501]["issue_no"] == "defect-200"
