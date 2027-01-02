"""脚本共用工具：缓存读取、progress 扫描与落盘记录整形。"""

from __future__ import annotations

import json
import sqlite3
import urllib.parse
import urllib.request
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path


class ProtocolError(ValueError):
    """URL 不是可接受的 HTTPS 地址。"""


def require_https_url(url: str) -> str:
    """只允许带主机名的 HTTPS URL；file/http/ftp 等在发请求前就拒绝。"""
    _https_parts(url)
    return url


def _parse_url(url: str) -> tuple[urllib.parse.ParseResult, int | None]:
    try:
        parsed = urllib.parse.urlparse(url)
        port = parsed.port
    except ValueError as e:
        raise ProtocolError(f"非法 HTTPS URL: {url}: {e}") from e
    return parsed, port


def _https_parts(url: str) -> tuple[urllib.parse.ParseResult, int | None]:
    parsed, port = _parse_url(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ProtocolError(f"只允许 HTTPS URL，拒绝 {parsed.scheme or '无协议'} 地址")
    if parsed.username or parsed.password:
        raise ProtocolError("URL 不允许包含用户信息")
    return parsed, port


def _https_origin(url: str) -> tuple[str, int]:
    """(hostname, 有效端口)：用于判断重定向是否跨源，默认端口归一为 443。"""
    parsed, port = _https_parts(url)
    return ((parsed.hostname or "").rstrip(".").lower(), port or 443)


def _absolute_redirect_url(req: Any, newurl: str) -> str:
    """把 Location 的相对形式按原请求 URL 解析为绝对地址。"""
    if req is None:
        return newurl
    return str(urllib.parse.urljoin(str(req.full_url), newurl))


def _keep_auth_unredirected(req: Any, redirected: Any) -> Any:
    """重定向请求携带 Authorization，但不让它继续随下一跳转发。"""
    if redirected is None or req is None:
        return redirected
    auth = req.get_header("Authorization")
    if not auth:
        return redirected
    if "Authorization" in getattr(redirected, "headers", {}):
        redirected.remove_header("Authorization")
    redirected.add_unredirected_header("Authorization", auth)
    return redirected


class _HttpsOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    """重定向目标也必须是 HTTPS，防止首跳校验后被降级。"""

    def redirect_request(
        self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> Any:
        absolute = _absolute_redirect_url(req, newurl)
        require_https_url(absolute)
        if req is not None and _https_origin(absolute) != _https_origin(req.full_url):
            raise ProtocolError(f"拒绝跨源重定向: {req.full_url} -> {absolute}")
        redirected = super().redirect_request(req, fp, code, msg, headers, absolute)
        return _keep_auth_unredirected(req, redirected)


def _https_opener() -> urllib.request.OpenerDirector:
    """只装 HTTPS 的 opener（无 File/HTTP/FTP handler）。

    该 opener 仅支持普通 GET/POST 与同源重定向，不提供 cookie/认证处理器；
    新调用点若需要 cookie 或其它 handler，必须显式评估后再扩展。
    """
    opener = urllib.request.OpenerDirector()
    opener.add_handler(urllib.request.ProxyHandler())
    opener.add_handler(urllib.request.HTTPSHandler())
    opener.add_handler(urllib.request.HTTPDefaultErrorHandler())
    opener.add_handler(_HttpsOnlyRedirectHandler())
    opener.add_handler(urllib.request.HTTPErrorProcessor())
    return opener


def open_https(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 60,
    allowed_host: str | None = None,
) -> Any:
    """校验 HTTPS 后打开连接；非 HTTPS 在发请求前抛 ProtocolError。"""
    parsed, _ = _https_parts(url)
    if allowed_host is not None:
        _check_allowed_host(parsed, allowed_host)
    request = urllib.request.Request(url, headers=headers or {})
    return _https_opener().open(request, timeout=timeout)


def _check_allowed_host(parsed: urllib.parse.ParseResult, allowed_host: str) -> None:
    actual = (parsed.hostname or "").rstrip(".").lower()
    if actual != allowed_host.rstrip(".").lower():
        raise ProtocolError(f"URL 主机不在允许列表: {parsed.hostname}")
    if parsed.port not in (None, 443):
        raise ProtocolError(f"URL 端口不在允许列表: {parsed.port}")


def load_task_from_cache_db(cache_db: Path, task_id: int) -> dict[str, Any] | None:
    """直接读 cache.db 的 data 列（绕过 CacheManager 的 TTL）。"""
    if not cache_db.exists():
        return None
    conn = sqlite3.connect(cache_db)
    try:
        row = conn.execute("SELECT data FROM cache WHERE task_id = ?", (task_id,)).fetchone()
    finally:
        conn.close()
    return json.loads(row[0]) if row else None


def find_cache_db(candidates: Sequence[Path]) -> Path | None:
    """按候选顺序取第一个存在的缓存库。"""
    return next((path for path in candidates if path.exists()), None)


def load_task_from_cache_candidates(
    task_id: int, candidates: Sequence[Path]
) -> dict[str, Any] | None:
    """从候选缓存库中读任务数据；全不存在返回 None。"""
    db_path = find_cache_db(candidates)
    return load_task_from_cache_db(db_path, task_id) if db_path is not None else None


def iter_progress_records(out_dir: Path) -> list[dict[str, Any]]:
    """读 out_dir 下全部 progress_*.json；损坏文件跳过。"""
    records: list[dict[str, Any]] = []
    for fp in sorted(out_dir.glob("progress_*.json")):
        try:
            rec = json.loads(fp.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 损坏文件按单跳过
            continue
        if isinstance(rec, dict):
            records.append(rec)
    return records


def urids_matching(out_dir: Path, predicate: Any) -> list[int]:
    """挑出有 urId 且 predicate(rec) 为真的单号。"""
    return [
        rec["urId"] for rec in iter_progress_records(out_dir) if rec.get("urId") and predicate(rec)
    ]


def or_default(value: Any, default: Any) -> Any:
    """取 `value or default`。"""
    return value or default


def has_code_change(task_data: dict[str, Any]) -> bool:
    """development 存在且 commits 非空。"""
    development = task_data.get("development") or {}
    return bool(development.get("commits"))


def record_head(result: Any) -> dict[str, Any]:
    """PipelineResult 的公共前缀字段（顺序即落盘顺序）。"""
    task_data = result.task_data or {}
    return {
        "urId": result.task_id,
        "error": result.error,
        "processing_time": result.processing_time,
        "title": task_data.get("title", ""),
        "description": task_data.get("description", ""),
        "has_code_change": has_code_change(task_data),
        "labels": or_default(result.labels, []),
        "root_causes": or_default(result.root_causes, []),
        "violations": or_default(result.violations, []),
    }
