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

# 以**脚本自身位置**定位仓库根，不依赖调用者的 CWD（走查 TC-05）：
# `bash /path/to/scripts/run_delivery_gate.sh` 从任意目录执行都要能工作。
# 先解析符号链接再取 dirname：被 ln -s 到别处时，`BASH_SOURCE` 指的是链接本身，
# 裸 dirname 会得到链接所在目录（实测会拼出 `//scripts/...` 而失败）。
_SELF="${BASH_SOURCE[0]}"
if _resolved="$(readlink -f "$_SELF" 2>/dev/null)"; then
  _SELF="$_resolved"
fi
SCRIPT_DIR="$(cd "$(dirname "$_SELF")" && pwd)"
REPO_ROOT="$(dirname "$SCRIPT_DIR")"
cd "$REPO_ROOT"

# 解释器：$PYTHON（测试注入）→ python3 → python，逐级回落。
# 只写 `${PYTHON:-python3}` 会在"有 python 没 python3"的精简镜像上失败（走查 TC-04）。
PYTHON_BIN="${PYTHON:-}"
if [ -z "$PYTHON_BIN" ]; then
  for _cand in python3 python; do
    if command -v "$_cand" >/dev/null 2>&1; then PYTHON_BIN="$_cand"; break; fi
  done
fi
if [ -z "$PYTHON_BIN" ]; then
  echo "::error::找不到 python3 或 python，无法运行验收判定" >&2
  exit 127
fi

# 待验收命令：不传参时用默认的 verify_delivery。
# 注意本行**必须存在**：`VERIFY_CMD=("$@")` 在 `set -u` 下也会先完成赋值，
# 随后判空回落。若删掉它，无参调用会因未定义而崩（这是走查多轮误读的点，
# 一并在此写明，避免后人"优化"掉）。
VERIFY_CMD=("$@")
if [ ${#VERIFY_CMD[@]} -eq 0 ]; then
  VERIFY_CMD=("$PYTHON_BIN" scripts/verify_delivery.py)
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

"$PYTHON_BIN" scripts/gate_delivery_result.py "$log" --verify-exit-code "$code"
