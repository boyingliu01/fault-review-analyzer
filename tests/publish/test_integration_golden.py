"""全链路 golden：CLI 之外的每一层都走真实实现，只把 HTTP 换成 MockTransport。

覆盖：真实 `PublishCloud` + `APIClient`（MockTransport）、真实 render/lock/audit、
真实 `orchestrate`。断言三面事实——请求报文（写什么）、stdout 逐字（给人看什么）、
审计行（留什么证据），并检查锁与未确认标记的最终状态。
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import TYPE_CHECKING, Any

import httpx
import pytest

from src.api.client import APIClient
from src.publish.cloud import PublishCloud
from src.publish.models import Action, Reason
from src.publish.runner import orchestrate
from src.publish.template import FIRST_LINE, render_conclusion
from tests.publish.conftest import FIXED, audit_records, clock, write_artifact

if TYPE_CHECKING:
    from pathlib import Path

PAYLOAD: dict[str, Any] = {
    "root_causes": [
        {"description": "空指针未判空", "cause_type": "编码缺陷", "evidence": ["NPE at L42"]},
    ],
    "improvements": [
        {"measure": "补充入参校验", "priority": "P0"},
    ],
    "conclusion_review": {"verdict": "通过"},
}


def _response(data: Any, *, code: str = "0", status: int = 200) -> httpx.Response:
    return httpx.Response(status, json={"code": code, "data": data})


# 按后缀整值应答的端点；`/adAnalysis/created/task-analysis` 必须在通用
# `/adAnalysis/task-analysis` 之前，否则会被后者截走。
_STATIC_ROUTES: tuple[tuple[str, dict[str, Any]], ...] = (
    ("/1/detail", {}),
    ("/task-analysis-priv", {"basicEdit": True, "admin": False}),
    ("/adAnalysis/created/task-analysis", {}),
)


class _Routes:
    """按路径分派内部平台四类端点；记录每次请求供断言。"""

    def __init__(self, *, existing: str | None = None) -> None:
        self.existing = existing
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self._dispatch(request.url.path, request)

    def _dispatch(self, path: str, request: httpx.Request) -> httpx.Response:
        for suffix, payload in _STATIC_ROUTES:
            if path.endswith(suffix):
                return _response(payload)
        if path.endswith("/adAnalysis/task-analysis"):
            return self._task_analysis(request)
        if path.endswith("/inter-analysis"):
            return _response({"apiDevTaskAnalysis": None, "apiTestTaskAnalysis": None})
        raise AssertionError(f"未预期的端点：{request.method} {path}")

    def _task_analysis(self, request: httpx.Request) -> httpx.Response:
        role = json.loads(request.content)["analysisRole"]
        conclusion = self.existing if role == "dev" else None
        analysis = {"conclusion": conclusion, "isConfirm": None}
        return _response({"taskAnalysis": analysis})

    def by_suffix(self, suffix: str) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.path.endswith(suffix)]


def _cloud(routes: _Routes) -> PublishCloud:
    client = APIClient("https://devcloud.example", token="token-abc", retry=1)
    client._client = httpx.AsyncClient(
        base_url="https://devcloud.example",
        transport=httpx.MockTransport(routes),
        trust_env=False,
    )
    return PublishCloud(client)


async def _run(tmp_path: Path, routes: _Routes, *, apply: bool):
    write_artifact(tmp_path, "123", PAYLOAD)
    return await orchestrate(
        task_arg="123",
        user_id_arg="7",
        apply=apply,
        dry_run_flag=not apply,
        output_root=tmp_path / "output",
        lock_root=tmp_path / "locks",
        audit_root=tmp_path / "audit",
        clock=clock,
        env={"DEVCLOUD_ACCESS_TOKEN": "token-abc", "DEVCLOUD_WRITEBACK_ALLOW": "1"},
        cloud=_cloud(routes),
    )


# @test REQ-7
class TestFullWriteGolden:
    async def test_requests_stdout_audit_and_lock(self, tmp_path: Path) -> None:
        routes = _Routes()
        result = await _run(tmp_path, routes, apply=True)
        expected = render_conclusion(PAYLOAD)

        assert result.action == Action.WRITE
        assert result.exit_code == 0
        assert result.stdout_lines == [
            "已写入：task_id=123 role=dev "
            f"chars={len(expected.text)} sha256={result.conclusion_sha256}"
        ]

        domestic = routes.by_suffix("/adAnalysis/task-analysis")
        assert [json.loads(r.content)["analysisRole"] for r in domestic] == [
            "dev",
            "test",
            "mgr",
        ] * 2, "第 4 步与锁内第 8 步各读一遍三角色"
        assert all(json.loads(r.content)["taskNo"] == "123" for r in domestic)

        writes = routes.by_suffix("/adAnalysis/created/task-analysis")
        assert len(writes) == 1, "写只许一次（AC-8）"
        assert writes[0].url.params["userId"] == "7"
        assert json.loads(writes[0].content) == {
            "taskId": 123,
            "analysisRole": "dev",
            "conclusion": expected.text,
        }

        records = audit_records(tmp_path / "audit")
        assert len(records) == 1
        record = records[0]
        assert sorted(record) == sorted(
            [
                "ts",
                "task_id",
                "role",
                "step",
                "action",
                "reason",
                "user_id",
                "artifact_path",
                "artifact_sha256",
                "conclusion_sha256",
                "conclusion_chars",
                "original_chars",
                "truncated",
                "http_status",
                "business_code",
                "message",
            ]
        )
        assert record["ts"] == FIXED.isoformat(timespec="seconds")
        assert (record["action"], record["reason"], record["step"]) == ("write", "none", "8")
        assert record["message"] is None
        assert record["conclusion_chars"] == len(expected.text)
        assert record["original_chars"] == expected.original_chars
        assert record["artifact_path"].endswith("review_123.json")
        assert record["user_id"] == 7
        assert record["http_status"] == 200 and record["business_code"] == "0"

        assert not (tmp_path / "locks" / "123.lock").exists(), "写成功必须释放锁"
        assert not (tmp_path / "locks" / "123.uncertain").exists()

    async def test_audit_jsonl_is_compact_and_sorted(self, tmp_path: Path) -> None:
        await _run(tmp_path, _Routes(), apply=True)
        line = (tmp_path / "audit" / "2026-11.jsonl").read_text(encoding="utf-8").strip()
        assert line.startswith('{"action":"write",')
        assert '": ' not in line and '", "' not in line
        json.loads(line)


class TestFullSkipGolden:
    async def test_existing_conclusion_blocks_write(self, tmp_path: Path) -> None:
        routes = _Routes(existing="人工结论")
        result = await _run(tmp_path, routes, apply=False)

        assert result.action == Action.SKIP
        assert result.reason == Reason.EXISTING_CONCLUSION
        assert result.exit_code == 3
        assert result.stdout_lines == ["跳过：已有结论 source=adAnalysis.dev"]
        assert routes.by_suffix("/adAnalysis/created/task-analysis") == []
        assert routes.by_suffix("/inter-analysis") == [], "国内命中后不再读国际"

        record = audit_records(tmp_path / "audit")[-1]
        assert record["message"] == "已有结论 source=adAnalysis.dev"
        assert record["action"] == "skip"


class TestFullDryRunGolden:
    async def test_preview_carries_disclaimer_first_line(self, tmp_path: Path) -> None:
        routes = _Routes()
        result = await _run(tmp_path, routes, apply=False)

        assert result.exit_code == 0
        assert result.stdout_lines[3] == FIRST_LINE
        assert result.stdout_lines[4:] == render_conclusion(PAYLOAD).text.splitlines()[1:]
        assert routes.by_suffix("/adAnalysis/created/task-analysis") == []
        assert not (tmp_path / "locks").exists()


def _parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value)


@pytest.mark.parametrize("ts", [FIXED.isoformat(timespec="seconds")])
def test_ts_is_beijing_time(ts: str) -> None:
    parsed = _parse_ts(ts)
    offset = parsed.utcoffset()
    assert offset is not None
    assert offset.total_seconds() == 8 * 3600
