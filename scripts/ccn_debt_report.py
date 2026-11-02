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

- 解析 lizard 输出里的**函数明细表**，再按 `CCN > 5` 自行筛选。

  ⚠️ **2026-10-27 重大修正** —— 此前本看板只解析 lizard 的 `Warnings` 区块，而
  **`-C 5` 恰恰不产生该区块**，于是它长期恒报"超标函数总数：0"：

      $ lizard -C 5 src/api/job_notifier.py    # 该文件有 CCN=6 的函数
      → 输出里根本没有 "Warnings (cyclomatic_complexity > 5" 这一节

      $ lizard -C 4 src/api/job_notifier.py    # 改成 4 才有
      → !!!! Warnings (cyclomatic_complexity > 4 ...) !!!!

  lizard 1.21.3 实测：`-C 1/2/3/4` 有 Warnings 区块，`-C 5/6` 没有。这个取值恰好落在
  "不产生 Warnings 区块"的区间里，`_iter_table_rows()` 于是永远返回空。

  旧注释还给过一条**错误的**理由（"明细区的同形行必须排除，否则会把全部函数算成超标"）
  —— 那是把"不筛选"当成了"不解析"。正确做法是照常解析明细表、再按 CCN 自己筛：
  既不依赖 lizard 的 Warnings 阈值语义，也不会把所有函数都算成超标。

- 同一函数可能同时出现在明细表与 Warnings 区块里，必须按 `(path, name, 起始行)` 去重，
  否则债务数字虚高（实测过：1 个函数被算成 2 个）。
- lizard **缺失/崩溃/无输出**时直接报错退出（rc=2），不返回空列表。
  注意 lizard 的 **rc=1 表示"扫出了警告"**，是正常结果，不是失败。
- "有测试保护"用启发式：`tests/` 下是否有文件按模块名引用它。误判方向是**保守**的
  （漏认测试 ⇒ 该文件被排到后面，不会让人误以为安全）。
- 默认扫描面是 `scripts` + `src`（产线代码 + 构建工具），**不含 `tests/`** —— 见下条。
  `tests/` 的复杂度债单独看：`--target tests`。
- **不计入** xp-gate 的 sprint 归档目录（`.sprint-state/`、`.sprint-history/`）：
  那里的 `.py` 是某一次 sprint 的一次性验证脚本，被 `phase-outputs/*.md` 逐条引用作为
  验收取证，删不得、改不得（改了溯源就断了）。它们是**历史材料**而不是活的代码，
  按产线标准要求它们不如把它们排除在口径外并写明。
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

# Windows 中文环境的默认 stdio 编码是 cp936；本脚本会打印 ✅/❌/emoji，
# 不切 UTF-8 会在打印处 UnicodeEncodeError（与用哪个 shell 无关）。
for _std_stream in (sys.stdout, sys.stderr):
    _reconfigure = getattr(_std_stream, "reconfigure", None)
    if _reconfigure is not None:
        _reconfigure(encoding="utf-8", errors="replace")

REPO_ROOT = Path(__file__).resolve().parent.parent
LIZARD_CANDIDATES = (
    Path.home() / ".local" / "bin" / "lizard.exe",
    Path.home() / ".local" / "bin" / "lizard",
)
ROW_RE = re.compile(r"^\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(.+?)@(\d+)-(\d+)@(.+)$")
#: CCN ≤ 5 是 Gate 3 的判据本身，不可调。
THRESHOLD = 5


class LizardUnavailable(RuntimeError):
    """lizard 缺失/崩溃/无输出 —— 此时"CCN 债务"这个数字**不存在**，不能报 0。"""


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
#: 明细表头的列名行；用它判定"明细区从这里开始"，比正则硬猜更稳。
_TABLE_HEADER_RE = re.compile(r"^\s*NLOC\s+CCN\s+token\s+PARAM\s+length\s+location\s*$")


def _iter_table_rows(stdout: str) -> list[str]:
    """取 lizard 输出里**函数明细表**的行（每个 `NLOC CCN token ...` 区块）。

    为什么不再解析 `Warnings` 区块、以及 `-C 5` 恰好不产生该区块的实测证据，
    见模块文档「口径」一节与 `_is_table_filler()`。本函数只负责状态机，
    保持 CCN ≤ 5（本仓有"看板脚本不得自己超标"的锁）。
    """
    rows: list[str] = []
    in_table = False
    for line in stdout.splitlines():
        in_table, kind = _classify_row(line, in_table)
        if kind == _ROW:
            rows.append(line)
    return rows


#: `_classify_row` 的三态：表格数据行 / 表格结构行（表头、分隔线、空行）/ 表格结束。
_ROW, _FILLER, _END = "row", "filler", "end"


def _classify_row(line: str, in_table: bool) -> tuple[bool, str]:
    """判定一行属于表格的哪一类，并返回**下一行**是否仍处于表格中。

    把"分类"与"累积"分开，是为了让两个函数各自都留在 CCN ≤ 5：
    合在一个函数里就是 6（表头 / 未入表 / 填充行 / 数据行 / 结束 五处分支）。
    """
    if _TABLE_HEADER_RE.match(line):
        return True, _FILLER
    if not in_table:
        return False, _END
    if _is_table_filler(line):
        return True, _FILLER
    if not ROW_RE.match(line):
        return False, _END
    return True, _ROW


def _is_table_filler(line: str) -> bool:
    """表头下的 `-----` 分隔线与空行属于表格本身，不算"表结束"。

    ⚠️ 第一版把这两类行当成表结束，于是表头之后立刻退出、明细行一条也读不到
    （实测 `row` 数 0，看板仍旧恒报 0 —— 修了一半等于没修）。
    """
    stripped = line.strip()
    return not stripped or set(stripped) <= {"-", "="}


def parse_warnings(stdout: str) -> list[Entry]:
    """把 lizard 的函数明细解析成 Entry 列表，**只保留 CCN 超阈值的**。

    函数名保留 `parse_warnings` 是为了不改调用方与既有测试的接口，
    但它的实现已从"读 Warnings 区块"改为"读明细表 + 自行筛选"（见上一函数）。

    ⚠️ 必须去重：同一份输出里，明细表**和** Warnings 区块可能都列出同一个函数
    （实测 `scripts/ccn_debt_report.py`：`-C 5` 下它既出现在明细表里，也出现在
    "Warnings (cyclomatic_complexity > 5 ...)" 区块里），于是同一个函数被算两次、
    债务数字虚高。按 `(path, name, 起始行)` 去重 —— 这三样构成一个函数在文件里的唯一身份。
    """
    seen: set[tuple[str, str, int]] = set()
    entries: list[Entry] = []
    for line in _iter_table_rows(stdout):
        if m := ROW_RE.match(line):
            nloc, ccn, _t, _p, _l, name, start, _e, path = m.groups()
            if int(ccn) <= THRESHOLD:
                continue
            key = (path, name, int(start))
            if key in seen:
                continue
            seen.add(key)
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
    """跑 lizard，解析函数明细并筛出 CCN 超阈值的函数。

    ⚠️ 2026-10-27 修正 fail-open：旧实现不看 `proc.returncode`、丢掉 stderr，
    lizard **根本没装**或**崩了**时 stdout 为空 ⇒ 返回 `[]` ⇒ 看板报"超标 0"。
    "工具缺失"被显示成"债务清零"，是同一种 fail-open 里最坏的一种：
    它让"技术债清光了"这个结论看起来有数据支撑，而实际上根本没测。
    现在：非零退出或无输出 ⇒ 抛错（由调用方转成可见的失败），绝不静默返回空。
    """
    files = _tracked_py(targets)
    if not files:
        return []
    exe = find_lizard()
    try:
        proc = subprocess.run(
            [exe, "-C", str(THRESHOLD), *files],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
            timeout=900,
            check=False,
        )
    except FileNotFoundError as exc:
        raise LizardUnavailable(
            f"找不到 lizard（尝试了 {exe}）。CCN 债务无法计量 —— "
            f'请先安装：pip install lizard（或 pip install -e ".[dev]"）'
        ) from exc
    # ⚠️ lizard 的退出码语义（1.21.3 实测，别想当然）：
    #   rc=0 → 没扫出任何超默认阈值的函数（正常）
    #   rc=1 → **扫出了警告**（正常！这是我们想知道的那种结果）
    #   rc=2+ / stderr 有内容 / stdout 为空 → 才是真失败
    # 第一版修复把 `rc != 0` 一律当失败，结果每次有债务就报"结果不可信"——
    # 一个方向是"永远 0"，另一个方向是"永远失败"，两个都不对。
    if proc.returncode not in (0, 1):
        raise LizardUnavailable(
            f"lizard 退出码 {proc.returncode}（0/1 之外），本次扫描结果不可信：\n{proc.stderr[:800]}"
        )
    if not proc.stdout.strip():
        raise LizardUnavailable(
            "lizard 没有任何输出。这既可能是扫描面为空，也可能是调用方式错了 —— "
            "无论哪种都不该当成'零债务'，请人工确认。"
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

    try:
        entries = scan(args.target)
    except LizardUnavailable as exc:
        # fail-closed：测不出来就说测不出来，绝不打印"超标 0"这种看起来干净的结论。
        print(f"❌ 无法计量 CCN 债务：{exc}", file=sys.stderr)
        return 2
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
