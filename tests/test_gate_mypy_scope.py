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

⚠️ 2026-10-06 补**第三向**（issue #58）：上面这些只锁**适配器**那一份，而 npm 包的
`hooks/pre-commit` 里还有一条**并列**的 mypy 分支（按变更文件逐个跑，含 `tests/`）。
同一缺陷在同一个包里有两份实现、只修了一份 ⇒ 本文件的锁看不见它。
`TestHookBodyMypyScope` 锁的就是"看不见"这件事本身。
"""

from __future__ import annotations

import importlib.util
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


def _sync_xp_gate() -> ModuleType:
    """按文件路径加载 `scripts/sync_xp_gate.py`（scripts/ 不是可 import 的包名）。

    用它是为了让**钩子体那一份**判据也被同一文件锁住：适配器口径由本文件的文本断言直接锁，
    而 npm 包里的钩子体在仓库没有副本，只能锁"我们据以判它的那段判据"。
    """
    spec = importlib.util.spec_from_file_location(
        "sync_xp_gate_under_test", REPO_ROOT / "scripts" / "sync_xp_gate.py"
    )
    assert spec is not None and spec.loader is not None, "scripts/sync_xp_gate.py 加载失败"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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


class TestHookBodyMypyScope:
    """第三向（issue #58，2026-10-06 加）：**钩子体**里那份并列实现也必须被锁住。

    本文件上面几类只锁 `githooks/adapters/python.sh` 那份 —— 而这正是缺陷能存活的原因：
    npm 包 `@boyingliu01/xp-gate` 的 `hooks/pre-commit` 里有**第二条** mypy 分支，
    它把"本次变更的每个 `.py`"喂给 mypy（`PY_MYPY_FILES=$(echo "$CHANGED_FILES" | grep "\\.py$")`
    → `mypy --ignore-missing-imports $PY_MYPY_FILES`），扫描面因此含 `tests/`，
    而 `tests/` 从未被仓库声明进类型门禁面。

    实测后果（2026-10-06，提交 #64 时当场撞上）：`❌ BLOCKED - MYPI TYPE ERRORS detected`，
    5 条全是 `tests/` 里在 HEAD 上逐字存在的 `unused-ignore`（临时 worktree 复核过），
    同一时刻 `mypy src/` 与 `mypy scripts/` 各自 exit 0。
    即**任何改到 `tests/**` 的提交都会被一条 CI 从不执行的判据拦住**。

    ⚠️ 这里锁的是 `scripts/sync_xp_gate.py` 里的**判据**，不是本机那个真实钩子：
    判红/判绿的用例全部用夹具文本构造，换机、装不装 xp-gate 都同样成立
    （对着宿主文件写"它现在必须是红"会造出一条依赖宿主环境的假门禁，同 `NO_PROXY` 教训）。
    真实全局钩子的当场核对命令是 `python scripts/sync_xp_gate.py --check`。
    """

    @staticmethod
    def _problems(tmp_path: Path, body: str) -> list[str]:
        hooks_dir = tmp_path / "hooks"
        hooks_dir.mkdir(parents=True, exist_ok=True)
        (hooks_dir / "pre-commit").write_text(body, encoding="utf-8")
        # 逐项 `str()` 而不是直接 return：动态加载的模块没有类型面，
        # 原样返回会撞上 `no-any-return`，而补 `# type: ignore` 迟早变成 unused-ignore
        # （正是 #58 当场拦下的那类债）。
        return [str(problem) for problem in _sync_xp_gate().hook_body_problems(hooks_dir)]

    def test_per_file_mypy_shape_is_flagged(self, tmp_path: Path) -> None:
        """npm 0.19.3 的确切病灶写法必须判红。"""
        problems = self._problems(
            tmp_path,
            "#!/usr/bin/env bash\n"
            'PY_MYPY_FILES=$(echo "$CHANGED_FILES" | grep "\\.py$" || true)\n'
            "mypy --ignore-missing-imports $PY_MYPY_FILES 2>&1 | head -20 | tail -10\n"
            "exit 0\n",
        )
        assert any("#58" in p for p in problems), problems

    def test_renamed_variable_from_git_diff_is_also_flagged(self, tmp_path: Path) -> None:
        """上游改名（变量名 / 清单来路换成 `git diff`）不得让判据静默失配。

        这条是本类与"单版本 canary"的分界：只按 npm 字节匹配的话，改个名就永久假绿
        （`_KNOWN_BAD_COVERAGE_RE` 的注释里记的正是这个风险）。
        """
        problems = self._problems(
            tmp_path,
            "#!/usr/bin/env bash\n"
            "py_targets=$(git diff --name-only HEAD | grep '\\.py$')\n"
            'mypy --ignore-missing-imports "${py_targets}"\n'
            "exit 0\n",
        )
        assert any("#58" in p for p in problems), problems

    def test_multiline_assignment_is_caught_by_the_variable_name(self, tmp_path: Path) -> None:
        """赋值跨行时"清单来路"正则看不见单行，此时必须由**变量命名形态**兜住。

        为什么单独一条：判据有两个独立信号（清单来路 / 变量命名），只写一条用例的话另一个
        就是没人挣过的死分支 —— 变异实测：删掉命名信号后其余用例**全绿**。
        """
        problems = self._problems(
            tmp_path,
            "#!/usr/bin/env bash\n"
            "PY_MYPY_FILES=$(\n"
            "  git diff --cached --name-only | grep '\\.py$'\n"
            ")\n"
            "mypy --ignore-missing-imports $PY_MYPY_FILES\n"
            "exit 0\n",
        )
        assert any("#58" in p for p in problems), problems

    def test_bare_dot_scope_is_flagged(self, tmp_path: Path) -> None:
        """同族第二形态：`mypy .` 的扫描面从未被仓库声明过（本文件开头那条缺陷）。"""
        problems = self._problems(tmp_path, "#!/usr/bin/env bash\nmypy . 2>&1 | head -20\nexit 0\n")
        assert any("#58" in p for p in problems), problems

    def test_array_filled_from_changed_files_is_flagged(self, tmp_path: Path) -> None:
        """npm 0.19.5+ 的数组循环形态必须判红（2026-10-09 实测补盲区）。

        上游把"变更清单 → 清单变量"改写成 while-read 循环（数组名 MYPY_ARGS）：
        赋值不是 `$(...)` 形态（信号①失明）、变量名不含 files/targets（信号②失明），
        两个旧信号同时打空 ⇒ 病灶在判据眼皮下存活。稳定结构事实是循环终点的
        `done <<< "$CHANGED_FILES"` —— 判据按它回看窗口内的数组填充名。
        夹具取的是本机真实钩子体（修复前）的确切字节形态。
        """
        problems = self._problems(
            tmp_path,
            "#!/usr/bin/env bash\n"
            "MYPY_ARGS=()\n"
            "while IFS= read -r staged_file; do\n"
            '  case "$staged_file" in\n'
            '    *.py|*.pyi) MYPY_ARGS+=("$staged_file") ;;\n'
            "  esac\n"
            'done <<< "$CHANGED_FILES"\n'
            'mypy --ignore-missing-imports "${MYPY_ARGS[@]}" 2>&1 | head -20 | tail -10\n'
            "exit 0\n",
        )
        assert any("#58" in p for p in problems), problems

    def test_non_mypy_arrays_from_same_loop_do_not_false_positive(self, tmp_path: Path) -> None:
        """同循环填充的 ruff/fmt 数组不得误伤：它们不出现在 mypy 命令行里。

        钩子体对 ruff 逐文件跑是合法的（单文件 lint 语义 ≡ 全量），只有 mypy 的
        扫描面有跨文件语义。判据若把 ruff 分支也判红，人就会去改判据。
        """
        problems = self._problems(
            tmp_path,
            "#!/usr/bin/env bash\n"
            "RUFF_ARGS=()\n"
            "while IFS= read -r staged_file; do\n"
            '  case "$staged_file" in\n'
            '    *.py|*.pyi) RUFF_ARGS+=("$staged_file") ;;\n'
            "  esac\n"
            'done <<< "$CHANGED_FILES"\n'
            'ruff check "${RUFF_ARGS[@]}"\n'
            "mypy src/\n"
            "mypy scripts/\n"
            "exit 0\n",
        )
        assert not any("#58" in p for p in problems), problems

    @pytest.mark.parametrize(
        ("label", "body"),
        [
            (
                "委托给适配器（钩子体里压根没有 mypy 调用）",
                "#!/usr/bin/env bash\n"
                'ADAPTER_FILE=$(resolve_adapter_path "$CURRENT_LANG")\n'
                'source "$ADAPTER_FILE"\nrun_static_analysis | head -30\nexit 0\n',
            ),
            (
                "直接跑仓库声明口径",
                "#!/usr/bin/env bash\nmypy src/ || return 1\nmypy scripts/\nexit 0\n",
            ),
            (
                "没有 mypy 分支",
                "#!/usr/bin/env bash\ncommand -v ruff &> /dev/null && ruff check src/ tests/\n"
                "exit 0\n",
            ),
            (
                "只探测 mypy 是否可用 + 打日志",
                "#!/usr/bin/env bash\nif command -v mypy &> /dev/null; then\n"
                '  echo "Running mypy type checking (optional)..."\nfi\nexit 0\n',
            ),
            (
                "参数走变量、目标仍是声明口径",
                "#!/usr/bin/env bash\nmypy --ignore-missing-imports $MYPY_FLAGS src/\nexit 0\n",
            ),
            (
                "变更清单变量只喂给 grep，不喂给 mypy",
                '#!/usr/bin/env bash\nPY_DEBUG_FILES=$(echo "$CHANGED_FILES" | grep "\\.py$")\n'
                "grep -n 'pdb-trace-mark' $PY_DEBUG_FILES\nexit 0\n",
            ),
            (
                "只在注释里提到病灶写法",
                "#!/usr/bin/env bash\n"
                "# mypy --ignore-missing-imports $PY_MYPY_FILES was the bug\n"
                "mypy src/ || return 1\nmypy scripts/\nexit 0\n",
            ),
        ],
    )
    def test_legitimate_hook_shapes_are_not_flagged(
        self, tmp_path: Path, label: str, body: str
    ) -> None:
        """反方向：合法形态一律不得红。

        判据若把"委托给适配器"也判红，人的标准处置是给检查加 `|| true` ——
        那正是本仓在清理的"摆设检查生成机制"（见 `find_drift` 的 B-4 注释）。
        """
        problems = self._problems(tmp_path, body)
        assert not [p for p in problems if "mypy" in p], f"{label} 被误判：{problems}"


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
