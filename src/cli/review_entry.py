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
`umap`（它们属 `[batch]` extra，单故障复盘链路运行期不加载）。
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import typer

from src.analyzer import AnalysisPipeline, PipelineConfig
from src.analyzer.model_seats import audit_seats, format_verdict
from src.cli.config_entry import load_config_or_exit
from src.core.models import DegradationNote
from src.knowledge.manager import StandardsManager
from src.report.generator import REPORT_FILE_EXTENSIONS, REVIEW_DISCLAIMER, ReportFormat
from src.utils.console import configure_utf8_stdio
from src.utils.logger import use_correlation_id

if TYPE_CHECKING:
    from collections.abc import Sequence

    from src.analyzer.model_seats import SeatAudit, SeatVerdict
    from src.analyzer.pipeline import PipelineResult
    from src.config import ConfigManager
    from src.config.models import AppConfig, EmbeddingConfig
    from src.publish.models import PublishResult

# 入口在导入时切换标准流编码：console script 与 `python -m src.cli.review_entry` 都经过本模块。
configure_utf8_stdio()

#: `fault-review <单号>` 的既有用法保持不变：argv 首位不是已知命令时由 main() 注入 `review`
#: （D1 兼容面）。新增子命令只许往这里加，并在 test_cli_compat 里锁注册一致性。
KNOWN_COMMANDS: frozenset[str] = frozenset({"review", "publish"})

#: 命令组级选项：出现在首位时不得被注入的 `review` 顶到后面（否则组级帮助/补全会被当成实参）。
_GROUP_OPTIONS: frozenset[str] = frozenset({"--help", "--install-completion", "--show-completion"})

app = typer.Typer(
    name="fault-review",
    help="故障复盘工具：review 单故障分析（默认）、publish 结论回写内部平台（默认 dry-run）",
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


_UNIMPLEMENTED_FORMATS = frozenset({"pdf", "excel", "xlsx"})


def _format_choices() -> str:
    """报错文案里的可选格式列表（排序后逗号分隔）。"""
    return ", ".join(sorted(_FORMAT_ALIASES))


def _parse_one_format(token: str) -> ReportFormat | None:
    """单个 `--format` token → ReportFormat；空白 token 返回 None，其余非法直接抛错。"""
    key = token.strip().lower()
    if not key:
        return None
    if key in _UNIMPLEMENTED_FORMATS:
        raise typer.BadParameter(
            f"{key} 格式未实现（PDF 转换从未接入，excel 属批量导出链路）；可选：{_format_choices()}"
        )
    fmt = _FORMAT_ALIASES.get(key)
    if fmt is None:
        raise typer.BadParameter(f"未知格式 {token!r}；可选：{_format_choices()}")
    return fmt


def _dedupe(formats: list[ReportFormat]) -> list[ReportFormat]:
    """按首次出现去重，保持顺序。"""
    out: list[ReportFormat] = []
    for fmt in formats:
        if fmt not in out:
            out.append(fmt)
    return out


def _parse_formats(raw: list[str]) -> tuple[ReportFormat, ...]:
    """`--format` 可重复；只收 markdown/html/json，pdf/excel 明确拒绝。

    PDF 在这条路上从没实现过（`ReportGenerator` 直接抛错），允许它进来等于让
    团队拿到一个"命令跑成功但文件是坏的"的产物，不如启动时就拒掉并说明原因。
    """
    parsed = [f for f in (_parse_one_format(token) for token in raw) if f is not None]
    formats = _dedupe(parsed)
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


_CREDENTIAL_HINT = (
    "请在当前目录的 .env 里同时填 LLM_API_KEY 与 LLM_BASE_URL"
    "（只填 key 不填 base_url 会被 fail-closed 拦下：避免内部故障数据静默送往公网）。"
)


def _exit_missing_key_for_llm() -> None:
    """`--llm` 但没配 key：必然白跑一趟，启动就拒。"""
    typer.echo(
        "需要 LLM 分析，但 LLM_API_KEY 未配置。\n"
        f"{_CREDENTIAL_HINT}\n"
        "确实只要规则初筛，请加 --no-llm。",
        err=True,
    )
    raise typer.Exit(2)


def _exit_missing_key_for_delphi() -> None:
    """显式 `--delphi-review` 但没配 key：复审整步会静默跳过，启动就拒。"""
    typer.echo(
        "显式要求了 --delphi-review，但 LLM_API_KEY 未配置：复审器无凭据时整步跳过，\n"
        "产物里的 conclusion_review / delphi_review 会是 null——那不代表复核通过，"
        "而是一次复核都没发生。\n"
        f"{_CREDENTIAL_HINT}\n"
        "只要规则初筛请去掉 --delphi-review。",
        err=True,
    )
    raise typer.Exit(2)


def _warn_review_skipped() -> None:
    """配置档默认开复审而本次没配 key：能跑，但要告知产物里没有复审。"""
    typer.echo(
        "[提示] --no-llm 且未配 LLM_API_KEY，配置档里的 Delphi 复审本次不会执行"
        "（产物中 conclusion_review / delphi_review 为 null）。",
        err=True,
    )


def _review_enabled(config: AppConfig) -> bool:
    """两处复审开关是否任一开启。"""
    return bool(config.review.enabled or config.review.conclusion_review.enabled)


def embedding_provides_vectors(embedding: EmbeddingConfig) -> bool:
    """embedding 段能否真走向量通道：本地 provider 不需要 key，其余没有 key 就退化。"""
    return bool(embedding.api_key) or embedding.provider == "local"


def delphi_was_skipped(config: AppConfig, *, use_llm: bool, delphi: bool | None) -> bool:
    """本次是否一定不会执行 Delphi 复审（三种情形任一成立）。"""
    return delphi is False or not use_llm or not _review_enabled(config)


def _preflight_or_exit(manager: ConfigManager, *, use_llm: bool, delphi: bool | None) -> None:
    """跑分析前拦下"必然白跑一趟"的配置组合。

    `ConfigManager.load(validate=True)` 已经保证了 api.base_url / DEVCLOUD_ACCESS_TOKEN
    非空，以及"有 LLM key 却没配 base_url"拒绝启动（fail-closed，防内部故障载荷
    静默外发）。这里补的是它管不到的一种：**开了 LLM 却没配 key**。校验器把
    "key 为空"当作"显式不使用 LLM"（那对主程序是正确的降级语义），但 skill 的
    默认值是 `--llm`，于是一批团队会跑完十几分钟拿到一份只有规则初筛的产物，
    还以为拿到了根因结论。这种安静得不完整必须显式失败。

    `--no-llm` 是合法用法（只要规则初筛），所以不拦；但 `--no-llm` 与
    `--delphi-review` 是自相矛盾的组合（复审本身就是 LLM 调用），无论有没有 key
    都必须拦：执行侧已按 `use_llm` 关掉复审（#76），静默忽略显式开关等于把
    "我要求了复审"写成"没跑"，那是 #49 要消除的那种安静的不完整。
    """
    config = manager.get_config()
    if not use_llm and delphi:
        _exit_no_llm_with_delphi()
    if config.llm.api_key.strip():
        return
    _preflight_without_key(config, use_llm=use_llm, delphi=delphi)


def _exit_no_llm_with_delphi() -> None:
    """`--no-llm` 与 `--delphi-review` 自相矛盾（复审本身就是 LLM 调用）。"""
    typer.echo(
        "--no-llm 与 --delphi-review 互斥：Delphi 复审本身就是 LLM 调用。\n"
        "要复审请去掉 --no-llm；只要规则初筛请去掉 --delphi-review。",
        err=True,
    )
    raise typer.Exit(2)


def _preflight_without_key(config: AppConfig, *, use_llm: bool, delphi: bool | None) -> None:
    """没配 LLM key 时的三种情形：显式要 LLM / 显式要复审 / 配置档默认开复审。"""
    if use_llm:
        _exit_missing_key_for_llm()
    if delphi:
        _exit_missing_key_for_delphi()
    if _review_enabled(config):
        _warn_review_skipped()


_SEAT_HINT = (
    "内部故障数据（单号原文、代码 diff、截图）只允许送往本地部署席位。\n"
    "确实要用外部渠道，请显式设 REQUIRE_INTERNAL_MODEL=false——放行会在产物 "
    "degradations 里落一条「本次使用了外部渠道模型」。"
)


def _preflight_seats_or_exit(config: AppConfig, *, use_llm: bool) -> list[str]:
    """席位归属预检（#87）：默认只许本地部署席位，放行时把事实写进产物。

    为什么放在入口而不是 pipeline：这条判据要查网关目录（网络），放进 pipeline 会
    让每个构造点（API 路由、批处理、测试）都付一次网络代价；而"数据会去哪"由本次
    入口的凭据与开关决定，入口是唯一知道全貌的位置。

    `REQUIRE_INTERNAL_MODEL=false` 不是"跳过检查"：仍然查目录，只是把结论降级成
    产物里的降级事实——否则放行之后没人能从产物看出数据出过本地席位。
    """
    if not use_llm or not config.llm.api_key.strip():
        return []
    audit = audit_seats(config)
    if not audit.blocking:
        return []

    if config.llm.require_internal_model:
        _exit_unconfirmed_seats(audit)
    return _seat_release_notes(audit)


def _exit_unconfirmed_seats(audit: SeatAudit) -> None:
    """默认口径（REQUIRE_INTERNAL_MODEL=true）：任一席位无法确认本地部署就拒绝启动。"""
    typer.echo("以下模型席位无法确认只去了本地部署渠道：", err=True)
    for item in _seat_texts(audit.blocking):
        typer.echo(f"  · {item}", err=True)
    for error in audit.catalog_errors:
        typer.echo(f"  · 模型目录：{error}", err=True)
    typer.echo(_SEAT_HINT, err=True)
    raise typer.Exit(2)


def _seat_release_notes(audit: SeatAudit) -> list[str]:
    """显式放行时把"数据出过本地席位"写进产物降级（不打断本次运行）。"""
    notes: list[str] = []
    external = _seat_texts(audit.external)
    if external:
        notes.append(
            "本次使用了外部渠道模型（REQUIRE_INTERNAL_MODEL=false 显式放行）："
            + "；".join(external)
            + "。内部故障数据会离开本地部署席位，分发产物前请确认接收边界。"
        )
    unknown = _seat_texts(audit.unknown)
    if unknown:
        notes.append(
            "本次未能核对全部模型席位归属（REQUIRE_INTERNAL_MODEL=false 显式放行）："
            + "；".join(unknown)
            + "。无法确认数据只去了本地部署席位。"
        )
    return notes


def _seat_texts(verdicts: list[SeatVerdict]) -> list[str]:
    return [format_verdict(verdict) for verdict in verdicts]


_KEYWORD_DEGRADED_NOTE = (
    "本次规范召回未走向量通道（无 embedding 凭据），退化为关键词重叠。"
    "⚠️ 关键词路径的相似度阈值（0.55）结构性不可达（实测上限约 0.08，见 issue #56），"
    "因此 standard_matches **实际恒为空**、match_mode 报 keyword_degraded_no_match——"
    "**不要**据此得出'该故障不违反任何规范'的结论，只说明本次没能力判定。"
)

_NO_LLM_NOTE = (
    "本次未启用 LLM（--no-llm）：labels / root_causes 为空，代码变更分析缺 "
    "LLM 语义摘要，产物只含规则初筛与模板结论。"
)


def _delphi_skip_reason(use_llm: bool, delphi: bool | None) -> str:
    """复审被跳过时的原因文案（调用方已确认确实跳过了）。"""
    if delphi is False:
        return "显式 --no-delphi-review"
    if not use_llm:
        return "--no-llm"
    return "配置档里两处复审开关均未开启"


def _skill_degradations(
    manager: ConfigManager,
    *,
    use_llm: bool,
    delphi: bool | None,
) -> list[str]:
    """把 skill 入口这一层的**执行事实**整理成降级文案（#49）。

    为什么必须在入口算而不能只靠 pipeline：本入口的三处降级此前只说在**运行现场**
    （stderr + 退出码），而 skill 的实际用法是把产物文件**转发出去**——手册不会跟着走、
    stderr 更不会。读 JSON/HTML 的人因此看不出这份产物是在降级状态下生成的。

    这里只陈述**执行事实**（本次走了哪条通道、跳过了哪一步），**不评价结论质量**：
    不给降级打分、不引入"产物可信度"字段（根因结论刻意不携带模型自评置信度，
    见 `skills/fault-review/使用说明.md` §6.2）。

    三处对应 issue #49 实测的三条降级路径：

    1. 无 embedding 凭据 → 规范召回退化为关键词（此前只有 `match_mode` 能被自己看出来）；
    2. 无 LLM 凭据 / `--no-delphi-review` → 复审整步跳过（产物里是 `null`，与"复核过、
       无候选"难以区分）；
    3. 规范库为空 → **已被启动预检拦下**（退出码 2），这条是前两条的模板：不给"跑通但
       少一章"的余地。
    """
    config = manager.get_config()
    notes: list[str] = []

    # 1. 规范召回的通道（向量 vs 关键词）
    embedding = config.embedding
    if not embedding_provides_vectors(embedding):
        notes.append(_KEYWORD_DEGRADED_NOTE)

    # 2. Delphi 复审是否真的跑了
    if delphi_was_skipped(config, use_llm=use_llm, delphi=delphi):
        notes.append(
            f"本次未执行 Delphi 多专家复审（{_delphi_skip_reason(use_llm, delphi)}）：产物中 "
            "conclusion_review / delphi_review 为 null，含义是**一次复核都没发生**，不是复核通过。"
        )

    # 3. LLM 能力本身是否启用（影响标签/根因/代码语义分析三块）
    if not use_llm:
        notes.append(_NO_LLM_NOTE)

    return notes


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


def _resolve_profile(config_path: Path | None) -> Path | None:
    """配置档：显式 -c 优先，否则用随包的复盘全链路档（存在才用）。"""
    if config_path:
        return config_path
    return DEFAULT_PROFILE_PATH if DEFAULT_PROFILE_PATH.is_file() else None


def _echo_degradations(degradations: list[DegradationNote]) -> None:
    """把本次所有证据缺口打到 stderr（产物里也有一份）。"""
    if not degradations:
        return
    typer.echo(f"[提示] 本次有 {len(degradations)} 条证据缺口，已随产物落盘：")
    for note in degradations:
        typer.echo(f"  · [{note.step}] {note.reason}")


def _echo_failure(error: str, correlation_id: str) -> None:
    """失败退出：把 pipeline 判定可外泄的消息与本次关联 id 递给用户。"""
    # 只透出 pipeline 判定可外泄的消息（它已对意外异常做过掩蔽，见 #9）。
    typer.echo(f"[失败] {error}", err=True)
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


def _write_reports(
    task_id: int, chosen: tuple[ReportFormat, ...], result: PipelineResult, output_dir: Path
) -> list[Path]:
    """按本次要求的格式落盘，返回写出的路径列表（顺序同 `chosen`）。"""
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
    return written


async def _run_single(
    pipeline: AnalysisPipeline, task_id: int, sql_task_no: str | None
) -> PipelineResult:
    """跑单条并确保关掉 pipeline。"""
    try:
        return await pipeline.run_single(task_id, sql_task_no=sql_task_no)
    finally:
        await pipeline.close()


def _merge_entry_facts(result: PipelineResult, entry_facts: list[str]) -> None:
    """把入口层的执行事实并到 pipeline 登记的降级前面。

    #49：入口层的执行事实与 pipeline 登记的降级合并，**重渲染一次**让它们进产物。

    为什么必须重渲染：渲染只发生在 `run_single` 内部的 `_generate_result_report`，
    那时入口还不知道"本次是 --no-llm / --no-delphi-review / 没配 embedding"这些由
    参数与配置决定的事实。不重渲染的话这几条仍只活在 stderr 上——而 skill 的用法是
    把文件转发出去，stderr 不会跟着走（这正是本 issue 的病灶）。

    重渲染走同一条口（`rerender_result_report`），不在这里另拼入参：那份
    result→入参 映射只许有一份，抄一份就会漏字段（#26 预研事实 4）。
    合并在失败分支**之前**做：失败时也把已登记的降级打给用户看（[提示] 行），
    那些降级说明"在炸掉之前已经缺了什么"，对定位同样是有效信息。
    """
    result.degradations = [
        *(DegradationNote(step="skill", reason=fact, impact="") for fact in entry_facts),
        *result.degradations,
    ]


def _finish(
    pipeline: AnalysisPipeline,
    result: PipelineResult,
    *,
    entry_facts: list[str],
    correlation_id: str,
    task_id: int,
    chosen: tuple[ReportFormat, ...],
    output_dir: Path,
) -> None:
    """跑完之后的收尾：合并降级 → 失败判定 → 重渲染 → 落盘 → 打印。"""
    _merge_entry_facts(result, entry_facts)
    _echo_degradations(result.degradations)

    if result.error:
        _echo_failure(result.error, correlation_id)
        raise typer.Exit(1)

    pipeline.rerender_result_report(result.task_data or {}, result)
    written = _write_reports(task_id, chosen, result, output_dir)

    typer.echo(f"完成，用时 {result.processing_time:.1f}s。产物：")
    for path in written:
        typer.echo(f"  {path}")
    typer.echo(f"\n{REVIEW_DISCLAIMER}")


@app.command()
def review(
    task_id: int = typer.Argument(..., help="内部平台故障单号（任务 urId）"),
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
    sql_task_no: str | None = typer.Option(
        None,
        "--sql-task-no",
        help=(
            "SQL 脚本取数的单号覆盖（#51）：三级回退链（故障单号→引入单号→主从单关系）"
            "全空时人工指定单号重查；缺省走默认回退链"
        ),
    ),
) -> None:
    """跑单个故障复盘并把产物落盘，成功返回 0。"""
    # typer 在"没给 --format"时传进来的可能是 None 也可能是 []，两种都按默认处理
    # （直接 `list(formats)` 会在 None 上抛 TypeError——第一条真跑就炸）。
    chosen = _parse_formats(list(formats) if formats else [f.value for f in DEFAULT_FORMATS])

    manager = load_config_or_exit(_resolve_profile(config_path))
    _apply_delphi_toggle(manager, delphi_review)
    _preflight_or_exit(manager, use_llm=use_llm, delphi=delphi_review)
    seat_facts = _preflight_seats_or_exit(manager.get_config(), use_llm=use_llm)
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

    # #49：入口层的执行事实必须**进产物**。在跑之前就算好（它们由本次参数/配置决定，
    # 不依赖运行结果），跑完与 pipeline 自己登记的降级合并后**重渲染一次**——渲染只
    # 发生在 run_single 内部，不重渲染的话入口这几条就只活在 stderr 上。
    entry_facts = [
        *_skill_degradations(manager, use_llm=use_llm, delphi=delphi_review),
        *seat_facts,
    ]

    pipeline = AnalysisPipeline(manager, pipeline_config)
    typer.echo(f"正在复盘单号 {task_id}（LLM={'on' if use_llm else 'off'}）…")

    # 外层先绑一个 correlation_id：`run_single` 的既定语义是"已绑定则继承不重置"，
    # 所以这个 id 就是本次执行全部日志行的 id，失败时能原样递到用户手上（见下）。
    with use_correlation_id() as correlation_id:
        result = asyncio.run(_run_single(pipeline, task_id, sql_task_no))

    _finish(
        pipeline,
        result,
        entry_facts=entry_facts,
        correlation_id=correlation_id,
        task_id=task_id,
        chosen=chosen,
        output_dir=output_dir,
    )


def _edit_distance(left: str, right: str) -> int:
    """Levenshtein 距离（只用于命令名的拼写提示，长度都很短）。"""
    previous = list(range(len(right) + 1))
    for i, ch in enumerate(left, start=1):
        current = [i]
        for j, other in enumerate(right, start=1):
            current.append(
                min(
                    previous[j] + 1,
                    current[j - 1] + 1,
                    previous[j - 1] + (ch != other),
                )
            )
        previous = current
    return previous[-1]


def _typo_hint(first: str) -> None:
    """首参不是命令也不是选项时，向 stderr 提示最接近的命令（不改退出码/reason）。"""
    if first.startswith("-"):
        return
    matches = [
        (distance, name)
        for name in ("publish", "review")
        if (distance := _edit_distance(first.lower(), name)) <= 2
    ]
    if matches:
        _, name = min(matches)
        typer.echo(f"[提示] 未找到命令 {first!r}，是否想用 {name}？", err=True)


def _normalize_argv(argv: Sequence[str]) -> list[str]:
    """D1 兼容：`fault-review <单号>` 等价于 `fault-review review <单号>`。

    `review` 必须注入**首位**而不是插在选项后：`--apply 123` 若变成 `--apply review 123`，
    Click 会把 `review` 当成 `--apply` 的取值，用户拿到的是"参数解析成功但值被吞"。
    """
    if not argv:
        return ["review"]
    if argv[0] in KNOWN_COMMANDS or argv[0] in _GROUP_OPTIONS:
        return list(argv)
    _typo_hint(argv[0])
    return ["review", *argv]


def _run_publish(
    *,
    task_id: str,
    user_id: str | None,
    apply: bool,
    dry_run: bool,
    output_dir: Path,
) -> PublishResult:
    """publish 薄壳：不在本模块复制任何判空/权限/锁逻辑（唯一实现在 runner）。"""
    from src.publish.runner import orchestrate

    return asyncio.run(
        orchestrate(
            task_arg=task_id,
            user_id_arg=user_id,
            apply=apply,
            dry_run_flag=dry_run,
            output_root=output_dir,
        )
    )


@app.command("publish")
def publish(
    task_id: str = typer.Argument(..., help="内部平台故障单号（十进制；去零后使用）"),
    user_id: str | None = typer.Option(
        None,
        "--user-id",
        help="写入人 userId（十进制正整数，必填；无缺省来源，不从令牌或配置推断）",
    ),
    apply: bool = typer.Option(False, "--apply", help="真正写入内部平台；默认只做 dry-run 预览"),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="只预览不写入（与默认行为等价，显式给出便于脚本表达）"
    ),
    output_dir: Path = typer.Option(
        Path("./output"),
        "--output-dir",
        "-o",
        help="本地产物根目录（读 <目录>/review/review_<单号>.json）",
    ),
) -> None:
    """把本地复盘结论写回内部平台：只在结论为空时写入，默认 dry-run。"""
    result = _run_publish(
        task_id=task_id,
        user_id=user_id,
        apply=apply,
        dry_run=dry_run,
        output_dir=output_dir,
    )
    for line in result.stdout_lines:
        typer.echo(line)
    for line in result.stderr_lines:
        typer.echo(line, err=True)
    raise typer.Exit(result.exit_code)


def main(argv: Sequence[str] | None = None) -> None:
    """console script 入口：先做 D1 argv 归一化，其余交给 Typer/Click。"""
    args = list(sys.argv[1:] if argv is None else argv)
    app(args=_normalize_argv(args), prog_name="fault-review")


if __name__ == "__main__":
    # `python -m src.cli.review_entry` 与 console script 走同一条归一化路径。
    main()
