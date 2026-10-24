#!/usr/bin/env python3
"""把 xp-gate 钩子体的修复以**可重放**的方式装回去。

为什么要有这个脚本：本会话反复验证到，`~/.config/xp-gate/hooks/` 下的手工改动会在
`xp-gate setup-global` / npm 升级 / `doctor --sync-hooks` 时被静默覆盖回原版 ——
钩子照常运行，只是不再包含修复。实测证据（2026-10-21）：
  * pre-commit 的 sha256 与 npm 包内文件**逐字节相同** ⇒ 之前所有手改已被抹掉；
  * 同一时刻 pre-push 与包内不同 ⇒ 抹掉是一次性 sync，不是周期任务。

所以修复不能只活在 `~/.config` 里：它必须能从仓库重放、可判假、且升级后有人跑。
本脚本就是那个重放入口，`tests/test_xp_gate_hook_contracts.py` 负责在修复缺失时判红。

用法：
    python scripts/patch_xp_gate_hooks.py --check    # 只读：缺哪处修复即 exit 1
    python scripts/patch_xp_gate_hooks.py --apply    # 幂等安装，末尾自校验

设计约束（都是踩过的坑）：
  * **字节级读写**：用 read_bytes/write_bytes。Python 在 Windows 上以文本模式写入会把
    `\\n` 变成 `\\r\\n`，而 CRLF 会让 200 KB 的 bash 钩子整体无法解析（上游 #546）。
  * **只做精确文本替换**：不打补丁 hunk、不按行号，避免上游微调后错位。
  * **每次替换都断言命中数**：命中 0 说明上游改写了该处（需人工复核），命中数与预期
    不符说明假设已不成立 —— 两种情况都必须停下来，不能"尽力而为"地继续。
"""

from __future__ import annotations

import argparse
import os
import pathlib
import sys
from collections.abc import Callable

DEFAULT_HOOKS_DIR = pathlib.Path.home() / ".config" / "xp-gate" / "hooks"

#: 装完之后必须还在的行为标记（`sync_xp_gate.py` 也用同一条复验）。
#:
#: ⚠️ 只匹配"没有 .coverage 数据"那条 fail-closed 消息。不要用泛化的
#: `"BLOCKED - Could not determine Python coverage percentage"`——`coverage-tool-fail-closed`
#: 补丁插的 `"coverage.py is not on PATH"` 消息里也含这句，用它当标记会让
#: `coverage-cannot-determine-fail-closed` 误判成 already 而静默跳过（实测踩过）。
GATE5_FAIL_CLOSED_MARKER = "no .coverage / coverage report found"
#: 修复后横幅按 `|` 切分的形态。
BANNER_SPLIT_MARKER = "tr '|' '\\n'"
#: 修复后覆盖率文案必须读阈值的形态（而非字面 80）。
COVERAGE_THRESHOLD_MARKER = "below ${COVERAGE_THRESHOLD"


class PatchError(RuntimeError):
    """上游已改写该处，补丁假设不再成立 —— 必须人工复核，不能静默跳过。"""


def _replace_exactly(text: str, old: str, new: str, *, expected: int = 1) -> str:
    """精确替换并断言命中数，命中数不符即抛错。"""
    found = text.count(old)
    if found != expected:
        raise PatchError(f"预期 {expected} 处锚点，实际 {found} 处（上游已改写该处，需人工复核）")
    return text.replace(old, new)


# ---------------------------------------------------------------------------
# pre-commit：Gate 5 渲染默认值
# ---------------------------------------------------------------------------

_G5_OLD = "${GATE_5_STATUS:-PASS}"
_G5_NEW = "${GATE_5_STATUS:-SKIP}"


def patch_gate5_render_defaults(text: str) -> tuple[str, str]:
    """Gate 5 的渲染默认值 `:-PASS` → `:-SKIP`。

    三处形态不同，必须按**变量引用**匹配、不能按带引号的整串：
        "status": "${GATE_5_STATUS:-PASS}"
        ...\\"status\\":\\"${GATE_5_STATUS:-PASS}\\"...   转义进 GATES_JSON 字符串
        ... "Gate 5: Tests + Coverage" "${GATE_5_STATUS:-PASS}"   printf 实参
    第一版只匹配带外层引号那种，漏掉转义形态、断言成"实际 2 处"。

    未赋值状态渲染成 PASS 是**默认方向错了**：docs-only 分支会显式写 SKIP，但任何
    走到这里而没赋值的新分支都会被静默美化成一个"通过"。
    """
    if _G5_OLD not in text:
        return text, "already"
    return _replace_exactly(text, _G5_OLD, _G5_NEW, expected=3), "applied"


# ---------------------------------------------------------------------------
# pre-commit：PARTIAL verdict
# ---------------------------------------------------------------------------

_VERDICT_ANCHOR = """  elif [ "$NONPASS_COUNT" -gt 0 ]; then
    if [ "$((NONPASS_COUNT - WARN_COUNT))" -gt 0 ]; then
      VERDICT="FAIL"     # at least one FAIL/BLOCK among the effective gates
    else
      VERDICT="WARN"     # all effective gates passed or warned; warns forbid PASS
    fi
  fi
"""

_VERDICT_PARTIAL = """  elif [ "$NONPASS_COUNT" -gt 0 ]; then
    if [ "$((NONPASS_COUNT - WARN_COUNT))" -gt 0 ]; then
      VERDICT="FAIL"     # at least one FAIL/BLOCK among the effective gates
    else
      VERDICT="WARN"     # all effective gates passed or warned; warns forbid PASS
    fi
  elif [ "$SKIP_COUNT" -gt 0 ]; then
    # PARTIAL: 没有任何失败，但有门禁没跑。
    #
    # SKIP 被排除在分母外，于是 effective pass rate 把"没跑"与"跑过"算成同一件事。
    # 实测只改一个 .md 的提交：12 道门跑了 3 道，全部通过，汇总却报
    # "10.0/10 | verdict: PASS"，整个代码质量半边从未执行。
    #
    # docs-only 提交跳过重门禁是设计行为（REQ-F2），所以这里绝不阻断 —— 降级
    # verdict 就是全部修复。它让 PASS 保持"该跑的都跑了且都过了"，而不是
    # "没人抱怨"。
    VERDICT="PARTIAL"
  fi
"""


def patch_partial_verdict(text: str) -> tuple[str, str]:
    """新增 PARTIAL verdict：有门禁跳过时不再宣称 PASS。"""
    if 'VERDICT="PARTIAL"' in text:
        return text, "already"
    return _replace_exactly(text, _VERDICT_ANCHOR, _VERDICT_PARTIAL), "applied"


# ---------------------------------------------------------------------------
# pre-commit：发布 WARN / FAIL 计数
# ---------------------------------------------------------------------------

_OVERALL_COUNTS_ANCHOR = """    "gatesEffective": $EFFECTIVE_TOTAL,
    "effectivePassRate": $EFFECTIVE_PASS_RATE_JSON,
"""

_OVERALL_COUNTS_NEW = """    "gatesEffective": $EFFECTIVE_TOTAL,
    "gatesWarned": $WARN_COUNT,
    "gatesFailed": $FAILED_COUNT,
    "failedGates": [$FAILED_JSON],
    "effectivePassRate": $EFFECTIVE_PASS_RATE_JSON,
"""

_DEGRADED_INIT_ANCHOR = "  local DEGRADED_COUNT=0\n"
_DEGRADED_INIT_NEW = '  local DEGRADED_COUNT=0\n  local FAILED_COUNT=0\n  local FAILED_JSON=""\n'

_FAIL_ARM_ANCHOR = "      *) NONPASS_COUNT=$((NONPASS_COUNT + 1)) ;;\n"
_FAIL_ARM_NEW = (
    "      FAIL|BLOCK) FAILED_COUNT=$((FAILED_COUNT + 1));"
    " NONPASS_COUNT=$((NONPASS_COUNT + 1));"
    ' FAILED_JSON="${FAILED_JSON:+$FAILED_JSON, }\\"gate${gate}\\"";;\n'
    "      *) NONPASS_COUNT=$((NONPASS_COUNT + 1));"
    " FAILED_COUNT=$((FAILED_COUNT + 1));"
    ' FAILED_JSON="${FAILED_JSON:+$FAILED_JSON, }\\"gate${gate}\\"";;\n'
)


def patch_publish_warn_counts(text: str) -> tuple[str, str]:
    """把 WARN / FAIL 计数写进报告。

    评分循环算了 WARN_COUNT 却没输出，于是 JSON 里 `verdict: WARN` 与
    `verdict: PARTIAL` 无法从数据上区分（一个是有门禁告警，一个是有门禁跳过）。
    """
    if '"gatesWarned"' in text:
        return text, "already"
    text = _replace_exactly(text, _OVERALL_COUNTS_ANCHOR, _OVERALL_COUNTS_NEW)
    text = _replace_exactly(text, _DEGRADED_INIT_ANCHOR, _DEGRADED_INIT_NEW)
    return _replace_exactly(text, _FAIL_ARM_ANCHOR, _FAIL_ARM_NEW), "applied"


# ---------------------------------------------------------------------------
# pre-commit：DEGRADED 独立成支
# ---------------------------------------------------------------------------

_WARN_ARM_OLD = (
    "      WARN) WARN_COUNT=$((WARN_COUNT + 1));"
    " NONPASS_COUNT=$((NONPASS_COUNT + 1));"
    " DEGRADED_COUNT=$((DEGRADED_COUNT + 1));"
    ' DEGRADED_JSON="${DEGRADED_JSON:+$DEGRADED_JSON, }\\"gate${gate}\\"";;\n'
)
_WARN_ARM_NEW = (
    "      WARN) WARN_COUNT=$((WARN_COUNT + 1));"
    " NONPASS_COUNT=$((NONPASS_COUNT + 1)) ;;\n"
    "      DEGRADED) DEGRADED_COUNT=$((DEGRADED_COUNT + 1));"
    " WARN_COUNT=$((WARN_COUNT + 1));"
    " NONPASS_COUNT=$((NONPASS_COUNT + 1));"
    ' DEGRADED_JSON="${DEGRADED_JSON:+$DEGRADED_JSON, }\\"gate${gate}\\"";;\n'
)


def patch_degraded_arm(text: str) -> tuple[str, str]:
    """DEGRADED 独立成一支，并从 WARN 的 DEGRADED 计数里剥离。

    修复前：`WARN)` 一支同时累加 DEGRADED_COUNT，而全仓没有任何门会产出 DEGRADED
    ⇒ `gatesDegraded` / `degradedGates` 永远只是 WARN 的副本，字段名在撒谎。
    """
    if "DEGRADED) DEGRADED_COUNT=" in text:
        return text, "already"
    return _replace_exactly(text, _WARN_ARM_OLD, _WARN_ARM_NEW), "applied"


# ---------------------------------------------------------------------------
# lib/coverage-total.sh：覆盖率 fail-closed + 文案读真实阈值
# ---------------------------------------------------------------------------
#
# xp-gate 0.31.1 把 Python 覆盖率判定从 `pre-commit` 抽到了
# `hooks/lib/coverage-total.sh`（上游 #523/#555）。旧补丁锚在 pre-commit 的内联块上，
# 上游抽取后锚点消失 ⇒ 本脚本报 PatchError。改为直接修那个库。

_COVERAGE_TOOL_GUARD_OLD = """  if ! command -v coverage &> /dev/null; then
    echo "⚠️  coverage.py not available, cannot enforce Python coverage threshold."
    return 0
  fi
"""

_COVERAGE_TOOL_GUARD_NEW = """  if ! command -v coverage &> /dev/null; then
    # FAIL CLOSED：没有覆盖率工具 = 判不出覆盖率 = 覆盖率检查失败。
    # 上游这里是 `return 0`（只警告），等于 `mv .coverage` 就能让门禁静默失效。
    # 本仓 tests/test_xp_gate_hook_contracts.py 断言这条行为；删掉会红。
    if [ "${PARTIAL_TEST_RUN:-false}" = "true" ]; then
      echo "⚠️  coverage.py not available (subset run) — not blocking."
      return 0
    fi
    echo "❌ BLOCKED - Could not determine Python coverage percentage: coverage.py is not on PATH, so the coverage floor cannot be verified."
    return 1
  fi
"""

_COVERAGE_CANNOT_DETERMINE_OLD = """  else
    echo "⚠️  Could not determine Python coverage percentage. Ensure pytest-cov or coverage.py data exists."
  fi
  return 0
"""

_COVERAGE_CANNOT_DETERMINE_NEW = """  else
    # FAIL CLOSED（上游 #570 仍未修）。读不到覆盖率是一次**失败的**覆盖率检查，
    # 不是一次宽容的检查。子集运行是唯一合法例外：它的全局百分比按定义无意义。
    if [ "${PARTIAL_TEST_RUN:-false}" = "true" ]; then
      echo "⚠️  Could not determine Python coverage percentage (subset run) — not blocking."
      return 0
    fi
    echo "❌ BLOCKED - Could not determine Python coverage percentage: no .coverage / coverage report found, so the ${COVERAGE_THRESHOLD:-80}% floor cannot be verified. Run the full suite with --cov, or delete stale artefacts and re-run."
    return 1
  fi
  return 0
"""

_COVERAGE_MESSAGE_OLD = """      echo "❌ BLOCKED - Python coverage ${COVERAGE_PERCENT}% below 80% threshold"
      return 1
    fi
    echo "Python coverage: ${COVERAGE_PERCENT}% ✅ (≥ 80%)"
"""

_COVERAGE_MESSAGE_NEW = """      echo "❌ BLOCKED - Python coverage ${COVERAGE_PERCENT}% below ${COVERAGE_THRESHOLD:-80}% threshold"
      return 1
    fi
    echo "Python coverage: ${COVERAGE_PERCENT}% ✅ (≥ ${COVERAGE_THRESHOLD:-80}%)"
"""


def patch_coverage_tool_fail_closed(text: str) -> tuple[str, str]:
    """没有 `coverage` 命令时 fail-closed（上游 fail-open）。"""
    if "coverage.py is not on PATH" in text:
        return text, "already"
    return _replace_exactly(text, _COVERAGE_TOOL_GUARD_OLD, _COVERAGE_TOOL_GUARD_NEW), "applied"


def patch_coverage_cannot_determine_fail_closed(text: str) -> tuple[str, str]:
    """判不出覆盖率时 fail-closed（上游 #570 仍未修，见本仓 issue 面板）。"""
    if GATE5_FAIL_CLOSED_MARKER in text:
        return text, "already"
    return (
        _replace_exactly(text, _COVERAGE_CANNOT_DETERMINE_OLD, _COVERAGE_CANNOT_DETERMINE_NEW),
        "applied",
    )


def patch_coverage_message_threshold(text: str) -> tuple[str, str]:
    """阻断/成功文案必须报**真实**阈值，不写字面 80（上游 #555 只修了判据没修文案）。

    实测（xp-gate 0.31.1）：`COVERAGE_THRESHOLD=95`、覆盖率 90% 时钩子打印
    `❌ BLOCKED - Python coverage 90% below 80% threshold`——判据对了，文案错了。
    一条说"你的 90% 低于 80%"的阻断消息会教人怀疑门禁，比含糊的更糟。
    """
    if COVERAGE_THRESHOLD_MARKER in text:
        return text, "already"
    return _replace_exactly(text, _COVERAGE_MESSAGE_OLD, _COVERAGE_MESSAGE_NEW), "applied"


# ---------------------------------------------------------------------------
# pre-push：横幅分隔符
# ---------------------------------------------------------------------------

_BANNER_OLD = """SKIPPED_DISPLAY=$(printf '%s' "${GATES_SKIPPED:-}" | sed 's/|$//' | sed 's/|/ , /g')
if [ -n "$SKIPPED_DISPLAY" ]; then
  echo "   ⚠️  NO BLOCKING FAILURES — but not every gate ran:"
  echo "$SKIPPED_DISPLAY" | tr ',' '\\n' | sed '/^[[:space:]]*$/d' | sed 's/^[[:space:]]*/     - /'
else
"""

_BANNER_NEW = """# `|` 是唯一分隔符。不要经过一个可能出现在载荷里的字符：上游 0.30.5 的 #557 修复
# 把 `|` 换成 ` , ` 再按 `,` 切，于是描述里的逗号会切出一条不存在的"门禁"。
SKIPPED_LIST=$(printf '%s' "${GATES_SKIPPED:-}" | tr '|' '\\n' | sed '/^[[:space:]]*$/d')
if [ -n "$SKIPPED_LIST" ]; then
  echo "   ⚠️  NO BLOCKING FAILURES — but not every gate ran:"
  printf '%s\\n' "$SKIPPED_LIST" | sed 's/^[[:space:]]*/     - /'
  echo "   (the checks above did not vet this push; see their lines above for why)"
else
"""


def patch_banner_delimiter(text: str) -> tuple[str, str]:
    """跳过清单按真实分隔符切，不要经由 `,` 中转。

    上游 0.30.5 已修掉 #557 那条无条件 "ALL CHECKS PASSED"，但实现是
    `sed 's/|/ , /g'` 再接 `tr ',' '\\n'` —— `,` 只是显示转换，却成了切分依据。
    实测：输入 `"...absent, parity NOT verified|M-python: SKIP|"` 被切成三条，其中
    `parity NOT verified` 是凭空多出的"门禁"。横幅的全部作用就是让人看清"哪些检查
    没跑"（#557），切错分隔符等于把它废掉。
    """
    if BANNER_SPLIT_MARKER in text:
        return text, "already"
    return _replace_exactly(text, _BANNER_OLD, _BANNER_NEW), "applied"


# ---------------------------------------------------------------------------
# pre-push：报告不许写死 gates_total / score
# ---------------------------------------------------------------------------

_OVERALL_OLD = """    'score': '10.0/10' if '$verdict' == 'PASS' else '0.0/10',
    'gates_passed': passed,
    'gates_total': 8,
"""

_OVERALL_NEW = """    # 报告里的三个汇总数字必须从 gates 列表**算**出来。
    #
    # 修复前实测：'gates_total' 写死 8，而下面列了 12 道门；'gates_passed' 被
    # 'passed = 1 if verdict == PASS else 0' 压成 0/1 二值；'score' 只在
    # 10.0/10 与 0.0/10 之间跳。于是任何"跑了一半就过"的局面都会印出一个
    # 对它所概括的门禁不携带任何信息的满分 —— 这正是 #557 要修的形态，只是
    # 换个字段又出现了一次。
    #
    # 现在三个数都从 _gates 推出来：SKIP 不进分母（没跑 ≠ 跑砸），分母为零时
    # score 记 None（"未测定"），绝不假造成 0.0。
    #
    # ⚠️ 本段在**未加引号的 heredoc** 里（python3 - <<PY），bash 会展开
    # 美元变量、反引号与美元圆括号。注释里也别用这两种写法，否则会被真执行。
    'score': _score(_gates),
    'gates_passed': sum(1 for _g in _gates if _g['status'] == 'PASS'),
    'gates_total': len(_gates),
    'gates_skipped': sum(1 for _g in _gates if _g['status'] == 'SKIP'),
"""

_GATES_OLD_HEAD = "  'gates': [\n"
_GATES_OLD_TAIL = "  ],\n  'warnings': [],\n"

_GATES_OLD = (
    _GATES_OLD_HEAD
    + """    {'id': 'MP', 'name': 'Gate-Script Mirror Parity', 'status': '${GATE_MP_STATUS:-SKIP}', 'details': {'duration_ms': '${MP_DURATION_MS:-0}'}},
    {'id': '10', 'name': 'Build Integrity', 'status': '${GATE_10_STATUS:-SKIP}', 'details': {}},
    {'id': 'M', 'name': 'Mutation Testing', 'status': '${GATE_M_STATUS:-SKIP}', 'details': _m_details},
    # #557 follow-up: this line read GATE_M_PYTHON_STATUS while the code assigns
    # GATE_M_PY_STATUS, so the field always fell back to its SKIP default -- the
    # "never write the real state" bug #557 set out to fix, still present for
    # this one gate. The skip reason now travels with it, so a retro reader can
    # tell "no Python here" from "timed out" from "mutmut missing".
    {'id': 'M-Python', 'name': 'Mutation Testing (Python)', 'status': '${GATE_M_PY_STATUS:-SKIP}', 'details': {'skip_reason': '${GATE_M_PY_SKIP_REASON:-}'}},
    {'id': 'M-Go', 'name': 'Mutation Testing (Go)', 'status': '${GATE_M_GO_STATUS:-SKIP}', 'details': {}},
    {'id': 'M-Java', 'name': 'Mutation Testing (Java)', 'status': '${GATE_M_JAVA_STATUS:-SKIP}', 'details': {}},
    {'id': 'M-Kotlin', 'name': 'Mutation Testing (Kotlin)', 'status': '${GATE_M_KOTLIN_STATUS:-SKIP}', 'details': {}},
    {'id': 'M2', 'name': 'Mock Density (WARNING only)', 'status': '${GATE_M2_STATUS:-SKIP}', 'details': {}},
    {'id': 'ML', 'name': 'Mock Layering', 'status': '${GATE_M3_STATUS:-SKIP}', 'details': {}},
    {'id': 'UI', 'name': 'UI Sprint Gates', 'status': '${GATE_UI_STATUS:-SKIP}', 'details': {}},
    {'id': 'MW', 'name': 'Code Walkthrough', 'status': '${GATE_DELPHI_STATUS:-SKIP}', 'details': {'remote': '$REMOTE', 'url': '$URL', 'skip_reason': '${GATE_DELPHI_SKIP_REASON:-}'}},
    {'id': 'S', 'name': 'Sprint Flow Enforcement', 'status': '${GATE_S_STATUS:-SKIP}', 'details': {}}
  ],
  'warnings': [],
"""
)

_GATES_NEW = """  # 先建成变量，汇总数字才有东西可算（JS 里 'gates': _gates 就是同一个列表）。
  # #557 follow-up: M-Python 那行曾读 GATE_M_PYTHON_STATUS 而代码赋的是
  # GATE_M_PY_STATUS，于是该字段永远落到 SKIP 默认值 —— 保留这条注释，别改回去。
  'gates': _gates,
  'warnings': [],
"""

_SCORE_HELPER_OLD = "report = {\n  'timestamp': '$timestamp',\n"
_SCORE_HELPER_NEW = """def _score(gates):
    \"\"\"按\"实际跑过的门\"算分数；一道都没跑时返回 None，而不是 0.0。

    返回 None 是刻意的：0.0/10 会被读成\"门禁全挂了\"（一次错误的主张），
    而事实是\"没测定\"。读者要靠 verdict / gates_skipped 去分辨这两种局面。
    \"\"\"
    ran = [g for g in gates if g['status'] != 'SKIP']
    if not ran:
        return None
    return '%.1f/10' % (10.0 * sum(1 for g in ran if g['status'] == 'PASS') / len(ran))


_m_details = {'skip_reason': '${GATE_M_SKIP_REASON:-}', 'duration_ms': '${M_DURATION_MS:-0}', 'mutation_score': '${M_SCORE:-}'}
if survivors_detail is not None:
    _m_details['survivors'] = json.dumps(survivors_detail, sort_keys=True)
_gates = [
  {'id': 'MP', 'name': 'Gate-Script Mirror Parity', 'status': '${GATE_MP_STATUS:-SKIP}', 'details': {'duration_ms': '${MP_DURATION_MS:-0}'}},
  {'id': '10', 'name': 'Build Integrity', 'status': '${GATE_10_STATUS:-SKIP}', 'details': {}},
  {'id': 'M', 'name': 'Mutation Testing', 'status': '${GATE_M_STATUS:-SKIP}', 'details': _m_details},
  {'id': 'M-Python', 'name': 'Mutation Testing (Python)', 'status': '${GATE_M_PY_STATUS:-SKIP}', 'details': {'skip_reason': '${GATE_M_PY_SKIP_REASON:-}'}},
  {'id': 'M-Go', 'name': 'Mutation Testing (Go)', 'status': '${GATE_M_GO_STATUS:-SKIP}', 'details': {}},
  {'id': 'M-Java', 'name': 'Mutation Testing (Java)', 'status': '${GATE_M_JAVA_STATUS:-SKIP}', 'details': {}},
  {'id': 'M-Kotlin', 'name': 'Mutation Testing (Kotlin)', 'status': '${GATE_M_KOTLIN_STATUS:-SKIP}', 'details': {}},
  {'id': 'M2', 'name': 'Mock Density (WARNING only)', 'status': '${GATE_M2_STATUS:-SKIP}', 'details': {}},
  {'id': 'ML', 'name': 'Mock Layering', 'status': '${GATE_M3_STATUS:-SKIP}', 'details': {}},
  {'id': 'UI', 'name': 'UI Sprint Gates', 'status': '${GATE_UI_STATUS:-SKIP}', 'details': {}},
  {'id': 'MW', 'name': 'Code Walkthrough', 'status': '${GATE_DELPHI_STATUS:-SKIP}', 'details': {'remote': '$REMOTE', 'url': '$URL', 'skip_reason': '${GATE_DELPHI_SKIP_REASON:-}'}},
  {'id': 'S', 'name': 'Sprint Flow Enforcement', 'status': '${GATE_S_STATUS:-SKIP}', 'details': {}}
]
report = {
  'timestamp': '$timestamp',
"""


def patch_prepush_report_is_derived(text: str) -> tuple[str, str]:
    """pre-push 报告的 gates_total / gates_passed / score 必须从 gates 列表算出来。

    修复前实测（读 0.30.5 的 pre-push 钩子）：

        'score': '10.0/10' if '$verdict' == 'PASS' else '0.0/10',
        'gates_passed': passed,          # passed = 1 if verdict == 'PASS' else 0
        'gates_total': 8,                # 而下面 literally 列了 12 道门

    三个数字都与它所概括的门禁无关：6 道门跑过全绿与 12 道门跑过全绿印出同一行；
    一篇文档提交（12 道里只跑 3 道、全绿）也会印 `10.0/10, 1/8`。
    """
    if "'gates_total': len(_gates)" in text:
        return text, "already"
    if "'gates_total': 8," not in text:
        return text, "already"
    text = _replace_exactly(text, _GATES_OLD, _GATES_NEW)
    text = _replace_exactly(text, _OVERALL_OLD, _OVERALL_NEW)
    return _replace_exactly(text, _SCORE_HELPER_OLD, _SCORE_HELPER_NEW), "applied"


# ---------------------------------------------------------------------------
# lib/check-alignment-runner.cjs：判红必须给出理由
# ---------------------------------------------------------------------------

_ALIGN_OLD = """  console.log('Misaligned:', report.misaligned_tests.length);
}"""

_ALIGN_NEW = """  console.log('Misaligned:', report.misaligned_tests.length);
}
// 判红必须给出理由。修复前实测输出只有三行：Status: BLOCKED / Score: 0 /
// Misaligned: 0 —— "被阻断"与"错位 0 条"自相矛盾，真正原因留在 report.errors
// 里从未打印。面对一条不可行动的红，标准处置是绕过它或删掉门禁，这正是在
// 制造"摆设检查"。上游 #57 修过同类问题，此处是它在 0.30.5 的复发。
if (!jsonMode && report.alignment_status !== 'PASS') {
  const _reasons = Array.isArray(report.errors) ? report.errors : [];
  if (_reasons.length > 0) {
    console.error('Reasons:');
    for (const _r of _reasons) console.error('  -', _r);
  } else {
    // 判红却没有任何 reason 是产出 report 那一侧的缺陷，明说而不是打空列表。
    console.error('Reasons: (none recorded — this is a bug: a non-PASS alignment');
    console.error('  verdict must carry at least one entry in report.errors)');
  }
}"""


def patch_alignment_reasons(text: str) -> tuple[str, str]:
    """`check-alignment` 判非 PASS 时打印 `report.errors`。"""
    if "report.alignment_status !== 'PASS'" in text:
        return text, "already"
    return _replace_exactly(text, _ALIGN_OLD, _ALIGN_NEW), "applied"


PatchFn = Callable[[str], tuple[str, str]]
PATCHES: tuple[tuple[str, str, PatchFn], ...] = (
    ("gate5-render-defaults", "pre-commit", patch_gate5_render_defaults),
    ("partial-verdict", "pre-commit", patch_partial_verdict),
    ("publish-warn-counts", "pre-commit", patch_publish_warn_counts),
    ("degraded-arm", "pre-commit", patch_degraded_arm),
    ("coverage-tool-fail-closed", "coverage-total.sh", patch_coverage_tool_fail_closed),
    (
        "coverage-cannot-determine-fail-closed",
        "coverage-total.sh",
        patch_coverage_cannot_determine_fail_closed,
    ),
    ("coverage-message-threshold", "coverage-total.sh", patch_coverage_message_threshold),
    ("banner-delimiter", "pre-push", patch_banner_delimiter),
    ("report-is-derived", "pre-push", patch_prepush_report_is_derived),
    ("alignment-reasons", "check-alignment-runner.cjs", patch_alignment_reasons),
)

#: 需要打补丁的目标文件 → 解析方式不同（钩子在 hooks_dir，cjs 在 npm 包内）。
#:
#: ⚠️ `coverage-total.sh` **不在**这里：它看起来"在 lib 下"，但 `pre-commit` 用
#: `AUDIT_SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"` 定位自己，
#: 再 source `${AUDIT_SCRIPT_DIR}/lib/coverage-total.sh` ⇒ 被加载的是
#: `hooks_dir/lib/coverage-total.sh`。npm 包里那份同名文件（字节数相同）只是安装源，
#: 改它等于改了个没人读的副本。归属见下面的 `_HOOKS_LIB_TARGETS`。
_TARGET_RELPATHS: dict[str, pathlib.Path] = {
    "check-alignment-runner.cjs": pathlib.Path("lib") / "check-alignment-runner.cjs",
}

#: 住在 `hooks_dir/lib/` 下的目标（不是 npm 包内）。
_HOOKS_LIB_TARGETS = frozenset({"coverage-total.sh"})


def _npm_package_root() -> pathlib.Path | None:
    """定位全局安装的 `@boyingliu01/xp-gate` 包根；找不到返回 None。

    `check-alignment` 的 runner 由 CLI 从**包内** `lib/` 加载，而不是
    `~/.config/xp-gate/lib/`（后者只放适配层），所以补丁必须打到包里。
    """
    candidates = [
        pathlib.Path(os.environ.get("APPDATA", "")) / "npm" / "node_modules",
        pathlib.Path.home() / ".npm-global" / "lib" / "node_modules",
        pathlib.Path("/usr/local/lib/node_modules"),
        pathlib.Path("/usr/lib/node_modules"),
    ]
    for base in candidates:
        root = base / "@boyingliu01" / "xp-gate"
        if root.is_dir():
            return root
    return None


# ---------------------------------------------------------------------------
# 自校验
# ---------------------------------------------------------------------------


def _precommit_problems(text: str) -> list[str]:
    # fail-closed 那条不在这里查了：xp-gate 0.31.1 起 Python 覆盖率判定搬到了
    # `lib/coverage-total.sh`，由 `_coverage_total_problems` 负责复验。
    problems = []
    if 'VERDICT="PARTIAL"' not in text:
        problems.append("PARTIAL verdict 缺失")
    if _G5_OLD in text:
        problems.append("Gate 5 仍有渲染默认值为 PASS")
    return problems


def _prepush_problems(text: str) -> list[str]:
    problems = []
    if BANNER_SPLIT_MARKER not in text:
        problems.append("横幅仍按逗号切分")
    if "'gates_total': len(_gates)" not in text:
        problems.append("报告的 gates_total 仍是字面量")
    if "10.0/10' if" in text:
        problems.append("报告的 score 仍是二值三元表达式")
    return problems


def _alignment_problems(text: str) -> list[str]:
    problems = []
    if "report.alignment_status !== 'PASS'" not in text:
        problems.append("判非 PASS 时仍未打印 report.errors")
    if "report.errors" not in text:
        problems.append("report.errors 从未被引用")
    return problems


def _coverage_total_problems(text: str) -> list[str]:
    problems = []
    if GATE5_FAIL_CLOSED_MARKER not in text:
        problems.append("判不出覆盖率时仍 fail-open（只警告不 return 1）")
    if "coverage.py is not on PATH" not in text:
        problems.append("没有 coverage 命令时仍 fail-open")
    if COVERAGE_THRESHOLD_MARKER not in text:
        problems.append("阻断/成功文案仍写死 80（未读 COVERAGE_THRESHOLD）")
    return problems


def verify(hook_name: str, hook_path: pathlib.Path) -> list[str]:
    """装完后自校验：失败返回问题列表（空 = 通过）。"""
    raw = hook_path.read_bytes()
    if b"\r\n" in raw:
        return ["文件含 CRLF（bash 无法解析，见上游 #546）"]
    text = raw.decode("utf-8")
    if hook_name == "pre-commit":
        return _precommit_problems(text)
    if hook_name == "check-alignment-runner.cjs":
        return _alignment_problems(text)
    if hook_name == "coverage-total.sh":
        return _coverage_total_problems(text)
    return _prepush_problems(text)


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


def _apply_patches(text: str, hook: str) -> tuple[str, list[str]]:
    """依次应用该钩子的全部补丁；返回 (新文本, 本次实际应用的补丁 id)。"""
    pending: list[str] = []
    for patch_id, target_hook, fn in PATCHES:
        if target_hook != hook:
            continue
        text, status = fn(text)
        if status != "already":
            pending.append(patch_id)
    return text, pending


def _load_hook(hook_path: pathlib.Path) -> tuple[str | None, int]:
    """读取钩子；失败返回 (None, 退出码)。"""
    if not hook_path.is_file():
        print(f"钩子不存在：{hook_path}（xp-gate 未安装？）")
        return None, 2
    raw = hook_path.read_bytes()
    if b"\r\n" in raw:
        print(f"❌ {hook_path} 含 CRLF，先规范化行尾再跑本脚本")
        return None, 2
    return raw.decode("utf-8"), 0


def _report_check(hook_path: pathlib.Path, pending: list[str], total: int) -> int:
    if not pending:
        print(f"✅ {hook_path} 的 {total} 处修复都在")
        return 0
    print(f"❌ {hook_path} 缺少 {len(pending)} 处修复：")
    for name in pending:
        print(f"   - {name}")
    print("\n修复动作：python scripts/patch_xp_gate_hooks.py --apply")
    return 1


def _report_apply(hook_path: pathlib.Path, pending: list[str]) -> None:
    if not pending:
        print(f"✅ 无需改动：{hook_path} 的修复已全部就位")
        return
    print(f"✅ {hook_path.name} 已应用 {len(pending)} 处修复：{', '.join(pending)}")


def _report_verify(hook_name: str, hook_path: pathlib.Path) -> int:
    problems = verify(hook_name, hook_path)
    if not problems:
        size = hook_path.stat().st_size
        if hook_name in _TARGET_RELPATHS or hook_name in _HOOKS_LIB_TARGETS:
            print(f"✅ {hook_path.name} 自校验通过（{size} 字节）")
        else:
            print(f"✅ {hook_path.name} 自校验通过（{size} 字节，无 CRLF）")
        return 0
    print(f"❌ {hook_path.name} 自校验失败：")
    for problem in problems:
        print(f"   - {problem}")
    return 1


def _write_if_needed(hook_path: pathlib.Path, new_text: str, pending: list[str]) -> None:
    """只在确有补丁要装时写盘，保证 --apply 幂等（内容不变）。"""
    if pending:
        hook_path.write_bytes(new_text.encode("utf-8"))


def _try_apply(text: str, hook: str) -> tuple[str, list[str]] | None:
    """应用补丁；上游已改写该处时打印原因并返回 None。"""
    try:
        return _apply_patches(text, hook)
    except PatchError as exc:
        print(f"❌ {hook}: {exc}")
        return None


def _check_mode(hook_path: pathlib.Path, hook: str, pending: list[str]) -> int:
    total = sum(1 for _, h, _fn in PATCHES if h == hook)
    return _report_check(hook_path, pending, total)


def _resolve_target(args: argparse.Namespace, target: str) -> pathlib.Path:
    """解析目标文件路径：钩子在 hooks_dir 下、lib 库在 hooks_dir/lib 下、cjs 在 npm 包内。"""
    hooks_dir: pathlib.Path = args.hooks_dir
    if target in _HOOKS_LIB_TARGETS:
        return hooks_dir / "lib" / target
    relpath = _TARGET_RELPATHS.get(target)
    if relpath is None:
        return hooks_dir / target
    package_dir: pathlib.Path | None = args.package_dir or _npm_package_root()
    if package_dir is None:
        return hooks_dir / relpath
    return package_dir / relpath


def _all_targets() -> list[str]:
    """需要处理的全部目标：两个钩子 + lib 下的 cjs（去重保序）。"""
    targets: list[str] = []
    for _patch_id, target, _fn in PATCHES:
        if target not in targets:
            targets.append(target)
    return targets


def process_hook(args: argparse.Namespace, hook: str) -> int:
    """处理单个目标文件，返回退出码。"""
    hook_path = _resolve_target(args, hook)
    text, code = _load_hook(hook_path)
    if text is None:
        return code
    result = _try_apply(text, hook)
    if result is None:
        return 1
    new_text, pending = result
    if args.check:
        return _check_mode(hook_path, hook, pending)
    _write_if_needed(hook_path, new_text, pending)
    _report_apply(hook_path, pending)
    return _report_verify(hook, hook_path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="只读：缺修复即 exit 1")
    mode.add_argument("--apply", action="store_true", help="幂等安装并自校验")
    parser.add_argument("--hooks-dir", type=pathlib.Path, default=DEFAULT_HOOKS_DIR)
    parser.add_argument(
        "--package-dir",
        type=pathlib.Path,
        default=None,
        help="全局安装的 xp-gate 包根（默认自动探测）；lib/ 下的文件打在这里",
    )
    parser.add_argument(
        "--hook",
        default="all",
        choices=["all", *_all_targets()],
        help="只处理某个目标（默认 all）",
    )
    args = parser.parse_args(argv)

    targets = _all_targets() if args.hook == "all" else [args.hook]
    exit_code = 0
    for hook in targets:
        exit_code = process_hook(args, hook) or exit_code
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
