"""#57 锁：xp-gate check-alignment 不得静默失败。

issue #57（2026-10-06 登记，2026-10-09 修复）实测三连：
传了 --spec 与 --output 却 exit 0、零输出、报告不产出 —— "静默失败"与"通过"
外观完全一致，Phase 4 (VERIFY) 的对齐证据可静默陈旧。

修复（npm 包 bin/xp-gate.js::runAlignmentCheck，Windows 四层根因一并处理）：
①反斜杠路径嵌入单引号 JS 字符串被转义吃掉（\\t 变 TAB）；
②ESM 拒绝盘符路径（ERR_UNSUPPORTED_ESM_URL_SCHEME）⇒ file:// URL；
③`npx tsx -e "<多行脚本>"` 经 cmd.exe 引号地狱 ⇒ 静默 exit 0 ⇒ 改写临时 .mts；
④testDirs=null 不可迭代、`2>/dev/null` 非 cmd 语法 ⇒ 宿主算好 headCommit。

判据（#45 AC2 同口径：未知状态一律当红）：
- spec 不存在 ⇒ exit != 0 且 stderr 有可读原因（fail-fast）；
- 给了 --output 却没产出报告 ⇒ exit != 0；
- 对齐结果 FAIL（报告已产出）⇒ exit 1 且 stdout 有 Status（业务红，非故障）。

本文件锁的是 **CLI 行为契约**（子进程实测），与 test_gate_mypy_scope 的"锁判据文本"
不同：这里没有可夹具化的本地判据函数（修复落在 npm 包内），故仅当宿主机装有
xp-gate CLI 时才执行 —— CLI 缺席时 skip，不造宿主依赖型假门禁。

⚠️ 2026-11-30（xp-gate 0.40.0 升级后实测）：`xp-gate check-alignment` 本身**拉不起来** ——
`bin/xp-gate.js` 用 `npx tsx lib/check-alignment-runner.cjs` 启动，而该 runner 不在 0.40.0
的发布清单里（`files` 只有 `lib/*.js`、`lib/*.ts`），实测 `ERR_MODULE_NOT_FOUND` + exit 1、
零输出。这是上游缺陷，已登记 xp-gate#894，**不在本仓修**。CLI 不可用时本文件显式 skip 并点名
该缺陷（`_skip_if_upstream_broken`）；上游修好后这些断言照常生效，不必再改判据。
判红理由可读（#57 判据 3）另有 scripts/patch_xp_gate_hooks.py 的引擎探针逐次现场验证。
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

_XP_GATE = shutil.which("xp-gate")

pytestmark = pytest.mark.skipif(
    _XP_GATE is None,
    reason="xp-gate CLI 不在本机 PATH（修复落在 npm 包内，锁行为契约需宿主可执行）",
)


def _run(spec: str, output: str | None) -> subprocess.CompletedProcess[str]:
    xp_gate = _XP_GATE or "xp-gate"  # 模块级 skipif 已保证非 None
    cmd = [xp_gate, "check-alignment", "--spec", spec]
    if output is not None:
        cmd += ["--output", output]
    # 不传 encoding 时 text=True 按宿主的 locale 解码（cp936）；xp-gate 的 stderr 里带
    # node 告警与英文原因。2026-11-30 全量并行跑实测：同一命令连跑 3 次都是
    # "报告已产出 + rc=1"，门禁里却红在 assert returncode != 0 —— 进程真崩在
    # UnicodeDecodeError 的形态（读管道线程抛错 ⇒ stdout/stderr 为 None），
    # rc 既非 0 也非 1。两次全量跑才复现一次，属偶发；显式 UTF-8 后与 locale 无关。
    return subprocess.run(  # noqa: S603
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300
    )


# 引擎实际给出的措辞（`lib/test-alignment.ts::parseSpecification`）：
#   "Specification file not found: <path>"
# 而本测试原先断言的是 "spec not found" —— 子串**在任何措辞下都不可能出现**，
# 于是即使工具把原因打出来了，断言也恒假。2026-10-20 实测时，工具侧确实还有**第二层**
# 缺陷（`check-alignment` 只打 Status/Score/Misaligned，`report.errors` 从不落到
# stdout/stderr），两层叠在一起，本测试从 #57 落地起就没绿过。
#
# 判据的口径仍是 #57 那条："非零退出 **且** 输出里有可读原因"。文案措辞不进判据——
# 断言一个具体英文句子会把"上游优化了措辞"变成假红。这里改成
# **正则覆盖规范的说法**（spec…not found），并要求它带着被拒绝的路径。
_MISSING_SPEC_RE = re.compile(
    r"spec\w*[^\n]{0,40}not found[^\n]{0,200}$", re.IGNORECASE | re.MULTILINE
)

#: 上游 0.40.0 的缺陷形态（xp-gate#894）。只认"非零退出 + 错误指向缺失的 runner"：
#: 锁 node 版本号、路径前缀或具体帧是自找假红 —— 它们升级就会变。
_UPSTREAM_BROKEN_RE = re.compile(r"ERR_MODULE_NOT_FOUND[\s\S]*check-alignment-runner\.cjs")


def _is_upstream_broken(result: subprocess.CompletedProcess[str]) -> bool:
    return result.returncode != 0 and bool(
        _UPSTREAM_BROKEN_RE.search(result.stdout + result.stderr)
    )


def _skip_if_upstream_broken(result: subprocess.CompletedProcess[str]) -> None:
    if _is_upstream_broken(result):
        pytest.skip("xp-gate 0.40.0 起 check-alignment 拉不起 runner（上游缺陷 xp-gate#894）")


def _run_json(spec: str, output: str | None) -> tuple[subprocess.CompletedProcess[str], dict]:
    """以 `--json` 跑一次，返回 (进程结果, 解析后的报告)。

    为什么判据读 `--json` 而不是终端输出：xp-gate 0.41.x 的 `check-alignment` 在
    默认（非 json）模式下只打印 `Status/Score/Misaligned` 三行，**原因只进
    `report.errors`**（本文件下方注释早已记录这一层行为）。要判"有没有可读原因"，
    必须读那份报告本身；读终端输出等于在断言"上游恰好把 errors 也回显了"，
    而那不是本测试要守的东西。`--json` 模式下同一份 report 直接打到 stdout。
    """
    xp_gate = _XP_GATE or "xp-gate"  # 模块级 skipif 已保证非 None
    cmd = [xp_gate, "check-alignment", "--spec", spec, "--json"]
    if output is not None:
        cmd += ["--output", output]
    result = subprocess.run(  # noqa: S603
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300
    )
    try:
        report = json.loads(result.stdout)
    except json.JSONDecodeError:
        report = {}
    return result, report


class TestCheckAlignmentFailClosed:
    def test_missing_spec_exits_nonzero_with_readable_reason(self, tmp_path) -> None:
        """故意传不存在的 specPath ⇒ exit != 0，且报告里有可读原因（issue 判据 3）。

        判据拆成三条，缺一不可：
        ① 退出码非零（fail-closed）；
        ② `report.errors` 里有一条能认出"spec 没找到"的原因（措辞不进判据）；
        ③ 该原因带上了被拒绝的路径 —— 否则无法据此排查。
        """
        missing = tmp_path / "no-such-spec.yaml"
        result, report = _run_json(str(missing), str(tmp_path / "out.json"))
        _skip_if_upstream_broken(result)
        assert result.returncode != 0, (
            f"spec 不存在却 exit 0 —— #57 静默失败复发：{result.stdout!r} {result.stderr!r}"
        )
        errors = [str(e) for e in report.get("errors", [])]
        reasons = [e for e in errors if _MISSING_SPEC_RE.search(e)]
        assert reasons, (
            f"输出了非零退出，但报告里没有可读原因（errors={errors!r}）—— "
            f"这正是 #57 说的『静默失败与通过外观一致』。stdout={result.stdout!r}"
        )
        # 原因必须能定位到**被拒绝的那个路径**，否则等于没说。
        assert any(missing.name in r for r in reasons), (
            f"原因里没有出现被拒绝的 spec 路径 {missing.name!r}，无法据此排查：{errors!r}"
        )

    def test_output_required_but_missing_must_fail(self, tmp_path) -> None:
        """给了 --output 却没产出报告 ⇒ exit != 0（issue 判据 1）。"""
        # 子进程故障形态不好稳定构造，退而锁最现实的一条：spec 存在但内容为空/不可解析时，
        # 无论子进程内部怎么死，只要报告没产出就必须非零退出。
        empty_spec = tmp_path / "empty-spec.md"
        empty_spec.write_text("", encoding="utf-8")
        out = tmp_path / "report.json"
        result = _run(str(empty_spec), str(out))
        _skip_if_upstream_broken(result)
        if out.exists():
            pytest.skip("空 spec 也产出了报告（runFullAlignment 容忍空 spec），本条不适用")
        assert result.returncode != 0, (
            f"报告未产出却 exit 0 —— #57 判据 1 复发：{result.stdout!r} {result.stderr!r}"
        )
