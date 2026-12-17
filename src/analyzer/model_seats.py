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
  实现已拆到 `src/analyzer/seat_probe.py`（2026-12-17，本模块仍 re-import 它的
  错误类型与常量供目录审计使用）。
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
from src.analyzer.seat_probe import (
    _PROBE_KWARGS,
    PROBE_TIMEOUT_SECONDS,
    SeatProbeError,
    _text,
    normalize_base_url,
)

if TYPE_CHECKING:
    from src.config.models import (
        AppConfig,
        ConclusionReviewConfig,
        DelphiReviewConfig,
        EmbeddingConfig,
        LLMConfig,
        ReviewerConfig,
    )


#: 本仓判"内部部署"的归属标记（匹配网关目录的 `owned_by` 或 `vendor`）。
#: 可用 `INTERNAL_MODEL_OWNERS` 覆盖，其它网关的命名不同时才需要改。
DEFAULT_INTERNAL_OWNERS: tuple[str, ...] = ("本地部署模型", "LOCAL")

#: 目录候选路径：控制台目录优先（带结构化归属），旧版网关回落 OpenAI 兼容清单。
CATALOG_PATHS: tuple[str, ...] = ("/api/user/models", "/v1/models")

#: 与 `src/embedding/generator._LOCAL_PROVIDERS` 同口径（那边在大依赖模块里，
#: 自检链路不 import 它——否则为了一个两元素集合就把 numpy/OpenAI SDK 拉进来）。
#: 漂移由 `tests/analyzer/test_model_seats.py` 锁住。
LOCAL_EMBEDDING_PROVIDERS: frozenset[str] = frozenset({"local", "sentence-transformers"})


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
    seats.extend(_review_seats("违规复审", review, llm))
    seats.extend(_review_seats("结论复审", review.conclusion_review, llm))

    embedding = _embedding_seat(config.embedding)
    if embedding is not None:
        seats.append(embedding)
    return seats


def _review_seats(
    kind: str, review: DelphiReviewConfig | ConclusionReviewConfig, llm: LLMConfig
) -> list[ModelSeat]:
    """复审席位——未启用的复审不占席位（否则会给没跑的链路发探测请求）。"""
    return _reviewer_seats(kind, review.reviewers, llm) if review.enabled else []


def _embedding_seat(embedding: EmbeddingConfig) -> ModelSeat | None:
    """向量召回席位：本地 provider 不建 HTTP client（原文不出机器），没有要校验的席位；
    其余 provider 只要配了 key 就会把故障文本发到远端。"""
    if embedding.provider in LOCAL_EMBEDDING_PROVIDERS or not embedding.api_key.strip():
        return None
    return ModelSeat(
        "规范向量召回",
        embedding.model,
        embedding.base_url,
        embedding.api_key,
        chat=False,
    )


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


def _catalog_items(response: httpx.Response) -> dict[str, dict[str, Any]] | None:
    """把目录响应解成 {model_id: item}；形状不认识时返回 None（继续试下一个路径）。"""
    try:
        data = response.json()
    except ValueError:
        return None
    raw = _catalog_list(data)
    if raw is None:
        return None
    return _catalog_index(raw) or None


def _catalog_list(data: Any) -> list[Any] | None:
    """剥掉 `{"data": ...}` 与 `{"models": [...]}`/`{"items": [...]}` 的包装层。"""
    raw: Any = data.get("data") if isinstance(data, dict) else data
    if isinstance(raw, dict):  # 兼容 {"data": {"models": [...]}}
        raw = raw.get("models") or raw.get("items")
    return raw if isinstance(raw, list) else None


def _catalog_index(raw: list[Any]) -> dict[str, dict[str, Any]]:
    items: dict[str, dict[str, Any]] = {}
    for item in raw:
        if not isinstance(item, dict):
            continue
        model_id = _catalog_id(item)
        if model_id:
            items[model_id] = item
    return items


def _catalog_id(item: dict[str, Any]) -> str:
    """目录条目的模型名：控制台用 `id`，旧网关用 `model`/`name`。"""
    return _text(item.get("id")) or _text(item.get("model")) or _text(item.get("name"))


def fetch_catalog(base_url: str, api_key: str) -> dict[str, dict[str, Any]]:
    """取网关模型目录：`/api/user/models` 优先，回落 `/v1/models`。

    两个路径都拿不到可解析清单时抛 `SeatProbeError`——调用方**不得**把它当作通过。
    """
    if not base_url.strip():
        raise SeatProbeError("路由", "未配置 base_url，无法定位模型目录")
    headers = {"Authorization": f"Bearer {api_key}"}
    last_error = ""
    for path in CATALOG_PATHS:
        items, last_error = _catalog_at(base_url, path, headers, last_error)
        if items is not None:
            return items
    raise SeatProbeError("连通", f"模型目录不可达（{last_error or '无候选路径可用'}）")


def _catalog_at(
    base_url: str, path: str, headers: dict[str, str], last_error: str
) -> tuple[dict[str, dict[str, Any]] | None, str]:
    """取单条候选路径的目录；(None, 新的 last_error) 表示换下一条路径。

    401/403 直接抛：凭据问题是全局的，换个路径也是同一个 key。
    """
    url = normalize_base_url(base_url) + path
    try:
        response = httpx.get(
            url,
            headers=headers,
            timeout=PROBE_TIMEOUT_SECONDS,
            **_PROBE_KWARGS,  # type: ignore[arg-type]
        )
    except httpx.HTTPError as error:
        return None, f"{path} 请求失败（{type(error).__name__}）"
    if response.status_code in (401, 403):
        raise SeatProbeError("凭据", f"模型目录鉴权失败（HTTP {response.status_code}）")
    if not 200 <= response.status_code < 300:
        return None, f"{path} 返回 HTTP {response.status_code}"
    items = _catalog_items(response)
    if items is None:
        return None, f"{path} 的响应不是可识别的模型清单"
    return items, last_error


def _owner_of(item: dict[str, Any]) -> str:
    """目录里的归属字段：`owned_by` 优先，回落控制台的 `vendor`。"""
    return _text(item.get("owned_by")) or _text(item.get("vendor"))


def _is_internal(owner: str, allowed: list[str]) -> bool:
    folded = owner.casefold()
    return any(folded == marker.casefold() for marker in allowed if marker)


CatalogFetcher = Callable[[str, str], "dict[str, dict[str, Any]]"]


@dataclass
class _Catalogs:
    """按 `base_url` 归并的目录缓存：免得同一网关的多个席位各拉一遍。"""

    items: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)


def audit_seats(config: AppConfig, *, fetch: CatalogFetcher = fetch_catalog) -> SeatAudit:
    """逐个席位查目录归属；目录/条目缺失一律记为"无法判定"。"""
    seats = collect_seats(config)
    allowed = list(config.llm.internal_model_owners) or list(DEFAULT_INTERNAL_OWNERS)
    catalogs = _load_catalogs(seats, fetch)
    return SeatAudit(
        verdicts=[_seat_verdict(seat, catalogs, allowed) for seat in seats],
        catalog_errors=[
            f"{base_url or '(未配置 base_url)'}：{detail}"
            for base_url, detail in catalogs.errors.items()
        ],
    )


def _load_catalogs(seats: list[ModelSeat], fetch: CatalogFetcher) -> _Catalogs:
    catalogs = _Catalogs()
    for seat in seats:
        cache_key = normalize_base_url(seat.base_url)
        if cache_key not in catalogs.items:
            _fill_catalog(catalogs, cache_key, seat, fetch)
    return catalogs


def _fill_catalog(
    catalogs: _Catalogs, cache_key: str, seat: ModelSeat, fetch: CatalogFetcher
) -> None:
    """拉一次目录；失败记在 `errors` 里（空目录 + 原因），不当成合规也不当成外部。"""
    try:
        catalogs.items[cache_key] = fetch(seat.base_url, seat.api_key)
    except SeatProbeError as error:
        catalogs.items[cache_key] = {}
        catalogs.errors[cache_key] = error.detail


def _seat_verdict(seat: ModelSeat, catalogs: _Catalogs, allowed: list[str]) -> SeatVerdict:
    cache_key = normalize_base_url(seat.base_url)
    entry = catalogs.items[cache_key].get(seat.model)
    if entry is None:
        return SeatVerdict(seat, "", None, _missing_reason(cache_key, catalogs.errors))
    owner = _owner_of(entry)
    if not owner:
        return SeatVerdict(seat, "", None, "目录未声明 owned_by/vendor，无法判定归属")
    return SeatVerdict(seat, owner, _is_internal(owner, allowed))


def _missing_reason(cache_key: str, errors: dict[str, str]) -> str:
    if cache_key in errors:
        return "模型目录不可达，无法核对归属"
    return "模型不在网关目录中，无法核对归属"


def format_verdict(verdict: SeatVerdict) -> str:
    """把判定渲染成一句人读文本（自检行与入口报错共用，避免两处措辞漂移）。"""
    seat = verdict.seat
    if verdict.internal is False:
        return (
            f"{seat.purpose}（{seat.model}）配到外部渠道模型（归属：{verdict.owner or '未声明'}）"
        )
    return f"{seat.purpose}（{seat.model}）{verdict.reason}"
