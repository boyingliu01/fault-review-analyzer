"""异常体系与 blind except 卫生门禁（Issue #9 批次6）。

三件事：

1. `src/analyzer/**` 里每一处 `except Exception` / `except BaseException` / 裸
   `except:` 都必须显式写 `# noqa: BLE001 <一句理由>`，理由要写清「失败之后这单怎么
   表现」。理由必须存在且非空——它是读者唯一能拿到的判断依据。
   **为什么不直接把 BLE001 加进 ruff `select`**：全仓有 100 处 blind except，一次性
   开会让本批次之外的 80 多处被迫补豁免，评审信号被淹没（批次5 的教训：一次提交只做
   一件事）。本测试对 analyzer 域施加同等纪律，其余域随各批次扩大覆盖——往
   `_SCOPED_ROOTS` 里加目录即可。

2. `src/core/exceptions.py` 里每个异常类都必须「有人抛」或「在豁免表里写清为什么不
   抛」。#9 的真实债务不是"没有异常类"（12 个类早就建好了），而是**建了没人用**：
   取证时 12 个类只有 2 个有 raise 点，其中一个还在 #7 认定的死代码里。豁免表只允许
   变短，接线一个新类就必须删掉它的条目，防止装饰性类型重新累积。

3. 降级日志本身要能被 loguru 渲染出来（全仓 `src/` 扫描）。批次6 新增告警时踩到
   「消息里同时有 `{}` 与 `{name}`」会让整条日志静默丢失，故一并钉住。

关联：#30（零抛出点类接线/删类）、#9（异常体系）。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Final

REPO_ROOT: Final = Path(__file__).resolve().parents[1]

# 门禁覆盖范围。扩范围时同步确认存量已逐条分类，否则会得到一堆空理由豁免。
_SCOPED_ROOTS: Final = (REPO_ROOT / "src" / "analyzer",)

_BROAD_NAMES: Final = frozenset({"Exception", "BaseException"})

# ruff 的 noqa 指令（`#` 紧跟 `noqa:` 与码表）后面允许自由文本；理由取在码表之后。
# 只有注释里的 noqa 指令会被 ruff 当真，字符串里的不会——本文件第一条测试的断言文案
# 里就带着这个片段，正是靠这一点才写得下去。
_NOQA_RE: Final = re.compile(
    r"#\s*noqa(?::\s*(?P<codes>[A-Z]+[0-9]+(?:[,\s]+[A-Z]+[0-9]+)*))?(?P<reason>.*)$",
    re.IGNORECASE,
)

# 豁免理由最短长度：低于此值视为占了个位置，而不是给了理由。
_MIN_REASON_CHARS: Final = 8

# 批次6 取证基线：analyzer 域 20 处 `except Exception` + 4 处 `except BaseException`。
# #26 REQ-3（2026-10-12）+4：run_single 阶段边界新增——analysis 必需阶段标记后上抛
# 1 处、辅助阶段/两域 Delphi 复审局部捕获 3 处（均有理由豁免且 logger 处置）。
# #29 技术债清理（2026-10-24）31 → 28：`_SqlProber` 把三级回退链的 2 处取数 try
# 归并成 1 处、`_record_relationship_error` 把主从单查询的 try 挪进 `_fetch_trunk_items`，
# 两域复审的 `except` 保留原样（各自仍有独立理由）。**这是真实的减少，不是豁免掉了**——
# 若将来这里的数量再涨，说明新增了 blind except，必须带理由豁免或改判更窄的异常。
# CI 复核（2026-11-04）：master 实测值 28，与本基线一致。此前 10-27~11-03 的"29 vs 28"
# 连红发生在**含未合并 PR 新代码的预览树**里（该 PR 新增的 1 处 blind except 自带理由豁免，合入时
# 需要同步上调本基线）——那份树在 master 上已回落，红是门禁在正确工作，不是基线错了。
# 2027-01-01 v0.19.1 Delphi 走查：引入单推断的可选降级边界（introduce_infer 顶层
# 兜底 + pipeline 调用边界捕获）新增 2 处 blind except；两处均带理由豁免并记日志，
# 属真实新增，故同步上调基线 28 → 30。
_EXPECTED_BLIND_EXCEPTS: Final = 30


def _broad_except_lines(path: Path) -> list[int]:
    """该文件中所有 blind except 的 `except` 关键字所在行号（1-based）。"""
    return [lineno for lineno, _, _ in _blind_except_sites(path)]


def _tuple_has_broad_name(exc_type: ast.Tuple) -> bool:
    """`except (A, B)` 里只要有一个宽泛名就算宽泛。"""
    names = [elt.id for elt in exc_type.elts if isinstance(elt, ast.Name)]
    return bool(_BROAD_NAMES.intersection(names))


def _handler_is_broad(exc_type: ast.expr | None) -> bool:
    """该 except 的异常类型算不算"宽泛"（裸 except / 元组或单元里的宽泛名）。

    裸 except（`exc_type is None`）永远算；元组类型只要**有一个**宽泛名就算。
    `except (ValueError, Exception)` 这种写法也拦得住，这正是要拦的。
    """
    if exc_type is None:
        return True
    if isinstance(exc_type, ast.Tuple):
        return _tuple_has_broad_name(exc_type)
    if isinstance(exc_type, ast.Name):
        return exc_type.id in _BROAD_NAMES
    return False


def _blind_except_sites(path: Path) -> list[tuple[int, str, str | None]]:
    """每处 blind except 的 `(except 行号, 该 except 体源码, 绑定的异常变量名)`。"""
    source = path.read_text(encoding="utf-8")
    lines = source.splitlines()
    tree = ast.parse(source)
    return [
        _site_of(node, lines)
        for node in ast.walk(tree)
        if isinstance(node, ast.ExceptHandler) and _handler_is_broad(node.type)
    ]


def _site_of(node: ast.ExceptHandler, lines: list[str]) -> tuple[int, str, str | None]:
    """把一个 ExceptHandler 转成 `(行号, 体源码, 变量名)`。"""
    end = node.end_lineno if node.end_lineno is not None else node.lineno
    body = "\n".join(lines[node.lineno : end])
    return node.lineno, body, node.name


def _noqa_reason(line: str) -> str | None:
    """返回该行的 BLE001 豁免理由；没有 `noqa: BLE001` 时返回 None。"""
    match = _NOQA_RE.search(line)
    if match is None:
        return None
    if "BLE001" not in _noqa_codes(match.group("codes")):
        return None
    return (match.group("reason") or "").strip(" \t-:#")


def _noqa_codes(raw: str | None) -> set[str]:
    """`# noqa: E501,BLE001` 的代码列 → `{"E501", "BLE001"}`（去空白、统一大写）。"""
    return {code.strip().upper() for code in (raw or "").split(",") if code.strip()}


def _scoped_files() -> list[Path]:
    return sorted(p for root in _SCOPED_ROOTS for p in root.rglob("*.py"))


class TestBlindExceptCarriesReason:
    """analyzer 域的每处 blind except 都要写明失败之后这单怎么表现。"""

    def test_scope_actually_covers_the_analyzer_domain(self) -> None:
        """路径写错会让本门禁静默通过——先确认扫得到东西。"""
        files = _scoped_files()
        assert len(files) >= 25, f"扫描范围异常：只找到 {len(files)} 个文件"
        total = sum(len(_broad_except_lines(p)) for p in files)
        assert total == _EXPECTED_BLIND_EXCEPTS, (
            f"analyzer 域 blind except 数量变为 {total}（基线 {_EXPECTED_BLIND_EXCEPTS}）。"
            "新增必须带理由豁免；确已减少则同步下调本基线常量"
        )

    def test_every_blind_except_has_noqa_with_reason(self) -> None:
        offenders: list[str] = []
        for path in _scoped_files():
            source_lines = path.read_text(encoding="utf-8").splitlines()
            for lineno in _broad_except_lines(path):
                label = f"{path.relative_to(REPO_ROOT).as_posix()}:{lineno}"
                reason = _noqa_reason(source_lines[lineno - 1])
                if reason is None:
                    offenders.append(f"{label} 缺 `# noqa: BLE001 <理由>`")
                elif len(reason) < _MIN_REASON_CHARS:
                    offenders.append(f"{label} 豁免理由过短：{reason!r}")
        assert not offenders, "blind except 未说明降级后果的位置：\n" + "\n".join(offenders)

    @staticmethod
    def _disposes_of_error(body: str, name: str | None) -> bool:
        """接住的异常是否被处置掉（上抛 / 记日志 / 交给后续）。

        `raise\\b` 而不是 `"raise "`：裸 `raise`（单独一行）后面没有空格，
        旧判断把"就地裸上抛"这种 docstring 明列的合格处置漏判成 silent
        （#26 REQ-3 在 run_single 的 analysis 必需阶段边界首次踩中）。
        """
        if "logger." in body or re.search(r"\braise\b", body):
            return True
        return bool(name and re.search(rf"\b{re.escape(name)}\b", body))

    def test_degradation_sites_dispose_of_the_error(self) -> None:
        """光有理由注释不够：接住的异常必须被处置掉。

        三种合格处置：就地 `raise`（含 `raise ... from e`）、记日志、或把异常对象
        存下来交给后续（`close()` 的"关完全部资源再上抛首个错误"就是这种）。
        不合格的是 `except Exception: return ""` —— 缓存坏了和确实没数据在结果上
        长得一样，批次6 在 `image_evidence` 里修掉的正是这一处。
        """
        silent = [
            f"{path.relative_to(REPO_ROOT).as_posix()}:{lineno}"
            for path in _scoped_files()
            for lineno, body, name in _blind_except_sites(path)
            if not self._disposes_of_error(body, name)
        ]
        assert not silent, (
            "以下 blind except 既不上抛、不记日志，也没把异常对象交出去：\n" + "\n".join(silent)
        )


# --- 异常类必须有抛出点（或在豁免表里说明为什么不） ---

_EXCEPTIONS_MODULE: Final = REPO_ROOT / "src" / "core" / "exceptions.py"

# 批次6 取证时的零抛出点类。**#30 收口后本表已清空**——11 条旧条目按
# "接线 3 个、删 7 个（外加基类不抛）"逐条处置完毕，故这里不再有任何豁免。
# 保留这个空表本身是**承重**的：`test_exempt_entries_are_not_stale` 与
# `test_each_class_is_raised_or_exempt_with_reason` 都靠它，
# 而"豁免表只允许变短"的纪律要求它现在必须为空。
_EXEMPT_NO_RAISE_SITE: Final[dict[str, str]] = {}


def _defined_exception_classes(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [
        node.name
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name.endswith("Error")
    ]


def _raised_name_of(node: ast.AST) -> str | None:
    """`raise X` / `raise X(...)` 里的类名；不是 `ast.Name` 形态（如 `raise Mod.X`）返回 None。"""
    if not isinstance(node, ast.Raise) or node.exc is None:
        return None
    exc = node.exc.func if isinstance(node.exc, ast.Call) else node.exc
    return exc.id if isinstance(exc, ast.Name) else None


def _raised_exception_names() -> set[str]:
    """src/ 与 scripts/ 中所有 `raise <Name>` 用到的类名（含 `raise X from e`）。"""
    raised: set[str] = set()
    for base in (REPO_ROOT / "src", REPO_ROOT / "scripts"):
        for path in sorted(base.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            raised.update(filter(None, map(_raised_name_of, ast.walk(tree))))
    return raised


class TestDegradationLogsAreRenderable:
    """降级日志必须真能被打出来。

    loguru 用 `str.format(*args, **kwargs)`：消息串里同时出现自动编号占位符 `{}`
    与命名占位符 `{name}` 会抛 "cannot switch from automatic field numbering..."，
    而 loguru 把它吞成一条 handler 内部错误 —— 业务日志静默消失，比不记更糟
    （批次6 在 `image_evidence` 的新增告警里就踩过这个坑，故钉成门禁）。
    """

    _METHODS: Final = frozenset(
        {"info", "warning", "error", "debug", "trace", "critical", "exception"}
    )
    _SPECS: Final = re.compile(r"\{([^{}]+)\}")

    def _classify(self, msg: str) -> tuple[int, int]:
        """返回 (自动编号占位符数, 命名占位符数)。显式索引 `{0}` 与命名可共存，不计。"""
        auto = named = 0
        for spec in self._SPECS.findall(msg):
            field = spec.split(":", 1)[0].split("!", 1)[0].strip()
            if not field:
                auto += 1
            elif not field.isdigit():
                named += 1
        return auto, named

    def _is_log_call(self, node: ast.AST) -> bool:
        """是否 `logger.<method>(...)` 形态的调用（不看参数）。"""
        if not isinstance(node, ast.Call) or not node.args:
            return False
        func = node.func
        return isinstance(func, ast.Attribute) and func.attr in self._METHODS

    def _log_message(self, node: ast.AST) -> str | None:
        """若是 `logger.<level>("常量串", ...)` 形态，返回那个常量串；否则 None。"""
        if not self._is_log_call(node):
            return None
        first = node.args[0]  # type: ignore[attr-defined]
        if not isinstance(first, ast.Constant) or not isinstance(first.value, str):
            return None
        return first.value

    def _mixed_placeholders_in(self, path: Path) -> list[str]:
        """该文件里混用 `{}` 与 `{name}` 的日志调用位置列表。"""
        tree = ast.parse(path.read_text(encoding="utf-8"))
        rel = path.relative_to(REPO_ROOT).as_posix()
        found: list[str] = []
        for node in ast.walk(tree):
            msg = self._log_message(node)
            if msg is None:
                continue
            auto, named = self._classify(msg)
            if auto and named:
                lineno = getattr(node, "lineno", 0)
                found.append(f"{rel}:{lineno} {msg[:60]!r}")
        return found

    def test_no_mixed_placeholder_style(self) -> None:
        offenders = [
            hit
            for path in sorted((REPO_ROOT / "src").rglob("*.py"))
            for hit in self._mixed_placeholders_in(path)
        ]
        assert not offenders, "同一条日志消息混用了 {} 与 {name} 占位符：\n" + "\n".join(offenders)


class TestExceptionClassEarnsItsPlace:
    """异常体系不允许再积累「定义了但没人抛」的装饰类型。

    #30 收口后的**更强形态**：豁免表已清空，故本组测试从"每个类都要接线或写理由"
    升级为"**每个类都必须真有抛出点**"——不再接受任何理由式豁免。
    抛出点的**行为**锁在 `tests/test_exception_wiring.py`（真实失败路径 + 双向反证）。
    """

    def test_exempt_table_is_empty_after_issue_30(self) -> None:
        """#30 已把 11 条豁免逐条处置（接线 3 / 删 7 / 基类不抛）——表必须为空。

        这条是"豁免表只允许变短"纪律的**终点断言**：谁再往里加条目，就会在这里红，
        并被迫回答"为什么这个类不能有抛出点"。
        """
        assert _EXEMPT_NO_RAISE_SITE == {}, (
            f"#30 收口后豁免表应清空，实测仍有 {sorted(_EXEMPT_NO_RAISE_SITE)}。"
            "新增异常类必须自带抛出点（或先在本测试里说明为何它确实无法被抛）"
        )

    def test_base_class_is_exempt_only_and_that_is_recorded_here(self) -> None:
        """`FaultAnalyzerError` 是唯一按设计**从不抛出**的类（只用于统一捕获）。

        它不进豁免表（表已清空），故这条测试就是它"零抛出点"这件事的**唯一登记处**：
        若哪天它被接上了抛出点，这条会红，提示去更新 `test_exception_wiring.py`。
        """
        assert "FaultAnalyzerError" not in _raised_exception_names(), (
            "基类出现了直接的 raise 点——请复核是否符合 #30 的"
            "「基类只用于捕获」口径，并同步 tests/test_exception_wiring.py"
        )

    def test_each_class_has_a_real_raise_site(self) -> None:
        """除基类外，**每个**异常类都必须在 src/ 或 scripts/ 里被 raise。"""
        defined = _defined_exception_classes(_EXCEPTIONS_MODULE)
        assert defined, "异常模块解析失败：一个类都没找到"
        raised = _raised_exception_names()
        offenders = [
            f"{name}: 定义了但 src/ 与 scripts/ 中无 raise 点"
            for name in defined
            if name != "FaultAnalyzerError" and name not in raised
        ]
        assert not offenders, "#30 已经把零抛出点的装饰类清干净了，不要再加回来：\n" + "\n".join(
            offenders
        )

    def test_defined_class_count_is_the_retained_set(self) -> None:
        """类数量必须等于 #30 决断后的保留集（5 个），防"顺手加一个"。"""
        defined = _defined_exception_classes(_EXCEPTIONS_MODULE)
        assert len(defined) == 5, (
            f"异常类数量为 {len(defined)}（{sorted(defined)}），"
            "#30 决断后的保留集是 5 个（基类 + ClusteringError/EmbeddingError/"
            "ReportGenerationError/LLMError）。新增类必须同时补抛出点与行为锁"
        )

    def test_exempt_entries_are_not_stale(self) -> None:
        """已有抛出点的类不该再占豁免位——删条目，让豁免表只减不增。"""
        stale = sorted(set(_EXEMPT_NO_RAISE_SITE) & _raised_exception_names())
        assert not stale, f"以下异常类已有抛出点，请从 _EXEMPT_NO_RAISE_SITE 删除：{stale}"

    def test_exempt_entries_point_at_existing_classes(self) -> None:
        defined = set(_defined_exception_classes(_EXCEPTIONS_MODULE))
        unknown = sorted(set(_EXEMPT_NO_RAISE_SITE) - defined)
        assert not unknown, f"豁免表含已不存在的类（删类后请同步删条目）：{unknown}"
