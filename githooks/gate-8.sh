# shellcheck shell=bash
# 本文件由 pre-commit **source**（不是可执行程序），所以给 shellcheck 目标 shell 指令而非 shebang。
# ============================================================================
# GATE 8: Secret Scanning (gitleaks + detect-secrets)
# Detects secrets (API keys, passwords, tokens) in staged files.
# Tools:
#   gitleaks        -- primary, fail-closed (missing/error => BLOCK)   [rank 3]
#   detect-secrets  -- secondary, baseline-diff (pyproject dev extra)  [rank 3]
# ============================================================================

echo ""
echo "→ Gate 8: Secret scanning (gitleaks + detect-secrets)..."
GATE_8_START=$(gate_start_ms)

# Gitleaks availability check
GITLEAKS_CMD=""
if command -v gitleaks >/dev/null 2>&1; then
  GITLEAKS_CMD="gitleaks"
elif [ -f "$HOME/.local/bin/gitleaks" ]; then
  GITLEAKS_CMD="$HOME/.local/bin/gitleaks"
fi

if [ -n "$GITLEAKS_CMD" ]; then
  GITLEAKS_CONFIG=""
  if [ -f ".gitleaks.toml" ]; then
    GITLEAKS_CONFIG="--config=.gitleaks.toml"
  fi

  # Scan the STAGED diff. `--pre-commit` scans `git diff` (unstaged), which at
  # pre-commit time is empty for fully-staged work → gitleaks reports "0 bytes
  # scanned / no leaks found / exit 0" and the gate is vacuous (measured 2026-09-30
  # with gitleaks 8.30.1: --pre-commit 0 bytes PASS, --staged 125 bytes FAIL).
  GITLEAKS_OUTPUT=$($GITLEAKS_CMD git --staged --redact --no-banner $GITLEAKS_CONFIG --report-format=json --report-path="${GITLEAKS_REPORT_PATH:-/tmp/gitleaks-report.json}" 2>&1)
  GITLEAKS_EXIT=$?

  if [ "$GITLEAKS_EXIT" -eq 0 ]; then
    echo "     ✅ PASSED - No secrets detected."
    GATE_8_STATUS="PASS"
  elif [ "$GITLEAKS_EXIT" -eq 1 ]; then
    # Secrets found — output details
    echo "$GITLEAKS_OUTPUT"
    echo ""
    echo "❌ BLOCKED - Secrets detected in staged files."
    echo ""
    echo "Remediation options:"
    echo "  1. Remove the secret and use environment variables instead"
    echo "  2. Add a false positive to .gitleaks.toml allowlist"
    echo "  3. Use git secret or vault for sensitive data"
    echo ""
    echo "See: https://github.com/gitleaks/gitleaks"
    exit 1
  else
    # fail-closed（rank 3）：gitleaks 非 0/1 退出（配置错误/崩溃）不再 SKIP 放行。
    echo "$GITLEAKS_OUTPUT"
    echo "❌ BLOCKED - gitleaks exited with code $GITLEAKS_EXIT (fail-closed)."
    echo "   Secret scanning could not complete; fix the gitleaks error above and retry."
    exit 1
  fi
else
  # fail-closed（rank 3）：gitleaks 缺失不再 SKIP 放行——未装 gitleaks 的贡献者
  # 此前端到端无密钥防护。给明确安装指引后阻断。
  echo "❌ BLOCKED - gitleaks not installed (fail-closed)."
  echo "   Secret scanning is mandatory before commit. Install gitleaks then retry:"
  echo "     macOS:   brew install gitleaks"
  echo "     Windows: winget install gitleaks"
  echo "     Linux:   scripts/install-gitleaks.sh  (or https://github.com/gitleaks/gitleaks)"
  exit 1
fi

# ---- detect-secrets（次要防线，基线比对；rank 3 合并进 xp-gate pre-commit 流程）----
# detect-secrets-hook 来自 pyproject dev extra；仅在检出「基线之外的新密钥」时阻断，
# 基线内已登记的测试夹具假密钥不会误伤。NUL 分隔以兼容含空格/中文的文件名。
if command -v detect-secrets-hook >/dev/null 2>&1 && [ -f ".secrets.baseline" ]; then
  STAGED_FILES=$(git diff --cached --name-only --diff-filter=ACM -z)
  if [ -n "$STAGED_FILES" ]; then
    DS_OUTPUT=$(printf '%s' "$STAGED_FILES" | xargs -0 detect-secrets-hook --baseline .secrets.baseline 2>&1)
    DS_EXIT=$?
    if [ "$DS_EXIT" -ne 0 ]; then
      echo "$DS_OUTPUT"
      echo ""
      echo "❌ BLOCKED - detect-secrets found secrets not in .secrets.baseline."
      echo "   If these are false positives, regenerate the baseline (cross-platform):"
      echo "     python scripts/gen_secrets_baseline.py && git add .secrets.baseline"
      exit 1
    fi
    echo "     ✅ detect-secrets PASSED - no new secrets beyond baseline."
  fi
else
  echo "     ⚠️  detect-secrets-hook unavailable (install: pip install -e \".[dev]\") — gitleaks only."
fi

GATE_8_STATUS="PASS"
record_gate_audit "gate-8" "secret-scanning" "$GATE_8_STATUS" "0" "$GATE_8_START"
