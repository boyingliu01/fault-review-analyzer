"""单故障复盘独立入口（issue #26：能力封装为 skill 分发给各质量/研发团队）。

为什么单独一个入口而不是让团队用 `fault-analyzer analyze single` + `report generate`：

1. **一条命令产出两份文件**。主 CLI 的 `analyze single --output` 只落 markdown，
   要 JSON/HTML 得再跑一次 `report generate`，而它读的是缓存里**已存的**分析结果——
   两步之间有个"缓存里到底有没有分析结果"的坑（#17 那轮实测过）。给外部团队的
   入口必须是一步到位、没有中间状态的。
2. **默认值就是复盘全链路**。主 CLI 的默认 `PipelineConfig` 不带 Delphi 复审，复审
   开关又只存在于 config.yaml（无 env 映射）；让每个团队自己拼那十几个开关，
   一定有人拼出"少了违规复核"的版本还以为拿到了完整结论。
3. **不复制任何分析逻辑**：配置加载复用 `load_config_or_exit`（错误渲染与日志装配
   的唯一出口），分析复用 `AnalysisPipeline.run_single`，渲染复用 pipeline 里
   `result → 渲染入参` 的那一份映射（通过 `PipelineConfig.extra_report_formats`）。
   本模块只做参数、落盘和措辞。

依赖面：本模块只 import 核心依赖集，不碰 `sentence-transformers` / `hdbscan` /
`umap`（它们属 `[clustering]` extra，单故障复盘链路运行期不加载）。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING

import typer

from src.analyzer import AnalysisPipeline, PipelineConfig
from src.cli.config_entry import load_config_or_exit
from src.knowledge.manager import StandardsManager
from src.report.generator import REPORT_FILE_EXTENSIONS, REVIEW_DISCLAIMER, ReportFormat
from src.utils.logger import use_correlation_id

if TYPE_CHECKING:
    from src.analyzer.pipeline import PipelineResult
    from src.config import ConfigManager

app = typer.Typer(
    name="fault-review-single",
    help="单个故障复盘分析：输入研发云单号，产出 JSON（给 LLM 读）+ HTML（给人读）",
    add_completion=False,
)

#: skill 默认配置档（随包分发）。只声明复盘链路的开关，凭据一律走环境变量。
DEFAULT_PROFILE_PATH: Path = Path(__file__).parent / "skill_profile.yaml"

#: 默认产出的两种格式（#26 决策表：JSON 供 LLM 阅读、HTML 供人阅读）。
DEFAULT_FORMATS: tuple[ReportFormat, ...] = (ReportFormat.JSON, ReportFormat.HTML)

_FORMAT_ALIASES: dict[str, ReportFormat] = {
    "json": ReportFormat.JSON,
    "html": ReportFormat.HTML,
    "markdown": ReportFormat.MARKDOWN,
    "md": ReportFormat.MARKDOWN,
}


def _parse_formats(raw: list[str]) -> tuple[ReportFormat, ...]:
    """`--format` 可重复；只收 markdown/html/json，pdf/excel 明确拒绝。

    PDF 在这条路上从没实现过（`ReportGenerator` 直接抛错），允许它进来等于让
    团队拿到一个"命令跑成功但文件是坏的"的产物，不如启动时就拒掉并说明原因。
    """
    formats: list[ReportFormat] = []
    for token in raw:
        key = token.strip().lower()
        if not key:
            continue
        if key in {"pdf", "excel", "xlsx"}:
            raise typer.BadParameter(
                f"{key} 格式未实现（PDF 转换从未接入，excel 属批量导出链路）；"
                f"可选：{', '.join(sorted(_FORMAT_ALIASES))}"
            )
        fmt = _FORMAT_ALIASES.get(key)
        if fmt is None:
            raise typer.BadParameter(
                f"未知格式 {token!r}；可选：{', '.join(sorted(_FORMAT_ALIASES))}"
            )
        if fmt not in formats:
            formats.append(fmt)
    if not formats:
        raise typer.BadParameter("--format 至少要一个（默认 json,html）")
    return tuple(formats)


def _apply_delphi_toggle(manager: ConfigManager, enabled: bool | None) -> None:
    """把 `--delphi-review/--no-delphi-review` 落到已加载的配置上。

    None = 不覆盖，按配置文件（skill 档默认全开）。这里改的是 `get_config()`
    缓存里的那份 AppConfig，pipeline 取复审开关走的也是这条口
    （`_get_delphi_reviewer` / 结论域同名方法读 `app_config.review`），
    所以是真生效，不是"看着能配"。
    """
    if enabled is None:
        return
    review = manager.get_config().review
    review.enabled = enabled
    review.conclusion_review.enabled = enabled


def _preflight_or_exit(manager: ConfigManager, *, use_llm: bool, delphi: bool | None) -> None:
    """跑分析前拦下"必然白跑一趟"的配置组合。

    `ConfigManager.load(validate=True)` 已经保证了 api.base_url / DEVCLOUD_TOKEN
    非空，以及"有 LLM key 却没配 base_url"拒绝启动（fail-closed，防内部故障载荷
    静默外发）。这里补的是它管不到的一种：**开了 LLM 却没配 key**。校验器把
    "key 为空"当作"显式不使用 LLM"（那对主程序是正确的降级语义），但 skill 的
    默认值是 `--llm`，于是一批团队会跑完十几分钟拿到一份只有规则初筛的产物，
    还以为拿到了根因结论。这种安静得不完整必须显式失败。

    `--no-llm` 是合法用法（只要规则初筛），所以不拦；但此时若**显式**点了
    `--delphi-review` 就得拦：pipeline 的 `_get_delphi_reviewer` /
    `_get_conclusion_reviewer` 在无 key 时返回 None，复审整步静默跳过，产物里
    `conclusion_review` / `delphi_review` 是 null。那不是"复核通过"，是"一次都没
    复核"——两个语义在 JSON 里长得一模一样，只有把它变成退出码才分得开。
    """
    config = manager.get_config()
    if config.llm.api_key.strip():
        return

    credential_hint = (
        "请在当前目录的 .env 里同时填 LLM_API_KEY 与 LLM_BASE_URL"
        "（只填 key 不填 base_url 会被 fail-closed 拦下：避免内部故障数据静默送往公网）。"
    )
    if use_llm:
        typer.echo(
            "需要 LLM 分析，但 LLM_API_KEY 未配置。\n"
            f"{credential_hint}\n"
            "确实只要规则初筛，请加 --no-llm。",
            err=True,
        )
        raise typer.Exit(2)

    if delphi:
        typer.echo(
            "显式要求了 --delphi-review，但 LLM_API_KEY 未配置：复审器无凭据时整步跳过，\n"
            "产物里的 conclusion_review / delphi_review 会是 null——那不代表复核通过，"
            "而是一次复核都没发生。\n"
            f"{credential_hint}\n"
            "只要规则初筛请去掉 --delphi-review。",
            err=True,
        )
        raise typer.Exit(2)

    if config.review.enabled or config.review.conclusion_review.enabled:
        # 配置档默认开了复审而本次没配 key：能跑，但要告知产物里没有复审。
        typer.echo(
            "[提示] --no-llm 且未配 LLM_API_KEY，配置档里的 Delphi 复审本次不会执行"
            "（产物中 conclusion_review / delphi_review 为 null）。",
            err=True,
        )


def _preflight_standards_or_exit() -> None:
    """规范库为空时启动就拒（同 `_preflight_or_exit` 的判据：不许交付安静得不完整的产物）。

    wheel 有意只打 `src/`（`packages = ["src"]`），规范库在 `data/standards/` 里，
    所以 pip 装完按包位置推出的目录必然不存在；`StandardsManager` 只打一行 WARNING
    就返回 0 条规则，产物里的 `standard_matches` 整块为空、`violations` 也只剩规则引擎
    （内置 YAML 规则）那半边——
    那看起来像"这单没违规"，而实际是"没有规范可比"。两种语义必须在退出码上分开。

    有意**不加** `--allow-empty-standards` 之类的绕过开关：少了章节的产物不会因为
    命令行里多点了一个开关就变得诚实——降级要么写进产物（那是产物面的改造，另立
    issue），要么就不能出厂。真要只跑规则初筛，主 CLI 的 `analyze single` 是那条路。
    """
    manager = StandardsManager()
    if manager.rule_count:
        return
    typer.echo(
        f"规范库为空（{manager.data_dir} 下没有可读规则）：本次产物的 standard_matches 会整块"
        "为空，violations 里靠规范库判定的那部分（代码规范违规检测）也会缺失——\n"
        "那是\u300c没有规范可比\u300d，不是\u300c这单没违规\u300d。\n"
        "请把规范库目录用 STANDARDS_DATA_DIR 指过来（源码检出时是 data/standards/production；"
        "wheel 不含 data/，需要我们导出规范库）。",
        err=True,
    )
    raise typer.Exit(2)


@app.command()
def review(
    task_id: int = typer.Argument(..., help="研发云故障单号（任务 urId）"),
    output_dir: Path = typer.Option(Path("./output/review"), "--output-dir", "-o", help="产物目录"),
    formats: list[str] = typer.Option(
        None,
        "--format",
        "-f",
        help="产出格式，可重复：json / html / markdown（默认 json + html）",
    ),
    config_path: Path | None = typer.Option(
        None,
        "--config",
        "-c",
        help=f"配置档路径；缺省用随包的复盘全链路档 {DEFAULT_PROFILE_PATH.name}",
    ),
    use_llm: bool = typer.Option(
        True, "--llm/--no-llm", help="是否走 LLM 标签与根因分析（关闭则只剩规则初筛）"
    ),
    delphi_review: bool | None = typer.Option(
        None,
        "--delphi-review/--no-delphi-review",
        help="两处 Delphi 复审（结论域 + 违规域）；缺省按配置档=全开",
    ),
    fresh: bool = typer.Option(False, "--fresh", help="忽略本地缓存，强制重拉并重跑分析"),
) -> None:
    """跑单个故障复盘并把产物落盘，成功返回 0。"""
    # typer 在"没给 --format"时传进来的可能是 None 也可能是 []，两种都按默认处理
    # （直接 `list(formats)` 会在 None 上抛 TypeError——第一条真跑就炸）。
    chosen = _parse_formats(list(formats) if formats else [f.value for f in DEFAULT_FORMATS])

    # 配置档：显式 -c 优先，否则用随包的复盘全链路档（存在才用，缺失时退回默认解析）
    profile = config_path or (DEFAULT_PROFILE_PATH if DEFAULT_PROFILE_PATH.is_file() else None)
    manager = load_config_or_exit(profile)
    _apply_delphi_toggle(manager, delphi_review)
    _preflight_or_exit(manager, use_llm=use_llm, delphi=delphi_review)
    _preflight_standards_or_exit()

    pipeline_config = PipelineConfig(
        use_cache=not fresh,
        use_llm=use_llm,
        generate_report=True,
        # 主格式只是顺带产出（result.report）；真正给团队的是 extra 里点的那几份，
        # 二者出自同一次映射，不存在"JSON 少几个章节"那种分支漂移。
        report_format=chosen[0],
        extra_report_formats=tuple(chosen[1:]),
    )

    pipeline = AnalysisPipeline(manager, pipeline_config)
    typer.echo(f"正在复盘单号 {task_id}（LLM={'on' if use_llm else 'off'}）…")

    async def run() -> PipelineResult:
        try:
            return await pipeline.run_single(task_id)
        finally:
            await pipeline.close()

    # 外层先绑一个 correlation_id：`run_single` 的既定语义是"已绑定则继承不重置"，
    # 所以这个 id 就是本次执行全部日志行的 id，失败时能原样递到用户手上（见下）。
    with use_correlation_id() as correlation_id:
        result = asyncio.run(run())

    if result.error:
        # 只透出 pipeline 判定可外泄的消息（它已对意外异常做过掩蔽，见 #9）。
        typer.echo(f"[失败] {result.error}", err=True)
        # 掩蔽是有代价的：真异常的类型只活在日志的 extra 字段里，而 console 格式不渲染
        # extra（#31 已把这笔债记账）。分发工具不能把每个团队都变成日志考古专家，
        # 所以这里把本次执行的关联 id 递到手边——`run_single` 继承外层已绑定的 id
        # （`use_correlation_id` 的既定语义），这一个 id 就能定位到那一行。
        # 措辞得写准"默认看不到 exception_type"：实测 console 形态只有
        # `Analysis pipeline failed` 一行，加了 LOG_FORMAT=json 才带出 extra 里的
        # exception_type 与 task_id。只说"日志里含 exception_type"会把团队引到一条
        # 走不通的路上（他们照着 grep 会发现根本没有这个字段）。
        typer.echo(
            f"  日志关联 id：{correlation_id}。设 LOG_FORMAT=json 重跑，同一 id 的那行日志"
            "会带出 exception_type 与 task_id（默认 console 格式不打印这两个字段）；"
            "要看更细的现场再设 LOG_LEVEL=DEBUG。",
            err=True,
        )
        raise typer.Exit(1)

    # 主格式走 result.report，其余走 result.reports——两份出自同一次映射。
    rendered: dict[str, str] = {chosen[0].value: result.report, **result.reports}

    output_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for fmt in chosen:
        text = rendered.get(fmt.value, "")
        if not text:
            # 渲染缺失不该被静默跳过——那会让团队以为"只少一种格式"，实际是链路没跑完。
            typer.echo(f"[内部错误] 格式 {fmt.value} 没有产出内容", err=True)
            raise typer.Exit(3)
        path = output_dir / f"review_{task_id}.{REPORT_FILE_EXTENSIONS[fmt]}"
        path.write_text(text, encoding="utf-8")
        written.append(path)

    typer.echo(f"完成，用时 {result.processing_time:.1f}s。产物：")
    for path in written:
        typer.echo(f"  {path}")
    typer.echo(f"\n{REVIEW_DISCLAIMER}")


if __name__ == "__main__":
    # 控制台脚本 `fault-review-single` 指向 `app`（typer 负责退出码），这里只是
    # 让 `python -m src.cli.review_entry` 也能跑，不再多一个 `main()` 包装。
    app()
