"""`fault-review-check` 独立自检入口（issue #26 REQ-4）的功能测试。

口径：全程离线——config 段用假的 ConfigManager 替身（避免真实读档 + 校验对
DEVCLOUD_ACCESS_TOKEN 的必填要求），各类端点探测要么 monkeypatch 探针函数、要么
monkeypatch `httpx.get`/`httpx.post` 打桩。锁的是**分类语义与退出码契约**：

- 401/403 → 凭据类；5xx/连接失败/超时 → 连通类（404 算连通成功）；
- `llm-model`（#77）：对话探测失败 → 必需项 FAIL，输出点名模型与用途；
- `llm-seats`（#87）：外部渠道/无法判定 → 默认 FAIL，`REQUIRE_INTERNAL_MODEL=false` 时 WARN；
- token / llm-connect 失败 → 必需项 FAIL → 退出码 2；embedding 失败 → 仅 WARN → 退出码 0；
- 逐行机器可读输出 `ok/FAIL/WARN/skip <项> <子因> <详情>`。

REQ-5 的两条验收（example_platform 预设端点随包生效、LLM_BASE_URL 显式覆盖）也放这里：
它们与 check 共享"配置加载"这一前置面。
"""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from typer.testing import CliRunner

import src.cli.review_check as review_check
from src.analyzer.model_seats import ModelSeat, SeatAudit, SeatVerdict
from src.cli.review_check import EXIT_OK, EXIT_REQUIRED_FAILED, _ProbeFailure, app
from src.config import ConfigManager

if TYPE_CHECKING:
    from typer.testing import Result

EXAMPLE_PLATFORM_BASE_URL = "https://llm-gateway.example.com"

runner = CliRunner()


def _output(result: Result) -> str:
    """合并 stdout/stderr（click 8.2 起两者分离，老版本 stderr 取值会抛 ValueError）。"""
    chunks = [result.output]
    try:
        if result.stderr and result.stderr not in chunks:
            chunks.append(result.stderr)
    except ValueError:
        pass
    return "\n".join(chunks)


def _fake_cfg(
    *,
    api_key: str = "devcloud-token",
    llm_key: str = "llm-key",
    llm_base: str = "https://llm.example.invalid",
    llm_model: str = "local-qwen3.8-27b",
    require_internal: bool = True,
    reviewers: list[SimpleNamespace] | None = None,
    review_enabled: bool = False,
    emb_key: str = "",
    emb_base: str = "",
    emb_provider: str = "example_platform",
) -> SimpleNamespace:
    """check() 读到的最小配置形状（只含它消费的字段）。"""
    return SimpleNamespace(
        api=SimpleNamespace(api_key=api_key, base_url="https://api.example.invalid"),
        llm=SimpleNamespace(
            api_key=llm_key,
            base_url=llm_base,
            model=llm_model,
            # #83：视觉席位模型来自 llm.vision_model（空=内置默认）
            vision_model="",
            require_internal_model=require_internal,
            internal_model_owners=["本地部署模型", "LOCAL"],
        ),
        embedding=SimpleNamespace(
            api_key=emb_key, base_url=emb_base, model="local-bge-m3", provider=emb_provider
        ),
        review=SimpleNamespace(
            enabled=review_enabled,
            reviewers=reviewers or [],
            conclusion_review=SimpleNamespace(enabled=False, reviewers=[]),
        ),
    )


def _internal_audit(_cfg: Any) -> SeatAudit:
    """默认席位审计：主模型在本地部署渠道（真实现由 test_model_seats 覆盖）。"""
    seat = ModelSeat("主分析", "local-qwen3.8-27b", "https://llm.example.invalid", "llm-key")
    return SeatAudit(verdicts=[SeatVerdict(seat, "本地部署模型", True)])


class _FakeManager:
    """替身 ConfigManager：load(validate=True) 永远成功并返回预置 cfg。"""

    def __init__(self, cfg: SimpleNamespace) -> None:
        self._cfg = cfg

    def load(self, validate: bool = True) -> SimpleNamespace:  # noqa: ARG002 形状对齐真签名
        return self._cfg

    def get_config(self) -> SimpleNamespace:
        return self._cfg


@pytest.fixture
def check_env(monkeypatch: pytest.MonkeyPatch) -> Any:
    """返回一个"装上假配置"的安装器；探测函数默认让 token 通过。"""
    installed: dict[str, Any] = {}

    def _install(
        cfg: SimpleNamespace,
        *,
        llm_probe: Any = None,
        emb_probe: Any = None,
        chat_probe: Any = None,
        seat_audit: Any = None,
    ) -> None:
        """装假配置 + 打桩全部探针（默认 no-op：**绝不允许真发网络请求**）。"""
        monkeypatch.setattr(review_check, "ConfigManager", lambda _profile: _FakeManager(cfg))
        monkeypatch.setattr(
            review_check,
            "_probe_llm_endpoint",
            llm_probe or (lambda _base_url, _api_key: None),
        )
        monkeypatch.setattr(
            review_check,
            "_probe_embedding_endpoint",
            emb_probe or (lambda _base_url, _api_key: None),
        )
        monkeypatch.setattr(review_check, "probe_chat", chat_probe or (lambda _seat: None))
        monkeypatch.setattr(review_check, "audit_seats", seat_audit or _internal_audit)

        async def _token_ok(base_url: str, token: str) -> None:  # noqa: ARG001
            return None

        monkeypatch.setattr(review_check, "_probe_token", _token_ok)
        # 静态项（#81）：默认给出"干净安装 + 非空规范库 + 可写产物目录"的确定性读数，
        # 否则 exit code 会随开发机的 editable 安装/规范库位置漂移。
        monkeypatch.setattr(review_check, "_distribution_info", lambda: ("0.12.1", False))
        monkeypatch.setattr(review_check, "_missing_entrypoints", list)
        monkeypatch.setattr(review_check, "_load_env_file", lambda: None)
        monkeypatch.setattr(
            review_check,
            "StandardsManager",
            lambda: SimpleNamespace(
                rule_count=183, data_dir=Path("/repo/data/standards/production")
            ),
        )
        monkeypatch.setattr(review_check, "_probe_output_writable", lambda _target: None)

    installed["install"] = _install
    return installed


# ---------- _probe_llm_endpoint 的分类语义（R2 评审 core 判定表） ----------


class TestProbeLlmClassification:
    @pytest.mark.parametrize(("status", "kind"), [(401, "凭据"), (403, "凭据")])
    def test_auth_rejected_is_credential_kind(
        self, monkeypatch: pytest.MonkeyPatch, status: int, kind: str
    ) -> None:
        monkeypatch.setattr(
            review_check.httpx,
            "get",
            lambda *_args, **_kwargs: httpx.Response(
                status_code=status, request=httpx.Request("GET", "http://x")
            ),
        )
        with pytest.raises(_ProbeFailure) as excinfo:
            review_check._probe_llm_endpoint("https://gw.example.invalid", "key")
        assert excinfo.value.kind == kind

    @pytest.mark.parametrize("status", [500, 503])
    def test_server_error_is_connectivity_kind(
        self, monkeypatch: pytest.MonkeyPatch, status: int
    ) -> None:
        monkeypatch.setattr(
            review_check.httpx,
            "get",
            lambda *_args, **_kwargs: httpx.Response(
                status_code=status, request=httpx.Request("GET", "http://x")
            ),
        )
        with pytest.raises(_ProbeFailure) as excinfo:
            review_check._probe_llm_endpoint("https://gw.example.invalid", "key")
        assert excinfo.value.kind == "连通"

    def test_connect_error_is_connectivity_kind(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _raise(*_args: Any, **_kwargs: Any) -> None:
            raise httpx.ConnectError("refused")

        monkeypatch.setattr(review_check.httpx, "get", _raise)
        with pytest.raises(_ProbeFailure) as excinfo:
            review_check._probe_llm_endpoint("https://gw.example.invalid", "key")
        assert excinfo.value.kind == "连通"

    def test_timeout_is_connectivity_kind(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _raise(*_args: Any, **_kwargs: Any) -> None:
            raise httpx.TimeoutException("timed out")

        monkeypatch.setattr(review_check.httpx, "get", _raise)
        with pytest.raises(_ProbeFailure) as excinfo:
            review_check._probe_llm_endpoint("https://gw.example.invalid", "key")
        assert excinfo.value.kind == "连通"

    def test_404_counts_as_reachable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """部分网关不暴露 /models——应答 404 本身就证明端点可达，不判失败。"""
        monkeypatch.setattr(
            review_check.httpx,
            "get",
            lambda *_args, **_kwargs: httpx.Response(
                status_code=404, request=httpx.Request("GET", "http://x")
            ),
        )
        review_check._probe_llm_endpoint("https://gw.example.invalid", "key")  # 不抛即通过


class TestProbeUrlHasV1Prefix:
    """探测 URL 必须补 `/v1`——这是 2026-10-27 实测到的**静默缺陷**。

    `LLM_BASE_URL` 用的是 OpenAI SDK 的 base_url 语义（不含 `/v1`，由 SDK 自己接
    `/chat/completions`）。此前探测拼的是 `base_url + "/models"`，实测：

        https://llm-gateway.example.com/models      -> 404
        https://llm-gateway.example.com/v1/models   -> 200 JSON

    而 404 被 `_raise_on_bad_llm_status` 判为"连通成功"（那条宽容规则本身是对的：
    部分网关不暴露 /models）。两个正确设计叠加，结果就是这个 URL 错误**永久隐身**：
    探测永远不失败，也就永远没人发现它探测的是一个不存在的路径。
    所以这里不测"探测通过与否"，直接测**拼出来的 URL 是什么**。
    """

    def test_url_contains_v1_segment(self) -> None:
        url, _headers = review_check._models_url_and_headers("https://gw.example.invalid", "k")
        assert url == "https://gw.example.invalid/v1/models", (
            f"探测 URL 必须补 /v1（实测 /models 是 404），当前是 {url}"
        )

    def test_trailing_slash_is_normalized(self) -> None:
        """`base_url` 带尾斜杠时不得拼出双斜杠（`//v1/models` 会被网关当不同路由）。"""
        url, _headers = review_check._models_url_and_headers("https://gw.example.invalid/", "k")
        assert url == "https://gw.example.invalid/v1/models"

    def test_path_prefix_is_preserved(self) -> None:
        """网关前缀（如 `/gpt-proxy`）必须保留——本仓真实配置就是这个形态。"""
        url, _headers = review_check._models_url_and_headers(
            "https://lab.example.com/gpt-proxy", "k"
        )
        assert url == "https://lab.example.com/gpt-proxy/v1/models", url


class TestProbeIgnoresSystemProxy:
    """探测必须 `trust_env=False` 直连——这也是 2026-10-27 实测出来的。

    Windows 上系统级代理（注册表 `ProxyServer`，实测 `http://10.10.192.97:7891`）
    会被 httpx 的 `trust_env`（默认 True）读进 `get_environment_proxies()`，
    **即便 `HTTP_PROXY`/`HTTPS_PROXY` 环境变量是空的**。该代理转发不了内网网关，
    表现是 `ConnectError: [SSL: UNEXPECTED_EOF_WHILE_READING]` —— 看起来像"内网不可达"，
    实际是代理插在中间。同一 URL 加 `trust_env=False` 直连即 200。

    这个缺陷的危害是把人**指向错误方向**：报错说"端点不可达"，于是去查 VPN/内网，
    而真正该查的是系统代理设置。
    """

    def test_llm_probe_passes_trust_env_false(self, monkeypatch: pytest.MonkeyPatch) -> None:
        captured: dict[str, Any] = {}

        def _get(_url: str, **kwargs: Any) -> httpx.Response:
            captured.update(kwargs)
            return httpx.Response(status_code=200, request=httpx.Request("GET", "http://x"))

        monkeypatch.setattr(review_check.httpx, "get", _get)
        review_check._probe_llm_endpoint("https://gw.example.invalid", "key")
        assert captured.get("trust_env") is False, (
            "探测必须绕过系统代理，否则内网直连会被代理拦成 ConnectError（见 docstring）"
        )

    def test_embedding_probe_passes_trust_env_false(self, monkeypatch: pytest.MonkeyPatch) -> None:
        captured: dict[str, Any] = {}

        def _get(_url: str, **kwargs: Any) -> httpx.Response:
            captured.update(kwargs)
            return httpx.Response(status_code=200, request=httpx.Request("GET", "http://x"))

        monkeypatch.setattr(review_check.httpx, "get", _get)
        review_check._probe_embedding_endpoint("https://gw.example.invalid", "key")
        assert captured.get("trust_env") is False, "embedding 探测同样必须绕过系统代理"


# ---------- check() 的集成契约：行格式、分类、退出码 ----------


class TestCheckCommand:
    def test_all_pass_exit_zero(self, check_env: Any) -> None:
        check_env["install"](_fake_cfg(emb_key="emb-key", emb_base="https://emb.example.invalid"))
        result = runner.invoke(app, [])
        assert result.exit_code == EXIT_OK
        out = _output(result)
        assert "ok token" in out
        assert "ok llm-connect" in out
        assert "ok embedding" in out
        assert "FAIL" not in out

    def test_token_auth_failure_is_credential_and_exit_two(
        self, check_env: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        check_env["install"](_fake_cfg())

        async def _token_bad(base_url: str, token: str) -> None:  # noqa: ARG001
            from src.api.exceptions import AuthenticationError

            raise AuthenticationError()

        monkeypatch.setattr(review_check, "_probe_token", _token_bad)
        result = runner.invoke(app, [])
        assert result.exit_code == EXIT_REQUIRED_FAILED
        out = _output(result)
        assert "FAIL token 凭据类" in out
        assert "排查指引" in out  # 失败时 stderr 附排查指引

    def test_token_connection_failure_is_connectivity(
        self, check_env: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        check_env["install"](_fake_cfg())

        async def _token_unreachable(base_url: str, token: str) -> None:  # noqa: ARG001
            from src.api.exceptions import APIConnectionError

            raise APIConnectionError("timeout")

        monkeypatch.setattr(review_check, "_probe_token", _token_unreachable)
        result = runner.invoke(app, [])
        assert result.exit_code == EXIT_REQUIRED_FAILED
        assert "FAIL token 连通类" in _output(result)

    def test_llm_key_rejected_is_credential_failure(
        self, check_env: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        check_env["install"](_fake_cfg())

        def _llm_reject(base_url: str, api_key: str) -> None:  # noqa: ARG001
            raise _ProbeFailure("凭据", "API key 被网关拒绝（HTTP 401）")

        monkeypatch.setattr(review_check, "_probe_llm_endpoint", _llm_reject)
        result = runner.invoke(app, [])
        assert result.exit_code == EXIT_REQUIRED_FAILED
        assert "FAIL llm-connect 凭据类" in _output(result)

    def test_missing_llm_key_skips_probe(self, check_env: Any) -> None:
        check_env["install"](_fake_cfg(llm_key=""))
        result = runner.invoke(app, [])
        assert result.exit_code == EXIT_OK
        out = _output(result)
        assert "skip llm-connect" in out
        assert "llm-connect 凭据" not in out

    def test_embedding_failure_is_warn_not_blocking(
        self, check_env: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        check_env["install"](_fake_cfg(emb_key="emb-key", emb_base="https://emb.example.invalid"))

        def _emb_dead(base_url: str, api_key: str) -> None:  # noqa: ARG001
            raise _ProbeFailure("连通", "端点不可达（ConnectError）")

        monkeypatch.setattr(review_check, "_probe_embedding_endpoint", _emb_dead)
        result = runner.invoke(app, [])
        assert result.exit_code == EXIT_OK, "嵌入失败有既定降级路径（关键词+LLM），不许阻断"
        assert "WARN embedding 连通类" in _output(result)

    def test_machine_readable_line_format(self, check_env: Any) -> None:
        """行形状契约：`<状态> <项> <子因> <详情>`，状态 ∈ ok/FAIL/WARN/skip。"""
        check_env["install"](_fake_cfg())
        result = runner.invoke(app, [])
        assert result.exit_code == EXIT_OK
        pattern = re.compile(r"^(ok|FAIL|WARN|skip) \S+")
        for line in _output(result).splitlines():
            if line.startswith("  "):  # config 校验明细行不参与
                continue
            assert pattern.match(line), f"机器可读行形状被破坏：{line!r}"


class TestLlmModelProbe:
    """#77：`/v1/models` 可达不等于模型能对话，失败必须点名模型与用途。"""

    def test_failure_names_model_and_purpose(self, check_env: Any) -> None:
        cfg = _fake_cfg(
            review_enabled=True,
            reviewers=[
                SimpleNamespace(persona="strict_rule_checker", model="", base_url="", api_key="")
            ],
        )

        def _chat_fail(_seat: Any) -> None:
            raise review_check.SeatProbeError(
                "路由", "模型不可路由（没有合格的系统线路，HTTP 503）"
            )

        check_env["install"](cfg, chat_probe=_chat_fail)
        result = runner.invoke(app, [])
        assert result.exit_code == EXIT_REQUIRED_FAILED
        out = _output(result)
        assert "FAIL llm-model 路由类" in out
        assert "local-qwen3.8-27b" in out, "失败信息必须点名模型"
        assert "违规复审[strict_rule_checker]" in out, (
            "失败信息必须点名用途（复审席位也共用主模型）"
        )

    def test_ok_line_names_probed_model(self, check_env: Any) -> None:
        check_env["install"](_fake_cfg())
        result = runner.invoke(app, [])
        assert result.exit_code == EXIT_OK
        assert "ok llm-model 可对话（local-qwen3.8-27b" in _output(result)

    def test_distinct_models_are_each_probed_once(self, check_env: Any) -> None:
        cfg = _fake_cfg(
            review_enabled=True,
            reviewers=[SimpleNamespace(persona="p1", model="local-b", base_url="", api_key="")],
        )
        probed: list[str] = []
        check_env["install"](cfg, chat_probe=lambda seat: probed.append(seat.model))
        result = runner.invoke(app, [])
        assert result.exit_code == EXIT_OK
        assert sorted(probed) == ["local-b", "local-qwen3.8-27b"], (
            "同一模型 + 同一端点只探测一次，不同模型各探一次"
        )


def _seat_audit(*, internal: bool | None, owner: str = "", reason: str = "") -> Any:
    """构造一份只含主分析席位的审计结果（避免测试里重复摆席位）。"""

    def _audit(_cfg: Any) -> SeatAudit:
        seat = ModelSeat("主分析", "local-qwen3.8-27b", "https://llm.example.invalid", "llm-key")
        return SeatAudit(verdicts=[SeatVerdict(seat, owner, internal, reason)])

    return _audit


class TestSeatOwnershipCheck:
    """#87：席位归属必须校验；拿不到证据不算通过。"""

    def test_external_seat_fails_by_default(self, check_env: Any) -> None:
        check_env["install"](_fake_cfg(), seat_audit=_seat_audit(internal=False, owner="通义千问"))
        result = runner.invoke(app, [])
        assert result.exit_code == EXIT_REQUIRED_FAILED, _output(result)
        out = _output(result)
        assert "FAIL llm-seats 席位归属" in out
        assert "主分析" in out
        assert "通义千问" in out

    def test_external_seat_warns_when_explicitly_waived(self, check_env: Any) -> None:
        check_env["install"](
            _fake_cfg(require_internal=False),
            seat_audit=_seat_audit(internal=False, owner="通义千问"),
        )
        result = runner.invoke(app, [])
        assert result.exit_code == EXIT_OK, "显式放行后自检不再阻断"
        out = _output(result)
        assert "WARN llm-seats 席位归属" in out
        assert "REQUIRE_INTERNAL_MODEL=false" in out

    def test_catalog_unreachable_blocks(self, check_env: Any) -> None:
        def _audit(_cfg: Any) -> SeatAudit:
            seat = ModelSeat("主分析", "local-qwen3.8-27b", "https://gw.invalid", "k")
            return SeatAudit(
                verdicts=[SeatVerdict(seat, "", None, "模型目录不可达，无法核对归属")],
                catalog_errors=["https://gw.invalid：模型目录不可达（请求失败）"],
            )

        check_env["install"](_fake_cfg(), seat_audit=_audit)
        result = runner.invoke(app, [])
        assert result.exit_code == EXIT_REQUIRED_FAILED, "目录不可达 ≠ 合规（#87）"
        assert "模型目录" in _output(result)

    def test_catalog_unreachable_warns_when_waived(self, check_env: Any) -> None:
        def _audit(_cfg: Any) -> SeatAudit:
            seat = ModelSeat("主分析", "local-qwen3.8-27b", "https://gw.invalid", "k")
            return SeatAudit(
                verdicts=[SeatVerdict(seat, "", None, "模型目录不可达，无法核对归属")],
                catalog_errors=["https://gw.invalid：模型目录不可达（请求失败）"],
            )

        check_env["install"](_fake_cfg(require_internal=False), seat_audit=_audit)
        result = runner.invoke(app, [])
        assert result.exit_code == EXIT_OK
        assert "WARN llm-seats 席位归属" in _output(result)


# ---------- REQ-5：example_platform 预设（skill_profile.yaml 的 llm.base_url） ----------


_ENV_KEYS = (
    "LLM_BASE_URL",
    "LLM_API_KEY",
    "LLM_MODEL",
    "DEVCLOUD_TOKEN",
    "DEVCLOUD_ACCESS_TOKEN",
    "EMBEDDING_API_KEY",
)


@pytest.fixture
def clean_llm_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """REQ-5 判定必须与测试机环境隔离：清掉 LLM 相关 env、禁 .env 加载。"""
    monkeypatch.setattr(ConfigManager, "LOAD_ENV_FILE", False)
    for key in _ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


class TestWhalecloudPreset:
    def test_profile_ships_default_llm_base_url(self, clean_llm_env: None) -> None:
        """LLM_BASE_URL 未设时，随包档的 example_platform 内网缺省端点生效。"""
        from src.cli.review_entry import DEFAULT_PROFILE_PATH

        assert DEFAULT_PROFILE_PATH.is_file(), "随包配置档不存在"
        cfg = ConfigManager(DEFAULT_PROFILE_PATH).load(validate=False)
        assert cfg.llm.base_url == EXAMPLE_PLATFORM_BASE_URL

    def test_env_overrides_profile_llm_base_url(
        self, clean_llm_env: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """显式设置 LLM_BASE_URL 时覆盖预设（env > 本档 > pydantic 默认）。"""
        from src.cli.review_entry import DEFAULT_PROFILE_PATH

        monkeypatch.setenv("LLM_BASE_URL", "https://self-hosted.example.invalid/v1")
        cfg = ConfigManager(DEFAULT_PROFILE_PATH).load(validate=False)
        assert cfg.llm.base_url == "https://self-hosted.example.invalid/v1"

    def test_preset_does_not_ship_credentials(self, clean_llm_env: None) -> None:
        """预设档只含端点不含凭据（key 永不落档的承诺）——随包档里不许出现 api_key。"""
        import yaml

        from src.cli.review_entry import DEFAULT_PROFILE_PATH

        data: dict[str, Any] = yaml.safe_load(DEFAULT_PROFILE_PATH.read_text(encoding="utf-8"))
        assert "api" not in data or not data["api"].get("api_key")
        assert not (data.get("llm") or {}).get("api_key")


class TestStaticChecks:
    """#81：安装形态 / `.env` 解析 / 规范库 / 产物目录这四项静态判据。

    全部离线：`_distribution_info` / `_missing_entrypoints` / `_load_env_file` /
    `StandardsManager` / `_probe_output_writable` 均由 `check_env` 打桩。真实探针
    （`_probe_output_writable`）另有一条直接测。
    """

    def test_install_reports_wheel_and_entrypoints(self, check_env: Any) -> None:
        check_env["install"](_fake_cfg())
        result = runner.invoke(app, [])
        out = _output(result)
        assert result.exit_code == EXIT_OK, out
        assert "ok install 0.12.1（wheel 安装）" in out
        assert "ok install 入口点齐全" in out

    def test_editable_install_is_warn_not_fail(
        self, check_env: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        check_env["install"](_fake_cfg())
        monkeypatch.setattr(review_check, "_distribution_info", lambda: ("0.12.1", True))
        result = runner.invoke(app, [])
        out = _output(result)
        assert result.exit_code == EXIT_OK, out
        assert "WARN install 0.12.1（editable" in out

    def test_missing_entrypoint_prints_scripts_dir(
        self, check_env: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        check_env["install"](_fake_cfg())
        monkeypatch.setattr(review_check, "_missing_entrypoints", lambda: ["fault-review"])
        result = runner.invoke(app, [])
        out = _output(result)
        assert result.exit_code == EXIT_OK, out
        assert "WARN install 入口点不在 PATH：fault-review" in out
        assert "脚本目录应为" in out

    def test_env_file_reports_resolved_path(
        self, check_env: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        check_env["install"](_fake_cfg())
        monkeypatch.setattr(review_check._RealConfigManager, "LOAD_ENV_FILE", True)
        monkeypatch.setattr(review_check, "_load_env_file", lambda: Path("/repo/.env"))
        result = runner.invoke(app, [])
        out = _output(result)
        assert result.exit_code == EXIT_OK, out
        assert "ok env-file 已加载" in out and ".env" in out

    def test_env_file_absent_is_warn(self, check_env: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        check_env["install"](_fake_cfg())
        monkeypatch.setattr(review_check._RealConfigManager, "LOAD_ENV_FILE", True)
        monkeypatch.setattr(review_check, "_load_env_file", lambda: None)
        result = runner.invoke(app, [])
        out = _output(result)
        assert result.exit_code == EXIT_OK, out
        assert "WARN env-file 未找到 .env" in out

    def test_standards_empty_fails(self, check_env: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        check_env["install"](_fake_cfg())
        monkeypatch.setattr(
            review_check,
            "StandardsManager",
            lambda: SimpleNamespace(rule_count=0, data_dir=Path("/empty")),
        )
        result = runner.invoke(app, [])
        out = _output(result)
        assert result.exit_code == EXIT_REQUIRED_FAILED, out
        assert "FAIL standards 规范库为空" in out

    def test_output_unwritable_fails(self, check_env: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        check_env["install"](_fake_cfg())

        def _denied(_target: Path) -> None:
            raise PermissionError("denied")

        monkeypatch.setattr(review_check, "_probe_output_writable", _denied)
        result = runner.invoke(app, [])
        out = _output(result)
        assert result.exit_code == EXIT_REQUIRED_FAILED, out
        assert "FAIL output 产物目录不可写" in out

    def test_output_probe_really_writes_and_cleans_up(self, tmp_path: Path) -> None:
        target = tmp_path / "nested" / "review"
        review_check._probe_output_writable(target)
        assert target.is_dir()
        assert list(target.iterdir()) == [], "探针文件必须删除"
