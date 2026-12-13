"""图片证据链路（#83）的判据测试。

0.11.2 的现场是 22/22 读图全失败：占位符被拼到示例域名、钉钉图床不识别、视觉模型
写死。本文件按 issue 要求的六类逐条锁住，另加两类"配置取值 ↔ 实际行为"的闭环：

- TestCosPlaceholderResolution：占位符按配置端点解析，绝不落到示例域名；
- TestResolvedAbsoluteUrl：已解析的绝对 cos URL 原样下载；
- TestDingtalkUrl：`static.dingtalk.com` 等任意 https markdown 图床；
- TestMixedUrls：两类混排去重、按序下载、两者都产出证据；
- TestUnsetCosEndpoint：端点未配置时**不发请求**，产物写"未配置图片服务地址"；
- TestDownloadGuards：仅 https / 拒绝私网字面量 / Content-Type / 体积上限；
- TestVisionModelConfig：`VISION_MODEL` 生效，自检对其做真实对话探测。

全程不联网：`httpx.AsyncClient` 由 `_FakeHttp` 替身接管，视觉链路用 `_vision_read` 打桩。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import httpx
import pytest

import src.analyzer.image_evidence as image_evidence
import src.cli.review_check as review_check
from src.analyzer.handlers.preprocess import PreprocessHandler
from src.analyzer.image_evidence import (
    DEFAULT_VISION_MODEL,
    DownloadOutcome,
    ImageEvidenceExtractor,
    ImageServiceNotConfigured,
    extract_image_urls,
    resolve_cos_endpoint,
    resolve_url,
    resolve_vision_model,
    url_rejection_reason,
)
from src.analyzer.model_seats import SeatProbeError, collect_seats
from src.config.models import AppConfig, LLMConfig
from src.preprocessor.models import ProcessedTask

if TYPE_CHECKING:
    from pathlib import Path

    from src.core.models import DegradationNote

COS_DESC = (
    "### 重现步骤：\n"
    "![image.png](${tenantCosEndpoint}/cos-devspace/task/default_add/abc-1/image.png)\n"
)
DINGTALK_URL = "https://static.dingtalk.com/media/xxx.png"
DINGTALK_DESC = f"![image.png]({DINGTALK_URL})\n"
PNG_BODY = b"\x89PNG\r\n\x1a\nfake"


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


# ---------------------------------------------------------------------------
# HTTP 替身（接管 `_download_one` 里构造的 httpx.AsyncClient）
# ---------------------------------------------------------------------------


class _FakeResponse:
    def __init__(
        self,
        url: str,
        *,
        status_code: int = 200,
        body: bytes = PNG_BODY,
        content_type: str = "image/png",
    ) -> None:
        self.url = httpx.URL(url)
        self.status_code = status_code
        self.headers = {"content-type": content_type} if content_type else {}
        self._body = body

    async def aiter_bytes(self) -> Any:
        if self._body:
            yield self._body

    async def __aenter__(self) -> _FakeResponse:
        return self

    async def __aexit__(self, *_exc: object) -> bool:
        return False


class _FakeHttp:
    """记录请求的 `httpx.AsyncClient` 替身；`responder(url)` 决定响应。"""

    def __init__(self, responder: Any) -> None:
        self.responder = responder
        self.calls: list[str] = []
        self.client_kwargs: list[dict[str, Any]] = []

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(httpx, "AsyncClient", self._factory)

    def _factory(self, *_args: Any, **kwargs: Any) -> Any:
        self.client_kwargs.append(kwargs)
        fake = self

        class _Client:
            async def __aenter__(self) -> _Client:
                return self

            async def __aexit__(self, *_exc: object) -> bool:
                return False

            def stream(self, _method: str, url: str) -> _FakeResponse:
                fake.calls.append(url)
                return fake.responder(url)

        return _Client()


def _image_http(monkeypatch: pytest.MonkeyPatch) -> _FakeHttp:
    """所有 URL 都回一张 PNG 的替身。"""
    fake = _FakeHttp(lambda url: _FakeResponse(url))
    fake.install(monkeypatch)
    return fake


# ---------------------------------------------------------------------------
# 1. cos 占位符
# ---------------------------------------------------------------------------


class TestCosPlaceholderResolution:
    def test_explicit_endpoint_wins(self) -> None:
        assert (
            resolve_cos_endpoint("https://cos.example.com/", "https://api.example.com")
            == "https://cos.example.com"
        )

    def test_falls_back_to_api_base_origin(self) -> None:
        assert (
            resolve_cos_endpoint("", "https://api.example.com/portal/x")
            == "https://api.example.com"
        )
        assert resolve_cos_endpoint(None, "https://api.example.com") == "https://api.example.com"

    def test_no_source_returns_none(self) -> None:
        assert resolve_cos_endpoint("", "") is None
        assert resolve_cos_endpoint("", "not-a-url") is None

    def test_placeholder_downloaded_from_configured_endpoint(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = _image_http(monkeypatch)
        ext = ImageEvidenceExtractor(out_dir=tmp_path, cos_endpoint="https://cos.example.com")

        outcome = _run(ext.download_images(900001, COS_DESC))

        assert len(outcome.paths) == 1 and outcome.paths[0].is_file()
        assert fake.calls == [
            "https://cos.example.com/cos-devspace/task/default_add/abc-1/image.png"
        ]
        assert all("your-rdev-platform" not in url for url in fake.calls), (
            "绝不能向 RFC 2606 示例域名发请求"
        )

    def test_resolve_url_has_no_hardcoded_host(self) -> None:
        url = resolve_url("default_add", "abc-1", "image.png", "https://cos.example.com/")
        assert url == "https://cos.example.com/cos-devspace/task/default_add/abc-1/image.png"


# ---------------------------------------------------------------------------
# 2. 已解析的绝对 URL
# ---------------------------------------------------------------------------


class TestResolvedAbsoluteUrl:
    def test_absolute_url_is_downloaded_verbatim(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = _image_http(monkeypatch)
        desc = "![image.png](https://files.example.com/cos-devspace/task/default_add/u2/photo.jpg)"
        ext = ImageEvidenceExtractor(out_dir=tmp_path, cos_endpoint="")

        urls, skipped = extract_image_urls(desc, cos_endpoint=None)
        outcome = _run(ext.download_images(900002, desc))

        assert urls == ["https://files.example.com/cos-devspace/task/default_add/u2/photo.jpg"]
        assert skipped == 0
        assert fake.calls == urls
        assert outcome.paths[0].suffix == ".jpg"


# ---------------------------------------------------------------------------
# 3. 钉钉图床
# ---------------------------------------------------------------------------


class TestDingtalkUrl:
    def test_dingtalk_url_is_recognized(self) -> None:
        assert extract_image_urls(DINGTALK_DESC, cos_endpoint=None) == ([DINGTALK_URL], 0)

    def test_dingtalk_url_is_downloaded(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = _image_http(monkeypatch)
        ext = ImageEvidenceExtractor(out_dir=tmp_path, cos_endpoint="")

        outcome = _run(ext.download_images(900003, DINGTALK_DESC))

        assert fake.calls == [DINGTALK_URL]
        assert len(outcome.paths) == 1
        assert outcome.skipped_cos == 0


# ---------------------------------------------------------------------------
# 4. 混合来源
# ---------------------------------------------------------------------------


class TestMixedUrls:
    MIXED = (
        COS_DESC
        + DINGTALK_DESC
        + f"![dup]({DINGTALK_URL})\n"
        + "![photo](https://files.example.com/cos-devspace/task/default_add/u2/photo.jpg)\n"
    )

    def test_order_and_dedupe(self) -> None:
        urls, skipped = extract_image_urls(self.MIXED, cos_endpoint="https://cos.example.com")
        assert urls == [
            "https://cos.example.com/cos-devspace/task/default_add/abc-1/image.png",
            DINGTALK_URL,
            "https://files.example.com/cos-devspace/task/default_add/u2/photo.jpg",
        ]
        assert skipped == 0

    def test_mixed_images_produce_one_evidence_segment(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """验收口径：一张 cos + 一张钉钉都能进入**同一个** image_evidence segment。"""
        fake = _image_http(monkeypatch)
        ext = ImageEvidenceExtractor(
            out_dir=tmp_path,
            cos_endpoint="https://cos.example.com",
            api_key="k",
            base_url="https://llm.invalid",
        )

        async def _vision(_path: Path) -> str:
            return f"识别:{_path.name}"

        monkeypatch.setattr(ext, "_vision_read", _vision)
        handler = PreprocessHandler(image_evidence_extractor=ext)
        task = _task(900004, COS_DESC + DINGTALK_DESC)
        preprocessed = ProcessedTask(task_id=900004, segments=[], combined_text="url")
        notes: list[DegradationNote] = []

        evidence = _run(handler.enrich_with_image_evidence(task, preprocessed, notes))

        assert len(fake.calls) == 2
        assert evidence.count("[图片 ") == 2
        assert [s.type for s in preprocessed.segments] == ["image_evidence"]
        assert notes == [], "两类图片都读出来了，不该有降级"


# ---------------------------------------------------------------------------
# 5. 未配置端点
# ---------------------------------------------------------------------------


class TestUnsetCosEndpoint:
    def test_extract_counts_skipped_cos_refs(self) -> None:
        assert extract_image_urls(COS_DESC, cos_endpoint=None) == ([], 1)
        urls, skipped = extract_image_urls(COS_DESC + DINGTALK_DESC, cos_endpoint=None)
        assert urls == [DINGTALK_URL]
        assert skipped == 1

    def test_download_sends_no_request(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _boom(_url: str) -> _FakeResponse:
            raise AssertionError("端点未配置时不许发任何请求")

        fake = _FakeHttp(_boom)
        fake.install(monkeypatch)
        ext = ImageEvidenceExtractor(out_dir=tmp_path, cos_endpoint="")

        outcome = _run(ext.download_images(900005, COS_DESC))

        assert fake.calls == []
        assert outcome == DownloadOutcome(paths=(), skipped_cos=1)

    def test_evidence_raises_reason_not_dns_error(self, tmp_path: Path) -> None:
        ext = ImageEvidenceExtractor(out_dir=tmp_path, cos_endpoint="")
        with pytest.raises(ImageServiceNotConfigured) as excinfo:
            _run(ext.get_image_evidence(_task_dump(900006, COS_DESC)))
        assert "未配置图片服务地址" in excinfo.value.reason
        assert excinfo.value.skipped_refs == 1

    def test_handler_registers_configured_reason(self, tmp_path: Path) -> None:
        ext = ImageEvidenceExtractor(out_dir=tmp_path, cos_endpoint="")
        handler = PreprocessHandler(image_evidence_extractor=ext)
        task = _task(900007, COS_DESC)
        preprocessed = ProcessedTask(task_id=900007, segments=[], combined_text="url")
        notes: list[DegradationNote] = []

        evidence = _run(handler.enrich_with_image_evidence(task, preprocessed, notes))

        assert evidence == ""
        assert [s.type for s in preprocessed.segments] == []
        assert len(notes) == 1
        assert "未配置图片服务地址" in notes[0].reason
        assert notes[0].step == "preprocess.image_evidence"

    def test_handler_keeps_partial_dingtalk_evidence(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _image_http(monkeypatch)
        ext = ImageEvidenceExtractor(
            out_dir=tmp_path, cos_endpoint="", api_key="k", base_url="https://llm.invalid"
        )

        async def _vision(_path: Path) -> str:
            return "钉钉截图里的错误码"

        monkeypatch.setattr(ext, "_vision_read", _vision)
        handler = PreprocessHandler(image_evidence_extractor=ext)
        task = _task(900008, COS_DESC + DINGTALK_DESC)
        preprocessed = ProcessedTask(task_id=900008, segments=[], combined_text="url")
        notes: list[DegradationNote] = []

        evidence = _run(handler.enrich_with_image_evidence(task, preprocessed, notes))

        assert "钉钉截图里的错误码" in evidence
        assert [s.type for s in preprocessed.segments] == ["image_evidence"]
        assert len(notes) == 1 and "未配置图片服务地址" in notes[0].reason, (
            "有部分证据也要如实登记：跳过的 COS 截图是证据缺口"
        )


# ---------------------------------------------------------------------------
# 6. 下载失败与基本防护
# ---------------------------------------------------------------------------


class TestDownloadGuards:
    @pytest.mark.parametrize(
        "url",
        [
            "http://files.example.com/a.png",
            "https://localhost/a.png",
            "https://127.0.0.1/a.png",
            "https://10.0.0.8/a.png",
            "https://192.168.1.5/a.png",
            "https://172.16.0.9/a.png",
            "https://169.254.1.1/a.png",
            "https://[::1]/a.png",
            "https://0.0.0.0/a.png",
        ],
    )
    def test_rejected_urls(self, url: str) -> None:
        assert url_rejection_reason(url) is not None

    def test_public_https_is_allowed(self) -> None:
        assert url_rejection_reason(DINGTALK_URL) is None
        assert url_rejection_reason("https://8.8.8.8/a.png") is None

    def test_rejected_url_never_requested(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = _FakeHttp(lambda url: _FakeResponse(url))
        fake.install(monkeypatch)
        ext = ImageEvidenceExtractor(out_dir=tmp_path, cos_endpoint="")

        ok = _run(ext._download_one("http://files.example.com/a.png", tmp_path / "a.png", 1))

        assert ok is False
        assert fake.calls == []

    def test_non_200_is_failure(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _FakeHttp(lambda url: _FakeResponse(url, status_code=500))
        fake.install(monkeypatch)
        ok = _run(_ext(tmp_path)._download_one(DINGTALK_URL, tmp_path / "a.png", 1))
        assert ok is False and not (tmp_path / "a.png").exists()
        assert len(fake.calls) == 1

    def test_non_image_content_type_is_failure(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = _FakeHttp(lambda url: _FakeResponse(url, content_type="text/html"))
        fake.install(monkeypatch)
        ok = _run(_ext(tmp_path)._download_one(DINGTALK_URL, tmp_path / "a.png", 1))
        assert ok is False and not (tmp_path / "a.png").exists()
        assert len(fake.calls) == 1

    def test_oversized_body_is_discarded(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(image_evidence, "MAX_IMAGE_BYTES", 8)
        fake = _FakeHttp(lambda url: _FakeResponse(url, body=b"x" * 32))
        fake.install(monkeypatch)
        ok = _run(_ext(tmp_path)._download_one(DINGTALK_URL, tmp_path / "a.png", 1))
        assert ok is False and not (tmp_path / "a.png").exists()
        assert list(tmp_path.glob("*.part")) == [], "失败后不许留下 .part"

    def test_empty_body_is_failure(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _FakeHttp(lambda url: _FakeResponse(url, body=b""))
        fake.install(monkeypatch)
        ok = _run(_ext(tmp_path)._download_one(DINGTALK_URL, tmp_path / "a.png", 1))
        assert ok is False and not (tmp_path / "a.png").exists()

    def test_success_writes_file_and_uses_corp_proxy(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """`trust_env=True` 是 AGENTS.md 记录的有意豁免（COS/钉钉要经企业出口代理）。"""
        fake = _image_http(monkeypatch)
        dest = tmp_path / "a.png"
        assert _run(_ext(tmp_path)._download_one(DINGTALK_URL, dest, 1)) is True
        assert dest.read_bytes() == PNG_BODY
        assert fake.client_kwargs[0].get("trust_env") is True


# ---------------------------------------------------------------------------
# 视觉模型配置与自检探测
# ---------------------------------------------------------------------------


class TestVisionModelConfig:
    def test_resolution_order(self) -> None:
        assert resolve_vision_model("", "") == DEFAULT_VISION_MODEL
        assert resolve_vision_model("local-a", "local-b") == "local-a"
        assert resolve_vision_model("  ", "local-b") == "local-b"

    def test_extractor_reads_configured_vision_model(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import src.config.manager as manager_module

        class _FakeManager:
            def load(self, validate: bool = True) -> Any:  # noqa: ARG002 形状对齐真签名
                return SimpleNamespace(
                    llm=SimpleNamespace(
                        api_key="k", base_url="https://llm.invalid", vision_model="local-vision-x"
                    )
                )

        monkeypatch.setattr(manager_module, "ConfigManager", _FakeManager)
        _key, _base, model = ImageEvidenceExtractor(out_dir=tmp_path)._load_llm_config()
        assert model == "local-vision-x"

    def test_seat_sees_configured_vision_model(self) -> None:
        cfg = AppConfig(
            llm=LLMConfig(api_key="k", base_url="https://gw.invalid", vision_model="local-vision-x")
        )
        seats = {s.purpose: s for s in collect_seats(cfg)}
        assert seats["视觉读图"].model == "local-vision-x"

    def test_doctor_probe_fails_unroutable_vision_model(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cfg = SimpleNamespace(
            llm=SimpleNamespace(
                api_key="k",
                base_url="https://gw.invalid",
                model="local-main",
                vision_model="local-vision-x",
                require_internal_model=True,
                internal_model_owners=["LOCAL"],
            ),
            review=SimpleNamespace(
                enabled=False,
                reviewers=[],
                conclusion_review=SimpleNamespace(enabled=False, reviewers=[]),
            ),
            embedding=SimpleNamespace(provider="local", api_key="", base_url="", model="m"),
        )

        def _probe(seat: Any) -> None:
            if seat.model == "local-vision-x":
                raise SeatProbeError("路由", "模型不可路由（route_policy_error，HTTP 503）")

        monkeypatch.setattr(review_check, "probe_chat", _probe)
        lines, failed = review_check._check_llm_model(cfg)

        assert failed is True
        joined = "\n".join(lines)
        assert "local-vision-x" in joined
        assert "视觉读图" in joined, "自检失败必须点名用途，否则不知道是读图链路挂了"


# ---------------------------------------------------------------------------
# 辅助
# ---------------------------------------------------------------------------


def _ext(tmp_path: Path) -> ImageEvidenceExtractor:
    return ImageEvidenceExtractor(out_dir=tmp_path, cos_endpoint="")


def _task_dump(urid: int, description: str) -> dict[str, Any]:
    return {"urId": urid, "title": "t", "description": description}


def _task(urid: int, description: str) -> SimpleNamespace:
    """handler 只需要 task_id / description / model_dump（见 `_has_image_placeholders`）。"""
    data = _task_dump(urid, description)
    return SimpleNamespace(task_id=urid, description=description, model_dump=lambda: data)
