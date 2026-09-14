"""CLI 命令共用的配置加载入口。

把"构造 ConfigManager → load() → 失败时怎么跟用户说话"收在一处。

此前 4 个命令文件里各有 `except ValueError` 想接配置错误，共 9 处、文案还互
不一致（有的少打一行提示）。而 `ConfigManager.load()` 校验失败抛的是
`ConfigValidationError(Exception)`，**不是** `ValueError` 的子类——那 9 个分支
一条都没接到过，配置有问题时用户看到的是一整段 traceback。M5-3 把"缺凭据
静默放行"改成 fail-closed 之后，这条会变成最常走到的错误路径，必须先渲染对。
"""

from pathlib import Path

import typer
from rich.console import Console

from src.config import ConfigManager, ConfigValidationError

_console = Console()

_FIX_HINT = "请设置 .env 文件或 config/config.yaml 中的必要配置项"


def load_config_or_exit(
    config_path: Path | None,
    *,
    validate: bool = True,
    console: Console | None = None,
) -> ConfigManager:
    """加载配置，失败则打印逐项清单并以退出码 1 结束。

    返回**已加载过的 manager**，不是 AppConfig：`analyze` 系列要把同一个 manager
    交给 `AnalysisPipeline`，而只要字段的命令用 `manager.get_config()` 取——它命中
    `load()` 期间缓存的 `_app_config`，不会重读文件、也不会重复校验。

    Args:
        config_path: `--config/-c` 传入的路径，None 表示走默认候选解析。
        validate: 离线运维命令（只读本地缓存、查看/改写配置）传 False，
            避免被 api 段的必填凭据检查误伤。
        console: 调用方已有的 rich Console；不传则用本模块的。
    """
    out = console or _console
    manager = ConfigManager(config_path)
    try:
        manager.load(validate=validate)
    except ConfigValidationError as e:
        out.print("[red]配置校验未通过：[/red]")
        for item in e.errors:
            out.print(f"  [red]✗[/red] {item}")
        out.print(f"[yellow]{_FIX_HINT}[/yellow]")
        raise typer.Exit(1) from None
    except ValueError as e:  # pydantic 直抛：validate=False 时不经 ConfigValidationError 包装
        out.print(f"[red]配置错误: {e}[/red]")
        out.print(f"[yellow]{_FIX_HINT}[/yellow]")
        raise typer.Exit(1) from None
    return manager
