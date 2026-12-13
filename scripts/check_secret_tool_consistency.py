#!/usr/bin/env python3
"""detect-secrets 三版本一致性自检（#46 AC3）。

判据：**工具版本 == pyproject 锁定版本 == .secrets.baseline 版本**，三者必须一致。

为什么需要一条**独立**的自检（已有的两条各缺一半）：
- `tests/test_dependency_hygiene.py::TestSecretsPinMatchesBaseline` 只比
  "pyproject 锁 == 基线 version"，**不看本机实际装上的是哪个版本**——而 #46 的
  病灶恰恰是"本机 PATH/解释器上那份工具与锁定版本不是同一个构建"。
- `scripts/gen_secrets_baseline.py --check` 会比"基线 vs 当前环境"，但它先要跑一遍
  全树扫描（本机实测约 4-5 分钟），且失败时给的是"版本不一致"这一条混合结论。

本脚本**不扫描任何文件**，只读三处元数据 ⇒ 秒级返回，适合放进开发循环与 CI。

为什么要把基线的 `version` 也算进来（三处而不是两处）：
基线是"用哪个版本的工具扫出来的"的**事实记录**。工具换了而基线没重生成时，
`--check` 的比对结果不可信（插件集/哈希规则随版本变化），这正是 #46 影响②：
本机拿 1.5.47 的规则扫暂存、与 1.5.0 生成的基线比对 ⇒ 误阻断，而处置指引
（重跑基线）用锁定版本跑完仍不含那些条目 ⇒ **永远解不开** ⇒ 开发者只能 `--no-verify`。

用法::

    python scripts/check_secret_tool_consistency.py          # 人类可读
    python scripts/check_secret_tool_consistency.py --quiet  # 只在失败时输出
    # exit 0 = 三者一致；exit 1 = 不一致（附差异与修复动作）；exit 2 = 无法判定
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import re
import shutil
import sys
from pathlib import Path

# Windows 中文环境的默认 stdio 编码是 cp936；本脚本会打印 ✅/❌/emoji，
# 不切 UTF-8 会在打印处 UnicodeEncodeError（与用哪个 shell 无关）。
for _std_stream in (sys.stdout, sys.stderr):
    _reconfigure = getattr(_std_stream, "reconfigure", None)
    if _reconfigure is not None:
        _reconfigure(encoding="utf-8", errors="replace")

REPO_ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = REPO_ROOT / "pyproject.toml"
BASELINE = REPO_ROOT / ".secrets.baseline"

_PIN_RE = re.compile(r'"detect-secrets==([^"]+)"')


def pinned_version() -> str | None:
    """pyproject dev extra 里锁定的 detect-secrets 版本（无锁返回 None）。"""
    match = _PIN_RE.search(PYPROJECT.read_text(encoding="utf-8"))
    return match.group(1) if match else None


def installed_version() -> str | None:
    """`importlib.metadata` 报告的 detect-secrets 版本（无法解析返回 None）。

    这是 #46 的**核心判据**：本机那份拷贝无 dist-info，这里会抛
    `PackageNotFoundError` —— 即"装了个不可追溯的构建"。
    """
    try:
        return importlib.metadata.version("detect-secrets")
    except importlib.metadata.PackageNotFoundError:
        return None


def baseline_version() -> str | None:
    """`.secrets.baseline` 的 `version` 字段。"""
    if not BASELINE.exists():
        return None
    data = json.loads(BASELINE.read_text(encoding="utf-8"))
    version = data.get("version")
    return str(version) if version is not None else None


def which_executable() -> str | None:
    """PATH 上解析到的 detect-secrets 可执行文件（诊断用，不参与判定）。

    独立于 `installed_version()`：console-script launcher 的路径与
    `importlib.metadata` 报的包可以不一致（E→D 迁移曾让 launcher 内嵌旧解释器
    路径而静默失败），故两者都打印出来供人核对。
    """
    return shutil.which("detect-secrets")


_PIN_MISSING = (
    'pyproject 未用 `detect-secrets==X` 锁版本。不锁则"本机装的"与"基线生成的"'
    "必然漂移，--check 的比对结果不可信。"
)
_INSTALLED_MISSING = (
    "当前环境解析不到 detect-secrets 的发行元数据（importlib.metadata 抛 "
    "PackageNotFoundError）⇒ 装的是无 dist-info 的不可追溯拷贝（#46 病灶）。"
    '修复：在项目 venv 里 `pip install -e ".[dev]"`。'
)
_BASELINE_MISSING = (
    "`.secrets.baseline` 缺失或没有 version 字段。修复："
    "`python scripts/gen_secrets_baseline.py && git add .secrets.baseline`"
)


def _missing_problems(pin: str | None, installed: str | None, baseline: str | None) -> list[str]:
    """三处元数据各自"缺失/无 version"的问题。"""
    problems: list[str] = []
    if pin is None:
        problems.append(_PIN_MISSING)
    if installed is None:
        problems.append(_INSTALLED_MISSING)
    if baseline is None:
        problems.append(_BASELINE_MISSING)
    return problems


def _pair_problem(left: str | None, right: str | None, msg: str) -> list[str]:
    """两边都拿得到且不等时给一条问题（任一为 None 由 _missing_problems 负责）。"""
    if left and right and left != right:
        return [msg]
    return []


def _mismatch_problems(pin: str | None, installed: str | None, baseline: str | None) -> list[str]:
    """三对两两比对的差异问题（工具/锁/基线各一对）。"""
    problems: list[str] = []
    problems += _pair_problem(
        pin,
        installed,
        f"工具版本 != 锁定版本（{installed} != {pin}）。当前环境的插件集/关键字规则"
        "与基线生成时不同 ⇒ `--check` 会误报，且按指引重生成基线也解不开。"
        '修复：`pip install -e ".[dev]"` 装回锁定版本。',
    )
    problems += _pair_problem(
        pin,
        baseline,
        f"锁定版本 != 基线版本（{pin} != {baseline}）。升级 = 改锁 + 重跑 "
        "`python scripts/gen_secrets_baseline.py` + `git add .secrets.baseline`。",
    )
    problems += _pair_problem(
        installed,
        baseline,
        f"工具版本 != 基线版本（{installed} != {baseline}）⇒ 本机 Gate 8 的 "
        "detect-secrets-hook 会拿 A 的规则扫、与 B 生成的基线比对，"
        "结果是永远解不开的误阻断（开发者只剩 --no-verify）。",
    )
    return problems


def _report_header(
    pin: str | None, installed: str | None, baseline: str | None, exe: str | None
) -> list[str]:
    """四行元数据核对（--quiet 时整段不打）。"""
    return [
        "detect-secrets 版本三方核对（#46）：",
        f"  pyproject 锁定      : {pin or '❌ 未锁定'}",
        f"  当前环境已安装      : {installed or '❌ 无法解析（无 dist-info 的野拷贝？）'}",
        f"  基线 .secrets.baseline: {baseline or '❌ 缺失/无 version 字段'}",
        f"  PATH 上可执行文件   : {exe or '（不在 PATH；脚本会退到解释器同目录查找）'}",
    ]


def _report_ok(pin: str | None, quiet: bool) -> list[str]:
    """全绿时的收尾两行。"""
    if quiet:
        return []
    return [
        f"\n✅ 三者一致：锁定 == 已安装 == 基线 == {pin}",
        "   （本自检只读元数据、不扫描文件；全树比对仍以 gen_secrets_baseline.py --check 为准）",
    ]


def _report_fail(problems: list[str]) -> None:
    """不一致时往 stderr 打清单。"""
    print("\n❌ 三版本不一致：", file=sys.stderr)
    for problem in problems:
        print(f"   - {problem}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="detect-secrets 三版本一致性自检")
    parser.add_argument("--quiet", action="store_true", help="只在失败时输出")
    args = parser.parse_args(argv)

    pin = pinned_version()
    installed = installed_version()
    baseline = baseline_version()
    exe = which_executable()

    if not args.quiet:
        for line in _report_header(pin, installed, baseline, exe):
            print(line)

    problems = _missing_problems(pin, installed, baseline)
    problems += _mismatch_problems(pin, installed, baseline)

    if problems:
        _report_fail(problems)
        return 1

    for line in _report_ok(pin, args.quiet):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
