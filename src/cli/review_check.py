"""自检独立入口 `fault-review-check`（issue #26 REQ-4）。

为什么是独立 console script 而不是 review app 的子命令（架构评审 R2 critical ①）：
`fault-review <单号>` 依赖 typer **单命令直呼**形态——往 review app 里追加
`@app.command()` 会把它翻转为命令组，顶层契约即破坏。故 check 独立注册
（pyproject `[project.scripts]`），与 review **零耦合**：本模块不 import
review_entry，review_entry 也不 import 本模块。

检测项（设计定稿）：
1. `config`：配置档 + 环境变量可加载、可通过校验（必需）；
2. `token`：DEVCLOUD_ACCESS_TOKEN 可拉数——复用 `APIClient.verify_token()` 的轻量探测，
   其抛出的 `AuthenticationError`（凭据类）与 `APIConnectionError`/`ServerError`
   （连通类）天然给出子因分类（必需）；
3. `llm-connect`：仅当 LLM_API_KEY 已配置才探测 OpenAI 兼容网关连通性（必需）；
4. `llm-model`（#77）：对实际生效的每个对话席位做一次 `max_tokens=1` 的
   `chat/completions` 探测。`/v1/models` 里有不等于能对话（实测 503
   `no_eligible_route`），所以这一项才是"环境就绪"的判据（必需）；
5. `llm-seats`（#87）：查网关目录的 `owned_by`/`vendor`，确认全部席位（含复审席位
   与视觉/嵌入）都是本地部署。目录不可达/归属未声明**不算通过**；默认 FAIL，
   `REQUIRE_INTERNAL_MODEL=false` 时降为 WARN（放行责任由使用方承担）；
6. `embedding`：已配 EMBEDDING_API_KEY 才探测，**失败仅 WARN 不阻断**（R1 评审意见：
   嵌入缺失本就有"退化关键词+LLM"的既定降级路径）；
7. `install`（#81）：版本 / 安装形态（editable 只 WARN）/ 三个 console script 入口点
   是否在 PATH（缺失只 WARN，因为本进程本身就是其中一个入口，说明"能用但 PATH 没配全"）；
8. `env-file`（#81）：`.env` 实际解析到哪个文件（仓库根优先、当前目录次之，与
   `ConfigManager` 同一函数）；未找到只 WARN——凭据也可以只来自进程环境；
9. `standards`（#81）：规范库条数（必需）。库为空时 `fault-review` 会拒绝出结论，
   自检不该在这之前报 ok；
10. `output`（#81）：产物目录 `./output/review` 可写（必需）。写一个探针文件随即删除，
    判据是真实写入而不是 `os.access()`（Windows 上后者不可靠）。

退出码（复用既有语义）：全部必需项通过 = 0；任一必需项失败 = 2（同 review 的
"前置失败"）。输出为机器可读行
（`ok/FAIL/WARN/skip <项> <子因(凭据|路由|席位归属|连通)> <详情>`），
供 Agent 逐行判定；内网不可达时 stderr 附排查指引。
"""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
from importlib import metadata
from pathlib import (
    Path,  # noqa: TC003  Typer 运行时解析注解，Path 不能进 TYPE_CHECKING（实测 CliRunner 注册即 NameError）
)
from typing import Any

import httpx
import typer

from src.analyzer.model_seats import (
    SeatAudit,
    SeatProbeError,
    audit_seats,
    collect_seats,
    distinct_chat_probes,
    format_verdict,
    seats_sharing,
)
from src.analyzer.seat_probe import probe_chat
from src.api.client import APIClient
from src.api.exceptions import APIConnectionError, AuthenticationError, ServerError
from src.cli.review_entry import DEFAULT_PROFILE_PATH
from src.config import ConfigManager, ConfigValidationError
from src.config.manager import ConfigManager as _RealConfigManager
from src.config.manager import _load_env_file
from src.knowledge.manager import StandardsManager
from src.utils.console import configure_utf8_stdio

# 同 review_entry：单命令 app 没有可挂的 callback，导入即切换标准流编码。
configure_utf8_stdio()

app = typer.Typer(
    name="fault-review-check", help="复盘 skill 前置自检：凭据与连通性探测", add_completion=False
)

#: 探测超时（设计定稿 10s）：挂死的内网端点比报错更可怕，10 秒内必须给结论。
PROBE_TIMEOUT_SECONDS = 10.0

#: 退出码：全部必需项通过。
EXIT_OK = 0
#: 退出码：任一必需项失败（复用既有"前置失败"语义，与 review 的退出码 2 同义）。
EXIT_REQUIRED_FAILED = 2

#: 网关把 API key 拒掉的状态码（凭据类，不是连通类）。
_LLM_REJECTED_STATUSES = frozenset({401, 403})

#: 分发包里声明的 console script 入口点（#81）：缺哪个说明安装形态没完全生效。
ENTRYPOINTS: tuple[str, ...] = ("fault-analyzer", "fault-review", "fault-review-check")

#: 产物目录缺省值，与 `fault-review --output-dir` 的默认值一致（#81 可写性判据）。
DEFAULT_OUTPUT_DIR = Path("./output/review")

#: 分发包名（`importlib.metadata` 按 distribution 名查，不是 import 名）。
DISTRIBUTION_NAME = "fault-review-analyzer"

_TROUBLESHOOT_HINT = (
    "排查指引：确认公司内网可达（VPN/内网 DNS）；"
    "内部平台 API 与 LLM 网关地址见使用说明 §2；"
    "凭据过期时 DEVCLOUD_ACCESS_TOKEN 需在内部平台重新申请，LLM API_KEY 找平台管理员重发"
)


class _ProbeFailure(Exception):
    """探测失败，`kind` 给出子因分类：`凭据` 或 `连通`（架构评审 R2 minor）。"""

    def __init__(self, kind: str, detail: str) -> None:
        self.kind = kind
        self.detail = detail
        super().__init__(detail)


def _models_url_and_headers(base_url: str, api_key: str) -> tuple[str, dict[str, str]]:
    """`/models` 探测的 URL 与鉴权头（两个探测共用同一拼接口径）。

    ⚠️ 必须补 `/v1`。`LLM_BASE_URL` 用的是 **OpenAI SDK 的 base_url 语义** ——
    SDK 自己在后面接 `/chat/completions`、`/embeddings` 等，所以配置里**不含** `/v1`
    （本仓 `.env.example` 实测值：`https://llm-gateway.example.com`）。
    此前这里拼的是 `base_url + "/models"` ⇒ 实际请求 `/gpt-proxy/models` ⇒ 网关回 404
    （且 404 被 `_raise_on_bad_llm_status` 判为"连通成功"，所以**自检长期假绿/假红）
    —— 2026-10-27 实测：`/gpt-proxy/models` = 404、`/gpt-proxy/v1/models` = 200 JSON。
    """
    return base_url.rstrip("/") + "/v1/models", {"Authorization": f"Bearer {api_key}"}


#: 探测时**不走系统代理**。
#:
#: ⚠️ 这一条是实测踩出来的：Windows 上系统级代理（注册表 `ProxyServer`，本机实测
#: `http://10.10.192.97:7891`）会被 httpx 的 `trust_env`（默认 True）读进
#: `get_environment_proxies()`，即便 `HTTP_PROXY`/`HTTPS_PROXY` 环境变量是**空的**。
#: 那个代理转发不了内网网关 ⇒ 表现为 `ConnectError: [SSL: UNEXPECTED_EOF_WHILE_READING]`，
#: 看起来像"内网不可达"，实际是代理插在中间。同一个 URL 加 `trust_env=False` 直连即 200。
#:
#: 为什么探测要直连而不是"尊重系统代理"：探测的目的是回答"**本机能不能直接够到网关**"。
#: 走代理时成功了也说明不了内网可达（代理可能绕公网），失败了更是把人指向错误方向
#: （去查 VPN，其实该查代理配置）。业务请求是否走代理由各 SDK 自己决定，这里不改它们。
_PROBE_KWARGS: dict[str, object] = {"trust_env": False}


def _probe_llm_endpoint(base_url: str, api_key: str) -> None:
    """OpenAI 兼容网关轻量连通探测：GET {base_url}/v1/models。

    判定口径：2xx/3xx = 网关可达且凭据有效；401/403 = 凭据类失败；
    5xx / 连接失败 / 超时 = 连通类失败；**404 算连通成功**——部分网关不暴露
    /models 路由，但"服务器应答了 404"本身就证明端点可达、凭据被接受到路由层。
    """
    url, headers = _models_url_and_headers(base_url, api_key)
    try:
        resp = httpx.get(
            url,
            headers=headers,
            timeout=PROBE_TIMEOUT_SECONDS,
            **_PROBE_KWARGS,  # type: ignore[arg-type]
        )
    except httpx.ConnectError as error:
        raise _ProbeFailure("连通", f"端点不可达（{type(error).__name__}）") from error
    except httpx.TimeoutException as error:
        raise _ProbeFailure("连通", f"连接超时（>{PROBE_TIMEOUT_SECONDS:.0f}s）") from error
    except httpx.HTTPError as error:
        raise _ProbeFailure("连通", f"请求失败（{type(error).__name__}）") from error
    _raise_on_bad_llm_status(resp.status_code)


def _raise_on_bad_llm_status(status_code: int) -> None:
    """LLM 网关状态码判定：401/403 凭据类、≥500 连通类，其余（200/404 等）通过。"""
    if status_code in _LLM_REJECTED_STATUSES:
        raise _ProbeFailure("凭据", f"API key 被网关拒绝（HTTP {status_code}）")
    if status_code >= 500:
        raise _ProbeFailure("连通", f"网关服务端错误（HTTP {status_code}）")


def _probe_embedding_endpoint(base_url: str, api_key: str) -> None:
    """嵌入服务连通探测（失败只 WARN）。

    ⚠️ 与 `_probe_llm_endpoint` 的异常/状态口径**故意不同**，不要合并：
    - 异常：这里所有 `httpx.HTTPError` 一律报"端点不可达"，不分超时/请求失败
    - 状态：这里不看 401/403（嵌入有既定降级路径，凭据问题不升级成失败）
    合并会改变对用户输出的文案，属于行为变更。
    """
    url, headers = _models_url_and_headers(base_url, api_key)
    try:
        resp = httpx.get(
            url,
            headers=headers,
            timeout=PROBE_TIMEOUT_SECONDS,
            **_PROBE_KWARGS,  # type: ignore[arg-type]
        )
    except httpx.HTTPError as error:
        raise _ProbeFailure("连通", f"端点不可达（{type(error).__name__}）") from error
    if resp.status_code >= 500:
        raise _ProbeFailure("连通", f"服务端错误（HTTP {resp.status_code}）")


async def _probe_token(base_url: str, token: str) -> None:
    """内部平台令牌探测：直接复用 verify_token 的轻量请求与分类异常。"""
    client = APIClient(base_url=base_url, token=token)
    try:
        client.ensure_client()
        await client.verify_token()
    finally:
        await client.close()


def _config_error_lines(error: Exception) -> list[str]:
    """把配置加载异常渲染成 FAIL 行（校验错误逐条展开，其余单条）。"""
    if isinstance(error, ConfigValidationError):
        items = [f"  - {item}" for item in error.errors]
        return [
            f"FAIL config 凭据类 配置校验未通过（{len(error.errors)} 项，见下方明细）",
            *items,
        ]
    return [f"FAIL config 凭据类 配置错误（{error}）"]


def _load_manager(config_path: Path | None) -> tuple[ConfigManager | None, list[str], bool]:
    """config 检测项：配置可加载且可通过校验（必需）。

    返回 `(manager, lines, required_failed)`。

    ⚠️ **`load()` 失败时仍返回已构造的 manager**（而不是 `None`）：这是改动前就有的
    行为——`manager` 在 `try` 内先构造再 `load`，所以构造成功但校验失败时它已非空，
    下游的 token / llm-connect / embedding 探测**照常跑完**，让一次自检把能查的都
    查出来（否则用户要修完配置才能看到"网关也连不上"）。这里不许写成
    `return None, ...` —— 那是行为变更（等价性对跑抓到过）。
    """
    profile = config_path or (DEFAULT_PROFILE_PATH if DEFAULT_PROFILE_PATH.is_file() else None)
    manager: ConfigManager | None = None
    try:
        manager = ConfigManager(profile)
        manager.load(validate=True)
    except (ConfigValidationError, ValueError) as error:
        return manager, _config_error_lines(error), True
    return manager, [], False


def _check_token(cfg: Any) -> tuple[list[str], bool]:
    """token 检测项：内部平台令牌可拉数（必需）。返回 `(lines, required_failed)`。"""
    token = cfg.api.api_key
    if not token:
        return ["FAIL token 凭据类 DEVCLOUD_ACCESS_TOKEN 未配置"], True
    try:
        asyncio.run(_probe_token(cfg.api.base_url, token))
    except AuthenticationError as error:
        return [f"FAIL token 凭据类 {error}"], True
    except (APIConnectionError, ServerError) as error:
        return [f"FAIL token 连通类 {error}"], True
    except Exception as error:  # noqa: BLE001 自检自身不许崩：未分类异常按连通类上报
        return [f"FAIL token 连通类 未分类异常（{type(error).__name__}）"], True
    return ["ok token 凭据有效"], False


def _check_llm(cfg: Any) -> tuple[list[str], bool]:
    """llm-connect 检测项：配了 API_KEY 才探测（探测时必需）。"""
    llm_key = cfg.llm.api_key
    llm_base = cfg.llm.base_url
    if not llm_key:
        return ["skip llm-connect LLM_API_KEY 未配置（--no-llm 跑规则初筛不受影响）"], False
    if not llm_base:
        message = (
            "FAIL llm-connect 凭据类 LLM_API_KEY 已配置但 LLM_BASE_URL 为空（fail-closed 口径）"
        )
        return [message], True
    try:
        _probe_llm_endpoint(llm_base, llm_key)
    except _ProbeFailure as failure:
        return [f"FAIL llm-connect {failure.kind}类 {failure.detail}"], True
    return [f"ok llm-connect 网关可达（{llm_base}）"], False


def _check_llm_model(cfg: Any) -> tuple[list[str], bool]:
    """llm-model 检测项（#77）：实际生效的每个对话席位都要真能对话。"""
    seats = collect_seats(cfg)
    probes = distinct_chat_probes(seats)
    if not probes:
        return ["skip llm-model 未配置任何对话席位"], False

    lines: list[str] = []
    failed = False
    for probe in probes:
        purposes = "、".join(seat.purpose for seat in seats_sharing(probe, seats))
        try:
            probe_chat(probe)
        except SeatProbeError as failure:
            lines.append(
                f"FAIL llm-model {failure.kind}类 模型 {probe.model} 不可用"
                f"（{failure.detail}；用途：{purposes}）"
            )
            failed = True
        else:
            lines.append(f"ok llm-model 可对话（{probe.model}；用途：{purposes}）")
    return lines, failed


def _check_model_seats(cfg: Any) -> tuple[list[str], bool]:
    """llm-seats 检测项（#87）：全部席位必须落在本地部署渠道。"""
    audit = audit_seats(cfg)
    if not audit.verdicts:
        return ["skip llm-seats 未配置任何模型席位"], False

    required = bool(cfg.llm.require_internal_model)
    if audit.blocking:
        return _blocking_seat_lines(audit, required=required), required

    owners = "、".join(sorted({verdict.owner for verdict in audit.verdicts}))
    return [f"ok llm-seats 席位归属均为本地部署（{len(audit.verdicts)} 个：{owners}）"], False


def _blocking_seat_lines(audit: SeatAudit, *, required: bool) -> list[str]:
    """阻断项逐条成行；放行（WARN）时另加一条"已放行"的事实说明。"""
    status = "FAIL" if required else "WARN"
    lines = [f"{status} llm-seats 席位归属 {format_verdict(v)}" for v in audit.blocking]
    lines.extend(f"{status} llm-seats 席位归属 模型目录：{error}" for error in audit.catalog_errors)
    if not required:
        lines.append(
            "WARN llm-seats 已按 REQUIRE_INTERNAL_MODEL=false 放行"
            "（内部故障数据可能离开本地部署席位）"
        )
    return lines


def _check_embedding(cfg: Any) -> list[str]:
    """embedding 检测项：失败仅 WARN，不阻断（不影响退出码）。"""
    emb_key = cfg.embedding.api_key
    emb_base = cfg.embedding.base_url
    if not emb_key:
        return ["skip embedding EMBEDDING_API_KEY 未配置（规范匹配自动退化关键词+LLM）"]
    if not emb_base:
        return ["skip embedding 未配置自定义端点（官方/本地通道），跳过连通探测"]
    try:
        _probe_embedding_endpoint(emb_base, emb_key)
    except _ProbeFailure as failure:
        return [
            f"WARN embedding {failure.kind}类 {failure.detail}"
            "（不影响复盘：规范匹配已退化为关键词+LLM 通道）"
        ]
    return [f"ok embedding 端点可达（{emb_base}）"]


def _check_configured_items(cfg: Any) -> tuple[list[str], bool]:
    """config 加载成功后的探测项：token / llm-connect / llm-model / llm-seats / embedding。

    返回 `(lines, required_failed)`；embedding 只出 WARN，不影响 `required_failed`。
    """
    token_lines, token_failed = _check_token(cfg)
    llm_lines, llm_failed = _check_llm(cfg)
    model_lines, model_failed = _check_llm_model(cfg)
    seat_lines, seat_failed = _check_model_seats(cfg)
    return (
        [*token_lines, *llm_lines, *model_lines, *seat_lines, *_check_embedding(cfg)],
        token_failed or llm_failed or model_failed or seat_failed,
    )


def _distribution_info() -> tuple[str, bool] | None:
    """分发包的 `(版本, 是否 editable)`；查不到返回 None（源码目录直接运行）。"""
    try:
        dist = metadata.distribution(DISTRIBUTION_NAME)
    except metadata.PackageNotFoundError:
        return None
    editable = False
    direct_url = dist.read_text("direct_url.json")
    if direct_url:
        try:
            payload = json.loads(direct_url)
        except json.JSONDecodeError:
            payload = {}
        editable = bool(payload.get("dir_info", {}).get("editable"))
    return dist.version, editable


def _missing_entrypoints() -> list[str]:
    """PATH 上找不到的 console script 入口点。"""
    return [name for name in ENTRYPOINTS if shutil.which(name) is None]


def _check_install() -> list[str]:
    """install 检测项（#81）：版本 / 安装形态 / 入口点。**不阻断**。

    三项都是 WARN 级：editable 是开发常态，入口点缺失也常因为本进程就是从源码
    `python -m` 起来的（能跑到这里本身就说明包可导入）。但它们解释了"装好了却
    在别的终端里 command not found"这类现场，所以必须可见。
    """
    info = _distribution_info()
    if info is None:
        lines = [f"WARN install 未找到 {DISTRIBUTION_NAME} 的分发包元数据（源码目录直接运行？）"]
    else:
        version, editable = info
        if editable:
            lines = [
                f"WARN install {version}（editable 开发安装：分发给他人的环境应为 wheel，"
                "否则对方拿到的是你这个工作目录）"
            ]
        else:
            lines = [f"ok install {version}（wheel 安装）"]

    missing = _missing_entrypoints()
    if missing:
        scripts_dir = Path(sys.executable).parent
        lines.append(
            f"WARN install 入口点不在 PATH：{'、'.join(missing)}"
            f"（脚本目录应为 {scripts_dir}，或把该目录加入 PATH）"
        )
    else:
        lines.append(f"ok install 入口点齐全（{'、'.join(ENTRYPOINTS)}）")
    return lines


def _check_env_file() -> list[str]:
    """env-file 检测项（#81）：`.env` 实际解析到哪个文件。**不阻断**。"""
    if not _RealConfigManager.LOAD_ENV_FILE:
        return ["skip env-file 本进程禁用了 .env 加载（LOAD_ENV_FILE=False）"]
    env_file = _load_env_file()
    if env_file is None:
        return [
            "WARN env-file 未找到 .env（仓库根与当前目录均无，或未安装 python-dotenv）"
            "——凭据只能来自进程环境"
        ]
    return [f"ok env-file 已加载 {env_file}"]


def _check_standards() -> tuple[list[str], bool]:
    """standards 检测项（#81）：规范库非空（必需，空库时 `fault-review` 会拒绝出结论）。"""
    manager = StandardsManager()
    if manager.rule_count == 0:
        return [f"FAIL standards 规范库为空（{manager.data_dir}）：违规检测没有可比规范"], True
    return [f"ok standards 规范库 {manager.rule_count} 条（{manager.data_dir}）"], False


def _probe_output_writable(target: Path) -> None:
    """真实写一个探针文件来判可写（`os.access` 在 Windows 上不可靠）。"""
    target.mkdir(parents=True, exist_ok=True)
    probe = target / ".fault-review-check-write-probe"
    try:
        probe.write_text("ok", encoding="utf-8")
    finally:
        probe.unlink(missing_ok=True)


def _check_output() -> tuple[list[str], bool]:
    """output 检测项（#81）：产物目录可写（必需，写不进去等于跑不出一单）。"""
    target = DEFAULT_OUTPUT_DIR
    try:
        _probe_output_writable(target)
    except OSError as error:
        return [f"FAIL output 产物目录不可写（{target.resolve()}：{type(error).__name__}）"], True
    return [f"ok output 产物目录可写（{target.resolve()}）"], False


def _check_static_items() -> tuple[list[str], bool]:
    """不依赖网络的静态项：install / env-file / standards / output（#81）。"""
    standards_lines, standards_failed = _check_standards()
    output_lines, output_failed = _check_output()
    return (
        [*_check_install(), *_check_env_file(), *standards_lines, *output_lines],
        standards_failed or output_failed,
    )


@app.command()
def check(
    config_path: Path | None = typer.Option(
        None, "--config", "-c", help="配置档路径；缺省用随包的复盘全链路档 skill_profile.yaml"
    ),
) -> None:
    """前置自检：配置、凭据、网关、模型席位，外加安装形态与规范库/产物目录。

    全部必需项通过退出码 0；任一必需项失败退出码 2（与 review 的前置失败同义）。
    逐行机器可读输出（ok/FAIL/WARN/skip），供 Agent 或脚本判定。
    """
    lines, required_failed = _run_checks(config_path)
    for line in lines:
        typer.echo(line)
    if required_failed:
        typer.echo(_TROUBLESHOOT_HINT, err=True)
        raise typer.Exit(EXIT_REQUIRED_FAILED)
    raise typer.Exit(EXIT_OK)


def _run_checks(config_path: Path | None) -> tuple[list[str], bool]:
    """配置项探测 + 静态项，合并成一份输出行与「是否有必需项失败」。"""
    manager, lines, required_failed = _load_manager(config_path)
    if manager is not None:
        probe_lines, probe_failed = _check_configured_items(manager.get_config())
        lines.extend(probe_lines)
        required_failed = required_failed or probe_failed

    static_lines, static_failed = _check_static_items()
    lines.extend(static_lines)
    return lines, required_failed or static_failed
