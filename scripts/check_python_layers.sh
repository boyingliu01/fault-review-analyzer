#!/usr/bin/env bash
# Gate 6: only a measured clean or explicitly baselined scan is acceptable.
set -euo pipefail
checker="$(npm root -g)/@boyingliu01/xp-gate/gate-6-layers.sh"
if [[ ! -f "$checker" ]]; then
  echo '缺少 xp-gate Python 分层检查器' >&2
  exit 2
fi
log=$(mktemp)
trap 'rm -f "$log"' EXIT
set +e
bash "$checker" | tee "$log"
rc=$?
set -e
case "$rc" in
  0) grep -Fq 'reason: layers_checked' "$log" ;;
  3) grep -Fq 'layers_checked_baselined' "$log" ;;
  *) exit "$rc" ;;
esac
