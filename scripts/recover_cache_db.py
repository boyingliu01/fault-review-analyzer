"""从被清空的 cache.db 中恢复被删除的 task 数据（SQLite 页级解析恢复）.

背景：
    CacheManager.__init__ 会在构造时执行 cleanup_expired()
    （src/cache/manager.py）。全量 pytest 期间，某测试实例化了指向真实库
    data/cache/cache.db 的 CacheManager，此时 194 条 task 数据均已过 TTL
    （CACHE_TTL=86400，数据 8/27 fetch），构造即被全部删除。
    删除后 page_count=14762、freelist_count=14759：被删页几乎未被覆盖，
    可通过解析表 btree 叶页与 overflow 链恢复原始 record。

方法：
    1. 扫描文件全部 4096 字节页，识别表 btree 叶页（btree header 首字节 0x0D）；
    2. 解析 cell 指针数组与 cell（payload_len varint + rowid varint + payload），
       payload 溢出时沿 overflow 页链（页首 4 字节 next 指针）拼接；
    3. 按 SQLite record 格式反序列化（header varint + serial types + body），
       取第 2 列 data TEXT（task JSON）；
    4. json.loads 校验：顶层须含 task_id 与 title 才收；
    5. 按 task_id 去重。dry-run 只统计校验；--write 时先备份原文件再写回
       cache 表（expires_at 续期 30 天，避免再次被 cleanup_expired 清除）。

用法：
    python scripts/recover_cache_db.py            # dry-run：只统计与校验
    python scripts/recover_cache_db.py --write    # 备份原库后写回
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import struct
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).parent.parent
DB_PATH = ROOT / "data" / "cache" / "cache.db"
PAGE_SIZE = 4096


def read_varint(buf: bytes, offset: int) -> tuple[int, int]:
    """读取 SQLite varint，返回 (值, 新偏移)。"""
    result = 0
    for i in range(8):
        byte = buf[offset + i]
        result = (result << 7) | (byte & 0x7F)
        if not byte & 0x80:
            return result, offset + i + 1
    result = (result << 8) | buf[offset + 8]
    return result, offset + 9


def serial_size(st: int) -> int:
    """SQLite record serial type 对应的内容字节数。"""
    if st >= 12:
        return (st - 12) // 2 if st % 2 == 0 else (st - 13) // 2
    return (0, 1, 2, 3, 4, 6, 8, 8, 0, 0, 0, 0)[st]


def _read_header_types(payload: bytes) -> tuple[int, list[int]]:
    """读 record header，返回 (header_len, serial types 列表)。"""
    header_len, offset = read_varint(payload, 0)
    if header_len <= 0 or header_len > len(payload):
        raise IndexError("invalid header length")
    types: list[int] = []
    while offset < header_len:
        st, offset = read_varint(payload, offset)
        types.append(st)
    return header_len, types


def _decode_int(raw: bytes) -> int:
    """serial type 1..6：大端有符号整数（宽度由 serial_size 决定）。"""
    return int.from_bytes(raw, "big", signed=True)


_TYPE_INT = range(1, 7)
_CONST_TYPES = (8, 9)


def _is_text_type(st: int) -> bool:
    """奇数且 >=13 的 serial type 是 TEXT（偶数 >=12 是 BLOB）。"""
    return st >= 13 and st % 2 == 1


def _const_value(st: int) -> int:
    """serial type 8 是常量 0、9 是常量 1（占位 0 字节）。"""
    return st - 8


def _blob_or_text(st: int, raw: bytes) -> Any:
    """TEXT（奇数且 >=13）解码成 str，其余原样返回 bytes。"""
    return raw.decode("utf-8", errors="replace") if _is_text_type(st) else raw


def _decode_serial(st: int, raw: bytes) -> Any:
    """按 serial type 解码一个字段值。

    分支顺序即原实现的 if/elif 顺序：NULL(0) → 整数(1..6) → float(7) → 常量 0(8)/
    1(9) → 奇数且 >=13 为 TEXT → 其余按 BLOB 原样返回。
    """
    if st == 0:
        return None
    if st in _TYPE_INT:
        return _decode_int(raw)
    if st == 7:
        return struct.unpack(">d", raw)[0]
    if st in _CONST_TYPES:
        return _const_value(st)
    return _blob_or_text(st, raw)


def parse_record(payload: bytes) -> list[Any]:
    """反序列化 SQLite record：header + serial types + body。"""
    header_len, types = _read_header_types(payload)
    values: list[Any] = []
    body = header_len
    for st in types:
        size = serial_size(st)
        values.append(_decode_serial(st, payload[body : body + size]))
        body += size
    return values


def _page_geometry(data: bytes) -> tuple[int, int, int]:
    """返回 (page_count, usable, min_local)——溢出判定要用的三个量。

    `reserved` 取自文件头 offset 20（每页保留字节数），`max_local = usable - 35`、
    `min_local` 按 SQLite 官方公式；三者都是全文件统一的常量，不必每页重算。
    """
    usable = PAGE_SIZE - data[20]
    min_local = ((usable - 12) * 32) // 255 - 23
    return len(data) // PAGE_SIZE, usable, min_local


def _chain_overflow(
    data: bytes, page: bytes, off: int, local: int, payload_len: int, usable: int
) -> bytes:
    """沿 overflow 页链把超出 local 部分拼回来。

    `seen` 防环（损坏库可能出现自指链）——这是原实现就有的保护，不是新加。
    """
    buf = bytearray(page[off : off + local])
    next_pg = int.from_bytes(page[off + local : off + local + 4], "big")
    remaining = payload_len - local
    seen: set[int] = set()
    while next_pg and remaining > 0 and next_pg not in seen:
        seen.add(next_pg)
        op_start = (next_pg - 1) * PAGE_SIZE
        op = data[op_start : op_start + PAGE_SIZE]
        chunk = op[4 : 4 + min(remaining, usable - 4)]
        buf.extend(chunk)
        remaining -= len(chunk)
        next_pg = int.from_bytes(op[:4], "big")
    return bytes(buf)


def _cell_payload(
    data: bytes, page: bytes, off: int, payload_len: int, usable: int, min_local: int
) -> bytes:
    """取一个 cell 的完整 payload（必要时沿 overflow 链拼）。"""
    max_local = usable - 35
    if payload_len <= max_local:
        return page[off : off + payload_len]
    local = min_local + ((payload_len - min_local) % (usable - 4))
    if local > max_local:
        local = min_local
    return _chain_overflow(data, page, off, local, payload_len, usable)


def _one_cell(
    data: bytes, page: bytes, cell_off: int, usable: int, min_local: int
) -> tuple[int, list[Any]] | None:
    """解析一个 cell；任何格式异常都返回 None（调用方跳过）。"""
    try:
        payload_len, off = read_varint(page, cell_off)
        rowid, off = read_varint(page, off)
        if payload_len <= 0 or payload_len > 10_000_000:
            return None
        payload = _cell_payload(data, page, off, payload_len, usable, min_local)
        return rowid, parse_record(payload)
    except (IndexError, struct.error):
        return None


def _cell_offsets(page: bytes, page_no: int) -> list[int]:
    """叶页的 cell 指针数组（已过滤掉越界指针）。"""
    hdr = 100 if page_no == 1 else 0
    ncells = int.from_bytes(page[hdr + 3 : hdr + 5], "big")
    ptr_start = hdr + 8
    floor = ptr_start + 2 * ncells
    offs = [
        int.from_bytes(page[ptr_start + 2 * i : ptr_start + 2 * i + 2], "big")
        for i in range(ncells)
    ]
    return [o for o in offs if _in_page(o, floor)]


def _in_page(cell_off: int, floor: int) -> bool:
    """cell 指针必须落在 [指针数组之后, 页尾) 内。"""
    return floor <= cell_off < PAGE_SIZE


def _leaf_cells(
    data: bytes, page_no: int, page: bytes, usable: int, min_local: int
) -> list[tuple[int, list[Any]]]:
    """一个表 btree 叶页内的全部 cell（越界指针跳过）。"""
    parsed = [_one_cell(data, page, off, usable, min_local) for off in _cell_offsets(page, page_no)]
    return [p for p in parsed if p is not None]


def extract_records(data: bytes) -> list[tuple[int, list[Any]]]:
    """扫描全部页，提取表 btree 叶页中的 (rowid, record values)。"""
    page_count, usable, min_local = _page_geometry(data)
    results: list[tuple[int, list[Any]]] = []
    for page_no in range(1, page_count + 1):
        start = (page_no - 1) * PAGE_SIZE
        page = data[start : start + PAGE_SIZE]
        hdr = 100 if page_no == 1 else 0
        if page[hdr] != 0x0D:  # 非表叶页（索引页/溢出页/freelist trunk 等）
            continue
        results.extend(_leaf_cells(data, page_no, page, usable, min_local))
    return results


def _task_text(values: list[Any]) -> str | None:
    """record 的第 2 列若是 str 就返回它，否则 None。"""
    if len(values) < 2 or not isinstance(values[1], str):
        return None
    text: str = values[1]
    return text


def _is_task_obj(obj: Any) -> bool:
    """顶层是 dict 且含 task_id 与 title 才算 task 数据。"""
    return isinstance(obj, dict) and "task_id" in obj and "title" in obj


def _task_obj(text: str) -> dict | None:
    """把 record 文本解析成 task dict；坏 JSON 或非 task 数据都返回 None。"""
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        return None
    return obj if _is_task_obj(obj) else None


def collect_tasks(data: bytes) -> dict[int, str]:
    """从页记录中提取并去重 task JSON，返回 task_id -> data json 文本。

    `malformed` 的计数口径与改造前一致：只看"第 2 列是 str 但解析失败或不是 task"，
    第 2 列不是 str 的 record 静默跳过、不计入。
    """
    tasks: dict[int, str] = {}
    malformed = 0
    for _rowid, values in extract_records(data):
        text = _task_text(values)
        if text is None:
            continue
        obj = _task_obj(text)
        if obj is not None:
            tasks[int(obj["task_id"])] = text
            continue
        malformed += 1
    if malformed:
        print(f"[提示] 跳过无法解析/非 task 数据的 record: {malformed} 条")
    return tasks


def write_back(tasks: dict[int, str]) -> None:
    """备份原库后把恢复的 task 数据写回 cache 表（expires_at 续期 30 天）。"""
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup = DB_PATH.parent / f"{DB_PATH.name}.corrupt_{ts}"
    shutil.copyfile(DB_PATH, backup)
    print(f"已备份原库: {backup}")

    now = datetime.now()
    expires = now + timedelta(days=30)
    conn = sqlite3.connect(DB_PATH)
    try:
        for task_id, text in tasks.items():
            conn.execute(
                "INSERT OR REPLACE INTO cache (task_id, data, created_at, expires_at) "
                "VALUES (?, ?, ?, ?)",
                (
                    task_id,
                    text,
                    now.strftime("%Y-%m-%d %H:%M:%S"),
                    expires.strftime("%Y-%m-%d %H:%M:%S"),
                ),
            )
        conn.commit()
        count = conn.execute("SELECT COUNT(*) FROM cache").fetchone()[0]
    finally:
        conn.close()
    print(f"写回完成: cache 表现有 {count} 条")


def main() -> None:
    """Entry point."""
    if not DB_PATH.exists():
        raise SystemExit(f"数据库不存在: {DB_PATH}")
    data = DB_PATH.read_bytes()
    print(f"文件大小: {len(data)} 字节（{len(data) // PAGE_SIZE} 页）")

    tasks = collect_tasks(data)
    print(f"恢复到 {len(tasks)} 条 task 数据")
    for task_id in sorted(tasks)[:5]:
        title = json.loads(tasks[task_id]).get("title", "")
        print(f"  样例 task_id={task_id}: {title[:60]}")
    if not tasks:
        raise SystemExit("未恢复到任何数据，中止")

    if "--write" in sys.argv:
        write_back(tasks)
    else:
        print("dry-run 模式，未写回。确认无误后追加 --write 执行写回。")


if __name__ == "__main__":
    main()
