"""席位治理模块（#77 / #87）的判据测试。

锁三类语义：
- `probe_chat`：401/403 凭据、404 与 503 route_policy 路由、5xx/网络 连通、2xx 通过；
- `fetch_catalog`：`/api/user/models` 优先、`/v1/models` 回落、鉴权失败与不可达都抛错；
- `audit_seats`：继承口径（复审席位空 model = 主模型）、归属判定、缺目录/缺条目判"无法判定"。
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

import src.analyzer.model_seats as model_seats
from src.analyzer.model_seats import (
    DEFAULT_INTERNAL_OWNERS,
    LOCAL_EMBEDDING_PROVIDERS,
    ModelSeat,
    SeatProbeError,
    audit_seats,
    collect_seats,
    distinct_chat_probes,
    fetch_catalog,
)
from src.analyzer.seat_probe import probe_chat
from src.config.models import AppConfig, EmbeddingConfig, LLMConfig, ReviewerConfig


def _response(status: int, payload: Any = None) -> httpx.Response:
    return httpx.Response(status, json=payload, request=httpx.Request("POST", "http://x"))


def _seat(model: str = "local-a", **kwargs: Any) -> ModelSeat:
    return ModelSeat(
        purpose=kwargs.get("purpose", "主分析"),
        model=model,
        base_url=kwargs.get("base_url", "https://gw.invalid"),
        api_key=kwargs.get("api_key", "k"),
        chat=kwargs.get("chat", True),
    )


def _cfg(**llm_kwargs: Any) -> AppConfig:
    return AppConfig(
        llm=LLMConfig(
            model=llm_kwargs.pop("model", "local-a"),
            api_key=llm_kwargs.pop("api_key", "k"),
            base_url=llm_kwargs.pop("base_url", "https://gw.invalid"),
            **llm_kwargs,
        )
    )


class TestNormalizeBaseUrl:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("https://gw.invalid/gpt-proxy", "https://gw.invalid/gpt-proxy"),
            ("https://gw.invalid/gpt-proxy/", "https://gw.invalid/gpt-proxy"),
            ("https://gw.invalid/gpt-proxy/v1", "https://gw.invalid/gpt-proxy"),
            ("https://gw.invalid/gpt-proxy/v1/", "https://gw.invalid/gpt-proxy"),
        ],
    )
    def test_v1_suffix_is_stripped(self, raw: str, expected: str) -> None:
        assert model_seats.normalize_base_url(raw) == expected


class TestProbeChat:
    def test_v1_suffixed_base_url_is_not_doubled(self, monkeypatch: pytest.MonkeyPatch) -> None:
        captured: dict[str, Any] = {}

        def _post(url: str, **kwargs: Any) -> httpx.Response:
            captured["url"] = url
            return _response(200, {})

        monkeypatch.setattr(model_seats.httpx, "post", _post)
        probe_chat(_seat("local-a", base_url="https://gw.invalid/v1"))
        assert captured["url"] == "https://gw.invalid/v1/chat/completions"

    def test_payload_is_minimal_and_targets_chat_completions(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: dict[str, Any] = {}

        def _post(url: str, **kwargs: Any) -> httpx.Response:
            captured["url"] = url
            captured.update(kwargs)
            return _response(200, {"choices": [{"message": {"content": ""}}]})

        monkeypatch.setattr(model_seats.httpx, "post", _post)
        probe_chat(_seat("local-a"))
        assert captured["url"] == "https://gw.invalid/v1/chat/completions"
        assert captured["json"]["model"] == "local-a"
        assert captured["json"]["max_tokens"] == 1
        assert captured["headers"]["Authorization"] == "Bearer k"
        assert captured["trust_env"] is False, "探测必须绕过系统代理（同自检其他探测）"

    @pytest.mark.parametrize(("status", "kind"), [(401, "凭据"), (403, "凭据"), (404, "路由")])
    def test_status_classification(
        self, monkeypatch: pytest.MonkeyPatch, status: int, kind: str
    ) -> None:
        monkeypatch.setattr(model_seats.httpx, "post", lambda *_a, **_k: _response(status, {}))
        with pytest.raises(SeatProbeError) as excinfo:
            probe_chat(_seat())
        assert excinfo.value.kind == kind

    def test_route_policy_error_is_routing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """#77 的原始形态：/v1/models 可见但 chat 回 503 no_eligible_route。"""
        body = {
            "error": {
                "message": "没有合格的系统线路",
                "type": "route_policy_error",
                "param": "no_eligible_route",
                "code": "503",
            }
        }
        monkeypatch.setattr(model_seats.httpx, "post", lambda *_a, **_k: _response(503, body))
        with pytest.raises(SeatProbeError) as excinfo:
            probe_chat(_seat("local-a"))
        assert excinfo.value.kind == "路由"
        assert "没有合格的系统线路" in excinfo.value.detail

    def test_plain_503_is_connectivity(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(model_seats.httpx, "post", lambda *_a, **_k: _response(503, {}))
        with pytest.raises(SeatProbeError) as excinfo:
            probe_chat(_seat())
        assert excinfo.value.kind == "连通"

    def test_other_client_error_is_routing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            model_seats.httpx,
            "post",
            lambda *_a, **_k: _response(400, {"error": {"message": "bad"}}),
        )
        with pytest.raises(SeatProbeError) as excinfo:
            probe_chat(_seat())
        assert excinfo.value.kind == "路由"
        assert "400" in excinfo.value.detail

    def test_connect_error_is_connectivity(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _raise(*_args: Any, **_kwargs: Any) -> None:
            raise httpx.ConnectError("refused")

        monkeypatch.setattr(model_seats.httpx, "post", _raise)
        with pytest.raises(SeatProbeError) as excinfo:
            probe_chat(_seat())
        assert excinfo.value.kind == "连通"

    def test_timeout_is_connectivity(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _raise(*_args: Any, **_kwargs: Any) -> None:
            raise httpx.TimeoutException("timed out")

        monkeypatch.setattr(model_seats.httpx, "post", _raise)
        with pytest.raises(SeatProbeError) as excinfo:
            probe_chat(_seat())
        assert excinfo.value.kind == "连通"


class TestFetchCatalog:
    def test_prefers_console_catalog(self, monkeypatch: pytest.MonkeyPatch) -> None:
        urls: list[str] = []

        def _get(url: str, **_kwargs: Any) -> httpx.Response:
            urls.append(url)
            return _response(200, {"data": [{"id": "local-a", "owned_by": "本地部署模型"}]})

        monkeypatch.setattr(model_seats.httpx, "get", _get)
        items = fetch_catalog("https://gw.invalid", "k")
        assert list(items) == ["local-a"]
        assert urls == ["https://gw.invalid/api/user/models"]

    def test_v1_suffixed_base_url_still_hits_console_catalog(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        urls: list[str] = []

        def _get(url: str, **_kwargs: Any) -> httpx.Response:
            urls.append(url)
            return _response(200, {"data": [{"id": "local-a", "owned_by": "LOCAL"}]})

        monkeypatch.setattr(model_seats.httpx, "get", _get)
        fetch_catalog("https://gw.invalid/gpt-proxy/v1", "k")
        assert urls == ["https://gw.invalid/gpt-proxy/api/user/models"]

    def test_falls_back_to_v1_models(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _get(url: str, **_kwargs: Any) -> httpx.Response:
            if url.endswith("/api/user/models"):
                return _response(404, {})
            return _response(200, {"data": [{"id": "local-a", "vendor": "LOCAL"}]})

        monkeypatch.setattr(model_seats.httpx, "get", _get)
        assert list(fetch_catalog("https://gw.invalid", "k")) == ["local-a"]

    def test_bare_list_shape_is_accepted(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            model_seats.httpx,
            "get",
            lambda *_a, **_k: _response(200, [{"id": "local-a", "owned_by": "LOCAL"}]),
        )
        assert list(fetch_catalog("https://gw.invalid", "k")) == ["local-a"]

    def test_auth_failure_is_credential_kind(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(model_seats.httpx, "get", lambda *_a, **_k: _response(401, {}))
        with pytest.raises(SeatProbeError) as excinfo:
            fetch_catalog("https://gw.invalid", "k")
        assert excinfo.value.kind == "凭据"

    def test_all_routes_failing_is_connectivity(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            model_seats.httpx,
            "get",
            lambda *_a, **_k: _response(200, {"unexpected": "shape"}),
        )
        with pytest.raises(SeatProbeError) as excinfo:
            fetch_catalog("https://gw.invalid", "k")
        assert excinfo.value.kind == "连通"

    def test_missing_base_url_is_routing(self) -> None:
        with pytest.raises(SeatProbeError) as excinfo:
            fetch_catalog("", "k")
        assert excinfo.value.kind == "路由"


class TestCollectSeats:
    def test_no_key_means_no_seats(self) -> None:
        assert collect_seats(_cfg(api_key="")) == []

    def test_review_seats_inherit_main_model_and_endpoint(self) -> None:
        cfg = _cfg(model="local-main")
        cfg.review.enabled = True
        cfg.review.reviewers = [ReviewerConfig(persona="p1", model="")]
        cfg.review.conclusion_review.enabled = True
        cfg.review.conclusion_review.reviewers = [
            ReviewerConfig(persona="c1", model="", base_url="https://other.invalid"),
        ]

        seats = collect_seats(cfg)
        by_purpose = {seat.purpose: seat for seat in seats}
        assert by_purpose["主分析"].model == "local-main"
        assert by_purpose["视觉读图"].model == model_seats.DEFAULT_VISION_MODEL
        assert by_purpose["违规复审[p1]"].model == "local-main"
        assert by_purpose["结论复审[c1]"].base_url == "https://other.invalid"

    def test_disabled_review_domains_contribute_no_seats(self) -> None:
        cfg = _cfg()
        cfg.review.enabled = False
        cfg.review.conclusion_review.enabled = False
        assert [seat.purpose for seat in collect_seats(cfg)] == ["主分析", "视觉读图"]

    def test_local_embedding_is_not_a_seat(self) -> None:
        cfg = _cfg()
        cfg.embedding = EmbeddingConfig(provider="local", api_key="k")
        assert all(seat.purpose != "规范向量召回" for seat in collect_seats(cfg))

    def test_remote_embedding_is_a_non_chat_seat(self) -> None:
        cfg = _cfg()
        cfg.embedding = EmbeddingConfig(
            provider="openai",
            model="text-embedding-3",
            api_key="ek",  # pragma: allowlist secret
            base_url="https://emb.invalid",
        )
        seat = next(s for s in collect_seats(cfg) if s.purpose == "规范向量召回")
        assert seat.chat is False
        assert seat not in distinct_chat_probes(collect_seats(cfg))

    def test_local_provider_set_matches_embedding_generator(self) -> None:
        """两处口径必须一致；漂移会让"本地 provider"被判成外发席位（或反之）。"""
        from src.embedding.generator import _LOCAL_PROVIDERS

        assert LOCAL_EMBEDDING_PROVIDERS == _LOCAL_PROVIDERS

    def test_config_default_owners_match_module_constant(self) -> None:
        assert LLMConfig().internal_model_owners == list(DEFAULT_INTERNAL_OWNERS)


class TestAuditSeats:
    def test_internal_seat_passes(self) -> None:
        cfg = _cfg()
        audit = audit_seats(
            cfg,
            fetch=lambda _base, _key: {
                "local-a": {"id": "local-a", "owned_by": "本地部署模型"},
                model_seats.DEFAULT_VISION_MODEL: {"owned_by": "本地部署模型"},
            },
        )
        assert audit.blocking == []
        assert all(v.internal is True for v in audit.verdicts)

    def test_external_seat_is_flagged_with_purpose(self) -> None:
        cfg = _cfg(model="s-qwen3.8-flash")
        audit = audit_seats(
            cfg,
            fetch=lambda _base, _key: {
                "s-qwen3.8-flash": {"id": "s-qwen3.8-flash", "vendor": "通义千问"},
                model_seats.DEFAULT_VISION_MODEL: {"owned_by": "本地部署模型"},
            },
        )
        assert [v.seat.purpose for v in audit.external] == ["主分析"]
        assert audit.external[0].owner == "通义千问"
        assert audit.unknown == [], "视觉席位在目录里且为本地部署，不该被误判"

    def test_owner_match_is_case_insensitive(self) -> None:
        cfg = _cfg()
        audit = audit_seats(cfg, fetch=lambda _base, _key: {"local-a": {"owned_by": "local"}})
        assert audit.verdicts[0].internal is True

    def test_custom_allowlist_is_honoured(self) -> None:
        cfg = _cfg(internal_model_owners=["自建机房"])
        audit = audit_seats(
            cfg,
            fetch=lambda _base, _key: {
                "local-a": {"owned_by": "自建机房"},
                model_seats.DEFAULT_VISION_MODEL: {"owned_by": "自建机房"},
            },
        )
        assert audit.blocking == []

    def test_model_missing_from_catalog_is_unknown(self) -> None:
        cfg = _cfg()
        audit = audit_seats(cfg, fetch=lambda _base, _key: {"other": {"owned_by": "LOCAL"}})
        assert len(audit.unknown) == 2
        assert "不在网关目录" in audit.unknown[0].reason

    def test_catalog_unreachable_is_unknown_not_pass(self) -> None:
        cfg = _cfg()

        def _fail(_base: str, _key: str) -> dict[str, dict[str, Any]]:
            raise SeatProbeError("连通", "模型目录不可达（/api/user/models 请求失败）")

        audit = audit_seats(cfg, fetch=_fail)
        assert [v.internal for v in audit.verdicts] == [None, None]
        assert audit.blocking
        assert audit.catalog_errors and "模型目录不可达" in audit.catalog_errors[0]

    def test_entry_without_owner_field_is_unknown(self) -> None:
        cfg = _cfg()
        audit = audit_seats(cfg, fetch=lambda _base, _key: {"local-a": {"id": "local-a"}})
        assert audit.unknown[0].reason.startswith("目录未声明")

    def test_catalog_fetched_once_per_base_url(self) -> None:
        cfg = _cfg()
        cfg.review.enabled = True
        calls: list[str] = []

        def _fetch(base: str, _key: str) -> dict[str, dict[str, Any]]:
            calls.append(base)
            return {"local-a": {"owned_by": "LOCAL"}}

        audit = audit_seats(cfg, fetch=_fetch)
        assert calls == ["https://gw.invalid"]
        assert len(audit.verdicts) == len(collect_seats(cfg))
