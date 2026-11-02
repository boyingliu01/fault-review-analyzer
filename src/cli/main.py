"""CLI主入口"""

import typer
from rich.console import Console

from src import __version__
from src.cli.commands import analyze, cache, config, fetch, recurrence, report
from src.utils.console import configure_utf8_stdio

app = typer.Typer(
    name="fault-analyzer",
    help="AI驱动的故障复盘分析工具",
    add_completion=False,
)

console = Console()

app.add_typer(fetch.app, name="fetch")
app.add_typer(analyze.app, name="analyze")
app.add_typer(report.app, name="report")
app.add_typer(config.app, name="config")
app.add_typer(cache.app, name="cache")
app.add_typer(recurrence.app, name="recurrence")


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    version: bool = typer.Option(
        False,
        "--version",
        "-v",
        help="显示版本信息",
    ),
) -> None:
    """CLI 主入口回调。

    ⚠️ `invoke_without_command=True` 是必需的：不加时 `fault-analyzer --version`
    会以 **exit 2 / "Missing command"** 退出 —— 即 `--help` 里**宣传了**这个选项，
    但它单独用永远不可用（2026-10-03 实测，`CliRunner` 与真 CLI 均复现）。
    加了之后 `--version` 无需子命令即可生效；同时无参调用仍走 help（见下方 `ctx`）。
    """
    configure_utf8_stdio()
    if version:
        console.print(f"[bold green]fault-analyzer[/bold green] version: {__version__}")
        raise typer.Exit()

    # 无参调用（既没给 --version 也没给子命令）：打印帮助并以 0 退出。
    # 这不改变"给了子命令就交给子命令"的行为。
    if ctx.invoked_subcommand is None:
        console.print(ctx.get_help())
        raise typer.Exit()


if __name__ == "__main__":
    app()
