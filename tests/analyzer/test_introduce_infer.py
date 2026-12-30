"""引入单号自动推断（git blame 行级优先 → 文件级兜底）。"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

from src.analyzer.introduce_infer import (
    IntroduceInference,
    _task_no_from_message,
    apply_inference,
    infer_introduce_task_no,
)

if TYPE_CHECKING:
    from pathlib import Path


def _git(repo: Path, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True)
    return out.stdout.strip()


def _init_repo(repo: Path) -> None:
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "test")


def test_task_no_from_message() -> None:
    assert _task_no_from_message("[12123326] fix connection leak") == "12123326"
    assert _task_no_from_message("89231231 修复问题") == "89231231"
    assert _task_no_from_message("no task number") == ""


def test_apply_inference_fills_and_never_overrides_platform_value() -> None:
    task = {}
    ok = apply_inference(
        task,
        IntroduceInference(task_no="12123326", source="line", commit_id="deadbeef" * 4),
    )
    assert ok is True
    assert task["introduce_task_no"] == "12123326"
    assert task["introduce_task_no_source"] == "ai_inferred"
    assert "AI辅助查找" in task["introduce_task_no_note"]

    existing = {"introduce_task_no": "999999"}
    assert (
        apply_inference(
            existing, IntroduceInference(task_no="12123326", source="line", commit_id="abc")
        )
        is False
    )
    assert existing["introduce_task_no"] == "999999"


def test_line_level_inference_uses_git_blame(tmp_path: Path) -> None:
    repo = tmp_path
    _init_repo(repo)
    target = repo / "a.txt"
    target.write_text("old line\nkeep\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-q", "-m", "[1111111] introduce the bug")

    target.write_text("new line\nkeep\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-q", "-m", "[2222222] fix the bug")
    head = _git(repo, "rev-parse", "HEAD")

    fix_commits = [
        {
            "commit_id": head,
            "message": "[2222222] fix the bug",
            "code_changes": [
                {
                    "file_path": "a.txt",
                    "old_content": "old line\nkeep\n",
                    "new_content": "new line\nkeep\n",
                }
            ],
        }
    ]
    result = infer_introduce_task_no(repo_path=repo, fix_commits=fix_commits)
    assert result.task_no == "1111111"
    assert result.source == "line"


def test_file_level_fallback_when_no_line_match(tmp_path: Path) -> None:
    repo = tmp_path
    _init_repo(repo)
    target = repo / "b.txt"
    target.write_text("alpha\nbeta\n", encoding="utf-8")
    _git(repo, "add", "b.txt")
    _git(repo, "commit", "-q", "-m", "[3333333] add file")

    target.write_text("alpha\nbeta\ngamma\n", encoding="utf-8")
    _git(repo, "add", "b.txt")
    _git(repo, "commit", "-q", "-m", "[4444444] extend file")
    head = _git(repo, "rev-parse", "HEAD")

    fix_commits = [
        {
            "commit_id": head,
            "message": "[4444444] extend file",
            "code_changes": [
                {
                    "file_path": "b.txt",
                    "old_content": "alpha\nbeta\n",
                    "new_content": "alpha\nbeta\ngamma\n",
                }
            ],
        }
    ]
    result = infer_introduce_task_no(repo_path=repo, fix_commits=fix_commits)
    assert result.task_no == "3333333"
    assert result.source == "file"


def test_no_repo_returns_empty_with_reason() -> None:
    result = infer_introduce_task_no(
        repo_path=None, fix_commits=[{"code_changes": [{"file_path": "a"}]}]
    )
    assert result.task_no == ""
    assert "repo" in result.reason.lower() or "仓库" in result.reason
