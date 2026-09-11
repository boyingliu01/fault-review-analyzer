"""M1.2 正式验收：差分证明 T' 忠实复现手工脱敏（方案文档 §3-M1.2 二次改判口径）。

断言（清单全部入库于 scripts/delivery_policy.py，可重放）：
  A1 脱敏忠实性：T'∩oracle 中 blob 不等者 ⊆ INTENTIONAL_DIFF
  A2 无意外缺失：oracle−T' ⊆ ORACLE_ONLY_ALLOWED
  A3 完整性：MUST_INCLUDE ∪ REINSTATE_FILES ⊆ T'
  A4 残扫：构建器自身 fail-closed（本脚本要求其退出码为 0）
  A5 幂等：两次构建产出同一 tree hash
改写集 109 的构成由 A1+A2 联合锁死：109 = 60 硬相等 + 48 INTENTIONAL_DIFF + 1 AGENTS.md。

用法：python scripts/verify_delivery.py [--source HEAD]
退出码：0 = 全绿；2 = 存在违例（详情见 stderr）。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scripts import delivery_policy as P  # noqa: E402

BUILDER = Path(__file__).resolve().parent / "build_delivery_tree.py"


def run_build(source: str, report: Path) -> str:
    proc = subprocess.run(
        [sys.executable, str(BUILDER), "--source", source, "--report", str(report), "--verify"],
    )
    if proc.returncode != 0:
        print(f"构建/自检失败（exit {proc.returncode}），报告：{report}", file=sys.stderr)
        raise SystemExit(2)
    data = json.loads(report.read_text(encoding="utf-8"))
    return str(data["tree"])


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
        tree1 = run_build(args.source, r1)
        tree2 = run_build(args.source, r2)
        v = load_verify(r1)

    failures: list[str] = []
    if tree1 != tree2:
        failures.append(f"A5 幂等违例：两次构建 tree 不同（{tree1[:12]} ≠ {tree2[:12]}）")

    built = set(v["equal"]) | set(v["diff"]) | set(v["t_only"])
    off_diff = sorted(set(v["diff"]) - P.INTENTIONAL_DIFF)
    if off_diff:
        failures.append(f"A1 清单外 blob 不等（{len(off_diff)}）：{off_diff}")
    off_o = sorted(set(v["o_only"]) - P.ORACLE_ONLY_ALLOWED)
    if off_o:
        failures.append(f"A2 意外缺失（{len(off_o)}）：{off_o}")
    missing = sorted((P.MUST_INCLUDE | P.REINSTATE_FILES) - built)
    if missing:
        failures.append(f"A3 T' 缺失必备文件（{len(missing)}）：{missing}")

    stale_diff = sorted(P.INTENTIONAL_DIFF - set(v["diff"]))
    stale_o = sorted(P.ORACLE_ONLY_ALLOWED - set(v["o_only"]))

    print(f"source: {args.source}  tree: {tree1}  files: (见构建报告)")
    print(
        f"vs oracle: equal {len(v['equal'])} / diff {len(v['diff'])} / "
        f"T'-only {len(v['t_only'])} / oracle-only {len(v['o_only'])}"
    )
    print(f"A1 diff ⊆ INTENTIONAL_DIFF({len(P.INTENTIONAL_DIFF)})：{'✓' if not off_diff else '✗'}")
    print(
        f"A2 o_only ⊆ ORACLE_ONLY_ALLOWED({len(P.ORACLE_ONLY_ALLOWED)})：{'✓' if not off_o else '✗'}"
    )
    print(f"A3 MUST_INCLUDE ∪ REINSTATE ⊆ T'：{'✓' if not missing else '✗'}")
    print("A4 残扫（构建器 fail-closed exit 0）：✓")
    print(f"A5 幂等：{'✓' if tree1 == tree2 else '✗'}")
    if stale_diff:
        print(f"提示（非违例）：清单中已回等 {stale_diff}，可考虑收敛清单")
    if stale_o:
        print(f"提示（非违例）：oracle-only 清单中已复现 {stale_o}")

    if failures:
        for f in failures:
            print(f"FAIL: {f}", file=sys.stderr)
        return 2
    print("M1.2 验收：全部断言通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
