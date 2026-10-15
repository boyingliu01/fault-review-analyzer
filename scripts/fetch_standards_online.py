#!/usr/bin/env python3
"""从研发云文档中心 API 批量拉取「浩鲸在线规范库」(bookId=299) 全量正式文档 markdown。

## 用途

在线规范库每月迭代修订。要刷新本地参照物，跑一遍本脚本（只拉**新增/缺失**文档，已存在的跳过），
再跑 `scripts/parse_online_standards.py` 重新解析出 `*_standards.json`，
最后 `python scripts/gen_standards_provenance.py --write` 更新出处清单。

## 输入 / 输出

- 输入：`data/standards/online-source/directory.json`（研发云文档中心目录树，bookId=299）。
  缺失时本脚本会先调 `GET /directory/{bookId}` 拉一份。
- 输出：`data/standards/online-source/docs/{docId}.md` + `docs/{docId}.meta.json` + `docs_index.json`。
  输出目录与解析器 `scripts/parse_online_standards.py` 的输入目录保持一致。

## 依赖

- 凭据：环境变量 `DEVCLOUD_TOKEN`（= `Bearer ...`，研发云开放平台令牌）。
  脚本优先读环境变量，读不到才回落读仓库根 `.env` 的 `DEVCLOUD_TOKEN=` 行。
- 网络：需要能访问研发云文档中心 API（内网）。

## 用法

    python scripts/fetch_standards_online.py          # 拉取/补齐 docs/，重建 docs_index.json
    python scripts/fetch_standards_online.py --force  # 强制重拉已存在的文档（覆盖）
"""

from __future__ import annotations

import argparse
import json
import os
import time
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
API = "https://dev.iwhalecloud.com/portal/ai-gateway/doc/rpc/v3"
BOOK_ID = 299
SRC_DIR = ROOT / "data" / "standards" / "online-source"
DOCS_DIR = SRC_DIR / "docs"
DIRECTORY_FILE = SRC_DIR / "directory.json"


def _load_token() -> str:
    """凭据解析：环境变量优先，.env 兜底。"""
    env = os.environ.get("DEVCLOUD_TOKEN")
    if env and env.strip():
        return env.strip()
    env_file = ROOT / ".env"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if line.startswith("DEVCLOUD_TOKEN="):
                val = line.split("=", 1)[1].strip()
                if val:
                    return val
    raise RuntimeError(
        "缺少 DEVCLOUD_TOKEN（环境变量或仓库根 .env）。"
        "研发云文档中心 API 用 Bearer 令牌鉴权，见 docs/研发云API/。"
    )


def http_get(url: str, hdr: dict[str, str]) -> dict[str, Any]:
    req = urllib.request.Request(url, headers=hdr)
    with urllib.request.urlopen(req, timeout=60) as r:
        data: dict[str, Any] = json.loads(r.read().decode("utf-8"))
        return data


def walk(nodes: list[dict], trail: list[str], acc: list[dict]) -> None:
    for n in nodes:
        t = n.get("type")
        nm = n.get("name") or ""
        if t == "TITLE":
            walk(n.get("children") or [], trail + [nm], acc)
        elif t == "DOC":
            acc.append({"docId": n.get("docId"), "name": nm, "path": trail + [nm]})
        elif t in ("DRAFT", "COVER_PAGE", "README"):
            continue
        else:
            if n.get("children"):
                walk(n["children"], trail + [nm], acc)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="拉取浩鲸在线规范库全量正式文档 markdown")
    parser.add_argument("--force", action="store_true", help="强制重拉已存在的文档（默认只补缺失）")
    args = parser.parse_args(argv)

    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    hdr = {"Authorization": _load_token(), "Accept": "application/json"}

    # 目录树：本地已有就用，没有就拉一份存下来
    if DIRECTORY_FILE.is_file():
        tree = json.loads(DIRECTORY_FILE.read_text(encoding="utf-8"))
        print(f"用本地目录树 {DIRECTORY_FILE}", flush=True)
    else:
        print(f"拉取目录树 GET /directory/{BOOK_ID} ...", flush=True)
        tree = http_get(f"{API}/directory/{BOOK_ID}", hdr).get("data") or {}
        DIRECTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
        DIRECTORY_FILE.write_text(json.dumps(tree, ensure_ascii=False, indent=1), encoding="utf-8")

    docs: list[dict] = []
    walk(tree, [], docs)
    print(f"DOC 总数: {len(docs)}", flush=True)

    index: list[dict] = []
    total = len(docs)
    for i, doc in enumerate(docs, 1):
        did = doc["docId"]
        fp = DOCS_DIR / f"{did}.md"
        if fp.exists() and not args.force:
            print(f"[{i}/{total}] skip {did} {doc['name']}", flush=True)
        else:
            try:
                res = http_get(f"{API}/document/{BOOK_ID}/{did}", hdr)
                data = res.get("data") or {}
                content = data.get("content") or ""
                fp.write_text(content, encoding="utf-8")
                (DOCS_DIR / f"{did}.meta.json").write_text(
                    json.dumps(
                        {
                            "docId": did,
                            "title": data.get("title"),
                            "path": doc["path"],
                            "bookId": BOOK_ID,
                        },
                        ensure_ascii=False,
                        indent=1,
                    ),
                    encoding="utf-8",
                )
                print(f"[{i}/{total}] ok {did} len={len(content)} {doc['name']}", flush=True)
            except Exception as e:  # noqa: BLE001 - 单篇失败不中断整批
                print(f"[{i}/{total}] ERR {did} {doc['name']}: {e}", flush=True)
            time.sleep(0.4)
        index.append(doc | {"file": f"{did}.md"})

    (SRC_DIR / "docs_index.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print("DONE", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
