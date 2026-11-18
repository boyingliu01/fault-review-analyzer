"""模型席位治理：对话可用性探测（#77）与席位归属校验（#87）。

两个缺陷同源：`fault-review-check` 只证明"网关可达、key 被接受"，不能证明
**配置的模型真能对话**（#77：`/v1/models` 里有的模型仍可能 503
`no_eligible_route`），也不能证明**数据只去了本地部署席位**（#87：同一网关同时挂着
本地席位与按量计费的商用渠道，配错模型没有任何提示）。

本模块是这两条判据的唯一实现，自检（`src/cli/review_check.py`）与运行入口
（`src/cli/review_entry.py`）共用：

- `collect_seats()`：枚举**实际生效**的模型席位。复审席位不是从 `.env` 读的，
  而是配置档/代码默认值 + 继承主模型（`ReviewerConfig.model` 空 = `llm.model`），
  这里按同一继承口径展开，避免"自检修的是 A、跑的是 B"。
- `probe_chat()`：`POST {base}/v1/chat/completions`（`max_tokens=1`）的最小对话探测，
  按状态码分类：401/403 凭据、404/503 `route_policy_error` 路由、5xx/网络 连通。
- `fetch_catalog()` / `audit_seats()`：取网关模型目录的 `owned_by`/`vendor` 判归属。
  目录优先走控制台的 `/api/user/models`（结构化字段），旧网关回落 `/v1/models`。

判据口径（#87）：**拿不到证据 ≠ 合规**。目录不可达、模型不在目录中、目录未声明归属，
一律记为"无法判定"，由调用方按 `REQUIRE_INTERNAL_MODEL` 决定阻断（默认阻断）。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import httpx

# DEFAULT_VISION_MODEL 从这里转出：自检的视觉席位与运行链路共用同一默认值，
# 调用方（含测试）历来按 `model_seats.DEFAULT_VISION_MODEL` 取。
from src.analyzer.image_evidence import DEFAULT_VISION_MODEL as DEFAULT_VISION_MODEL
from src.analyzer.image_evidence import resolve_vision_model

if TYPE_CHECKING:
    from src.config.models import AppConfig, LLMConfig, ReviewerConfig

#: 探测超时：挂死的内网端点比报错更可怕，10 秒内必须给结论（与自检的其他探测同口径）。
PROBE_TIMEOUT_SECONDS = 10.0

#: 同 `review_check._PROBE_KWARGS`：探测直连、不读系统代理（Windows 注册表代理会让
#: 内网网关表现为 `ConnectError`，见该模块的实测记录）。
_PROBE_KWARGS: dict[str, object] = {"trust_env": False}

#: 本仓判"内部部署"的归属标记（匹配网关目录的 `owned_by` 或 `vendor`）。
#: 可用 `INTERNAL_MODEL_OWNERS` 覆盖，其它网关的命名不同时才需要改。
DEFAULT_INTERNAL_OWNERS: tuple[str, ...] = ("本地部署模型", "LOCAL")

#: 目录候选路径：控制台目录优先（带结构化归属），旧版网关回落 OpenAI 兼容清单。
CATALOG_PATHS: tuple[str, ...] = ("/api/user/models", "/v1/models")

#: 与 `src/embedding/generator._LOCAL_PROVIDERS` 同口径（那边在大依赖模块里，
#: 自检链路不 import 它——否则为了一个两元素集合就把 numpy/OpenAI SDK 拉进来）。
#: 漂移由 `tests/analyzer/test_model_seats.py` 锁住。
LOCAL_EMBEDDING_PROVIDERS: frozenset[str] = frozenset({"local", "sentence-transformers"})


class SeatProbeError(Exception):
    """席位探测失败。`kind` 是子因分类：`凭据` / `路由` / `连通`。"""

    def __init__(self, kind: str, detail: str) -> None:
        self.kind = kind
        self.detail = detail
        super().__init__(detail)


@dataclass(frozen=True)
class ModelSeat:
    """一个实际生效的模型席位。

    `chat=True` 表示它走 `chat/completions`（可做对话探测）；嵌入席位为 False——
    拿嵌入模型去对话探测只会得到一个与配置无关的 400/404。
    """

    purpose: str
    model: str
    base_url: str
    api_key: str
    chat: bool = True


@dataclass(frozen=True)
class SeatVerdict:
    """单个席位的归属判定。`internal=None` 表示**无法判定**（不是"合规"）。"""

    seat: ModelSeat
    owner: str
    internal: bool | None
    reason: str = ""


@dataclass
class SeatAudit:
    """一次席位审计的结果：逐席位判定 + 目录获取失败的原因。"""

    verdicts: list[SeatVerdict] = field(default_factory=list)
    catalog_errors: list[str] = field(default_factory=list)

    @property
    def external(self) -> list[SeatVerdict]:
        return [v for v in self.verdicts if v.internal is False]

    @property
    def unknown(self) -> list[SeatVerdict]:
        return [v for v in self.verdicts if v.internal is None]

    @property
    def blocking(self) -> list[SeatVerdict]:
        """按 fail-closed 口径需要阻断的席位：外部渠道 + 无法判定。"""
        return [*self.external, *self.unknown]


def normalize_base_url(base_url: str) -> str:
    """探测用的端点前缀，兼容带/不带 `/v1` 两种 `base_url` 写法。

    LLM 的 `base_url` 按 OpenAI SDK 语义**不含** `/v1`（探测自己补），但嵌入端点
    在本仓 `.env.example` 里就是 `.../gpt-proxy/v1`。两种写法都要拼出同一个目录/对话
    地址，否则同一网关的嵌入席位会拿到 `.../v1/api/user/models` 这种 404 路径，
    被判成"目录不可达"——那是误报。
    """
    base = base_url.strip().rstrip("/")
    return base[: -len("/v1")] if base.endswith("/v1") else base


def _seat_key(seat: ModelSeat) -> tuple[str, str, str]:
    return seat.model, normalize_base_url(seat.base_url), seat.api_key


def collect_seats(config: AppConfig) -> list[ModelSeat]:
    """枚举实际生效的模型席位（无 LLM 凭据时为空——不会给空 key 发任何请求）。"""
    llm = config.llm
    if not llm.api_key.strip():
        return []

    seats = [
        ModelSeat("主分析", llm.model, llm.base_url, llm.api_key),
        # 视觉读图与主分析共用 llm 的凭据与端点（ImageEvidenceExtractor 的既定行为）。
        # 模型名与运行链路共用同一解析口径（#83：`llm.vision_model` 空 = 内置默认），
        # 否则自检修的席位与读图实际用的席位各说各话。
        ModelSeat(
            "视觉读图", resolve_vision_model("", llm.vision_model), llm.base_url, llm.api_key
        ),
    ]

    review = config.review
    if review.enabled:
        seats.extend(_reviewer_seats("违规复审", review.reviewers, llm))
    if review.conclusion_review.enabled:
        seats.extend(_reviewer_seats("结论复审", review.conclusion_review.reviewers, llm))

    embedding = config.embedding
    # 本地 provider 不建 HTTP client（原文不出机器），没有需要校验的席位；
    # 其余 provider 只要配了 key 就会把故障文本发到远端。
    if embedding.provider not in LOCAL_EMBEDDING_PROVIDERS and embedding.api_key.strip():
        seats.append(
            ModelSeat(
                "规范向量召回",
                embedding.model,
                embedding.base_url,
                embedding.api_key,
                chat=False,
            )
        )
    return seats


def _reviewer_seats(kind: str, reviewers: list[ReviewerConfig], llm: LLMConfig) -> list[ModelSeat]:
    """复审席位按评审器同一继承口径展开（空 model/base_url/api_key = 继承主配置）。"""
    return [
        ModelSeat(
            f"{kind}[{rc.persona}]",
            rc.model or llm.model,
            rc.base_url or llm.base_url,
            rc.api_key or llm.api_key,
        )
        for rc in reviewers
    ]


def distinct_chat_probes(seats: list[ModelSeat]) -> list[ModelSeat]:
    """同一 (model, base_url, api_key) 只探测一次——Skill 档的 7 个席位通常共享主模型。"""
    seen: dict[tuple[str, str, str], ModelSeat] = {}
    for seat in seats:
        if seat.chat:
            seen.setdefault(_seat_key(seat), seat)
    return list(seen.values())


def seats_sharing(seat: ModelSeat, seats: list[ModelSeat]) -> list[ModelSeat]:
    """与 `seat` 共用同一探测目标的全部席位（失败时用来点名用途）。"""
    key = _seat_key(seat)
    return [s for s in seats if _seat_key(s) == key]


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
    status = response.status_code
    if 200 <= status < 300:
        return
    message, error_type, error_param = _error_fields(response)
    suffix = f"：{message}" if message else ""
    if status in (401, 403):
        raise SeatProbeError("凭据", f"API key 被网关拒绝（HTTP {status}）")
    if status == 404:
        raise SeatProbeError("路由", "模型不存在或网关未挂载该模型（HTTP 404）")
    if status == 503 and ("no_eligible_route" in error_param or "route_policy_error" in error_type):
        raise SeatProbeError("路由", f"模型不可路由（{message or 'route_policy_error'}，HTTP 503）")
    if status >= 500:
        raise SeatProbeError("连通", f"网关服务端错误（HTTP {status}{suffix}）")
    raise SeatProbeError("路由", f"网关拒绝该模型的请求（HTTP {status}{suffix}）")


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


def _catalog_items(response: httpx.Response) -> dict[str, dict[str, Any]] | None:
    """把目录响应解成 {model_id: item}；形状不认识时返回 None（继续试下一个路径）。"""
    try:
        data = response.json()
    except ValueError:
        return None
    raw: Any = data.get("data") if isinstance(data, dict) else data
    if isinstance(raw, dict):  # 兼容 {"data": {"models": [...]}}
        raw = raw.get("models") or raw.get("items")
    if not isinstance(raw, list):
        return None
    items: dict[str, dict[str, Any]] = {}
    for item in raw:
        if not isinstance(item, dict):
            continue
        model_id = _text(item.get("id")) or _text(item.get("model")) or _text(item.get("name"))
        if model_id:
            items[model_id] = item
    return items or None


def fetch_catalog(base_url: str, api_key: str) -> dict[str, dict[str, Any]]:
    """取网关模型目录：`/api/user/models` 优先，回落 `/v1/models`。

    两个路径都拿不到可解析清单时抛 `SeatProbeError`——调用方**不得**把它当作通过。
    """
    if not base_url.strip():
        raise SeatProbeError("路由", "未配置 base_url，无法定位模型目录")
    headers = {"Authorization": f"Bearer {api_key}"}
    last_error = ""
    for path in CATALOG_PATHS:
        url = normalize_base_url(base_url) + path
        try:
            response = httpx.get(
                url,
                headers=headers,
                timeout=PROBE_TIMEOUT_SECONDS,
                **_PROBE_KWARGS,  # type: ignore[arg-type]
            )
        except httpx.HTTPError as error:
            last_error = f"{path} 请求失败（{type(error).__name__}）"
            continue
        if response.status_code in (401, 403):
            raise SeatProbeError("凭据", f"模型目录鉴权失败（HTTP {response.status_code}）")
        if not 200 <= response.status_code < 300:
            last_error = f"{path} 返回 HTTP {response.status_code}"
            continue
        items = _catalog_items(response)
        if items is None:
            last_error = f"{path} 的响应不是可识别的模型清单"
            continue
        return items
    raise SeatProbeError("连通", f"模型目录不可达（{last_error or '无候选路径可用'}）")


def _owner_of(item: dict[str, Any]) -> str:
    """目录里的归属字段：`owned_by` 优先，回落控制台的 `vendor`。"""
    return _text(item.get("owned_by")) or _text(item.get("vendor"))


def _is_internal(owner: str, allowed: list[str]) -> bool:
    folded = owner.casefold()
    return any(folded == marker.casefold() for marker in allowed if marker)


CatalogFetcher = Callable[[str, str], "dict[str, dict[str, Any]]"]


def audit_seats(config: AppConfig, *, fetch: CatalogFetcher = fetch_catalog) -> SeatAudit:
    """逐个席位查目录归属；目录/条目缺失一律记为"无法判定"。"""
    audit = SeatAudit()
    seats = collect_seats(config)
    allowed = list(config.llm.internal_model_owners) or list(DEFAULT_INTERNAL_OWNERS)
    catalogs: dict[str, dict[str, dict[str, Any]]] = {}
    errors: dict[str, str] = {}

    for seat in seats:
        cache_key = normalize_base_url(seat.base_url)
        if cache_key not in catalogs:
            try:
                catalogs[cache_key] = fetch(seat.base_url, seat.api_key)
            except SeatProbeError as error:
                catalogs[cache_key] = {}
                errors[cache_key] = error.detail
        entry = catalogs[cache_key].get(seat.model)
        if entry is None:
            reason = (
                "模型目录不可达，无法核对归属"
                if cache_key in errors
                else "模型不在网关目录中，无法核对归属"
            )
            audit.verdicts.append(SeatVerdict(seat, "", None, reason))
            continue
        owner = _owner_of(entry)
        if not owner:
            audit.verdicts.append(
                SeatVerdict(seat, "", None, "目录未声明 owned_by/vendor，无法判定归属")
            )
            continue
        audit.verdicts.append(SeatVerdict(seat, owner, _is_internal(owner, allowed)))

    audit.catalog_errors = [
        f"{base_url or '(未配置 base_url)'}：{detail}" for base_url, detail in errors.items()
    ]
    return audit


def format_verdict(verdict: SeatVerdict) -> str:
    """把判定渲染成一句人读文本（自检行与入口报错共用，避免两处措辞漂移）。"""
    seat = verdict.seat
    if verdict.internal is False:
        return (
            f"{seat.purpose}（{seat.model}）配到外部渠道模型（归属：{verdict.owner or '未声明'}）"
        )
    return f"{seat.purpose}（{seat.model}）{verdict.reason}"
