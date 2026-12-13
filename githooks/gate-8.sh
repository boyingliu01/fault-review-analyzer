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
#
# ⚠️ 版本必须与本仓库 pyproject 锁定的一致（2026-12-08 实测踩坑）：
#   本仓 pyproject 锁 `detect-secrets==1.5.0`，而本机 ~/.local/bin 上另有一个
#   "1.5.55"（其实是 bc_detect_secrets 的裁剪版，只有 22 个插件，没有
#   GitLabTokenDetector）。`.secrets.baseline` 是按 1.5.0 的 27 个插件生成的，
#   用 1.5.55 读它会当场崩：
#     [initialize] ERROR Error: No such `GitLabTokenDetector` plugin to initialize.
#   崩溃的退出码非 0 ⇒ 被下面的分支读成"发现基线外的新密钥" ⇒ **每次提交都被误拦**。
#   而同一个 1.5.55 在其他四个项目（baseline 也是 1.5.55 生成的）里完全正常，
#   所以不能降级全局工具，只能在这里**优先取项目 venv 的版本**。
#
# 判据：`echo pyproject.toml | xargs detect-secrets-hook --baseline .secrets.baseline`
#   改前（命中 ~/.local/bin 1.5.55）→ exit 123 + Traceback
#   改后（命中 .venv/bin 1.5.0）  → exit 0
_ds_hook="detect-secrets-hook"
if [ -x ".venv/bin/detect-secrets-hook" ]; then
  _ds_hook=".venv/bin/detect-secrets-hook"
fi

if command -v detect-secrets-hook >/dev/null 2>&1 && [ -f ".secrets.baseline" ]; then
  STAGED_FILES=$(git diff --cached --name-only --diff-filter=ACM -z)
  if [ -n "$STAGED_FILES" ]; then
    DS_OUTPUT=$(printf '%s' "$STAGED_FILES" | xargs -0 "$_ds_hook" --baseline .secrets.baseline 2>&1)
    DS_EXIT=$?
    if [ "$DS_EXIT" -ne 0 ]; then
      # 区分"真的找到密钥"与"工具自己崩了"——两者退出码都非 0，但处置完全不同。
      # 后者是本文件注释里那次误拦的形状，不能再被报成"发现密钥"。
      case "$DS_OUTPUT" in
        *"[initialize]"*"ERROR"*|*Traceback*)
          echo "$DS_OUTPUT"
          echo ""
          echo "❌ BLOCKED - detect-secrets 工具自身故障（不是发现密钥）。"
          echo "   常见原因：detect-secrets 版本与 .secrets.baseline 不一致。"
          echo "   本仓锁定见 pyproject.toml 的 detect-secrets==；请用项目 venv："
          echo "     pip install -e \".[dev]\"   # 或直接跑 .venv/bin/detect-secrets-hook"
          exit 1
          ;;
      esac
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
