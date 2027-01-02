"""`scripts/fetch_standards_online.py` 的 docId 与协议边界测试。"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "fetch_standards_online.py"


def _load_module() -> Any:
    spec = importlib.util.spec_from_file_location("fetch_standards_online", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def fetcher() -> Any:
    return _load_module()


def test_safe_doc_id_rejects_path_traversal(fetcher: Any) -> None:
    assert fetcher._safe_doc_id(4059) == "4059"
    with pytest.raises(ValueError):
        fetcher._safe_doc_id("../outside")
    with pytest.raises(ValueError):
        fetcher._safe_doc_id(None)
    with pytest.raises(ValueError):
        fetcher._safe_doc_id(True)


def test_safe_docs_skips_invalid_entries(fetcher: Any) -> None:
    docs = [{"docId": 4059, "name": "ok"}, {"docId": "../bad", "name": "bad"}, {}]
    safe, skipped = fetcher._safe_docs(docs)
    assert [doc["docId"] for doc in safe] == [4059]
    assert skipped == 2


def test_http_get_rejects_non_https(fetcher: Any) -> None:
    with pytest.raises(RuntimeError, match="协议错误"):
        fetcher.http_get("file:///etc/passwd", {})


def test_write_pair_restores_old_files_on_meta_failure(
    fetcher: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = tmp_path / "doc.md"
    meta = tmp_path / "doc.meta.json"
    body.write_text("old-body", encoding="utf-8")
    meta.write_text("old-meta", encoding="utf-8")
    real_write = fetcher._write_atomic

    def fail_on_meta(path: Path, text: str) -> None:
        if path == meta:
            raise OSError("disk full")
        real_write(path, text)

    monkeypatch.setattr(fetcher, "_write_atomic", fail_on_meta)
    with pytest.raises(OSError):
        fetcher._write_pair(body, "new-body", meta, "new-meta")
    assert body.read_text(encoding="utf-8") == "old-body"
    assert meta.read_text(encoding="utf-8") == "old-meta"
