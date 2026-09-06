"""Excel 复盘文件解析器（S5, design.md §2.2/§2.3/§3）。

模板 A：简单单号表——单列"缺陷单号"等关键词列（沿用 excel_reader._find_id_column 关键词）。
模板 B：eDo 导出——urId 与 Issue No 同现；defect-* sheet 主清单 + Incident sheet 元数据。

健壮性规则（M7）：
- 表头定位：逐行扫描前 5 行，取首个含 urId/单号关键词的行（以关键词命中为准，
  模板 A 单列表仅 1 个表头单元格，不设最少列数门槛）
- 合并单元格：merged 区域值取左上格填充
- urId 规范化：str.strip() -> pd.to_numeric(errors="coerce") -> int；
  失败行入 skipped_rows（不抛异常），禁止依赖 pandas 列 dtype 推断
"""

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from zipfile import BadZipFile

import pandas as pd
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

# 复用 issue_map 列名常量（Issue No / urId）与 Incident sheet 名，保持口径一致
from src.analyzer.duplicate.issue_map import (
    _ISSUE_COL,
    _URID_COL,
    ISSUE_MAP_SHEET,
)

HEADER_SCAN_ROWS = 5
DEFAULT_MAX_ROWS = 5000
DEFAULT_MAX_COLS = 100

# 模板 B 元数据列 → 标准键；其余列透传 extra（防锚定 DR-007 由消费侧保证）
_META_COL_KEYS: dict[str, str] = {
    _ISSUE_COL: "issue_no",
    "Title": "title",
    "Request Type": "request_type",
    "Classification": "classification",
    "Status": "status",
    "linkFeatureDescription": "feature_description",
}

# 跳过 sheet：明细数据* / 数据透视表*（design.md §2.3，eDo 衍生表）。
# 默认命名 Sheet1/Sheet2 不排除：模板 A 用例（test_row_and_column_limits 等）
# 以 Sheet1 为合法数据表，仅排除 eDo 导出的衍生明细/透视表。
_SKIP_SHEET_PATTERN = re.compile(r"^(?:明细数据|数据透视表).*")

_HEADER_HINTS: tuple[str, ...] = ("urid", "单号", "id", "任务")


class ReviewFileError(ValueError):
    """复盘文件解析失败基类（路由层转 4xx）。"""


class FileTooLargeError(ReviewFileError):
    """行/列数超上限（AC-3.4，阈值由路由层注入）。"""


class UnrecognizedFormatError(ReviewFileError):
    """无法识别模板 A/B 或找不到单号列。"""


@dataclass
class SkippedRow:
    """被跳过的数据行（Excel 1-based 行号 + 原因）。"""

    row: int
    reason: str


@dataclass
class ParsedReviewFile:
    """解析结果。incident_meta 仅模板 B 产出：urId -> {issue_no/title/.../extra}。"""

    template: str
    task_ids: list[int]
    incident_meta: dict[int, dict[str, Any]] = field(default_factory=dict)
    skipped_rows: list[SkippedRow] = field(default_factory=list)
    detected_sheet: str | None = None


def _coerce_task_id(value: Any) -> int | None:
    """单元格值 -> 正整数单号；失败返回 None（逐格转换，不抛异常）。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    converted = pd.to_numeric(text, errors="coerce")
    if pd.isna(converted):
        return None
    # delphi R1-C（13 项小修）：非整数值（'1.5' 等）不得静默截断成错单号
    converted_f = float(converted)
    if not converted_f.is_integer():
        return None
    task_id = int(converted_f)
    return task_id if task_id > 0 else None


def _load_sheet_matrices(path: Path) -> dict[str, list[list[Any]]]:
    """读取全部（非跳过）sheet 为矩阵；合并单元格值取左上格填充（M7）。"""
    try:
        workbook = load_workbook(path, data_only=True)
    except (BadZipFile, InvalidFileException, OSError) as error:
        # 损坏/伪装 .xlsx 统一转格式错误 → 路由层 422（blind-review M8）
        raise UnrecognizedFormatError(f"cannot read workbook: {path.name}") from error
    matrices: dict[str, list[list[Any]]] = {}
    for name in workbook.sheetnames:
        if _SKIP_SHEET_PATTERN.match(name):
            continue
        worksheet = workbook[name]
        matrix = [list(row) for row in worksheet.iter_rows(values_only=True)]
        for rng in worksheet.merged_cells.ranges:
            if rng.min_row - 1 >= len(matrix):
                continue
            row_data = matrix[rng.min_row - 1]
            if rng.min_col - 1 >= len(row_data):
                continue
            top_left = row_data[rng.min_col - 1]
            for r in range(rng.min_row, min(rng.max_row, len(matrix)) + 1):
                target_row = matrix[r - 1]
                for c in range(rng.min_col, min(rng.max_col, len(target_row)) + 1):
                    target_row[c - 1] = top_left
        matrices[name] = matrix
    workbook.close()
    return matrices


def _locate_header(matrix: list[list[Any]]) -> tuple[int, dict[int, str]] | None:
    """扫描前 5 行，返回 (表头行下标, {列下标: 列名})；无命中返回 None。

    以关键词命中为判定依据，不设最少列数门槛：模板 A 单列表
    （如仅"缺陷单号"一列）只有 1 个表头单元格。
    """
    for row_index, row in enumerate(matrix[:HEADER_SCAN_ROWS]):
        cells = {
            index: str(value).strip()
            for index, value in enumerate(row)
            if value is not None and str(value).strip()
        }
        if any(any(hint in name.lower() for hint in _HEADER_HINTS) for name in cells.values()):
            return row_index, cells
    return None


def _norm_header(name: str) -> str:
    """表头名归一（delphi R1-C）：casefold + 去首尾空白，'urId'/'URID'/'urid' 同列。

    客户导出文件大小写退化（小写 urid）时原精确匹配会静默退化为模板 A、
    丢 incident_meta，归一后统一识别。
    """
    return name.strip().casefold()


def _column_of(header: dict[int, str], name: str) -> int | None:
    target = _norm_header(name)
    return next((index for index, value in header.items() if _norm_header(value) == target), None)


def _dedupe_append(task_ids: list[int], seen: set[int], task_id: int) -> None:
    if task_id not in seen:
        seen.add(task_id)
        task_ids.append(task_id)


def _supplement_from_incident_sheet(
    matrices: dict[str, list[list[Any]]], meta: dict[int, dict[str, Any]]
) -> None:
    """Incident sheet（urId + Issue No，issue_map 同构）补充主清单缺失的 issue_no。"""
    matrix = matrices.get(ISSUE_MAP_SHEET)
    if matrix is None:
        return
    located = _locate_header(matrix)
    if located is None:
        return
    header_row, header = located
    names = list(header.values())
    norm_names = {_norm_header(name) for name in names}
    if _norm_header(_URID_COL) not in norm_names or _norm_header(_ISSUE_COL) not in norm_names:
        return
    urid_col = _column_of(header, _URID_COL)
    issue_col = _column_of(header, _ISSUE_COL)
    assert urid_col is not None and issue_col is not None
    for row in matrix[header_row + 1 :]:
        task_id = _coerce_task_id(row[urid_col] if urid_col < len(row) else None)
        if task_id is None:
            continue
        issue_cell = row[issue_col] if issue_col < len(row) else None
        if issue_cell is None or not str(issue_cell).strip():
            continue
        entry = meta.setdefault(task_id, {})
        entry.setdefault("issue_no", str(issue_cell).strip())


def _parse_template_b(
    name: str,
    matrix: list[list[Any]],
    header_row: int,
    header: dict[int, str],
    matrices: dict[str, list[list[Any]]],
) -> ParsedReviewFile:
    """eDo 主清单解析：行级 urId + 元数据列提取 + extra 透传。"""
    urid_col = _column_of(header, _URID_COL)
    assert urid_col is not None
    norm_meta_keys: dict[str, str] = {_norm_header(key): key for key in _META_COL_KEYS}
    meta_cols = {
        index: _META_COL_KEYS[norm_meta_keys[_norm_header(col)]]
        for index, col in header.items()
        if _norm_header(col) in norm_meta_keys
    }
    extra_cols = {
        index: col
        for index, col in header.items()
        if _norm_header(col) != _norm_header(_URID_COL) and _norm_header(col) not in norm_meta_keys
    }
    task_ids: list[int] = []
    seen: set[int] = set()
    skipped: list[SkippedRow] = []
    meta: dict[int, dict[str, Any]] = {}
    for offset, row in enumerate(matrix[header_row + 1 :]):
        row_no = header_row + 2 + offset  # Excel 1-based 行号
        value = row[urid_col] if urid_col < len(row) else None
        task_id = _coerce_task_id(value)
        if task_id is None:
            skipped.append(SkippedRow(row=row_no, reason="urId 无效"))
            continue
        _dedupe_append(task_ids, seen, task_id)
        entry = meta.setdefault(task_id, {})
        for index, key in meta_cols.items():
            cell = row[index] if index < len(row) else None
            if cell is None or not str(cell).strip():
                continue
            entry.setdefault(key, str(cell).strip())
        for index, col_name in extra_cols.items():
            cell = row[index] if index < len(row) else None
            if cell is None or not str(cell).strip():
                continue
            entry.setdefault("extra", {}).setdefault(col_name, str(cell).strip())
    _supplement_from_incident_sheet(matrices, meta)
    return ParsedReviewFile(
        template="B",
        task_ids=task_ids,
        incident_meta=meta,
        skipped_rows=skipped,
        detected_sheet=name,
    )


def _parse_template_a(
    name: str,
    matrix: list[list[Any]],
    header_row: int,
    header: dict[int, str],
    id_column: str,
) -> ParsedReviewFile:
    """模板 A 解析：id 列逐行转换，去重保序。"""
    id_col = _column_of(header, id_column)
    assert id_col is not None
    task_ids: list[int] = []
    seen: set[int] = set()
    skipped: list[SkippedRow] = []
    for offset, row in enumerate(matrix[header_row + 1 :]):
        row_no = header_row + 2 + offset
        value = row[id_col] if id_col < len(row) else None
        task_id = _coerce_task_id(value)
        if task_id is None:
            skipped.append(SkippedRow(row=row_no, reason="单号无效"))
            continue
        _dedupe_append(task_ids, seen, task_id)
    return ParsedReviewFile(
        template="A",
        task_ids=task_ids,
        skipped_rows=skipped,
        detected_sheet=name,
    )


def _find_id_column(columns: list[str]) -> str | None:
    """沿用 excel_reader 关键词词典（精确优先 → 模糊匹配）。"""
    high_priority = {"缺陷单号", "故障单号", "任务单号", "taskno", "task_id", "taskid"}
    for col in columns:
        if col.lower() in high_priority:
            return col
    for col in columns:
        col_lower = col.lower()
        if any(keyword in col_lower for keyword in ("单号", "id", "任务")):
            return col
    return None


def parse_review_file(
    path: Path | str,
    *,
    max_rows: int = DEFAULT_MAX_ROWS,
    max_cols: int = DEFAULT_MAX_COLS,
    column_mapping: dict[str, str] | None = None,
) -> ParsedReviewFile:
    """解析复盘文件：先探测模板 B（eDo），未命中退模板 A，最后 column_mapping 兜底。

    AC-3.4: 行/列上限（FileTooLargeError）；无法识别（UnrecognizedFormatError）。
    column_mapping 语义：标准列名 -> 文件实际列名（如 {"urId": "工单编号"}）。
    """
    matrices = _load_sheet_matrices(Path(path))
    for name, matrix in matrices.items():
        if len(matrix) > max_rows or any(len(row) > max_cols for row in matrix):
            raise FileTooLargeError(
                f"sheet {name!r} exceeds limits (rows<={max_rows}, cols<={max_cols})"
            )

    # 模板 B 探测：表头含 urId 的候选 sheet（优先含 Issue No 的主表）
    urid_sheets: list[tuple[str, list[list[Any]], int, dict[int, str]]] = []
    for name, matrix in matrices.items():
        located = _locate_header(matrix)
        if located is None:
            continue
        header_row, header = located
        if _norm_header(_URID_COL) in {_norm_header(v) for v in header.values()}:
            urid_sheets.append((name, matrix, header_row, header))
    if urid_sheets:
        main = next(
            (
                sheet
                for sheet in urid_sheets
                # delphi R2 minor：主表选择同样走归一匹配（大小写不敏感），
                # 小写 "issue no" 表头不再退化到 fallback 分支
                if sheet[0] != ISSUE_MAP_SHEET
                and _norm_header(_ISSUE_COL) in {_norm_header(v) for v in sheet[3].values()}
            ),
            next(
                (sheet for sheet in urid_sheets if sheet[0] != ISSUE_MAP_SHEET),
                urid_sheets[0],
            ),
        )
        name, matrix, header_row, header = main
        return _parse_template_b(name, matrix, header_row, header, matrices)

    # 模板 A：任一 sheet 经关键词词典命中
    for name, matrix in matrices.items():
        located = _locate_header(matrix)
        if located is None:
            continue
        header_row, header = located
        id_column = _find_id_column(list(header.values()))
        if id_column is not None:
            return _parse_template_a(name, matrix, header_row, header, id_column)

    # column_mapping 显式兜底：在表头扫描区内直接按映射名定位（映射名可不含
    # urId/单号关键词，不适用 _locate_header）；映射后含 Issue No → 模板 B 语义
    if column_mapping:
        mapped = column_mapping.get(_URID_COL)
        if mapped:
            for name, matrix in matrices.items():
                for header_row, row in enumerate(matrix[:HEADER_SCAN_ROWS]):
                    header = {
                        index: str(value).strip()
                        for index, value in enumerate(row)
                        if value is not None and str(value).strip()
                    }
                    if mapped not in header.values():
                        continue
                    issue_mapped = column_mapping.get(_ISSUE_COL)
                    if issue_mapped and issue_mapped in header.values():
                        return _parse_template_b(name, matrix, header_row, header, matrices)
                    return _parse_template_a(name, matrix, header_row, header, mapped)

    raise UnrecognizedFormatError(
        "无法识别复盘文件格式：未找到单号列（可用 column_mapping 显式映射）"
    )
