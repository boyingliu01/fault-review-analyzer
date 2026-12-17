"""席位探测：对一个模型席位做最小对话探测，并给出端点规范形。

从 `src/analyzer/model_seats.py` 拆出（2026-12-17，Gate 4 `many-exports`）：
原文件同时装着"席位数据 + 目录审计"与"发一次探测请求"两半，公开符号 12 个
超过 10 的门槛。本模块收拢探测一族（错误类型、超时/直连常量、端点规范化、
探测实现）。

依赖是**单向**的：`model_seats` 在运行时 import 本模块（`SeatProbeError`、
`_text`、`PROBE_TIMEOUT_SECONDS`、`_PROBE_KWARGS`、`normalize_base_url`），
本模块对 `ModelSeat` 只有 TYPE_CHECKING 注解引用——不成环。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import httpx

if TYPE_CHECKING:
    from src.analyzer.model_seats import ModelSeat

#: 探测超时：挂死的内网端点比报错更可怕，10 秒内必须给结论（与自检的其他探测同口径）。
PROBE_TIMEOUT_SECONDS = 10.0

#: 同 `review_check._PROBE_KWARGS`：探测直连、不读系统代理（Windows 注册表代理会让
#: 内网网关表现为 `ConnectError`，见该模块的实测记录）。
_PROBE_KWARGS: dict[str, object] = {"trust_env": False}


class SeatProbeError(Exception):
    """席位探测失败。`kind` 是子因分类：`凭据` / `路由` / `连通`。"""

    def __init__(self, kind: str, detail: str) -> None:
        self.kind = kind
        self.detail = detail
        super().__init__(detail)


def normalize_base_url(base_url: str) -> str:
    """探测用的端点前缀，兼容带/不带 `/v1` 两种 `base_url` 写法。

    LLM 的 `base_url` 按 OpenAI SDK 语义**不含** `/v1`（探测自己补），但嵌入端点
    在本仓 `.env.example` 里就是 `.../gpt-proxy/v1`。两种写法都要拼出同一个目录/对话
    地址，否则同一网关的嵌入席位会拿到 `.../v1/api/user/models` 这种 404 路径，
    被判成"目录不可达"——那是误报。
    """
    base = base_url.strip().rstrip("/")
    return base[: -len("/v1")] if base.endswith("/v1") else base


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _error_fields(response: httpx.Response) -> tuple[str, str, str]:
    """取网关错误体的 (message, type, param)；不可解析时全空。"""
    try:
        data = response.json()
    except ValueError:
        return "", "", ""
    if not isinstance(data, dict):
        return "", "", ""
    error = data.get("error")
    if isinstance(error, dict):
        return _text(error.get("message")), _text(error.get("type")), _text(error.get("param"))
    return _text(data.get("message")), _text(data.get("type")), _text(data.get("code"))


def _raise_on_chat_status(response: httpx.Response) -> None:
    """对话探测的状态码判定（#77 的判定表）。"""
    if 200 <= response.status_code < 300:
        return
    raise _chat_status_error(response)


def _chat_status_error(response: httpx.Response) -> SeatProbeError:
    status = response.status_code
    if status in (401, 403):
        return SeatProbeError("凭据", f"API key 被网关拒绝（HTTP {status}）")
    if status == 404:
        return SeatProbeError("路由", "模型不存在或网关未挂载该模型（HTTP 404）")
    return _chat_rejection(response)


def _chat_rejection(response: httpx.Response) -> SeatProbeError:
    """503 路由策略与其余 5xx/4xx 的兜底分类。"""
    message, error_type, error_param = _error_fields(response)
    status = response.status_code
    suffix = f"：{message}" if message else ""
    if _route_policy_error(status, error_type, error_param):
        return SeatProbeError(
            "路由", f"模型不可路由（{message or 'route_policy_error'}，HTTP 503）"
        )
    if status >= 500:
        return SeatProbeError("连通", f"网关服务端错误（HTTP {status}{suffix}）")
    return SeatProbeError("路由", f"网关拒绝该模型的请求（HTTP {status}{suffix}）")


def _route_policy_error(status: int, error_type: str, error_param: str) -> bool:
    if status != 503:
        return False
    return "no_eligible_route" in error_param or "route_policy_error" in error_type


def probe_chat(seat: ModelSeat) -> None:
    """对席位做一次最小对话探测（`max_tokens=1`），失败抛 `SeatProbeError`。"""
    url = normalize_base_url(seat.base_url) + "/v1/chat/completions"
    payload = {
        "model": seat.model,
        "messages": [{"role": "user", "content": "ping"}],
        "max_tokens": 1,
    }
    headers = {"Authorization": f"Bearer {seat.api_key}"}
    try:
        response = httpx.post(
            url,
            json=payload,
            headers=headers,
            timeout=PROBE_TIMEOUT_SECONDS,
            **_PROBE_KWARGS,  # type: ignore[arg-type]
        )
    except httpx.ConnectError as error:
        raise SeatProbeError("连通", f"端点不可达（{type(error).__name__}）") from error
    except httpx.TimeoutException as error:
        raise SeatProbeError("连通", f"连接超时（>{PROBE_TIMEOUT_SECONDS:.0f}s）") from error
    except httpx.HTTPError as error:
        raise SeatProbeError("连通", f"请求失败（{type(error).__name__}）") from error
    _raise_on_chat_status(response)
