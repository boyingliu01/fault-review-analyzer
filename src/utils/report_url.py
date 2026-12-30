"""详细复盘报告 URL 构造（publish 与异步 job 共用的唯一口径）。

口径：环境变量 `REPORT_URL_PREFIX` 是报告服务的基地址（如
`https://review.example.com/reports`）；非空且为 http(s) 时拼成
`<prefix>/review_<task_id>.html`；否则返回空串（不附带链接）。
"""

from __future__ import annotations

import os


def build_report_url(prefix: str, task_id: int) -> str:
    """按报告服务基地址拼出该故障单的详细复盘报告 URL。"""
    base = (prefix or "").strip().rstrip("/")
    if not base:
        return ""
    if not (base.startswith("http://") or base.startswith("https://")):
        return ""
    return f"{base}/review_{task_id}.html"


def review_report_url(task_id: int) -> str:
    """从环境变量 `REPORT_URL_PREFIX` 构造报告 URL（未配置返回空串）。"""
    return build_report_url(os.environ.get("REPORT_URL_PREFIX", ""), task_id)
