#!/usr/bin/env python3
"""从「浩鲸在线规范库」公开渲染层批量拉取全量规范 markdown（免令牌渠道）。

## 为什么有这一份

`scripts/fetch_standards_online.py` 走研发云文档中心 API（bookId=299），需要
`DEVCLOUD_ACCESS_TOKEN`。当本机没有可用令牌时，那条路整条不可用，在线规范库就
无法刷新——而规范库**每月都在按故障复盘结果修订**，拿旧快照做召回判断等于用过期
判据。本脚本提供一条**不依赖令牌**的并列渠道：

- 站点是 Docsify：正文是**独立的 markdown 文件**，不是 JS 渲染出来的字符串。
  因此 `GET /{bookId}/{docId}.md` 直接返回原文，无需浏览器、无需登录。
- 目录来自同站的 `_sidebar.md`（Docsify 的侧边栏源文件），层级即分类。

两条渠道**同源同内容**（实测：同一篇文档的图片路径等正文完全一致），只是标识不同
——API 用数字 `docId`，渲染层用字符串 `id`（形如 `didc7db6m`）。

## 与 API 渠道的关系

**并列，不替代**。本脚本产出的文件沿用既有数字 `docId` 命名（通过名称映射回
`docs_index.json` 的既有条目），因此 `scripts/parse_online_standards.py` 与
`scripts/gen_standards_provenance.py` 无需任何改动即可消费。新增文档若在映射表里
找不到既有条目，则以其渲染层 id 作为文件名，并在索引里如实记录 `source="public"`。

## 输入 / 输出

- 输入：`GET {SITE}/{BOOK_ID}/_sidebar.md`（实时，不落盘缓存，确保拿到最新目录）。
- 输出：`data/standards/online-source/docs/{file}.md` + `docs_index.json`。

## 用法

    python scripts/fetch_standards_public.py            # 拉全量并重建索引
    python scripts/fetch_standards_public.py --check    # 只比对，不写盘（CI/巡检用）
    python scripts/fetch_standards_public.py --dry-run  # 报告将变更的文档，不写盘
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT / "data" / "standards" / "online-source"
DOCS_DIR = SRC_DIR / "docs"
INDEX_FILE = SRC_DIR / "docs_index.json"

#: 公开渲染层（Docsify）基址。bookId 段与文档中心 API 的 bookId 是同一个。
SITE = "https://docs.iwhalecloud.com"
BOOK_ID = "bidjvsL"

#: 超时与重试：内部站点偶发抖动不应让整批失败。
_TIMEOUT = 60
_RETRIES = 3


@dataclass(frozen=True)
class Entry:
    """侧边栏的一条文档条目。"""

    category: str
    name: str
    doc_id: str


def _get(url: str) -> str:
    """GET 一个 URL 并返回文本；失败重试后抛出最后一次异常。"""
    last: Exception | None = None
    for attempt in range(_RETRIES):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "fault-review-analyzer"})
            with urllib.request.urlopen(req, timeout=_TIMEOUT) as r:
                body: str = r.read().decode("utf-8")
                return body
        except (urllib.error.URLError, TimeoutError, OSError) as e:  # noqa: PERF203
            last = e
            print(f"    重试 {attempt + 1}/{_RETRIES}: {e}", file=sys.stderr, flush=True)
    raise RuntimeError(f"拉取失败: {url}: {last}")


#: 侧边栏一级条目（分类）：`* 分类名`，不带链接。
_CATEGORY_RE = re.compile(r"^\* ([^\[]+?)\s*$")
#: 侧边栏文档条目：`* [名称](id.md)`，缩进可有可无（首条就是顶格）。
_DOC_RE = re.compile(r"^\s*\* \[(.+?)\]\(([A-Za-z0-9]+)\.md\)")


def parse_sidebar(text: str) -> list[Entry]:
    """把 `_sidebar.md` 解析成扁平条目列表（保持原文顺序）。"""
    entries: list[Entry] = []
    category = ""
    for line in text.splitlines():
        cat = _CATEGORY_RE.match(line)
        if cat:
            category = cat.group(1).strip()
            continue
        doc = _DOC_RE.match(line)
        if doc:
            entries.append(Entry(category, doc.group(1).strip(), doc.group(2)))
    return entries


def _load_json(fp: Path, default: object) -> object:
    """读 JSON；文件缺失或损坏时回落到默认值（首次运行/索引损坏都不应崩）。"""
    if not fp.is_file():
        return default
    try:
        return json.loads(fp.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        print(f"    ⚠️  {fp.name} 解析失败，按空处理: {e}", file=sys.stderr, flush=True)
        return default


def build_name_map() -> dict[str, dict[str, object]]:
    """既有索引的 `名称 -> 条目` 映射，用于把渲染层 id 落回既有数字文件名。

    沿用既有文件名是刻意的：`parse_online_standards.py` 与出处清单都以数字
    `docId` 为键，换一套标识会让"同一篇文档"在产物里变成两个身份。
    """
    index = _load_json(INDEX_FILE, [])
    if not isinstance(index, list):
        return {}
    mapping: dict[str, dict[str, object]] = {}
    for item in index:
        if isinstance(item, dict) and isinstance(item.get("name"), str):
            mapping[item["name"].strip()] = item
    return mapping


def resolve_file(entry: Entry, legacy: dict[str, dict[str, object]]) -> str:
    """该条目应写入的文件名（既有条目沿用旧名，新文档用渲染层 id）。"""
    old = legacy.get(entry.name)
    if old:
        fname = old.get("file")
        if isinstance(fname, str):
            return fname
    return f"{entry.doc_id}.md"


#: 结构契约的容忍阈值。上游规范库**每月会修订正文**，所以"内容变了"是常态、
#: 不该报警；要报的是**结构级异常**——目录大幅缩水、文档被重编号、分类被删。
#: 这些才是"2150 条规则的来源被悄悄换掉"的形态（Delphi 走查 AR-02）。
_SHRINK_ALARM = 0.10  # 文档数比上次少 10% 以上即报警


def content_digest(text: str) -> str:
    """正文指纹（归一后取 sha256 前 16 位）。

    归一与 `_normalize` 同口径：行尾/多空格差异不算"内容变更"。指纹进 `docs_index.json`，
    使"这一版的 2150 条规则来自哪份正文"可被逐篇复核——没有它，上游改一次版，
    本地只能看到"某篇变了"，说不出变了什么、能不能复现。
    """
    return hashlib.sha256(_normalize(text).encode("utf-8")).hexdigest()[:16]


def _warn_shrink(n_entries: int, n_previous: int) -> list[str]:
    """判据①：文档数显著缩水（上游删档/改名）。"""
    if not n_previous or n_entries >= n_previous * (1 - _SHRINK_ALARM):
        return []
    return [
        f"文档数从 {n_previous} 降到 {n_entries}（超过 {int(_SHRINK_ALARM * 100)}%），"
        f"上游可能删档或改名"
    ]


def _warn_lost(entries: list[Entry], legacy: dict[str, dict[str, object]]) -> list[str]:
    """判据②：既有文档失去映射；③ 全部失配 = 站点整体换版，单独措辞。"""
    lost = set(legacy) - {e.name for e in entries}
    if not lost:
        return []
    if len(lost) == len(legacy):
        return [f"既有 {len(legacy)} 篇全部失去匹配——站点结构可能整体换版"]
    return [f"{len(lost)} 篇既有文档不再出现在目录里：{sorted(lost)[:5]}"]


#: 一次刷新里"正文被改写"的文档占比达到这个比例就告警。
#: 依据：规范库是**逐篇**修订的，正常一次刷新变动几篇；过半篇目同时改写，
#: 更可能是上游整体换版/重排（此时 docId 不变、名称不变，缩水/失配判据都看不见）。
_MASS_REWRITE_ALARM = 0.5


def _warn_mass_rewrite(changed: list[str], total: int) -> list[str]:
    """判据④：正文被改写篇数占比过高 ⇒ 疑似上游整体换版（内容层，补结构层盲区）。

    `check_structure` 只看目录结构：同名同数、仅正文全换时它一声不吭
    （Delphi 走查 TC-02 / FC-01 实测确认），而那正是"2150 条规则来源被换掉"的形态。
    本判据用"实际发生变更的篇数"补上这一维——它不需要内容比对，
    因为 `_plan` 已经算出了逐篇是否变更。
    """
    if not total or len(changed) < total * _MASS_REWRITE_ALARM:
        return []
    return [
        f"{len(changed)}/{total} 篇正文同时被改写（≥{int(_MASS_REWRITE_ALARM * 100)}%）"
        f"——疑似上游整体换版而非逐篇修订"
    ]


def check_structure(entries: list[Entry], legacy: dict[str, dict[str, object]]) -> list[str]:
    """结构级漂移检测：返回告警文案（空 = 结构正常）。

    只判与"来源可信度"直接相关的事，不判内容（内容变更本来就是常态）。
    任一命中都由调用方把退出码改成 3，不静默继续。
    """
    return _warn_shrink(len(entries), len(legacy)) + _warn_lost(entries, legacy)


def _normalize(text: str) -> str:
    """比对用的归一：空白折叠。行尾/多空格差异不算内容变更。"""
    return re.sub(r"\s+", " ", text).strip()


def _plan(
    entries: list[Entry], legacy: dict[str, dict[str, object]]
) -> tuple[list[tuple[Entry, str, str]], list[str], list[str]]:
    """拉取全量正文并算出 (待写列表, 变更名, 失败列表)。"""
    pending: list[tuple[Entry, str, str]] = []
    changed: list[str] = []
    failed: list[str] = []
    total = len(entries)
    for i, entry in enumerate(entries, 1):
        fname = resolve_file(entry, legacy)
        fp = DOCS_DIR / fname
        try:
            body = _get(f"{SITE}/{BOOK_ID}/{entry.doc_id}.md")
        except RuntimeError as e:
            print(f"[{i}/{total}] ✗ {entry.name}: {e}", flush=True)
            failed.append(entry.name)
            continue
        if fp.is_file() and _normalize(fp.read_text(encoding="utf-8")) == _normalize(body):
            print(f"[{i}/{total}] = {entry.name}", flush=True)
            continue
        print(f"[{i}/{total}] ✎ {entry.name} ({len(body)} 字符)", flush=True)
        changed.append(entry.name)
        pending.append((entry, fname, body))
    return pending, changed, failed


def _write(entry: Entry, fname: str, body: str, legacy: dict[str, dict[str, object]]) -> None:
    """写正文与 meta；文件名为渲染层 id 的新文档额外写一份 meta。"""
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    (DOCS_DIR / fname).write_text(body, encoding="utf-8")
    if fname == f"{entry.doc_id}.md":
        meta = {
            "docId": entry.doc_id,
            "title": entry.name,
            "path": [entry.category, entry.name],
            "bookId": 299,
            "source": "public",
        }
        (DOCS_DIR / f"{entry.doc_id}.meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8"
        )


def _rebuild_index(
    entries: list[Entry], legacy: dict[str, dict[str, object]]
) -> list[dict[str, object]]:
    """按渲染层当前目录重建索引；既有条目的 docId/path 保持不变，并记 `sha256` 指纹。

    指纹取自**落盘后**的正文（`_write` 先写盘，本函数后跑），因此它描述的是
    "仓库里这一份正文"，可直接用来复核 2150 条规则的来源（AR-02）。
    """
    index: list[dict[str, object]] = []
    for entry in entries:
        old = legacy.get(entry.name)
        fname = resolve_file(entry, legacy)
        fp = DOCS_DIR / fname
        digest = content_digest(fp.read_text(encoding="utf-8")) if fp.is_file() else ""
        if old:
            index.append({**old, "file": fname, "sha256": digest})
            continue
        index.append(
            {
                "docId": entry.doc_id,
                "name": entry.name,
                "path": [entry.category, entry.name],
                "file": fname,
                "sha256": digest,
                "source": "public",
            }
        )
    return index


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="从公开渲染层拉取浩鲸在线规范库全量文档")
    parser.add_argument("--check", action="store_true", help="只比对，不写盘（有变化则 exit 1）")
    parser.add_argument("--dry-run", action="store_true", help="报告将变更的文档，不写盘")
    return parser.parse_args(argv)


def _load_entries() -> list[Entry]:
    """拉侧边栏并解析；解析为 0 条时抛错（站点结构变了，宁可炸也不清空索引）。"""
    print(f"拉取目录 {SITE}/{BOOK_ID}/_sidebar.md ...", flush=True)
    entries = parse_sidebar(_get(f"{SITE}/{BOOK_ID}/_sidebar.md"))
    if not entries:
        raise RuntimeError("侧边栏解析出 0 条文档——站点结构可能变了，未做任何写入。")
    print(f"目录条目: {len(entries)}（分类 {len({e.category for e in entries})} 个）", flush=True)
    return entries


def _report(entries: list[Entry], changed: list[str], failed: list[str]) -> None:
    unchanged = len(entries) - len(changed) - len(failed)
    print()
    print(f"合计 {len(entries)} 篇：变更 {len(changed)} / 未变 {unchanged} / 失败 {len(failed)}")
    if failed:
        print("失败清单: " + ", ".join(failed))


def _write_all(
    entries: list[Entry],
    pending: list[tuple[Entry, str, str]],
    legacy: dict[str, dict[str, object]],
) -> None:
    """写正文 + 重建索引。"""
    for entry, fname, body in pending:
        _write(entry, fname, body, legacy)
    INDEX_FILE.write_text(
        json.dumps(_rebuild_index(entries, legacy), ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print(f"\n已写入 {len(pending)} 篇与 docs_index.json")


def _report_only(changed: list[str], strict: bool) -> int:
    """--check / --dry-run 的返回值：有变更时 --check 判非零（供 CI 巡检）。"""
    if not changed:
        return 0
    preview = ", ".join(changed[:20]) + (" …" if len(changed) > 20 else "")
    print(f"\n将变更: {preview}")
    return 1 if strict else 0


def _apply(
    entries: list[Entry],
    pending: list[tuple[Entry, str, str]],
    legacy: dict[str, dict[str, object]],
    failed: list[str],
) -> int:
    """落盘并给出退出码。

    **有文档拉取失败时一律不写盘**（晚上游要求，Delphi 走查 TC-03/FC-02）：
    原实现是"先写成功的、再返回非零"，于是网络抖动一次就会把**残缺语料**连同
    docs_index.json 一起落进仓库——索引里那些没拉到的篇目会被当成"已是最新"
    （因为它们的旧文件还在，下次比对显示"未变"），残缺就此固化。
    规范库是召回判据的来源，残缺比失败更危险：失败看得见，残缺看不见。
    宁可整批不写、让人重跑，也不留下一份说是全量、实则亏空的数据。
    """
    if failed:
        print(
            f"❌ {len(failed)} 篇拉取失败，本次**未写任何文件**（避免发布残缺语料）。"
            f"修好网络/上游后重跑。",
            file=sys.stderr,
        )
        return 1
    if not pending:
        print("无变更，未写盘。")
        return 0
    _write_all(entries, pending, legacy)
    return 0


def _report_structure(warnings: list[str]) -> None:
    """打印结构级漂移告警（空列表时什么都不打）。"""
    for w in warnings:
        print(f"⚠️  结构漂移：{w}", file=sys.stderr)


def _final_code(base: int, drift: list[str]) -> int:
    """结构漂移优先于各模式的常规退出码（3 = "刷到了，但来源结构变了，需人工过目"）。"""
    return 3 if drift else base


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        entries = _load_entries()
    except RuntimeError as e:
        print(f"❌ {e}", file=sys.stderr)
        return 2
    legacy = build_name_map()
    # 结构级漂移先算再拉：它决定"这次拿到的东西还能不能当同一份来源用"（AR-02）。
    drift = check_structure(entries, legacy)
    _report_structure(drift)
    pending, changed, failed = _plan(entries, legacy)
    _report(entries, changed, failed)
    # 内容层漂移（补 check_structure 的结构层盲区）：批量改写同样要人工过目。
    content_drift = _warn_mass_rewrite(changed, len(entries))
    _report_structure(content_drift)
    drift = drift + content_drift
    if args.check or args.dry_run:
        return _final_code(_report_only(changed, strict=args.check), drift)
    return _final_code(_apply(entries, pending, legacy, failed), drift)


if __name__ == "__main__":
    raise SystemExit(main())
