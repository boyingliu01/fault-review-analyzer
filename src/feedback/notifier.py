"""复发模式通知（#17 AC3：Webhook / 日志）。

设计取舍：
- **日志通知恒发**：检测结果里出现复发模式这件事本身值得一条 WARNING 级日志
  （运维不用配任何东西就能在日志侧兜底看到）；
- **Webhook 是可选增强**：URL 来自调用方（CLI `--webhook-url` 或环境变量
  `RECURRENCE_WEBHOOK_URL`）。通知是**尽力而为**——失败只记日志、绝不抛出，
  通知通道故障不能把复盘主流程变成红的（与 #67 写失败降级同一纪律）。
"""

from __future__ import annotations

import json
from typing import Any

import httpx
from loguru import logger

_WEBHOOK_TIMEOUT_SECONDS = 10.0


def log_notification(patterns: list[Any]) -> None:
    """把复发模式写进日志（恒发的通知通道）。"""
    if not patterns:
        return
    for p in patterns:
        logger.warning(
            "复发模式告警: {name} ×{count}（关联单: {ids}）关键词: {keywords}",
            name=p.name,
            count=p.occurrence_count,
            ids=",".join(p.task_ids[:10]),
            keywords=",".join(p.keywords[:8]),
        )


def send_webhook_notification(
    patterns: list[Any],
    webhook_url: str,
    timeout: float = _WEBHOOK_TIMEOUT_SECONDS,
) -> bool:
    """POST 复发模式列表到 webhook。成功 True；任何失败 False（不抛出）。

    payload 形态：{"type": "recurrence_patterns", "total": N,
    "patterns": [p.model_dump(mode="json"), ...]}——datetime 等由 pydantic
    序列化为 ISO 字符串，接收方无需知道本项目模型。
    """
    if not webhook_url:
        return False
    payload = {
        "type": "recurrence_patterns",
        "total": len(patterns),
        "patterns": [p.model_dump(mode="json") for p in patterns],
    }
    try:
        resp = httpx.post(
            webhook_url,
            content=json.dumps(payload, ensure_ascii=False),
            headers={"Content-Type": "application/json"},
            timeout=timeout,
        )
        resp.raise_for_status()
    except Exception as e:  # 通知是尽力而为：网络/超时/5xx 都只记日志
        logger.warning("复发模式 webhook 通知失败（不影响主流程）: {err}", err=type(e).__name__)
        return False
    logger.info("复发模式 webhook 通知成功: {url}（{n} 个模式）", url=webhook_url, n=len(patterns))
    return True


def notify_recurrences(patterns: list[Any], webhook_url: str | None = None) -> None:
    """通知入口：日志恒发；webhook_url 非空时追加推送。"""
    log_notification(patterns)
    if webhook_url:
        send_webhook_notification(patterns, webhook_url)
