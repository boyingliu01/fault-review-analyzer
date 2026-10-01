#!/usr/bin/env python
"""
E2E 测试运行脚本

用法:
    python tests/e2e/run_e2e_tests.py              # 运行所有 E2E 测试
    python tests/e2e/run_e2e_tests.py --cli         # 只运行 CLI 测试
    python tests/e2e/run_e2e_tests.py --pipeline   # 只运行 Pipeline 测试
    python tests/e2e/run_e2e_tests.py --ui          # 只运行 UI 测试
    python tests/e2e/run_e2e_tests.py --headed      # UI 测试以 headed 模式运行
"""

import argparse
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent.parent


def build_cmd(args) -> list[str]:
    """构造 pytest 命令（抽成纯函数是为了能被测试逐分支断言，见 tests/scripts/test_run_e2e_tests.py）。

    `-o addopts=` 是**必须的**，不是风格问题：pyproject 的 addopts 里带
    `--ignore=tests/e2e/ui`，而 `--ignore` 在 pytest 里是**累积且无法被命令行取消**的
    （不同于 `-m`，命令行传 `-m e2e` 能覆盖 addopts 的 `-m "not e2e"`）。
    2026-09-30 Delphi R2 实测：不重置 addopts 时
    `pytest tests/e2e/ -m e2e --ignore=cli --ignore=pipeline` 收集 **40 条且零条 UI**
    （UI 全被 addopts 吃掉），加 `-o addopts=` 后同一条命令收集 **49 条含 UI**。
    即在此之前 `--ui` 这支根本跑不到 UI 测试，只是看起来"跑了"。
    重置 addopts 后，本脚本自己就是命令的完整事实源（-v、-m、ignore 一律显式）。
    """
    cmd = [sys.executable, "-m", "pytest", "-o", "addopts=", "tests/e2e/", "-v"]

    # 每条分支都必须显式传 -m e2e：pyproject 的 addopts 默认 `-m "not e2e"`（离线门禁），
    # 命令行 -m 会覆盖它；漏传会让本脚本收集到 0 条测试而"全绿"。
    if args.cli:
        cmd.extend(["-m", "e2e", "--ignore=tests/e2e/ui/", "--ignore=tests/e2e/pipeline/"])
    elif args.pipeline:
        cmd.extend(["-m", "e2e", "--ignore=tests/e2e/cli/", "--ignore=tests/e2e/ui/"])
    elif args.ui:
        # Base cmd already carries `tests/e2e/` as the positional; appending
        # `tests/e2e/ui/` makes pytest run the UNION (all e2e), not just UI.
        # Narrow with ignores instead, matching the cli/pipeline branches.
        cmd.extend(["-m", "e2e", "--ignore=tests/e2e/cli/", "--ignore=tests/e2e/pipeline/"])
    else:
        # 运行所有 E2E 测试（UI 支需要真实浏览器，未显式要求时不进入）
        cmd.extend(["-m", "e2e", "--ignore=tests/e2e/ui/"])

    # headed 模式
    if args.headed:
        cmd.append("--headed")

    # 报告
    if args.html:
        cmd.extend(["--html=playwright-report.html", "--self-contained-html"])

    # 并行
    if args.parallel:
        cmd.extend(["-n", "auto"])

    return cmd


def run_tests(args) -> int:
    """运行 E2E 测试"""
    cmd = build_cmd(args)

    print(f"Running: {' '.join(cmd)}")
    result = subprocess.run(cmd, cwd=PROJECT_ROOT)
    if result.returncode == 5:
        # pytest 的 5 = **一条测试都没收集到**。这是最危险的一种"绿"：
        # 分支漏传 -m e2e、或 ignore 组合写错时，退出码非零但没有任何失败信息，
        # 看输出的人会以为"跑了并且没挂"。2026-09-30 Delphi R2 的 M1/C2-1 就是
        # "CHANGELOG 声称已做而代码里没有"的那类叙述式记录，本次连同实现一起补判据。
        print(
            "ERROR: pytest 收集到 0 条测试（exit 5）——检查这一支的 -m e2e 与 --ignore 组合，"
            "e2e 用例由 tests/e2e/conftest.py 自动打 e2e 标记。",
            file=sys.stderr,
        )
    return result.returncode


def main():
    parser = argparse.ArgumentParser(description="运行 E2E 测试")
    parser.add_argument("--cli", action="store_true", help="只运行 CLI 测试")
    parser.add_argument("--pipeline", action="store_true", help="只运行 Pipeline 测试")
    parser.add_argument("--ui", action="store_true", help="只运行 UI 测试")
    parser.add_argument("--headed", action="store_true", help="UI 测试以 headed 模式运行")
    parser.add_argument("--html", action="store_true", help="生成 HTML 报告")
    parser.add_argument("--parallel", action="store_true", help="并行运行测试")
    args = parser.parse_args()

    sys.exit(run_tests(args))


if __name__ == "__main__":
    main()
