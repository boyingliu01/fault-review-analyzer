"""复盘分析结果数据加载 - 从 output/ 读取分析结果、批次与批注（文件 I/O 半）。

数据来源:
- output/progress_*.json: 每起缺陷的分析结果
- output/all_analysis_*.json: 每次分析运行的批次汇总
- output/batches.json: 显式批次索引（可选）
- output/annotations.json: 批次批注（可选）

渲染侧（DataFrame 构建、明细页链接）已拆到 `src/ui/review_frames.py`（2026-12-17）；
本模块 re-export 那半的全部公开名字，既有导入不变。`_OUT_DIR` 留在这里——
13 处测试用 `monkeypatch.setattr("src.ui.review_data._OUT_DIR", ...)` 指向临时目录。
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from src.ui.review_frames import (
    build_cluster_scatter_data,
    build_detail_df,
    build_detail_url,
    build_improvement_summary_df,
    build_summary_df,
    build_violation_df,
    get_detail_by_urid,
    primary_cause,
)

#: 本模块的公共面：5 个文件读写（本模块定义）+ 8 个渲染侧（re-export 自 review_frames）。
__all__ = [
    "add_annotation",
    "build_cluster_scatter_data",
    "build_detail_df",
    "build_detail_url",
    "build_improvement_summary_df",
    "build_summary_df",
    "build_violation_df",
    "get_detail_by_urid",
    "load_annotations",
    "load_batches",
    "load_review_records",
    "primary_cause",
    "save_batches",
]

_OUT_DIR = Path(__file__).parent.parent.parent / "output"

# 未归档批次名称
_UNFILED_BATCH_NAME = "⚠️ 未归档"


def load_review_records() -> dict[int, dict[str, Any]]:
    """加载所有复盘分析结果（progress_*.json）。"""
    recs: dict[int, dict[str, Any]] = {}
    for fp in _OUT_DIR.glob("progress_*.json"):
        try:
            with fp.open(encoding="utf-8") as fh:
                rec = json.load(fh)
            if rec.get("urId"):
                recs[rec["urId"]] = rec
        except Exception:
            continue
    return recs


# ---------------------------------------------------------------------------
# 批次加载与推断
# ---------------------------------------------------------------------------
#: 时间戳正则：all_analysis_YYYYMMDD_HHMMSS.json
_TIMESTAMP_PATTERN = re.compile(r"(\d{8})_(\d{6})")


def _is_pending_rebuild(rec: dict[str, Any]) -> bool:
    """该单是否是"结论域复审撤销、待重建"状态。"""
    return (rec.get("conclusion_review") or {}).get("conclusion_status") == "pending_rebuild"


def _keep_in_batch(rec: dict[str, Any]) -> bool:
    """该单是否计入批次：有 urId、无 error，且（有根因 或 待重建）。

    待重建的空结论单必须保留 —— 结论域复审不该因为"没根因"就把单丢掉。
    """
    if not rec.get("urId") or rec.get("error"):
        return False
    return bool(rec.get("root_causes")) or _is_pending_rebuild(rec)


def _parse_created_at(stem: str) -> tuple[str, str]:
    """从文件名推断 `(created_at, batch_id 后缀)`；无时间戳时给空串 + 原 stem。

    ⚠️ 两件事**独立判定**，不要合并：
    - `batch_id` 后缀只看"正则是否匹配"（匹配就用 `YYYYMMDD-HHMMSS`，哪怕它是
      非法时间，如 `20261332_250000`）；
    - `created_at` 还要求能被 `strptime` 解析。
    旧实现就是这个行为，合并会让非法时间戳文件的 batch_id 从
    `batch-20261332-250000` 变成 `batch-all_analysis_...`。
    """
    matched = _TIMESTAMP_PATTERN.search(stem)
    if not matched:
        return "", stem
    date_part, time_part = matched.group(1), matched.group(2)
    suffix = f"{date_part}-{time_part}"
    try:
        created_at = datetime.strptime(f"{date_part} {time_part}", "%Y%m%d %H%M%S").strftime(
            "%Y-%m-%d %H:%M:%S"
        )
    except ValueError:
        return "", suffix
    return created_at, suffix


def _load_analysis_file(fp: Path) -> dict[str, Any] | None:
    """读一个 all_analysis_*.json；坏文件返回 None（跳过，不中断整批）。

    ⚠️ 只有 `json.load` 被 try 包住 —— 与原实现一致。若文件合法但顶层不是 dict
    （比如 `[1,2]`），`json.load` 成功返回 list，随后 `data.get(...)` 会抛
    AttributeError。这看着"不稳健"，但**它是既有行为**：本批次只做等价重构，
    顺手加 `isinstance(data, dict)` 会让这条路径从"抛异常"变成"静默跳过"，
    属于行为变更，不该由重构提交承担（要做应当独立修复并补测试）。
    """
    try:
        with fp.open(encoding="utf-8") as fh:
            data: dict[str, Any] = json.load(fh)
    except Exception:
        return None
    return data


def _batch_entry(fp: Path, data: dict[str, Any]) -> dict[str, Any] | None:
    """单文件 → 批次条目；没有任何合格单时返回 None（该文件不进批次列表）。"""
    urids = [r.get("urId") for r in data.get("results", []) if _keep_in_batch(r)]
    if not urids:
        return None
    created_at, suffix = _parse_created_at(fp.stem)
    name = f"分析批次 {created_at}" if created_at else fp.stem
    return {
        "batch_id": f"batch-{suffix}",
        "name": name,
        "created_at": created_at,
        "source": fp.name,
        "urids": urids,
        "count": len(urids),
    }


def _read_all_analysis_batches() -> list[dict[str, Any]]:
    """从 all_analysis_*.json 文件名时间戳推断批次。"""
    batches: list[dict[str, Any]] = []
    for fp in sorted(_OUT_DIR.glob("all_analysis_*.json")):
        data = _load_analysis_file(fp)
        if data is None:
            continue
        entry = _batch_entry(fp, data)
        if entry is not None:
            batches.append(entry)
    return batches


def _infer_unfiled_batch(known_urids: set[int]) -> list[dict[str, Any]]:
    """孤儿 progress（不在任何已知批次中）归入未归档批次。"""
    all_urids = set(load_review_records().keys())
    orphan = sorted(all_urids - known_urids)
    if not orphan:
        return []
    return [
        {
            "batch_id": "batch-unfiled",
            "name": _UNFILED_BATCH_NAME,
            "created_at": "",
            "source": "progress_*.json（未归档）",
            "urids": orphan,
            "count": len(orphan),
        }
    ]


def _load_explicit_batches() -> list[dict[str, Any]]:
    """读 batches.json 里的显式批次；文件不存在或损坏都返回 `[]`（回退推断）。"""
    batches: list[dict[str, Any]] = _read_json_key(_OUT_DIR / "batches.json", "batches") or []
    return batches


def _merge_unfiled_batches(batches: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把孤儿 progress 归入"未归档"批次（无孤儿时原样返回）。"""
    known_urids = {u for b in batches for u in b.get("urids", [])}
    return batches + _infer_unfiled_batch(known_urids)


def load_batches() -> list[dict[str, Any]]:
    """加载批次列表（优先级：batches.json > all_analysis 推断 > 孤儿归并）。

    返回按 created_at 排序的批次列表。
    """
    batches = _load_explicit_batches() or _read_all_analysis_batches()
    batches = _merge_unfiled_batches(batches)
    # 排序：有 created_at 的按时间升序，无时间戳的排最后
    batches.sort(key=lambda b: b.get("created_at") or "9999")
    return batches


def save_batches(batches: list[dict[str, Any]]) -> None:
    """原子写批次索引（tmp + replace），按 batch_id 去重。"""
    _OUT_DIR.mkdir(parents=True, exist_ok=True)
    # 按 batch_id 去重（保留最后一次）
    dedup: dict[str, dict[str, Any]] = {}
    for b in batches:
        dedup[b["batch_id"]] = b
    payload = {"batches": list(dedup.values())}
    tmp_file = _OUT_DIR / "batches.json.tmp"
    tmp_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_file.replace(_OUT_DIR / "batches.json")


# ---------------------------------------------------------------------------
# 批次批注
# ---------------------------------------------------------------------------
def _read_json_key(path: Path, key: str) -> Any:
    """读 JSON 文件里的某个键；文件不存在、损坏、或形状不是 dict 都返回 None。

    ⚠️ `except Exception` 是刻意的：这些是**用户可编辑的数据文件**
    （batches.json / annotations.json），手工改坏、半截写入、编码错误都可能出现，
    任何一个都不该让整个看板崩掉 —— 一律按"没有这份数据"处理。
    """
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return payload.get(key)
    except Exception:
        return None


def load_annotations() -> dict[str, list[dict[str, Any]]]:
    """加载批次批注，过滤掉不存在的 batch_id。"""
    annotations = _read_json_key(_OUT_DIR / "annotations.json", "annotations") or {}
    # 过滤掉不存在的 batch_id
    valid_ids = {b["batch_id"] for b in load_batches()}
    return {bid: anns for bid, anns in annotations.items() if bid in valid_ids}


def add_annotation(batch_id: str, text: str) -> None:
    """给指定批次添加一条批注。"""
    _OUT_DIR.mkdir(parents=True, exist_ok=True)
    annotations_file = _OUT_DIR / "annotations.json"
    if annotations_file.exists():
        try:
            data = json.loads(annotations_file.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    else:
        data = {}
    annotations = data.setdefault("annotations", {})
    anns = annotations.setdefault(batch_id, [])
    anns.append(
        {
            "id": f"a{int(datetime.now().timestamp() * 1000)}",
            "text": text,
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
    )
    tmp_file = _OUT_DIR / "annotations.json.tmp"
    tmp_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_file.replace(annotations_file)
