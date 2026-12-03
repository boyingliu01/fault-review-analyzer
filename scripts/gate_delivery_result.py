#!/usr/bin/env python3
"""判定 `verify_delivery.py` 的结果是否应该让 CI 变红（`delivery` job 的判定层）。

## 为什么要在 Python 里做，而不是写在 ci.yml 的 bash 里

这段逻辑此前直接写在 workflow 里，反复出错、每次错都被走查抓出来：

1. `python … | tee log || true` 再读 `PIPESTATUS` —— `|| true` 把退出码覆盖成 0，
   **失败被吞成成功**；
2. 改成 `if ! python …; then code=$?` —— `if !` 取反后 `$?` 已是 0，**同样判绿**；
3. 用固定 `/tmp/verify.log` —— 共享 runner 上可被符号链接/并发抢占；
4. `grep 'VERIFIED_VIA_FALLBACK:'` 不锚定行首 —— 日志里任何提到该串的地方
   （比如测试名、注释回显）都会误判成"跑了回落树"。

四个错里有三个只有**在真实 shell 里跑两种路径**才能发现，而 workflow 无法被
本地测试覆盖。搬进 Python 后可以用普通单测覆盖全部分支，CI 里只剩
`python scripts/gate_delivery_result.py <log>` 一行。

## 用法

    python scripts/verify_delivery.py > out.log 2>&1; code=$?
    python scripts/gate_delivery_result.py out.log --verify-exit-code "$code"
    # 退出码 0 = 放行；1 = 判红（附 ::error:: 注释）；3 = 回落未被接受

## 判定顺序（顺序本身是契约）

    ① 断言失败      → 红（**任何**接受开关都不能覆盖这一条）
    ② 日志里有回落标记 → 未显式接受则红，显式接受则警告放行
    ③ 都没有        → 绿
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

#: 回落标记的**行首锚定**形态。`verify_delivery.py` 输出的正是这种行：
#:     VERIFIED_VIA_FALLBACK: OVERRIDE_REF=fix/pre-share-blockers -> internal-open-source
#: 必须 anchor 到行首（允许前导空白）：不锚定的话，日志里任何包含该串的文本
#: （测试名、回显的注释）都会误判（Delphi 走查 AR-04/TC-04 指出）。
FALLBACK_LINE_RE = re.compile(r"^\s*VERIFIED_VIA_FALLBACK:\s*(.+)$", re.MULTILINE)

#: 接受回落的环境变量名。**只**影响第 ② 步，永远不覆盖第 ① 步。
ALLOW_ENV = "ALLOW_DELIVERY_FALLBACK"

EXIT_OK = 0
EXIT_VERIFY_FAILED = 1
EXIT_FALLBACK_NOT_ACCEPTED = 1
EXIT_EMPTY_DIRECTORY = 3


def fallback_lines(log_text: str) -> list[str]:
    """日志里的回落标记（行首锚定，已去重、保序）。"""
    return list(dict.fromkeys(m.group(1).strip() for m in FALLBACK_LINE_RE.finditer(log_text)))


def fallback_accepted() -> bool:
    """是否显式接受回落树（仓库变量 ALLOW_DELIVERY_FALLBACK=1）。"""
    return os.environ.get(ALLOW_ENV, "0").strip() == "1"


def decide(
    log_text: str, verify_exit_code: int, *, accepted: bool = False
) -> tuple[int, list[str]]:
    """给出 (退出码, 注解行)。注解行是 GitHub Actions 的 `::error::`/`::notice::`。

    **纯函数**：`accepted` 由调用方传入，本函数不读环境变量（Delphi 走查 AR-01）。
    这样"是否接受回落"这条分支可以被单独断言，而不必依赖 `monkeypatch.setenv` 的
    副作用；也让 `main()` 成为唯一读环境的地方，便于审计。

    判定顺序见模块 docstring：**失败优先**，接受开关碰不到它。
    """
    if verify_exit_code != 0:
        return EXIT_VERIFY_FAILED, [
            f"::error::A1-A6 验收未通过（exit {verify_exit_code}）——见工作流日志",
        ]
    markers = fallback_lines(log_text)
    if not markers:
        return EXIT_OK, ["::notice::验收跑在首选 ref 上，无回落"]
    detail = "; ".join(markers)
    if accepted:
        return EXIT_OK, [
            f"::warning::{ALLOW_ENV}=1 显式接受回落树，本次验收对象为：{detail}",
        ]
    return EXIT_FALLBACK_NOT_ACCEPTED, [
        f"::error::验收跑在**回落树**上：{detail}",
        "  这通常意味着 fix/pre-share-blockers 或 delivery-oracle-v0.10.13 未推送；补推后重跑。",
        f"  确属 #93 路线 2 的预期行为时，设 {ALLOW_ENV}=1 显式接受。",
    ]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="判定 delivery job 是否应判红")
    ap.add_argument("log", type=Path, help="verify_delivery.py 的输出日志")
    ap.add_argument(
        "--verify-exit-code",
        type=int,
        required=True,
        help="verify_delivery.py 的真实退出码（由调用方在**执行后立即**捕获）",
    )
    args = ap.parse_args(argv)

    # 日志缺失是异常状态：既不能当"无回落"放行，也不能崩在 cat 上。
    if not args.log.is_file():
        print(f"::error::找不到验收日志 {args.log}，无法判定", file=sys.stderr)
        return EXIT_EMPTY_DIRECTORY
    text = args.log.read_text(encoding="utf-8", errors="replace")
    code, annotations = decide(text, args.verify_exit_code, accepted=fallback_accepted())
    for line in annotations:
        print(line)
    if code != EXIT_OK:
        print("::group::验收日志（尾部 40 行）")
        print("\n".join(text.splitlines()[-40:]))
        print("::endgroup::")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
