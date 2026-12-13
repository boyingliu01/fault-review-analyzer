"""recurrence 命令 — 复发模式检测与告警（#17）。

从缓存里拉全部任务，跑 RecurrenceDetector 聚出复发模式（出现 ≥2 次的相似簇），
落盘 JSON + 日志告警 + 可选 webhook 推送。

**退出码语义**（供 CI/脚本区分状态）：
- 0 = 检出到复发模式；
- 2 = 正常执行完毕但未检出（不是错误）；
- 1 = 缓存空 / 配置问题（真错误）。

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

#: 退出码（与模块 docstring 同源）
EXIT_PATTERNS_FOUND = 0
EXIT_NONE_FOUND = 2
EXIT_ERROR = 1


def _validate_threshold(value: float) -> float:
    if not 0.0 <= value <= 1.0:
        raise typer.BadParameter(f"相似度阈值必须在 0-1 之间，收到 {value}")
    return value


def _load_tasks(cache_path: Path) -> list[dict[str, Any]]:
    """读缓存里的全部任务；为空则 exit(EXIT_ERROR)。"""
    with CacheManager(db_path=cache_path) as cache_manager:
        tasks: list[dict[str, Any]] = cache_manager.get_all_tasks()
    if not tasks:
        console.print("[yellow]缓存中没有任务数据，先执行 fetch[/yellow]")
        raise typer.Exit(EXIT_ERROR) from None
    return tasks


def _write_patterns(
    output: Path,
    patterns: list[Any],
    *,
    threshold: float,
    scanned: int,
    detected_at: datetime,
) -> Path:
    """把复发模式落盘，返回产物路径。"""
    # 落盘（output 目录惯例：复用分析产物所在地，报告 list 的通配不认这个文件名）
    output.mkdir(parents=True, exist_ok=True)
    out_path = output / f"recurrence_patterns_{detected_at.strftime('%Y%m%d_%H%M%S')}.json"
    out_path.write_text(
        json.dumps(
            {
                "detected_at": detected_at.isoformat(),
                "threshold": threshold,
                "scanned_tasks": scanned,
                "total": len(patterns),
                "patterns": [p.model_dump(mode="json") for p in patterns],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return out_path


def _print_patterns(patterns: list[Any], *, threshold: float, scanned: int) -> None:
    """打印复发模式表格；无模式时打印绿色"未发现"。"""
    if not patterns:
        console.print("[green]未发现复发模式（无 ≥2 次的相似簇）[/green]")
        return
    table = Table(title=f"复发模式（阈值 {threshold}，扫描 {scanned} 单）")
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
    console.print(table)


def _notify(
    patterns: list[Any],
    output: Path,
    webhook_url: str | None,
    debounce_minutes: float,
) -> None:
    """通知：日志恒发；webhook 解析顺序 显式参数 > 环境变量。

    防抖状态放 output 目录（`.recurrence_webhook_state.json`，同一次部署的
    反复运行共享窗口），gitignore 由 output/ 整树规则覆盖。
    """
    effective_webhook = webhook_url or os.environ.get(_WEBHOOK_ENV)
    if not effective_webhook:
        notify_recurrences(patterns)
        return
    console.print(f"[cyan]推送 webhook: {effective_webhook}[/cyan]")
    notify_recurrences(
        patterns,
        effective_webhook,
        debounce_state_file=output / ".recurrence_webhook_state.json",
        debounce_minutes=debounce_minutes,
    )


@app.command()
def detect(
    threshold: float = typer.Option(
        0.7,
        "--threshold",
        "-t",
        help="相似度阈值（0-1）",
        callback=_validate_threshold,
    ),
    webhook_url: str | None = typer.Option(
        None,
        "--webhook-url",
        help="复发模式 webhook 推送地址；缺省读环境变量 RECURRENCE_WEBHOOK_URL",
    ),
    debounce_minutes: float = typer.Option(
        60.0,
        "--debounce-minutes",
        help="webhook 本地防抖窗口（分钟）：同一 pattern_id 窗口内只推一次；0=关闭",
        min=0.0,
    ),
    exit_zero_on_no_patterns: bool = typer.Option(
        False,
        "--exit-zero-on-no-patterns",
        help="未检出复发模式时也以 0 退出（CI 流水线里不想让'无复发'被当失败时用）；"
        "默认未检出 exit 2（区分语义）",
    ),
    output: Path = typer.Option(Path("./output/"), "--output", "-o", help="输出目录"),
    config_path: Path | None = typer.Option(None, "--config", help="配置文件路径"),
) -> None:
    """检测缓存内任务的复发模式并告警（日志恒发 + 可选 webhook）。"""
    config = load_config_or_exit(config_path, validate=False, console=console).get_config()
    tasks = _load_tasks(Path(config.cache.db_path))

    patterns = RecurrenceDetector(similarity_threshold=threshold).detect(tasks)

    detected_at = datetime.now(timezone.utc)
    out_path = _write_patterns(
        output,
        patterns,
        threshold=threshold,
        scanned=len(tasks),
        detected_at=detected_at,
    )
    _print_patterns(patterns, threshold=threshold, scanned=len(tasks))
    console.print(f"[green]结果已落盘: {out_path}[/green]")

    _notify(patterns, output, webhook_url, debounce_minutes)

    # 退出码语义见模块 docstring：0=检出 / 2=未检出（非错误，--exit-zero-on-no-patterns
    # 时也退 0，照顾把非零当失败的 CI 默认行为）
    if not patterns and not exit_zero_on_no_patterns:
        raise typer.Exit(EXIT_NONE_FOUND) from None
