"""recurrence 命令 — 复发模式检测与告警（#17）。

从缓存里拉全部任务，跑 RecurrenceDetector 聚出复发模式（出现 ≥2 次的相似簇），
落盘 JSON + 日志告警 + 可选 webhook 推送。

embedding 通道暂不接入：detect() 的向量相似度实现有 #38 记录的
"每对样本单独 asyncio.run 一次 embedding"问题，修复前 keyword Jaccard 是
唯一诚实可用的相似度（两阈值语义不可比，见 detector 模块 docstring）。
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import typer
from rich.console import Console
from rich.table import Table

from src.cache import CacheManager
from src.cli.config_entry import load_config_or_exit
from src.feedback.notifier import notify_recurrences
from src.feedback.recurrence_detector import RecurrenceDetector

app = typer.Typer(help="复发模式检测与告警")
console = Console()

_WEBHOOK_ENV = "RECURRENCE_WEBHOOK_URL"


@app.command()
def detect(
    threshold: float = typer.Option(0.7, "--threshold", "-t", help="相似度阈值（0-1）"),
    webhook_url: str | None = typer.Option(
        None,
        "--webhook-url",
        help="复发模式 webhook 推送地址；缺省读环境变量 RECURRENCE_WEBHOOK_URL",
    ),
    output: Path = typer.Option(Path("./output/"), "--output", "-o", help="输出目录"),
    config_path: Path | None = typer.Option(None, "--config", help="配置文件路径"),
) -> None:
    """检测缓存内任务的复发模式并告警（日志恒发 + 可选 webhook）。"""
    config = load_config_or_exit(config_path, validate=False, console=console).get_config()
    cache_path = Path(config.cache.db_path)

    with CacheManager(db_path=cache_path) as cache_manager:
        tasks: list[dict[str, Any]] = cache_manager.get_all_tasks()
    if not tasks:
        console.print("[yellow]缓存中没有任务数据，先执行 fetch[/yellow]")
        raise typer.Exit(1) from None

    detector = RecurrenceDetector(similarity_threshold=threshold)
    patterns = detector.detect(tasks)

    # 落盘（output 目录惯例：复用分析产物所在地，报告 list 的通配不认这个文件名）
    output.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    out_path = output / f"recurrence_patterns_{stamp}.json"
    out_path.write_text(
        json.dumps(
            {
                "detected_at": datetime.now(timezone.utc).isoformat(),
                "threshold": threshold,
                "scanned_tasks": len(tasks),
                "total": len(patterns),
                "patterns": [p.model_dump(mode="json") for p in patterns],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    # 展示
    table = Table(title=f"复发模式（阈值 {threshold}，扫描 {len(tasks)} 单）")
    table.add_column("模式", style="cyan")
    table.add_column("次数", justify="right")
    table.add_column("关联故障单")
    table.add_column("关键词")
    for p in patterns:
        table.add_row(
            p.name,
            str(p.occurrence_count),
            ",".join(p.task_ids[:8]),
            ",".join(p.keywords[:6]),
        )
    if patterns:
        console.print(table)
    else:
        console.print("[green]未发现复发模式（无 ≥2 次的相似簇）[/green]")
    console.print(f"[green]结果已落盘: {out_path}[/green]")

    # 通知：日志恒发；webhook 解析顺序 显式参数 > 环境变量
    effective_webhook = webhook_url or os.environ.get(_WEBHOOK_ENV)
    if effective_webhook:
        console.print(f"[cyan]推送 webhook: {effective_webhook}[/cyan]")
    notify_recurrences(patterns, effective_webhook)

    if patterns:
        raise typer.Exit(0) from None
