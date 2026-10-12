"""自检独立入口 `fault-review-check`（issue #26 REQ-4）。

为什么是独立 console script 而不是 review app 的子命令（架构评审 R2 critical ①）：
`fault-review <单号>` 依赖 typer **单命令直呼**形态——往 review app 里追加
`@app.command()` 会把它翻转为命令组，顶层契约即破坏。故 check 独立注册
（pyproject `[project.scripts]`），与 review **零耦合**：本模块不 import
review_entry，review_entry 也不 import 本模块。

检测项（设计定稿）：
1. `config`：配置档 + 环境变量可加载、可通过校验（必需）；
2. `token`：DEVCLOUD_TOKEN 可拉数——复用 `APIClient.verify_token()` 的轻量探测，
   其抛出的 `AuthenticationError`（凭据类）与 `APIConnectionError`/`ServerError`
   （连通类）天然给出子因分类（必需）；
3. `llm-connect`：仅当 LLM_API_KEY 已配置才探测 OpenAI 兼容网关连通性（必需）；
4. `embedding`：已配 EMBEDDING_API_KEY 才探测，**失败仅 WARN 不阻断**（R1 评审意见：
   嵌入缺失本就有"退化关键词+LLM"的既定降级路径）。

退出码（复用既有语义）：全部必需项通过 = 0；任一必需项失败 = 2（同 review 的
"前置失败"）。输出为机器可读行（`ok/FAIL/WARN/skip <项> <子因(凭据|连通)> <详情>`），
供 Agent 逐行判定；内网不可达时 stderr 附排查指引。
"""

from __future__ import annotations

import asyncio
from pathlib import (
    Path,  # noqa: TC003  Typer 运行时解析注解，Path 不能进 TYPE_CHECKING（实测 CliRunner 注册即 NameError）
)

import httpx
import typer

from src.api.client import APIClient
from src.api.exceptions import APIConnectionError, AuthenticationError, ServerError
from src.cli.review_entry import DEFAULT_PROFILE_PATH
from src.config import ConfigManager, ConfigValidationError

app = typer.Typer(
    name="fault-review-check", help="复盘 skill 前置自检：凭据与连通性探测", add_completion=False
)

#: 探测超时（设计定稿 10s）：挂死的内网端点比报错更可怕，10 秒内必须给结论。
PROBE_TIMEOUT_SECONDS = 10.0

#: 退出码：全部必需项通过。
EXIT_OK = 0
#: 退出码：任一必需项失败（复用既有"前置失败"语义，与 review 的退出码 2 同义）。
EXIT_REQUIRED_FAILED = 2

_TROUBLESHOOT_HINT = (
    "排查指引：确认公司内网可达（VPN/内网 DNS）；"
    "研发云 API 与 LLM 网关地址见使用说明 §2；"
    "凭据过期时 DEVCLOUD_TOKEN 需在研发云重新申请，LLM API_KEY 找平台管理员重发"
)


class _ProbeFailure(Exception):
    """探测失败，`kind` 给出子因分类：`凭据` 或 `连通`（架构评审 R2 minor）。"""

    def __init__(self, kind: str, detail: str) -> None:
        self.kind = kind
        self.detail = detail
        super().__init__(detail)


def _probe_llm_endpoint(base_url: str, api_key: str) -> None:
    """OpenAI 兼容网关轻量连通探测：GET {base_url}/models。

    判定口径：2xx/3xx = 网关可达且凭据有效；401/403 = 凭据类失败；
    5xx / 连接失败 / 超时 = 连通类失败；**404 算连通成功**——部分网关不暴露
    /models 路由，但"服务器应答了 404"本身就证明端点可达、凭据被接受到路由层。
    """
    url = base_url.rstrip("/") + "/models"
    headers = {"Authorization": f"Bearer {api_key}"}
    try:
        resp = httpx.get(url, headers=headers, timeout=PROBE_TIMEOUT_SECONDS)
    except httpx.ConnectError as error:
        raise _ProbeFailure("连通", f"端点不可达（{type(error).__name__}）") from error
    except httpx.TimeoutException as error:
        raise _ProbeFailure("连通", f"连接超时（>{PROBE_TIMEOUT_SECONDS:.0f}s）") from error
    except httpx.HTTPError as error:
        raise _ProbeFailure("连通", f"请求失败（{type(error).__name__}）") from error

    if resp.status_code in (401, 403):
        raise _ProbeFailure("凭据", f"API key 被网关拒绝（HTTP {resp.status_code}）")
    if resp.status_code >= 500:
        raise _ProbeFailure("连通", f"网关服务端错误（HTTP {resp.status_code}）")
    # 其余（200/404 等）：端点可达即认为通过


def _probe_embedding_endpoint(base_url: str, api_key: str) -> None:
    """嵌入服务连通探测（与 LLM 同口径，失败只 WARN）。"""
    url = base_url.rstrip("/") + "/models"
    headers = {"Authorization": f"Bearer {api_key}"}
    try:
        resp = httpx.get(url, headers=headers, timeout=PROBE_TIMEOUT_SECONDS)
    except httpx.HTTPError as error:
        raise _ProbeFailure("连通", f"端点不可达（{type(error).__name__}）") from error
    if resp.status_code >= 500:
        raise _ProbeFailure("连通", f"服务端错误（HTTP {resp.status_code}）")


async def _probe_token(base_url: str, token: str) -> None:
    """研发云令牌探测：直接复用 verify_token 的轻量请求与分类异常。"""
    client = APIClient(base_url=base_url, token=token)
    try:
        client.ensure_client()
        await client.verify_token()
    finally:
        await client.close()


@app.command()
def check(
    config_path: Path | None = typer.Option(
        None, "--config", "-c", help="配置档路径；缺省用随包的复盘全链路档 skill_profile.yaml"
    ),
) -> None:
    """前置自检：配置可加载、研发云令牌可拉数、LLM 网关连通（可选嵌入探测）。

    全部必需项通过退出码 0；任一必需项失败退出码 2（与 review 的前置失败同义）。
    逐行机器可读输出（ok/FAIL/WARN/skip），供 Agent 或脚本判定。
    """
    lines: list[str] = []
    required_failed = False

    # ---- config：配置可加载（必需）----
    profile = config_path or (DEFAULT_PROFILE_PATH if DEFAULT_PROFILE_PATH.is_file() else None)
    manager: ConfigManager | None = None
    try:
        manager = ConfigManager(profile)
        manager.load(validate=True)
    except ConfigValidationError as error:
        lines.append(f"FAIL config 凭据类 配置校验未通过（{len(error.errors)} 项，见下方明细）")
        required_failed = True
        for item in error.errors:
            lines.append(f"  - {item}")
    except ValueError as error:
        lines.append(f"FAIL config 凭据类 配置错误（{error}）")
        required_failed = True

    cfg = manager.get_config() if manager is not None else None

    # ---- token：研发云令牌可拉数（必需）----
    if cfg is not None:
        token = cfg.api.api_key
        if not token:
            lines.append("FAIL token 凭据类 DEVCLOUD_TOKEN 未配置")
            required_failed = True
        else:
            try:
                asyncio.run(_probe_token(cfg.api.base_url, token))
            except AuthenticationError as error:
                lines.append(f"FAIL token 凭据类 {error}")
                required_failed = True
            except (APIConnectionError, ServerError) as error:
                lines.append(f"FAIL token 连通类 {error}")
                required_failed = True
            except Exception as error:  # noqa: BLE001 自检自身不许崩：未分类异常按连通类上报
                lines.append(f"FAIL token 连通类 未分类异常（{type(error).__name__}）")
                required_failed = True
            else:
                lines.append("ok token 凭据有效")

        # ---- llm-connect：配了 API_KEY 才探测（探测时必需）----
        llm_key = cfg.llm.api_key
        llm_base = cfg.llm.base_url
        if not llm_key:
            lines.append("skip llm-connect LLM_API_KEY 未配置（--no-llm 跑规则初筛不受影响）")
        elif not llm_base:
            lines.append(
                "FAIL llm-connect 凭据类 LLM_API_KEY 已配置但 LLM_BASE_URL 为空（fail-closed 口径）"
            )
            required_failed = True
        else:
            try:
                _probe_llm_endpoint(llm_base, llm_key)
            except _ProbeFailure as failure:
                lines.append(f"FAIL llm-connect {failure.kind}类 {failure.detail}")
                required_failed = True
            else:
                lines.append(f"ok llm-connect 网关可达（{llm_base}）")

        # ---- embedding：失败仅 WARN，不阻断 ----
        emb_key = cfg.embedding.api_key
        emb_base = cfg.embedding.base_url
        if not emb_key:
            lines.append("skip embedding EMBEDDING_API_KEY 未配置（规范匹配自动退化关键词+LLM）")
        elif not emb_base:
            lines.append("skip embedding 未配置自定义端点（官方/本地通道），跳过连通探测")
        else:
            try:
                _probe_embedding_endpoint(emb_base, emb_key)
            except _ProbeFailure as failure:
                lines.append(
                    f"WARN embedding {failure.kind}类 {failure.detail}"
                    "（不影响复盘：规范匹配已退化为关键词+LLM 通道）"
                )
            else:
                lines.append(f"ok embedding 端点可达（{emb_base}）")

    for line in lines:
        typer.echo(line)
    if required_failed:
        typer.echo(_TROUBLESHOOT_HINT, err=True)
        raise typer.Exit(EXIT_REQUIRED_FAILED)
    raise typer.Exit(EXIT_OK)
