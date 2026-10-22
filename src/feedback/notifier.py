"""复发模式通知（#17 AC3：Webhook / 日志）。

设计取舍：
- **日志通知恒发**：检测结果里出现复发模式这件事本身值得一条 WARNING 级日志
  （运维不用配任何东西就能在日志侧兜底看到）；
- **Webhook 是可选增强**：URL 来自调用方（CLI `--webhook-url` 或环境变量
  `RECURRENCE_WEBHOOK_URL`）。通知是**尽力而为**——失败只记日志、绝不抛出，
  通知通道故障不能把复盘主流程变成红的（与 #67 写失败降级同一纪律）；
- **本地防抖**：同一 pattern_id 在防抖窗口内只推一次（状态记在调用方给的
  文件里）。接收方不能假设会去重（钉钉/飞书机器人大多不幂等），发送端
  必须自己兜底防告警风暴（评审 CI-02）；
- **去重语义**：payload 里每个模式都带 `pattern_id`（成员集合派生的内容
  指纹，见 models.pattern_fingerprint）——同一族故障重跑检测得到的
  pattern_id 不变，它同时是防抖与接收方去重的键。
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from typing import TYPE_CHECKING

import httpx
from loguru import logger

if TYPE_CHECKING:
    from pathlib import Path

    from src.feedback.models import RecurrencePattern

#: webhook 超时（秒）；内网慢环境可用环境变量 RECURRENCE_WEBHOOK_TIMEOUT 覆盖
_WEBHOOK_TIMEOUT_SECONDS = float(os.environ.get("RECURRENCE_WEBHOOK_TIMEOUT", "10.0"))


def log_notification(patterns: list[RecurrencePattern]) -> None:
    """把复发模式写进日志（恒发的通知通道）。"""
    if not patterns:
        return
    for p in patterns:
        # 截断展示但保留总量信息，避免大模式静默丢上下文
        ids = ",".join(p.task_ids[:10])
        if len(p.task_ids) > 10:
            ids += f" …等{len(p.task_ids)}个"
        keywords = ",".join(p.keywords[:8])
        if len(p.keywords) > 8:
            keywords += f" …等{len(p.keywords)}个"
        logger.warning(
            "复发模式告警: {name} ×{count}（关联单: {ids}）关键词: {keywords}",
            name=p.name,
            count=p.occurrence_count,
            ids=ids,
            keywords=keywords,
        )


def _load_debounce_state(state_file: Path) -> dict[str, float]:
    """读防抖状态（pattern_id -> 上次推送的 epoch 秒）；文件坏/缺一律当空。"""
    try:
        raw = json.loads(state_file.read_text(encoding="utf-8"))
        return {str(k): float(v) for k, v in raw.items()} if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_debounce_state(state_file: Path, state: dict[str, float]) -> None:
    """写防抖状态（原子替换：临时文件 + os.replace，防并发写坏文件）。"""
    try:
        state_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = state_file.with_suffix(state_file.suffix + f".tmp{os.getpid()}")
        tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        tmp.replace(state_file)
    except OSError as e:
        logger.warning("复发模式防抖状态写入失败（不影响本次推送）: {err}", err=type(e).__name__)


def _is_valid_webhook(url: str) -> bool:
    """webhook 地址必须是非空的 http(s) URL。"""
    return bool(url) and url.startswith(("http://", "https://"))


def _apply_debounce(
    patterns: list[RecurrencePattern],
    state: dict[str, float],
    debounce_minutes: float,
) -> list[RecurrencePattern]:
    """过滤掉窗口内已推送过的模式（按 pattern_id 比对落盘的最近推送时间）。"""
    now = time.time()
    window = debounce_minutes * 60
    return [p for p in patterns if now - state.get(p.pattern_id, 0.0) >= window]


def _debounce_skipped_log(total: int, kept: int, debounce_minutes: float) -> None:
    skipped = total - kept
    if not skipped:
        return
    logger.info(
        "复发模式 webhook 防抖：{skipped}/{total} 个模式在 {mins} 分钟窗口内已推送过，跳过",
        skipped=skipped,
        total=total,
        mins=debounce_minutes,
    )


def _post_payload(webhook_url: str, content: str, timeout: float) -> bool:
    """把 JSON 正文 POST 到 webhook；只吞「通知这条路会遇到的异常」。"""
    try:
        resp = httpx.post(
            webhook_url,
            content=content,
            headers={"Content-Type": "application/json"},
            timeout=timeout,
        )
        resp.raise_for_status()
    except (httpx.HTTPError, TypeError, ValueError, OSError) as e:
        # 传输层 / 序列化。编程错误（AttributeError 等）不吞——吞了会把 bug
        # 伪装成"webhook 挂了"。
        logger.warning("复发模式 webhook 通知失败（不影响主流程）: {err}", err=type(e).__name__)
        return False
    return True


def _mark_pushed(state_file: Path, patterns: list[RecurrencePattern]) -> None:
    """把本次成功推送的模式时间戳写回防抖状态（失败不更新，下次仍会重试）。"""
    state = _load_debounce_state(state_file)
    now_ts = datetime.now(timezone.utc).timestamp()
    for p in patterns:
        state[p.pattern_id] = now_ts
    _save_debounce_state(state_file, state)


def _select_to_send(
    patterns: list[RecurrencePattern],
    debounce_state_file: Path | None,
    debounce_minutes: float,
) -> list[RecurrencePattern]:
    """按防抖窗口筛出本次要推送的模式（无防抖需求时原样返回）。"""
    if debounce_state_file is None or debounce_minutes <= 0:
        return patterns
    state = _load_debounce_state(debounce_state_file)
    to_send = _apply_debounce(patterns, state, debounce_minutes)
    _debounce_skipped_log(len(patterns), len(to_send), debounce_minutes)
    return to_send


def _encode_payload(patterns: list[RecurrencePattern]) -> str | None:
    """序列化推送正文；失败时记日志并返回 None（与传输失败同口径）。"""
    payload = {
        "type": "recurrence_patterns",
        "total": len(patterns),
        "patterns": [p.model_dump(mode="json") for p in patterns],
    }
    try:
        return json.dumps(payload, ensure_ascii=False)
    except (TypeError, ValueError, OSError) as e:
        logger.warning("复发模式 webhook 通知失败（不影响主流程）: {err}", err=type(e).__name__)
        return None


def _push_and_record(
    to_send: list[RecurrencePattern],
    webhook_url: str,
    timeout: float,
    debounce_state_file: Path | None,
) -> list[RecurrencePattern]:
    """投递 + 成功后记录防抖时间戳；任一环节失败都返回空列表（不抛出）。"""
    content = _encode_payload(to_send)
    if content is None or not _post_payload(webhook_url, content, timeout):
        return []
    if debounce_state_file is not None:
        _mark_pushed(debounce_state_file, to_send)
    logger.info("复发模式 webhook 通知成功: {url}（{n} 个模式）", url=webhook_url, n=len(to_send))
    return to_send


def send_webhook_notification(
    patterns: list[RecurrencePattern],
    webhook_url: str,
    timeout: float = _WEBHOOK_TIMEOUT_SECONDS,
    debounce_state_file: Path | None = None,
    debounce_minutes: float = 60.0,
) -> list[RecurrencePattern]:
    """POST 复发模式列表到 webhook，返回**实际推送**的模式列表。

    - 防抖：`debounce_state_file` 非空且 `debounce_minutes > 0` 时，同一
      pattern_id 在窗口内只推一次（跨进程生效，状态落盘）；
    - 失败（传输/序列化）返回空列表且不抛出——但**不更新**防抖时间戳，
      下次运行仍会重试（通知失败不该吃掉后续告警机会）。
    """
    if not _is_valid_webhook(webhook_url):
        logger.warning("复发模式 webhook 地址缺失或非 http(s)：跳过推送")
        return []

    to_send = _select_to_send(patterns, debounce_state_file, debounce_minutes)
    if not to_send:
        return []
    return _push_and_record(to_send, webhook_url, timeout, debounce_state_file)


def notify_recurrences(
    patterns: list[RecurrencePattern],
    webhook_url: str | None = None,
    debounce_state_file: Path | None = None,
    debounce_minutes: float = 60.0,
) -> None:
    """通知入口：日志恒发；webhook_url 非空时追加推送（含本地防抖）。"""
    log_notification(patterns)
    if webhook_url:
        send_webhook_notification(
            patterns,
            webhook_url,
            debounce_state_file=debounce_state_file,
            debounce_minutes=debounce_minutes,
        )
