"""#57：核对 Phase 4 的对齐证据是否**属于当前这份规范与这条提交**。

病灶（issue #57，实测三连）：`xp-gate check-alignment` 在**没能产出报告时仍 `exit 0`**
——`bin/xp-gate.js` 把 `runFullAlignment` 包在 `execSync` 里并吞掉异常，于是
"给了 `--output` 却没写出文件""`tsx` 起不来""specPath 解析失败"三种失败都与成功同外观。
而 `test-alignment-report.json` 是 Phase 4 (VERIFY) 转 completed 的**必需证据**，
工具静默失败时门禁读到的还是**上一轮的旧报告** ⇒ 要么报 `head_commit mismatch` 阻断，
要么（旧报告恰好对上时）**用陈旧证据放行**。

本仓库自己就留着一条活证据：`.sprint-state/sprint-state.json` 记 sprint-20261003-43 的
Phase 4 = completed，而磁盘上的报告 `timestamp` 是 2026-09-04、`head_commit` 是
`145fbf0…`（该 sprint 之前的提交）。即"陈旧证据被当成 Phase 4 的证据"确实发生过。

npm 侧的根因（AC1-3）只能在上游修；本脚本提供**仓库侧可判假**的那一半：
未知状态一律当红（与 #45 AC2 同口径），每条红都给出可执行的下一步。

用法：`python scripts/check_alignment_evidence.py`（exit 0 = 证据新鲜且对齐通过）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
try:
    from scripts import _bootstrap  # noqa: E402, F401
except ImportError:  # 临时仓库只拷脚本本体时退化为内联配置
    for _stream in (sys.stdout, sys.stderr):
        _reconfigure = getattr(_stream, "reconfigure", None)
        if _reconfigure is not None:
            _reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REPORT = ROOT / ".sprint-state" / "phase-outputs" / "test-alignment-report.json"
DEFAULT_SPEC = ROOT / ".sprint-state" / "specification.yaml"

REGENERATE_HINT = "python scripts/generate_alignment_report.py"


#: git 对 hook 及其子进程导出的仓库上下文变量（xp-gate pre-commit 的
#: run_without_git_context 名单同源）。证据核对必须锚定传入的 root（cwd），
#: 绝不能被环境里的 GIT_DIR 劫持到另一个仓库——那会把"核对不了"谎报成"核对通过"。
_HOOK_LEAK_VARS = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
    "GIT_GRAFT_FILE",
    "GIT_IMPLICIT_WORK_TREE",
    "GIT_PREFIX",
    "GIT_CONFIG",
    "GIT_CONFIG_PARAMETERS",
    "GIT_CONFIG_COUNT",
    "GIT_NO_REPLACE_OBJECTS",
    "GIT_REPLACE_REF_BASE",
    "GIT_SHALLOW_FILE",
)


def _clean_git_env() -> dict[str, str]:
    """剥离 hook 链泄漏的 GIT_* 仓库上下文，git 调用只看 cwd 的仓库发现。

    实测背景（2026-10-09）：sprint worktree 里跑门禁时 git 向 pre-commit 导出
    GIT_DIR，pytest 全体子进程继承之 ⇒ check_evidence 在非仓库目录里也能
    "成功"取到真实仓库的 HEAD，红判据整体失灵。
    """
    env = dict(os.environ)
    for var in _HOOK_LEAK_VARS:
        env.pop(var, None)
    return env


def _git(*args: str, root: Path = ROOT) -> str:
    """跑一条 git 命令，失败返回空串（调用方把空串当未知 ⇒ 红）。"""
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(root),
            capture_output=True,
            text=True,
            check=True,
            env=_clean_git_env(),
        )
    except (OSError, subprocess.CalledProcessError):
        return ""
    return proc.stdout.strip()


#: `git merge-base --is-ancestor` 的三态退出码语义。
_ANCESTRY_CODES: dict[int, bool | None] = {0: True, 1: False}


def _run_merge_base(commit: str, ref: str, root: Path) -> int | None:
    """跑 `git merge-base --is-ancestor`，返回退出码；git 本身跑不起来返回 None。"""
    try:
        proc = subprocess.run(
            ["git", "merge-base", "--is-ancestor", commit, ref],
            cwd=str(root),
            capture_output=True,
            check=False,
            env=_clean_git_env(),
        )
    except OSError:
        return None
    return proc.returncode


def _is_ancestor(commit: str, ref: str, root: Path = ROOT) -> bool | None:
    """`commit` 是否是 `ref` 的祖先（含相等）。

    为什么不是 `head_commit == HEAD`：Phase 4 之后正常还会继续提交（改文档、补测试），
    严格相等会让门禁**恒红**——那是另一种假门禁。证据与 HEAD 的关系该是"证据在先、
    HEAD 在后"，而"证据属于哪一轮"由 `spec_hash` 判（换一轮 sprint 就换一份规范）。

    三态：True=是祖先；False=merge-base 以 exit 1 判定"不是"；None=git 本身出错
    （OSError 或 exit 1 以外的码，如引用了仓库里不存在的提交）。None 由调用方按
    "未知状态当红"处置——把 git 故障混进 False 会把"核对不了"谎报成"不属于这条线"。
    """
    if not commit or not ref:
        return None
    code = _run_merge_base(commit, ref, root)
    if code is None:
        return None
    return _ANCESTRY_CODES.get(code)


def _load_report(report_path: Path) -> tuple[dict | None, list[str]]:
    """读证据文件；失败返回 (None, 问题清单)。"""
    try:
        if not report_path.exists():
            return None, [
                f"对齐证据不存在：{report_path}（工具静默失败——给了 --output 却没产出文件）。"
                f"重跑：{REGENERATE_HINT}"
            ]
        raw: Any = json.loads(report_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        return None, [f"对齐证据不是合法 JSON：{report_path}（{type(e).__name__}）"]
    except OSError as e:
        return None, [f"对齐证据无法读取：{report_path}（{type(e).__name__}）"]
    if not isinstance(raw, dict):
        return None, [f"对齐证据顶层不是对象：{report_path}"]
    return raw, []


def _head_problem(recorded_head: str, head_commit_ref: str | None, root: Path) -> str | None:
    """核对 head_commit 与当前 HEAD 的关系；无问题返回 None。"""
    if recorded_head in ("", "unknown"):
        return (
            f"证据里的 head_commit 是 {recorded_head or '(空)'!r}——生成时没取到提交，"
            "无法判断它属于哪条提交（未知状态按红，#45 AC2 同口径）"
        )
    if not head_commit_ref:
        return (
            "无法确定当前 HEAD（git rev-parse 失败）——核对不了证据归属，"
            "不是证据的错（未知状态按红，#45 AC2 同口径）"
        )
    return _relation_problem(recorded_head, head_commit_ref, root)


def _relation_problem(recorded_head: str, head_commit_ref: str, root: Path) -> str | None:
    """`recorded_head` 与 HEAD 的祖先关系判定（无法判定也算问题）。"""
    related = _is_ancestor(recorded_head, head_commit_ref, root=root)
    if related is None:
        return (
            f"无法核对证据归属：git merge-base 判定不了 {recorded_head[:12]} 与"
            f" HEAD（{head_commit_ref[:12]}）的祖先关系——常为该提交不在本仓库历史，"
            "git 本身出错也会落在这里（未知状态按红，#45 AC2 同口径）"
        )
    if not related:
        return (
            f"证据已过时：head_commit={recorded_head[:12]} 不是 HEAD"
            f"（{head_commit_ref[:12]}）的祖先——它不属于当前这条线"
        )
    return None


def _spec_problem(raw: dict, spec_path: Path) -> str | None:
    """核对 spec_hash 是否描述当前这份规范；无问题返回 None。"""
    try:
        if not spec_path.exists():
            return f"规范文件不存在，无法核对证据归属：{spec_path}（Phase 4 的证据必须有 specification.yaml）"
        current_hash = hashlib.sha256(spec_path.read_bytes()).hexdigest()
    except OSError as e:
        return f"规范文件无法读取：{spec_path}（{type(e).__name__}）"
    recorded_hash = str(raw.get("spec_hash") or "")
    if recorded_hash == current_hash:
        return None
    return (
        "证据描述的不是当前这份规范："
        f"spec_hash={recorded_hash[:12] or '(空)'} ≠ 现算={current_hash[:12]}"
        f"——这是上一轮 sprint 的报告被当成本轮用（重跑：{REGENERATE_HINT}）"
    )


def _status_problem(raw: dict) -> str | None:
    """alignment_status 必须为 PASS；无问题返回 None。"""
    status = str(raw.get("alignment_status") or "")
    if status == "PASS":
        return None
    misaligned = raw.get("misaligned_tests")
    count = len(misaligned) if isinstance(misaligned, list) else 0
    return (
        f"对齐未通过：alignment_status={status or '(空)'}"
        f"（score={raw.get('score')!r}，misaligned={count} 项）"
    )


def _collect(*problems: str | None) -> list[str]:
    return [p for p in problems if p is not None]


def check_evidence(
    report_path: Path = DEFAULT_REPORT,
    spec_path: Path = DEFAULT_SPEC,
    root: Path = ROOT,
    head: str | None = None,
) -> list[str]:
    """返回问题清单；**空清单 = 证据可信**。任何读不到的状态都进清单。"""
    head_commit_ref = head if head is not None else _git("rev-parse", "HEAD", root=root)
    raw, load_problems = _load_report(report_path)
    if raw is None:
        return load_problems
    recorded_head = str(raw.get("head_commit") or "")
    return _collect(
        _head_problem(recorded_head, head_commit_ref, root),
        _spec_problem(raw, spec_path),
        _status_problem(raw),
    )


def _resolve_under_root(path: Path | None, default: Path, root: Path) -> Path:
    if path is None:
        return default
    return path if path.is_absolute() else root / path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="核对 Phase 4 对齐证据的新鲜度与结论")
    parser.add_argument("--report", type=Path, default=None)
    parser.add_argument("--spec", type=Path, default=None)
    # 证据"新不新"是相对**哪个仓库**说的。默认本仓库根；显式可指到别处，
    # 否则这条 CLI 只能在真实工作树上验（夹具造不出第二条 HEAD 线）。
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)

    report = _resolve_under_root(
        args.report,
        args.root / ".sprint-state" / "phase-outputs" / "test-alignment-report.json",
        args.root,
    )
    spec = _resolve_under_root(
        args.spec,
        args.root / ".sprint-state" / "specification.yaml",
        args.root,
    )
    problems = check_evidence(report, spec, root=args.root)
    for problem in problems:
        print(f"❌ {problem}")
    if problems:
        print(f"   共 {len(problems)} 条。Phase 4 的证据必须当场可复核，不接受历史文件。")
        return 1
    print("✅ 对齐证据新鲜且 alignment_status=PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
