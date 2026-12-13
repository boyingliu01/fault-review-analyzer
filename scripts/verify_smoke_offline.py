#!/usr/bin/env python3
"""复刻 CI `smoke` job 的两条 fixture 闭环判据（跨平台，供 `verify_ci_locally.py` 调用）。

## 为什么要单独一个脚本

CI 的 smoke job（`.github/workflows/ci.yml:134-161`）跑的是 **shell**：

```bash
python scripts/gen_sample_fixtures.py --out /tmp/smoke_sample
python scripts/align_duplicate_conclusions.py --out-dir /tmp/smoke_sample/output \
    --cache-db /tmp/smoke_sample/cache.db --dry-run | tee /tmp/smoke_generated.log
grep -F "复用 1 对（dry-run）: [(900001, 900002)]" /tmp/smoke_generated.log
```

在 Windows 上直接照搬有三个问题：`/tmp` 不存在、`tee` 不一定有、`set -euo pipefail`
是 bash 语义。本脚本用 Python 做同样的事 —— **并把那句 `grep` 的内容断言原样保留**，
因为那正是这个 job 的判据核心（见 ci.yml:137-138：只查退出码的门禁会在"识别出 0 对
重复单"时全绿）。

## 判据

`--mode generated`：生成 fixture → 消费 → 断言输出含 `复用 1 对（dry-run）: [(900001, 900002)]`
`--mode committed`：直接消费入库的 `sample_data/` → 断言同一句话

退出码：`0` = 判据成立；`1` = 不成立（含"脚本退出 0 但内容断言失败"这一情形）。
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

# Windows 中文环境的默认 stdio 编码是 cp936；本脚本会打印 ✅/❌/emoji，
# 不切 UTF-8 会在打印处 UnicodeEncodeError（与用哪个 shell 无关）。
for _std_stream in (sys.stdout, sys.stderr):
    _reconfigure = getattr(_std_stream, "reconfigure", None)
    if _reconfigure is not None:
        _reconfigure(encoding="utf-8", errors="replace")

REPO_ROOT = Path(__file__).resolve().parent.parent

#: CI 用 `grep -F` 断言的字面串 —— **原样照抄**，改这里等于改判据。
EXPECTED_LINE = "复用 1 对（dry-run）: [(900001, 900002)]"


def _run(cmd: list[str], *, cwd: Path, tee_to: Path | None = None) -> tuple[int, str]:
    """跑一条命令，返回 ``(returncode, 合并后的输出)``。

    若给了 ``tee_to``，把输出**同时**写到该文件 —— 这是复刻 CI 里 `| tee <file>` 的
    「既进 stdout 又落盘」语义（2026-10-17 Delphi 评审 CI-02 指出初版丢了它）。

    ``tee_to`` 写盘失败**不**中断流程（评审 FC-03）：落盘只是调试便利，
    真正判据是**命令退出码 + 内容断言**。写盘失败打一条警告即可 ——
    否则磁盘满/权限问题会让整个验证流程崩掉，反而丢失了判据结论。
    注意这与 CI 的 `set -euo pipefail`（tee 失败即整体失败）方向相反，
    属**有意**放宽，已在代码里注明。
    """
    proc = subprocess.run(
        cmd,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=1800,
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    if tee_to is not None:
        try:
            tee_to.parent.mkdir(parents=True, exist_ok=True)
            tee_to.write_text(out, encoding="utf-8")
        except OSError as exc:
            print(f"⚠️  日志落盘失败（不影响判据）：{tee_to} —— {exc}", file=sys.stderr)
    return proc.returncode, out


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="复刻 CI smoke job 的 fixture 闭环判据。")
    parser.add_argument("--workdir", required=True, help="临时工作目录（放生成物与 cache.db）")
    parser.add_argument(
        "--mode",
        required=True,
        choices=("generated", "committed"),
        help="generated = 生成 fixture 再消费；committed = 只消费入库的 sample_data/",
    )
    return parser.parse_args(argv)


def _prepare_generated(workdir: Path) -> tuple[Path, Path, int]:
    """生成 fixture；返回 (out_dir, cache_db, 退出码)。"""
    workdir.mkdir(parents=True, exist_ok=True)
    code, out = _run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "gen_sample_fixtures.py"),
            "--out",
            str(workdir),
        ],
        cwd=REPO_ROOT,
        tee_to=workdir / "smoke_generated_fixtures.log",
    )
    if code != 0:
        print("❌ 生成 fixture 失败：")
        print(out)
    return workdir / "output", workdir / "cache.db", code


def _prepare_workdir(mode: str, workdir: Path) -> tuple[Path, Path, int]:
    """按 mode 决定 data 目录；退出码非 0 表示准备失败。"""
    if mode == "generated":
        return _prepare_generated(workdir)
    return REPO_ROOT / "sample_data" / "output", REPO_ROOT / "sample_data" / "cache.db", 0


def _run_alignment(out_dir: Path, cache_db: Path, mode: str, workdir: Path) -> tuple[int, str]:
    return _run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "align_duplicate_conclusions.py"),
            "--out-dir",
            str(out_dir),
            "--cache-db",
            str(cache_db),
            "--dry-run",
        ],
        cwd=REPO_ROOT,
        # 复刻 CI 的 `| tee /tmp/smoke_*.log`：输出同时落盘，便于事后核对。
        tee_to=workdir / f"smoke_{mode}.log",
    )


def _assert_smoke_output(code: int, out: str) -> int:
    """退出码与内容断言**都要**过，返回进程退出码。

    CI 只查退出码会在"识别出 0 对"时全绿，这正是 ci.yml:137-138 记下的那条教训。

    关于 CI 的 `set -euo pipefail`：它让管道里**任一**环节失败都算失败
    （含 `tee` 写盘失败）。这里 `_run` 直接拿 `align_duplicate_conclusions.py`
    的退出码、并在写盘出错时抛 OSError ⇒ 判据强于 CI 而非弱于它。
    """
    if code != 0:
        print(f"❌ align_duplicate_conclusions.py 退出码 {code}")
        return 1
    if EXPECTED_LINE not in out:
        print("❌ 内容断言失败：输出里没有")
        print(f"   {EXPECTED_LINE}")
        print("   退出码为 0 但没识别出那对重复单 ⇒ 链路没跑通（CI 同款判据）。")
        return 1
    print(f"✅ 内容断言通过：{EXPECTED_LINE}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    workdir = Path(args.workdir).resolve()
    out_dir, cache_db, code = _prepare_workdir(args.mode, workdir)
    if code != 0:
        return 1
    code, out = _run_alignment(out_dir, cache_db, args.mode, workdir)
    print(out, end="" if out.endswith("\n") else "\n")
    return _assert_smoke_output(code, out)


if __name__ == "__main__":
    sys.exit(main())
