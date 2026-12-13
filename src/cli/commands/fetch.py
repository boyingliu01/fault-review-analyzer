"""fetch命令 - 获取故障数据"""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import typer
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich.table import Table

from src.api import APIClient
from src.cache import CacheManager
from src.cli.config_entry import load_config_or_exit

app = typer.Typer(help="获取故障数据")
console = Console()


@app.command("single")
def fetch_single(
    task_id: int = typer.Argument(..., help="任务ID"),
    force: bool = typer.Option(False, "--force", "-f", help="强制刷新缓存"),
    config_path: Path | None = typer.Option(None, "--config", "-c", help="配置文件路径"),
) -> None:
    """获取单个任务数据"""
    config = load_config_or_exit(config_path, console=console).get_config()

    cache_path = Path(config.cache.db_path)
    cache_path.parent.mkdir(parents=True, exist_ok=True)

    with CacheManager(db_path=cache_path, ttl=config.cache.ttl) as cache_manager:
        if not force:
            cached = cache_manager.get_task(task_id)
            if cached:
                console.print(f"[green]从缓存加载任务 {task_id}[/green]")
                return

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            console=console,
        ) as progress:
            progress.add_task(f"正在获取任务 {task_id}...", total=None)

            async def _fetch() -> Any:
                async with APIClient(
                    base_url=config.api.base_url,
                    token=config.api.api_key,
                    timeout=config.api.timeout,
                    retry=config.api.retry,
                ) as client:
                    return await client.get_full_task(task_id)

            import asyncio

            task = asyncio.run(_fetch())

            if task:
                cache_manager.save_task(task_id, task.model_dump(mode="json"))
                console.print(f"[green]成功获取并缓存任务 {task_id}[/green]")
            else:
                console.print(f"[red]获取任务 {task_id} 失败[/red]")


@dataclass
class _FetchStats:
    """一次批量获取的计数（供末尾汇总打印）。"""

    success: int = 0
    fail: int = 0
    skip: int = 0


def _parse_task_ids(raw: str) -> list[int] | None:
    """解析逗号分隔的任务 ID；格式非法时打印提示并返回 None。"""
    if not raw:
        return []
    try:
        return [int(tid.strip()) for tid in raw.split(",") if tid.strip()]
    except ValueError:
        console.print("[red]任务ID格式无效，请使用逗号分隔的数字列表[/red]")
        return None


def _resolve_task_ids(task_ids: str, query: str) -> list[int] | None:
    """把 --task-ids / --query 归一成要抓的 ID 列表；无法继续时返回 None。"""
    task_id_list = _parse_task_ids(task_ids)
    if task_id_list is None:
        return None
    if query:
        console.print(f"[cyan]使用查询条件: {query}[/cyan]")
        console.print("[yellow]API批量查询需要后端支持，当前仅支持task_ids模式[/yellow]")
        if not task_id_list:
            console.print("[yellow]没有指定任务ID，请使用 --task-ids 参数指定[/yellow]")
            return None
    if not task_id_list:
        console.print("[yellow]请指定任务ID列表，使用 --task-ids 参数[/yellow]")
        return None
    return task_id_list


async def _fetch_one(
    client: APIClient, cache_manager: CacheManager, task_id: int, force: bool, stats: _FetchStats
) -> None:
    """抓取单个任务：命中缓存即跳过，否则调 API 并回写缓存。"""
    if not force and cache_manager.get_task(task_id):
        console.print(f"  任务 {task_id}: [yellow]跳过（已在缓存中）[/yellow]")
        stats.skip += 1
        return
    try:
        task = await client.get_full_task(task_id)
    except Exception as e:
        console.print(f"  任务 {task_id}: [red]失败 ({e})[/red]")
        stats.fail += 1
        return
    if not task:
        console.print(f"  任务 {task_id}: [red]失败（未找到）[/red]")
        stats.fail += 1
        return
    cache_manager.save_task(task_id, task.model_dump(mode="json"))
    console.print(f"  任务 {task_id}: [green]成功[/green]")
    stats.success += 1


def _run_batch(config: Any, task_id_list: list[int], force: bool, stats: _FetchStats) -> None:
    """在缓存会话内跑一遍异步抓取。"""
    cache_path = Path(config.cache.db_path)
    cache_path.parent.mkdir(parents=True, exist_ok=True)

    import asyncio

    with CacheManager(db_path=cache_path, ttl=config.cache.ttl) as cache_manager:

        async def fetch_tasks() -> None:
            async with APIClient(
                base_url=config.api.base_url,
                token=config.api.api_key,
                timeout=config.api.timeout,
                retry=config.api.retry,
            ) as client:
                for task_id in task_id_list:
                    await _fetch_one(client, cache_manager, task_id, force, stats)

        asyncio.run(fetch_tasks())


@app.command("batch")
def fetch_batch(
    task_ids: str = typer.Option("", "--task-ids", "-t", help="任务ID列表，逗号分隔"),
    query: str = typer.Option("", "--query", "-q", help="查询条件"),
    limit: int = typer.Option(100, "--limit", "-l", help="最大获取数量"),
    force: bool = typer.Option(False, "--force", "-f", help="强制刷新缓存"),
    config_path: Path | None = typer.Option(None, "--config", "-c", help="配置文件路径"),
) -> None:
    """批量获取任务数据"""
    config = load_config_or_exit(config_path, console=console).get_config()

    task_id_list = _resolve_task_ids(task_ids, query)
    if task_id_list is None:
        return

    console.print(f"[cyan]准备获取 {len(task_id_list)} 个任务...[/cyan]")

    stats = _FetchStats()
    _run_batch(config, task_id_list, force, stats)

    console.print("\n[bold]获取完成:[/bold]")
    console.print(f"  成功: {stats.success}")
    console.print(f"  跳过: {stats.skip}")
    console.print(f"  失败: {stats.fail}")


@app.command("status")
def cache_status(
    task_id: int | None = typer.Argument(None, help="任务ID"),
    config_path: Path | None = typer.Option(None, "--config", "-c", help="配置文件路径"),
) -> None:
    """查看缓存状态"""
    # validate=False：stats/list 只读本地缓存，不需要内部平台凭据
    # （与 cache 子命令同口径），否则查缓存会被 api 段的必填检查拦下。
    config = load_config_or_exit(config_path, validate=False, console=console).get_config()

    cache_path = Path(config.cache.db_path)

    with CacheManager(db_path=cache_path) as cache_manager:
        if task_id:
            status = cache_manager.get_status(task_id)
            console.print(f"任务 {task_id} 缓存状态: [bold]{status.value}[/bold]")
        else:
            stats = cache_manager.get_stats()
            console.print("[bold]缓存统计:[/bold]")
            console.print(f"  总条目: {stats['total_entries']}")
            console.print(f"  有效条目: {stats['valid_entries']}")
            console.print(f"  过期条目: {stats['expired_entries']}")


@app.command("list")
def cache_list(
    limit: int = typer.Option(20, "--limit", "-n", help="显示数量"),
    config_path: Path | None = typer.Option(None, "--config", "-c", help="配置文件路径"),
) -> None:
    """列出缓存中的任务"""
    # validate=False：stats/list 只读本地缓存，不需要内部平台凭据
    # （与 cache 子命令同口径），否则查缓存会被 api 段的必填检查拦下。
    config = load_config_or_exit(config_path, validate=False, console=console).get_config()

    cache_path = Path(config.cache.db_path)
    with CacheManager(db_path=cache_path) as cache_manager:
        all_tasks = cache_manager.get_all_tasks()

    if not all_tasks:
        console.print("[yellow]缓存中没有任务[/yellow]")
        return

    table = Table(title=f"缓存任务 (共 {len(all_tasks)} 个)")
    table.add_column("Task ID", style="cyan")
    table.add_column("标题", style="white")
    table.add_column("状态", style="yellow")

    for task in all_tasks[:limit]:
        table.add_row(
            str(task.get("task_id", "")),
            task.get("title", "")[:40],
            task.get("status", ""),
        )

    console.print(table)

    if len(all_tasks) > limit:
        console.print(f"[dim]还有 {len(all_tasks) - limit} 个任务未显示[/dim]")
