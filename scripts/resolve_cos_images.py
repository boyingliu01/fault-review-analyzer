#!/usr/bin/env python
"""解析故障单描述中的 ${tenantCosEndpoint} 占位符图片 URL 并下载。

背景:
    内部平台任务单 API 返回的 comments(描述) 中，图片 URL 是前端占位符形式:
        ${tenantCosEndpoint}/cos-devspace/task/default_add/<uuid>/<file>
    之前因占位符无法解析，导致图片读取不到、无法做详细复盘。

关键发现:
    ${tenantCosEndpoint} 的真实值 = https://platform.example.com
    (依据: progress_900001.json 中发现的已解析 URL)

    图片公开可访问，无需 token。

用法:
    python scripts/resolve_cos_images.py [--urid 900002 900001 ...] [--out-dir output/cos_images]
        --urid     可选，指定要处理的单子 urId；缺省处理所有含占位符图片的单子
        --out-dir  图片下载目录 (默认 output/cos_images)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from functools import partial
from pathlib import Path
from typing import Any

import httpx

# Windows 中文环境的默认 stdio 编码是 cp936；本脚本会打印 ✅/❌/emoji，
# 不切 UTF-8 会在打印处 UnicodeEncodeError（与用哪个 shell 无关）。
for _std_stream in (sys.stdout, sys.stderr):
    _reconfigure = getattr(_std_stream, "reconfigure", None)
    if _reconfigure is not None:
        _reconfigure(encoding="utf-8", errors="replace")

COS_ENDPOINT = "https://platform.example.com"
_PLACEHOLDER_RE = re.compile(
    r"(?:\$\{tenantCosEndpoint\}|https://dev\.example_platform\.com)"
    r"/cos-devspace/task/([^/\s]+)/([^/\s]+)/([^)\s]+)"
)
_OUT_DIR = Path(__file__).parent.parent / "output"


def extract_image_refs(description: str) -> list[tuple[str, str, str]]:
    """从描述中提取 (taskpath, uuid, filename) 图片引用列表。"""
    return [(tp, uuid, fname) for tp, uuid, fname in _PLACEHOLDER_RE.findall(description)]


def resolve_url(taskpath: str, uuid: str, filename: str) -> str:
    """把图片引用解析为真实可访问 URL。"""
    return f"{COS_ENDPOINT}/cos-devspace/task/{taskpath}/{uuid}/{filename}"


def _load_progress(urid: int) -> dict[str, Any] | None:
    """读单子的 progress；缺失或损坏都打日志并返回 None。"""
    fp = _OUT_DIR / f"progress_{urid}.json"
    if not fp.exists():
        print(f"[{urid}] progress 文件不存在，跳过")
        return None
    try:
        rec: dict[str, Any] = json.loads(fp.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001 损坏文件按单跳过
        print(f"[{urid}] 读取失败: {e}")
        return None
    return rec


def _cached_entry(url: str, dest: Path) -> dict[str, Any]:
    """断点续传命中时的清单条目（status 固定 200，不带 content_type）。"""
    return {
        "url": url,
        "path": str(dest),
        "status": 200,
        "size": dest.stat().st_size,
        "cached": True,
    }


def _collect_refs(
    urid: int,
    refs: list[tuple[str, str, str]],
    urid_dir: Path,
    results: dict[int, list[dict]],
    tasks: list[tuple[int, str, str, Path]],
) -> None:
    """把单子的图片引用分成"已缓存"与"待下载"两拨。"""
    urid_dir.mkdir(parents=True, exist_ok=True)
    results[urid] = []
    for i, (taskpath, uuid, fname) in enumerate(refs, 1):
        url = resolve_url(taskpath, uuid, fname)
        ext = Path(fname).suffix or ".img"
        dest = urid_dir / f"image_{i}{ext}"
        # 断点续传：已存在且非空则跳过
        if dest.exists() and dest.stat().st_size > 0:
            print(f"[{urid}] = 已存在 {dest.name}，跳过")
            results[urid].append(_cached_entry(url, dest))
            continue
        tasks.append((urid, url, dest.name, dest))


def _collect_tasks(
    urids: list[int], out_dir: Path
) -> tuple[dict[int, list[dict]], list[tuple[int, str, str, Path]]]:
    """扫一遍所有单子，返回 (结果表, 待下载任务列表)。"""
    results: dict[int, list[dict]] = {}
    tasks: list[tuple[int, str, str, Path]] = []  # (urid, url, dest_name, dest)
    for urid in urids:
        rec = _load_progress(urid)
        if rec is None:
            continue
        refs = extract_image_refs(rec.get("description", ""))
        if not refs:
            print(f"[{urid}] 无占位符图片")
            continue
        _collect_refs(urid, refs, out_dir / str(urid), results, tasks)
    return results, tasks


def _download_one(task: tuple[int, str, str, Path], timeout: int) -> tuple[int, dict]:
    """下载一张图片，返回 (urid, 清单条目)。失败也返回条目、不抛异常。"""
    urid, url, name, dest = task
    entry: dict[str, Any] = {"url": url, "path": str(dest)}
    try:
        # follow_redirects 显式写出：requests 默认跟随跳转，httpx 各版本默认值
        # 曾变过（0.28 起为 True），此处依赖的是"跟随后拿最终 200"的语义
        r = httpx.get(url, timeout=timeout, follow_redirects=True)
        entry["status"] = r.status_code
        entry["content_type"] = r.headers.get("Content-Type", "")
        if r.status_code == 200:
            dest.write_bytes(r.content)
            entry["size"] = len(r.content)
            print(f"[{urid}] ✓ {name} ({len(r.content)}B)")
        else:
            entry["size"] = 0
            print(f"[{urid}] ✗ HTTP {r.status_code} {url[:90]}")
    except Exception as e:  # noqa: BLE001 单张失败不中断整批
        entry["status"] = "error"
        entry["size"] = 0
        print(f"[{urid}] ✗ 错误 {str(e)[:60]} {url[:90]}")
    return urid, entry


def _write_manifests(results: dict[int, list[dict]], out_dir: Path) -> None:
    """每单写一份 manifest.json。"""
    for urid, entries in results.items():
        (out_dir / str(urid) / "manifest.json").write_text(
            json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8"
        )


def download_images(
    urids: list[int], out_dir: Path, timeout: int = 30, workers: int = 8
) -> dict[int, list[dict]]:
    """批量下载指定单子的占位符图片（并发 + 断点续传）。

    返回: {urId: [{"url", "path", "status", "content_type", "size"}]}
    """
    from concurrent.futures import ThreadPoolExecutor

    out_dir.mkdir(parents=True, exist_ok=True)
    results, tasks = _collect_tasks(urids, out_dir)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for urid, entry in pool.map(partial(_download_one, timeout=timeout), tasks):
            results.setdefault(urid, []).append(entry)

    _write_manifests(results, out_dir)
    return results


def _urids_with_refs() -> list[int]:
    """扫全部 progress，挑出"有 urId 且描述里含占位符图片"的单子。"""
    urids: list[int] = []
    for fp in sorted(_OUT_DIR.glob("progress_*.json")):
        try:
            rec = json.loads(fp.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 损坏文件跳过
            continue
        if rec.get("urId") and extract_image_refs(rec.get("description", "")):
            urids.append(rec["urId"])
    return urids


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="解析并下载 ${tenantCosEndpoint} 占位符图片")
    parser.add_argument(
        "--urid", nargs="*", type=int, help="指定 urId；缺省处理所有含占位符图片的单子"
    )
    parser.add_argument("--out-dir", default=str(_OUT_DIR / "cos_images"), help="图片下载目录")
    return parser.parse_args()


def _count_ok(results: dict[int, list[dict]]) -> tuple[int, int]:
    """返回 (成功的图片数, 总图片数)。"""
    total = sum(len(v) for v in results.values())
    ok = sum(1 for v in results.values() for e in v if e.get("status") == 200)
    return ok, total


def main() -> None:
    args = _parse_args()
    out_dir = Path(args.out_dir)

    urids = args.urid if args.urid else _urids_with_refs()

    print(f"处理 {len(urids)} 个含占位符图片的单子，输出目录: {out_dir}")
    results = download_images(urids, out_dir)

    ok, total = _count_ok(results)
    print(f"\n完成: 下载 {ok}/{total} 张图片")


if __name__ == "__main__":
    main()
