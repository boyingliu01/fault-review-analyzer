"""AC-4 / AC-20：产物来源优先级、合法性、sha256 口径。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from src.publish.artifact import load_artifact
from src.publish.models import ArtifactInvalidError, ArtifactMissingError


class _FakeCache:
    def __init__(self, value: Any = None, error: Exception | None = None) -> None:
        self.value = value
        self.error = error

    def load_analysis(self, task_id: int) -> Any:
        if self.error is not None:
            raise self.error
        return self.value


def _write_json(path: Path, payload: Any, *, bom: bool = False) -> bytes:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if bom:
        raw = b"\xef\xbb\xbf" + raw
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return raw


def _artifact_dir(tmp_path: Path) -> Path:
    return tmp_path / "output"


PAYLOAD = {"root_causes": [{"description": "x"}], "improvements": []}


# @test REQ-2
class TestFileSource:
    def test_hashes_raw_bytes(self, tmp_path: Path) -> None:
        expected = _write_json(_artifact_dir(tmp_path) / "review" / "review_123.json", PAYLOAD)
        loaded = load_artifact(
            "123", _FakeCache(error=AssertionError("不得回退缓存")), _artifact_dir(tmp_path)
        )
        assert loaded.payload == PAYLOAD
        assert loaded.path.endswith("review_123.json")
        assert loaded.sha256 == hashlib.sha256(expected).hexdigest()

    def test_normalizes_leading_zeros(self, tmp_path: Path) -> None:
        _write_json(_artifact_dir(tmp_path) / "review" / "review_123.json", PAYLOAD)
        loaded = load_artifact("00123", _FakeCache(), _artifact_dir(tmp_path))
        assert loaded.path.endswith("review_123.json")

    def test_corrupt_file_does_not_fall_back(self, tmp_path: Path) -> None:
        path = _artifact_dir(tmp_path) / "review" / "review_123.json"
        path.parent.mkdir(parents=True)
        path.write_text("{not json", encoding="utf-8")
        with pytest.raises(ArtifactInvalidError) as exc:
            load_artifact("123", _FakeCache(value=PAYLOAD), _artifact_dir(tmp_path))
        assert "review_123.json" in str(exc.value)

    @pytest.mark.parametrize(
        "payload",
        [
            [1, 2, 3],
            {"root_causes": 42},
            {"improvements": {"a": 1}},
        ],
    )
    def test_structure_invalid(self, tmp_path: Path, payload: Any) -> None:
        _write_json(_artifact_dir(tmp_path) / "review" / "review_123.json", payload)
        with pytest.raises(ArtifactInvalidError):
            load_artifact("123", _FakeCache(), _artifact_dir(tmp_path))

    def test_missing_keys_are_not_corruption(self, tmp_path: Path) -> None:
        _write_json(_artifact_dir(tmp_path) / "review" / "review_123.json", {})
        loaded = load_artifact("123", _FakeCache(), _artifact_dir(tmp_path))
        assert loaded.payload == {}

    def test_unreadable_file_is_invalid(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        path = _artifact_dir(tmp_path) / "review" / "review_123.json"
        _write_json(path, PAYLOAD)

        def _boom(self: Path) -> bytes:
            raise OSError("denied")

        monkeypatch.setattr(Path, "read_bytes", _boom)
        with pytest.raises(ArtifactInvalidError):
            load_artifact("123", _FakeCache(value=PAYLOAD), _artifact_dir(tmp_path))

    def test_directory_at_path_does_not_fall_back(self, tmp_path: Path) -> None:
        # 路径被同名目录占用也是"存在却读不动"，按模块口径不得静默改用缓存。
        path = _artifact_dir(tmp_path) / "review" / "review_123.json"
        path.mkdir(parents=True)
        with pytest.raises(ArtifactInvalidError):
            load_artifact("123", _FakeCache(value=PAYLOAD), _artifact_dir(tmp_path))

    def test_dangling_symlink_does_not_fall_back(self, tmp_path: Path) -> None:
        # 悬空软链 `exists()` 为 False，但它占着产物路径，同样不得静默回退缓存。
        path = _artifact_dir(tmp_path) / "review" / "review_123.json"
        path.parent.mkdir(parents=True)
        try:
            path.symlink_to(path.parent / "missing.json")
        except (OSError, NotImplementedError):
            pytest.skip("本机不允许创建符号链接")
        with pytest.raises(ArtifactInvalidError):
            load_artifact("123", _FakeCache(value=PAYLOAD), _artifact_dir(tmp_path))

    def test_valid_symlink_is_rejected(self, tmp_path: Path) -> None:
        # 有效软链会被 exists() 跟随：不拒就会把别的单号的产物当成本单结论发布。
        root = _artifact_dir(tmp_path)
        target = root / "review" / "review_456.json"
        target.parent.mkdir(parents=True)
        target.write_text(json.dumps(PAYLOAD), encoding="utf-8")
        path = root / "review" / "review_123.json"
        try:
            path.symlink_to(target)
        except (OSError, NotImplementedError):
            pytest.skip("本机不允许创建符号链接")
        with pytest.raises(ArtifactInvalidError):
            load_artifact("123", _FakeCache(value=PAYLOAD), root)


class TestCacheSource:
    def test_canonical_hash_is_whitespace_and_order_independent(self, tmp_path: Path) -> None:
        first = {"b": 1, "a": [2], "root_causes": []}
        second = {"a": [2], "root_causes": [], "b": 1}
        loaded_first = load_artifact("123", _FakeCache(value=first), _artifact_dir(tmp_path))
        loaded_second = load_artifact("123", _FakeCache(value=second), _artifact_dir(tmp_path))
        canonical = json.dumps(
            first, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        assert loaded_first.sha256 == loaded_second.sha256 == hashlib.sha256(canonical).hexdigest()
        assert loaded_first.path == "cache:analysis/123"

    def test_none_means_missing(self, tmp_path: Path) -> None:
        with pytest.raises(ArtifactMissingError) as exc:
            load_artifact("123", _FakeCache(value=None), _artifact_dir(tmp_path))
        assert "review_123.json" in str(exc.value)

    def test_cache_error_is_invalid(self, tmp_path: Path) -> None:
        with pytest.raises(ArtifactInvalidError):
            load_artifact(
                "123", _FakeCache(error=RuntimeError("table broken")), _artifact_dir(tmp_path)
            )

    def test_non_standard_json_numbers_are_invalid(self, tmp_path: Path) -> None:
        """NaN/Infinity 不是合法 JSON 字面量：canonical sha256 不可跨实现复现。"""
        payload = {"root_causes": [], "improvements": [], "score": float("nan")}
        with pytest.raises(ArtifactInvalidError):
            load_artifact("123", _FakeCache(value=payload), _artifact_dir(tmp_path))

    @pytest.mark.parametrize(
        "value",
        [
            [1, 2],
            "string",
            {"root_causes": "nope"},
            {"improvements": 5},
            {"root_causes": [], "improvements": [], "bad": {1, 2}},
        ],
    )
    def test_invalid_shapes(self, tmp_path: Path, value: Any) -> None:
        with pytest.raises(ArtifactInvalidError):
            load_artifact("123", _FakeCache(value=value), _artifact_dir(tmp_path))


class TestMissing:
    def test_both_sources_absent(self, tmp_path: Path) -> None:
        with pytest.raises(ArtifactMissingError) as exc:
            load_artifact("123", _FakeCache(value=None), _artifact_dir(tmp_path))
        assert "output/review/review_123.json" in str(exc.value).replace("\\", "/")

    def test_missing_file_but_cache_used(self, tmp_path: Path) -> None:
        loaded = load_artifact("123", _FakeCache(value=PAYLOAD), _artifact_dir(tmp_path))
        assert loaded.path.startswith("cache:analysis/")
