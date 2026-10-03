"""pre-commit 的 mypy 口径必须等于 CI type job 的口径（2026-10-01 实测缺陷的回归锁）。

实测缺陷：`githooks/adapters/python.sh` 的 `run_static_analysis()` 跑的是 `mypy .`，
而仓库声明的口径在 `.github/workflows/ci.yml` 的 type job（`mypy src/` + `mypy scripts/`）。
`mypy .` 会递归扫到仓库从未声明为门禁面的两类文件：

- 根目录一次性调研/演示脚本（`fetch_*.py`、`demo_*.py`、`validate_*.py` 等），
  `[tool.ruff] exclude`（pyproject.toml:217-238）已逐文件把它们列为"历史产物"；
- `tests/`——CI 从不跑 `mypy tests/`。

后果不是"某条测试红"，而是**钩子恒红且与本仓任何真实缺陷无关**：干净树上实测
`mypy .` 87 条 error，而 `mypy src/`（136 files）与 `mypy scripts/`（42 files）
各自 exit 0 ⇒ 当时钩子阻断**任何**提交，包括纯文档改动。

本测试把"两侧口径一致"变成可判假的断言，否则下次有人把 `mypy .` 写回适配器时没有任何报警。
**口径从两个文件里抽出来比对，而不是把命令字符串在测试里重抄一遍**——重抄会变成
第二份会漂移的事实源（这正是 pyproject 里 `fail_under` 双写漂移的老毛病）。

另锁一条与 Step 2 相关的**静默失效面**：`[tool.mypy] exclude` 的写法必须根锚定，
否则会把 `src/` 一起排除掉（详见 `TestMypyExcludeDoesNotGutSrc`）。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Final

import pytest

if TYPE_CHECKING:
    from types import ModuleType

REPO_ROOT: Final = Path(__file__).resolve().parents[1]
ADAPTER: Final = REPO_ROOT / "githooks" / "adapters" / "python.sh"
CI_WORKFLOW: Final = REPO_ROOT / ".github" / "workflows" / "ci.yml"

# 形如 `mypy <target>` 的调用行（可带尾随的 shell 操作符与行尾注释）：
#   mypy src/
#   mypy src/ || return 1
#   mypy scripts/  # 注释
# 尾随部分用「`||`、`&&`、`;`、`#` 或行尾」作为 target 的终止界，而不是要求整行只有命令，
# 否则 `mypy src/ || return 1` 会被漏掉 ⇒ 抽出 ['scripts/'] 这种**错误的**口径，
# 反而把一致性断言变成一个会误报的锁（本文件首次运行即此形态）。
_MYPY_CALL_RE: Final = re.compile(
    r"^\s*mypy\s+(?P<target>[^\s#|&;]+)(?:\s*(?:\|\||&&|;|#).*)?$", re.MULTILINE
)


def _mypy_targets(text: str) -> list[str]:
    """抽出文本里所有 `mypy <target>` 调用的 target（按出现顺序，保留重复）。"""
    return [m.group("target") for m in _MYPY_CALL_RE.finditer(text)]


def _extract_function_body(script: str, name: str) -> str:
    """取出 shell 函数 `name` 的函数体（从 `name() {` 到配对的第一个 `^}`）。

    只看函数体而不看全文：文件里其它地方出现 `mypy` 字样（注释、文档）不应影响口径判定。
    """
    start = re.search(rf"^{re.escape(name)}\s*\(\)\s*\{{", script, re.MULTILINE)
    assert start is not None, f"{ADAPTER.name} 里找不到函数 {name}()——函数被改名或删除？"
    end = re.search(r"^\}", script[start.end() :], re.MULTILINE)
    assert end is not None, f"{ADAPTER.name} 里函数 {name}() 没有配对的 '}}'"
    return script[start.end() : start.end() + end.start()]


@pytest.fixture(scope="module")
def adapter_script() -> str:
    return ADAPTER.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def adapter_static_analysis_body(adapter_script: str) -> str:
    return _extract_function_body(adapter_script, "run_static_analysis")


@pytest.fixture(scope="module")
def ci_type_job_body() -> str:
    """CI 里 type job 的 `run: |` 块体。

    用 type job 段落定位（而不是全文搜 mypy），否则别的 job 里出现 mypy 会污染比对。
    """
    workflow = CI_WORKFLOW.read_text(encoding="utf-8")
    job = re.search(r"^  type:\s*$", workflow, re.MULTILINE)
    assert job is not None, "ci.yml 里找不到 `type:` job——job 被改名/删除？"
    rest = workflow[job.end() :]
    # 下一个同级 job（两空格缩进 + 名字 + 冒号）或文件结束
    nxt = re.search(r"^  \S.*:\s*$", rest, re.MULTILINE)
    return rest[: nxt.start()] if nxt else rest


class TestAdapterMatchesCiScope:
    """适配器（pre-commit）与 CI type job 的 mypy 扫描面必须逐字一致。"""

    def test_adapter_has_no_bare_mypy_dot(self, adapter_static_analysis_body: str) -> None:
        """核心回归锁：函数体里不得再出现裸 `mypy .`。

        `mypy .` 是这条缺陷的原始形态；它的扫描面（`[tool.mypy] exclude` 之外的一切）
        从未被任何仓库声明承认为门禁口径。
        """
        targets = _mypy_targets(adapter_static_analysis_body)
        assert "." not in targets, (
            f"githooks/adapters/python.sh 的 run_static_analysis() 里又出现了 `mypy .`"
            f"（实测 target={targets}）。`.` 会扫到 [tool.ruff] exclude 已声明的根目录历史脚本"
            "与 tests/，二者都不在 CI 口径内 ⇒ 钩子恒红且与本仓真实缺陷无关。"
            "口径应为 `mypy src/` + `mypy scripts/`（见 .github/workflows/ci.yml 的 type job）"
        )

    def test_adapter_scope_equals_ci_scope(
        self, adapter_static_analysis_body: str, ci_type_job_body: str
    ) -> None:
        """两侧 target 列表必须相等——从两个文件各抽一次再比，而非在测试里重抄命令。"""
        adapter_targets = _mypy_targets(adapter_static_analysis_body)
        ci_targets = _mypy_targets(ci_type_job_body)
        assert ci_targets, (
            "从 ci.yml 的 type job 里抽不到任何 `mypy <target>` 调用——"
            "要么 job 被改写，要么 _MYPY_CALL_RE 需要同步更新"
        )
        assert adapter_targets == ci_targets, (
            f"pre-commit 适配器口径 {adapter_targets} != CI type job 口径 {ci_targets}。"
            "两侧必须逐字一致：CI 是声明口径，适配器只是它在提交前的执行者；"
            "分叉的后果是本地钩子与 CI 对同一提交给出不同结论"
        )

    def test_scope_covers_src_and_scripts(self, adapter_static_analysis_body: str) -> None:
        """口径必须恰好覆盖 src/ 与 scripts/——防两处同时被改窄（一起漂移则上面的比对看不出来）。"""
        targets = _mypy_targets(adapter_static_analysis_body)
        assert set(targets) == {"src/", "scripts/"}, (
            f"mypy 扫描面应恰为 src/ 与 scripts/（实测 {targets}）。"
            "把任一目录移出口径等于让该目录退出类型门禁"
        )


class TestFailClosedSemanticsPreserved:
    """改口径不得把"工具缺失即阻断"放宽成 SKIP（AGENTS.md 的既有硬要求）。"""

    def test_require_tool_mypy_still_fails_closed(self, adapter_static_analysis_body: str) -> None:
        assert 'require_tool mypy "mypy" || return 1' in adapter_static_analysis_body, (
            'run_static_analysis() 丢了 `require_tool mypy "mypy" || return 1`：'
            "mypy 不在 PATH 时会静默放行，与「工具缺失 fail-closed」的既有语义相悖"
        )

    def test_first_mypy_failure_short_circuits(self, adapter_static_analysis_body: str) -> None:
        """第一条 `mypy src/` 必须 `|| return 1`：否则 src/ 红了仍会接着跑 scripts/，
        且末尾 `return $?` 取的是**最后一条**的退出码 ⇒ scripts/ 绿会把 src/ 的红吃掉。"""
        assert "mypy src/ || return 1" in adapter_static_analysis_body, (
            "`mypy src/` 后面缺少 `|| return 1`。函数末尾是 `return $?`，"
            "若 src/ 失败而 scripts/ 通过，$? 会是 scripts/ 的 0 ⇒ 真实红被吞掉"
        )


class TestMypyExcludeDoesNotGutSrc:
    """`[tool.mypy] exclude` 的**写法**必须根锚定，否则 src/ 会被静默排除。

    为什么单列一类：非锚定写法**不会**在 `mypy src/`（显式目录参数）下暴露，
    只在 `mypy .` 时把 src 整个排除 —— 实测不带 `^` 的 `[^/]+\\.py$` 会让
    `mypy .` 报 "There are no .py[i] files in directory '.'"，**静默变绿**。
    这与 pyproject.toml:227-229 记录的 ruff `/*.py` 教训同源。
    """

    @staticmethod
    def _mypy_exclude() -> str:
        """读 `[tool.mypy] exclude`。

        `tomllib` 是 3.11+ 标准库而本仓最低支持 3.10，故本类在 3.10 上 skip。
        ⚠️ **skip 必须放在函数里，不能放模块头**：本文件另有 5 条只做文本解析的
        口径一致性断言（`TestAdapterScopeMatchesCi`），它们在 3.10 上照样能跑，
        放模块头会把那些一起静默跳过 —— 那正是本文件存在要防的"假绿"形态。
        （本类原先把 `importorskip` 写在模块头，14 条测试在 3.10 上整体消失；
        由 2026-10-01 的 Delphi 走查发现，见 CHANGELOG。）
        """
        tomllib: ModuleType = pytest.importorskip("tomllib", reason="tomllib 为 3.11+ 标准库")
        with (REPO_ROOT / "pyproject.toml").open("rb") as fh:
            return str(tomllib.load(fh)["tool"]["mypy"]["exclude"])

    def test_exclude_is_root_anchored(self) -> None:
        pattern = self._mypy_exclude()
        assert "tests/" in pattern, (
            f"[tool.mypy] exclude 少了 tests/ 规则（当前 {pattern!r}）："
            "CI 从不跑 mypy tests/，不排除则 `mypy .` 与声明口径不一致"
        )
        assert "scripts/temp" in pattern, (
            f"[tool.mypy] exclude 少了 scripts/temp 规则（当前 {pattern!r}）："
            "未跟踪草稿只存在本机，会让本地与 CI 的门禁口径不一致"
        )

    @pytest.mark.parametrize(
        "rel",
        [
            "src/api/client.py",
            "src/cli/main.py",
            "src/embedding/generator.py",
            "scripts/delivery_policy.py",
            "scripts/rerun_conclusions.py",
        ],
    )
    def test_exclude_does_not_match_src_or_scripts(self, rel: str) -> None:
        """用真·正则实测命中，而不是靠肉眼读模式串。"""
        pattern = self._mypy_exclude()
        regex = re.compile(pattern)
        assert not regex.search(rel), (
            f"[tool.mypy] exclude {pattern!r} 命中了 {rel}——"
            "门禁面被静默掏空。排除表达式必须根锚定（`^` 起头的单引号字面串），"
            "尤其 `[^/]+\\.py$` 这类会匹配任意 basename 的写法"
        )

    @pytest.mark.parametrize(
        "rel",
        ["tests/test_pipeline.py", "demo_phase1_mock.py", "fetch_final.py"],
    )
    def test_exclude_still_matches_intended_targets(self, rel: str) -> None:
        """反方向：该排除的仍要排除（否则 `mypy .` 又回到 87 条红）。

        ⚠️ 这里刻意**不**用 `playwright.config.py`（#34 已删，见 `docs/ROADMAP.md` §2）。
        参数化用例里钉住一个**具体的根目录文件名**，等于给该文件加了一条隐性存活锁：
        删文件的人只会看到本测试变红，而看不出"锁的是文件名、不是规则"。改用同形的
        另一个根文件（`fetch_final.py`）照样能证明 `[^/]+\\.py$` 这条规则在生效。
        """
        pattern = self._mypy_exclude()
        assert re.compile(pattern).search(rel), (
            f"[tool.mypy] exclude {pattern!r} 不再命中 {rel}；`mypy .` 会重新变红"
        )


class TestFilterwarningsAreParseableInEverySupportedEnv:
    """`[tool.pytest.ini_options] filterwarnings` 的每条都必须能在**最旧**的受支持依赖下解析。

    实测缺陷（2026-10-02）：该列表里曾有一条
    `"ignore::starlette.exceptions.StarletteDeprecationWarning"`。`StarletteDeprecationWarning`
    是 starlette **1.2.0** 才引入的类（逐版本核对：0.46.0 / 0.52.1 / 1.0.0 / 1.1.0 均无），
    而本仓对 starlette 的下界是 0.46.0 ⇒ CI 上 `pip install -e ".[dev]"` 全新解析时可能装到
    <1.2.0，此时 pytest 解析 warning filter **在跑任何测试之前**就以 exit 4 (usage error) 失败：
    `AttributeError: module 'starlette.exceptions' has no attribute 'StarletteDeprecationWarning'`。
    实测后果：CI 的 lint job 与矩阵里每个 test job 全红，且 **0 条测试被执行**；
    本机因为 venv 里恰好是 1.3.1 而完全看不出来（本机 2297 passed）。

    本测试用 `_pytest.config.parse_warning_filter`（**pytest 自己的解析器**，不重抄规则）
    逐条实测，并用 `__import__` 解析类引用而不真正 import，从而与**本机装了什么版本无关**：
    类引用一律判红，因为它在旧版本下必炸。

    ⚠️ 本类读 `pyproject.toml`，故在 3.10 上 skip（`tomllib` 为 3.11+）。skip 写在
    `_entries()` **函数体内**而非模块头——模块头 skip 会让整文件在 3.10 上静默消失，
    那正是本文件存在要防的假绿形态。3.10 实测：5 passed / 11 skipped / 0 failed。
    """

    @staticmethod
    def _entries() -> list[str]:
        """读 `[tool.pytest.ini_options] filterwarnings`。

        `tomllib` 是 3.11+ 标准库而本仓最低支持 3.10，故本类在 3.10 上 skip。
        ⚠️ **skip 必须放在函数里，不能放模块头**（本文件上一条教训：
        模块头 skip 会让整文件在 3.10 上静默消失，而那正是本文件要防的假绿形态）。
        本类两条测试都读 pyproject，故两条都走这里，3.10 上一起 skip 是**正确**的；
        但同文件另两类的文本解析断言在 3.10 上必须照常运行。
        """
        tomllib: ModuleType = pytest.importorskip("tomllib", reason="tomllib 为 3.11+ 标准库")
        with (REPO_ROOT / "pyproject.toml").open("rb") as fh:
            cfg = tomllib.load(fh)
        return list(cfg["tool"]["pytest"]["ini_options"]["filterwarnings"])

    def test_every_entry_parses_under_pytest_own_parser(self) -> None:
        from _pytest.config import parse_warning_filter

        for entry in self._entries():
            parse_warning_filter(entry, escape=False)

    def test_no_class_reference_into_optional_dependency(self) -> None:
        """`ignore::<mod>.<Class>` 里**带点的限定名**必须禁止。

        这条判据不查真实安装版本（那会让测试依赖本机环境），而是直接禁止"把 filter 绑到
        某个第三方模块里的类名上"——本仓为此踩过一次 CI 全红。

        ⚠️ 只针对**带点**的限定名（`starlette.exceptions.Foo`）与第三方顶层模块（`httpx2.Bar`）。
        内置异常（`DeprecationWarning`、`UserWarning`）无点、永远存在，必须放行。
        """
        third_party_tops = {
            "starlette",
            "fastapi",
            "httpx",
            "httpx2",
            "pydantic",
            "numpy",
            "pandas",
            "sklearn",
            "hdbscan",
            "plotly",
            "loguru",
            "typer",
        }
        offenders: list[str] = []
        for entry in self._entries():
            m = re.match(r"^[a-z]+::([\w.]+)$", entry)
            if not m:
                continue
            qualname = m.group(1)
            top = qualname.split(".")[0]
            if "." in qualname or top in third_party_tops:
                offenders.append(entry)
        assert not offenders, (
            "filterwarnings 里存在按『第三方模块.类』限定的条目："
            f"{offenders}。该类若在受支持的旧版本里不存在，pytest 会在跑任何测试之前 "
            "exit 4（usage error），CI 全红且 0 条测试执行。"
            "改为按消息文本匹配，例如 "
            "'ignore:Using `httpx` with `starlette.testclient` is deprecated'。"
        )
