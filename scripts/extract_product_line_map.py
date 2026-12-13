"""从业务复盘xlsx提取 urId → 责任产品线 映射，输出 output/product_line_map.json。

权威口径：三个产品线 defect sheet 的"责任产品线"字段直接反映业务归属，
替代 generate_client_report.py 原先按标题关键词的推断（与业务口径不一致
率 34%，62/181——ExampleProduct_DRM 硬编码归 BSS 但 GOMO 类实际归数渠，电商
产品线在标题推断中不存在）。

数据源（必填，经 CLI 位置参数或 PRODUCT_LINE_SRC_DIR 环境变量提供）:
    <业务复盘 xlsx 所在目录> —— 目录下名为 defect* 的 sheet，需含『urId』『责任产品线』列。
    不再内置任何个人机器绝对路径（避免泄露内部组织架构，且在非原作者机器上必崩）。

用法:
    python scripts/extract_product_line_map.py <业务xlsx所在目录>
    # 或经环境变量提供目录后再运行：
    #   Windows PowerShell:  $env:PRODUCT_LINE_SRC_DIR="<业务xlsx所在目录>"
    #   Linux/macOS:         export PRODUCT_LINE_SRC_DIR="<业务xlsx所在目录>"
    python scripts/extract_product_line_map.py
"""

from __future__ import annotations

import os
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.utils import atomic_write_json  # noqa: E402

OUT_DIR = ROOT / "output"
# 数据源目录经 CLI 位置参数或此环境变量提供，不内置任何个人机器绝对路径。
SRC_DIR_ENV = "PRODUCT_LINE_SRC_DIR"
DEFECT_SHEET_PREFIX = "defect"


def find_col(header: list[str], *names: str) -> int:
    """按候选名顺序查找列索引（精确匹配优先）。"""
    for name in names:
        for i, h in enumerate(header):
            if h == name:
                return i
    return -1


def _cell(row: tuple, idx: int) -> object | None:
    """按列索引取单元格；该行列数不足时给 None。"""
    return row[idx] if idx < len(row) else None


def _header_of(rows: list[tuple]) -> list[str]:
    """首行表头，统一转成去空格字符串（None → 空串）。"""
    return [str(c).strip() if c is not None else "" for c in rows[0]]


def _urid_text(cell: object | None) -> str | None:
    """urId 单元格归一成字符串；空值返回 None（该行跳过）。

    `int(...)` 对 `900001.0` 这类 float 会得到 `900001`，是原实现的口径；
    `int("900001")` 这类字符串也照样成立。
    """
    if cell is None or str(cell).strip() == "":
        return None
    if isinstance(cell, int | float | str):
        return str(int(cell))
    return str(int(str(cell)))


def _add_row(mapping: dict[str, list[str]], row: tuple, i_urid: int, i_line: int) -> None:
    """把一行并入映射：urId 有效**且**产品线非空才记。"""
    urid = _urid_text(_cell(row, i_urid))
    line = _cell(row, i_line)
    line_s = str(line).strip() if line is not None else ""
    if urid is not None and line_s:
        mapping[urid].append(line_s)


def _add_sheet(mapping: dict[str, list[str]], fp: Path, title: str, rows: list[tuple]) -> None:
    """处理一个 sheet：表头缺列就打印跳过、否则逐行并入。"""
    if len(rows) < 2:
        return
    header = _header_of(rows)
    i_urid = find_col(header, "urId")
    i_line = find_col(header, "责任产品线")
    if i_urid < 0 or i_line < 0:
        print(f"  跳过（缺 urId/责任产品线 列）: {fp.name} [{title}]")
        return
    for row in rows[1:]:
        _add_row(mapping, row, i_urid, i_line)


def extract(src_dir: Path) -> dict[str, list[str]]:
    """扫描 defect sheet，汇总 urId → [责任产品线取值,...]（保留重复以检测冲突）。"""
    mapping: dict[str, list[str]] = defaultdict(list)
    files = sorted(src_dir.glob("新电泄漏缺陷复盘结论（*）.xlsx"))
    if not files:
        raise FileNotFoundError(f"{src_dir} 下未找到复盘结论xlsx")
    for fp in files:
        wb = openpyxl.load_workbook(fp, read_only=True, data_only=True)
        for ws in wb.worksheets:
            if ws.title.startswith(DEFECT_SHEET_PREFIX):
                _add_sheet(mapping, fp, ws.title, list(ws.iter_rows(values_only=True)))
        wb.close()
    return mapping


_ERR_NO_DIR = (
    f"[错误] 未提供业务复盘 xlsx 所在目录。请传入位置参数，或设置 {SRC_DIR_ENV} "
    "环境变量（目录需含名为 defect* 的 sheet、带『urId』『责任产品线』列的 xlsx）。"
)


def _resolve_src_dir() -> Path:
    """定数据源目录：位置参数优先，其次环境变量；都没有则报错退出。"""
    if len(sys.argv) > 1:
        return Path(sys.argv[1])
    env_src = os.environ.get(SRC_DIR_ENV, "").strip()
    if not env_src:
        print(_ERR_NO_DIR, file=sys.stderr)
        raise SystemExit(1)
    return Path(env_src)


def _require_mapping(mapping: dict[str, list[str]], src_dir: Path) -> None:
    """一条都没提取到就报错退出。"""
    if mapping:
        return
    print(
        f"[错误] 在 {src_dir} 未提取到任何 urId→责任产品线映射"
        "（目录下无 defect* sheet，或缺『urId』『责任产品线』列）。",
        file=sys.stderr,
    )
    raise SystemExit(1)


def _resolve_conflicts(
    mapping: dict[str, list[str]],
) -> tuple[dict[str, str], dict[str, list[str]]]:
    """把 urId → [多表取值] 压成单一取值，并挑出跨表冲突的 urId。

    冲突时取字典序第一个（原实现口径），明细由调用方写进 `_meta.conflicts`。
    """
    resolved: dict[str, str] = {}
    conflicts: dict[str, list[str]] = {}
    for urid, lines in mapping.items():
        uniq = sorted(set(lines))
        resolved[urid] = uniq[0]
        if len(uniq) > 1:
            conflicts[urid] = uniq
    return resolved, conflicts


def _distribution(resolved: dict[str, str]) -> dict[str, int]:
    """各产品线的 urId 个数。"""
    dist: dict[str, int] = defaultdict(int)
    for v in resolved.values():
        dist[v] += 1
    return dist


def _print_result(
    resolved: dict[str, str],
    dist: dict[str, int],
    conflicts: dict[str, list[str]],
    out_file: Path,
) -> None:
    """末屏统计（顺序与文案是既有输出契约）。"""
    print(f"提取 {len(resolved)} 个 urId → 责任产品线")
    print(f"产品线分布: {dict(dist)}")
    if conflicts:
        print(f"跨表取值冲突 {len(conflicts)} 个（已取字典序第一个，见 _meta.conflicts）:")
        for u, vals in list(conflicts.items())[:20]:
            print(f"  {u}: {vals}")
    print(f"已写入: {out_file}")


def main() -> None:
    src_dir = _resolve_src_dir()
    if not src_dir.is_dir():
        print(f"[错误] 数据源目录不存在或不是目录: {src_dir}", file=sys.stderr)
        raise SystemExit(1)

    mapping = extract(src_dir)
    _require_mapping(mapping, src_dir)

    resolved, conflicts = _resolve_conflicts(mapping)
    dist = _distribution(resolved)

    out = {
        "_meta": {
            "description": "业务复盘xlsx『责任产品线』字段 → urId 权威映射",
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "source_dir": str(src_dir),
            "count": len(resolved),
            "distribution": dict(dist),
            "conflicts": conflicts,
            "usage": "generate_client_report.py 优先查此映射，未命中回退标题推断",
        },
        "map": resolved,
    }
    out_file = OUT_DIR / "product_line_map.json"
    atomic_write_json(out_file, out)
    _print_result(resolved, dist, conflicts, out_file)


if __name__ == "__main__":
    main()
