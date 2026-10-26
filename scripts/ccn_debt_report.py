"""圈复杂度债务看板：列出 CCN > 5 的函数，按"可清理风险"排序。

## 为什么需要这个工具

Gate 3 用 lizard 按**整文件**判 CCN ≤ 5，所以任何被改动触碰的文件都会被全量扫描。
存量债务很大（实测 342 个超标函数 / 115 个文件），逐个人肉挑目标不现实，
需要一个稳定口径来：
  1. 量出当前债务（数字要能进汇报，不能靠记忆）；
  2. 按风险排序（有测试保护、函数小、职责清晰的先做）；
  3. 逐文件看细节，规划拆分方案。

用法::

    python scripts/ccn_debt_report.py              # 总览 + 按风险排序的清理队列
    python scripts/ccn_debt_report.py --target scripts   # 只看某个目录
    python scripts/ccn_debt_report.py --file scripts/build_delivery_tree.py
    python scripts/ccn_debt_report.py --json       # 机器可读（给后续自动化用）

## 口径

- 只统计 lizard `-C 5` 的 **Warnings** 区块（各文件明细里也有同形行，直接正则匹配会把
  全部函数都算成超标 —— 这个坑踩过，所以严格按区块解析）。
- "有测试保护"用启发式：`tests/` 下是否有文件按模块名引用它。误判方向是**保守**的
  （漏认测试 ⇒ 该文件被排到后面，不会让人误以为安全）。
"""

from __future__ import annotations

import argparse
import ast
import collections
import json
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LIZARD_CANDIDATES = (
    Path.home() / ".local" / "bin" / "lizard.exe",
    Path.home() / ".local" / "bin" / "lizard",
)
ROW_RE = re.compile(r"^\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(.+?)@(\d+)-(\d+)@(.+)$")
#: CCN ≤ 5 是 Gate 3 的判据本身，不可调。
THRESHOLD = 5


class Entry:
    """一个超标函数。"""

    __slots__ = ("path", "name", "ccn", "nloc", "start")

    def __init__(self, path: str, name: str, ccn: int, nloc: int, start: int) -> None:
        self.path = path
        self.name = name
        self.ccn = ccn
        self.nloc = nloc
        self.start = start

    @property
    def over_by(self) -> int:
        """超出阈值的量；越小越好修。"""
        return self.ccn - THRESHOLD


def find_lizard() -> str:
    for cand in LIZARD_CANDIDATES:
        if cand.is_file():
            return str(cand)
    return "lizard"


_WARN_OPEN = "Warnings (cyclomatic_complexity"
_WARN_CLOSE = "Total nloc"


def _is_body_line(line: str, in_warn: bool) -> bool:
    """该行是否属于 Warnings 区块的正文（开/闭标记行本身不算）。"""
    return in_warn and _WARN_OPEN not in line and not line.startswith(_WARN_CLOSE)


def _advance(line: str, in_warn: bool) -> bool:
    """状态机：开标记进入、闭标记退出，其余保持不变。"""
    if _WARN_OPEN in line:
        return True
    if in_warn and line.startswith(_WARN_CLOSE):
        return False
    return in_warn


def _iter_warning_rows(stdout: str) -> list[str]:
    """只取 lizard 输出里 Warnings 区块的行（明细区的同形行必须排除）。"""
    rows: list[str] = []
    in_warn = False
    for line in stdout.splitlines():
        if _is_body_line(line, in_warn):
            rows.append(line)
        in_warn = _advance(line, in_warn)
    return rows


def parse_warnings(stdout: str) -> list[Entry]:
    """把 lizard 的 Warnings 区块解析成 Entry 列表。"""
    entries: list[Entry] = []
    for line in _iter_warning_rows(stdout):
        m = ROW_RE.match(line)
        if m:
            nloc, ccn, _t, _p, _l, name, start, _e, path = m.groups()
            entries.append(Entry(path, name, int(ccn), int(nloc), int(start)))
    return entries


def _git_ls_files(targets: list[str]) -> list[str] | None:
    """`git ls-files -z` 的跟踪文件清单；不是 git 仓库时返回 None。"""
    proc = subprocess.run(
        ["git", "ls-files", "-z", "--", *targets],
        capture_output=True,
        cwd=REPO_ROOT,
        timeout=300,
        check=False,
    )
    if proc.returncode != 0:
        return None
    return [p.decode("utf-8", errors="replace") for p in proc.stdout.split(b"\0") if p]


def _tracked_py(targets: list[str]) -> list[str]:
    """把目录展开成 **git 跟踪的** .py 文件清单。

    ## 为什么必须按 git 索引取文件，而不是让 lizard 自己走目录

    `scripts/temp/` 是 gitignored 草稿区（`.gitignore:107`，实测 34 个文件、0 个被跟踪）。
    lizard 走目录会把它算进债务，于是"技术债总量"里混进了根本没有提交、也不会进 CI、
    更不会被 Gate 3 拦下的文件——数字虚高，优先级也跟着错。Gate 3 只看改动文件，
    改动文件必然是跟踪文件，所以**债务的正确全集 = 跟踪文件**。
    """
    listed = _git_ls_files(targets)
    if listed is None:
        return list(targets)  # 不是 git 仓库时退回原行为，不静默返回空
    return [f for f in listed if f.endswith(".py")]


def scan(targets: list[str]) -> list[Entry]:
    """跑 lizard，只取 Warnings 区块内的行。"""
    files = _tracked_py(targets)
    if not files:
        return []
    proc = subprocess.run(
        [find_lizard(), "-C", str(THRESHOLD), *files],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        timeout=900,
        check=False,
    )
    return parse_warnings(proc.stdout)


IMPORT_RE = re.compile(r"from\s+([\w.]+)\s+import|import\s+([\w.]+)")
#: 测试不 import 模块、而是以 `scripts/foo.py` 路径跑 subprocess 的引用形态。
PATH_REF_RE = re.compile(r"scripts[/\\]([\w./\\-]+?)\.py")


def _is_string_constant(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def _node_span(node: ast.AST) -> tuple[int, int] | None:
    """节点的行区间；AST 没给出行号信息时返回 None。"""
    start_line = getattr(node, "lineno", None)
    end_line = getattr(node, "end_lineno", None)
    if start_line is None or end_line is None or getattr(node, "end_col_offset", None) is None:
        return None
    return start_line, end_line


def _string_spans(tree: ast.AST) -> list[tuple[int, int]]:
    """AST 里所有字符串常量占据的行区间（1-based，闭区间）。"""
    spans: list[tuple[int, int]] = []
    for node in ast.walk(tree):
        if not _is_string_constant(node):
            continue
        span = _node_span(node)
        if span is not None:
            spans.append(span)
    return spans


def _blank_spans(body: str, spans: list[tuple[int, int]]) -> str:
    """把给定行区间整行清空，其余行去掉 `#` 之后的注释。"""
    lines = body.splitlines()
    for start, end in spans:
        for i in range(start - 1, min(end, len(lines))):
            lines[i] = ""
    return "\n".join(line.split("#", 1)[0] for line in lines)


def _strip_docstrings_and_comments(body: str) -> str:
    """只留**代码**：去掉注释与模块/函数 docstring。

    ## 为什么必须去掉

    `tests/test_scripts_type_scope.py` 的模块 docstring 里写着
    "`scripts/analyze_faults.py` / `analyze_faults_v2.py`：早期一次性调研脚本"——
    这是在**解释为什么把它排除**，不是在测它。不剥离的话，看板会把
    `analyze_faults.py` 标成"有测试保护"，"先补测试再重构"的优先级判断就失效。

    只剥 `#` 注释不够（那行在三引号里），所以走 AST 取所有 string 常量：
    引号内的文字不是代码，对"是否 import / 是否跑该脚本"没有证明力。
    """
    try:
        tree = ast.parse(body)
    except SyntaxError:
        return body  # 解析不了就退回原文，方向保守（宁可漏判无测试）
    return _blank_spans(body, _string_spans(tree))


def _module_names(body: str) -> set[str]:
    """从源码里抽出被 import 的末段模块名。"""
    names = {(a or b).split(".")[-1] for a, b in IMPORT_RE.findall(body)}
    return {n for n in names if n}


def _path_names(body: str) -> set[str]:
    """从源码里抽出 `scripts/xxx.py` 形态引用的模块名。

    ## 为什么必须单独认这一种

    本仓有相当一批测试是**跑脚本 subprocess**、断言它的输出/退出码，而不是 import 它
    （`tests/knowledge/test_standards_provenance.py` 直接 `python scripts/… --check`）。
    只认 import 会把这类文件误判成"无测试保护"，从而把本该优先清理的文件排到最后
    —— 优先级判据就失效了。实测漏认了 `parse_standards`、`gen_standards_provenance`
    等 4 个文件。
    """
    return {m.split("/")[-1].split("\\")[-1] for m in PATH_REF_RE.findall(body)}


def _referenced_names(body: str) -> set[str]:
    """测试文件对被测模块的全部引用形态（import + 脚本路径）。"""
    return _module_names(body) | _path_names(body)


def _test_face() -> dict[str, list[str]]:
    """`tests/` 下的 import 面：模块名 -> 引用它的测试文件。

    ⚠️ 只看**代码**（`_strip_docstrings_and_comments`）：docstring 里提到文件名
    是"解释为何排除"，不是"在测它"。
    """
    face: dict[str, list[str]] = collections.defaultdict(list)
    for test_file in (REPO_ROOT / "tests").rglob("*.py"):
        try:
            body = test_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        rel = test_file.relative_to(REPO_ROOT).as_posix()
        for name in _referenced_names(_strip_docstrings_and_comments(body)):
            if rel not in face[name]:
                face[name].append(rel)
    return face


def has_tests(path: str, face: dict[str, list[str]]) -> bool:
    """该文件是否被 tests/ 直接引用（启发式，方向保守）。"""
    module = Path(path).stem
    return bool(face.get(module))


def by_file(entries: list[Entry]) -> dict[str, list[Entry]]:
    grouped: dict[str, list[Entry]] = collections.defaultdict(list)
    for entry in entries:
        grouped[entry.path].append(entry)
    return grouped


def risk_score(items: list[Entry], protected: bool) -> tuple[int, int, int]:
    """越小越该先做：有测试保护的优先，其次函数超标幅度小、数量少。"""
    return (
        0 if protected else 1,
        max(e.over_by for e in items),
        len(items),
    )


def _top_dir(path: str) -> str:
    return path.replace("\\", "/").split("/")[0]


def _count_by_dir(grouped: dict[str, list[Entry]]) -> dict[str, int]:
    counts: dict[str, int] = collections.Counter()
    for path, items in grouped.items():
        counts[_top_dir(path)] += len(items)
    return counts


def _overview_header(
    entries: list[Entry], protected: list[str], grouped: dict[str, list[Entry]]
) -> None:
    """总量与「有无测试保护」的统计口径（三行输出）。"""
    print(f"超标函数总数：{len(entries)}    涉及文件：{len(grouped)}")
    print(
        f"其中有测试保护的：{len(protected)} 个文件    无测试：{len(grouped) - len(protected)} 个文件"
    )
    total_over = sum(e.over_by for e in entries)
    budget = THRESHOLD * len(entries)
    print(f"累计超标量：{total_over}（CCN 总和 {_ccn_sum(entries)}，阈值总和 {budget}）")


def _ccn_sum(entries: list[Entry]) -> int:
    return sum(e.ccn for e in entries)


def _print_overview(
    entries: list[Entry], grouped: dict[str, list[Entry]], face: dict[str, list[str]]
) -> None:
    """概览（拆出 `_overview_header` / `_count_by_dir` 后本函数 CCN 降到阈值内）。

    原实现把"列表推导式 + 条件去重 + 两处 sum 推导"都写在一个函数体里，
    实测 CCN 6（阈值 5）—— 本脚本自身也被自己的债务门禁扫描，所以这类
    纯展示函数的复杂度同样要压到阈值以下。
    """
    protected = [p for p in grouped if has_tests(p, face)]
    _overview_header(entries, protected, grouped)
    print()
    print("按顶层目录：")
    for name, count in sorted(_count_by_dir(grouped).items(), key=lambda kv: -kv[1]):
        print(f"  {name:<12} {count:>4} 个函数")


def _print_queue(grouped: dict[str, list[Entry]], face: dict[str, list[str]], limit: int) -> None:
    print()
    print(f"{'=' * 78}")
    print("清理队列（有测试保护的在前，同组内按超标幅度排序）")
    print(f"{'=' * 78}")
    ranked = sorted(
        grouped.items(),
        key=lambda kv: risk_score(kv[1], has_tests(kv[0], face)),
    )
    for path, items in ranked[:limit]:
        mark = "✅" if has_tests(path, face) else "⚠️ "
        top = max(items, key=lambda e: e.ccn)
        print(f"{mark} {path}  ({len(items)} 个, 最高 CCN {top.ccn})")
    remaining = len(ranked) - limit
    if remaining > 0:
        print(f"... 另有 {remaining} 个文件未列出（用 --limit 调整）")


def _print_file_detail(path: str, items: list[Entry], face: dict[str, list[str]]) -> None:
    print(f"{path}  ({len(items)} 个超标函数, {'有' if has_tests(path, face) else '无'}测试保护)")
    print("-" * 78)
    for entry in sorted(items, key=lambda e: -e.ccn):
        print(
            f"  CCN {entry.ccn:>2} (+{entry.over_by:<2})  NLOC {entry.nloc:>3}  L{entry.start:<5} {entry.name}"
        )


def _dump_json(entries: list[Entry], face: dict[str, list[str]]) -> int:
    payload = {
        "threshold": THRESHOLD,
        "total_functions": len(entries),
        "files": {
            path: {
                "has_tests": has_tests(path, face),
                "count": len(items),
                "max_ccn": max(e.ccn for e in items),
                "functions": [
                    {"name": e.name, "ccn": e.ccn, "nloc": e.nloc, "line": e.start}
                    for e in sorted(items, key=lambda e: -e.ccn)
                ],
            }
            for path, items in sorted(by_file(entries).items())
        },
    }
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0


def _show_file(arg_file: str, grouped: dict[str, list[Entry]], face: dict[str, list[str]]) -> int:
    key = next((p for p in grouped if p.replace("\\", "/").endswith(arg_file)), None)
    if key is None:
        print(f"{arg_file} 无超标函数（或路径不匹配）")
        return 0
    _print_file_detail(key, grouped[key], face)
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="圈复杂度债务看板")
    parser.add_argument("--target", nargs="+", default=["scripts", "src"], help="要扫描的目录")
    parser.add_argument("--file", help="只看某个文件的明细")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    parser.add_argument("--limit", type=int, default=25, help="队列显示多少个文件")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)

    entries = scan(args.target)
    face = _test_face()
    grouped = by_file(entries)

    if args.file:
        return _show_file(args.file, grouped, face)
    if args.json:
        return _dump_json(entries, face)

    _print_overview(entries, grouped, face)
    _print_queue(grouped, face, args.limit)
    return 0


if __name__ == "__main__":
    sys.exit(main())
