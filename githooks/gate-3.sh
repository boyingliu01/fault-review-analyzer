# shellcheck shell=bash
# shellcheck disable=SC2034  # GATE_3_STATUS/GATE_3_REASON 由 source 它的 pre-commit 读取
# ============================================================================
# GATE 3: Cyclomatic Complexity Check
# Uses lizard - checks cyclomatic complexity of changed source files
#
# ⚠️ 契约：本文件被 pre-commit **source** 进同一个 bash 进程，有两个副作用变量
# 必须由本文件（或它 source 的 GATE_DIR 副本）写出来：
#   GATE_3_STATUS —— 门禁结论（PASS/SKIP/WARN/FAIL）
#   GATE_3_REASON —— **为什么**是这个结论，被钩子的覆盖率矩阵（classify_coverage_reason）
#                    读走；缺了会一律落成 unknown，matrix 把"工具没装"与"真的检查过"
#                    混为一谈。
# 2026-10-20 实测：钩子（xp-gate 0.29.0）确实读 `GATE_3_REASON`，但**本仓库这份
# gate-3.sh 从来不写它** ⇒ 仓库层被选中执行时矩阵恒 unknown。现在补齐。
# ============================================================================

 2>&1 echo ""
 2>&1 echo "→ Gate 3: Cyclomatic complexity..."
GATE_3_START=$(gate_start_ms)
GATE_3_REASON=""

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
  CCN_THRESHOLD=5
  
  # Check lizard availability
  LIZARD_CMD=""
  if command -v lizard > /dev/null 2>&1; then
    LIZARD_CMD=lizard
  elif [ -f ~/.local/bin/lizard ]; then
    LIZARD_CMD=~/.local/bin/lizard
  fi
  
  if [ -n "$LIZARD_CMD" ]; then
    LIZARD_PATH=$(eval echo "$LIZARD_CMD")
    
    # Get changed source files for complexity check (includes test files)
    CC_FILES=$(echo "$CHANGED_FILES" | grep -E '\.(ts|tsx|js|jsx|py|go|java|swift|cpp|c|hpp|h|m|mm|kt)$' || true)
    
    if [ -n "$CC_FILES" ]; then
      echo "Checking complexity for source files..."
      
      # Run lizard with CCN threshold
      CC_OUTPUT=$($LIZARD_PATH -C $CCN_THRESHOLD $CC_FILES 2>&1 || true)
      
      # Parse warning count from the summary table: "Warning cnt   8"
      # Use anchored grep to avoid matching lizard table headers (e.g. "Rt" column)
      CC_WARNINGS=$(echo "$CC_OUTPUT" | grep "^Warning cnt" | awk '{print $NF}' | tr -d '[:space:]' | sed 's/[^0-9]//g' || true)
      CC_WARNINGS=${CC_WARNINGS:-0}
      
      if [ "$CC_WARNINGS" -gt 0 ]; then
        echo "$CC_OUTPUT"
        echo ""
        echo "❌ BLOCKED - $CC_WARNINGS functions with CCN > $CCN_THRESHOLD found."
        echo "Refactor high-complexity functions to keep below $CCN_THRESHOLD complexity."
        exit 1
      else
        echo "✅ PASSED - All functions within complexity threshold ($CCN_THRESHOLD)."
        GATE_3_STATUS="PASS"
      fi
    else
      echo "⏭️  SKIPPED - Complexity (no source files to check)."
      GATE_3_STATUS="SKIP"
      GATE_3_REASON="no_source_files_changed"
    fi
  else
    echo "⚠️  WARN - lizard not installed, complexity check not performed"
    echo "   Install with: pip install --user lizard"
    echo "   Gate 3: Complexity check (WARN, tool not available)"
    GATE_3_STATUS="WARN"
    GATE_3_REASON="tool_not_installed"
  fi
fi
record_gate_audit "gate-3" "complexity" "$GATE_3_STATUS" "${CC_WARNINGS:-0}" "$GATE_3_START"
