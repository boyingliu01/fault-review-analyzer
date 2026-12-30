"""回调 payload 的详细复盘报告链接（仅单任务 job 附带）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from src.api.job_store import JobStore
from src.api.server import _callback_payload, _report_url_for_job
from src.utils.report_url import build_report_url, review_report_url

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def test_build_report_url_only_accepts_http_prefix() -> None:
    assert build_report_url("https://r.example.com/reports/", 42) == (
        "https://r.example.com/reports/review_42.html"
    )
    assert build_report_url("http://r.example.com", 42) == ("http://r.example.com/review_42.html")
    assert build_report_url("ftp://r.example.com", 42) == ""
    assert build_report_url("", 42) == ""


def test_review_report_url_reads_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REPORT_URL_PREFIX", "https://r.example.com/reports")
    assert review_report_url(7) == "https://r.example.com/reports/review_7.html"


def test_callback_payload_report_url_is_optional() -> None:
    base = _callback_payload("a" * 32, "completed", 1, 1)
    assert "report_url" not in base
    assert base["result_url"].endswith("/result")

    with_url = _callback_payload("a" * 32, "completed", 1, 1, report_url="https://x/review_1.html")
    assert with_url["report_url"] == "https://x/review_1.html"


def test_report_url_for_job_only_when_single_task(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("REPORT_URL_PREFIX", "https://r.example.com/reports")
    store = JobStore(db_path=tmp_path / "jobs.db")
    try:
        one, _ = store.create_or_get(
            task_ids=[42],
            conclusion_mode="force",
            options={"use_llm": True},
            options_digest="d1",
            callback_url=None,
            batch_name=None,
            incident_meta=None,
        )
        assert _report_url_for_job(store, one) == "https://r.example.com/reports/review_42.html"

        two, _ = store.create_or_get(
            task_ids=[42, 43],
            conclusion_mode="force",
            options={"use_llm": True},
            options_digest="d2",
            callback_url=None,
            batch_name=None,
            incident_meta=None,
        )
        assert _report_url_for_job(store, two) == ""
    finally:
        store.close()
