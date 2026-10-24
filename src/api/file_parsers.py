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
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final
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
    return _positive_or_none(int(converted_f))


def _positive_or_none(task_id: int) -> int | None:
    """正整数原样返回，否则 None（0 与负数都不是合法单号）。"""
    if task_id > 0:
        return task_id
    return None


def _fill_merged_cell(matrix: list[list[Any]], rng: Any) -> None:
    """把一个合并区域的值填成左上格的值（M7）。

    区域可能越出实际矩阵边界（空行/空列），所以行、列两个方向都要各自夹取。
    """
    if rng.min_row - 1 >= len(matrix):
        return
    row_data = matrix[rng.min_row - 1]
    if rng.min_col - 1 >= len(row_data):
        return
    top_left = row_data[rng.min_col - 1]
    for r in range(rng.min_row, min(rng.max_row, len(matrix)) + 1):
        target_row = matrix[r - 1]
        for c in range(rng.min_col, min(rng.max_col, len(target_row)) + 1):
            target_row[c - 1] = top_left


def _sheet_matrix(worksheet: Any) -> list[list[Any]]:
    """读一个 sheet 为矩阵并展开合并单元格。"""
    matrix = [list(row) for row in worksheet.iter_rows(values_only=True)]
    for rng in worksheet.merged_cells.ranges:
        _fill_merged_cell(matrix, rng)
    return matrix


def _load_sheet_matrices(path: Path) -> dict[str, list[list[Any]]]:
    """读取全部（非跳过）sheet 为矩阵；合并单元格值取左上格填充（M7）。"""
    try:
        workbook = load_workbook(path, data_only=True)
    except (BadZipFile, InvalidFileException, OSError) as error:
        # 损坏/伪装 .xlsx 统一转格式错误 → 路由层 422（blind-review M8）
        raise UnrecognizedFormatError(f"cannot read workbook: {path.name}") from error
    matrices = {
        name: _sheet_matrix(workbook[name])
        for name in workbook.sheetnames
        if not _SKIP_SHEET_PATTERN.match(name)
    }
    workbook.close()
    return matrices


def _header_cells(row: list[Any]) -> dict[int, str]:
    """把一行转成 `{列下标: 去空白后的列名}`，空格子直接跳过。"""
    return {
        index: str(value).strip()
        for index, value in enumerate(row)
        if value is not None and str(value).strip()
    }


def _looks_like_header(cells: dict[int, str]) -> bool:
    """任一单元格命中表头关键词即算表头行。"""
    return any(any(hint in name.lower() for hint in _HEADER_HINTS) for name in cells.values())


def _locate_header(matrix: list[list[Any]]) -> tuple[int, dict[int, str]] | None:
    """扫描前 5 行，返回 (表头行下标, {列下标: 列名})；无命中返回 None。

    以关键词命中为判定依据，不设最少列数门槛：模板 A 单列表
    （如仅"缺陷单号"一列）只有 1 个表头单元格。
    """
    for row_index, row in enumerate(matrix[:HEADER_SCAN_ROWS]):
        cells = _header_cells(row)
        if _looks_like_header(cells):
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


def _cell(row: list[Any], index: int | None) -> Any:
    """按列下标安全取值：下标为 None 或越界时返回 None（**不是** IndexError）。"""
    if index is None or index >= len(row):
        return None
    return row[index]


def _cell_text(row: list[Any], index: int | None) -> str:
    """按列下标取"非空文本"：None / 空白一律归空串。"""
    value = _cell(row, index)
    return "" if value is None else str(value).strip()


def _locate_two_columns(
    matrix: list[list[Any]], first: str, second: str
) -> tuple[int, int, int] | None:
    """定位含两列的表头行：返回 `(表头行下标, 第一列下标, 第二列下标)`。

    任一步失败（找不到表头 / 缺任一列）都返回 None。
    """
    located = _locate_header(matrix)
    if located is None:
        return None
    header_row, header = located
    first_col = _column_of(header, first)
    second_col = _column_of(header, second)
    if first_col is None or second_col is None:
        return None
    return header_row, first_col, second_col


def _row_issue_pair(row: list[Any], urid_col: int, issue_col: int) -> tuple[int, str] | None:
    """从一行取 `(单号, issue_no)`；任一不可用返回 None（该行跳过）。"""
    task_id = _coerce_task_id(_cell(row, urid_col))
    issue_no = _cell_text(row, issue_col)
    if task_id is None or not issue_no:
        return None
    return task_id, issue_no


def _supplement_from_incident_sheet(
    matrices: dict[str, list[list[Any]]], meta: dict[int, dict[str, Any]]
) -> None:
    """Incident sheet（urId + Issue No，issue_map 同构）补充主清单缺失的 issue_no。"""
    matrix = matrices.get(ISSUE_MAP_SHEET)
    if matrix is None:
        return
    located = _locate_two_columns(matrix, _URID_COL, _ISSUE_COL)
    if located is None:
        return
    header_row, urid_col, issue_col = located
    for row in matrix[header_row + 1 :]:
        pair = _row_issue_pair(row, urid_col, issue_col)
        if pair is not None:
            meta.setdefault(pair[0], {}).setdefault("issue_no", pair[1])


def _normalized_header(header: dict[int, str]) -> list[tuple[int, str, str]]:
    """表头 → `[(列下标, 原列名, 归一列名)]`（归一值只算一次，避免多次 casefold）。"""
    return [(index, col, _norm_header(col)) for index, col in header.items()]


def _column_plan(
    header: dict[int, str],
) -> tuple[dict[int, str], dict[int, str]]:
    """表头 → `(元数据列 {下标: 标准键}, 透传列 {下标: 原列名})`。

    元数据列按 `_META_COL_KEYS` 归一后匹配（大小写不敏感）；
    透传列是"既不是 urId、也不是已知元数据列"的所有列。
    """
    norm_meta_keys = {_norm_header(key): key for key in _META_COL_KEYS}
    urid_norm = _norm_header(_URID_COL)
    meta_cols: dict[int, str] = {}
    extra_cols: dict[int, str] = {}
    for index, col, norm in _normalized_header(header):
        if norm in norm_meta_keys:
            meta_cols[index] = _META_COL_KEYS[norm_meta_keys[norm]]
        elif norm != urid_norm:
            extra_cols[index] = col
    return meta_cols, extra_cols


def _iter_id_rows(
    matrix: list[list[Any]],
    header_row: int,
    id_col: int,
) -> Iterator[tuple[int, list[Any], int | None]]:
    """逐数据行产出 `(Excel 1-based 行号, 该行, 单号或 None)`。

    单号为 None 时由调用方记一条 skipped —— **原因文案由调用方给**：
    模板 A 叫"单号无效"、模板 B 叫"urId 无效"，两条测试都钉着这两个字面量。
    """
    for offset, row in enumerate(matrix[header_row + 1 :]):
        yield header_row + 2 + offset, row, _coerce_task_id(_cell(row, id_col))


def _apply_row_meta(entry: dict[str, Any], row: list[Any], meta_cols: dict[int, str]) -> None:
    """把一行里的元数据列写进 entry（已有值不覆盖，空格子跳过）。"""
    for index, key in meta_cols.items():
        text = _cell_text(row, index)
        if text:
            entry.setdefault(key, text)


def _apply_row_extra(entry: dict[str, Any], row: list[Any], extra_cols: dict[int, str]) -> None:
    """把一行里的透传列写进 `entry["extra"]`（`setdefault` 语义逐层保留）。"""
    for index, col_name in extra_cols.items():
        text = _cell_text(row, index)
        if text:
            entry.setdefault("extra", {}).setdefault(col_name, text)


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
    meta_cols, extra_cols = _column_plan(header)
    task_ids: list[int] = []
    seen: set[int] = set()
    skipped: list[SkippedRow] = []
    meta: dict[int, dict[str, Any]] = {}
    for row_no, row, task_id in _iter_id_rows(matrix, header_row, urid_col):
        if task_id is None:
            skipped.append(SkippedRow(row=row_no, reason="urId 无效"))
            continue
        _dedupe_append(task_ids, seen, task_id)
        entry = meta.setdefault(task_id, {})
        _apply_row_meta(entry, row, meta_cols)
        _apply_row_extra(entry, row, extra_cols)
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
    for row_no, _row, task_id in _iter_id_rows(matrix, header_row, id_col):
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


#: 单号列的精确匹配词典（小写比较）。
_ID_COLUMN_EXACT: Final = frozenset(
    {"缺陷单号", "故障单号", "任务单号", "taskno", "task_id", "taskid"}
)

#: 单号列的模糊匹配关键词（按出现顺序检查，先命中先用）。
_ID_COLUMN_FUZZY: Final = ("单号", "id", "任务")


def _matches_fuzzy_keyword(col: str) -> bool:
    """列名是否含任一模糊关键词（小写比较）。"""
    lowered = col.lower()
    return any(keyword in lowered for keyword in _ID_COLUMN_FUZZY)


def _find_exact_column(columns: list[str]) -> str | None:
    """精确词典命中的第一个列名（无命中返回 None）。"""
    return next((col for col in columns if col.lower() in _ID_COLUMN_EXACT), None)


def _find_fuzzy_column(columns: list[str]) -> str | None:
    """模糊关键词命中的第一个列名（无命中返回 None）。"""
    return next((col for col in columns if _matches_fuzzy_keyword(col)), None)


def _find_id_column(columns: list[str]) -> str | None:
    """沿用 excel_reader 关键词词典（精确优先 → 模糊匹配）。"""
    return _find_exact_column(columns) or _find_fuzzy_column(columns)


#: 一个候选 sheet：`(sheet 名, 矩阵, 表头行下标, 表头 {列下标: 列名})`。
_SheetCandidate = tuple[str, list[list[Any]], int, dict[int, str]]


def _ensure_within_limits(
    matrices: dict[str, list[list[Any]]], max_rows: int, max_cols: int
) -> None:
    """AC-3.4：任一 sheet 超出行/列上限即拒（FileTooLargeError）。"""
    for name, matrix in matrices.items():
        if len(matrix) > max_rows or any(len(row) > max_cols for row in matrix):
            raise FileTooLargeError(
                f"sheet {name!r} exceeds limits (rows<={max_rows}, cols<={max_cols})"
            )


def _header_has(header: dict[int, str], column: str) -> bool:
    """表头里是否有某一列（归一比较，大小写不敏感）。"""
    target = _norm_header(column)
    return any(_norm_header(value) == target for value in header.values())


def _urid_sheets(matrices: dict[str, list[list[Any]]]) -> list[_SheetCandidate]:
    """找出表头含 urId 的候选 sheet（保 sheet 顺序）。"""
    candidates: list[_SheetCandidate] = []
    for name, matrix in matrices.items():
        located = _locate_header(matrix)
        if located is None:
            continue
        header_row, header = located
        if _header_has(header, _URID_COL):
            candidates.append((name, matrix, header_row, header))
    return candidates


def _is_full_main_sheet(sheet: _SheetCandidate) -> bool:
    """是否是"完整主清单"：不是 issue_map 且表头含 Issue No。"""
    return sheet[0] != ISSUE_MAP_SHEET and _header_has(sheet[3], _ISSUE_COL)


def _is_non_issue_map(sheet: _SheetCandidate) -> bool:
    """是否是 issue_map 之外的表。"""
    return sheet[0] != ISSUE_MAP_SHEET


def _first_where(candidates: list[_SheetCandidate], keep: Callable[[_SheetCandidate], bool]) -> Any:
    """按顺序取第一个满足条件的候选；无命中返回 None。"""
    return next((sheet for sheet in candidates if keep(sheet)), None)


def _pick_main_sheet(candidates: list[_SheetCandidate]) -> _SheetCandidate:
    """在候选里挑主表，优先级：

    ① 不是 issue_map 且表头含 Issue No（最完整的主清单）
    ② 第一个不是 issue_map 的
    ③ 第一个候选（全是 issue_map 时）
    """
    tier1 = _first_where(candidates, _is_full_main_sheet)
    tier2 = _first_where(candidates, _is_non_issue_map)
    return tier1 or tier2 or candidates[0]


def _try_template_b(
    matrices: dict[str, list[list[Any]]],
) -> ParsedReviewFile | None:
    """模板 B 探测：表头含 urId 的候选 sheet（优先含 Issue No 的主表）。"""
    candidates = _urid_sheets(matrices)
    if not candidates:
        return None
    name, matrix, header_row, header = _pick_main_sheet(candidates)
    return _parse_template_b(name, matrix, header_row, header, matrices)


def _try_template_a(
    matrices: dict[str, list[list[Any]]],
) -> ParsedReviewFile | None:
    """模板 A：任一 sheet 经关键词词典命中。"""
    for name, matrix in matrices.items():
        located = _locate_header(matrix)
        if located is None:
            continue
        header_row, header = located
        id_column = _find_id_column(list(header.values()))
        if id_column is not None:
            return _parse_template_a(name, matrix, header_row, header, id_column)
    return None


def _parse_mapped_sheet(
    name: str,
    matrix: list[list[Any]],
    header_row: int,
    header: dict[int, str],
    matrices: dict[str, list[list[Any]]],
    mapped: str,
    issue_mapped: str | None,
) -> ParsedReviewFile:
    """按显式映射解析一个已命中的表头行。

    同时给了 Issue No 映射且该列在表头里 ⇒ 按模板 B 语义（会带 incident_meta）；
    否则按模板 A 语义（只取单号）。
    """
    if issue_mapped and issue_mapped in header.values():
        return _parse_template_b(name, matrix, header_row, header, matrices)
    return _parse_template_a(name, matrix, header_row, header, mapped)


def _find_mapped_header(
    matrices: dict[str, list[list[Any]]], mapped: str
) -> tuple[str, list[list[Any]], int, dict[int, str]] | None:
    """在表头扫描区内按显式映射名定位首个命中行。

    返回 `(sheet 名, 矩阵, 表头行下标, 表头)`；全部 sheet 都没命中返回 None。
    """
    for name, matrix in matrices.items():
        for header_row, row in enumerate(matrix[:HEADER_SCAN_ROWS]):
            header = _header_cells(row)
            if mapped in header.values():
                return name, matrix, header_row, header
    return None


def _try_column_mapping(
    matrices: dict[str, list[list[Any]]],
    column_mapping: dict[str, str] | None,
) -> ParsedReviewFile | None:
    """column_mapping 显式兜底。

    在表头扫描区内直接按映射名定位（映射名可不含 urId/单号关键词，
    不适用 `_locate_header`）；映射后若同时给了 Issue No 映射 → 按模板 B 语义解析。
    """
    mapping = column_mapping or {}
    mapped = mapping.get(_URID_COL)
    if not mapped:
        return None
    found = _find_mapped_header(matrices, mapped)
    if found is None:
        return None
    name, matrix, header_row, header = found
    return _parse_mapped_sheet(
        name, matrix, header_row, header, matrices, mapped, mapping.get(_ISSUE_COL)
    )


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
    _ensure_within_limits(matrices, max_rows, max_cols)
    parsed = (
        _try_template_b(matrices)
        or _try_template_a(matrices)
        or _try_column_mapping(matrices, column_mapping)
    )
    if parsed is not None:
        return parsed
    raise UnrecognizedFormatError(
        "无法识别复盘文件格式：未找到单号列（可用 column_mapping 显式映射）"
    )
