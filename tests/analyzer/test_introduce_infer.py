"""引入单号自动推断（git blame 行级优先 → 文件级兜底）。"""

from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING

from src.analyzer.introduce_infer import (
    IntroduceInference,
    _task_no_from_message,
    apply_inference,
    infer_introduce_task_no,
    repo_name_from_commits,
    safe_repo_name,
)

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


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
    assert _task_no_from_message("89231231") == "89231231"
    assert _task_no_from_message("no task number") == ""
    assert _task_no_from_message("20261231 修复问题") == ""
    assert _task_no_from_message("13800138000 修复问题") == ""
    assert _task_no_from_message("修复问题 89231231") == ""


def test_apply_inference_fills_and_never_overrides_platform_value() -> None:
    task = {}
    ok = apply_inference(
        task,
        IntroduceInference(task_no="12123326", source="line", commit_id="deadbeef" * 4),
    )
    assert ok is True
    assert task["introduce_task_no"] == "12123326"
    assert task["introduce_task_no_source"] == "ai_inferred"
    assert task["introduce_task_no_commit_id"] == "deadbeef" * 4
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


def test_missing_commit_id_does_not_fall_back_to_head(tmp_path: Path) -> None:
    repo = tmp_path
    _init_repo(repo)
    target = repo / "a.txt"
    target.write_text("old line\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-q", "-m", "[5555555] introduce the bug")

    fix_commits = [
        {
            "code_changes": [
                {
                    "file_path": "a.txt",
                    "old_content": "old line\n",
                    "new_content": "new line\n",
                }
            ]
        }
    ]
    result = infer_introduce_task_no(repo_path=repo, fix_commits=fix_commits)
    assert result.task_no == ""
    assert "commit_id" in result.reason


def test_root_fix_commit_without_parent_skips_inference(tmp_path: Path) -> None:
    repo = tmp_path
    _init_repo(repo)
    target = repo / "a.txt"
    target.write_text("old line\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-q", "-m", "[6666666] root commit")
    head = _git(repo, "rev-parse", "HEAD")

    fix_commits = [
        {
            "commit_id": head,
            "code_changes": [
                {
                    "file_path": "a.txt",
                    "old_content": "old line\n",
                    "new_content": "new line\n",
                }
            ],
        }
    ]
    result = infer_introduce_task_no(repo_path=repo, fix_commits=fix_commits)
    assert result.task_no == ""
    assert "父提交" in result.reason


def test_multiple_fix_commits_use_their_own_parents(tmp_path: Path) -> None:
    repo = tmp_path
    _init_repo(repo)
    a_file = repo / "a.txt"
    a_file.write_text("old a\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-q", "-m", "[1111111] introduce a")

    b_file = repo / "b.txt"
    b_file.write_text("new b\n", encoding="utf-8")
    _git(repo, "add", "b.txt")
    _git(repo, "commit", "-q", "-m", "[2222222] add b in first fix")
    first_fix = _git(repo, "rev-parse", "HEAD")

    c_file = repo / "c.txt"
    c_file.write_text("old c\n", encoding="utf-8")
    _git(repo, "add", "c.txt")
    _git(repo, "commit", "-q", "-m", "[3333333] introduce c")
    c_file.write_text("fixed c\n", encoding="utf-8")
    _git(repo, "add", "c.txt")
    _git(repo, "commit", "-q", "-m", "[4444444] fix c")
    second_fix = _git(repo, "rev-parse", "HEAD")

    fix_commits = [
        {
            "commit_id": first_fix,
            "code_changes": [{"file_path": "b.txt", "old_content": "", "new_content": "new b\n"}],
        },
        {
            "commit_id": second_fix,
            "code_changes": [
                {
                    "file_path": "c.txt",
                    "old_content": "old c\n",
                    "new_content": "fixed c\n",
                }
            ],
        },
    ]
    result = infer_introduce_task_no(repo_path=repo, fix_commits=fix_commits)
    assert result.task_no == "3333333"
    assert result.source == "line"


def test_safe_repo_name_rejects_windows_unsafe_segments() -> None:
    for name in ("repo", "repo.git", "my-repo_1"):
        assert safe_repo_name(name) == name
    for name in (
        "",
        ".",
        "..",
        "a/b",
        "a\\b",
        "C:evil",
        "file:stream",
        "repo.",
        "CON",
        "com1",
        "CON.txt",
        "com1.log",
        "NUL.leak",
    ):
        assert safe_repo_name(name) == ""


def test_hunk_line_numbers_disambiguate_duplicate_lines(tmp_path: Path) -> None:
    repo = tmp_path
    _init_repo(repo)
    target = repo / "a.txt"
    target.write_text("dup\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-q", "-m", "[1111111] first duplicate line")

    target.write_text("dup\ndup\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-q", "-m", "[2222222] second duplicate line")
    before_fix = _git(repo, "rev-parse", "HEAD")

    target.write_text("dup\nfixed\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-q", "-m", "[4444444] fix second line")
    fix_commit = _git(repo, "rev-parse", "HEAD")
    diff = _git(repo, "diff", before_fix, fix_commit, "--", "a.txt")

    fix_commits = [
        {
            "commit_id": fix_commit,
            "code_changes": [{"file_path": "a.txt", "diff": diff}],
        }
    ]
    result = infer_introduce_task_no(repo_path=repo, fix_commits=fix_commits)
    assert result.task_no == "2222222"
    assert result.source == "line"


def test_unsafe_revision_strings_are_rejected(tmp_path: Path) -> None:
    repo = tmp_path
    _init_repo(repo)
    target = repo / "a.txt"
    target.write_text("old line\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-q", "-m", "[1111111] introduce the bug")
    head = _git(repo, "rev-parse", "HEAD")

    change = {
        "file_path": "a.txt",
        "old_content": "old line\n",
        "new_content": "new line\n",
    }
    bad_commit = infer_introduce_task_no(
        repo_path=repo,
        fix_commits=[{"commit_id": "--output=/tmp/evil", "code_changes": [change]}],
    )
    assert bad_commit.task_no == ""
    assert "commit_id" in bad_commit.reason

    bad_base = infer_introduce_task_no(
        repo_path=repo,
        fix_commits=[{"commit_id": head, "code_changes": [change]}],
        base_rev="--output=/tmp/evil",
    )
    assert bad_base.task_no == ""
    assert "base_rev" in bad_base.reason


def test_stale_hunk_line_number_is_not_blindly_blamed(tmp_path: Path) -> None:
    repo = tmp_path
    _init_repo(repo)
    target = repo / "a.txt"
    target.write_text("target\nother\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-q", "-m", "[1111111] introduce target line")

    target.write_text("target\nother\nextra\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-q", "-m", "[2222222] append extra line")

    target.write_text("fixed\nother\nextra\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-q", "-m", "[4444444] fix target line")
    fix_commit = _git(repo, "rev-parse", "HEAD")
    stale_diff = "@@ -2,1 +2,1 @@\n-target\n+fixed\n"

    fix_commits = [
        {
            "commit_id": fix_commit,
            "code_changes": [{"file_path": "a.txt", "diff": stale_diff}],
        }
    ]
    result = infer_introduce_task_no(repo_path=repo, fix_commits=fix_commits)
    assert result.task_no == "2222222"
    assert result.source == "file"


def test_inference_obeys_global_git_call_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path
    _init_repo(repo)
    target = repo / "a.txt"
    target.write_text("old line\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-q", "-m", "[1111111] introduce the bug")

    target.write_text("new line\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-q", "-m", "[2222222] fix the bug")
    fix_commit = _git(repo, "rev-parse", "HEAD")
    fix_commits = [
        {
            "commit_id": fix_commit,
            "code_changes": [
                {
                    "file_path": "a.txt",
                    "old_content": "old line\n",
                    "new_content": "new line\n",
                }
            ],
        }
    ]
    from src.analyzer import introduce_infer as module

    monkeypatch.setattr(module, "_MAX_GIT_CALLS", 1)
    result = infer_introduce_task_no(repo_path=repo, fix_commits=fix_commits)
    assert result.task_no == ""


def test_malformed_fix_commits_return_empty_without_raising(tmp_path: Path) -> None:
    repo = tmp_path
    _init_repo(repo)
    target = repo / "a.txt"
    target.write_text("old line\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-q", "-m", "[1111111] introduce the bug")

    malformed = [
        [None],
        [{"code_changes": [None, "x"]}],
        [{"commit_id": "abcdef1", "code_changes": "bad"}],
    ]
    for fix_commits in malformed:
        result = infer_introduce_task_no(
            repo_path=repo,
            fix_commits=fix_commits,  # type: ignore[arg-type]
        )
        assert result.task_no == ""


def test_repo_name_from_commits_handles_non_dict_entries() -> None:
    assert repo_name_from_commits([None]) == ""  # type: ignore[list-item]


def test_unexpected_git_failure_is_downgraded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path
    _init_repo(repo)
    from src.analyzer import introduce_infer as module

    def boom(*args: object, **kwargs: object) -> str:
        raise RuntimeError("boom")

    monkeypatch.setattr(module, "_git", boom)
    result = infer_introduce_task_no(
        repo_path=repo,
        fix_commits=[
            {
                "commit_id": "abcdef1",
                "code_changes": [
                    {"file_path": "a.txt", "old_content": "x\n", "new_content": "y\n"}
                ],
            }
        ],
    )
    assert result.task_no == ""
    assert "异常" in result.reason


def test_git_isolation_flags_and_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path
    _init_repo(repo)
    captured: dict[str, object] = {}

    class _Proc:
        returncode = 1
        stdout = ""

    def fake_run(cmd: list[str], **kwargs: object) -> _Proc:
        captured["cmd"] = cmd
        captured["env"] = kwargs["env"]
        return _Proc()

    from src.analyzer import introduce_infer as module

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    result = infer_introduce_task_no(
        repo_path=repo,
        fix_commits=[
            {
                "commit_id": "abcdef1",
                "code_changes": [
                    {"file_path": "a.txt", "old_content": "x\n", "new_content": "y\n"}
                ],
            }
        ],
    )
    assert result.task_no == ""
    cmd = captured["cmd"]
    assert isinstance(cmd, list)
    assert cmd[0] == "git"
    assert "--no-pager" in cmd
    assert "core.fsmonitor=false" in cmd
    assert f"core.hooksPath={os.devnull}" in cmd
    env = captured["env"]
    assert isinstance(env, dict)
    assert env["GIT_CONFIG_NOSYSTEM"] == "1"
    assert env["GIT_CONFIG_GLOBAL"] == os.devnull
    assert "GIT_CONFIG_PARAMETERS" not in env


def test_repo_without_git_directory_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("x\n", encoding="utf-8")
    result = infer_introduce_task_no(
        repo_path=tmp_path,
        fix_commits=[
            {
                "commit_id": "abcdef1",
                "code_changes": [
                    {"file_path": "a.txt", "old_content": "x\n", "new_content": "y\n"}
                ],
            }
        ],
    )
    assert result.task_no == ""
    assert "不受信任" in result.reason


def test_gitdir_file_repo_is_rejected(tmp_path: Path) -> None:
    (tmp_path / ".git").write_text("gitdir: /tmp/elsewhere\n", encoding="utf-8")
    result = infer_introduce_task_no(
        repo_path=tmp_path,
        fix_commits=[
            {
                "commit_id": "abcdef1",
                "code_changes": [
                    {"file_path": "a.txt", "old_content": "x\n", "new_content": "y\n"}
                ],
            }
        ],
    )
    assert result.task_no == ""
    assert "不受信任" in result.reason
