"""report命令 - 生成分析报告"""

from pathlib import Path
from typing import Any

import typer
from rich.console import Console
from rich.table import Table

from src.cache import CacheManager
from src.cli.config_entry import load_config_or_exit
from src.report import REPORT_FILE_EXTENSIONS, ReportFormat, ReportGenerator, parse_report_format

app = typer.Typer(help="生成分析报告")
console = Console()

# generate_single / generate_cluster 各自真正支持的格式。--format 过去只是被收下
# 就丢掉（文件名恒定 .md），现在必须在入口就判定支持与否：不支持的格式要么明确
# 拒绝，要么走到渲染层才抛英文 ValueError。
_SINGLE_FORMATS = (ReportFormat.MARKDOWN, ReportFormat.HTML, ReportFormat.JSON)
_CLUSTER_FORMATS = (ReportFormat.MARKDOWN, ReportFormat.JSON)

# 缓存记录里可能存在的分析产物字段名 == generate_single 的参数名
_ANALYSIS_FIELDS = (
    "segments",
    "labels",
    "root_causes",
    "violations",
    "code_change_analysis",
    "standard_matches",
    # #64：缓存里存了成因才能渲染"为什么这一节是空的"；老缓存没这个键 ⇒ None ⇒ 整节不出现
    "standards_match_mode",
    "conclusion_review",
    "delphi_review",
    "improvements",
)


def _resolve_format(value: str, allowed: tuple[ReportFormat, ...], command: str) -> ReportFormat:
    """解析 --format 并按命令支持面把关，不支持就直接退出。"""
    try:
        fmt = parse_report_format(value)
    except ValueError as e:
        raise typer.BadParameter(str(e)) from None
    if fmt == ReportFormat.PDF:
        raise typer.BadParameter(
            "pdf 未实现（项目无 PDF 依赖）；请用 --format html，浏览器可直接打印"
        )
    if fmt not in allowed:
        choices = ", ".join(f.value for f in allowed)
        raise typer.BadParameter(f"{command} 不支持 {fmt.value}，可选: {choices}")
    return fmt


def _analysis_kwargs(record: dict[str, Any]) -> dict[str, Any]:
    """把缓存记录里已有的分析产物全部传给渲染层（缺的键自然跳过）。"""
    return {key: record.get(key) for key in _ANALYSIS_FIELDS if record.get(key)}


def _has_analysis(record: dict[str, Any]) -> bool:
    """缓存记录是否含任何分析产物。

    缓存表只保存 TaskInfo 原始工单（fetch/pipeline 写的是 model_dump()），
    因此这条判据在当前的 report 命令下几乎恒为假——正因如此不能沉默成功。
    """
    return any(record.get(key) for key in ("labels", "root_causes", "violations", "improvements"))


def _warn_if_no_analysis(record: dict[str, Any], task_id: int) -> None:
    if not _has_analysis(record):
        console.print(
            f"[yellow]任务 {task_id} 缓存中只有原始工单，无分析结果："
            f"报告仅含基本信息。请先执行 analyze 命令，再用 report 渲染。[/yellow]"
        )


@app.command()
def generate(
    task_id: int | None = typer.Argument(None, help="任务ID"),
    cluster_id: int | None = typer.Option(None, "--cluster", "-c", help="聚类ID"),
    output: Path = typer.Option(Path("./output/"), "--output", "-o", help="输出目录"),
    format: str = typer.Option("markdown", "--format", "-f", help="输出格式: markdown/html/json"),
    config_path: Path | None = typer.Option(None, "--config", help="配置文件路径"),
) -> None:
    """生成分析报告"""
    # validate=False：只把缓存里已有的分析结果渲染成报告，全程不碰研发云，
    # 不该被 api 段的必填凭据检查拦下。
    config = load_config_or_exit(config_path, validate=False, console=console).get_config()

    cache_path = Path(config.cache.db_path)
    generator = ReportGenerator()

    with CacheManager(db_path=cache_path) as cache_manager:
        if task_id is not None:
            fmt = _resolve_format(format, _SINGLE_FORMATS, "单故障报告")
            console.print(f"[cyan]生成任务 {task_id} 的分析报告...[/cyan]")
            task_data = cache_manager.load_task(task_id)
            if not task_data:
                console.print(f"[red]任务 {task_id} 不在缓存中[/red]")
                console.print("[yellow]请先使用 fetch 命令获取任务数据[/yellow]")
                return
            _warn_if_no_analysis(task_data, task_id)
            report = generator.generate_single(
                task_data=task_data, format=fmt, **_analysis_kwargs(task_data)
            )
            output_path = _write_report(generator, output, f"task_{task_id}_report", report, fmt)
            console.print(f"[green]报告已生成: {output_path}[/green]")
        elif cluster_id is not None:
            fmt = _resolve_format(format, _CLUSTER_FORMATS, "聚类报告")
            console.print(f"[cyan]生成聚类 {cluster_id} 的分析报告...[/cyan]")
            all_tasks = cache_manager.get_all_tasks()
            cluster_tasks = [t for t in all_tasks if t.get("cluster_id") == cluster_id]
            if not cluster_tasks:
                console.print(f"[yellow]聚类 {cluster_id} 中没有任务[/yellow]")
                return
            from src.report.models import ClusterReport

            cluster_report = ClusterReport(
                cluster_id=cluster_id,
                task_count=len(cluster_tasks),
                labels=[],
                common_root_causes=[],
                summary="聚类分析报告",
                suggestions=["建议优化代码质量", "加强测试覆盖"],
            )
            report = generator.generate_cluster(cluster_report, format=fmt)
            output_path = _write_report(
                generator, output, f"cluster_{cluster_id}_report", report, fmt
            )
            console.print(f"[green]报告已生成: {output_path}[/green]")
        else:
            fmt = _resolve_format(format, _SINGLE_FORMATS, "单故障报告")
            console.print("[yellow]批量生成报告...[/yellow]")
            all_tasks = cache_manager.get_all_tasks()
            if not all_tasks:
                console.print("[yellow]缓存中没有任务数据[/yellow]")
                return
            output.mkdir(parents=True, exist_ok=True)
            skipped = 0
            for task in all_tasks:
                tid = task.get("task_id")
                if not tid:
                    continue
                if not _has_analysis(task):
                    skipped += 1
                _warn_if_no_analysis(task, int(tid))
                report = generator.generate_single(
                    task_data=task, format=fmt, **_analysis_kwargs(task)
                )
                _write_report(generator, output, f"task_{tid}_report", report, fmt)
            console.print(f"[green]已为 {len(all_tasks)} 个任务生成报告[/green]")
            if skipped:
                console.print(
                    f"[yellow]其中 {skipped} 个只有原始工单（报告无分析内容），"
                    f"请先执行 analyze 命令。[/yellow]"
                )


def _write_report(
    generator: ReportGenerator, output: Path, stem: str, content: str, fmt: ReportFormat
) -> Path:
    """按格式定后缀落盘（后缀由格式推导，不再硬编码 .md）。"""
    output_path = output / f"{stem}.{REPORT_FILE_EXTENSIONS[fmt]}"
    generator.save_report(content, output_path)
    return output_path


@app.command("list")
def list_reports(
    output: Path = typer.Option(Path("./output/"), "--output", "-o", help="输出目录"),
) -> None:
    """列出已生成的报告"""
    if not output.exists():
        console.print("[yellow]输出目录不存在[/yellow]")
        return

    # 只认本命令的命名（*_report.<后缀>）：output 目录里还有分析中间产物，
    # 全量 glob 会把它们当报告列出。
    report_files = sorted(
        path
        for pattern in ("*report*.md", "*report*.html", "*report*.json")
        for path in output.glob(pattern)
    )

    if not report_files:
        console.print("[yellow]没有找到报告文件[/yellow]")
        return

    table = Table(title="已生成的报告")
    table.add_column("文件名", style="cyan")
    table.add_column("大小", style="white")

    for f in report_files:
        size_kb = f.stat().st_size / 1024
        table.add_row(f.name, f"{size_kb:.1f} KB")

    console.print(table)
