#!/usr/bin/env python3
"""从内部平台文档中心 API 批量拉取「公司在线规范库」(bookId=299) 全量正式文档 markdown。

## 用途

在线规范库每月迭代修订。要刷新本地参照物，跑一遍本脚本（只拉**新增/缺失**文档，已存在的跳过），
再跑 `scripts/parse_online_standards.py` 重新解析出 `*_standards.json`，
最后 `python scripts/gen_standards_provenance.py --write` 更新出处清单。

## 输入 / 输出

- 输入：`data/standards/online-source/directory.json`（内部平台文档中心目录树，bookId=299）。
  缺失时本脚本会先调 `GET /directory/{bookId}` 拉一份。
- 输出：`data/standards/online-source/docs/{docId}.md` + `docs/{docId}.meta.json` + `docs_index.json`。
  输出目录与解析器 `scripts/parse_online_standards.py` 的输入目录保持一致。

## 依赖

- 凭据：环境变量 `DEVCLOUD_ACCESS_TOKEN`（= `Bearer ...`，内部平台开放平台令牌；
  旧名 `DEVCLOUD_TOKEN` 仍兼容）。脚本优先读环境变量，读不到才回落读仓库根
  `.env` 的令牌行。
- 网络：需要能访问内部平台文档中心 API（内网）。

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
API = "https://platform.example.com/portal/ai-gateway/doc/rpc/v3"
BOOK_ID = 299
SRC_DIR = ROOT / "data" / "standards" / "online-source"
DOCS_DIR = SRC_DIR / "docs"
DIRECTORY_FILE = SRC_DIR / "directory.json"


#: 平台名优先；历史名保留兼容（与 ConfigManager._apply_env_overrides 同口径）。
_TOKEN_KEYS = ("DEVCLOUD_ACCESS_TOKEN=", "DEVCLOUD_TOKEN=")


def _token_from_env() -> str | None:
    """环境变量里的令牌（新名优先，空白视为没有）。"""
    for key in ("DEVCLOUD_ACCESS_TOKEN", "DEVCLOUD_TOKEN"):
        env = os.environ.get(key)
        if env and env.strip():
            return env.strip()
    return None


def _token_from_file(env_file: Path) -> str | None:
    """.env 里令牌行的值（新名优先；取第一个值为真的）。"""
    lines = env_file.read_text(encoding="utf-8").splitlines()
    for token_key in _TOKEN_KEYS:
        for line in lines:
            if not line.startswith(token_key):
                continue
            val = line.split("=", 1)[1].strip()
            if val:
                return val
    return None


def _load_token() -> str:
    """凭据解析：环境变量优先，.env 兜底（`.env` 不存在时直接判缺）。"""
    token = _token_from_env()
    if token:
        return token
    env_file = ROOT / ".env"
    token = _token_from_file(env_file) if env_file.is_file() else None
    if token:
        return token
    raise RuntimeError(
        "缺少 DEVCLOUD_ACCESS_TOKEN（环境变量或仓库根 .env；旧名 DEVCLOUD_TOKEN 仍兼容）。"
        "内部平台文档中心 API 用 Bearer 令牌鉴权，见 docs/内部平台API/。"
    )


def http_get(url: str, hdr: dict[str, str]) -> dict[str, Any]:
    req = urllib.request.Request(url, headers=hdr)
    with urllib.request.urlopen(req, timeout=60) as r:
        data: dict[str, Any] = json.loads(r.read().decode("utf-8"))
        return data


_SKIP_TYPES = ("DRAFT", "COVER_PAGE", "README")


def _walk_title(n: dict, trail: list[str], acc: list[dict]) -> None:
    """TITLE：别名节点，递归 children（`or []`：空/None 都变成空列表）。"""
    walk(n.get("children") or [], trail + [n.get("name") or ""], acc)


def _walk_doc(n: dict, trail: list[str], acc: list[dict]) -> None:
    """DOC：正式文档，收款后不再下探。"""
    nm = n.get("name") or ""
    acc.append({"docId": n.get("docId"), "name": nm, "path": trail + [nm]})


def _walk_other(n: dict, trail: list[str], acc: list[dict]) -> None:
    """其它类型：仅当 children 为真值（非空列表）时才递归。"""
    children = n.get("children")
    if children:
        walk(children, trail + [n.get("name") or ""], acc)


def walk(nodes: list[dict], trail: list[str], acc: list[dict]) -> None:
    """深度优先遍历目录树，按类型分发（TITLE / DOC / 跳过 / 其它）。"""
    for n in nodes:
        t = n.get("type")
        if t == "TITLE":
            _walk_title(n, trail, acc)
        elif t == "DOC":
            _walk_doc(n, trail, acc)
        elif t in _SKIP_TYPES:
            continue
        else:
            _walk_other(n, trail, acc)


def _load_tree(hdr: dict[str, str]) -> Any:
    """目录树：本地已有就用，没有就拉一份存下来。"""
    if DIRECTORY_FILE.is_file():
        tree: Any = json.loads(DIRECTORY_FILE.read_text(encoding="utf-8"))
        print(f"用本地目录树 {DIRECTORY_FILE}", flush=True)
        return tree
    print(f"拉取目录树 GET /directory/{BOOK_ID} ...", flush=True)
    tree = http_get(f"{API}/directory/{BOOK_ID}", hdr).get("data") or {}
    DIRECTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    DIRECTORY_FILE.write_text(json.dumps(tree, ensure_ascii=False, indent=1), encoding="utf-8")
    return tree


def _write_meta(did: Any, data: dict, doc: dict) -> None:
    """写单篇文档的 meta.json。"""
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


def _pull_doc(did: Any, doc: dict, hdr: dict[str, str], fp: Path) -> int:
    """拉一篇并落盘（正文 + meta），返回正文字符数。异常直接抛给调用方。"""
    data = http_get(f"{API}/document/{BOOK_ID}/{did}", hdr).get("data") or {}
    content = data.get("content") or ""
    fp.write_text(content, encoding="utf-8")
    _write_meta(did, data, doc)
    return len(content)


def _fetch_one(i: int, total: int, doc: dict, hdr: dict[str, str], force: bool) -> None:
    """拉一篇文档；已存在且非 --force 时跳过。单篇失败只打日志、不中断整批。"""
    did = doc["docId"]
    fp = DOCS_DIR / f"{did}.md"
    if fp.exists() and not force:
        print(f"[{i}/{total}] skip {did} {doc['name']}", flush=True)
        return
    try:
        size = _pull_doc(did, doc, hdr, fp)
        print(f"[{i}/{total}] ok {did} len={size} {doc['name']}", flush=True)
    except Exception as e:  # noqa: BLE001 - 单篇失败不中断整批
        print(f"[{i}/{total}] ERR {did} {doc['name']}: {e}", flush=True)
    time.sleep(0.4)


def _write_index(index: list[dict]) -> None:
    """写 docs_index.json。"""
    (SRC_DIR / "docs_index.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="拉取公司在线规范库全量正式文档 markdown")
    parser.add_argument("--force", action="store_true", help="强制重拉已存在的文档（默认只补缺失）")
    args = parser.parse_args(argv)

    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    hdr = {"Authorization": _load_token(), "Accept": "application/json"}
    tree = _load_tree(hdr)

    docs: list[dict] = []
    walk(tree, [], docs)
    print(f"DOC 总数: {len(docs)}", flush=True)

    index: list[dict] = []
    total = len(docs)
    for i, doc in enumerate(docs, 1):
        _fetch_one(i, total, doc, hdr, args.force)
        index.append(doc | {"file": f"{doc['docId']}.md"})

    _write_index(index)
    print("DONE", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
