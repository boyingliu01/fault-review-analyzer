"""ImageEvidenceExtractor 单元测试。"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from loguru import logger

from src.analyzer.image_evidence import (
    MAX_IMAGE_BYTES,
    ImageEvidenceExtractor,
    _image_sources,
    _is_public_https_url,
    extract_image_refs,
    resolve_url,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

DESC_WITH_IMAGES = """### 重现步骤：
![image.png](${tenantCosEndpoint}/cos-devspace/task/default_add/1330f133-b86f-485c-91db-0b67dcdc1197/image.png)
![image.png](${tenantCosEndpoint}/cos-devspace/task/default_add/07ff0b5d-fd01-4be1-abee-f8ea5304a148/image.png)
"""

DESC_NO_IMAGES = "### 重现步骤：\n输入参数后报错，无图片。"


def test_extract_image_refs_placeholder() -> None:
    refs = extract_image_refs(DESC_WITH_IMAGES)
    assert len(refs) == 2
    assert refs[0] == (
        "default_add",
        "1330f133-b86f-485c-91db-0b67dcdc1197",
        "image.png",
    )


def test_extract_image_refs_none() -> None:
    assert extract_image_refs(DESC_NO_IMAGES) == []
    assert extract_image_refs("") == []


def test_extract_image_refs_resolved_url() -> None:
    """已解析的 https://dev.iwhalecloud.com URL 也应被识别。"""
    desc = "![image.png](https://dev.iwhalecloud.com/cos-devspace/task/default_add/abc-1/photo.jpg)"
    refs = extract_image_refs(desc)
    assert refs == [("default_add", "abc-1", "photo.jpg")]


def test_resolve_url() -> None:
    url = resolve_url("default_add", "abc-123", "image.png", "https://cos.example.com")
    assert url == "https://cos.example.com/cos-devspace/task/default_add/abc-123/image.png"


def test_resolve_url_without_endpoint_is_empty() -> None:
    """未配置端点时不得拼出任何占位/示例域名（#83）。"""
    assert resolve_url("default_add", "abc-123", "image.png", "") == ""
    assert resolve_url("default_add", "abc-123", "image.png", "  ") == ""


def test_no_images_returns_empty(tmp_path: Path) -> None:
    ext = ImageEvidenceExtractor(out_dir=tmp_path)
    result = asyncio_run(ext.get_image_evidence({"urId": 1, "description": DESC_NO_IMAGES}))
    assert result == ""


def test_cached_evidence_reused(tmp_path: Path) -> None:
    """有缓存时直接返回，不触发下载/读图。"""
    ext = ImageEvidenceExtractor(out_dir=tmp_path)
    # 预置缓存
    urid_dir = tmp_path / "123"
    urid_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "urId": 123,
        "title": "t",
        "image_evidence": [{"image": "image_1.png", "content": "缓存证据内容"}],
        "real_root_cause": "",
    }
    (urid_dir / "image_evidence.json").write_text(
        __import__("json").dumps(payload, ensure_ascii=False), encoding="utf-8"
    )
    result = asyncio_run(ext.get_image_evidence({"urId": 123, "description": DESC_WITH_IMAGES}))
    assert "缓存证据内容" in result


def test_failed_download_returns_empty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """图片下载全部失败时返回空，不崩溃。"""
    ext = ImageEvidenceExtractor(out_dir=tmp_path)

    async def _fake_download(
        _urid: int, _desc: str, *, gap_reasons: list[str] | None = None
    ) -> list[Path]:
        return []

    monkeypatch.setattr(ext, "download_images", _fake_download)
    result = asyncio_run(ext.get_image_evidence({"urId": 999, "description": DESC_WITH_IMAGES}))
    assert result == ""


def test_extractor_importable() -> None:
    assert callable(ImageEvidenceExtractor)


def test_corrupted_cache_is_loud_not_silent(tmp_path: Path) -> None:
    """缓存损坏必须留日志：静默返回 "" 时，"这张单没截图"与"缓存坏了"不可区分（#9）。"""
    urid_dir = tmp_path / "123"
    urid_dir.mkdir(parents=True)
    (urid_dir / "image_evidence.json").write_text("{这个文件被截断了", encoding="utf-8")

    ext = ImageEvidenceExtractor(out_dir=tmp_path)
    messages: list[str] = []
    sink_id = logger.add(messages.append, format="{message}")
    try:
        assert ext._load_cached_evidence(123, "somehash") == ""
    finally:
        logger.remove(sink_id)

    assert any("缓存不可读" in m and "JSONDecodeError" in m for m in messages)


def test_non_dict_cache_degrades_instead_of_crashing(tmp_path: Path) -> None:
    """JSON 合法但顶层是列表：以前会在 data.get 处炸成 AttributeError，现在忽略并告警。"""
    urid_dir = tmp_path / "456"
    urid_dir.mkdir(parents=True)
    (urid_dir / "image_evidence.json").write_text("[1, 2, 3]", encoding="utf-8")

    ext = ImageEvidenceExtractor(out_dir=tmp_path)
    messages: list[str] = []
    sink_id = logger.add(messages.append, format="{message}")
    try:
        assert ext._load_cached_evidence(456, "somehash") == ""
    finally:
        logger.remove(sink_id)

    assert any("结构非预期" in m for m in messages)


def asyncio_run(coro):
    """运行协程的辅助函数。"""
    import asyncio

    return asyncio.run(coro)


class TestEvidenceCacheIsAtomicWrite:
    """#60：图片证据缓存必须走 `atomic_write_json`，不许回到裸 `write_text`。

    为什么值得单独锁：这份缓存是**视觉模型读图的结果**，重写一次要花真钱。裸
    `write_text` 被中断会留下半截 JSON，下一次 `_load_evidence` 的 `json.loads`
    抛错 ⇒ 静默重跑读图，而且失败外观与"这张单没截图"完全一致。
    """

    def test_save_writes_valid_json_without_tmp_leftover(self, tmp_path: Path) -> None:
        import json

        payload = {"urId": 900001, "image_evidence": [{"image": "a.png", "content": "中文证据"}]}
        ImageEvidenceExtractor(out_dir=tmp_path)._save_evidence(900001, payload)

        fp = tmp_path / "900001" / "image_evidence.json"
        assert json.loads(fp.read_text(encoding="utf-8")) == payload
        assert not list(fp.parent.glob("*.tmp")), "原子写完成后不应残留 .tmp"

    def test_interrupted_write_keeps_the_old_cache_intact(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """写入中途失败时，目标文件必须还是**上一次的完整 JSON**（而不是半截）。

        判据是"这条路径是不是原子替换"，不是"有没有报错"：把 `Path.write_text` 换成
        "先写半截再抛 OSError"，裸 `write_text` 的实现会当场把目标文件写坏，
        `atomic_write_json` 只会毁掉同目录的 `.tmp`。
        """
        import json
        import pathlib

        extractor = ImageEvidenceExtractor(out_dir=tmp_path)
        old = {"urId": 900002, "image_evidence": [{"image": "old.png", "content": "旧结果"}]}
        extractor._save_evidence(900002, old)
        fp = tmp_path / "900002" / "image_evidence.json"
        assert json.loads(fp.read_text(encoding="utf-8")) == old

        def half_then_boom(self: pathlib.Path, content: str, *a: object, **k: object) -> None:
            with open(self, "w", encoding="utf-8") as fh:
                fh.write(content[: max(len(content) // 2, 1)])
            raise OSError("simulated interrupt")

        monkeypatch.setattr(pathlib.Path, "write_text", half_then_boom)
        with pytest.raises(OSError):
            extractor._save_evidence(900002, {"urId": 900002, "image_evidence": []})

        assert json.loads(fp.read_text(encoding="utf-8")) == old, (
            "缓存被写坏了 ⇒ 下次读图白跑一遍；说明这条落盘路径不是原子替换"
        )


DINGTALK_DESC = "![image.png](https://static.dingtalk.com/media/abc123.png)"


class TestImageSourceExtraction:
    """#83：cos 占位符端点可配置 + 钉钉等公共 https 图床可识别。"""

    def test_dingtalk_https_url_is_recognized(self) -> None:
        sources, skipped, rejected = _image_sources(DINGTALK_DESC, "")
        assert (skipped, rejected) == (0, 0)
        assert [(s.url, s.filename) for s in sources] == [
            ("https://static.dingtalk.com/media/abc123.png", "abc123.png")
        ]

    def test_cos_placeholder_uses_configured_endpoint(self) -> None:
        sources, skipped, rejected = _image_sources(DESC_WITH_IMAGES, "https://cos.example.com")
        assert (skipped, rejected) == (0, 0)
        assert len(sources) == 2
        assert all(
            s.url.startswith("https://cos.example.com/cos-devspace/task/default_add/")
            for s in sources
        )

    def test_cos_placeholder_without_endpoint_is_skipped_not_faked(self) -> None:
        """未配置端点时不得拼出示例域名并去请求它（#83 验收）。"""
        sources, skipped, rejected = _image_sources(DESC_WITH_IMAGES, "")
        assert sources == []
        assert (skipped, rejected) == (2, 0)

    def test_mixed_urls_keep_order_and_dedupe(self) -> None:
        desc = DINGTALK_DESC + "\n" + DESC_WITH_IMAGES + "\n" + DINGTALK_DESC
        sources, skipped, rejected = _image_sources(desc, "https://cos.example.com")
        assert (skipped, rejected) == (0, 0)
        assert len(sources) == 3
        assert sources[0].filename == "abc123.png"

    def test_private_and_non_https_urls_rejected(self) -> None:
        assert _is_public_https_url("https://static.dingtalk.com/a.png")
        assert not _is_public_https_url("http://static.dingtalk.com/a.png")
        assert not _is_public_https_url("https://127.0.0.1/a.png")
        assert not _is_public_https_url("https://10.0.0.1/a.png")
        assert not _is_public_https_url("https://localhost/a.png")

    def test_inet_aton_style_loopback_literals_rejected(self) -> None:
        """`2130706433`/`0x7f000001`/`127.1` 在部分 libc 下解析为 127.0.0.1。"""
        for host in ("2130706433", "0x7f000001", "017700000001", "127.1", "0x7f.0.0.1"):
            assert not _is_public_https_url(f"https://{host}/a.png"), host

    def test_private_url_is_not_even_a_source(self) -> None:
        sources, _, rejected = _image_sources("![x](https://192.168.1.10/a.png)", "")
        assert sources == []
        assert rejected == 1

    def test_private_absolute_cos_url_is_rejected_not_counted_as_endpoint_gap(self) -> None:
        """绝对 cos URL 同样来自描述（不可信），必须过公网校验且不能误报"未配置端点"。"""
        desc = "![x](https://192.168.1.5/cos-devspace/task/default_add/u/f.png)"
        sources, skipped, rejected = _image_sources(desc, "")
        assert sources == []
        assert (skipped, rejected) == (0, 1)

    def test_markdown_title_is_tolerated(self) -> None:
        desc = '![x](https://static.dingtalk.com/a.png "screenshot")'
        sources, _, _ = _image_sources(desc, "")
        assert [(s.url, s.filename) for s in sources] == [
            ("https://static.dingtalk.com/a.png", "a.png")
        ]

    def test_resolve_url_endpoint_defaults_to_empty(self) -> None:
        assert resolve_url("default_add", "u", "f.png") == ""

    def test_endpoint_whitespace_falls_back_to_api_origin(self) -> None:
        assert (
            ImageEvidenceExtractor._resolve_cos_endpoint("   ", "https://api.example.com/base")
            == "https://api.example.com"
        )

    def test_structurally_invalid_endpoint_falls_back_to_api_origin(self) -> None:
        assert ImageEvidenceExtractor._resolve_cos_endpoint("ftp://cos.example.com", "") == ""
        assert (
            ImageEvidenceExtractor._resolve_cos_endpoint(
                "ftp://cos.example.com", "https://api.example.com/x"
            )
            == "https://api.example.com"
        )

    def test_image_dest_keeps_only_known_image_suffixes(self, tmp_path: Path) -> None:
        assert ImageEvidenceExtractor._image_dest(tmp_path, 1, "a.PNG").name == "image_1.png"
        assert ImageEvidenceExtractor._image_dest(tmp_path, 2, "a.html").name == "image_2.img"


def test_unconfigured_endpoint_reports_gap_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """未配置端点时产物要能写出"未配置图片服务地址"，而不是 DNS/网络错误（#83 验收）。"""
    ext = ImageEvidenceExtractor(out_dir=tmp_path)
    monkeypatch.setattr(ext, "_load_runtime_config", lambda: ("", "", "m", ""))
    reasons: list[str] = []

    result = asyncio_run(
        ext.get_image_evidence({"urId": 1, "description": DESC_WITH_IMAGES}, gap_reasons=reasons)
    )

    assert result == ""
    assert len(reasons) == 1
    assert "未配置图片服务地址" in reasons[0]


def test_config_load_failure_degrades_to_injected_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """读配置失败不能拖垮复盘：用注入值/默认值继续，并把原因登记为证据缺口。"""
    from src.analyzer.image_evidence import DEFAULT_VISION_MODEL
    from src.config.manager import ConfigManager

    def _boom(self: ConfigManager, **kwargs: object) -> object:
        raise RuntimeError("config broken")

    monkeypatch.setattr(ConfigManager, "load", _boom)
    ext = ImageEvidenceExtractor(out_dir=tmp_path, base_url="https://api.example.com")

    async def _no_download(
        _urid: int,
        _dir: Path,
        _sources: object,
        _gap_reasons: list[str] | None = None,
    ) -> list[Path]:
        return []

    monkeypatch.setattr(ext, "_download_sources", _no_download)
    reasons: list[str] = []
    asyncio_run(ext.download_images(1, DESC_WITH_IMAGES, gap_reasons=reasons))

    # 读配置失败时，注入的 base_url 仍要能推导出 cos 端点（FC-M03）。
    assert ext._load_runtime_config() == (
        "",
        "https://api.example.com",
        DEFAULT_VISION_MODEL,
        "https://api.example.com",
    )
    assert any("读取运行时配置失败" in reason for reason in reasons)
    injected = ImageEvidenceExtractor(
        out_dir=tmp_path, cos_endpoint="https://cos.example.com", vision_model="vision-x"
    )
    assert injected._load_runtime_config() == (
        "",
        "",
        "vision-x",
        "https://cos.example.com",
    )


def test_download_failure_is_recorded_as_gap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """部分/全部图片下载失败必须进入 gap_reasons，而不能只写日志（C4）。"""
    ext = ImageEvidenceExtractor(out_dir=tmp_path)
    monkeypatch.setattr(ext, "_load_runtime_config", lambda: ("", "", "m", ""))

    async def _fail(_url: str, _dest: Path, _urid: int) -> bool:
        return False

    monkeypatch.setattr(ext, "_download_one", _fail)
    reasons: list[str] = []
    paths = asyncio_run(ext.download_images(7, DINGTALK_DESC, gap_reasons=reasons))

    assert paths == []
    assert any("1/1 张图片下载失败" in reason for reason in reasons)


def test_vision_failure_is_recorded_as_gap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """图片下载成功但视觉读图没返回文字，也要登记缺口（C4）。"""
    ext = ImageEvidenceExtractor(out_dir=tmp_path)
    image = tmp_path / "a.png"
    image.write_bytes(b"img")

    async def _download(_urid: int, _desc: str, *, gap_reasons: object = None) -> list[Path]:
        return [image]

    async def _empty(_path: Path) -> str:
        return ""

    monkeypatch.setattr(ext, "download_images", _download)
    monkeypatch.setattr(ext, "_vision_read", _empty)
    reasons: list[str] = []
    result = asyncio_run(
        ext.get_image_evidence({"urId": 8, "description": DINGTALK_DESC}, gap_reasons=reasons)
    )

    assert result == ""
    assert any("1/1 张图片未返回文字证据" in reason for reason in reasons)


def test_vision_model_is_configurable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """视觉模型跟随配置，而不是写死常量（#83）。"""
    ext = ImageEvidenceExtractor(out_dir=tmp_path)
    captured: dict[str, str] = {}

    async def _fake_call(api_key: str, base_url: str | None, model: str, data_url: str) -> str:
        captured["model"] = model
        return "ok"

    monkeypatch.setattr(ext, "_call_vision", _fake_call)
    monkeypatch.setattr(
        ext, "_load_runtime_config", lambda: ("k", "https://llm.example.com", "vision-x", "")
    )
    image = tmp_path / "a.png"
    image.write_bytes(b"not-a-real-png")

    assert asyncio_run(ext._vision_read(image)) == "ok"
    assert captured["model"] == "vision-x"


class _FakeStreamResponse:
    def __init__(
        self,
        *,
        status: int = 200,
        content_type: str = "image/png",
        chunks: tuple[bytes, ...] = (b"img",),
        location: str = "",
    ) -> None:
        self.status_code = status
        self.headers = {"content-type": content_type}
        if location:
            self.headers["location"] = location
        self._chunks = chunks

    async def __aenter__(self) -> _FakeStreamResponse:
        return self

    async def __aexit__(self, *args: object) -> bool:
        return False

    async def aiter_bytes(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            yield chunk


def _patch_httpx(monkeypatch: pytest.MonkeyPatch, response: _FakeStreamResponse) -> None:
    class _FakeClient:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        async def __aenter__(self) -> _FakeClient:
            return self

        async def __aexit__(self, *args: object) -> bool:
            return False

        def stream(self, method: str, url: str) -> _FakeStreamResponse:
            return response

    monkeypatch.setattr("httpx.AsyncClient", _FakeClient)


def _patch_httpx_sequence(
    monkeypatch: pytest.MonkeyPatch, responses: dict[str, _FakeStreamResponse]
) -> list[str]:
    """按 URL 返回响应并记录请求顺序（重定向测试用）。"""
    seen: list[str] = []

    class _FakeClient:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        async def __aenter__(self) -> _FakeClient:
            return self

        async def __aexit__(self, *args: object) -> bool:
            return False

        def stream(self, method: str, url: str) -> _FakeStreamResponse:
            seen.append(url)
            return responses[url]

    monkeypatch.setattr("httpx.AsyncClient", _FakeClient)
    return seen


class TestDownloadGuards:
    """图片 URL 来自故障单描述，不能把"200 + 任意响应体"都当截图。"""

    def test_image_is_saved(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        _patch_httpx(monkeypatch, _FakeStreamResponse(chunks=(b"img-bytes",)))
        ext = ImageEvidenceExtractor(out_dir=tmp_path)
        dest = tmp_path / "a.png"

        assert asyncio_run(ext._download_one("https://static.dingtalk.com/a.png", dest, 1))
        assert dest.read_bytes() == b"img-bytes"

    def test_non_image_content_type_is_rejected(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_httpx(monkeypatch, _FakeStreamResponse(content_type="text/html"))
        ext = ImageEvidenceExtractor(out_dir=tmp_path)
        dest = tmp_path / "a.png"

        assert not asyncio_run(ext._download_one("https://static.dingtalk.com/a.png", dest, 1))
        assert not dest.exists()

    def test_oversized_response_is_rejected(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_httpx(monkeypatch, _FakeStreamResponse(chunks=(b"x" * (MAX_IMAGE_BYTES + 1),)))
        ext = ImageEvidenceExtractor(out_dir=tmp_path)
        dest = tmp_path / "a.png"

        assert not asyncio_run(ext._download_one("https://static.dingtalk.com/a.png", dest, 1))
        assert not dest.exists()

    def test_empty_response_is_rejected(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_httpx(monkeypatch, _FakeStreamResponse(chunks=()))
        ext = ImageEvidenceExtractor(out_dir=tmp_path)
        dest = tmp_path / "a.png"

        assert not asyncio_run(ext._download_one("https://static.dingtalk.com/a.png", dest, 1))
        assert not dest.exists()

    def test_public_https_redirect_is_followed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        start = "https://static.dingtalk.com/a.png"
        real = "https://cdn.example.com/real.png"
        seen = _patch_httpx_sequence(
            monkeypatch,
            {
                start: _FakeStreamResponse(status=302, location=real),
                real: _FakeStreamResponse(chunks=(b"real-bytes",)),
            },
        )
        ext = ImageEvidenceExtractor(out_dir=tmp_path)
        dest = tmp_path / "a.png"

        assert asyncio_run(ext._download_one(start, dest, 1))
        assert dest.read_bytes() == b"real-bytes"
        assert seen == [start, real]

    def test_redirect_to_private_host_is_rejected(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        start = "https://static.dingtalk.com/a.png"
        seen = _patch_httpx_sequence(
            monkeypatch,
            {start: _FakeStreamResponse(status=302, location="https://127.0.0.1/a.png")},
        )
        ext = ImageEvidenceExtractor(out_dir=tmp_path)
        dest = tmp_path / "a.png"

        assert not asyncio_run(ext._download_one(start, dest, 1))
        assert not dest.exists()
        assert seen == [start], "拒绝后不得再向私网地址发请求"

    def test_redirect_chain_is_capped(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        urls = [f"https://static.dingtalk.com/{i}.png" for i in range(6)]
        responses = {
            url: _FakeStreamResponse(status=302, location=urls[i + 1])
            for i, url in enumerate(urls[:5])
        }
        seen = _patch_httpx_sequence(monkeypatch, responses)
        ext = ImageEvidenceExtractor(out_dir=tmp_path)
        dest = tmp_path / "a.png"

        assert not asyncio_run(ext._download_one(urls[0], dest, 1))
        assert not dest.exists()
        assert len(seen) == 4, "最多跟随 3 跳（首发 + 3 次重定向），不得无限跟随"
