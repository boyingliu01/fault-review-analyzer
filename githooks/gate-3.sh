# shellcheck shell=bash
# shellcheck disable=SC2034  # GATE_3_STATUS/GATE_3_REASON 由 source 它的 pre-commit 读取
# ============================================================================
# GATE 3: Cyclomatic Complexity Check
# Uses lizard - checks cyclomatic complexity of changed source files
#
# ⚠️ 契约：本文件被 pre-commit **source** 进同一个 bash 进程，有两个副作用变量
# 必须由本文件（或它 source 的 GATE_DIR 副本）写出来：
#   GATE_3_STATUS —— 门禁结论（PASS/SKIP/WARN/BLOCK）
#   GATE_3_REASON —— **为什么**是这个结论，被钩子的覆盖率矩阵（classify_coverage_reason）
#                    读走；缺了会一律落成 unknown，matrix 把"工具没装"与"真的检查过"
#                    混为一谈。
# 2026-10-20 实测：钩子（xp-gate 0.29.0）确实读 `GATE_3_REASON`，但**本仓库这份
# gate-3.sh 从来不写它** ⇒ 仓库层被选中执行时矩阵恒 unknown。现在补齐。
#
# 2026-11-18（issue #94）实测：本门禁在本仓**从未拦过任何提交**。
#   ① 计数从 lizard 的**表格**里找 "Warning cnt" 那一项，而汇总行以 `Total nloc`
#      开头、它只是行中间的列名；给显式文件参数时 lizard 连汇总块都不打印
#      ⇒ CC_WARNINGS 恒 0 ⇒ 恒 PASS（实测 CCN 20/22/14 的文件仍打 PASSED）。
#   ② 工具缺失（WARN）与输出不可解析（原实现压根没有这一档）也都读作"没超标"。
#   现改为读 lizard 的机器可读 `--csv`（列序稳定：NLOC,CCN,token,PARAM,...，
#   与版本/表格排版无关），并按 2026-11-18 裁定改为**真拦**：
#     - 有函数 CCN > 阈值 → BLOCK（exit 1）；
#     - lizard 不可用 / CSV 不可解析 → BLOCK（未知状态不读作干净）；
#     - "CSV 里没有行"分两种：输入确实没有函数（纯常量模块）→ SKIP；
#       用阳性探针证明 lizard 还能解析已知函数，探针也读不出 → BLOCK。
# ============================================================================

 2>&1 echo ""
 2>&1 echo "→ Gate 3: Cyclomatic complexity..."
GATE_3_START=$(gate_start_ms)
GATE_3_REASON=""
CC_WARNINGS=0
CCN_THRESHOLD=5

# lizard --csv 行判定：第 2 列是 CCN（列序 NLOC,CCN,token,PARAM,length,location,...）。
# 只认纯数字的 CCN 列，避免把表头/错误信息当成一行结果。
_gate3_has_rows() {
  printf '%s\n' "$1" | awk -F, '
    NF > 1 && $2 ~ /^[0-9]+$/ { found = 1 }
    END { exit(found ? 0 : 1) }'
}

# 读 $CC_FILES（一行一个路径），结果写回 CC_CSV；分批调用 lizard，避免变更文件
# 过多时命令行超长。任一批次失败都记 _gate3_scan_failed=1（失败不能读作"没有超标
# 函数"）。⚠️ 不能写成 `printf | 函数` 或 `CC_CSV=$(函数)`：管道两侧与命令替换各在
# 子 shell 里跑，_gate3_scan_failed 的赋值会丢，失败又被读成"输入没有函数"。
_gate3_lizard_csv() {
  local -a batch=()
  local f out
  while IFS= read -r f; do
    [ -n "$f" ] || continue
    batch+=("$f")
    if [ "${#batch[@]}" -ge 40 ]; then
      out=$("$LIZARD_PATH" --csv "${batch[@]}" 2>/dev/null) || _gate3_scan_failed=1
      CC_CSV+="$out"$'\n'
      batch=()
    fi
  done <<< "$CC_FILES"
  if [ "${#batch[@]}" -gt 0 ]; then
    out=$("$LIZARD_PATH" --csv "${batch[@]}" 2>/dev/null) || _gate3_scan_failed=1
    CC_CSV+="$out"$'\n'
  fi
}

# 阳性探针：lizard 能解析这个已知含函数的文件吗？读到整条流再下结论
# （提前 exit 会让 printf 撞上已关闭的管道，在 pipefail 下报 SIGPIPE）。
_gate3_probe_rows() {
  local dir file
  dir=$(mktemp -d 2>/dev/null || echo "${TMPDIR:-/tmp}")
  file="$dir/xp-gate-lizard-probe.py"
  if ! printf 'def _xp_gate_probe(x):\n    if x:\n        return 1\n    return 0\n' > "$file" 2>/dev/null; then
    echo 0
    return 0
  fi
  "$LIZARD_PATH" --csv "$file" 2>/dev/null | awk -F, '
    NF > 1 && $2 ~ /^[0-9]+$/ { c++ }
    END { print c + 0 }'
  rm -rf "$dir" 2>/dev/null || true
}

_gate3_report_over() {
  printf '%s\n' "$CC_CSV" | awk -F, -v t="$CCN_THRESHOLD" '
    NF > 1 && $2 ~ /^[0-9]+$/ && $2 + 0 > t + 0 {
      file = $7; name = $8
      gsub(/^"|"$/, "", file); gsub(/^"|"$/, "", name)
      printf "   CCN %2d  %s :: %s\n", $2, file, name
    }'
}

if [ "$PROJECT_LANG" = "documentation-only" ]; then
  echo "⏭️  SKIPPED - Complexity (documentation project)."
  GATE_3_STATUS="SKIP"
  GATE_3_REASON="documentation_project"

elif [ "$PROJECT_LANG" = "powershell" ]; then
  echo "ℹ️  No PowerShell Clean Code / SOLID tool available"
  echo "⏭️  SKIPPED - Complexity (no PowerShell tool)"
  GATE_3_STATUS="SKIP"
  GATE_3_REASON="no_powershell_tool"

else
  CC_FILES=$(echo "$CHANGED_FILES" | grep -E '\.(ts|tsx|js|jsx|py|go|java|swift|cpp|c|hpp|h|m|mm|kt)$' || true)

  if [ -z "$CC_FILES" ]; then
    echo "⏭️  SKIPPED - Complexity (no source files to check)."
    GATE_3_STATUS="SKIP"
    GATE_3_REASON="no_source_files_changed"

  else
    LIZARD_PATH=""
    if command -v lizard > /dev/null 2>&1; then
      LIZARD_PATH=$(command -v lizard)
    elif [ -x "$HOME/.local/bin/lizard" ]; then
      LIZARD_PATH="$HOME/.local/bin/lizard"
    fi

    if [ -z "$LIZARD_PATH" ]; then
      echo "❌ BLOCKED - lizard not available, complexity check not performed."
      echo "   Install with: pip install -e \".[dev]\"  (declared in pyproject: lizard==1.21.3)"
      GATE_3_STATUS="BLOCK"
      GATE_3_REASON="tool_not_installed"
      exit 1
    fi

    echo "Checking complexity for source files..."
    _gate3_scan_failed=0
    CC_CSV=""
    _gate3_lizard_csv
    CC_WARNINGS=$(printf '%s\n' "$CC_CSV" | awk -F, -v t="$CCN_THRESHOLD" '
      NF > 1 && $2 ~ /^[0-9]+$/ && $2 + 0 > t + 0 { c++ }
      END { print c + 0 }')

    if [ "$_gate3_scan_failed" -ne 0 ] || ! _gate3_has_rows "$CC_CSV"; then
      if [ "$_gate3_scan_failed" -eq 0 ] && [ "$(_gate3_probe_rows)" -gt 0 ]; then
        echo "⏭️  SKIPPED - Complexity: the changed source files define no functions."
        GATE_3_STATUS="SKIP"
        GATE_3_REASON="no_functions_in_input"
      else
        echo "❌ BLOCKED - lizard produced no parsable results; complexity not verified."
        echo "   Fix the tool/input rather than committing an unchecked change."
        GATE_3_STATUS="BLOCK"
        GATE_3_REASON="lizard_output_unparsable"
        exit 1
      fi

    elif [ "$CC_WARNINGS" -gt 0 ]; then
      _gate3_report_over
      echo ""
      echo "❌ BLOCKED - $CC_WARNINGS functions with CCN > $CCN_THRESHOLD found."
      echo "Refactor high-complexity functions to keep below $CCN_THRESHOLD complexity."
      GATE_3_STATUS="BLOCK"
      GATE_3_REASON="ccn_over_threshold"
      exit 1

    else
      echo "✅ PASSED - All functions within complexity threshold ($CCN_THRESHOLD)."
      GATE_3_STATUS="PASS"
    fi
  fi
fi
record_gate_audit "gate-3" "complexity" "$GATE_3_STATUS" "${CC_WARNINGS:-0}" "$GATE_3_START"
