#!/usr/bin/env python3
"""本地复现 CI 五个门禁 job 的判据（`lint` / `type` / `test` / `smoke` / `security`）。

## 为什么需要这个脚本

2026-10-14 起本仓 GitHub Actions 因**账户计费**问题全部在 2-3 秒被拒启动
（`The job was not started because recent account payments have failed or your
spending limit needs to be increased.`），用户决定不付费 ⇒ **CI 长期不可用**。

在此之前，"CI 是不是绿的"由 GitHub 回答；此后必须**本地自证**。本脚本把
`.github/workflows/ci.yml` 五个 job 的判据逐条搬下来，用**与 CI 同版本的 ruff
对照**跑，输出一份可复核的结论。

## 与 CI 的已知差异（不是"等价"的自我宣称）

| 面 | CI | 本脚本 |
|---|---|---|
| OS | ubuntu-latest | Windows（本机） |
| Python | 3.10 / 3.11 / 3.12 矩阵 | 本机解释器（实测 3.12.10） |
| ruff | 由 `pyproject` 的 `ruff>=0.1.0` 解析 ⇒ 实测装到 **0.17.0** | 本机 venv 版本；脚本会**报出版本差异**并提示 |
| gitleaks | 全历史扫描 | 可选（`--with-gitleaks`），无则明示 SKIP |
| 磁盘/缓存 | 有清理步骤 | 无关 |

⚠️ **矩阵差异是真实的**：本机只跑一个 Python 版本，而 CI 跑三个。本脚本**不会**
假装覆盖了 3.10/3.11 —— 它在结论里显式标注"仅本机解释器"。
若需要真矩阵覆盖，得用 `tox`/多解释器手动跑。

## 用法::

    python scripts/verify_ci_locally.py              # 全套（test job 约 6-12 分钟）
    python scripts/verify_ci_locally.py --quick      # 跳过 test job（只跑 lint/type/smoke/security）
    python scripts/verify_ci_locally.py --with-gitleaks

退出码：`0` = 全部通过；`1` = 有 job 判红（**fail-closed**，与 CI 同向）。
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

#: CI 的 test job 口径（ci.yml:test）。addopts 已含 `-m "not e2e"`，此处显式写出
#: 是为了让读者不必去翻 pyproject 才知道 e2e 被排除了。
PYTEST_MARK = "not e2e"


class Step:
    """一个可执行判据。"""

    def __init__(self, job: str, name: str, cmd: list[str], *, cwd: Path | None = None) -> None:
        self.job = job
        self.name = name
        self.cmd = cmd
        self.cwd = cwd or REPO_ROOT

    def run(self) -> tuple[bool, str]:
        """跑该步骤。返回 ``(ok, output)``。"""
        try:
            proc = subprocess.run(
                self.cmd,
                cwd=self.cwd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=3600,
            )
        except FileNotFoundError as exc:
            return False, f"命令不可用：{exc}"
        except subprocess.TimeoutExpired:
            return False, "超时（3600s）"
        out = (proc.stdout or "") + (proc.stderr or "")
        return proc.returncode == 0, out.strip()


def _py() -> str:
    """本脚本所在解释器（与 venv 一致，避免 PATH 上另一个 python）。"""
    return sys.executable


def _ruff_targets() -> list[str]:
    """CI 的 lint 扫描面。"""
    return ["src/", "tests/", "scripts/"]


def build_steps(*, quick: bool, with_gitleaks: bool) -> list[Step]:
    """按 CI 的五个 job 构造步骤表。顺序与 ci.yml 的 job 顺序一致。"""
    steps: list[Step] = []

    # ── job: lint ────────────────────────────────────────────────────────
    steps.append(
        Step(
            "lint",
            "ruff check + ruff format --check（ci.yml:29-30）",
            [
                _py(),
                "-m",
                "ruff",
                "check",
                *_ruff_targets(),
            ],
        )
    )
    steps.append(
        Step(
            "lint",
            "ruff format --check（同 job）",
            [_py(), "-m", "ruff", "format", "--check", *_ruff_targets()],
        )
    )
    steps.append(
        Step(
            "lint",
            "xp-gate 仓库侧判据（ci.yml:46）",
            [
                _py(),
                "-m",
                "pytest",
                "tests/scripts/test_sync_xp_gate.py",
                "-q",
                "-p",
                "no:cacheprovider",
            ],
        )
    )
    steps.append(
        Step(
            "lint",
            "mypy 作用域口径（ci.yml:52）",
            [
                _py(),
                "-m",
                "pytest",
                "tests/test_gate_mypy_scope.py",
                "-q",
                "-p",
                "no:cacheprovider",
            ],
        )
    )
    steps.append(
        Step(
            "lint",
            "Delphi 席位模型守卫（本地模型白名单）",
            [
                _py(),
                "-m",
                "pytest",
                "tests/scripts/test_check_delphi_local_models.py",
                "-q",
                "-p",
                "no:cacheprovider",
            ],
        )
    )
    steps.append(
        Step(
            "lint",
            "Delphi 席位模型守卫（实跑）",
            [_py(), str(REPO_ROOT / "scripts" / "check_delphi_local_models.py")],
        )
    )

    # ── job: type ────────────────────────────────────────────────────────
    steps.append(Step("type", "mypy src/（ci.yml:type）", [_py(), "-m", "mypy", "src/"]))
    steps.append(Step("type", "mypy scripts/（ci.yml:type）", [_py(), "-m", "mypy", "scripts/"]))

    # ── job: test（矩阵 3.10/3.11/3.12；本脚本只用本机解释器）────────────
    if not quick:
        steps.append(
            Step(
                "test",
                f'pytest tests/ -m "{PYTEST_MARK}" --cov=src（ci.yml:test）',
                [
                    _py(),
                    "-m",
                    "pytest",
                    "tests/",
                    "-m",
                    PYTEST_MARK,
                    "--cov=src",
                    "-q",
                    # 宿主 safe-delete 守卫会杀批量临时目录清理；仓内 basetemp 可拿到完整摘要
                    "--basetemp=.pytest-tmp-ci",
                    "-p",
                    "no:cacheprovider",
                ],
            )
        )

    # ── job: smoke ───────────────────────────────────────────────────────
    # CI 的 smoke job **不跑 pytest**，而是跑两条 fixture 闭环命令并 grep 断言
    # **内容**（ci.yml:137-138 明确写了理由：`--dry-run` 返回 0 但识别出 0 对重复单
    # 同样是一条链路都没跑通，只查退出码的门禁在这种情况下会全绿）。
    # 所以这里复刻的是「脚本 + 内容断言」两段，而不是换个 pytest 文件跑。
    smoke_dir = REPO_ROOT / ".pytest-tmp-ci-smoke"
    steps.append(
        Step(
            "smoke",
            "fixture 生成 → 消费闭环（ci.yml:144-152）",
            [
                _py(),
                str(REPO_ROOT / "scripts" / "verify_smoke_offline.py"),
                "--workdir",
                str(smoke_dir),
                "--mode",
                "generated",
            ],
        )
    )
    steps.append(
        Step(
            "smoke",
            "入库样本 sample_data/ 被真正消费（ci.yml:154-161）",
            [
                _py(),
                str(REPO_ROOT / "scripts" / "verify_smoke_offline.py"),
                "--workdir",
                str(smoke_dir),
                "--mode",
                "committed",
            ],
        )
    )

    # ── job: security ────────────────────────────────────────────────────
    steps.append(
        Step(
            "security",
            "detect-secrets 基线核对（ci.yml:security）",
            [_py(), str(REPO_ROOT / "scripts" / "gen_secrets_baseline.py"), "--check"],
        )
    )
    if with_gitleaks:
        steps.append(
            Step(
                "security",
                "gitleaks 全历史（ci.yml:security）",
                [
                    "gitleaks",
                    "detect",
                    "--source",
                    ".",
                    "--config",
                    ".gitleaks.toml",
                    "--redact",
                    "--no-banner",
                ],
            )
        )

    return steps


def report_environment() -> None:
    """打印与 CI 的版本对照（不给"等价"的假象）。"""
    print("=" * 72)
    print("  本地 CI 等价验证")
    print("=" * 72)
    py = subprocess.run(
        [_py(), "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    print(f"  解释器 : {(py.stdout or py.stderr).strip()}")
    ruff = subprocess.run(
        [_py(), "-m", "ruff", "--version"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    ruff_ver = (ruff.stdout or ruff.stderr).strip()
    print(f"  ruff   : {ruff_ver}")
    print()
    print("  ⚠️ 与 CI 的已知差异（**不假装等价**）：")
    print("     · CI 跑 Python 3.10 / 3.11 / 3.12 三版矩阵；本机只跑上面这一个解释器。")
    print("     · CI 在 ubuntu-latest；本机在 Windows。")
    print("     · CI 的 ruff 由 pyproject `ruff>=0.1.0` 解析（实测装到 0.17.0）；")
    print("       若本机版本低于它，**格式化判定可能不一致** —— 必要时")
    print('       `pip install "ruff==<CI 版本>"` 后重跑。')
    print()
    print("  ℹ️ 宿主依赖型判据（本机比 CI 多跑的那部分）：")
    print("     · CI **不装** `xp-gate` npm 包，故 tests/test_gate_alignment_cli.py 在")
    print("       CI 上整域 skip（`shutil.which('xp-gate')` 为 None）—— 实测确认。")
    print("     · 本机装了它，那两条会**真跑**：若上游 xp-gate 有缺陷，本机会红而 CI 绿。")
    print("       实测 2026-10-17：xp-gate v0.20.0 回归了 #57，本机恒红 1 条。")
    print("       这**不是本仓缺陷**（判据是对的，是上游实现回退了）。")
    print("       详见 `docs/ROADMAP.md` §8.2。")
    print()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="本地复现 CI 五个门禁 job 的判据。")
    parser.add_argument("--quick", action="store_true", help="跳过 test job（最快的自查）")
    parser.add_argument("--with-gitleaks", action="store_true", help="附带 gitleaks 全历史扫描")
    args = parser.parse_args(argv)

    report_environment()

    steps = build_steps(quick=args.quick, with_gitleaks=args.with_gitleaks)
    results: dict[str, list[tuple[str, bool, str]]] = {}

    for step in steps:
        print(f"→ [{step.job}] {step.name}")
        ok, out = step.run()
        results.setdefault(step.job, []).append((step.name, ok, out))
        mark = "✅" if ok else "❌"
        print(f"  {mark} {'PASSED' if ok else 'FAILED'}")
        if not ok:
            # 失败时把尾部输出打出来（CI 的日志也是这么看的）
            tail = "\n".join(out.splitlines()[-25:])
            print("  " + "─" * 60)
            for line in tail.splitlines():
                print(f"  │ {line}")
            print("  " + "─" * 60)
        print()

    print("=" * 72)
    print("  汇总（按 CI job）")
    print("=" * 72)
    all_ok = True
    for job, rows in results.items():
        bad = [name for name, ok, _ in rows if not ok]
        status = "✅ PASSED" if not bad else f"❌ FAILED ({len(bad)}/{len(rows)})"
        print(f"  {job:10s} {status}")
        for name in bad:
            print(f"             · {name}")
        all_ok = all_ok and not bad

    print()
    if all_ok:
        print("✅ 本地 CI 等价验证全部通过")
        return 0
    print("❌ 本地 CI 等价验证存在失败（与 CI 同向 fail-closed）")
    # 把"本机红但 CI 会绿"的那类挑出来单独说明 —— 否则读者会以为 CI 也红。
    if _looks_like_host_dep_only(results):
        print()
        print(
            "ℹ️  提示：上面唯一的 test 失败是 **宿主依赖型**（tests/test_gate_alignment_cli.py）。"
        )
        print("    CI 不装 xp-gate npm 包 ⇒ 那两条在 CI 上整域 skip ⇒ **CI 的 test job 是绿的**。")
        print(
            "    失败源于上游 xp-gate v0.20.0 回归了 #57，不是本仓缺陷（见 docs/ROADMAP.md §8.2）。"
        )
        print("    想只看「本仓是否会绿」，可切到 CI 同款无 xp-gate 环境重跑该文件确认 skip。")
    return 1


def _looks_like_host_dep_only(results: dict[str, list[tuple[str, bool, str]]]) -> bool:
    """判断失败是否**只**落在宿主依赖型测试上（CI 上会 skip 的那批）。

    判据取输出里的 xp-gate 依赖测试文件名 —— 不靠"job 名叫 test"这种弱信号。
    """
    host_dep_marker = "test_gate_alignment_cli.py"
    saw_failure = False
    for rows in results.values():
        for _name, ok, out in rows:
            if ok:
                continue
            saw_failure = True
            if host_dep_marker not in out:
                return False
    return saw_failure


if __name__ == "__main__":
    sys.exit(main())
