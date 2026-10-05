#!/usr/bin/env bash
# sprint-gate.sh — Sprint Flow Enforcement Gate
# Validates sprint state consistency before push.
#
# Usage:
#   bash sprint-gate.sh --pre-push
#
# Exit codes:
#   0 — PASS (sprint state is consistent or no sprint active)
#   1 — BLOCK (sprint state inconsistency detected)

set -euo pipefail

PROJECT_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || echo ".")"
SPRINT_STATE_FILE="$PROJECT_ROOT/.sprint-state/sprint-state.json"
CURRENT_BRANCH="$(git rev-parse --abbrev-ref HEAD)"

# Cross-platform Python: actually run --version to detect Windows Store stubs
# `command -v python3` succeeds on Windows but points to a Store stub (exit 49)
PYTHON=""
for candidate in python3 python; do
  if "$candidate" --version >/dev/null 2>&1; then
    PYTHON="$candidate"
    break
  fi
done

if [ -z "$PYTHON" ]; then
  echo "❌ Gate MS: working python/python3 not found in PATH."
  exit 1
fi

# ── Parse arguments ──
MODE=""
for arg in "$@"; do
  case "$arg" in
    --pre-push) MODE="pre-push" ;;
  esac
done

if [ -z "$MODE" ]; then
  echo "Usage: sprint-gate.sh --pre-push"
  exit 1
fi

# ── If no sprint state file, pass (no active sprint) ──
if [ ! -f "$SPRINT_STATE_FILE" ]; then
  echo "✅ Gate MS: No active sprint. PASS."
  exit 0
fi

# ── Validate JSON is parseable ──
if ! "$PYTHON" -c "import json, sys; json.load(open(sys.argv[1]))" "$SPRINT_STATE_FILE" 2>/dev/null; then
  echo "❌ Gate MS: sprint-state.json is invalid JSON."
  exit 1
fi

# ── Extract sprint state fields ──
SPRINT_BRANCH=$("$PYTHON" -c "
import json, sys
d = json.load(open(sys.argv[1]))
print(d.get('isolation', {}).get('branch', ''))
" "$SPRINT_STATE_FILE")

SPRINT_STATUS=$("$PYTHON" -c "
import json, sys
d = json.load(open(sys.argv[1]))
print(d.get('status', ''))
" "$SPRINT_STATE_FILE")

SPRINT_PHASE=$("$PYTHON" -c "
import json, sys
d = json.load(open(sys.argv[1]))
print(d.get('phase', 0))
" "$SPRINT_STATE_FILE")

# Legacy state files (pre-merged-field) default to false and fall through to
# the normal checks; a present but non-boolean value is rejected (fail-closed).
if ! SPRINT_MERGED=$("$PYTHON" -c "
import json, sys
d = json.load(open(sys.argv[1]))
isolation = d.get('isolation', {})
if 'merged' not in isolation:
    print('false')
    raise SystemExit(0)
merged = isolation['merged']
if not isinstance(merged, bool):
    raise SystemExit(1)
print('true' if merged else 'false')
" "$SPRINT_STATE_FILE"); then
  echo "❌ Gate MS: isolation.merged in sprint-state.json must be a JSON boolean (true/false)."
  echo "   Fix .sprint-state/sprint-state.json before pushing."
  exit 1
fi

PHASE_HISTORY_COUNT=$("$PYTHON" -c "
import json, sys
d = json.load(open(sys.argv[1]))
phases = d.get('phase_history', [])
completed = [p for p in phases if p.get('status') == 'completed']
print(len(completed))
" "$SPRINT_STATE_FILE")

# ── Pre-push checks ──
if [ "$MODE" = "pre-push" ]; then
  if [ "$SPRINT_MERGED" = "true" ]; then
    echo "✅ Gate MS: No active sprint; completed sprint is already merged. PASS."
    exit 0
  fi

  ERRORS=0

  # Check 1: Branch must match sprint isolation branch
  if [ -n "$SPRINT_BRANCH" ] && [ "$CURRENT_BRANCH" != "$SPRINT_BRANCH" ]; then
    echo "❌ Gate MS: Branch mismatch."
    echo "   Sprint branch: $SPRINT_BRANCH"
    echo "   Current branch: $CURRENT_BRANCH"
    echo "   Push must be from the sprint's isolation branch."
    ERRORS=$((ERRORS + 1))
  fi

  # Check 2: Sprint must have reached SHIP phase (phase >= 5) before push
  if [ "$SPRINT_PHASE" -lt 5 ] 2>/dev/null; then
    echo "⚠️  Gate MS: Sprint not yet at SHIP phase (current: $SPRINT_PHASE)."
    echo "   Pushing from an incomplete sprint may indicate premature push."
    # Warning only, not a block — the branch might be a hotfix
  fi

  # Check 3: At least BUILD phase (phase 3) must be completed
  if [ "$PHASE_HISTORY_COUNT" -lt 3 ] 2>/dev/null; then
    echo "⚠️  Gate MS: Only $PHASE_HISTORY_COUNT phases completed. Expected >= 3 (PREP+DESIGN+BUILD)."
  fi

  # Check 4: Phase 4 (VERIFY) 的对齐证据必须当场可复核（issue #57）
  # 上游 `xp-gate check-alignment` 在**没写出报告时也 exit 0**（bin/xp-gate.js 的
  # execSync 吞异常），于是"要求产出但没产出"与"通过"同外观；而 Phase 4 转 completed
  # 必需这份报告 ⇒ 门禁读到的其实是**上一轮的旧文件**（本仓活证据：sprint-20261003-43
  # 记 Phase 4 completed，磁盘上的报告却是 2026-09-04、head_commit=145fbf0）。
  # 这里先终止"静默"：核对报告存在、属于当前规范、head_commit 在当前提交线上、
  # 且 alignment_status=PASS。
  # ⚠️ 暂不计入 ERRORS（不阻断）。翻成阻断要同时裁定"历史 sprint 留下的旧证据怎么办"，
  #    该决定属 issue #57，不要在这里悄悄改牌。
  ALIGNMENT_SCRIPT="$PROJECT_ROOT/scripts/check_alignment_evidence.py"
  if [ "$PHASE_HISTORY_COUNT" -ge 4 ] 2>/dev/null; then
    if [ -f "$ALIGNMENT_SCRIPT" ]; then
      ALIGNMENT_RC=0
      ALIGNMENT_OUT=$("$PYTHON" "$ALIGNMENT_SCRIPT" 2>&1) || ALIGNMENT_RC=$?
      if [ "$ALIGNMENT_RC" -ne 0 ]; then
        echo "⚠️  Gate MS: Phase 4 对齐证据不可信（#57，暂不阻断）："
        printf '%s\n' "$ALIGNMENT_OUT" | sed 's/^/   /'
      fi
    else
      echo "⚠️  Gate MS: 声称 Phase 4 已完成，但核对脚本缺失：$ALIGNMENT_SCRIPT（#57）"
    fi
  fi

  if [ "$ERRORS" -gt 0 ]; then
    echo ""
    echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    echo "   ❌ GATE MS: SPRINT FLOW — PUSH BLOCKED"
    echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    echo "Fix the sprint state issues above before pushing."
    exit 1
  fi

  echo "✅ Gate MS: Sprint Flow Enforcement — PASS (branch=$CURRENT_BRANCH, phase=$SPRINT_PHASE, status=$SPRINT_STATUS, completed=$PHASE_HISTORY_COUNT)"
  exit 0
fi
