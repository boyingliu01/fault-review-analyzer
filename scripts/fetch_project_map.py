#!/usr/bin/env python
"""从内部研发平台 detail API 补齐每个故障单的项目归属信息。

由于 TaskInfo 模型未保留 projectId 等字段，本脚本对全部 progress 单子
逐个调用 detail 接口，提取 (urId, taskId, projectId, zmpProjectId,
productModuleId, productVersionId) 并写入 output/urid_project_map.json，
供产品线维度统计使用（一次抓取，长期复用；--force 强制重抓）。
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent.parent))

from dotenv import load_dotenv

from src.utils import atomic_write_json  # noqa: E402

OUT_DIR = Path(__file__).parent.parent / "output"
MAP_FILE = OUT_DIR / "urid_project_map.json"

BASE_URL = ""  # 经 API_BASE_URL 注入（main() 中 load_dotenv 后读取）
DETAIL_API = "/portal/ai-gateway/devspace/rpc/v3/work-item/{tid}/detail"
FIELDS = ["projectId", "zmpProjectId", "productModuleId", "productVersionId"]


def _entry_of(task: dict[str, Any]) -> dict[str, Any]:
    """从 apiTask 抽出 taskId 与四个项目字段。"""
    entry: dict[str, Any] = {"taskId": task.get("taskNo") or task.get("taskId")}
    for f in FIELDS:
        entry[f] = task.get(f)
    return entry


def _api_task(body: dict[str, Any]) -> dict[str, Any]:
    """从响应体取 apiTask；业务码非法或 data 为空时返回空 dict（视为不可用）。"""
    if body.get("code") not in (None, "9999") and not body.get("data"):
        return {}
    task: dict[str, Any] = (body.get("data") or {}).get("apiTask") or {}
    return task


async def _post_detail(client: Any, headers: dict[str, str], urid: int) -> dict[str, Any] | None:
    """单次请求 detail 接口并解析成 entry。

    **三种结果要分清**（这是原实现的语义，不能合并）：
      - 拿到可用 task → 返回 entry；
      - 拿到响应但 task 为空/业务码非法 → 返回 `{}`（外层**不再重试**，直接放弃）；
      - 请求抛异常 → 返回 None（外层 sleep 后重试）。
    """
    try:
        r = await client.post(
            f"{BASE_URL}{DETAIL_API.format(tid=urid)}",
            json={},
            headers=headers,
            timeout=60,
        )
        task = _api_task(r.json())
    except Exception:
        return None
    return _entry_of(task) if task else {}


async def fetch_one(
    client: Any, headers: dict[str, str], urid: int, sem: asyncio.Semaphore
) -> dict[str, Any] | None:
    """带并发闸门与 3 次重试地抓一个 urId 的项目归属。

    只有**请求异常**才重试（每次 sleep 1.5s）；响应可用但无 apiTask 时立即放弃。
    """
    async with sem:
        for _ in range(3):
            entry = await _post_detail(client, headers, urid)
            if entry is not None:
                return entry or None
            await asyncio.sleep(1.5)
        return None


def _init_base_url() -> None:
    """load_dotenv 后把 API_BASE_URL 注入模块常量；未配置直接退出。"""
    load_dotenv(dotenv_path=".env", override=True)
    global BASE_URL  # 模块常量在 load_dotenv 后经环境变量注入
    BASE_URL = os.getenv("API_BASE_URL", "")
    if not BASE_URL:
        print("错误: 未配置 API_BASE_URL 环境变量（参考 .env.example），退出。")
        sys.exit(1)


def _auth_headers() -> dict[str, str]:
    """鉴权头；token 已带 `Bearer ` 前缀就原样用，否则补上。"""
    token = os.getenv("DEVCLOUD_ACCESS_TOKEN") or os.getenv("DEVCLOUD_TOKEN") or ""
    return {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Authorization": token if token.startswith("Bearer ") else f"Bearer {token}",
    }


def _urid_of(fp: Path) -> int | None:
    """从一份 progress JSON 取 urId；坏 JSON 或没有 urId 返回 None。"""
    try:
        rec = json.loads(fp.read_text(encoding="utf-8"))
    except Exception:
        return None
    return int(rec["urId"]) if rec.get("urId") else None


def _collect_urids() -> list[int]:
    """扫描 output/progress_*.json 收集全部 urId（保持文件名排序）。"""
    urids: list[int] = []
    for fp in sorted(OUT_DIR.glob("progress_*.json")):
        u = _urid_of(fp)
        if u is not None:
            urids.append(u)
    return urids


def _load_existing(force: bool) -> dict[str, dict]:
    """读既有 map；--force 或文件不存在时给空 dict。"""
    if force or not MAP_FILE.exists():
        return {}
    data: dict[str, dict] = json.loads(MAP_FILE.read_text(encoding="utf-8"))
    return data


async def _fetch_all(todo: list[int], headers: dict[str, str], existing: dict[str, dict]) -> None:
    """按 40 个一批并发抓取，边抓边并进 existing。"""
    import httpx

    sem = asyncio.Semaphore(5)
    got = 0
    batch_size = 40
    async with httpx.AsyncClient() as client:
        for i in range(0, len(todo), batch_size):
            chunk = todo[i : i + batch_size]
            results = await asyncio.gather(*[fetch_one(client, headers, u, sem) for u in chunk])
            for u, entry in zip(chunk, results, strict=True):
                if entry:
                    existing[str(u)] = entry
                    got += 1
            print(f"进度 {min(i + batch_size, len(todo))}/{len(todo)}（成功累计 {got}）")


def _pending(urids: list[int], existing: dict[str, dict]) -> list[int]:
    """还没抓过的 urId。"""
    return [u for u in urids if str(u) not in existing]


def _nonempty_count(existing: dict[str, dict]) -> int:
    """map 里真正带数据的条数。"""
    return sum(1 for v in existing.values() if v)


async def main(force: bool) -> None:
    from src.api.client import APIClient  # noqa: F401  复用既有鉴权配置读取

    _init_base_url()
    headers = _auth_headers()
    urids = _collect_urids()
    existing = _load_existing(force)

    todo = _pending(urids, existing)
    print(f"总数 {len(urids)}，已缓存 {len(urids) - len(todo)}，待抓取 {len(todo)}")
    if todo:
        await _fetch_all(todo, headers, existing)
        atomic_write_json(MAP_FILE, existing)

    ok = _nonempty_count(existing)
    print(f"完成: map 共 {len(existing)} 条（含数据 {ok} 条），输出 {MAP_FILE}")


def main_entry() -> None:
    force = "--force" in sys.argv
    asyncio.run(main(force))


if __name__ == "__main__":
    main_entry()
