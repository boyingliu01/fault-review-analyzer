"""从业务复盘xlsx提取 urId → 责任产品线 映射，输出 output/product_line_map.json。

权威口径：三个产品线 defect sheet 的"责任产品线"字段直接反映业务归属，
替代 generate_client_report.py 原先按标题关键词的推断（与业务口径不一致
率 34%，62/181——ZSmart_DRM 硬编码归 BSS 但 GOMO 类实际归数渠，电商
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

import openpyxl  # type: ignore[import-untyped]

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


def extract(src_dir: Path) -> dict[str, list[str]]:
    """扫描 defect sheet，汇总 urId → [责任产品线取值,...]（保留重复以检测冲突）。"""
    mapping: dict[str, list[str]] = defaultdict(list)
    files = sorted(src_dir.glob("新电泄漏缺陷复盘结论（*）.xlsx"))
    if not files:
        raise FileNotFoundError(f"{src_dir} 下未找到复盘结论xlsx")
    for fp in files:
        wb = openpyxl.load_workbook(fp, read_only=True, data_only=True)
        for ws in wb.worksheets:
            if not ws.title.startswith(DEFECT_SHEET_PREFIX):
                continue
            rows = list(ws.iter_rows(values_only=True))
            if len(rows) < 2:
                continue
            header = [str(c).strip() if c is not None else "" for c in rows[0]]
            i_urid = find_col(header, "urId")
            i_line = find_col(header, "责任产品线")
            if i_urid < 0 or i_line < 0:
                print(f"  跳过（缺 urId/责任产品线 列）: {fp.name} [{ws.title}]")
                continue
            for row in rows[1:]:
                urid = row[i_urid] if i_urid < len(row) else None
                line = row[i_line] if i_line < len(row) else None
                if urid is None or str(urid).strip() == "":
                    continue
                line_s = str(line).strip() if line is not None else ""
                if line_s:
                    mapping[str(int(urid))].append(line_s)
        wb.close()
    return mapping


def main() -> None:
    if len(sys.argv) > 1:
        src_dir = Path(sys.argv[1])
    else:
        env_src = os.environ.get(SRC_DIR_ENV, "").strip()
        if not env_src:
            print(
                f"[错误] 未提供业务复盘 xlsx 所在目录。请传入位置参数，或设置 {SRC_DIR_ENV} "
                "环境变量（目录需含名为 defect* 的 sheet、带『urId』『责任产品线』列的 xlsx）。",
                file=sys.stderr,
            )
            raise SystemExit(1)
        src_dir = Path(env_src)
    if not src_dir.is_dir():
        print(f"[错误] 数据源目录不存在或不是目录: {src_dir}", file=sys.stderr)
        raise SystemExit(1)

    mapping = extract(src_dir)
    if not mapping:
        print(
            f"[错误] 在 {src_dir} 未提取到任何 urId→责任产品线映射"
            "（目录下无 defect* sheet，或缺『urId』『责任产品线』列）。",
            file=sys.stderr,
        )
        raise SystemExit(1)

    # 冲突检测：同一 urId 在多表取值不一致
    resolved: dict[str, str] = {}
    conflicts: dict[str, list[str]] = {}
    for urid, lines in mapping.items():
        uniq = sorted(set(lines))
        if len(uniq) == 1:
            resolved[urid] = uniq[0]
        else:
            conflicts[urid] = uniq
            resolved[urid] = uniq[0]  # 冲突时取字典序第一个，明细记入 _meta

    dist: dict[str, int] = defaultdict(int)
    for v in resolved.values():
        dist[v] += 1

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

    print(f"提取 {len(resolved)} 个 urId → 责任产品线")
    print(f"产品线分布: {dict(dist)}")
    if conflicts:
        print(f"跨表取值冲突 {len(conflicts)} 个（已取字典序第一个，见 _meta.conflicts）:")
        for u, vals in list(conflicts.items())[:20]:
            print(f"  {u}: {vals}")
    print(f"已写入: {out_file}")


if __name__ == "__main__":
    main()
