#!/usr/bin/env bash
# sprint-gate.sh — Sprint Flow Enforcement Gate
# Validates sprint state consistency before commit and before push.
#
# Usage:
#   bash sprint-gate.sh --pre-commit   # one flat JSON decision line (xp-gate Gate 11)
#   bash sprint-gate.sh --pre-push     # human-readable report
#
# Exit codes:
#   0 — PASS/SKIP (sprint state is consistent or no sprint active)
#   1 — BLOCK (sprint state inconsistency detected)
#
# 为什么必须有 --pre-commit：xp-gate 0.37.3 的 pre-commit 钩子调的是 `--pre-commit`，
# 而 hook-module-resolution.sh 的 project-first 顺序让**本仓这份**成为实际执行的那份。
# 只认 --pre-push 时本脚本打 Usage 并 exit 1 ⇒ 每次提交都被 Gate 11 拦死，与 sprint 状态无关。
# pre-commit 的判决语义对齐上游；pre-push 的严格分支语义**不放宽**——上游对非 sprint/*
# 分支一律 skip，本仓要求分支不匹配就拦（tests/integration/test_sprint_gate.py 锁着）。

set -euo pipefail

PROJECT_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || echo ".")"
SPRINT_STATE_FILE="$PROJECT_ROOT/.sprint-state/sprint-state.json"
CURRENT_BRANCH="$(git rev-parse --abbrev-ref HEAD)"

# ── Parse arguments ──
# 必须在探测解释器之前：下面几处早退也要按模式决定输出形态。
MODE=""
for arg in "$@"; do
  case "$arg" in
    --pre-commit) MODE="pre-commit" ;;
    --pre-push) MODE="pre-push" ;;
  esac
done

if [ -z "$MODE" ]; then
  echo "Usage: sprint-gate.sh --pre-commit | --pre-push"
  exit 1
fi

# pre-commit 模式补一行扁平 JSON。hooks/lib/sprint-gate-report.sh 用 sed 取
# decision/reason/message/warning；取不到 decision 时钩子打 "no recognisable decision"
# 并**记 PASSED** ⇒ "没判决"与"通过"同外观。pre-push 的人类输出不受影响。
json_line() {
  if [ "$MODE" = "pre-commit" ]; then
    printf '%s\n' "$1"
  fi
}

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
  json_line '{"decision":"deny","reason":"working python/python3 not found in PATH; sprint state cannot be read"}'
  exit 1
fi

# ── If no sprint state file, pass (no active sprint) ──
if [ ! -f "$SPRINT_STATE_FILE" ]; then
  echo "✅ Gate MS: No active sprint. PASS."
  json_line '{"decision":"skip","reason":"sprint-state.json not found, non-sprint commit"}'
  exit 0
fi

# ── Validate JSON is parseable ──
# encoding 必须显式给：Windows 上 open() 默认按 cp936 解码，含中文的 sprint-state.json
# 会抛 UnicodeDecodeError ⇒ 连 --pre-push 都报"invalid JSON"（实测 0xaa @ position 119）。
if ! "$PYTHON" -c "import json, sys; json.load(open(sys.argv[1], encoding='utf-8'))" "$SPRINT_STATE_FILE" 2>/dev/null; then
  echo "❌ Gate MS: sprint-state.json is invalid JSON."
  # 上游此处是 skip+warning（fail-open）；本仓保持 fail-closed：读不懂的状态不放行。
  json_line '{"decision":"deny","reason":"sprint-state.json is invalid JSON or not readable as UTF-8; fix .sprint-state/sprint-state.json"}'
  exit 1
fi

# ── Extract sprint state fields ──
SPRINT_BRANCH=$("$PYTHON" -c "
import json, sys
d = json.load(open(sys.argv[1], encoding='utf-8'))
print(d.get('isolation', {}).get('branch', ''))
" "$SPRINT_STATE_FILE")

SPRINT_STATUS=$("$PYTHON" -c "
import json, sys
d = json.load(open(sys.argv[1], encoding='utf-8'))
print(d.get('status', ''))
" "$SPRINT_STATE_FILE")

SPRINT_PHASE=$("$PYTHON" -c "
import json, sys
d = json.load(open(sys.argv[1], encoding='utf-8'))
print(d.get('phase', 0))
" "$SPRINT_STATE_FILE")

# Legacy state files (pre-merged-field) default to false and fall through to
# the normal checks; a present but non-boolean value is rejected (fail-closed).
if ! SPRINT_MERGED=$("$PYTHON" -c "
import json, sys
d = json.load(open(sys.argv[1], encoding='utf-8'))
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
  json_line '{"decision":"deny","reason":"isolation.merged in sprint-state.json must be a JSON boolean (true/false)"}'
  exit 1
fi

PHASE_HISTORY_COUNT=$("$PYTHON" -c "
import json, sys
d = json.load(open(sys.argv[1], encoding='utf-8'))
phases = d.get('phase_history', [])
completed = [p for p in phases if p.get('status') == 'completed']
print(len(completed))
" "$SPRINT_STATE_FILE")

# ── Pre-commit checks ──
# 判决语义对齐上游 0.37.3：phase < 1 放行（未进 PLAN，不要求 delphi）；phase >= 1 必须
# 有 verdict=APPROVED 的 delphi-reviewed.json；status=in_progress 且超期 ⇒ skip（不替
# 没人推进的 sprint 背书）。只有 allow_reason=checks-passed 才让钩子记 PASSED。
# 判决在 python 里算完再打一行 JSON：避免在 bash 里拼 JSON 时被状态文件里的引号注入。
if [ "$MODE" = "pre-commit" ]; then
  APPROVED_FILE="$PROJECT_ROOT/.sprint-state/delphi-reviewed.json"
  PRE_COMMIT_RC=0
  "$PYTHON" - "$SPRINT_STATE_FILE" "$APPROVED_FILE" "${SPRINT_STALE_DAYS:-14}" <<'PY' || PRE_COMMIT_RC=$?
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

state_path, approved_path, stale_days = sys.argv[1], sys.argv[2], int(sys.argv[3])


def emit(decision, code, **fields):
    print(json.dumps({"decision": decision, **fields}, ensure_ascii=False))
    raise SystemExit(code)


def as_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return -1


def age_in_days(state):
    started = state.get("started_at") or state.get("updated_at") or ""
    if not isinstance(started, str) or not started:
        return None
    try:
        moment = datetime.fromisoformat(started.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return max(0, int((datetime.now(timezone.utc) - moment).total_seconds() // 86400))


state = json.loads(Path(state_path).read_text(encoding="utf-8"))
phase = as_int(state.get("phase", 0))
if phase < 1:
    emit("allow", 0, allow_reason="phase-not-reached",
         reason=f"sprint phase {phase} (pre-PLAN), no delphi enforcement required")

approved = Path(approved_path)
if not approved.is_file():
    emit("deny", 1, reason="delphi-review not APPROVED: .sprint-state/delphi-reviewed.json "
                           "is missing. Complete DESIGN (R2 delphi-review) before committing.")
try:
    review = json.loads(approved.read_text(encoding="utf-8"))
except (OSError, ValueError):
    review = None
if not isinstance(review, dict):
    emit("deny", 1, reason="delphi-reviewed.json is not a valid JSON object. Re-run: /delphi-review")

verdict = review.get("verdict", "")
if verdict != "APPROVED":
    emit("deny", 1, reason=f"delphi-review verdict is '{verdict}', not APPROVED. "
                           "Fix issues and re-run: /delphi-review")

age = age_in_days(state)
if state.get("status") == "in_progress" and age is not None and age >= stale_days:
    emit("skip", 0, reason=f"STALE SPRINT: status=in_progress for {age} days "
                           f"(threshold {stale_days}) — not certifying it. Finish it "
                           "(sprint-flow close) or clear .sprint-state/sprint-state.json")

# 带上 verdict 的时间戳：上游只看 verdict 字符串，于是一份**上一个 sprint 留下的**
# APPROVED 也能替本次提交背书。判决口径不在这里改（属上游语义），但把时间摆出来，
# 读日志的人能当场看出这份批准有多旧。
detail = (f"delphi-review APPROVED (verdict timestamp {review.get('timestamp', 'unknown')}), "
          f"sprint phase {phase} validated")
if age is None:
    emit("allow", 0, message=detail + " (sprint age unknown — started_at unreadable)")
emit("allow", 0, allow_reason="checks-passed",
     message=detail + f" (sprint open {age} day(s), staleness threshold {stale_days})")
PY
  exit "$PRE_COMMIT_RC"
fi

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
