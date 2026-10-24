"""analyze命令 - 分析故障数据"""

from pathlib import Path
from typing import Any

import typer
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich.table import Table

from src.analyzer import AnalysisPipeline, PipelineConfig, PipelineResult
from src.cache import CacheManager
from src.cli.config_entry import load_config_or_exit
from src.config import ConfigManager
from src.report.models import ClusterReport

app = typer.Typer(help="分析故障数据")
console = Console()


def _segment_count(preprocessed: dict[str, Any]) -> str:
    """文本段数。"""
    return str(len(preprocessed.get("segments", [])))


def _top_labels(labels: list[dict[str, Any]]) -> str:
    """前 3 个标签名，逗号连接。"""
    return ", ".join(label.get("name", "") for label in labels[:3])


def _result_rows(result: PipelineResult) -> list[tuple[str, str]]:
    """能从结果里读出来的行（只列有内容的部分，顺序固定）。

    用"字段名 → 取值函数"的数据表替代 4 个 `if`，行的先后顺序与原来一致。
    """
    plan: list[tuple[str, Any, Any]] = [
        ("文本段数", result.preprocessed, _segment_count),
        ("标签", result.labels, _top_labels),
        ("根因数", result.root_causes, len),
        ("规范违规", result.violations, len),
    ]
    return [(name, str(fn(value))) for name, value, fn in plan if value]


def _result_table(result: PipelineResult) -> Table:
    """把单任务分析结果摘要成一张表。"""
    table = Table(title="分析结果")
    table.add_column("项目", style="cyan")
    table.add_column("值", style="white")
    for label, value in _result_rows(result):
        table.add_row(label, value)
    return table


def _single_report_path(output: Path, task_id: int) -> Path:
    """`--output` 有后缀当文件、否则当目录并拼 `task_<id>_report.md`。"""
    if output.suffix:
        return output
    output.mkdir(parents=True, exist_ok=True)
    return output / f"task_{task_id}_report.md"


@app.command("single")
def analyze_single(
    task_id: int = typer.Argument(..., help="任务ID"),
    output: Path | None = typer.Option(None, "--output", "-o", help="输出报告路径"),
    config_path: Path | None = typer.Option(None, "--config", "-c", help="配置文件路径"),
    use_llm: bool = typer.Option(True, "--llm/--no-llm", help="是否使用LLM分析"),
    use_cache: bool = typer.Option(True, "--cache/--no-cache", help="是否使用缓存"),
) -> None:
    """分析单个任务"""
    console.print(f"[cyan]分析任务 {task_id}...[/cyan]")

    config_manager = load_config_or_exit(config_path, console=console)

    pipeline_config = PipelineConfig(
        use_cache=use_cache,
        use_llm=use_llm,
        generate_report=True,
    )

    pipeline = AnalysisPipeline(config_manager, pipeline_config)

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        console=console,
    ) as progress:
        progress.add_task("正在分析...", total=None)
        result = _run_pipeline_coroutine(pipeline, "run_single", task_id)

    if result.error:
        console.print(f"[red]分析失败: {result.error}[/red]")
        raise typer.Exit(1) from None

    console.print("[green]分析完成![/green]")
    console.print(_result_table(result))

    if output:
        output_path = _single_report_path(output, task_id)
        output_path.write_text(result.report, encoding="utf-8")
        console.print(f"[green]报告已保存到: {output_path}[/green]")


def _excel_task_ids(excel: Path, console: Console) -> list[int] | None:
    """从 Excel 读故障单号。

    ⚠️ 三种结果必须能区分开，退出码不同：
    - 读取失败（文件不存在/内容非法）→ 打印红色错误并 **`None`**，调用方 `Exit(1)`
    - 读到但一条有效单号都没有 → 打印黄色提示并 **`[]`**，调用方**正常返回（退出码 0）**
    - 正常 → 非空列表
    把后两种合并成 `[]` 会让"Excel 里没有单号"从 exit 0 变成 exit 1。
    """
    from src.utils.excel_reader import read_task_ids_from_excel

    try:
        task_ids = read_task_ids_from_excel(excel)
    except (FileNotFoundError, ValueError) as e:
        console.print(f"[red]{e}[/red]")
        return None
    if not task_ids:
        console.print("[yellow]Excel 中未找到有效的故障单号[/yellow]")
        return []
    console.print(f"[cyan]从 Excel 读取到 {len(task_ids)} 个故障单号[/cyan]")
    return task_ids


@app.command("batch")
def analyze_batch(
    from_cache: bool = typer.Option(True, "--from-cache/--no-cache", help="从缓存读取"),
    cluster: bool = typer.Option(True, "--cluster/--no-cluster", help="是否进行聚类分析"),
    min_cluster_size: int = typer.Option(3, "--min-size", help="最小聚类大小"),
    output: Path | None = typer.Option(None, "--output", "-o", help="输出报告路径"),
    config_path: Path | None = typer.Option(None, "--config", "-c", help="配置文件路径"),
    excel: Path | None = typer.Option(
        None, "--excel", help="从 Excel 文件读取故障单号列表（替代缓存）"
    ),
) -> None:
    """批量分析缓存或 Excel 中的任务"""
    console.print("[cyan]批量分析任务...[/cyan]")

    # G16: 支持从 Excel 读取故障单号列表
    if excel is not None:
        task_ids = _excel_task_ids(excel, console)
        if task_ids is None:
            raise typer.Exit(1) from None
        if not task_ids:
            return
        config_manager = load_config_or_exit(config_path, console=console)
        _run_batch_analysis(
            task_ids=task_ids,
            cluster=cluster,
            from_cache=from_cache,
            config_manager=config_manager,
            output=output,
            console=console,
        )
        return

    config_manager = load_config_or_exit(config_path, console=console)
    task_ids = _cached_task_ids(config_manager)
    if not task_ids:
        console.print("[yellow]缓存中没有任务数据[/yellow]")
        console.print("[yellow]请先使用 fetch 命令获取任务数据[/yellow]")
        return

    console.print(f"[cyan]找到 {len(task_ids)} 个缓存任务[/cyan]")
    _run_batch_analysis(
        task_ids=task_ids,
        cluster=cluster,
        from_cache=from_cache,
        config_manager=config_manager,
        output=output,
        console=console,
    )


def _report_cluster_outcome(
    pipeline: AnalysisPipeline,
    task_ids: list[int],
    output: Path | None,
    console: Console,
) -> None:
    """跑聚类并把结果打到控制台（含可选落盘）。"""
    result = _run_pipeline_coroutine(pipeline, "run_clustering", task_ids)
    if "error" in result:
        console.print(f"[red]聚类分析失败: {result['error']}[/red]")
        return
    console.print("[green]聚类分析完成![/green]")
    console.print(f"  聚类数量: {result.get('cluster_count', 0)}")
    console.print(f"  噪声点: {result.get('noise_count', 0)}")
    if output:
        path = _save_cluster_report(output, result)
        console.print(f"[green]报告已保存到: {path}[/green]")


def _report_batch_outcome(
    pipeline: AnalysisPipeline,
    task_ids: list[int],
    output: Path | None,
    console: Console,
) -> None:
    """跑逐单批量分析并把结果打到控制台（含可选落盘）。"""
    results = _run_pipeline_coroutine(pipeline, "run_batch", task_ids)
    console.print(f"[green]批量分析完成! 共处理 {len(results)} 个任务[/green]")
    if not output:
        return
    paths = _save_task_reports(output, results)
    saved_dir = paths[0].parent if paths else output
    console.print(f"[green]{len(paths)} 份单故障报告已保存到: {saved_dir}[/green]")
    failed = len(results) - len(paths)
    if failed:
        console.print(f"[yellow]{failed} 个任务无报告内容（分析失败或未生成），已如实跳过[/yellow]")


def _run_batch_analysis(
    *,
    task_ids: list[int],
    cluster: bool,
    from_cache: bool,
    config_manager: ConfigManager,
    output: Path | None,
    console: Console,
) -> None:
    """执行批量分析（缓存或 Excel 来源共用）。"""
    pipeline_config = PipelineConfig(
        use_cache=from_cache,
        use_llm=True,
        generate_report=True,
    )

    pipeline = AnalysisPipeline(config_manager, pipeline_config)

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        console=console,
    ) as progress:
        progress.add_task("正在批量分析...", total=None)
        if cluster:
            _report_cluster_outcome(pipeline, task_ids, output, console)
        else:
            _report_batch_outcome(pipeline, task_ids, output, console)


def _report_target_dir(output: Path) -> Path:
    """`--output` 带后缀当文件、否则当目录（沿用本命令既有约定）。"""
    target = output.parent if output.suffix else output
    target.mkdir(parents=True, exist_ok=True)
    return target


def _save_task_reports(output: Path, results: list[PipelineResult]) -> list[Path]:
    """把 pipeline 已生成的单故障报告落盘。

    此前 `analyze batch --output` 写的是占位文本
    （`# 批量分析报告\\n\\n共分析 N 个任务`），真实报告一个字都没出去。
    内容为 markdown，故文件名一律 .md：给成 x.html 只当目录用，不再产出
    "扩展名与内容不符"的文件。
    """
    target = output if not output.suffix else output.parent
    target.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    for res in results:
        if not res.report:
            continue
        path = target / f"task_{res.task_id}_report.md"
        path.write_text(res.report, encoding="utf-8")
        paths.append(path)
    return paths


def _cluster_members(tasks: list[dict[str, Any]]) -> dict[int, list[dict[str, Any]]]:
    """按 `cluster_id` 分组（缺省 -1 = 噪声）。"""
    members_by_cluster: dict[int, list[dict[str, Any]]] = {}
    for task in tasks:
        members_by_cluster.setdefault(int(task.get("cluster_id", -1)), []).append(task)
    return members_by_cluster


def _cluster_summary_text(cid: int, members: list[dict[str, Any]]) -> str:
    """一簇的摘要：噪声点给固定文案，普通簇列前 10 单的标题/单号。"""
    if cid == -1:
        return "噪声点：未归入任何簇，建议逐单单独复盘"
    return "、".join(str(m.get("title") or m.get("task_id")) for m in members[:10])


def _to_cluster_report(
    cid: int,
    members: list[dict[str, Any]],
    labels: dict[Any, Any],
) -> ClusterReport:
    """一簇 → `ClusterReport`。"""
    label = labels.get(cid) or labels.get(str(cid))
    return ClusterReport(
        cluster_id=cid,
        task_count=len(members),
        labels=[{"name": str(label)}] if label else [],
        common_root_causes=[],
        summary=_cluster_summary_text(cid, members),
        suggestions=[],
        tasks=[{"task_id": m.get("task_id"), "title": m.get("title", "")} for m in members],
    )


def _overall_summary(cluster_result: dict[str, Any], total_found: int, cluster_count: int) -> str:
    """整批的一句话总述。"""
    noise_count = int(cluster_result.get("noise_count") or 0)
    requested = cluster_result.get("total_requested", total_found)
    mode = cluster_result.get("clustering_mode", "unknown")
    return (
        f"参与聚类 {total_found} 单（请求 {requested}），"
        f"形成 {cluster_count} 个簇，噪声点 {noise_count} 单；"
        f"聚类模式: {mode}"
    )


def _cluster_report_path(output: Path) -> Path:
    """报告落盘路径：给了带后缀的文件名就用它，否则默认 `batch_analysis_report.md`。"""
    name = output.name if output.suffix else "batch_analysis_report.md"
    path = _report_target_dir(output) / name
    return path if path.suffix else path.with_suffix(".md")


def _as_int(value: Any, default: int = 0) -> int:
    """`int(value)`；值为 None/空串/0 时用默认值（沿用 `int(x or default)` 的语义）。"""
    return int(value or default)


def _cluster_metrics(cluster_result: dict[str, Any], tasks: list[dict[str, Any]]) -> dict[str, Any]:
    """取出聚类结果的关键字段（`total_found` 缺省回落到实际任务数）。"""
    return {
        "labels": cluster_result.get("cluster_labels") or {},
        "total_found": _as_int(cluster_result.get("total_found"), len(tasks)),
        "cluster_count": _as_int(cluster_result.get("cluster_count")),
        "noise_count": _as_int(cluster_result.get("noise_count")),
    }


def _save_cluster_report(output: Path, cluster_result: dict[str, Any]) -> Path:
    """聚类结果 → BatchReport → 真实 markdown（替换原先的占位假报告）。"""
    from src.report import ReportGenerator
    from src.report.models import BatchReport

    tasks = cluster_result.get("tasks") or []
    metrics = _cluster_metrics(cluster_result, tasks)
    total_found = metrics["total_found"]
    cluster_count = metrics["cluster_count"]
    noise_count = metrics["noise_count"]

    members_by_cluster = _cluster_members(tasks)
    cluster_reports = [
        _to_cluster_report(cid, members_by_cluster[cid], metrics["labels"])
        for cid in sorted(members_by_cluster)
    ]

    report = BatchReport(
        total_tasks=total_found,
        cluster_count=cluster_count,
        cluster_reports=cluster_reports,
        overall_summary=_overall_summary(cluster_result, total_found, cluster_count),
        recommendations=(
            [f"{noise_count} 个噪声点未归簇，建议人工确认是否需要新建类别"] if noise_count else []
        ),
    )

    content = ReportGenerator().generate_batch(report)
    path = _cluster_report_path(output)
    path.write_text(content, encoding="utf-8")
    return path


def _cached_task_ids(config_manager: ConfigManager) -> list[int]:
    """读缓存里的全部任务单号（缓存为空返回空列表）。"""
    config = config_manager.get_config()
    with CacheManager(db_path=Path(config.cache.db_path)) as cache_manager:
        all_tasks = cache_manager.get_all_tasks()
    return [task["task_id"] for task in all_tasks]


def _run_pipeline_coroutine(
    pipeline: AnalysisPipeline,
    method: str,
    payload: Any,
) -> Any:
    """跑一个 pipeline 协程，**无论成败都 close**。

    原先这段在每处各写一遍 `try/finally` + 临时 `async def`；收口到这里后
    `close()` 的时机与旧实现完全一致（同一个 `asyncio.run` 内、异常照常上抛）。
    """
    import asyncio

    async def _run() -> Any:
        try:
            return await getattr(pipeline, method)(payload)
        finally:
            await pipeline.close()

    return asyncio.run(_run())


def _clusters_by_task(tasks: list[dict[str, Any]]) -> dict[int, list[int]]:
    """`cluster_id → [task_id, ...]`（无 cluster_id 归 -1）。"""
    by_cluster: dict[int, list[int]] = {}
    for task in tasks:
        by_cluster.setdefault(task.get("cluster_id", -1), []).append(task["task_id"])
    return by_cluster


def _cluster_distribution_table(by_cluster: dict[int, list[int]]) -> Table:
    """聚类分布表（按 cluster_id 升序）。"""
    table = Table(title="聚类分布")
    table.add_column("聚类ID", style="cyan")
    table.add_column("任务数量", style="white")
    for cid, tids in sorted(by_cluster.items()):
        table.add_row(str(cid), str(len(tids)))
    return table


def _cluster_report_lines(
    task_count: int,
    result: dict[str, Any],
    by_cluster: dict[int, list[int]],
) -> list[str]:
    """手写版聚类报告内容（与 `_save_cluster_report` 的富文本报告并存）。"""
    lines = [
        "# 聚类分析报告\n\n",
        f"任务总数: {task_count}\n",
        f"聚类数量: {result.get('cluster_count', 0)}\n",
        f"噪声点: {result.get('noise_count', 0)}\n\n",
        "## 聚类详情\n\n",
    ]
    titles = {t.get("task_id"): t.get("title", "") for t in result.get("tasks", [])}
    for cluster_id in sorted(by_cluster):
        tids = by_cluster[cluster_id]
        label = f"聚类 {cluster_id}" if cluster_id != -1 else "噪声点"
        lines.append(f"### {label} ({len(tids)} 个任务)\n\n")
        lines.extend(f"- **{tid}**: {titles.get(tid, '')}\n" for tid in tids)
        lines.append("\n")
    return lines


def _output_file(output: Path, default_name: str) -> Path:
    """`--output` 带后缀当文件用，否则当目录并拼上默认文件名。"""
    if output.suffix:
        return output
    output.mkdir(parents=True, exist_ok=True)
    return output / default_name


@app.command("clusters")
def analyze_clusters(
    output: Path | None = typer.Option(None, "--output", "-o", help="输出报告路径"),
    config_path: Path | None = typer.Option(None, "--config", "-c", help="配置文件路径"),
) -> None:
    """对缓存中的任务进行聚类分析"""
    console.print("[cyan]聚类分析...[/cyan]")

    config_manager = load_config_or_exit(config_path, console=console)
    task_ids = _cached_task_ids(config_manager)
    if not task_ids:
        console.print("[yellow]缓存中没有任务数据[/yellow]")
        return

    pipeline = AnalysisPipeline(config_manager, PipelineConfig(use_cache=True, use_llm=False))
    result = _run_pipeline_coroutine(pipeline, "run_clustering", task_ids)

    by_cluster: dict[int, list[int]] = {}
    if "error" in result:
        console.print(f"[red]聚类分析失败: {result['error']}[/red]")
    else:
        console.print("[green]聚类分析完成![/green]")
        console.print(f"  任务总数: {len(task_ids)}")
        console.print(f"  聚类数量: {result.get('cluster_count', 0)}")
        console.print(f"  噪声点: {result.get('noise_count', 0)}")
        by_cluster = _clusters_by_task(result.get("tasks", []))
        console.print(_cluster_distribution_table(by_cluster))

    if output:
        output_path = _output_file(output, "cluster_analysis_report.md")
        lines = _cluster_report_lines(len(task_ids), result, by_cluster)
        output_path.write_text("".join(lines), encoding="utf-8")
        console.print(f"[green]报告已保存到: {output_path}[/green]")
