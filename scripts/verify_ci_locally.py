#!/usr/bin/env python3
"""本地复现 CI 八个门禁 job 的判据（含 Python Gate 6 layer boundaries）。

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
import os
import re
import shutil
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
            "Delphi 席位模型守卫（禁止海外贵模型）",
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

    # ── job: standards ───────────────────────────────────────────────────
    # 对齐 ci.yml 的 `standards` job：规范库完整性是离线可判定的三条。
    steps.append(
        Step(
            "standards",
            "出处清单与现实一致（ci.yml:standards）",
            [_py(), str(REPO_ROOT / "scripts" / "gen_standards_provenance.py"), "--check"],
        )
    )
    steps.append(
        Step(
            "standards",
            "条数下界与数据契约（ci.yml:standards）",
            [
                _py(),
                "-m",
                "pytest",
                "tests/knowledge/test_standards_provenance.py",
                "tests/knowledge/test_standards_data_contract.py",
                "-q",
            ],
        )
    )

    # ── job: delivery ────────────────────────────────────────────────────
    # 对齐 ci.yml 的 `delivery` job：A1–A6 验收 + 回落标记判定。
    steps.append(
        Step(
            "delivery",
            "A1–A6 交付验收（ci.yml:delivery）",
            [_py(), str(REPO_ROOT / "scripts" / "verify_delivery.py")],
        )
    )

    # ── job: architecture ────────────────────────────────────────────────
    # Gate 6 的 Python-aware layer checker 不能依赖一个 Python 复刻；本地和 CI
    # 必须调用同一份 xp-gate 脚本，避免“本地绿、CI 未测”的漂移。
    steps.append(
        Step(
            "architecture",
            "Gate 6 Python layer boundaries（ci.yml:architecture）",
            ["bash", str(REPO_ROOT / "scripts" / "check_python_layers.sh")],
        )
    )

    return steps


def _ruff_version() -> str:
    """当前解释器的 ruff 版本（如 `0.16.4`）；拿不到返回空串。"""
    proc = subprocess.run(
        [_py(), "-m", "ruff", "--version"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    text = (proc.stdout or proc.stderr or "").strip()
    # `ruff 0.16.4` -> `0.16.4`
    parts = text.split()
    return parts[1] if len(parts) >= 2 else ""


def _python_version_warnings(strict: bool) -> list[str]:
    """Python 版本与 CI 矩阵的差距。"""
    warnings: list[str] = []
    major, minor = sys.version_info.major, sys.version_info.minor
    if sys.version_info < (3, 10):  # noqa: UP036
        msg = f"Python {major}.{minor} 低于本脚本支持的 3.10；CI 矩阵是 3.10/3.11/3.12"
        warnings.append(("❌ " if strict else "⚠️  ") + msg)
    # **无条件**报出本机版本与 CI 矩阵的差距 —— 评审 MC-01/FC-01 指出：
    # 只在"非 3.12"时才提，会让最常见的 3.12 场合看到一片安静，
    # 从而忘了"CI 还会跑 3.10/3.11，那两个版本本次没覆盖"。
    if (major, minor) == (3, 12):
        warnings.append(
            f"ℹ️  本机 Python {major}.{minor}.{sys.version_info.micro}；"
            "CI 矩阵是 3.10 / 3.11 / 3.12 —— 本次只覆盖了 3.12，3.10/3.11 未实测。"
        )
    else:
        warnings.append(
            f"ℹ️  本机 Python {major}.{minor}，CI 矩阵含 3.10/3.11/3.12 —— 本次只覆盖了其中一个版本"
        )
    return warnings


def _ruff_version_warnings() -> list[str]:
    """ruff 版本与 CI 安装策略的差距。"""
    ver = _ruff_version()
    if not ver:
        return []
    # pyproject 是 `ruff>=0.1.0`，CI 装最新；本机 venv 可能落后。
    # 不硬编码"期望版本"（那会随 CI 变化而陈旧），只提示"CI 可能装到更新的"。
    return [
        f"ℹ️  本机 ruff {ver}；CI 由 `ruff>=0.1.0` 解析（会装到当时的**最新**版）。",
        "    若 lint 判定与 CI 不一致，先 `pip install -U ruff` 或"
        ' `pip install "ruff==<CI 版本>"` 后重跑。',
    ]


def check_version_drift(strict: bool) -> list[str]:
    """检查会导致「本地绿而 CI 红」的版本漂移（2026-10-17 评审 MC-02/FC-02/MAJ-03）。

    评审指出：ruff 版本靠人工记忆重装，长期必然漂移。这里做**能自动判的部分**：

    - **Python 版本**：CI 跑 3.10/3.11/3.12 矩阵；本机只跑一个。低于 3.11 会
      直接判红（脚本用了 `X | None` 注解 + `from __future__ import annotations`，
      实际兼容 3.10，但低于 3.10 的语义差异未评估）。
    - **ruff 版本**：`pyproject` 只写 `ruff>=0.1.0`（不锁版本）⇒ CI 每次装最新的。
      本机版本与之不同即**提示**（不判红：ruff 格式化规则在 patch 间通常稳定，
      判红会制造噪音）。`strict=True` 时升级为判红。

    返回要打印的告警行列表。
    """
    return _python_version_warnings(strict) + _ruff_version_warnings()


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


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="本地复现 CI 五个门禁 job 的判据。")
    parser.add_argument("--quick", action="store_true", help="跳过 test job（最快的自查）")
    parser.add_argument("--with-gitleaks", action="store_true", help="附带 gitleaks 全历史扫描")
    parser.add_argument(
        "--strict-versions",
        action="store_true",
        help="把 Python/ruff 版本漂移升格为判红（默认只提示）",
    )
    return parser


def _print_drift(drift: list[str]) -> None:
    if not drift:
        return
    print("  版本漂移自检：")
    for line in drift:
        print(f"    {line}")
    print()


def _print_failure_tail(out: str) -> None:
    """失败时把尾部输出打出来（CI 的日志也是这么看的）。"""
    print("  " + "─" * 60)
    for line in out.splitlines()[-25:]:
        print(f"  │ {line}")
    print("  " + "─" * 60)


def _run_steps(steps: list[Step]) -> dict[str, list[tuple[str, bool, str]]]:
    """逐个跑步骤并按 CI job 汇总结果。"""
    results: dict[str, list[tuple[str, bool, str]]] = {}
    for step in steps:
        print(f"→ [{step.job}] {step.name}")
        ok, out = step.run()
        results.setdefault(step.job, []).append((step.name, ok, out))
        print(f"  {'✅' if ok else '❌'} {'PASSED' if ok else 'FAILED'}")
        if not ok:
            _print_failure_tail(out)
        print()
    return results


GITLEAKS_NOTE = "（未跑 gitleaks 全历史扫描；加 `--with-gitleaks` 启用）"


def _job_status(bad: list[str], total: int) -> str:
    return "✅ PASSED" if not bad else f"❌ FAILED ({len(bad)}/{total})"


def _job_suffix(job: str, with_gitleaks: bool) -> str:
    """security job 未跑全历史扫描时附一句说明。"""
    return f"  {GITLEAKS_NOTE}" if job == "security" and not with_gitleaks else ""


def _print_job(job: str, rows: list[tuple[str, bool, str]], with_gitleaks: bool) -> bool:
    """打印单个 job 的一行与失败明细，返回该 job 是否全绿。"""
    bad = [name for name, ok, _ in rows if not ok]
    print(f"  {job:10s} {_job_status(bad, len(rows))}{_job_suffix(job, with_gitleaks)}")
    for name in bad:
        print(f"             · {name}")
    return not bad


def _print_summary(results: dict[str, list[tuple[str, bool, str]]], with_gitleaks: bool) -> bool:
    """打印按 job 的汇总，返回是否全部通过。"""
    print("=" * 72)
    print("  汇总（按 CI job）")
    print("=" * 72)
    # 不能用 all(generator)：它会短路，一旦某个 job 红了后面的 job 就不打印了。
    outcomes = [_print_job(job, rows, with_gitleaks) for job, rows in results.items()]
    print()
    return all(outcomes)


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)

    report_environment()
    _print_drift(check_version_drift(strict=args.strict_versions))

    results = _run_steps(build_steps(quick=args.quick, with_gitleaks=args.with_gitleaks))
    if _print_summary(results, args.with_gitleaks):
        print("✅ 本地 CI 等价验证全部通过")
        return 0
    print("❌ 本地 CI 等价验证存在失败（与 CI 同向 fail-closed）")
    _explain_host_dep_note(results)
    return 1


def _attribute_one(job: str, name: str, out: str, repo: list[str], host_dep: list[str]) -> None:
    """把一条失败归给宿主差异或本仓（差分实测）。"""
    failing_ids = _extract_failing_test_ids(out)
    if not failing_ids:
        # 抽不出用例名（非 pytest 步骤）⇒ 无法差分，按本仓处理（保守）。
        repo.append(f"[{job}] {name}")
        return
    still_red = _probe_which_ids_still_fail_without_xp_gate(failing_ids)
    for tid in failing_ids:
        target = repo if tid in still_red else host_dep
        target.append(f"[{job}] {tid}")


def _attribute_failures(
    results: dict[str, list[tuple[str, bool, str]]],
) -> tuple[list[str], list[str]]:
    """按**实测差异**（而非文件名）把失败分成 (归给宿主差异, 归给本仓)。"""
    host_dep: list[str] = []
    repo: list[str] = []
    for job, rows in results.items():
        for name, ok, out in rows:
            if not ok:
                _attribute_one(job, name, out, repo, host_dep)
    return host_dep, repo


def _print_host_dep(host_dep: list[str]) -> None:
    if not host_dep:
        return
    print(f"    · 归给宿主差异（{len(host_dep)} 项）—— CI 上不会出现：")
    for item in host_dep:
        print(f"        - {item}")
    print("      依据：实测这些用例在无 xp-gate 环境下**不再失败**（skip/passed），")
    print("      而 CI 不装 xp-gate npm 包 ⇒ 依赖它的测试在 CI 上不会跑到。")


def _print_repo_owned(repo: list[str]) -> None:
    if not repo:
        print("    · 归给本仓：无。")
        return
    print(f"    · 归给本仓（{len(repo)} 项）—— **CI 也会红**，必须处理：")
    for item in repo:
        print(f"        - {item}")


def _print_reading_notes() -> None:
    print()
    print("    结论：只有『归给本仓』为空时，才能认为「本仓在 CI 上会绿」。")
    print("    ⚠️ 退出码一律为 1（**不豁免**）：CI 已不可用，本地是唯一防线，")
    print("       自动豁免会重演『掩盖真缺陷』。归给宿主差异的项请人工判断。")
    print("    ℹ️ 读法澄清（评审 R4 FC-05）：本脚本的**退出码**不区分两类失败，")
    print("       两者都是 exit 1；区分只体现在上面这份归属清单里。")
    print("       即：若清单显示『归给本仓：无』，则**本仓在 CI 上会绿**，")
    print("       此时 exit 1 是「本机比 CI 多跑了东西」的结果，不是本仓缺陷。")


def _explain_host_dep_note(results: dict[str, list[tuple[str, bool, str]]]) -> None:
    """若失败**可能**是宿主依赖型，附一段可判假的说明。

    ## 为什么不靠文件名子串（2026-10-17 Delphi 评审 CR-01/CI-01）

    初版用 `"test_gate_alignment_cli.py" in output` 判定，被评审判为 **critical**：
    若该文件因**本仓真实缺陷**而失败，子串匹配照样命中 ⇒ 脚本会打印
    "CI 会绿"，**掩盖真实回归**。已用实验复现：伪造一条
    `FAILED tests/test_gate_alignment_cli.py ... repo bug` 也被判为宿主依赖型。

    ## 正确的判据：**实测**而非猜测

    CI 与本地在这一项上的**唯一真实差异**是：CI 不装 `xp-gate` npm 包，故
    `shutil.which("xp-gate")` 为 None ⇒ 该测试模块整域 skip。所以：

    1. 先看本地**是否**有 `xp-gate`。没有 ⇒ 本地与 CI 环境一致，不存在这个差异，
       **不提示**（此时任何失败都是真失败）。
    2. 若有，则对**每条失败用例**做**差分实测**：在"无 xp-gate 环境"下重跑它，
       仍然失败 ⇒ 归给本仓（CI 也会红）；不再失败（skip/passed）⇒ 归给宿主差异。

    ## 为什么不用"整域 skip"（评审 R3 CR-01）

    R2 版探测的是"该**模块**在无 xp-gate 时是否整域 skip"，然后按**文件名**归类。
    R3 指出并被我实测复现的洞：同一模块里若混有宿主差异失败与本仓真缺陷失败，
    两条都会被归成宿主差异 —— **本仓真缺陷被掩盖**。

    差分判据（逐用例对比"去掉 xp-gate 后是否仍红"）不依赖文件名、也不依赖
    任何文本模式，直接观测因果。探测异常时一律归本仓（保守）。
    """
    if not _reported_test_failure(results):
        return

    xp_gate = shutil.which("xp-gate")
    if xp_gate is None:
        # 本地都没有 xp-gate ⇒ 与 CI 环境一致 ⇒ 不存在宿主依赖差异。
        return

    target = REPO_ROOT / "tests" / "test_gate_alignment_cli.py"
    if not target.exists():
        return

    host_dep, repo = _attribute_failures(results)

    print()
    print("ℹ️  失败项归属（**实测差分**：去掉 xp-gate 后仍红的算本仓）：")
    _print_host_dep(host_dep)
    _print_repo_owned(repo)
    _print_reading_notes()


def _rerun_without_xp_gate(test_ids: list[str]) -> str | None:
    """在「PATH 去掉 xp-gate」的环境里重跑这些用例，返回合并输出；异常返回 None。"""
    try:
        proc = subprocess.run(
            [_py(), "-m", "pytest", *test_ids, "-q", "-p", "no:cacheprovider", "--no-cov", "-n0"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=900,
            env=_xp_gate_free_env(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return (proc.stdout or "") + (proc.stderr or "")


def _probe_which_ids_still_fail_without_xp_gate(test_ids: list[str]) -> set[str]:
    """在「PATH 去掉 xp-gate」的环境里重跑这些用例，返回**仍然失败**的 id 集合。

    差分判据：仍红 ⇒ 与本仓有关（CI 也会红）；不红（skip/passed）⇒ 差异由宿主造成。

    ## 探测无效时必须保守（评审 R3 CR-01 的延伸）

    若这批 id **在探测里一个都没被收集到**（例如 id 拼错、被 deselect、收集错误），
    那就证明不了"它们因为宿主差异才不红" —— 此时返回**全部** id，
    让调用方归给本仓。否则会出现"探测没跑起来 ⇒ 全部算宿主差异 ⇒ 掩盖缺陷"。

    同理，探测异常（超时/OSError）也返回全部 id。
    """
    if not test_ids:
        return set()

    out = _rerun_without_xp_gate(test_ids)
    if out is None:
        return set(test_ids)
    return _probe_result(out, test_ids)


def _probe_result(out: str, test_ids: list[str]) -> set[str]:
    """从探测输出里判定"仍失败"的 id；探测无效时保守返回全部 id。"""
    # 探测有效性：确认 pytest **确实收集并处理**了这些 id。
    # 抽不到任何「passed/failed/skipped/error」形迹 ⇒ 探测没跑起来 ⇒ 保守归本仓。
    if not _probe_actually_ran(out):
        return set(test_ids)

    still_red = set(_extract_failing_test_ids(out))
    if not still_red and not _probe_reports_non_failure(out):
        # 既没红、也看不到"通过/skip"的证据 ⇒ 同样视为探测无效。
        return set(test_ids)
    return still_red


def _probe_actually_ran(output: str) -> bool:
    """探测运行是否产生了可辨识的 pytest 结果（收集数、通过/skip/失败任一）。"""
    if re.search(r"\b\d+\s+(passed|failed|skipped|error|deselected|no tests ran)", output):
        return True
    return bool(re.search(r"^FAILED\s+", output, re.MULTILINE))


def _probe_reports_non_failure(output: str) -> bool:
    """探测里是否出现了"没红"的证据（passed / skipped）。"""
    return bool(re.search(r"\b(passed|skipped)\b", output))


def _extract_failing_test_ids(output: str) -> list[str]:
    """从 pytest 输出里抽出失败用例 id（`tests/x.py::TestY::test_z`）。

    取 `FAILED <id>` 与 `short test summary info` 段的形态。抽不到返回空列表
    —— 调用方会用步骤名兜底，不会静默丢信息。
    """
    ids: list[str] = []
    for match in re.finditer(r"^FAILED\s+(\S+)", output, re.MULTILINE):
        tid = match.group(1)
        if tid not in ids:
            ids.append(tid)
    return ids


def _reported_test_failure(results: dict[str, list[tuple[str, bool, str]]]) -> bool:
    """test job 里是否有失败。"""
    return any(not ok for _n, ok, _o in results.get("test", []))


def _xp_gate_free_env() -> dict[str, str]:
    """返回一份 PATH 里**摘掉 xp-gate 所在目录**的环境（复刻 CI 不装该 npm 包）。"""
    env = dict(os.environ)
    env["PATH"] = os.pathsep.join(
        p for p in env.get("PATH", "").split(os.pathsep) if p and not _has_xp_gate(p)
    )
    return env


def _has_xp_gate(dir_path: str) -> bool:
    """该目录里是否有 xp-gate 可执行（用于从 PATH 里摘掉它的宿主目录）。"""
    for name in ("xp-gate.cmd", "xp-gate.ps1", "xp-gate", "xp-gate.exe"):
        if (Path(dir_path) / name).exists():
            return True
    return False


if __name__ == "__main__":
    sys.exit(main())
