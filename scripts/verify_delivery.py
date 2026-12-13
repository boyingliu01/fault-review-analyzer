"""M1.2 正式验收：差分证明 T' 忠实复现手工脱敏（方案文档 §3-M1.2 二次改判口径）。

断言（清单全部入库于 scripts/delivery_policy.py，可重放）：
  A1 脱敏忠实性：T'∩oracle 中 blob 不等者 == INTENTIONAL_DIFF（**双向**：清单外不等=FAIL，
     清单条目已回等=陈旧记账，同样 FAIL——2026-09-29 #41 重基线时由单向升级，
     起因是本清单曾从 48 静默漂到 61 而无人报错）
  A2 无意外缺失：oracle−T' == ORACLE_ONLY_ALLOWED ∪ MAINLINE_DELETED（**双向**，同上理由。
     MAINLINE_DELETED = 主线主动删除的路径，与"交付面主动排除"分开记账）
  A3 完整性：MUST_INCLUDE ∪ REINSTATE_FILES ∪ CARRIED_FROM_REMOTE ⊆ T'
  A4 残扫：构建器自身 fail-closed（本脚本要求其退出码为 0）
  A5 幂等：两次构建产出同一 tree hash
  A6 交付树密钥基线自洽：在导出的 T' 上跑交付版 `gen_secrets_baseline.py --check`
     （模拟交付仓 CI 的 security job——2026-09-29 实测它曾因"基线取现成副本"开盒即红，
     根因与机制见 build_delivery_tree.regen_secrets_baseline）

计数一律现算、不写死（构建源是 HEAD，任何交付相关提交都会改动未登记路径）。
用法：python scripts/verify_delivery.py [--source HEAD]
退出码：0 = 全绿；2 = 存在违例（详情见 stderr）；
        3 = **验收未执行**——缺少 OVERRIDE/CARRIED/ORACLE ref（issue #93：
        与"断言失败"分开，避免把环境缺口读成改动引入的回归）。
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
from scripts.build_delivery_tree import (  # noqa: E402
    MISSING_REF_EXIT_CODE,
    ORACLE_REF,
)

#: 构建期要解析的三个 ref 的**首选名**（构建器实际读的仍是这些常量）。
#:
#: 解析时经 `P.resolve_delivery_ref`：首选不可解析则按 #93 路线 2 回落到
#: 上一次已发布的交付仓（`internal-open-source`），并打印用了哪棵树。
#: 三个都不可解析时才判"断言未执行"——那才是真的无从验收。
_PREFERRED_REFS: tuple[tuple[str, str], ...] = (
    ("OVERRIDE_REF", P.OVERRIDE_REF),
    ("CARRIED_REF", P.CARRIED_REF),
    ("ORACLE_REF", ORACLE_REF),
)


def _resolved_refs() -> tuple[tuple[str, str], ...]:
    """(名称, 实际可解析的 ref)。每次调用都现算：ref 可能刚被 fetch 下来。"""
    return tuple((name, P.resolve_delivery_ref(name, ref)) for name, ref in _PREFERRED_REFS)


#: 兼容既有读者：模块导入时的解析结果。
VERIFY_REFS: tuple[tuple[str, str], ...] = _resolved_refs()

# Windows 中文环境的默认 stdio 编码是 cp936；本脚本会打印 ✅/❌/emoji，
# 不切 UTF-8 会在打印处 UnicodeEncodeError（与用哪个 shell 无关）。
for _std_stream in (sys.stdout, sys.stderr):
    _reconfigure = getattr(_std_stream, "reconfigure", None)
    if _reconfigure is not None:
        _reconfigure(encoding="utf-8", errors="replace")

BUILDER = Path(__file__).resolve().parent / "build_delivery_tree.py"


def _ref_exists(ref: str) -> bool:
    """ref 能否解析成树对象（--quiet 让缺失只是一次非零退出，不是异常）。"""
    proc = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{tree}}"],
        capture_output=True,
    )
    return proc.returncode == 0


def missing_verify_refs() -> list[tuple[str, str]]:
    """缺失的验收 ref（空 = 三个面都齐全，可以开跑 A1–A6）。"""
    return [(name, ref) for name, ref in _resolved_refs() if not _ref_exists(ref)]


def _report_missing_refs(missing: list[tuple[str, str]]) -> None:
    """首行即结论：验收未执行，不是断言失败。"""
    print("缺少验收 ref，断言未执行（A1–A6 全未运行）：", file=sys.stderr)
    for name, ref in missing:
        print(f"  - {name} = {ref}", file=sys.stderr)
    print(
        "修复：从仍持有对象的机器推送这些 ref（分支/tag），或恢复为可解析的钉住快照后重跑；"
        "背景见 issue #93。",
        file=sys.stderr,
    )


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


def _secrets_env() -> dict[str, str]:
    """子进程环境：PATH 前置"当前解释器同目录"（venv/Scripts）。

    保证子进程找到与仓库锁定同版本的 detect-secrets（脚本自身也优先找解释器同目录，
    此处是双保险）。
    """
    env = {**os.environ}
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    return env


def _run_secrets_check(staging: Path, script: Path) -> subprocess.CompletedProcess[str]:
    """在 staging 里跑随包的 `gen_secrets_baseline.py --check`。

    cwd 是 staging，与交付仓 fresh clone 里 CI 的行为一致。
    """
    return subprocess.run(
        [sys.executable, str(script), "--check"],
        cwd=staging,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=_secrets_env(),
    )


def _pinned_findings(staging: Path) -> int:
    """交付基线里的 finding 总条数。"""
    pinned: Any = json.loads((staging / ".secrets.baseline").read_text(encoding="utf-8"))
    return sum(len(v) for v in pinned.get("results", {}).values())


def _first_line(text: str) -> str:
    """取首个非空行（空文本给 "(无输出)"）。"""
    lines = text.splitlines()
    return lines[0] if lines else "(无输出)"


def _check_pass(staging: Path, out: str, returncode: int) -> tuple[bool, str]:
    """--check 返回 0 时的判定：还要防"空扫描假绿"。

    非空性守卫：`--check` 在"扫描面为空"时也是 exit 0（detect-secrets 不带 `--all-files`
    时只枚举 git 跟踪文件，非 git 目录会静默扫 0 个文件——2026-09-29 实测过这个假绿）。
    基线里若有 finding 而报 0 处扫描，必须判红，否则 A6 本身就是摆设。
    """
    pinned_n = _pinned_findings(staging)
    scanned = re.search(r"当前扫描\s*(\d+)\s*处", out)
    if pinned_n and not (scanned and int(scanned.group(1)) > 0):
        return False, (
            f"空扫描假绿：交付基线内有 {pinned_n} 条 finding，但 --check 报 0 处扫描"
            "（detect-secrets 在非 git 目录默认不扫任何文件）"
        )
    return True, (scanned.group(0) if scanned else _first_line(out))


def _check_fail(proc: subprocess.CompletedProcess[str], out: str) -> tuple[bool, str]:
    """--check 非 0 时取 stderr 首行（stderr 为空则退回 stdout）。"""
    return False, _first_line((proc.stderr or "").strip() or out)


def check_delivery_secrets(staging: Path) -> tuple[bool, str]:
    """在导出的 T' 上跑交付版 `gen_secrets_baseline.py --check`（= CI security job 的口径）。"""
    script = staging / "scripts" / "gen_secrets_baseline.py"
    if not script.exists():
        return False, "T' 缺 scripts/gen_secrets_baseline.py（security job 无从执行）"
    proc = _run_secrets_check(staging, script)
    out = (proc.stdout or "").strip()
    if proc.returncode == 0:
        return _check_pass(staging, out, proc.returncode)
    return _check_fail(proc, out)


def load_verify(report: Path) -> dict[str, list[str]]:
    v: Any = json.loads(report.read_text(encoding="utf-8"))["verify_vs_oracle"]
    return {k: [str(p) for p in v[k]] for k in ("equal", "diff", "t_only", "o_only")}


def _a1_diff(v: dict[str, list[str]]) -> tuple[list[str], list[str]]:
    """A1：返回 (清单外 blob 不等, 清单陈旧)。"""
    off = sorted(set(v["diff"]) - P.INTENTIONAL_DIFF)
    stale = sorted(P.INTENTIONAL_DIFF - set(v["diff"]))
    return off, stale


def _a2_only(v: dict[str, list[str]]) -> tuple[list[str], list[str]]:
    """A2：返回 (意外缺失, 清单陈旧)。"""
    allow = P.ORACLE_ONLY_ALLOWED | P.MAINLINE_DELETED
    off = sorted(set(v["o_only"]) - allow)
    stale = sorted(allow - set(v["o_only"]))
    return off, stale


def _a3_missing(v: dict[str, list[str]]) -> list[str]:
    """A3：必备文件里缺的那些。

    必备面 = MUST_INCLUDE ∪ REINSTATE_FILES ∪ CARRIED_FROM_REMOTE。
    携带面（2026-10-25 新增，参赛材料 8 份）语义是"不许丢"：它们只存在于已发布的
    交付仓、主线里没有对等物，重建时若被排除规则或改名规则吞掉，A1/A2 都不会报
    （那两面只看两侧都有的路径）—— 只有把它们并进本断言才拦得住。
    """
    built = set(v["equal"]) | set(v["diff"]) | set(v["t_only"])
    required = P.MUST_INCLUDE | P.REINSTATE_FILES | P.CARRIED_FROM_REMOTE
    return sorted(required - built)


def _diff_failures(v: dict[str, list[str]]) -> tuple[bool, list[str]]:
    """A1：返回 (是否合格, 违例消息)。"""
    off, stale = _a1_diff(v)
    msgs: list[str] = []
    if off:
        msgs.append(f"A1 清单外 blob 不等（{len(off)}）：{off}")
    if stale:
        msgs.append(f"A1 清单陈旧（{len(stale)}，条目已回等/消失，应清理）：{stale}")
    return not (off or stale), msgs


def _only_failures(v: dict[str, list[str]]) -> tuple[bool, list[str]]:
    """A2：返回 (是否合格, 违例消息)。"""
    off, stale = _a2_only(v)
    msgs: list[str] = []
    if off:
        msgs.append(f"A2 意外缺失（{len(off)}）：{off}")
    if stale:
        msgs.append(f"A2 清单陈旧（{len(stale)}，oracle-only 已复现/路径不存在）：{stale}")
    return not (off or stale), msgs


def _require_failures(v: dict[str, list[str]]) -> tuple[bool, list[str]]:
    """A3：返回 (是否合格, 违例消息)。"""
    missing = _a3_missing(v)
    msgs = [f"A3 T' 缺失必备文件（{len(missing)}）：{missing}"] if missing else []
    return not missing, msgs


def _collect_failures(
    tree1: str,
    tree2: str,
    v: dict[str, list[str]],
    secrets_ok: bool,
    secrets_detail: str,
) -> tuple[list[str], dict[str, bool]]:
    """跑 A1/A2/A3/A5/A6，返回 (违例列表, 供打印的判定结果)。"""
    a5_ok = tree1 == tree2
    a1_ok, a1_msg = _diff_failures(v)
    a2_ok, a2_msg = _only_failures(v)
    a3_ok, a3_msg = _require_failures(v)

    failures: list[str] = []
    if not a5_ok:
        failures.append(f"A5 幂等违例：两次构建 tree 不同（{tree1[:12]} ≠ {tree2[:12]}）")
    failures += a1_msg + a2_msg + a3_msg
    if not secrets_ok:
        failures.append(f"A6 交付树密钥基线不自洽（staging 上 --check 未通过）：{secrets_detail}")

    verdicts = {"a1": a1_ok, "a2": a2_ok, "a3": a3_ok, "a5": a5_ok, "a6": secrets_ok}
    return failures, verdicts


def _mark(ok: bool) -> str:
    """合格打 ✓，不合格打 ✗。"""
    return "✓" if ok else "✗"


def _print_report(
    source: str, tree1: str, v: dict[str, list[str]], verdicts: dict[str, bool]
) -> None:
    """逐条打印断言结果。"""
    print(f"source: {source}  tree: {tree1}  files: (见构建报告)")
    print(
        f"vs oracle: equal {len(v['equal'])} / diff {len(v['diff'])} / "
        f"T'-only {len(v['t_only'])} / oracle-only {len(v['o_only'])}"
    )
    print(f"A1 diff == INTENTIONAL_DIFF({len(P.INTENTIONAL_DIFF)})：{_mark(verdicts['a1'])}")
    print(
        f"A2 o_only == ORACLE_ONLY_ALLOWED({len(P.ORACLE_ONLY_ALLOWED)}) "
        f"∪ MAINLINE_DELETED({len(P.MAINLINE_DELETED)})：{_mark(verdicts['a2'])}"
    )
    print(f"A3 MUST_INCLUDE ∪ REINSTATE ∪ CARRIED ⊆ T'：{_mark(verdicts['a3'])}")
    # A4 的判定发生在 run_build 里（构建器 fail-closed 且要求 exit 0），能走到这里就是过
    print("A4 残扫（构建器 fail-closed exit 0）：✓")
    print(f"A5 幂等：{_mark(verdicts['a5'])}")
    print(f"A6 交付树密钥基线自洽（staging 上 --check）：{_mark(verdicts['a6'])}")


def main() -> int:
    ap = argparse.ArgumentParser(description="M1.2 正式验收断言（差分证明）")
    ap.add_argument("--source", default="HEAD")
    args = ap.parse_args()

    missing = missing_verify_refs()
    if missing:
        _report_missing_refs(missing)
        return MISSING_REF_EXIT_CODE

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        r1, r2 = tmp / "build1.json", tmp / "build2.json"
        staging = tmp / "staging"
        tree1 = run_build(args.source, r1, out=staging)
        tree2 = run_build(args.source, r2)
        v = load_verify(r1)
        secrets_ok, secrets_detail = check_delivery_secrets(staging)

    failures, verdicts = _collect_failures(tree1, tree2, v, secrets_ok, secrets_detail)
    _print_report(args.source, tree1, v, verdicts)

    if failures:
        for f in failures:
            print(f"FAIL: {f}", file=sys.stderr)
        return 2
    _print_success()
    return 0


def _print_success() -> None:
    """打印"全部断言通过"结论行，并**显式**带出这棵树是不是原树。

    回落发生时断言照样全过，但它验的是上一次已发布的交付仓，不是首选 ref 指向的
    那棵树。只打在 stderr 的话 grep 得到、门禁判不到（Delphi 走查 AR-01/TC-01 三席一致
    指出这一条），所以结论行必须用固定前缀 `VERIFIED_VIA_FALLBACK:` 供 CI 判定。
    """
    if not P.FALLBACKS_USED:
        print("M1.2 验收：全部断言通过")
        return
    # 验收要跑两次构建（A5 幂等），回落会被记录两次，去重后再打。
    for name, preferred, actual in dict.fromkeys(P.FALLBACKS_USED):
        print(f"VERIFIED_VIA_FALLBACK: {name}={preferred} -> {actual}")
    print("M1.2 验收：全部断言通过（⚠️ 回落树，见上方 VERIFIED_VIA_FALLBACK 行）")


if __name__ == "__main__":
    raise SystemExit(main())
