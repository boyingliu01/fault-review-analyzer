"""引入单号自动推断（AI 辅助查找）。

背景：故障复盘需要「引入单号」（introduce_task_no，引入缺陷的原始任务单）才能拉
引入侧代码变更作为根因证据。此前该字段只能由研发人员手工翻 git 历史、定位最初
commit 再回查任务单号——耗时且本可自动化。

本模块在研发云**未回显** introduce_task_no 时，用故障单自身的修复 commit 反推：

1. 取修复 commit 的变更文件与 `repo_url`（`CommitInfo.repo_url`）；
2. **行级优先**：对每个修复提交的每个文件变更，用**该修复提交自己的父提交**作为
   基线（多个修复提交不共用最早基线），把修复 diff 的 `-` 侧旧行（被删/被改的
   旧行，即缺陷引入时的代码）做 `git blame -L <行>,<行> <base> -- <file>`，blame
   出来的最早 commit 即引入提交 → 从 commit message 提取任务单号；
3. **文件级兜底**：行级找不到时，用该文件在该修复提交**之前最近一次带任务单号
   的提交**（`git log --follow`）的 message 提取任务单号；
4. 置信分级：`line`（行级命中）> `file`（文件级兜底）> 无（None）；
5. 回填：写入 `task_data["introduce_task_no"]`，并留下
   `introduce_task_no_note = "AI辅助查找（行级/文件级，来源提交 <sha>）"`，
   不覆盖平台回显值。

约束（与仓库既有纪律一致）：
- 平台已回显的 introduce_task_no 永远优先，本模块只在 None 时生效；
- 本模块不抛异常、不写文件；找不到返回空结果（主流程不因推断失败中断）；
- 单号提取只认真实任务号形态：`[12123326] ...`，或**行首**独立的 5-12 位纯数字
  （排除 8 位日期与 11 位手机号形态）；
- git 调用使用本地目录（`repo_path`），仓库由调用方准备（clone 或本地已有）；
  缺少仓库时返回空结果并在 `reason` 说明。
- 单次推断受全局墙钟时限与 git 调用次数上限约束，并对 rev 快照与 commit message
  做缓存；行级 blame 先校验 rev 快照对应行的文本与 diff 旧行一致，避免错配。

平台侧现状（#52 调研）：研发云没有按 commit 取 diff 的接口，也没有 git blame
接口，因此真实的引入提交只能在本地 git 仓库上做 blame 才能拿到。
"""

from __future__ import annotations

import os
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from loguru import logger

#: 从 commit message 提取任务单号：方括号包裹的数字，如 `[12123326] xxx`
_TASK_NO_RE = re.compile(r"\[(\d{5,12})\]")
#: 裸数字单号：只接受 message 行首独立的 5-12 位数字，避免把正文里的日期、
#: 手机号、版本/编号片段误认成任务单号。
_BARE_TASK_NO_RE = re.compile(r"^\s*(\d{5,12})(?=\s|$)")
#: 8 位日期形态（如 20261231）与 11 位手机号形态不属于单号。
_DATE_LIKE_RE = re.compile(r"(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])")
_MOBILE_LIKE_RE = re.compile(r"1[3-9]\d{9}")
_HUNK_HEADER_RE = re.compile(r"^@@ -(\d+)(?:,\d+)? \+\d+(?:,\d+)? @@")
_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")

_SAFE_REPO_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_WINDOWS_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)

_MIN_TASK_NO_LEN = 5
_MAX_TASK_NO_LEN = 12
_GIT_TIMEOUT_SEC = 10
_BLAME_LINE_LIMIT = 40
_INFERENCE_BUDGET_SEC = 30.0
_MAX_GIT_CALLS = 80
_FILE_HISTORY_LIMIT = 30
_SAFE_GIT_ARGS = (
    "--no-pager",
    "-c",
    "core.fsmonitor=false",
    "-c",
    f"core.hooksPath={os.devnull}",
    "-c",
    "core.pager=cat",
    "-c",
    "core.editor=true",
    "-c",
    "diff.external=",
)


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


class _InferenceSession:
    """单次推断的 git 子进程预算与结果缓存。"""

    def __init__(self, repo: Path) -> None:
        self.repo = repo
        self.deadline = time.monotonic() + _INFERENCE_BUDGET_SEC
        self.calls_left = _MAX_GIT_CALLS
        self.messages: dict[str, str] = {}

    def timeout_for_call(self) -> float:
        """下一次 git 调用的超时：受剩余墙钟与单次上限共同约束；耗尽返回 0。"""
        remaining = self.deadline - time.monotonic()
        if self.calls_left <= 0 or remaining <= 0:
            return 0.0
        return min(_GIT_TIMEOUT_SEC, remaining)


def _is_plausible_bare_task_no(value: str) -> bool:
    """排除日期/手机号等常见非单号形态后，裸数字才可作为任务单号。"""
    return not (_DATE_LIKE_RE.fullmatch(value) or _MOBILE_LIKE_RE.fullmatch(value))


def _leading_bare_task_no(message: str) -> str:
    """取 message 行首的裸数字单号；没有或形态不可信返回空串。"""
    bare = _BARE_TASK_NO_RE.match(message)
    if not bare or not _is_plausible_bare_task_no(bare.group(1)):
        return ""
    return bare.group(1)


def _task_no_from_message(message: str) -> str:
    """从 commit message 提取任务单号（`[单号]` 优先，其次行首裸数字）。"""
    if not message:
        return ""
    found = _TASK_NO_RE.search(message)
    if found:
        return found.group(1)
    return _leading_bare_task_no(message)


def _valid_task_no(value: str) -> bool:
    return value.isdigit() and _MIN_TASK_NO_LEN <= len(value) <= _MAX_TASK_NO_LEN


def _valid_task_no_from_message(message: str) -> str:
    """从 commit message 提取并校验任务单号；提取不到/形态不符返回空串。"""
    task_no = _task_no_from_message(message)
    return task_no if _valid_task_no(task_no) else ""


def _text_field(change: dict[str, Any], key: str) -> str:
    """取变更字典的文本字段；缺省/None 归一为空串。"""
    if not isinstance(change, dict):
        return ""
    value = change.get(key)
    return "" if value is None else str(value)


def _nonempty_stripped_set(text: str) -> set[str]:
    """文本按行 strip 后的非空行集合。"""
    return {line.strip() for line in text.splitlines() if line.strip()}


def _is_minus_content_line(line: str) -> bool:
    """是否删除侧内容行（排除 diff 文件头 `---`）。"""
    return line.startswith("-") and not line.startswith("---")


def _parse_hunk_start(line: str) -> int:
    """解析 unified diff 的 `@@ -old,... @@` 头，返回旧侧起始行号（无则 0）。"""
    match = _HUNK_HEADER_RE.match(line)
    return int(match.group(1)) if match else 0


def _old_line_entry(raw: str, old_line: int) -> tuple[tuple[int, str] | None, int]:
    """解析 hunk 内一行：返回 ((旧行号, 文本) 或 None, 下一旧行号)。"""
    if raw.startswith("\\"):
        return None, old_line
    if raw.startswith("+"):
        return None, old_line
    if raw.startswith("-"):
        text = raw[1:].strip()
        if not text:
            return None, old_line + 1
        return (old_line, text), old_line + 1
    return None, old_line + 1


def _old_lines_from_unified_diff(diff: str) -> list[tuple[int, str]]:
    """从 unified diff 的 hunk 抽取 (旧行号, 旧行文本)，保留行号用于精确 blame。"""
    entries: list[tuple[int, str]] = []
    old_line = 0
    in_hunk = False
    for raw in diff.splitlines():
        start = _parse_hunk_start(raw)
        if start:
            old_line = start
            in_hunk = True
            continue
        if not in_hunk:
            continue
        entry, old_line = _old_line_entry(raw, old_line)
        if entry is not None:
            entries.append(entry)
    return entries[:_BLAME_LINE_LIMIT]


def _minus_lines_from_diff_unhunked(diff: str) -> list[tuple[int, str]]:
    """缺少 `@@` 头时的兼容回退：只抽 `-` 侧文本，行号记 0。"""
    lines: list[tuple[int, str]] = []
    for raw in diff.splitlines():
        if not _is_minus_content_line(raw):
            continue
        text = raw[1:].strip()
        if not text:
            continue
        lines.append((0, text))
        if len(lines) >= _BLAME_LINE_LIMIT:
            break
    return lines


def _minus_lines_from_diff(diff: str) -> list[tuple[int, str]]:
    """从 unified diff 抽 `-` 侧旧行；优先带 hunk 行号，最多 _BLAME_LINE_LIMIT 行。"""
    entries = _old_lines_from_unified_diff(diff)
    if entries:
        return entries
    return _minus_lines_from_diff_unhunked(diff)


def _old_lines_absent_from_new(old: str, new: str) -> list[tuple[int, str]]:
    """old 中剔除在 new 也出现的行，返回 (旧行号, 旧行文本)（保留顺序）。"""
    new_set = _nonempty_stripped_set(new)
    lines: list[tuple[int, str]] = []
    for line_no, line in enumerate(old.splitlines(), start=1):
        text = line.strip()
        if not text:
            continue
        if text in new_set:
            continue
        lines.append((line_no, text))
    return lines


def _diff_minus_lines(change: dict[str, Any]) -> list[tuple[int, str]]:
    """一条变更的「旧行」集合：优先用 diff 的 `-` 侧，缺 diff 用 old/new 内容比对。"""
    diff = _text_field(change, "diff")
    if diff:
        return _minus_lines_from_diff(diff)
    old = _text_field(change, "old_content")
    new = _text_field(change, "new_content")
    if not old:
        return []
    return _old_lines_absent_from_new(old, new)[:_BLAME_LINE_LIMIT]


def _git_env() -> dict[str, str]:
    """隔离 git 环境：去掉继承的 GIT_*，关闭系统/全局配置与非交互能力。"""
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(
        {
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_SYSTEM": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_ATTR_NOSYSTEM": "1",
            "GIT_PAGER": "cat",
            "LC_ALL": "C",
        }
    )
    return env


def _git(session: _InferenceSession, *args: str) -> str | None:
    """在会话仓库下跑 git；预算耗尽/失败/超时返回 None（静默降级）。"""
    timeout = session.timeout_for_call()
    if timeout <= 0:
        return None
    session.calls_left -= 1
    try:
        proc = subprocess.run(
            ["git", *_SAFE_GIT_ARGS, *args],
            cwd=str(session.repo),
            env=_git_env(),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        logger.debug("git {} 失败: {}", " ".join(args[:2]), str(e)[:80])
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout or ""


def _commit_message(session: _InferenceSession, sha: str) -> str:
    """取某 commit 的 message（首行即可），结果在本次推断内缓存。"""
    cached = session.messages.get(sha)
    if cached is not None:
        return cached
    out = _git(session, "log", "-1", "--format=%s", sha)
    message = (out or "").strip()
    session.messages[sha] = message
    return message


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


def _line_matches(lines: list[str], old_line: int, needle: str) -> bool:
    """旧行号在 rev 快照中存在，且该行文本等于 diff 的 `-` 侧内容。"""
    return 0 < old_line <= len(lines) and lines[old_line - 1].strip() == needle


def _verified_line(shown: str, old_line: int, needle: str) -> int:
    """优先用 hunk 旧行号并校验文本；旧行号为 0 时退回按文本查找。"""
    if old_line > 0:
        lines = shown.splitlines()
        return old_line if _line_matches(lines, old_line, needle) else 0
    return _find_line_number(shown, needle)


def _blame_task_for_line(
    session: _InferenceSession, rev: str, path: str, line_no: int
) -> tuple[str, str]:
    """blame 指定行并取任务号；命中返回 (sha, task_no)，否则 ("", "")。"""
    out = _git(
        session,
        "blame",
        "--no-textconv",
        "--line-porcelain",
        "-L",
        f"{line_no},{line_no}",
        rev,
        "--",
        path,
    )
    sha = _first_sha_from_blame(out)
    if not sha:
        return "", ""
    task_no = _valid_task_no_from_message(_commit_message(session, sha))
    return (sha, task_no) if task_no else ("", "")


def _try_line_blame(
    session: _InferenceSession,
    rev: str,
    path: str,
    shown: str,
    old_line: int,
    needle: str,
) -> tuple[str, str]:
    """校验旧行文本后 blame 该行；校验失败返回空。"""
    target = _verified_line(shown, old_line, needle)
    if target <= 0:
        return "", ""
    return _blame_task_for_line(session, rev, path, target)


def _file_commits_before(session: _InferenceSession, path: str, rev: str) -> list[str]:
    """rev 之前该文件的有限历史提交（新→旧）；找不到返回空列表。"""
    out = _git(
        session,
        "log",
        "--follow",
        "--no-ext-diff",
        "--no-textconv",
        "-n",
        str(_FILE_HISTORY_LIMIT),
        "--format=%H",
        rev,
        "--",
        path,
    )
    if not out:
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


def _line_level_hit(
    session: _InferenceSession, rev: str, change: dict[str, Any]
) -> tuple[str, str]:
    """单个变更文件的行级命中：(sha, task_no)；无命中返回 ("", "")。"""
    path = _text_field(change, "file_path")
    if not path:
        return "", ""
    shown = _git(session, "show", "--no-ext-diff", "--no-textconv", f"{rev}:{path}")
    if shown is None:
        return "", ""
    for old_line, needle in _diff_minus_lines(change):
        sha, task_no = _try_line_blame(session, rev, path, shown, old_line, needle)
        if task_no:
            return sha, task_no
    return "", ""


def _infer_line_level(
    session: _InferenceSession,
    scopes: list[tuple[str, list[dict[str, Any]]]],
) -> tuple[str, str, str]:
    """行级优先：每个修复提交用自己的父提交基线，用 `-` 侧旧行找引入 commit。"""
    for rev, changes in scopes:
        for change in changes:
            sha, task_no = _line_level_hit(session, rev, change)
            if task_no:
                return task_no, sha, f"行级命中（blame 最早引入提交 {sha[:8]}）"
    return "", "", "旧行未在 git blame 命中可用提交"


def _file_level_hit(
    session: _InferenceSession, change: dict[str, Any], rev: str
) -> tuple[str, str]:
    """单个文件级兜底命中：(task_no, sha)；无命中返回 ("", "")。

    只取修复提交（rev）之前该文件的最近一次带任务单号的提交，避免把建文件提交
    误当成引入提交；仍属低置信兜底，调用方在 note/source 中标明 `file` 级。
    """
    path = _text_field(change, "file_path")
    if not path:
        return "", ""
    for sha in _file_commits_before(session, path, rev):
        task_no = _valid_task_no_from_message(_commit_message(session, sha))
        if task_no:
            return task_no, sha
    return "", ""


def _infer_file_level(
    session: _InferenceSession,
    scopes: list[tuple[str, list[dict[str, Any]]]],
) -> tuple[str, str, str]:
    """文件级兜底：取每个修改文件在该修复提交前最近一次带任务单号的提交。"""
    for rev, changes in scopes:
        for change in changes:
            task_no, sha = _file_level_hit(session, change, rev)
            if task_no:
                return task_no, sha, f"文件级兜底（修复前最近提交 {sha[:8]}）"
    return "", "", "文件级兜底未找到带任务单号的提交"


def _owned_by_current_user(path: Path) -> bool:
    """仓库路径属于当前用户且非 world-writable（Windows 无 geteuid 时放行）。"""
    geteuid = getattr(os, "geteuid", None)
    if geteuid is None:
        return True
    try:
        stat = path.stat()
    except OSError:
        return False
    return stat.st_uid == geteuid() and not (stat.st_mode & 0o002)


def _trusted_repo(repo: Path) -> bool:
    """拒绝不可信仓库：目录/配置须属于当前用户且不可被 world 写。"""
    if not repo.is_dir() or not _owned_by_current_user(repo):
        return False
    git_entry = repo / ".git"
    if not git_entry.is_dir():
        return False
    return _owned_by_current_user(git_entry) and _owned_by_current_user(git_entry / "config")


def _repo_for_inference(repo_path: Path | str | None) -> tuple[Path | None, str]:
    """校验本地 git 仓库路径与信任边界；不可用时返回 (None, 原因)。"""
    if not repo_path:
        return None, "未提供本地 git 仓库路径，无法做 blame"
    repo = Path(repo_path)
    if not _trusted_repo(repo):
        return None, f"本地 git 仓库不存在或不受信任：{repo}"
    return repo, ""


def _flatten_fix_changes(fix_commits: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """把各修复提交的 code_changes 摊平为一个列表。"""
    return [
        change for commit in _iter_fix_commits(fix_commits) for change in _commit_changes(commit)
    ]


def _parent_rev(session: _InferenceSession, commit_id: str) -> str:
    """修复提交的父提交；仓库不可用或根提交返回空串。"""
    return (_git(session, "rev-parse", f"{commit_id}^") or "").strip()


def _explicit_base_scope(
    fix_commits: list[dict[str, Any]] | None, base_rev: str
) -> tuple[list[tuple[str, list[dict[str, Any]]]], str]:
    """显式 base_rev 时把所有变更共用该基线；无变更返回原因。"""
    changes = _flatten_fix_changes(fix_commits)
    if not changes:
        return [], "故障单没有代码变更，无法推断引入单号"
    return [(base_rev, changes)], ""


def _commit_changes(commit: dict[str, Any]) -> list[dict[str, Any]]:
    """一条修复提交里的代码变更列表。"""
    if not isinstance(commit, dict):
        return []
    changes = commit.get("code_changes")
    if not isinstance(changes, list):
        return []
    return [change for change in changes if isinstance(change, dict)]


def _commit_id_of(commit: dict[str, Any]) -> str:
    """一条修复提交的 commit_id（字符串化）。"""
    if not isinstance(commit, dict):
        return ""
    return str(commit.get("commit_id") or "").strip()


def _iter_fix_commits(
    fix_commits: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """容忍 None/非 dict 的修复提交迭代入口。"""
    if not isinstance(fix_commits, list):
        return []
    return [commit for commit in fix_commits if isinstance(commit, dict)]


def _scope_for_commit(
    session: _InferenceSession, commit: dict[str, Any]
) -> tuple[tuple[str, list[dict[str, Any]]] | None, str]:
    """单个修复提交的 (父提交, 变更)；无变更返回 (None, "")，缺父提交返回原因。"""
    changes = _commit_changes(commit)
    if not changes:
        return None, ""
    commit_id = _commit_id_of(commit)
    if not commit_id or not _SHA_RE.fullmatch(commit_id):
        return None, "修复提交缺少合法的 commit_id，无法确定引入基线"
    parent = _parent_rev(session, commit_id)
    if not parent:
        return None, f"无法确定修复提交 {commit_id[:8]} 的父提交，跳过引入单号推断"
    return (parent, changes), ""


def _scopes_at_each_parent(
    session: _InferenceSession, fix_commits: list[dict[str, Any]] | None
) -> tuple[list[tuple[str, list[dict[str, Any]]]], str]:
    """每个修复提交各自使用父提交作为基线；任一提交缺基线则整体跳过。"""
    scopes: list[tuple[str, list[dict[str, Any]]]] = []
    for commit in _iter_fix_commits(fix_commits):
        scope, error = _scope_for_commit(session, commit)
        if error:
            return [], error
        if scope:
            scopes.append(scope)
    if not scopes:
        return [], "故障单没有代码变更，无法推断引入单号"
    return scopes, ""


def _scopes_from_fix_commits(
    session: _InferenceSession,
    fix_commits: list[dict[str, Any]] | None,
    base_rev: str,
) -> tuple[list[tuple[str, list[dict[str, Any]]]], str]:
    """确定 blame 基线：默认逐个用修复提交父提交，显式 base_rev 则共用该基线。"""
    if base_rev != "HEAD":
        if not _SHA_RE.fullmatch(base_rev):
            return [], "base_rev 必须是十六进制提交 SHA 或 HEAD"
        return _explicit_base_scope(fix_commits, base_rev)
    return _scopes_at_each_parent(session, fix_commits)


def task_commits_for_infer(task_dict: dict[str, Any]) -> list[dict[str, Any]]:
    """取 task_dict.development.commits（缺失/非法返回空列表）。"""
    if not isinstance(task_dict, dict):
        return []
    development = task_dict.get("development")
    if not isinstance(development, dict):
        return []
    commits = development.get("commits")
    return commits if isinstance(commits, list) else []


def has_introduce_task_no(task_dict: dict[str, Any]) -> bool:
    """平台是否已回显引入单号（含 camelCase 变体）。"""
    if not isinstance(task_dict, dict):
        return False
    return bool(task_dict.get("introduce_task_no") or task_dict.get("introduceTaskNo"))


def _unsafe_repo_name_shape(name: str) -> bool:
    """名字是否含路径/Windows 设备名等危险形态（含 `CON.txt` 等带扩展名形态）。"""
    stem = name.split(".", 1)[0].upper()
    return (
        not _SAFE_REPO_NAME_RE.fullmatch(name)
        or name.endswith(".")
        or stem in _WINDOWS_RESERVED_NAMES
    )


def safe_repo_name(name: str) -> str:
    """仓库目录名必须是单个安全路径段（拒绝路径分隔符、冒号/ADS、保留名等）。"""
    return "" if _unsafe_repo_name_shape(name) else name


def _first_commit(commits: Any) -> dict[str, Any] | None:
    """取 commits 列表首条 dict；缺失/非法返回 None。"""
    if not isinstance(commits, list) or not commits:
        return None
    first = commits[0]
    return first if isinstance(first, dict) else None


def repo_name_from_commits(commits: list[dict[str, Any]]) -> str:
    """取首条 commit 的 repo_url 末段并去掉 .git；无/非法则返回空串。"""
    first = _first_commit(commits)
    if first is None:
        return ""
    repo_url = first.get("repo_url")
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


def _infer_introduce_task_no(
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
        base_rev: blame 用的基线 revision（默认 HEAD；也可显式给十六进制提交 SHA）。

    Returns: `IntroduceInference`，推断不出时 task_no 为空。
    """
    repo, reason = _repo_for_inference(repo_path)
    if repo is None:
        return IntroduceInference(reason=reason)

    session = _InferenceSession(repo)
    scopes, reason = _scopes_from_fix_commits(session, fix_commits, base_rev)
    if not scopes:
        return IntroduceInference(reason=reason)

    task_no, sha, reason = _infer_line_level(session, scopes)
    if task_no:
        return IntroduceInference(task_no=task_no, source="line", reason=reason, commit_id=sha)

    task_no, sha, file_reason = _infer_file_level(session, scopes)
    if task_no:
        return IntroduceInference(task_no=task_no, source="file", reason=file_reason, commit_id=sha)

    return IntroduceInference(reason=f"{reason}；{file_reason}")


def infer_introduce_task_no(
    *,
    repo_path: Path | str | None,
    fix_commits: list[dict[str, Any]],
    base_rev: str = "HEAD",
) -> IntroduceInference:
    """由本地 git 仓库推断引入单号（不抛异常；失败返回空结果与原因）。"""
    try:
        return _infer_introduce_task_no(
            repo_path=repo_path, fix_commits=fix_commits, base_rev=base_rev
        )
    except Exception as exc:  # noqa: BLE001 推断是可选降级能力，不能中断分析
        logger.debug("引入单号推断异常，已降级: {}", str(exc)[:80])
        return IntroduceInference(reason="引入单号推断异常（已降级）")


def apply_inference(task_data: dict[str, Any], inference: IntroduceInference) -> bool:
    """把推断结果回填进 task_data（只填空缺值，带「AI辅助查找」备注）。

    Returns: 是否发生了回填（True 表示 task_data 被写入）。
    """
    if not isinstance(task_data, dict) or not inference.task_no:
        return False
    if task_data.get("introduce_task_no") or task_data.get("introduceTaskNo"):
        # 平台已回显，不覆盖
        return False
    task_data["introduce_task_no"] = inference.task_no
    task_data["introduce_task_no_source"] = "ai_inferred"
    task_data["introduce_task_no_commit_id"] = inference.commit_id
    task_data["introduce_task_no_note"] = (
        f"AI辅助查找（{inference.source}级，来源提交 {inference.commit_id[:8]}）"
    )
    return True
