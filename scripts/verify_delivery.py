"""M1.2 正式验收：差分证明 T' 忠实复现手工脱敏（方案文档 §3-M1.2 二次改判口径）。

断言（清单全部入库于 scripts/delivery_policy.py，可重放）：
  A1 脱敏忠实性：T'∩oracle 中 blob 不等者 == INTENTIONAL_DIFF（**双向**：清单外不等=FAIL，
     清单条目已回等=陈旧记账，同样 FAIL——2026-09-29 #41 重基线时由单向升级，
     起因是本清单曾从 48 静默漂到 61 而无人报错）
  A2 无意外缺失：oracle−T' == ORACLE_ONLY_ALLOWED ∪ MAINLINE_DELETED（**双向**，同上理由。
     MAINLINE_DELETED = 主线主动删除的路径，与"交付面主动排除"分开记账）
  A3 完整性：MUST_INCLUDE ∪ REINSTATE_FILES ⊆ T'
  A4 残扫：构建器自身 fail-closed（本脚本要求其退出码为 0）
  A5 幂等：两次构建产出同一 tree hash
  A6 交付树密钥基线自洽：在导出的 T' 上跑交付版 `gen_secrets_baseline.py --check`
     （模拟交付仓 CI 的 security job——2026-09-29 实测它曾因"基线取现成副本"开盒即红，
     根因与机制见 build_delivery_tree.regen_secrets_baseline）

计数一律现算、不写死（构建源是 HEAD，任何交付相关提交都会改动未登记路径）。
用法：python scripts/verify_delivery.py [--source HEAD]
退出码：0 = 全绿；2 = 存在违例（详情见 stderr）。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scripts import delivery_policy as P  # noqa: E402

BUILDER = Path(__file__).resolve().parent / "build_delivery_tree.py"


def run_build(source: str, report: Path, out: Path | None = None) -> str:
    cmd = [sys.executable, str(BUILDER), "--source", source, "--report", str(report), "--verify"]
    if out is not None:
        cmd += ["--out", str(out)]
    proc = subprocess.run(cmd)
    if proc.returncode != 0:
        print(f"构建/自检失败（exit {proc.returncode}），报告：{report}", file=sys.stderr)
        raise SystemExit(2)
    data = json.loads(report.read_text(encoding="utf-8"))
    return str(data["tree"])


def check_delivery_secrets(staging: Path) -> tuple[bool, str]:
    """在导出的 T' 上跑交付版 `gen_secrets_baseline.py --check`（= CI security job 的口径）。

    跑的是随包的脚本本体、cwd 是 staging，与交付仓 fresh clone 里 CI 的行为一致；
    PATH 前置"当前解释器同目录"（venv/Scripts），保证子进程找到与仓库锁定同版本的
    detect-secrets（脚本自身也优先找解释器同目录，此处是双保险）。

    非空性守卫：`--check` 在"扫描面为空"时也是 exit 0（detect-secrets 不带 `--all-files`
    时只枚举 git 跟踪文件，非 git 目录会静默扫 0 个文件——2026-09-29 实测过这个假绿）。
    基线里若有 finding 而报 0 处扫描，必须判红，否则 A6 本身就是摆设。
    """
    script = staging / "scripts" / "gen_secrets_baseline.py"
    if not script.exists():
        return False, "T' 缺 scripts/gen_secrets_baseline.py（security job 无从执行）"
    env = {**os.environ}
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    proc = subprocess.run(
        [sys.executable, str(script), "--check"],
        cwd=staging,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
    )
    out = (proc.stdout or "").strip()
    if proc.returncode == 0:
        pinned: Any = json.loads((staging / ".secrets.baseline").read_text(encoding="utf-8"))
        pinned_n = sum(len(v) for v in pinned.get("results", {}).values())
        scanned = re.search(r"当前扫描\s*(\d+)\s*处", out)
        if pinned_n and not (scanned and int(scanned.group(1)) > 0):
            return False, (
                f"空扫描假绿：交付基线内有 {pinned_n} 条 finding，但 --check 报 0 处扫描"
                "（detect-secrets 在非 git 目录默认不扫任何文件）"
            )
        return True, (scanned.group(0) if scanned else out.splitlines()[0] if out else "(无输出)")
    detail = ((proc.stderr or "").strip() or out).splitlines()
    return False, (detail[0] if detail else "(无输出)")


def load_verify(report: Path) -> dict[str, list[str]]:
    v: Any = json.loads(report.read_text(encoding="utf-8"))["verify_vs_oracle"]
    return {k: [str(p) for p in v[k]] for k in ("equal", "diff", "t_only", "o_only")}


def main() -> int:
    ap = argparse.ArgumentParser(description="M1.2 正式验收断言（差分证明）")
    ap.add_argument("--source", default="HEAD")
    args = ap.parse_args()

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        r1, r2 = tmp / "build1.json", tmp / "build2.json"
        staging = tmp / "staging"
        tree1 = run_build(args.source, r1, out=staging)
        tree2 = run_build(args.source, r2)
        v = load_verify(r1)
        secrets_ok, secrets_detail = check_delivery_secrets(staging)

    failures: list[str] = []
    if tree1 != tree2:
        failures.append(f"A5 幂等违例：两次构建 tree 不同（{tree1[:12]} ≠ {tree2[:12]}）")

    built = set(v["equal"]) | set(v["diff"]) | set(v["t_only"])
    off_diff = sorted(set(v["diff"]) - P.INTENTIONAL_DIFF)
    stale_diff = sorted(P.INTENTIONAL_DIFF - set(v["diff"]))
    if off_diff:
        failures.append(f"A1 清单外 blob 不等（{len(off_diff)}）：{off_diff}")
    if stale_diff:
        failures.append(f"A1 清单陈旧（{len(stale_diff)}，条目已回等/消失，应清理）：{stale_diff}")
    allow_o = P.ORACLE_ONLY_ALLOWED | P.MAINLINE_DELETED
    off_o = sorted(set(v["o_only"]) - allow_o)
    stale_o = sorted(allow_o - set(v["o_only"]))
    if off_o:
        failures.append(f"A2 意外缺失（{len(off_o)}）：{off_o}")
    if stale_o:
        failures.append(f"A2 清单陈旧（{len(stale_o)}，oracle-only 已复现/路径不存在）：{stale_o}")
    missing = sorted((P.MUST_INCLUDE | P.REINSTATE_FILES) - built)
    if missing:
        failures.append(f"A3 T' 缺失必备文件（{len(missing)}）：{missing}")
    if not secrets_ok:
        failures.append(f"A6 交付树密钥基线不自洽（staging 上 --check 未通过）：{secrets_detail}")

    print(f"source: {args.source}  tree: {tree1}  files: (见构建报告)")
    print(
        f"vs oracle: equal {len(v['equal'])} / diff {len(v['diff'])} / "
        f"T'-only {len(v['t_only'])} / oracle-only {len(v['o_only'])}"
    )
    print(
        f"A1 diff == INTENTIONAL_DIFF({len(P.INTENTIONAL_DIFF)})："
        f"{'✓' if not (off_diff or stale_diff) else '✗'}"
    )
    print(
        f"A2 o_only == ORACLE_ONLY_ALLOWED({len(P.ORACLE_ONLY_ALLOWED)}) "
        f"∪ MAINLINE_DELETED({len(P.MAINLINE_DELETED)})：{'✓' if not (off_o or stale_o) else '✗'}"
    )
    print(f"A3 MUST_INCLUDE ∪ REINSTATE ⊆ T'：{'✓' if not missing else '✗'}")
    print("A4 残扫（构建器 fail-closed exit 0）：✓")
    print(f"A5 幂等：{'✓' if tree1 == tree2 else '✗'}")
    print(f"A6 交付树密钥基线自洽（staging 上 --check）：{'✓' if secrets_ok else '✗'}")

    if failures:
        for f in failures:
            print(f"FAIL: {f}", file=sys.stderr)
        return 2
    print("M1.2 验收：全部断言通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
