#!/usr/bin/env python3
"""从「公司在线规范库」公开渲染层批量拉取全量规范 markdown（免令牌渠道）。

## 为什么有这一份

`scripts/fetch_standards_online.py` 走内部平台文档中心 API（bookId=299），需要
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

## 退出码契约（互斥、有序，供自动化判定）

| 码 | 含义 | 自动化应如何对待 |
|---|---|---|
| 0 | 成功，且无结构/内容漂移 | 通过 |
| 1 | 有文档拉取失败（**整批未写盘**）；`--check` 检测到将变更时也返回 1 | 失败：修网络/上游后重跑 |
| 2 | 目录解析出 0 条（站点结构变了） | 失败：必须人工检查上游 |
| 3 | 刷新成功，但检测到**漂移**（结构级或内容级） | **阻断**：必须人工过目后重跑 |

3 的语义是"数据能动，但要人看一眼"——上游整体换版、大批改名都属于这种情况。
拉取失败（1）与结构/内容漂移（3）同时存在时，按既有契约返回 3（漂移优先）。

**还有一种会返回 3 的情况**：上次写入中途被中断，目录里残留 `*.tmp-*` / `*.bak-*`（进程已退出）。
重跑本脚本时会先清理已退出进程的残留并继续（写入是幂等的，会补全所有篇目）；
若残留进程仍在运行或无法清理，才会继续提示 3，按提示排查。

人工确认这是**合法的上游修订**后，用 `--accept-drift` 重跑即放行为 0：

    python scripts/fetch_standards_public.py --accept-drift

这个开关是本设计的一部分，不是逃生门：它把"我确认过"这个动作显式化，
而不是让人去改代码或忽略非零退出。

## 用法

    python scripts/fetch_standards_public.py                 # 拉全量并重建索引
    python scripts/fetch_standards_public.py --check         # 只比对，不写盘（CI/巡检用）
    python scripts/fetch_standards_public.py --dry-run       # 报告将变更的文档，不写盘
    python scripts/fetch_standards_public.py --accept-drift  # 人工确认漂移合法后放行
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scripts._common import ProtocolError, open_https  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT / "data" / "standards" / "online-source"
DOCS_DIR = SRC_DIR / "docs"
INDEX_FILE = SRC_DIR / "docs_index.json"

#: 公开渲染层（Docsify）基址。bookId 段与文档中心 API 的 bookId 是同一个。
SITE = "https://docs.example.com"
BOOK_ID = "bidjvsL"
_SITE_HOST = urlparse(SITE).hostname or ""

#: 超时与重试：内部站点偶发抖动不应让整批失败。
#: 退出码（契约见模块 docstring）。代码里**一律引用常量**，不写裸数字：
#: docstring 的表格与实现分处两地，裸数字迟早会与文档漂移（Delphi 走查 FC-03）。
EXIT_OK = 0  #: 成功，无漂移
EXIT_FETCH_FAILED = 1  #: 有文档拉取失败（整批未写盘）
EXIT_EMPTY_DIRECTORY = 2  #: 目录解析出 0 条（站点结构变了）
EXIT_DRIFT = 3  #: 刷新成功但检测到漂移（结构级/内容级），需人工过目


class EmptyDirectoryError(RuntimeError):
    """侧边栏解析为 0 条（站点结构变化）。"""


#: 漂移对各模式的优先级高于常规退出码。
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
            with open_https(
                url,
                headers={"User-Agent": "fault-review-analyzer"},
                timeout=_TIMEOUT,
                allowed_host=_SITE_HOST,
            ) as r:
                body: str = r.read().decode("utf-8")
                return body
        except ProtocolError as e:
            # 协议/配置错误不是网络抖动：不重试，按拉取失败上报。
            raise RuntimeError(f"URL 协议错误（未重试）: {url}: {e}") from e
        except (urllib.error.URLError, TimeoutError, OSError, UnicodeDecodeError) as e:  # noqa: PERF203
            last = e
            print(f"    重试 {attempt + 1}/{_RETRIES}: {e}", file=sys.stderr, flush=True)
    raise RuntimeError(f"拉取失败: {url}: {last}")


#: 侧边栏一级条目（分类）：`* 分类名`，不带链接。
_CATEGORY_RE = re.compile(r"^\* ([^\[]+?)\s*$")
#: 侧边栏文档条目：`* [名称](id.md)`，缩进可有可无（首条就是顶格）。
_DOC_RE = re.compile(r"^\s*\* \[(.+?)\]\(([A-Za-z0-9]+)\.md\)")
_LEGACY_FILENAME_RE = re.compile(r"^[^/\\:\x00]+$")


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
    except (json.JSONDecodeError, UnicodeDecodeError, OSError) as e:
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
        if isinstance(fname, str) and _safe_legacy_filename(fname):
            return fname
    return f"{entry.doc_id}.md"


def _safe_legacy_filename(fname: str) -> bool:
    return fname not in (".", "..") and bool(_LEGACY_FILENAME_RE.fullmatch(fname))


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


def _warn_interrupted_write() -> list[str]:
    """判据④：上次写入没有走完（残留 `*.tmp-*`）。

    跨文件替换**不是事务性的**：`_write_all` 逐个 `Path.replace()`，进程若在两次
    替换之间被 kill，落下的就是"部分新、部分旧"的混合树。文件系统层面无法零窗口
    地做到这一点（目录级 replace 也要求目标为空，仍要两次移动）。
    可以做到的是**让它是可发现的**：正常路径会把临时文件全部 replace 掉，
    残留 `*.tmp-*` / `*.bak-*` 只可能来自一次未完成的写入 ⇒ 当场告警，请人确认后重跑即可
    （重跑是幂等的，会补全所有篇目）。
    """
    leftovers = sorted(p.name for p in _leftover_files() if _pid_alive(_leftover_pid(p) or 0))
    if not leftovers:
        return []
    return [
        f"检测到 {len(leftovers)} 个未完成的临时/备份文件（{leftovers[:3]}）："
        f"上次写入可能中途中断，目录处于『部分新、部分旧』状态 —— 请重跑本脚本以补全"
    ]


def _pid_alive(pid: int) -> bool:
    """判断遗留文件对应的进程是否仍在运行（无法判断时按仍在使用处理）。"""
    if os.name == "nt":
        return _windows_pid_alive(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _windows_pid_alive(pid: int) -> bool:
    try:
        proc = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return True
    return any(line.startswith('"') and f'","{pid}","' in line for line in proc.stdout.splitlines())


def _leftover_pid(path: Path) -> int | None:
    """从 `*.tmp-<pid>` / `*.bak-<pid>` 解析 ASCII 正整数 pid。"""
    suffix = path.name.rsplit("-", 1)[-1]
    if not suffix.isascii() or not suffix.isdigit():
        return None
    value = int(suffix)
    return value if value > 0 else None


def _leftover_files() -> list[Path]:
    """扫描 docs 与索引目录中的临时/备份残留（仅 pid 形态）。"""
    found: list[Path] = []
    for directory in (DOCS_DIR, SRC_DIR):
        found.extend(_leftovers_in(directory))
    return sorted(found)


def _leftovers_in(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    found: list[Path] = []
    for pattern in ("*.tmp-*", "*.bak-*"):
        found.extend(p for p in directory.glob(pattern) if _leftover_pid(p) is not None)
    return found


def check_structure(entries: list[Entry], legacy: dict[str, dict[str, object]]) -> list[str]:
    """结构级漂移检测：返回告警文案（空 = 结构正常）。

    只判与"来源可信度"直接相关的事，不判内容（内容变更本来就是常态）。
    任一命中都由调用方把退出码改成 3，不静默继续。
    """
    return (
        _warn_shrink(len(entries), len(legacy))
        + _warn_lost(entries, legacy)
        + _warn_interrupted_write()
    )


def _normalize(text: str) -> str:
    """比对用的归一：空白折叠。行尾/多空格差异不算内容变更。"""
    return re.sub(r"\s+", " ", text).strip()


def _read_existing(fp: Path) -> tuple[bool, str]:
    """读旧正文；读取失败返回 (False, "")。"""
    if not fp.is_file():
        return True, ""
    try:
        return True, fp.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        print(f"读取旧文件失败: {fp}: {e}", flush=True)
        return False, ""


def _is_unchanged(fp: Path, old_body: str, body: str) -> bool:
    return fp.is_file() and _normalize(old_body) == _normalize(body)


def _fetch_body(entry: Entry, i: int, total: int) -> str | None:
    try:
        return _get(f"{SITE}/{BOOK_ID}/{entry.doc_id}.md")
    except RuntimeError as e:
        print(f"[{i}/{total}] ✗ {entry.name}: {e}", flush=True)
        return None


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
        body = _fetch_body(entry, i, total)
        if body is None:
            failed.append(entry.name)
            continue
        ok, old_body = _read_existing(fp)
        if not ok:
            print(f"[{i}/{total}] ✗ {entry.name}: 读取旧文件失败", flush=True)
            failed.append(entry.name)
            continue
        if _is_unchanged(fp, old_body, body):
            print(f"[{i}/{total}] = {entry.name}", flush=True)
            continue
        print(f"[{i}/{total}] ✎ {entry.name} ({len(body)} 字符)", flush=True)
        changed.append(entry.name)
        pending.append((entry, fname, body))
    return pending, changed, failed


def _meta_for(entry: Entry, fname: str) -> dict[str, object] | None:
    """新文档（文件名就是渲染层 id）需要一份 meta；既有数字文件名的条目不需要。"""
    if fname != f"{entry.doc_id}.md":
        return None
    return {
        "docId": entry.doc_id,
        "title": entry.name,
        "path": [entry.category, entry.name],
        "bookId": 299,
        "source": "public",
    }


def _rebuild_index(
    entries: list[Entry],
    legacy: dict[str, dict[str, object]],
    pending: list[tuple[Entry, str, str]],
) -> list[dict[str, object]]:
    """按渲染层当前目录重建索引；既有条目的 docId/path 保持不变，并记 `sha256` 指纹。

    指纹必须描述**即将落盘的正文**。原子写把新内容先放进 `*.tmp-*`，正文替换发生在
    索引之后，所以这里**不能**从 `DOCS_DIR` 读——那样读到的是旧内容，索引会记下
    一个与实际文件不符的指纹（`test_index_records_digest_after_write` 当场抓到）。
    因此优先取本次待写内容，未在待写列表里的（未变更）才回落到磁盘。
    """
    incoming = {fname: body for _entry, fname, body in pending}
    return [_index_row(entry, legacy, incoming) for entry in entries]


def _digest_for(fname: str, incoming: dict[str, str]) -> str:
    """该文件**即将落盘**正文的指纹：优先取待写内容，否则读磁盘。"""
    if fname in incoming:
        return content_digest(incoming[fname])
    fp = DOCS_DIR / fname
    return content_digest(fp.read_text(encoding="utf-8")) if fp.is_file() else ""


def _index_row(
    entry: Entry, legacy: dict[str, dict[str, object]], incoming: dict[str, str]
) -> dict[str, object]:
    """一条索引记录：既有条目保留原字段，新条目用渲染层 id。"""
    fname = resolve_file(entry, legacy)
    digest = _digest_for(fname, incoming)
    old = legacy.get(entry.name)
    if old:
        return {**old, "file": fname, "sha256": digest}
    return {
        "docId": entry.doc_id,
        "name": entry.name,
        "path": [entry.category, entry.name],
        "file": fname,
        "sha256": digest,
        "source": "public",
    }


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="从公开渲染层拉取公司在线规范库全量文档")
    parser.add_argument("--check", action="store_true", help="只比对，不写盘（有变化则 exit 1）")
    parser.add_argument("--dry-run", action="store_true", help="报告将变更的文档，不写盘")
    parser.add_argument(
        "--accept-drift",
        action="store_true",
        help="人工确认漂移（结构级/内容级）是合法的上游修订，退出码降为 0",
    )
    return parser.parse_args(argv)


def _load_entries() -> list[Entry]:
    """拉侧边栏并解析；解析为 0 条时抛错（站点结构变了，宁可炸也不清空索引）。"""
    print(f"拉取目录 {SITE}/{BOOK_ID}/_sidebar.md ...", flush=True)
    entries = parse_sidebar(_get(f"{SITE}/{BOOK_ID}/_sidebar.md"))
    if not entries:
        raise EmptyDirectoryError("侧边栏解析出 0 条文档——站点结构可能变了，未做任何写入。")
    print(f"目录条目: {len(entries)}（分类 {len({e.category for e in entries})} 个）", flush=True)
    return entries


def _report(entries: list[Entry], changed: list[str], failed: list[str]) -> None:
    unchanged = len(entries) - len(changed) - len(failed)
    print()
    print(f"合计 {len(entries)} 篇：变更 {len(changed)} / 未变 {unchanged} / 失败 {len(failed)}")
    if failed:
        print("失败清单: " + ", ".join(failed))


def _stage_path(final: Path) -> Path:
    """同目录下的临时文件名（同文件系统 ⇒ `os.replace` 原子）。"""
    return final.with_name(f"{final.name}.tmp-{os.getpid()}")


def _stage_entry(entry: Entry, fname: str, body: str) -> list[tuple[Path, Path]]:
    """把一篇正文（及新文档的 meta）写到临时文件，返回待替换的 (tmp, final) 列表。"""
    final = DOCS_DIR / fname
    tmp = _stage_path(final)
    staged: list[tuple[Path, Path]] = []
    try:
        staged.append((tmp, final))
        tmp.write_text(body, encoding="utf-8")
        meta = _meta_for(entry, fname)
        if meta is None:
            return staged
        meta_final = DOCS_DIR / f"{entry.doc_id}.meta.json"
        meta_tmp = _stage_path(meta_final)
        staged.append((meta_tmp, meta_final))
        meta_tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        return staged
    except BaseException:
        for path, _final in staged:
            path.unlink(missing_ok=True)
        raise


def _write_all(
    entries: list[Entry],
    pending: list[tuple[Entry, str, str]],
    legacy: dict[str, dict[str, object]],
) -> None:
    """写正文 + 重建索引，**先全部暂存再统一替换**（崩溃安全）。

    为什么不是逐个 `write_text`：进程在写第 k 篇时被 kill / 磁盘写满 / 用户 Ctrl-C，
    留下的就是"前 k 篇新、其余旧"的混合树，而索引还没更新——
    这份混合树在下次比对时看起来完全正常（逐篇要么"已最新"要么"将变更"），
    于是残缺被当成正常状态继续用。规范库是召回判据，这种静默混合比直接失败危险。

    做法：先把所有新旧正文写到同目录下的 `*.tmp-<pid>`，全部成功后再逐个
    `os.replace()`（同文件系统内原子），最后替换索引。任何一步失败，`.tmp-*`
    在 `finally` 里清掉，原树保持不动。

    （Delphi 走查 TC-04 / FC-03："任一失败不写盘"只覆盖**逻辑**失败，覆盖不了崩溃。）
    """
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    staged: list[tuple[Path, Path]] = []
    try:
        for entry, fname, body in pending:
            staged.extend(_stage_entry(entry, fname, body))
        index_tmp = _stage_path(INDEX_FILE)
        staged.append((index_tmp, INDEX_FILE))
        index_tmp.write_text(
            json.dumps(_rebuild_index(entries, legacy, pending), ensure_ascii=False, indent=1),
            encoding="utf-8",
        )
    except BaseException:
        for tmp, _final in staged:
            tmp.unlink(missing_ok=True)
        raise
    # 所有内容都已落盘成功，这里只做同文件系统 rename（原子且极快）。
    _replace_with_rollback(staged)
    _cleanup_leftovers()
    print(f"\n已写入 {len(pending)} 篇与 docs_index.json")


def _backup_final(final: Path) -> Path | None:
    """替换前复制已有目标文件，保留原文件直到 replace 成功。"""
    if not final.exists():
        return None
    backup = final.with_name(f"{final.name}.bak-{os.getpid()}")
    try:
        shutil.copy2(final, backup)
    except BaseException:
        backup.unlink(missing_ok=True)
        raise
    return backup


def _rollback_replacements(
    backups: list[tuple[Path, Path | None]], staged: list[tuple[Path, Path]]
) -> None:
    for final, backup in reversed(backups):
        if backup is not None:
            backup.replace(final)
        else:
            final.unlink(missing_ok=True)
    for tmp, _final in staged:
        tmp.unlink(missing_ok=True)


def _replace_with_rollback(staged: list[tuple[Path, Path]]) -> None:
    """逐个替换；中途失败时恢复旧文件并清理临时文件。"""
    backups: list[tuple[Path, Path | None]] = []
    try:
        for tmp, final in staged:
            backups.append((final, _backup_final(final)))
            tmp.replace(final)
    except BaseException:
        _rollback_replacements(backups, staged)
        raise
    for _final, backup in backups:
        if backup is not None:
            backup.unlink(missing_ok=True)


def _cleanup_leftovers() -> None:
    """清理上一轮中断遗留的临时/备份文件；只处理已退出进程的 pid 形态残留。"""
    for path in _leftover_files():
        pid = _leftover_pid(path)
        if pid is None or _pid_alive(pid):
            continue
        try:
            path.unlink(missing_ok=True)
        except OSError as e:
            print(f"⚠️  无法清理残留文件 {path}: {e}", file=sys.stderr, flush=True)


def _report_only(changed: list[str], strict: bool) -> int:
    """--check / --dry-run 的返回值：有变更时 --check 判非零（供 CI 巡检）。"""
    if not changed:
        return EXIT_OK
    preview = ", ".join(changed[:20]) + (" …" if len(changed) > 20 else "")
    print(f"\n将变更: {preview}")
    return EXIT_FETCH_FAILED if strict else EXIT_OK


def _check_or_dry(
    args: argparse.Namespace, changed: list[str], failed: list[str], drift: list[str]
) -> int:
    base = EXIT_FETCH_FAILED if failed else _report_only(changed, strict=args.check)
    return _final_code(base, drift, args.accept_drift)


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
        return EXIT_FETCH_FAILED
    if not pending:
        _cleanup_leftovers()
        print("无变更，未写盘。")
        return EXIT_OK
    _write_all(entries, pending, legacy)
    return EXIT_OK


def _report_structure(warnings: list[str]) -> None:
    """打印结构级漂移告警（空列表时什么都不打）。"""
    for w in warnings:
        print(f"⚠️  结构漂移：{w}", file=sys.stderr)


def _final_code(base: int, drift: list[str], accepted: bool = False) -> int:
    """漂移优先于各模式的常规退出码。

    3 = "刷到了，但来源结构/内容变了，需人工过目"。`--accept-drift` 表示人**已经**
    过目并确认这是合法上游修订，此时降为常规退出码（见模块 docstring 的退出码契约）。
    """
    if drift and not accepted:
        return EXIT_DRIFT
    return base


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    _maybe_cleanup(args)
    entries, code = _entries_or_exit()
    if code is not None:
        return code
    assert entries is not None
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
        return _check_or_dry(args, changed, failed, drift)
    return _final_code(_apply(entries, pending, legacy, failed), drift, args.accept_drift)


def _maybe_cleanup(args: argparse.Namespace) -> None:
    if not (args.check or args.dry_run):
        _cleanup_leftovers()


def _entries_or_exit() -> tuple[list[Entry] | None, int | None]:
    try:
        return _load_entries(), None
    except EmptyDirectoryError as e:
        print(f"❌ {e}", file=sys.stderr)
        return None, EXIT_EMPTY_DIRECTORY
    except RuntimeError as e:
        print(f"❌ {e}", file=sys.stderr)
        return None, EXIT_FETCH_FAILED


if __name__ == "__main__":
    raise SystemExit(main())
