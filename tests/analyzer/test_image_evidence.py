"""ImageEvidenceExtractor 单元测试。"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from loguru import logger

from src.analyzer.image_evidence import (
    DownloadOutcome,
    ImageEvidenceExtractor,
    extract_image_refs,
    resolve_url,
)

if TYPE_CHECKING:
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
    """已解析的 https://platform.example.com URL 也应被识别。"""
    desc = (
        "![image.png](https://platform.example.com/cos-devspace/task/default_add/abc-1/photo.jpg)"
    )
    refs = extract_image_refs(desc)
    assert refs == [("default_add", "abc-1", "photo.jpg")]


def test_resolve_url() -> None:
    """#83：端点由调用方解析后传入，模块内不再有写死的域名。"""
    url = resolve_url("default_add", "abc-123", "image.png", "https://cos.example.com/")
    assert url == "https://cos.example.com/cos-devspace/task/default_add/abc-123/image.png"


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
    ext = ImageEvidenceExtractor(out_dir=tmp_path, cos_endpoint="")

    async def _fake_download(_urid: int, _desc: str) -> DownloadOutcome:
        return DownloadOutcome()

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
