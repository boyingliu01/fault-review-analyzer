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
  * **按"代"分派，不按版本号**：xp-gate 0.35+ 把门禁判定从单体 `pre-commit` 拆到
    `hooks/gate-entries/gate-N-entry.sh`。`pre-commit` 上那四处补丁的锚点在分片布局下
    已不存在，但**行为**由上游实现。因此 pre-commit 目标先做一次结构探测：门禁落在
    `gate-entries/` 就改为行为复验（`_absorbed_precommit_problems`），不再写文件；
    仍撞上单体布局时才走原来的打补丁路径。两条路径都必须"缺失即判红"。
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable

# Windows 中文环境的默认 stdio 编码是 cp936；本脚本会打印 ✅/❌/emoji，
# 不切 UTF-8 会在打印处 UnicodeEncodeError（与用哪个 shell 无关）。
for _std_stream in (sys.stdout, sys.stderr):
    _reconfigure = getattr(_std_stream, "reconfigure", None)
    if _reconfigure is not None:
        _reconfigure(encoding="utf-8", errors="replace")

DEFAULT_HOOKS_DIR = pathlib.Path.home() / ".config" / "xp-gate" / "hooks"

#: 装完之后必须还在的行为标记（`sync_xp_gate.py` 也用同一条复验）。
#:
#: ⚠️ 历史坑（两次踩过，都记在这里避免第三次）：
#:   1. 不要用泛化的 `"BLOCKED - Could not determine Python coverage percentage"`：
#:      `coverage-tool-fail-closed` 补丁插的消息里也含这句，会让本标记误判成
#:      "上游修复仍在"而静默通过（0.31.1 时期踩过）。
#:   2. 也不要钉死在**我们自己补丁**的文案 `"no .coverage / coverage report found"` 上：
#:      那条补丁在 0.31.2 已删除（上游 #570 自行修好），上游的措辞是
#:      `"❌ BLOCKED - Could not determine Python coverage percentage."` 后跟一行
#:      `"   No .coverage / coverage report was produced, so the ${COVERAGE_THRESHOLD…}% floor"`
#:      ⇒ 旧 marker 恒不命中，自校验把"上游修好了"报成"上游回退了"（0.31.2 升级时踩过）。
#: 现在钉在上游 #570 修复里那句**独有**的说明上：它同时包含"未产出报告"与"地板无法核验"
#: 两层语义，且不含 PATH 那条补丁的消息，不会被误命中。
GATE5_FAIL_CLOSED_MARKER = "No .coverage / coverage report was produced"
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

# ---------------------------------------------------------------------------
# 2026-10-26（xp-gate 0.31.2）：本文件原有两条覆盖率补丁已被上游修好，已删除。
#
#   1. `_COVERAGE_CANNOT_DETERMINE_*`（判不出覆盖率时 fail-closed，对应上游 #570）
#      → 0.31.2 的 coverage-total.sh 第 91-106 行已实现：
#        「#570: reaching here means the gate produced NO measurement. That is a FAILED
#          answer ... Warning and returning 0 made the gate fail-open」
#        并以 `return 1` 阻断，子集运行仍豁免。我们的 OLD 锚点已不存在，NEW 也不需要。
#
#   2. `_COVERAGE_MESSAGE_*`（阻断文案读真实阈值，不再写死 80）
#      → 0.31.2 的三处文案已全部改成 `${COVERAGE_THRESHOLD:-80}`
#        （第 84/87/104 行），我们的 NEW 就是上游现状，补丁退化为 no-op。
#
# 保留 `_COVERAGE_TOOL_GUARD_*`：**上游 0.31.2 仍未修** —— 第 59-62 行在
# `command -v coverage` 失败时依然只 echo 警告然后 `return 0`。缺工具 ≠ 判据不适用，
# 它同样让"删掉/遮蔽 coverage 工具"成为一条免检通道。这条继续由本仓补丁兜住，
# 上游修好后按上面的同样方式删除（构建/测试会转 XPASS 或 --check 报 already）。
# ---------------------------------------------------------------------------


def patch_coverage_tool_fail_closed(text: str) -> tuple[str, str]:
    """没有 `coverage` 命令时 fail-closed（上游 0.31.2 仍 fail-open）。"""
    if "coverage.py is not on PATH" in text:
        return text, "already"
    return _replace_exactly(text, _COVERAGE_TOOL_GUARD_OLD, _COVERAGE_TOOL_GUARD_NEW), "applied"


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

    ⚠️ 2026-10-26（xp-gate 0.31.2）：上游把评分整体抽到 `lib/prepush-score.py`，
    pre-push 里的 `'gates_total': 8,` 字面量与内联 `_score()` 都已不存在 ⇒ 本函数
    走下面第 2 个分支返回 "already"（**不是** bug：上游已从根上修掉，这正是本补丁
    想要的结果）。保留本补丁是因为：若上游回退到 0.30.x 形态，它能立刻重新生效。
    `_prepush_problems` 负责在"既不自算、也不调 scorer"时报红，兜住第三种形态。
    """
    if "'gates_total': len(_gates)" in text:
        return text, "already"
    if "'gates_total': 8," not in text:
        # 上游 0.31.1 曾改成 len(_gates)（上面那条），0.31.2 起改成 None + scorer。
        # 两种都不是"写死 8"的原始缺陷 ⇒ 无需打补丁。
        return text, "already"
    text = _replace_exactly(text, _GATES_OLD, _GATES_NEW)
    text = _replace_exactly(text, _OVERALL_OLD, _OVERALL_NEW)
    return _replace_exactly(text, _SCORE_HELPER_OLD, _SCORE_HELPER_NEW), "applied"


# ---------------------------------------------------------------------------
# check-alignment：判红必须给出理由（行为探针，不再是文件补丁）
# ---------------------------------------------------------------------------
#
# 历史：xp-gate 0.30.x 时 `lib/check-alignment-runner.cjs` 只打三行
# （Status/Score/Misaligned），判红的真正原因留在 report.errors 里从不输出。
# 本仓用 `patch_alignment_reasons` 往那个文件里插了一段打印。实测 0.40.0 已无该文件
# （上游仓库历史上也没有它 —— 包内旧副本去留无法追溯），它的注释当时写有
# "static grep stays readable, and pinned by check-alignment-cli"。继续按文件打补丁在
# 0.40.0 下**只会判红**（文件不存在 ⇒ exit 2），而行为其实仍然成立：CLI 走
# `bin/xp-gate.js::runAlignmentInProcess`，判非 PASS 时 exit 1 但**不打印** errors。
# 于是判据改为对行为探针：用一个不存在的 spec 直接调引擎，必须 BLOCKED、errors 里有
# "Specification file not found: <该路径>"。探针在临时目录里跑，不碰仓库格式。它断言
# 的是行为"理由能被拿到"，不是"哪份文件里插了哪段代码"。

ALIGN_ENGINE_TS = "lib/test-alignment.ts"
#: 探针直接调引擎（引擎在包内，全局安装没有 tsx 依赖 ⇒ 由 npx 按需提供的 tsx 加载器解析 .ts）。
#: 写成临时 `.mjs` 再交给 tsx，不走 `-e`：实测（2026-11-30）`npx tsx -e "<多行脚本>"` 在
#: Windows 上经 npx.CMD 转发时**静默 exit 0、零输出**，与 #57 记的 cmd 引号地狱同族。
ALIGN_PROBE_SCRIPT = """import { createRequire } from 'node:module';
// 路径以 JSON 字面量内联而非走环境变量：实测经 npx.CMD 转发时，环境变量里的 `%`
// 会被 cmd 二次展开（`fs.existsSync(undefined)` 只发一条 DEP0187 警告、静默 false）。
const engine = createRequire(import.meta.url)(${engine});
const report = engine.runFullAlignment({
  specPath: ${spec}, headCommit: 'probe',
});
const errors = Array.isArray(report.errors) ? report.errors : [];
const spec = ${spec};
process.stdout.write(JSON.stringify({
  status: report.alignment_status,
  readable: errors.some((e) => String(e).includes(spec)),
}));
"""


def _run_probe_script(
    npx: str, script_path: pathlib.Path
) -> subprocess.CompletedProcess[str] | str:
    """跑探针；返回进程结果，无法启动时返回问题描述。"""
    try:
        return subprocess.run(  # noqa: S603 - 固定命令
            [npx, "-y", "tsx", str(script_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"对齐引擎探针无法执行：{exc}"


def _alignment_probe_problems(engine_path: pathlib.Path, probe_dir: pathlib.Path) -> list[str]:
    """不可达 spec 必须 BLOCKED 且理由带路径（判红理由可读，issue #57 判据 3）。"""
    spec = probe_dir / "no-such-spec.yaml"
    npx = shutil.which("npx")
    if npx is None:
        return ["npx 不在 PATH：无法加载对齐引擎（tsx 由 npx 按需提供）"]
    script_path = probe_dir / "alignment-probe.mjs"
    script_path.write_text(
        ALIGN_PROBE_SCRIPT.replace("${engine}", json.dumps(str(engine_path))).replace(
            "${spec}", json.dumps(str(spec))
        ),
        encoding="utf-8",
    )
    proc = _run_probe_script(npx, script_path)
    if isinstance(proc, str):
        return [proc]
    try:
        probe = json.loads(proc.stdout)
    except ValueError:
        return [
            f"对齐引擎探针无 JSON 输出（rc={proc.returncode}）：{proc.stdout[-300:]!r} {proc.stderr[:1200]!r}"
        ]
    return _alignment_probe_failures(probe, str(spec))


def _alignment_probe_failures(probe: dict, spec: str) -> list[str]:
    problems = []
    if probe.get("status") != "BLOCKED":
        problems.append(f"不可达 spec 未被判 BLOCKED（实得 {probe.get('status')!r}）")
    if not probe.get("readable"):
        problems.append(f"判红理由里没有出现被拒绝的 spec 路径 {spec!r}（#57 静默失败复发）")
    return problems


def _alignment_problems(engine_path: pathlib.Path, probe_dir: pathlib.Path) -> list[str]:
    """runner 文件缺位不再是缺陷（0.40.0 起不存在）；引擎不可达才判红。

    报告落盘不再放在这里断言：实测 0.40.0 的 `runFullAlignment` 在 spec 解析失败时
    **提前 return、跳过 writeReport**，但 `xp-gate check-alignment` 的 CLI 契约照样是
    "给了 --output 就必须产出报告"（#57 判据 1）。CLI 自身拉不起来是上游缺陷（已报
    xp-gate#894），本仓不替它判红；这条落盘判据归 tests/test_gate_alignment_cli.py。
    """
    if not engine_path.is_file():
        return [f"npm 包内缺少 {ALIGN_ENGINE_TS}（对齐引擎被搬走？需人工复核本探针）"]
    return _alignment_probe_problems(engine_path, probe_dir)


PatchFn = Callable[[str], tuple[str, str]]
#: `None` = 该目标没有可打的文本补丁，判据是行为探针（目前只有 check-alignment）。
PATCHES: tuple[tuple[str, str, PatchFn | None], ...] = (
    ("gate5-render-defaults", "pre-commit", patch_gate5_render_defaults),
    ("partial-verdict", "pre-commit", patch_partial_verdict),
    ("publish-warn-counts", "pre-commit", patch_publish_warn_counts),
    ("degraded-arm", "pre-commit", patch_degraded_arm),
    ("coverage-tool-fail-closed", "coverage-total.sh", patch_coverage_tool_fail_closed),
    # 2026-10-26 删除两条（上游 0.31.2 已修，见 coverage 段顶部说明）：
    #   ("coverage-cannot-determine-fail-closed", …)  ← 上游 #570 已 fail-closed
    #   ("coverage-message-threshold", …)             ← 上游文案已读真实阈值
    # 它们的 --check 现在会报"锚点 0 处"→ 判红，而实际情况是**修好了、不需要补丁**。
    # 留着只会让每次升级都出现一条无法消除的红。
    ("banner-delimiter", "pre-push", patch_banner_delimiter),
    ("report-is-derived", "pre-push", patch_prepush_report_is_derived),
    # 0.40.0 起 check-alignment 不再有可打补丁的 runner 文件 ⇒ 改为行为探针（见上节）。
    ("alignment-reasons", ALIGN_ENGINE_TS, None),
)

#: 需要打补丁的目标文件 → 解析方式不同（钩子在 hooks_dir，对齐引擎在 npm 包内）。
#:
#: ⚠️ `coverage-total.sh` **不在**这里：它看起来"在 lib 下"，但 `pre-commit` 用
#: `AUDIT_SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"` 定位自己，
#: 再 source `${AUDIT_SCRIPT_DIR}/lib/coverage-total.sh` ⇒ 被加载的是
#: `hooks_dir/lib/coverage-total.sh`。npm 包里那份同名文件（字节数相同）只是安装源，
#: 改它等于改了个没人读的副本。归属见下面的 `_HOOKS_LIB_TARGETS`。
_TARGET_RELPATHS: dict[str, pathlib.Path] = {
    ALIGN_ENGINE_TS: pathlib.Path(ALIGN_ENGINE_TS),
}

#: 行为探针目标 → 探针实际读的那个文件（引擎），用于定位它的 npm 包根。
_PROBE_FILES: dict[str, str] = {ALIGN_ENGINE_TS: ALIGN_ENGINE_TS}

#: 住在 `hooks_dir/lib/` 下的目标（不是 npm 包内）。
_HOOKS_LIB_TARGETS = frozenset({"coverage-total.sh"})

#: xp-gate 0.35+ 的分片布局：每道门一个入口脚本，`pre-commit` 只剩调度。
#: 报告渲染在 gate-13，Gate 5 判定在 gate-5；pre-commit 那组补丁的行为都住在里面。
GATE_ENTRIES_DIRNAME = "gate-entries"
REPORT_ENTRY = "gate-13-entry.sh"
GATE5_ENTRY = "gate-5-entry.sh"
#: 0.41.x 把 verdict / 计数渲染搬进了共享 helpers，`gate-13-entry.sh` 只是调用方。
REPORT_HELPERS_RELPATH = pathlib.Path("lib") / "gate-body-helpers.sh"


def _gate_entries_dir(hooks_dir: pathlib.Path) -> pathlib.Path:
    return hooks_dir / GATE_ENTRIES_DIRNAME


def _counts_published(report: str) -> bool:
    return '"gatesWarned"' in report and '"gatesFailed"' in report


def _report_surface_text(entries: pathlib.Path) -> str:
    """报告渲染代码的当前落点文本：分片入口 + 共享 helpers。

    0.41.x 起 verdict/计数渲染在 `lib/gate-body-helpers.sh`，`gate-13-entry.sh`
    只剩调用。两处都读，判据不跟着上游搬家就整组误红。
    """
    parts: list[str] = []
    entry = entries / REPORT_ENTRY
    if entry.is_file():
        parts.append(entry.read_text(encoding="utf-8", errors="replace"))
    helpers = entries.parent / REPORT_HELPERS_RELPATH
    if helpers.is_file():
        parts.append(helpers.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(parts)


def _report_marker_problems(report: str) -> list[str]:
    """report 分片必须出现的标记；缺失/回退逐条记问题（顺序与原实现一致）。"""
    checks = [
        ('VERDICT="PARTIAL"' in report, "PARTIAL verdict 缺失（有门禁跳过时仍会宣称 PASS）"),
        (_G5_OLD not in report, "Gate 5 仍有渲染默认值为 PASS"),
        (_counts_published(report), "报告未发布 gatesWarned / gatesFailed 计数"),
        (
            "DEGRADED) DEGRADED_COUNT=" in report,
            "DEGRADED 没有独立成支（gatesDegraded 成了 WARN 的副本）",
        ),
    ]
    return [message for ok, message in checks if not ok]


def _gate5_guard_problems(gate5: str) -> list[str]:
    guarded_pass = re.search(
        r'if \[ -z "\$GATE_5_STATUS" \]; then\s*\n\s*GATE_5_STATUS="PASS"', gate5
    )
    if guarded_pass is not None:
        return []
    return ["Gate 5 的 PASS 赋值不在 `if [ -z ... ]` 守卫内（会覆盖 docs-only 的 SKIP）"]


def _absorbed_precommit_problems(hooks_dir: pathlib.Path) -> list[str] | None:
    """分片布局下复验上游是否已实现 pre-commit 那组修复。

    返回 None 表示"不是分片布局"（调用方回落到单体补丁路径）；返回列表表示
    布局适用，列表为空即行为齐备、列表非空即上游回退/改写需人工复核。

    这里**只断言行为**，不钉文本：上游将来把这些逻辑再挪一层时，判据应跟着
    读者的新位置走，而不是因为路径变了就整组判红（0.30.5 那次就是这么红的）。
    """
    entries = _gate_entries_dir(hooks_dir)
    if not entries.is_dir():
        return None
    missing = [p.name for p in (entries / REPORT_ENTRY, entries / GATE5_ENTRY) if not p.is_file()]
    if missing:
        return [f"{GATE_ENTRIES_DIRNAME}/ 下缺少 {', '.join(missing)}（上游换了布局？需人工复核）"]
    report = _report_surface_text(entries)
    gate5 = (entries / GATE5_ENTRY).read_text(encoding="utf-8", errors="replace")
    return _report_marker_problems(report) + _gate5_guard_problems(gate5)


#: 场景化 pre-push 的判据：汇总数字由 `lib/prepush-score.py` 从门禁列表算出。
_PREPUSH_SCORE_CHECKS: tuple[tuple[str, str], ...] = (
    ('"gates_total": total', "prepush-score.py 不再从门禁列表推导 gates_total"),
    (
        '"gates_passed": len(groups["passed"])',
        "prepush-score.py 不再从门禁列表推导 gates_passed",
    ),
    ("len(ran) * 2 <= total", "prepush-score.py 不再在过半门禁未跑时拒绝给分（#577）"),
)


def _prepush_scenario_problems(text: str) -> list[str]:
    """新布局下旧内联门禁体不该再出现（否则说明还在走老路径）。"""
    if "GATES_SKIPPED" in text or "tr ',' '\\n'" in text:
        return ["pre-push 仍是旧版内联门禁体（跳过清单/汇总仍在钩子内联）"]
    return []


def _prepush_score_problems(hooks_dir: pathlib.Path) -> list[str]:
    """场景化 pre-push 的汇总数字必须来自 scorer，而不是写死或无人填写。"""
    path = hooks_dir / "lib" / "prepush-score.py"
    if not path.is_file():
        return ["场景化 pre-push 缺少 lib/prepush-score.py（汇总数字无人计算）"]
    text = path.read_text(encoding="utf-8", errors="replace")
    return [msg for needle, msg in _PREPUSH_SCORE_CHECKS if needle not in text]


def _absorbed_prepush_problems(hooks_dir: pathlib.Path) -> list[str] | None:
    """pre-push 场景化布局（0.41.x S6）下复验行为是否齐备。

    返回 None 表示旧版内联布局，走补丁路径；返回列表表示布局适用。
    """
    hook = hooks_dir / "pre-push"
    if not hook.is_file():
        return None
    text = hook.read_text(encoding="utf-8", errors="replace")
    if "xp_gate_run_scenario_hook pre-push" not in text:
        return None
    return _prepush_scenario_problems(text) + _prepush_score_problems(hooks_dir)


def _layout_label(hook_name: str) -> str:
    """布局名用于输出措辞：pre-commit 分片、pre-push 场景化。"""
    if hook_name == "pre-commit":
        return f"{GATE_ENTRIES_DIRNAME}/ 分片布局"
    return "场景化布局"


def _report_absorbed(hook_path: pathlib.Path, problems: list[str]) -> int:
    """分片/场景化布局下的结论输出。--check / --apply 都只读，语义一致。"""
    hook_name = hook_path.name
    total = sum(1 for _, target, _fn in PATCHES if target == hook_name)
    layout = _layout_label(hook_name)
    if problems:
        print(f"❌ {hook_name}: {layout}下 {total} 处修复未全部成立：")
        for problem in problems:
            print(f"   - {problem}")
        print("   上游可能回退了某条修复：需人工复核，并把对应补丁重新加回 PATCHES。")
        return 1
    print(f"✅ {hook_name}: 上游 {layout}已实现本仓 {total} 处修复（行为复验通过），无需打补丁")
    return 0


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


def _report_numbers_are_derived(text: str) -> list[str]:
    """汇总数字是否"要么自算、要么交给 scorer"；不是则返回问题描述。

    拆成小函数是为了把 `_prepush_problems` 的 CCN 压到门禁阈值（≤5）以下：
    这里每个分支只回答一个问题，不再和横幅判据挤在一个函数里。
    """
    hardcoded = re.search(r"'gates_total':\s*\d+", text)
    if hardcoded:
        return [f"报告的 gates_total 仍是字面量：{hardcoded.group(0)!r}"]
    if "prepush-score.py" in text or "'gates_total': len(_gates)" in text:
        return []
    return [
        "报告既没自算 gates_total、也没调用 prepush-score.py ——"
        "汇总数字无人填写（上游改了汇总方式？需人工复核本校验）"
    ]


def _prepush_problems(text: str) -> list[str]:
    """pre-push 自校验：横幅分隔 + 汇总数字必须来自计算。

    2026-10-26（xp-gate 0.31.2）改判据：上游把评分逻辑抽到了独立模块
    `lib/prepush-score.py`，pre-push 里不再有 `'gates_total': len(_gates)` 这种
    内联字面量。原来按那个字面量判"真的算了"会**恒假** —— 上游越改越对，
    校验却说它错。现在改为检查**结构前提**：
      · 报告里 `'gates_total'` 不许是数字字面量（应为 None，交给 scorer 填）；
      · 且必须真的调用 scorer（prepush-score.py），否则那两个 None 就没人填。
    这样无论上游把 scorer 放哪，只要"要么自算、要么交给 scorer"成立就通过。
    """
    problems = [] if BANNER_SPLIT_MARKER in text else ["横幅仍按逗号切分"]
    problems += _report_numbers_are_derived(text)
    if "10.0/10' if" in text:
        problems.append("报告的 score 仍是二值三元表达式")
    return problems


def _coverage_total_problems(text: str) -> list[str]:
    """自校验：既确认本仓补丁在位，也确认上游那两处修复**没有回退**。

    2026-10-26（0.31.2）起分两类：
      · 本仓仍要打的补丁：`coverage` 命令缺失时 fail-closed（上游依旧 fail-open）。
      · 上游已修、本仓不再打补丁的两处（#570 判不出则阻断、文案读真实阈值）——
        这里**反向**检查它们还在。上游若回退，本函数照样报红，提醒重新评估是否
        需要把补丁加回来。这比"删掉检查"稳：删了就没人看着上游了。
    """
    problems = []
    if "coverage.py is not on PATH" not in text:
        problems.append("没有 coverage 命令时仍 fail-open")
    if GATE5_FAIL_CLOSED_MARKER not in text:
        problems.append(
            "上游 #570 的 fail-closed 不在了（判不出覆盖率时只警告）——"
            "上游回退？需把该补丁加回 PATCHES"
        )
    if COVERAGE_THRESHOLD_MARKER not in text:
        problems.append(
            "上游文案不再读 COVERAGE_THRESHOLD（写死 80）——上游回退？需把该补丁加回 PATCHES"
        )
    return problems


def verify(hook_name: str, hook_path: pathlib.Path) -> list[str]:
    """装完后自校验：失败返回问题列表（空 = 通过）。"""
    if hook_name == ALIGN_ENGINE_TS:
        # 该目标没有可写文件，判据看引擎行为而不是文件内容。
        with tempfile.TemporaryDirectory(prefix="align-probe-") as tmp:
            return _alignment_problems(hook_path, pathlib.Path(tmp))
    raw = hook_path.read_bytes()
    if b"\r\n" in raw:
        return ["文件含 CRLF（bash 无法解析，见上游 #546）"]
    text = raw.decode("utf-8")
    if hook_name == "pre-commit":
        return _precommit_problems(text)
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
        if target_hook != hook or fn is None:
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


def _report_probe(engine_path: pathlib.Path | None) -> int:
    if engine_path is None:
        print("❌ check-alignment 行为探针无法成立：未找到全局安装的 @boyingliu01/xp-gate 包")
        return 1
    problems = verify(ALIGN_ENGINE_TS, engine_path)
    if problems:
        print(f"❌ check-alignment 行为探针失败（{engine_path}）：")
        for problem in problems:
            print(f"   - {problem}")
        return 1
    print(
        f"✅ check-alignment 行为探针通过（{engine_path}）：不可达 spec ⇒ BLOCKED 且理由带被拒路径"
    )
    return 0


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
    """解析目标文件路径：钩子在 hooks_dir 下、lib 库在 hooks_dir/lib 下、引擎在 npm 包内。"""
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


def _probe_target(args: argparse.Namespace) -> pathlib.Path | None:
    """探针读的引擎文件完整路径；npm 包定位不到时返回 None（探针无法成立）。"""
    package_dir: pathlib.Path | None = args.package_dir or _npm_package_root()
    if package_dir is None:
        return None
    return package_dir / _PROBE_FILES[ALIGN_ENGINE_TS]


def _all_targets() -> list[str]:
    """需要处理的全部目标：两个钩子 + lib 下的覆盖库 + 对齐引擎（去重保序）。"""
    targets: list[str] = []
    for _patch_id, target, _fn in PATCHES:
        if target not in targets:
            targets.append(target)
    return targets


def _absorbed_for(hook: str, hook_path: pathlib.Path) -> list[str] | None:
    """分片/场景化布局的复验：pre-commit 与 pre-push；其它一律走补丁路径（None）。"""
    if hook == "pre-commit":
        return _absorbed_precommit_problems(hook_path.parent)
    if hook == "pre-push":
        return _absorbed_prepush_problems(hook_path.parent)
    return None


def _apply_and_report(
    args: argparse.Namespace, hook: str, hook_path: pathlib.Path, text: str
) -> int:
    result = _try_apply(text, hook)
    if result is None:
        return 1
    new_text, pending = result
    if args.check:
        return _check_mode(hook_path, hook, pending)
    _write_if_needed(hook_path, new_text, pending)
    _report_apply(hook_path, pending)
    return _report_verify(hook, hook_path)


def process_hook(args: argparse.Namespace, hook: str) -> int:
    """处理单个目标文件，返回退出码。"""
    if hook == ALIGN_ENGINE_TS:
        # 无文本补丁；--check / --apply 都只跑探针（判据一致，写入面为空）。
        return _report_probe(_probe_target(args))
    hook_path = _resolve_target(args, hook)
    absorbed = _absorbed_for(hook, hook_path)
    if absorbed is not None:
        return _report_absorbed(hook_path, absorbed)
    text, code = _load_hook(hook_path)
    if text is None:
        return code
    return _apply_and_report(args, hook, hook_path, text)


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
