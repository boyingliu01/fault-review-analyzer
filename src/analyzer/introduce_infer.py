"""引入单号自动推断（AI 辅助查找）。

背景：故障复盘需要「引入单号」（introduce_task_no，引入缺陷的原始任务单）才能拉
引入侧代码变更作为根因证据。此前该字段只能由研发人员手工翻 git 历史、定位最初
commit 再回查任务单号——耗时且本可自动化。

本模块在研发云**未回显** introduce_task_no 时，用故障单自身的修复 commit 反推：

1. 取修复 commit 的变更文件与 `repo_url`（`CommitInfo.repo_url`）；
2. **行级优先**：对每个修复文件，用修复 diff 的 `-` 侧旧行（被删/被改的旧行，即
   缺陷引入时的代码）做 `git blame -L <行>,<行> <base> -- <file>`，blame 出来的
   最早 commit 即引入提交 → 从 commit message 提取任务单号；
3. **文件级兜底**：行级找不到时，用该文件**最早一次提交**（`git log --follow`）
   的 message 提取任务单号；
4. 置信分级：`line`（行级命中）> `file`（文件级兜底）> 无（None）；
5. 回填：写入 `task_data["introduce_task_no"]`，并留下
   `introduce_task_no_note = "AI辅助查找（行级/文件级，来源提交 <sha>）"`，
   不覆盖平台回显值。

约束（与仓库既有纪律一致）：
- 平台已回显的 introduce_task_no 永远优先，本模块只在 None 时生效；
- 本模块不抛异常、不写文件；找不到返回空结果（主流程不因推断失败中断）；
- 单号提取只认真实任务号形态：`[12123326] ...` 或 5-12 位纯数字；
- git 调用使用本地目录（`repo_path`），仓库由调用方准备（clone 或本地已有）；
  缺少仓库时返回空结果并在 `reason` 说明。

平台侧现状（#52 调研）：研发云没有按 commit 取 diff 的接口，也没有 git blame
接口，因此真实的引入提交只能在本地 git 仓库上做 blame 才能拿到。
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from loguru import logger

#: 从 commit message 提取任务单号：方括号包裹的数字，如 `[12123326] xxx`
_TASK_NO_RE = re.compile(r"\[(\d{5,12})\]")
#: 裸数字单号（出现在 message 里且长度合理）
_BARE_TASK_NO_RE = re.compile(r"(?<!\d)(\d{5,12})(?!\d)")

_MIN_TASK_NO_LEN = 5
_MAX_TASK_NO_LEN = 12
_GIT_TIMEOUT_SEC = 10
_BLAME_LINE_LIMIT = 40


@dataclass(frozen=True)
class IntroduceInference:
    """引入单号推断结果。

    `source` 取值：`line`（行级命中）/ `file`（文件级兜底）/ `""`（未推断出）。
    `reason` 为「为什么没推断出」或「命中依据」，供调试与人工复核。
    """

    task_no: str = ""
    source: str = ""
    reason: str = ""
    commit_id: str = ""


def _task_no_from_message(message: str) -> str:
    """从 commit message 提取任务单号（`[单号]` 优先，其次裸数字）。"""
    if not message:
        return ""
    found = _TASK_NO_RE.search(message)
    if found:
        return found.group(1)
    bare = _BARE_TASK_NO_RE.search(message)
    return bare.group(1) if bare else ""


def _valid_task_no(value: str) -> bool:
    return value.isdigit() and _MIN_TASK_NO_LEN <= len(value) <= _MAX_TASK_NO_LEN


def _valid_task_no_from_message(message: str) -> str:
    """从 commit message 提取并校验任务单号；提取不到/形态不符返回空串。"""
    task_no = _task_no_from_message(message)
    return task_no if _valid_task_no(task_no) else ""


def _text_field(change: dict[str, Any], key: str) -> str:
    """取变更字典的文本字段；缺省/None 归一为空串。"""
    value = change.get(key)
    return "" if value is None else str(value)


def _nonempty_stripped_set(text: str) -> set[str]:
    """文本按行 strip 后的非空行集合。"""
    return {line.strip() for line in text.splitlines() if line.strip()}


def _is_minus_content_line(line: str) -> bool:
    """是否删除侧内容行（排除 diff 文件头 `---`）。"""
    return line.startswith("-") and not line.startswith("---")


def _minus_lines_from_diff(diff: str) -> list[str]:
    """从 unified diff 抽 `-` 侧旧行（去掉前缀，最多 _BLAME_LINE_LIMIT 行）。"""
    lines: list[str] = []
    for line in diff.splitlines():
        if not _is_minus_content_line(line):
            continue
        if len(lines) >= _BLAME_LINE_LIMIT:
            break
        text = line[1:].strip()
        if text:
            lines.append(text)
    return lines


def _old_lines_absent_from_new(old: str, new: str) -> list[str]:
    """old 中去空白后、且在 new 里也出现的行全部剔除（保留顺序）。"""
    new_set = _nonempty_stripped_set(new)
    lines: list[str] = []
    for line in old.splitlines():
        text = line.strip()
        if not text:
            continue
        if text in new_set:
            continue
        lines.append(text)
    return lines


def _diff_minus_lines(change: dict[str, Any]) -> list[str]:
    """一条变更的「旧行」集合：优先用 diff 的 `-` 侧，缺 diff 用 old/new 内容比对。"""
    diff = _text_field(change, "diff")
    if diff:
        return _minus_lines_from_diff(diff)
    old = _text_field(change, "old_content")
    new = _text_field(change, "new_content")
    if not old:
        return []
    return _old_lines_absent_from_new(old, new)[:_BLAME_LINE_LIMIT]


def _git(ctx: Path, *args: str) -> str | None:
    """在 ctx 目录下跑 git；失败/超时返回 None（静默降级）。"""
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(ctx),
            capture_output=True,
            text=True,
            timeout=_GIT_TIMEOUT_SEC,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as e:
        logger.debug("git {} 失败: {}", " ".join(args[:2]), str(e)[:80])
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout or ""


def _commit_message(repo: Path, sha: str) -> str:
    """取某 commit 的 message（首行即可）。"""
    out = _git(repo, "log", "-1", "--format=%s", sha)
    return (out or "").strip()


def _find_line_number(text: str, needle: str) -> int:
    """text 中 strip 后等于 needle 的第一行行号；找不到返回 0。"""
    for index, line in enumerate(text.splitlines(), start=1):
        if line.strip() == needle:
            return index
    return 0


def _first_sha_from_blame(out: str | None) -> str:
    """blame --line-porcelain 输出首行的 commit sha；形状不对返回空串。"""
    if not out:
        return ""
    first = out.splitlines()[0].split()
    if first and len(first[0]) >= 7:
        return first[0]
    return ""


def _blame_line(repo: Path, rev: str, path: str, needle: str) -> str:
    """在 rev 版本的文件里找 needle 第一次出现行的 blame commit；找不到返回空串。"""
    # 先确认该 rev 下文件存在
    shown = _git(repo, "show", f"{rev}:{path}")
    if shown is None:
        return ""
    target_line = _find_line_number(shown, needle)
    if target_line <= 0:
        return ""
    out = _git(
        repo, "blame", "--line-porcelain", "-L", f"{target_line},{target_line}", rev, "--", path
    )
    return _first_sha_from_blame(out)


def _file_commits_before(repo: Path, path: str, rev: str) -> list[str]:
    """rev 之前该文件的提交（新→旧，--follow 处理改名）；找不到返回空列表。"""
    out = _git(repo, "log", "--follow", "--format=%H", rev, "--", path)
    if not out:
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


def _line_level_hit(repo: Path, rev: str, change: dict[str, Any]) -> tuple[str, str]:
    """单个变更文件的行级命中：(sha, task_no)；无命中返回 ("", "")。"""
    path = _text_field(change, "file_path")
    if not path:
        return "", ""
    for needle in _diff_minus_lines(change):
        sha = _blame_line(repo, rev, path, needle)
        if not sha:
            continue
        task_no = _valid_task_no_from_message(_commit_message(repo, sha))
        if task_no:
            return sha, task_no
    return "", ""


def _infer_line_level(
    repo: Path,
    rev: str,
    fix_changes: list[dict[str, Any]],
) -> tuple[str, str, str]:
    """行级优先：对每个修复文件用 `-` 侧旧行找 blame 引入 commit。"""
    for change in fix_changes:
        sha, task_no = _line_level_hit(repo, rev, change)
        if task_no:
            return task_no, sha, f"行级命中（blame 最早引入提交 {sha[:8]}）"
    return "", "", "旧行未在 git blame 命中可用提交"


def _file_level_hit(repo: Path, change: dict[str, Any], rev: str) -> tuple[str, str]:
    """单个文件级兜底命中：(task_no, sha)；无命中返回 ("", "")。

    只取修复提交（rev）之前该文件的最近一次带任务单号的提交，避免把建文件提交
    误当成引入提交；仍属低置信兜底，调用方在 note/source 中标明 `file` 级。
    """
    path = _text_field(change, "file_path")
    if not path:
        return "", ""
    for sha in _file_commits_before(repo, path, rev):
        task_no = _valid_task_no_from_message(_commit_message(repo, sha))
        if task_no:
            return task_no, sha
    return "", ""


def _infer_file_level(
    repo: Path, fix_changes: list[dict[str, Any]], rev: str
) -> tuple[str, str, str]:
    """文件级兜底：取每个修改文件在修复前最近一次带任务单号的提交。"""
    for change in fix_changes:
        task_no, sha = _file_level_hit(repo, change, rev)
        if task_no:
            return task_no, sha, f"文件级兜底（修复前最近提交 {sha[:8]}）"
    return "", "", "文件级兜底未找到带任务单号的提交"


def _repo_for_inference(repo_path: Path | str | None) -> tuple[Path | None, str]:
    """校验本地 git 仓库路径；不可用时返回 (None, 原因)。"""
    if not repo_path:
        return None, "未提供本地 git 仓库路径，无法做 blame"
    repo = Path(repo_path)
    if not repo.exists():
        return None, f"本地 git 仓库不存在：{repo}"
    return repo, ""


def _flatten_fix_changes(fix_commits: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """把各修复提交的 code_changes 摊平为一个列表。"""
    return [change for commit in fix_commits or [] for change in commit.get("code_changes") or []]


def _fix_commit_ids(fix_commits: list[dict[str, Any]] | None) -> set[str]:
    """修复提交里非空的 commit_id 集合（字符串化）。"""
    return {str(commit.get("commit_id")) for commit in fix_commits or [] if commit.get("commit_id")}


def _timestamp_row(line: str) -> tuple[int, str] | None:
    """解析 `git log --format=%ct %H` 的一行；形状不对返回 None。"""
    parts = line.split()
    if len(parts) != 2:
        return None
    if not parts[0].isdigit():
        return None
    return int(parts[0]), parts[1]


def _timestamp_rows(text: str) -> list[tuple[int, str]]:
    """把多行 `%ct %H` 文本解析成 (时间, sha) 列表。"""
    rows: list[tuple[int, str]] = []
    for line in text.splitlines():
        row = _timestamp_row(line)
        if row is not None:
            rows.append(row)
    return rows


def _earliest_fix_id(repo: Path, fix_ids: set[str]) -> str:
    """按提交时间取最早的修复 commit；git 不可用时退回字典序（保持确定性）。"""
    out = _git(repo, "log", "--no-walk", "--format=%ct %H", *sorted(fix_ids))
    rows = _timestamp_rows(out or "")
    if not rows:
        return min(fix_ids)
    rows.sort()
    return rows[0][1]


def _base_rev_for_blame(repo: Path, fix_commits: list[dict[str, Any]] | None, base_rev: str) -> str:
    """默认 HEAD 时改取最早修复提交的 parent；取不到 parent 返回空串（不做 blame）。"""
    if base_rev != "HEAD":
        return base_rev
    fix_ids = _fix_commit_ids(fix_commits)
    if not fix_ids:
        return base_rev
    first = _earliest_fix_id(repo, fix_ids)
    parent = (_git(repo, "rev-parse", f"{first}^") or "").strip()
    return parent


def task_commits_for_infer(task_dict: dict[str, Any]) -> list[dict[str, Any]]:
    """取 task_dict.development.commits（缺失/非法返回空列表）。"""
    development = task_dict.get("development")
    if not isinstance(development, dict):
        return []
    commits = development.get("commits")
    return commits if isinstance(commits, list) else []


def has_introduce_task_no(task_dict: dict[str, Any]) -> bool:
    """平台是否已回显引入单号（含 camelCase 变体）。"""
    return bool(task_dict.get("introduce_task_no") or task_dict.get("introduceTaskNo"))


def safe_repo_name(name: str) -> str:
    """仓库目录名必须是单个普通路径段，拒绝空名、. / .. 与路径分隔符。"""
    if name in ("", ".", ".."):
        return ""
    if "/" in name or "\\" in name:
        return ""
    return name


def repo_name_from_commits(commits: list[dict[str, Any]]) -> str:
    """取首条 commit 的 repo_url 末段并去掉 .git；无/非法则返回空串。"""
    if not commits:
        return ""
    repo_url = commits[0].get("repo_url")
    name = str(repo_url or "").rstrip("/").rsplit("/", 1)[-1]
    if name.endswith(".git"):
        name = name[:-4]
    return safe_repo_name(name)


def infer_repo_path(task_dict: dict[str, Any]) -> Path | None:
    """定位可做 blame 的本地仓库目录；前置条件不满足返回 None。"""
    if has_introduce_task_no(task_dict):
        return None
    repo_root = os.environ.get("INTRODUCE_REPO_ROOT", "").strip()
    if not repo_root:
        return None
    repo_name = repo_name_from_commits(task_commits_for_infer(task_dict))
    if not repo_name:
        return None
    repo_path = Path(repo_root) / repo_name
    return repo_path if repo_path.exists() else None


def _prepare_inference(
    repo: Path, fix_commits: list[dict[str, Any]] | None, base_rev: str
) -> tuple[list[dict[str, Any]], str, str]:
    """摊平变更并确定 blame 基线；失败返回空变更 + 原因。"""
    fix_changes = _flatten_fix_changes(fix_commits)
    if not fix_changes:
        return [], "", "故障单没有代码变更，无法推断引入单号"
    rev = _base_rev_for_blame(repo, fix_commits, base_rev)
    if not rev:
        return [], "", "无法确定修复提交的父提交，跳过引入单号推断"
    return fix_changes, rev, ""


def infer_introduce_task_no(
    *,
    repo_path: Path | str | None,
    fix_commits: list[dict[str, Any]],
    base_rev: str = "HEAD",
) -> IntroduceInference:
    """由本地 git 仓库推断引入单号（平台未回显时的兜底）。

    Args:
        repo_path: 本地 git 仓库目录；None/不存在 ⇒ 直接返回空结果。
        fix_commits: 故障单自身的代码变更（`code_analysis` 的 commits 形态），含
            `commit_id` / `code_changes[].file_path + diff`。
        base_rev: blame 用的基线 revision（默认 HEAD）。

    Returns: `IntroduceInference`，推断不出时 task_no 为空。
    """
    repo, reason = _repo_for_inference(repo_path)
    if repo is None:
        return IntroduceInference(reason=reason)

    fix_changes, rev, reason = _prepare_inference(repo, fix_commits, base_rev)
    if not fix_changes:
        return IntroduceInference(reason=reason)

    task_no, sha, reason = _infer_line_level(repo, rev, fix_changes)
    if task_no:
        return IntroduceInference(task_no=task_no, source="line", reason=reason, commit_id=sha)

    task_no, sha, file_reason = _infer_file_level(repo, fix_changes, rev)
    if task_no:
        return IntroduceInference(task_no=task_no, source="file", reason=file_reason, commit_id=sha)

    return IntroduceInference(reason=f"{reason}；{file_reason}")


def apply_inference(task_data: dict[str, Any], inference: IntroduceInference) -> bool:
    """把推断结果回填进 task_data（只填空缺值，带「AI辅助查找」备注）。

    Returns: 是否发生了回填（True 表示 task_data 被写入）。
    """
    if not inference.task_no:
        return False
    if task_data.get("introduce_task_no") or task_data.get("introduceTaskNo"):
        # 平台已回显，不覆盖
        return False
    task_data["introduce_task_no"] = inference.task_no
    task_data["introduce_task_no_source"] = "ai_inferred"
    task_data["introduce_task_no_note"] = (
        f"AI辅助查找（{inference.source}级，来源提交 {inference.commit_id[:8]}）"
    )
    return True
