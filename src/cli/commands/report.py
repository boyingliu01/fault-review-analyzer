"""report命令 - 生成分析报告"""

from pathlib import Path
from typing import Any

import typer
from rich.console import Console
from rich.table import Table

from src.cache import CacheManager
from src.cli.config_entry import load_config_or_exit
from src.report import REPORT_FILE_EXTENSIONS, ReportFormat, ReportGenerator, parse_report_format
from src.report.single_render import (
    ANALYSIS_FIELDS as _ANALYSIS_FIELDS,
)
from src.report.single_render import (
    ANALYSIS_SUBSTANCE_FIELDS as _ANALYSIS_SUBSTANCE_FIELDS,
)
from src.report.single_render import (
    analysis_kwargs as _analysis_kwargs,
)
from src.report.single_render import (
    has_analysis as _has_analysis,
)
from src.report.single_render import (
    render_single_excel,
    render_single_report,
)
from src.report.single_render import (
    single_stem as _single_stem,
)

app = typer.Typer(help="生成分析报告")
console = Console()

# 供老测试运行时 import（tests/report/test_output_surface.py::TestAnalysisFieldAlignment
# 取 _ANALYSIS_FIELDS 与 _ANALYSIS_SUBSTANCE_FIELDS 比对子集关系）；渲染链本体已上移
# src/report/single_render.py（#18b：CLI 与 UI 同源）。
__all__ = [
    "app",
    "generate",
    "list_reports",
    "_ANALYSIS_FIELDS",
    "_ANALYSIS_SUBSTANCE_FIELDS",
]

# generate_single / generate_cluster 各自真正支持的格式。--format 过去只是被收下
# 就丢掉（文件名恒定 .md），现在必须在入口就判定支持与否：不支持的格式要么明确
# 拒绝，要么走到渲染层才抛英文 ValueError。
# EXCEL 走 `ReportGenerator.generate()` 那条二进制链（见 single_render.render_single_excel）：
# 它此前是"实现了却没人调得到"——`parse_report_format` 能解析、`generate()` 有分支，
# 唯独这里被排除，而 FUNCTIONAL_GAP_ANALYSIS 已宣称它可用。
_SINGLE_FORMATS = (
    ReportFormat.MARKDOWN,
    ReportFormat.HTML,
    ReportFormat.JSON,
    ReportFormat.EXCEL,
)
_CLUSTER_FORMATS = (ReportFormat.MARKDOWN, ReportFormat.JSON)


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


# _analysis_kwargs / _has_analysis / _single_stem 已上移 src/report/single_render.py
# （#18b：CLI 与 UI 同源渲染链），此处按原私有名导入别名，老测试 import 不破。


def _warn_if_no_analysis(analysis: dict[str, Any], task_id: int) -> None:
    if not _has_analysis(analysis):
        console.print(
            f"[yellow]任务 {task_id} 无分析产物（analyze 的产物落库 analysis 表，"
            f"此记录没有分析结果——尚未执行 analyze，或产物已过期/被失效）："
            f"报告仅含基本信息（已另名落盘，不覆盖已有产物）。"
            f"请先执行 `analyze single {task_id}`。[/yellow]"
        )


def _generate_single_task(
    cache_manager: CacheManager,
    generator: ReportGenerator,
    output: Path,
    task_id: int,
    fmt: ReportFormat,
) -> None:
    """单任务分支：渲染单故障报告；无分析内容时仍落盘但 exit 1。"""
    console.print(f"[cyan]生成任务 {task_id} 的分析报告...[/cyan]")
    if fmt is ReportFormat.EXCEL:
        _run_single_excel(cache_manager, generator, output, task_id)
        return
    # #18b：渲染走 src/report/single_render.py 共享链（与 UI 报告下载同源，
    # 字节级一致是同源的结构性结果，不是靠两边对齐实现）
    try:
        report, analysis = render_single_report(cache_manager, task_id, fmt)
    except LookupError:
        console.print(f"[red]任务 {task_id} 不在缓存中[/red]")
        console.print("[yellow]请先使用 fetch 命令获取任务数据[/yellow]")
        return
    _warn_if_no_analysis(analysis, task_id)
    stem = _single_stem(analysis, task_id)
    output_path = _write_report(generator, output, stem, report, fmt)
    if not _has_analysis(analysis):
        # 空壳报告不是"成功交付一份复盘报告"。exit 0 让脚本与 CI 看不出区别，
        # 而这份文件的名字曾经和 analyze 的产物同名——覆盖过一次就再没人发现。
        # 注意顺序：失败路径**不打印**绿色成功行，避免"先报成功再报失败"的认知混淆。
        console.print(f"[yellow]已落盘基本信息版（exit 1，不作为成功交付）: {output_path}[/yellow]")
        raise typer.Exit(1) from None
    console.print(f"[green]报告已生成: {output_path}[/green]")


def _generate_cluster(
    cache_manager: CacheManager,
    generator: ReportGenerator,
    output: Path,
    cluster_id: int,
    fmt: ReportFormat,
) -> None:
    """单聚类分支：渲染聚类报告；聚类内无任务时直接返回。"""
    from src.report.models import ClusterReport

    console.print(f"[cyan]生成聚类 {cluster_id} 的分析报告...[/cyan]")
    all_tasks = cache_manager.get_all_tasks()
    cluster_tasks = [t for t in all_tasks if t.get("cluster_id") == cluster_id]
    if not cluster_tasks:
        console.print(f"[yellow]聚类 {cluster_id} 中没有任务[/yellow]")
        return
    cluster_report = ClusterReport(
        cluster_id=cluster_id,
        task_count=len(cluster_tasks),
        labels=[],
        common_root_causes=[],
        summary="聚类分析报告",
        suggestions=["建议优化代码质量", "加强测试覆盖"],
    )
    report = generator.generate_cluster(cluster_report, format=fmt)
    output_path = _write_report(generator, output, f"cluster_{cluster_id}_report", report, fmt)
    console.print(f"[green]报告已生成: {output_path}[/green]")


def _report_batch_shortfall(no_analysis_ids: list[int], allow_partial: bool) -> None:
    """批量结果里存在"只有原始工单"的任务时的收尾：警告或 Exit(1)。

    默认严格模式——批量里混有无分析单必须非零退出，否则 CI/脚本无法识别批量
    产物里的空壳报告。`--allow-partial` 提供宽松出口，但宽松仍是显式选择。
    """
    if not no_analysis_ids:
        return
    where = ", ".join(str(i) for i in no_analysis_ids)
    if allow_partial:
        console.print(
            f"[yellow]宽松模式（--allow-partial）：其中 {len(no_analysis_ids)} 个"
            f"只有原始工单（已另名落盘为 *_basic_report）：{where}。"
            f"请尽快执行 analyze 命令补分析。[/yellow]"
        )
        return
    console.print(
        f"[yellow]其中 {len(no_analysis_ids)} 个只有原始工单"
        f"（已另名落盘为 *_basic_report，报告无分析内容）：{where}。"
        f"请先执行 analyze 命令；"
        f"如需容忍部分失败请加 --allow-partial。[/yellow]"
    )
    raise typer.Exit(1) from None


def _generate_batch_one(
    cache_manager: CacheManager,
    generator: ReportGenerator,
    output: Path,
    task: dict[str, Any],
    fmt: ReportFormat,
    shortfall: list[int],
) -> None:
    """批量里的单任务渲染；task 无 task_id 时跳过，无分析内容时登记进 `shortfall`。"""
    tid = task.get("task_id")
    if not tid:
        return
    analysis = cache_manager.load_analysis(int(tid)) or {}
    if not _has_analysis(analysis):
        shortfall.append(int(tid))
    _warn_if_no_analysis(analysis, int(tid))
    report = generator.generate_single(task_data=task, format=fmt, **_analysis_kwargs(analysis))
    _write_report(generator, output, _single_stem(analysis, int(tid)), report, fmt)


def _generate_batch(
    cache_manager: CacheManager,
    generator: ReportGenerator,
    output: Path,
    fmt: ReportFormat,
    allow_partial: bool,
) -> None:
    """批量分支：为缓存里全部任务生成报告，收尾按严格/宽松模式决定退出码。"""
    console.print("[yellow]批量生成报告...[/yellow]")
    all_tasks = cache_manager.get_all_tasks()
    if not all_tasks:
        console.print("[yellow]缓存中没有任务数据[/yellow]")
        return
    output.mkdir(parents=True, exist_ok=True)
    shortfall: list[int] = []
    for task in all_tasks:
        _generate_batch_one(cache_manager, generator, output, task, fmt, shortfall)
    console.print(f"[green]已为 {len(all_tasks)} 个任务生成报告[/green]")
    _report_batch_shortfall(shortfall, allow_partial)


@app.command()
def generate(
    task_id: int | None = typer.Argument(None, help="任务ID"),
    cluster_id: int | None = typer.Option(None, "--cluster", "-c", help="聚类ID"),
    output: Path = typer.Option(Path("./output/"), "--output", "-o", help="输出目录"),
    format: str = typer.Option("markdown", "--format", "-f", help="输出格式: markdown/html/json"),
    config_path: Path | None = typer.Option(None, "--config", help="配置文件路径"),
    allow_partial: bool = typer.Option(
        False,
        "--allow-partial",
        help="批量生成时容忍部分任务无分析产物（仍逐单警告，但整体 exit 0）；"
        "默认严格模式：任一任务无分析产物即 exit 1（未知即红）",
    ),
) -> None:
    """生成分析报告"""
    # validate=False：只把缓存里已有的分析结果渲染成报告，全程不碰内部平台，
    # 不该被 api 段的必填凭据检查拦下。
    config = load_config_or_exit(config_path, validate=False, console=console).get_config()

    cache_path = Path(config.cache.db_path)
    generator = ReportGenerator()

    with CacheManager(db_path=cache_path) as cache_manager:
        if task_id is not None:
            fmt = _resolve_format(format, _SINGLE_FORMATS, "单故障报告")
            _generate_single_task(cache_manager, generator, output, task_id, fmt)
        elif cluster_id is not None:
            fmt = _resolve_format(format, _CLUSTER_FORMATS, "聚类报告")
            _generate_cluster(cache_manager, generator, output, cluster_id, fmt)
        else:
            fmt = _resolve_format(format, _SINGLE_FORMATS, "单故障报告")
            _generate_batch(cache_manager, generator, output, fmt, allow_partial)


#: `list_reports` 认的报告文件 glob（只认本命令的 `*report*` 命名）。
_REPORT_GLOBS = ("*report*.md", "*report*.html", "*report*.json")


def _collect_report_files(output: Path) -> list[Path]:
    """搜集 output 目录下的报告文件（按路径排序）。"""
    return sorted(path for pattern in _REPORT_GLOBS for path in output.glob(pattern))


def _write_report(
    generator: ReportGenerator, output: Path, stem: str, content: str, fmt: ReportFormat
) -> Path:
    """按格式定后缀落盘（后缀由格式推导，不再硬编码 .md）。"""
    output_path = output / f"{stem}.{REPORT_FILE_EXTENSIONS[fmt]}"
    generator.save_report(content, output_path)
    return output_path


def _run_single_excel(
    cache_manager: Any, generator: ReportGenerator, output: Path, task_id: int
) -> None:
    """单任务 Excel 分支：走二进制导出链，输出文件名与文本分支同 stem。"""
    try:
        path = render_single_excel(cache_manager, task_id, output, generator=generator)
    except LookupError:
        console.print(f"[red]任务 {task_id} 不在缓存中[/red]")
        console.print("[yellow]请先使用 fetch 命令获取任务数据[/yellow]")
        return
    console.print(f"[green]报告已生成: {path}[/green]")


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
    report_files = _collect_report_files(output)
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
