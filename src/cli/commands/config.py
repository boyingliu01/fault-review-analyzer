"""config命令 - 配置管理"""

from pathlib import Path
from typing import Any

import typer
from rich.console import Console
from rich.table import Table

from src.cli.config_entry import load_config_or_exit
from src.config import ConfigManager

app = typer.Typer(help="配置管理")
console = Console()


@app.command("list")
def list_config(
    config_path: Path | None = typer.Option(None, "--config", "-c", help="配置文件路径"),
) -> None:
    """列出当前配置"""
    # validate=False：查看配置正是为了发现"还没配什么"，不能被 fail-closed 拦在门外
    config = load_config_or_exit(config_path, validate=False, console=console).get_config()

    table = Table(title="当前配置")
    table.add_column("模块", style="cyan")
    table.add_column("配置项", style="green")
    table.add_column("值", style="yellow")

    table.add_row("API", "base_url", config.api.base_url or "(未设置)")
    table.add_row("API", "timeout", str(config.api.timeout))
    # #83：图片服务端点。空不是"没配"而是"回退 base_url 的 origin"，展示要写清楚，
    # 否则读配置的人会以为图片链路没启用。
    table.add_row("API", "cos_endpoint", config.api.cos_endpoint or "(回退 base_url 的 origin)")
    # 无 "LLM / provider" 行（#28）：该字段已删。它曾在这里展示，是它在全仓唯一的
    # "读者"——一个只被打印、从不影响行为的配置项，比不展示更糟。
    table.add_row("LLM", "model", config.llm.model)
    table.add_row("LLM", "vision_model", config.llm.vision_model or "(内置默认)")
    table.add_row("LLM", "base_url", config.llm.base_url or "(未设置)")
    table.add_row("Embedding", "provider", config.embedding.provider)
    table.add_row("Embedding", "model", config.embedding.model)
    table.add_row("Clustering", "algorithm", config.clustering.algorithm)
    table.add_row("Cache", "enabled", str(config.cache.enabled))
    table.add_row("Cache", "ttl", str(config.cache.ttl))
    table.add_row("Output", "directory", config.output.directory)

    console.print(table)


@app.command("set")
def set_config(
    key: str = typer.Argument(..., help="配置键 (如 llm.model、rules.builtin_enabled)"),
    value: str = typer.Argument(..., help="配置值"),
    config_path: Path | None = typer.Option(None, "--config", "-c", help="配置文件路径"),
) -> None:
    """设置配置值"""
    _reject_credential_key(key)
    manager = load_config_or_exit(config_path, validate=False, console=console)

    manager.set(key, value)
    # 写进 schema 里没有的键会被 AppConfig 静默丢掉（pydantic 默认 ignore extra），
    # 原来的 `except KeyError` 也就永远接不到——`config set llm.temp 0.1` 这种
    # 手误曾拿到一句绿色的"已设置"，实际什么都没生效。先确认值真能读回来再落盘。
    _require_known_key(manager, key, value)

    manager.save()
    console.print(f"[green]已设置 {key} = {value}[/green]")
    # 如实告知落盘位置，别再给假的确认
    console.print(
        f"[dim]写入文件: {manager.config_file or '(未指定配置文件，改动不会持久化)'}[/dim]"
    )


#: 凭据类键 → 应改用的环境变量名（缺省文案在 `.get` 的默认值里）。
_CREDENTIAL_ENV_VARS: dict[str, str] = {
    "api.api_key": "DEVCLOUD_ACCESS_TOKEN",  # pragma: allowlist secret
    "llm.api_key": "LLM_API_KEY",  # pragma: allowlist secret
    "embedding.api_key": "EMBEDDING_API_KEY",  # pragma: allowlist secret
}


def _reject_credential_key(key: str) -> None:
    """凭据一律拒绝写入配置文件：config/config.yaml 虽被 .gitignore 的模式覆盖，
    却**仍在版本库内**（规则生效前就提交了），写进去的真 token 会随仓库分发。
    这正是 M5-3 之后 `config set` 不传 -c 时新增的风险面——在此之前它连默认
    路径都不解析，save() 静默不写、命令却回显"已设置"（一个假的确认）。"""
    if not key.split(".")[-1].lower().endswith("api_key"):
        return
    env_var = _CREDENTIAL_ENV_VARS.get(key, "对应的 *_API_KEY 环境变量")
    console.print(f"[red]拒绝把凭据写入配置文件: {key}[/red]")
    console.print(f"[yellow]请改用 .env 中的 {env_var}（凭据不进版本库）[/yellow]")
    raise typer.Exit(1) from None


def _require_known_key(manager: ConfigManager, key: str, value: str) -> None:
    """确认新值能读回来、且键真的存在于 schema（否则设置了也不会生效）。"""
    node = _reloaded_node(manager, key, value)
    for part in key.split("."):
        # 用 hasattr 而不是 `getattr(...) is None` 判存在：`logging.file` 的合法值
        # 就是 None（str | None，默认未设置），拿 None 当"键不存在"会把它误判成手误。
        if not hasattr(node, part):
            console.print(f"[red]无效的配置键: {key}[/red]")
            console.print("[yellow]可用键见 fault-analyzer config list[/yellow]")
            raise typer.Exit(1) from None
        node = getattr(node, part)


def _reloaded_node(manager: ConfigManager, key: str, value: str) -> Any:
    try:
        return manager.get_config()
    except ValueError as e:  # 新值本身非法（越界/枚举不匹配）
        console.print(f"[red]无效的配置值: {key} = {value}[/red]")
        console.print(f"[dim]{e}[/dim]")
        raise typer.Exit(1) from None


@app.command("path")
def show_config_path(
    config_path: Path | None = typer.Option(None, "--config", "-c", help="配置文件路径"),
) -> None:
    """显示配置文件路径"""
    if config_path:
        console.print(f"配置文件: [bold]{config_path}[/bold]")
    else:
        # 报出真正会被读取的默认路径（由 ConfigManager 解析，不再硬编码文案）
        manager = ConfigManager(None)
        if manager.config_file:
            console.print(f"配置文件: [bold]{manager.config_file}[/bold]")
        else:
            # 没命中时把候选位置打出来，否则用户不知道该把文件放哪
            console.print("配置文件: [yellow](未找到，将只使用环境变量)[/yellow]")
            for candidate in ConfigManager.DEFAULT_CONFIG_CANDIDATES:
                console.print(f"  候选: [dim]{candidate}[/dim]")
