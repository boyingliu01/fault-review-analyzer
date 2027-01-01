"""XP-gate 钩子契约锁（0.30.5）。

**为什么重写**：此前这里锁的是我给 xp-gate 0.29.0 打的补丁的**确切文本**。0.30.5 用
不同实现修了同一批缺陷并在 2026-10-21 重新安装了钩子，于是所有字符串断言转红，而它们
关心的行为其实是对的。**因更好的实现而失败的测试是负债** —— 常规反应是把断言放松。

所以这里只断言**结果**：

* 分支判据（SKIP 会不会被 PASS 覆盖、覆盖率判不判红）用 bash 把钩子里的真实片段抽出来
  跑，因为缺陷的形态正是"某个值走错了分支"，grep 看不见；
* 结构性不变量（无 CRLF、未加引号的 heredoc 里不能有命令替换）与措辞无关；
* 报告不许宣称它没测过的东西。

`~/.config/xp-gate/` 下的修复会被 `setup-global` / npm 升级 / `doctor --sync-hooks` 静默
抹掉 —— 实测已发生两次。所以修复的可重放性本身也是一条锁：`scripts/patch_xp_gate_hooks.py`
必须能从仓库重新装回去。
"""

from __future__ import annotations

import contextlib
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import IO, TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator

REPO = pathlib.Path(__file__).resolve().parents[1]
HOOKS = pathlib.Path.home() / ".config" / "xp-gate" / "hooks"
PRE_COMMIT = HOOKS / "pre-commit"
PRE_PUSH = HOOKS / "pre-push"
#: xp-gate 0.35+ 把门禁判定从单体 `pre-commit` 拆到 `hooks/gate-entries/`：
#: 报告渲染在 gate-13、Gate 5 判定在 gate-5。判据按"代"分派，路径跟着读者走。
GATE_ENTRIES = HOOKS / "gate-entries"
REPORT_ENTRY = GATE_ENTRIES / "gate-13-entry.sh"
GATE5_ENTRY = GATE_ENTRIES / "gate-5-entry.sh"
#: xp-gate 0.31.1（#523）起 Python 覆盖率的解析与裁决住在这里，钩子 `source_gate_lib` 它。
COVERAGE_LIB = HOOKS / "lib" / "coverage-total.sh"
PATCH_SCRIPT = REPO / "scripts" / "patch_xp_gate_hooks.py"

requires_hooks = pytest.mark.skipif(
    not (PRE_COMMIT.is_file() and PRE_PUSH.is_file()),
    reason="xp-gate 钩子未安装（本机没有 xp-gate）",
)


def _report_sources() -> list[pathlib.Path]:
    """报告渲染点：单体 `pre-commit`（0.34-）或全部分片入口（0.35+）。"""
    paths = [PRE_COMMIT] if PRE_COMMIT.is_file() else []
    if GATE_ENTRIES.is_dir():
        paths += sorted(GATE_ENTRIES.glob("*.sh"))
    return paths


def _gate5_sources() -> list[pathlib.Path]:
    """Gate 5 判定的读者位置，同上按"代"取。"""
    return [p for p in (PRE_COMMIT, GATE5_ENTRY) if p.is_file()]


def _assignment_is_guarded(lines: list[str], idx: int) -> bool:
    """PASS 赋值必须落在某个 `if` 分支体内（任意嵌套深度）。

    #554 的缺陷是**无条件**赋值覆盖了前面分支写好的 SKIP；因此判据是赋值时
    `if`/`fi` 嵌套深度 > 0。不要求分支开头紧贴赋值行 —— xp-gate 0.41.179 的
    TypeScript 分支在 `else` 里先 echo 一行再赋值，仍是有条件分支。
    """
    return _if_depth_before(lines, idx) > 0


def _shell_code(line: str) -> str:
    """去掉注释与引号字面量，只留可判关键字的 shell 代码。"""
    code = line.strip()
    if not code or code.startswith("#"):
        return ""
    code = re.split(r"(?<=\s)#", code, maxsplit=1)[0]
    return re.sub(r'"[^"]*"|\'[^\']*\'', "", code)


def _if_tokens(code: str) -> list[str]:
    """按词边界抽取 `if` / `fi`；`elif` 中的 `if` 不算。"""
    return re.findall(r"(?<![A-Za-z0-9_])(if|fi)(?![A-Za-z0-9_])", code)


def _if_depth_before(lines: list[str], idx: int) -> int:
    """`idx` 之前未闭合的 `if` 嵌套深度。"""
    depth = 0
    for raw in lines[:idx]:
        for token in _if_tokens(_shell_code(raw)):
            if token == "if":
                depth += 1
            elif depth > 0:
                depth -= 1
    return depth


def _text(p: pathlib.Path) -> str:
    return p.read_bytes().decode("utf-8", errors="replace")


def _lock_acquire(handle: IO[bytes]) -> None:
    """在非阻塞模式给锁文件加排他锁；拿不到锁由调用方重试。

    POSIX / Windows 两套 API 分叉放在这里：它们是"怎么加锁"的实现细节，混在重试循环里
    会让"争用超时后要不要抛"这条判据读不出来。
    """
    if sys.platform == "win32":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _lock_release(handle: IO[bytes]) -> None:
    """释放 `_lock_acquire` 加上的排他锁（失败静默：解锁失败不该盖住用例本身的异常）。"""
    try:
        if sys.platform == "win32":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


def _wait_for_lock(handle: IO[bytes], deadline: float) -> None:
    """轮询直到拿到锁；超过 `deadline` 仍被占用就原样抛出最后一次的 OSError。"""
    while True:
        try:
            _lock_acquire(handle)
            return
        except OSError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.05)


@contextlib.contextmanager
def _hook_write_lock() -> Iterator[None]:
    """跨进程互斥：同一时刻只允许一条用例改写 `~/.config/xp-gate`。

    `pytest-xdist --dist worksteal` 会把同一文件的不同用例拆到**不同进程**，
    进程内的 `threading.Lock` 拦不住。这里用**操作系统级文件锁**：
      · POSIX：`fcntl.flock`（xdist worker 都是本机进程，flock 跨进程有效）；
      · Windows：`msvcrt.locking` 对同一文件描述符加排他锁。
    锁文件放系统临时目录，不污染仓库；进程崩溃时锁由 OS 自动释放。
    争用超时设 180s（`--apply` 单次实测量级 < 10s，留足余量）。
    """
    lock_path = pathlib.Path(tempfile.gettempdir()) / "xp_gate_hook_contracts.lock"
    handle = lock_path.open("a+b")
    locked = False
    try:
        _wait_for_lock(handle, time.monotonic() + 180.0)
        locked = True
        yield
    finally:
        if locked:
            _lock_release(handle)
        handle.close()


def _bash() -> str:
    git_bash = r"C:\Program Files\git\bin\bash.exe"
    if pathlib.Path(git_bash).is_file():
        return git_bash
    return shutil.which("bash") or "bash"


def _run_bash(script: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - 固定脚本，无用户输入
        [_bash(), "-c", script],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def _is_if_open(stripped: str) -> bool:
    return stripped == "if" or stripped.startswith("if ") or stripped.startswith("if[")


def _is_if_close(stripped: str) -> bool:
    return stripped.startswith("fi")


def _depth_after(stripped: str, depth: int) -> int:
    """吞下该行之后 if/fi 的嵌套深度。"""
    if _is_if_open(stripped):
        return depth + 1
    if _is_if_close(stripped):
        return depth - 1
    return depth


def _extract_if_block(lines: list[str], predicate) -> list[str]:
    """抽出完整的 `if ... fi` 块（跟踪嵌套）。

    截断的片段会让 bash 报语法错误而不是给判据 —— 这正是第一版验证脚本犯的错。
    """
    start = next(i for i, ln in enumerate(lines) if predicate(ln))
    depth = 0
    for i in range(start, len(lines)):
        depth = _depth_after(lines[i].strip(), depth)
        if depth == 0:
            return lines[start : i + 1]
    raise AssertionError("if/fi 不配对，抽取失败")


# ---------------------------------------------------------------------------
# 钩子文件本身必须可解析：200 KB 的 bash 脚本一旦被 CRLF 或游离反引号破坏，
# 报错行号会漂移到完全合法的代码处（上游 #546）。
# ---------------------------------------------------------------------------


@requires_hooks
def _strip_comment_lines(text: str) -> str:
    """把整行注释替换成空行，保留行号；用于避免把注释里提到的旧写法当成现行代码。"""
    return "\n".join("\n" if ln.lstrip().startswith("#") else ln for ln in text.splitlines())


def _command_substitutions(body: str) -> list[str]:
    """heredoc 主体里会被 bash 展开的行（反引号或 `$(`）。"""
    return [ln.strip()[:100] for ln in body.splitlines() if "`" in ln or "$(" in ln]


# 2026-11-04 CI 走查：本类是全文件唯一漏带 @requires_hooks 的类。
# 它锁的是作者机器上的**已安装副本**（$HOME/.config/xp-gate/hooks）——CI runner
# 没有该对象，缺守卫时是 FileNotFoundError/127 假红而非干净跳过；在作者机器上
# （即 pre-push 真正运行的地方）它们照常执行。
@requires_hooks
class TestHooksAreRunnable:
    @pytest.mark.parametrize("hook", ["pre-commit", "pre-push"])
    def test_no_crlf_contamination(self, hook: str) -> None:
        raw = (HOOKS / hook).read_bytes()
        assert b"\r\n" not in raw, (
            f"{hook} 含 CRLF，bash 无法解析，且报错行号会指向合法代码（上游 #546）"
        )

    @pytest.mark.parametrize("hook", ["pre-commit", "pre-push"])
    def test_passes_bash_syntax_check(self, hook: str) -> None:
        result = _run_bash(f'bash -n "$HOME/.config/xp-gate/hooks/{hook}"')
        assert result.returncode == 0, f"{hook} 不是合法 bash：{result.stderr[:600]}"

    def test_unquoted_heredoc_body_has_no_command_substitution(self) -> None:
        """`<<PY` 会展开整个主体，注释也算；里面有反引号就会被当成命令执行。

        我本人踩过：在 heredoc 的注释里写了一个数字加反引号，bash 就去执行
        `score 10.0`，把 pre-push 的报告写入器搞崩了。

        ⚠️ 2026-10-26 修订（xp-gate 0.31.2）：上游 **#597 把 Python 主体从 `<<PY`
        heredoc 改成了临时文件**（pre-push 第 120 行注释：「the Python body goes to a
        TEMP FILE, not a `<<PY` heredoc」），因为 heredoc 会把 bash 的命令替换规则
        带进整段主体。于是本用例原来"找不到 `\\nPY\\n` 就 assert 失败"变成了假红 ——
        它假设了"一定存在 heredoc"这个已经不成立的前提。

        判据分两支（都是"没有坑"的正面表达，不会因为上游换实现而假红）：
          · 没有 heredoc  ⇒ 该坑已从根上消失，直接通过；
          · 有 heredoc    ⇒ 仍按原判据要求主体内不得出现命令替换。

        ⚠️ 必须**先剥掉注释行**再找：0.31.2 的 pre-push 把 `python3 - <<PY` 写在了
        **注释里**（描述 #597 的修复历史，见第 71/125/129 行）。不剥注释就会把
        "注释提到过旧写法"当成"现在还在用旧写法"，并对注释文本做 heredoc 配对 ——
        这正是我第一版修订踩的坑。
        只认**未加引号**的 `<<PY`（`<<'PY'` / `<<"PY"` 不展开，是安全的）。
        """
        text = _text(PRE_PUSH)
        code = _strip_comment_lines(text)
        start = code.find("python3 - <<PY")
        if start == -1:
            return
        end = code.find("\nPY\n", start)
        assert end != -1, "存在未加引号的 `<<PY` heredoc 却未闭合——bash 会把后续整段当主体"
        offenders = _command_substitutions(code[start:end])
        assert not offenders, f"未加引号的 heredoc 里出现了命令替换（会被 bash 执行）：{offenders}"


# ---------------------------------------------------------------------------
# 修复必须能从仓库重放 —— 否则下次升级就丢。
# ---------------------------------------------------------------------------


@requires_hooks
class TestPatchesAreReplayable:
    """这一组会**写**用户级钩子目录，必须跨进程串行。

    ⚠️ 2026-10-26 实测（xp-gate 0.31.4 升级后的全量跑）：
    `pytest -n auto --dist worksteal` 下 `test_patch_script_reports_everything_present`
    偶发红，而单独 `-n 0` 跑必绿。根因不是钩子有问题，是**本组两个用例互相踩**：
      · `test_apply_is_idempotent` 调 `--apply`，会重写 `~/.config/xp-gate/hooks/*`；
      · `test_patch_script_reports_everything_present` 调 `--check`，读同一个文件。
    xdist 把两者分到不同 worker 并行执行时，前者写到一半、后者读到中间态，
    于是 `--check` 报"缺少 N 处修复"。**假红的方向很坏**：它看起来像"xp-gate
    升级抹掉了我们的补丁"，实际只是读到了未写完的文件。

    这里**不能**用类内 autouse fixture 或模块级 threading.Lock：`--dist worksteal`
    把同一文件的不同用例也拆到**不同进程**，进程内锁完全不起作用。必须跨进程互斥，
    所以用文件锁（`_hook_write_lock`），锁文件落在系统临时目录而非仓库内。
    """

    def test_patch_script_reports_everything_present(self) -> None:
        with _hook_write_lock():
            result = subprocess.run(  # noqa: S603 - 仓库内固定脚本
                [sys.executable, str(PATCH_SCRIPT), "--check"],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
        assert result.returncode == 0, (
            "钩子上的修复缺失，或 check-alignment 行为探针失败（前者是 xp-gate 升级/重装"
            "静默抹掉的；后者说明判红理由不可读 #57，或对齐引擎被搬走）。\n"
            f"{result.stdout}\n"
            "修复动作：python scripts/patch_xp_gate_hooks.py --apply"
        )

    def test_apply_is_idempotent(self) -> None:
        with _hook_write_lock():
            before = PRE_COMMIT.read_bytes()
            result = subprocess.run(  # noqa: S603 - 仓库内固定脚本
                [sys.executable, str(PATCH_SCRIPT), "--apply"],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            after = PRE_COMMIT.read_bytes()
        assert result.returncode == 0, result.stdout + result.stderr
        assert after == before, "重复 --apply 改变了文件内容，不是幂等的"


# ---------------------------------------------------------------------------
# Gate 5：SKIP 不能被覆盖成 PASS；覆盖率判不出来必须判红。
# ---------------------------------------------------------------------------


@requires_hooks
class TestGateFiveVerdictHonesty:
    def test_skip_is_not_overwritten_after_the_docs_only_branch(self) -> None:
        """#554：PASS 赋值写在分支之外，会把 docs-only 分支刚设的 SKIP 冲掉。

        xp-gate 0.35+ 把 Gate 5 判定搬进 `gate-entries/gate-5-entry.sh`，所以这里
        按**赋值位置**而不是行号先后判：每处 PASS 赋值都必须落在条件分支体内。
        上游 #554 follow-up 的形态是 `if [ -z "$GATE_5_STATUS" ]; then PASS; fi`。
        """
        checked = 0
        for path in _gate5_sources():
            lines = _text(path).splitlines()
            for i, line in enumerate(lines):
                if line.strip() != 'GATE_5_STATUS="PASS"':
                    continue
                checked += 1
                assert _assignment_is_guarded(lines, i), (
                    f"{path} 第 {i + 1} 行的 PASS 赋值不在条件分支里 ——"
                    "它会把 docs-only 分支设的 SKIP 覆盖成 PASS"
                )
        if not checked:
            pytest.skip("该版本没有 PASS 赋值")

    def test_report_never_defaults_a_missing_status_to_pass(self) -> None:
        defaults: list[str] = []
        for path in _report_sources():
            defaults += re.findall(r"\$\{GATE_5_STATUS:-([A-Z]+)\}", _text(path))
        if not defaults:
            pytest.skip("未找到 GATE_5_STATUS 的默认值展开，无法判定")
        assert "PASS" not in defaults, (
            f"未赋值的 Gate 5 状态被渲染成 {defaults}；没有判据不能读作通过"
        )

    def test_coverage_floor_fails_closed_when_undeterminable(self) -> None:
        """#45 AC2：读不到覆盖率就是一次失败的覆盖率检查。

        xp-gate 0.31.1 把这段裁决搬进了 `lib/coverage-total.sh` 的
        `enforce_python_coverage()`（上游 #523）。所以这里直接 source 那个库、
        调真实函数——比从 `pre-commit` 里正则抽块更贴近现实，也不会因为上游
        重新格式化就失效。

        上游此时的行为是 `⚠️ 警告 + return 0`（fail-open，见 xp-gate #570）。
        本仓 `scripts/patch_xp_gate_hooks.py` 的 `coverage-cannot-determine-fail-closed`
        补丁把它改成 `return 1`；本测试是那条补丁的行为锁。
        """
        if not COVERAGE_LIB.is_file():
            pytest.skip("该版本没有 lib/coverage-total.sh（上游改回去了？）")
        lib_text = _text(COVERAGE_LIB)
        assert "enforce_python_coverage" in lib_text, (
            "coverage-total.sh 里找不到 enforce_python_coverage —— 上游改了实现，"
            "本测试的调用点已失效，请重新定位覆盖率裁决入口"
        )

        # 没有 .coverage 数据 ⇒ 判不出覆盖率 ⇒ 必须非零退出。
        # 用假 coverage 命令绕开"工具在不在 PATH"这条更早的分支，直击"判不出"。
        script = f"""
set -u
FAKE="$(mktemp -d)"
printf '#!/bin/bash\\necho ""\\n' > "$FAKE/coverage"
chmod +x "$FAKE/coverage"
export PATH="$FAKE:$PATH"
WORK="$(mktemp -d)"
cd "$WORK" || exit 1
source "{COVERAGE_LIB.as_posix()}"
COVERAGE_THRESHOLD=82
PARTIAL_TEST_RUN=false
enforce_python_coverage >/dev/null 2>&1
echo "exit=$?"
"""
        result = _run_bash(script)
        assert "exit=0" not in result.stdout, (
            "覆盖率判不出来却 exit 0 —— 覆盖率门禁 fail-open（#45 AC2 回归，xp-gate #570）。"
            f"output={result.stdout!r}"
        )
        assert "exit=1" in result.stdout, f"预期 exit=1，实测 output={result.stdout!r}"

    def test_coverage_floor_blocks_on_low_coverage(self) -> None:
        """对照：真的低于阈值时必须拦，且文案报**真实**阈值而不是字面 80。

        上游 #555 把判据改成了读 `COVERAGE_THRESHOLD`，但提示文案里
        还硬编码 80（已在上游 issue #555 下补评论）。一条写着
        "你的 90% 低于 80%" 的阻断消息会教人怀疑门禁。
        """
        if not COVERAGE_LIB.is_file():
            pytest.skip("该版本没有 lib/coverage-total.sh")

        script = f"""
set -u
FAKE="$(mktemp -d)"
printf '#!/bin/bash\\necho "90"\\n' > "$FAKE/coverage"
chmod +x "$FAKE/coverage"
export PATH="$FAKE:$PATH"
WORK="$(mktemp -d)"
cd "$WORK" || exit 1
: > .coverage
source "{COVERAGE_LIB.as_posix()}"
COVERAGE_THRESHOLD=95
PARTIAL_TEST_RUN=false
out=$(enforce_python_coverage)
rc=$?
echo "exit=$rc"
echo "out=$out"
"""
        result = _run_bash(script)
        assert "exit=1" in result.stdout, (
            f"覆盖率 90% 低于阈值 95% 却没拦：output={result.stdout!r}"
        )
        assert "below 95%" in result.stdout, (
            "阻断文案没有报真实阈值（仍是字面 80）——"
            f"应显示 'below 95%'，实测 output={result.stdout!r}"
        )


# ---------------------------------------------------------------------------
# 报告不许宣称没测过的东西。
# ---------------------------------------------------------------------------


@requires_hooks
class TestReportsDoNotFabricate:
    def test_prepush_score_is_not_a_literal_ternary(self) -> None:
        offenders = [
            ln.strip()[:110]
            for ln in _text(PRE_PUSH).splitlines()
            if "10.0/10" in ln and not ln.lstrip().startswith("#")
        ]
        assert not offenders, f"报告写死了一满分，这个数字对所概括的门禁不携带任何信息：{offenders}"

    def test_prepush_gates_total_is_derived_not_literal(self) -> None:
        hard = re.findall(r"'gates_total':\s*(\d+)", _text(PRE_PUSH))
        assert not hard, f"gates_total 写死成 {hard}，与报告实际列出的门禁数不一致"

    def test_banner_does_not_split_on_commas(self) -> None:
        """跳过清单必须按真实分隔符 `|` 切。

        `,` 是显示转换，不是分隔符：描述里的逗号会切出一条不存在的"门禁"。
        """
        text = _text(PRE_PUSH)
        if "GATES_SKIPPED" not in text:
            pytest.skip("该版本没有跳过清单")
        assert "tr ',' '\\n'" not in text, "跳过清单仍按逗号切分，原因里的逗号会把一条拆成两条"

    def test_emitted_prepush_report_is_internally_consistent(self) -> None:
        """最近一份 pre-push 报告内部必须自洽（计数与门禁列表对得上）。

        这里刻意不比对"分数与门禁数量是否相等"之类的外形断言：缺陷形态一直是
        "计数写死/取值走了错分支"，而报告里的 `gates_total` 曾经是字面量 8、
        实际却只有 12 道门中的 3 道跑过，却仍打出 10.0/10。

        分数那条判据单独拆到 `test_prepush_score_absent_when_mostly_skipped`，
        因为它是已知上游缺陷的锁（见那里的说明）。
        """
        overall, gates = _latest_prepush_report()
        assert overall["gates_total"] == len(gates)
        assert overall.get("gates_passed") == sum(1 for g in gates if g.get("status") == "PASS")

    def test_prepush_score_absent_when_mostly_skipped(self) -> None:
        """不到一半的门禁跑过时，分数必须是 null（xp-gate #577 的锁）。

        ⚠️ 2026-10-26：原为 `@pytest.mark.xfail(strict=True)`，xp-gate 升到 **0.31.2** 后
        本用例转 XPASS ⇒ strict 判红，按该标记自身的要求「上游修好后必须移除标记，
        不要改断言换绿」已摘除。上游修法实测在 `hooks/lib/prepush-score.py`：

            if len(ran) * 2 <= total:
                return None, "%d of %d gates is too few to summarise" % (len(ran), total)

        正是 #577 报的"分母极小也要拒绝评分"。断言保持原样 —— 它现在是对上游
        既有行为的回归锁，上游若回退，本用例立刻重新判红。
        """
        overall, gates = _latest_prepush_report()
        assert_score_absent_when_mostly_skipped(overall, len(gates))


def assert_score_absent_when_mostly_skipped(overall: dict, gate_count: int) -> None:
    """不到一半的门禁跑过时，真实分数不可能存在 ⇒ 必须是 null。

    ⚠️ "跑过几道"用 `gate_count - gates_skipped` 算，**不再读 `effective_gates`**：
    那个键在 xp-gate 的 pre-push 报告里从来没出现过，`overall.get("effective_gates", 0)`
    恒为 0 ⇒ 这个守卫一直在要求"score 必须是 null"，只是旧报告恰好 score 为空没暴露。
    依赖一个不存在的字段的守卫，等于没有守卫。

    已知上游缺陷（xp-gate #577，0.31.1 仍在）：`_score()` 只守住"分母为零"，
    没守"分母极小"——11 道 SKIP + 1 道 PASS 会印出 `10.0/10`。本断言就是抓它的锁。
    """
    ran = gate_count - overall.get("gates_skipped", 0)
    if ran * 2 >= gate_count:
        return
    assert overall.get("score") is None, (
        f"不到一半的门禁跑过（{ran}/{gate_count}），真实分数不可能存在；"
        f"得到 {overall.get('score')!r}，应为 null（xp-gate #577）"
    )


def _latest_prepush_report() -> tuple[dict, list]:
    """读最近一份 pre-push 报告的 `(overall, gates)`；没有可用报告就 skip。"""
    reports = sorted(
        pathlib.Path(".xp-gate/reports/pre-push").glob("*.json"),
        key=lambda p: p.stat().st_mtime,
    )
    if not reports:
        pytest.skip("还没有 pre-push 报告")
    data = json.loads(reports[-1].read_text(encoding="utf-8"))
    overall = data.get("overall", {})
    if "gates_total" not in overall:
        pytest.skip("该报告早于本次修复")
    return overall, data.get("gates", [])
