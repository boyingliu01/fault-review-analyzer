#!/usr/bin/env bash
# delivery 验收的**唯一**调用入口：CI job 与单测都执行这一份，不各写一遍。
#
# 为什么要有这一层（Delphi 走查 TC-02）：
#   此前 `ci.yml` 里有一段 bash、测试里又"复刻"了一段同样的 bash。复刻版永远绿，
#   CI 版一旦漂移（shell 选项、引号、`code=0` 的位置、重定向形式）就没人发现——
#   而这一段正是连续出过三次"失败被判绿"的地方。让两边执行**同一份文件**，
#   漂移就不再可能。
#
# 用法：
#   bash scripts/run_delivery_gate.sh [verify_command...]
#   默认 verify_command = "python scripts/verify_delivery.py"
#   测试会传入一个可控退出码的假命令，从而在同一份 harness 上覆盖全部分支。
#
# 退出码：gate 脚本的退出码（0 放行；非 0 判红）。
set -euo pipefail

VERIFY_CMD=("$@")
if [ ${#VERIFY_CMD[@]} -eq 0 ]; then
  VERIFY_CMD=(python scripts/verify_delivery.py)
fi

# `mktemp -t NAME.XXXXXX.log` 在 BSD 与 GNU 上语义不同，minimal runner 还可能没有 -t。
# 用最可移植的形式；后缀只为人工辨认。
log="$(mktemp "${TMPDIR:-/tmp}/delivery-verify.XXXXXXXX")"
trap 'rm -f "$log"' EXIT

# ⚠️ 三个曾在此踩过的坑，改动本文件前请先读：
#   ① 不要写成 `cmd | tee log || true` 再读 PIPESTATUS —— `|| true` 会把退出码覆盖成 0；
#   ② 不要写成 `if ! cmd; then code=$?` —— `if !` 取反后 `$?` 已是 0；
#   ③ 日志回显不要无脑 cat —— 文件缺失时 cat 失败会掩盖真实退出码。
code=0
"${VERIFY_CMD[@]}" > "$log" 2>&1 || code=$?

python scripts/gate_delivery_result.py "$log" --verify-exit-code "$code"
