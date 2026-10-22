"""Excel 故障单号读取工具。

从 Excel 文件中读取故障单号列表，供 CLI 批量分析使用。
支持 pandas 与 openpyxl 两种后端。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from loguru import logger

# 精确/高优先级列名（全小写比较）
_HIGH_PRIORITY_COLUMNS = frozenset(
    {"缺陷单号", "故障单号", "任务单号", "taskno", "task_id", "taskid"}
)
# 模糊匹配关键词：列名含其一即视为候选单号列
_FUZZY_KEYWORDS = ("单号", "id", "任务")


def _load_frame(path: Path) -> Any:
    """读 Excel 到 DataFrame；任何底层异常都转成 ValueError（带原路径与原因）。"""
    try:
        import pandas as pd

        return pd.read_excel(path)
    except Exception as e:
        raise ValueError(f"无法读取 Excel 文件 {path}: {e}") from e


_INVALID = object()  # 解析失败哨兵（与"非正数但解析成功"区分）


def _parse_task_id(value: Any) -> Any:
    """把单元格值解析成正整数单号。

    返回值三种：
    - 正整数：有效单号
    - `_INVALID`：无法解析（调用方记 warning）
    - 其它整数（<= 0）：解析成功但不合业务要求，**静默跳过**（原实现如此）
    """
    try:
        return int(str(value).strip())
    except (ValueError, TypeError):
        return _INVALID


def _extract_task_ids(column_values: list[Any]) -> list[int]:
    """逐格解析单号：无效值记 warning 后跳过，非正数静默跳过。"""
    task_ids: list[int] = []
    for value in column_values:
        task_id = _parse_task_id(value)
        if task_id is _INVALID:
            logger.warning(f"跳过无效单号: {value}")
            continue
        if task_id > 0:
            task_ids.append(task_id)
    return task_ids


def _dedupe_keep_order(task_ids: list[int]) -> list[int]:
    """去重并保持首次出现顺序。"""
    seen: set[int] = set()
    deduped = []
    for task_id in task_ids:
        if task_id not in seen:
            seen.add(task_id)
            deduped.append(task_id)
    return deduped


def read_task_ids_from_excel(file_path: str | Path) -> list[int]:
    """从 Excel 文件读取故障单号列表。

    自动识别包含"单号/ID/任务"等关键词的列作为故障单号来源，
    兼容多种列名（缺陷单号、任务ID、taskNo 等）。

    Args:
        file_path: Excel 文件路径（.xlsx / .xls）

    Returns:
        故障单号整数列表。

    Raises:
        FileNotFoundError: 文件不存在
        ValueError: 未找到有效列或读取失败
    """
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"Excel 文件不存在: {path}")

    df = _load_frame(path)
    if df.empty:
        return []

    # 识别故障单号列（优先匹配常见列名）
    id_column = _find_id_column([str(c) for c in df.columns])
    if id_column is None:
        raise ValueError(
            f"未找到故障单号列。请确保 Excel 包含含'单号/ID/任务'等关键词的列，"
            f"当前列: {list(df.columns)}"
        )

    # 提取、清洗、去重（保持原顺序）
    return _dedupe_keep_order(_extract_task_ids(df[id_column].dropna().tolist()))


def _is_high_priority(col: str) -> bool:
    return str(col).lower() in _HIGH_PRIORITY_COLUMNS


def _is_fuzzy_match(col: str) -> bool:
    lowered = str(col).lower()
    return any(keyword in lowered for keyword in _FUZZY_KEYWORDS)


def _first_matching(columns: list[str], predicate: Any) -> str | None:
    """返回第一个满足 predicate 的列名；没有则 None。"""
    return next((str(col) for col in columns if predicate(col)), None)


def _find_id_column(columns: list[str]) -> str | None:
    """在列名中查找故障单号列（先精确匹配，再模糊匹配）。

    Returns:
        匹配的列名，未找到返回 None。
    """
    # 显式判 None：空字符串是合法的列名，用 `or` 会把它当成"没匹配到"而继续兜底
    exact = _first_matching(columns, _is_high_priority)
    if exact is not None:
        return exact
    return _first_matching(columns, _is_fuzzy_match)
