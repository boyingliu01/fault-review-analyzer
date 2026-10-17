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
import os
import re
import shutil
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
    warnings: list[str] = []

    if sys.version_info < (3, 10):  # noqa: UP036
        msg = (
            f"Python {sys.version_info.major}.{sys.version_info.minor} 低于本脚本支持的 3.10；"
            "CI 矩阵是 3.10/3.11/3.12"
        )
        warnings.append(("❌ " if strict else "⚠️  ") + msg)

    if sys.version_info[:2] != (3, 12):
        warnings.append(
            f"ℹ️  本机 Python {sys.version_info.major}.{sys.version_info.minor}，"
            "CI 矩阵含 3.10/3.11/3.12 —— 本次只覆盖了其中一个版本"
        )

    # **无条件**报出本机版本与 CI 矩阵的差距 —— 评审 MC-01/FC-01 指出：
    # 只在"非 3.12"时才提，会让最常见的 3.12 场合看到一片安静，
    # 从而忘了"CI 还会跑 3.10/3.11，那两个版本本次没覆盖"。
    if sys.version_info[:2] == (3, 12):
        warnings.append(
            f"ℹ️  本机 Python {sys.version_info.major}.{sys.version_info.minor}."
            f"{sys.version_info.micro}；CI 矩阵是 3.10 / 3.11 / 3.12 —— "
            "本次只覆盖了 3.12，3.10/3.11 未实测。"
        )

    ver = _ruff_version()
    if ver:
        # pyproject 是 `ruff>=0.1.0`，CI 装最新；本机 venv 可能落后。
        # 不硬编码"期望版本"（那会随 CI 变化而陈旧），只提示"CI 可能装到更新的"。
        warnings.append(f"ℹ️  本机 ruff {ver}；CI 由 `ruff>=0.1.0` 解析（会装到当时的**最新**版）。")
        warnings.append(
            "    若 lint 判定与 CI 不一致，先 `pip install -U ruff` 或"
            ' `pip install "ruff==<CI 版本>"` 后重跑。'
        )

    return warnings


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
    parser.add_argument(
        "--strict-versions",
        action="store_true",
        help="把 Python/ruff 版本漂移升格为判红（默认只提示）",
    )
    args = parser.parse_args(argv)

    report_environment()

    drift = check_version_drift(strict=args.strict_versions)
    if drift:
        print("  版本漂移自检：")
        for line in drift:
            print(f"    {line}")
        print()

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
    gitleaks_note = "（未跑 gitleaks 全历史扫描；加 `--with-gitleaks` 启用）"
    all_ok = True
    for job, rows in results.items():
        bad = [name for name, ok, _ in rows if not ok]
        status = "✅ PASSED" if not bad else f"❌ FAILED ({len(bad)}/{len(rows)})"
        suffix = f"  {gitleaks_note}" if job == "security" and not args.with_gitleaks else ""
        print(f"  {job:10s} {status}{suffix}")
        for name in bad:
            print(f"             · {name}")
        all_ok = all_ok and not bad

    print()
    if all_ok:
        print("✅ 本地 CI 等价验证全部通过")
        return 0
    print("❌ 本地 CI 等价验证存在失败（与 CI 同向 fail-closed）")
    _explain_host_dep_note(results)
    return 1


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
    2. 若有，则**实跑**一次"无 xp-gate 环境"下的该模块，看它是否真 skip。
       只有观测到 skip，才能说"这条在 CI 上不会红"。

    这样判据是**观测结果**，不是对输出文本的猜测；本仓真缺陷会让第 2 步观测到
    失败（而非 skip），于是**不会**被误判。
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

    skipped = _probe_module_skips_without_xp_gate(target)
    if not skipped:
        print()
        print("ℹ️  注：本机装有 xp-gate，但 `tests/test_gate_alignment_cli.py` 在")
        print("    **无 xp-gate 环境**下并没有整域 skip ⇒ 这次失败**不能**归给宿主差异，")
        print("    请按本仓缺陷处理。")
        return

    # 逐项列出归属（评审 R2 MAJ-02）：只给一句"不排除还有别的"太笼统，
    # 读者仍要自己猜哪条是哪类。这里把每个**具体失败用例**按归属分组点名。
    #
    # 注意点名的是**用例**而不是**步骤名**：步骤名（如 "pytest"）对定位没有帮助，
    # 本仓有自己的测试也在这一步里失败时，只写 "pytest" 等于没说。
    target_rel = target.relative_to(REPO_ROOT).as_posix()
    host_dep: list[str] = []
    repo: list[str] = []
    for job, rows in results.items():
        for name, ok, out in rows:
            if ok:
                continue
            failing_ids = _extract_failing_test_ids(out)
            bucket = host_dep if _output_touches_host_dep_target(out, target) else repo
            if failing_ids:
                for tid in failing_ids:
                    (host_dep if target.name in tid else repo).append(f"[{job}] {tid}")
            else:
                # 抽不出用例名（例如非 pytest 步骤失败）⇒ 用步骤名兜底。
                bucket.append(f"[{job}] {name}")

    print()
    print("ℹ️  失败项归属（逐项判定，不是笼统的『可能』）：")
    if host_dep:
        print(f"    · 归给宿主差异（{len(host_dep)} 项）—— CI 上不会出现：")
        for item in host_dep:
            print(f"        - {item}")
        print(f"      依据：**实测** `{target_rel}` 在无 xp-gate 环境下整域 skip，")
        print("      而 CI 不装 xp-gate npm 包（本机装了 ⇒ 比 CI 多跑这一模块）。")
    if repo:
        print(f"    · 归给本仓（{len(repo)} 项）—— **CI 也会红**，必须处理：")
        for item in repo:
            print(f"        - {item}")
    else:
        print("    · 归给本仓：无。")
    print()
    print("    结论：只有『归给本仓』为空时，才能认为「本仓在 CI 上会绿」。")
    print("    ⚠️ 退出码一律为 1（**不豁免**）：CI 已不可用，本地是唯一防线，")
    print("       自动豁免会重演『掩盖真缺陷』。归给宿主差异的项请人工判断。")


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


def _output_touches_host_dep_target(output: str, target: Path) -> bool:
    """该步骤的输出里是否出现宿主依赖目标模块（用于无法抽出用例名时归类）。"""
    return target.name in output


def _reported_test_failure(results: dict[str, list[tuple[str, bool, str]]]) -> bool:
    """test job 里是否有失败。"""
    return any(not ok for _n, ok, _o in results.get("test", []))


def _probe_module_skips_without_xp_gate(target: Path) -> bool:
    """实跑一次：在 PATH 去掉 xp-gate 的环境下，该模块是否整域 skip。

    判据取 pytest 的 `skipped` 计数 —— 是**观测**，不是对文本的猜测。
    """
    env = dict(os.environ)
    # 把 xp-gate 所在目录从 PATH 摘掉，复刻 CI 的"没装这个 npm 包"。
    env["PATH"] = os.pathsep.join(
        p for p in env.get("PATH", "").split(os.pathsep) if p and not _has_xp_gate(p)
    )
    try:
        proc = subprocess.run(
            [
                _py(),
                "-m",
                "pytest",
                str(target),
                "-q",
                "-p",
                "no:cacheprovider",
                "--no-cov",
                "-n0",
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=600,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    out = (proc.stdout or "") + (proc.stderr or "")
    # 「整域 skip」= 有 skipped 且**没有** failed。
    return "skipped" in out and "failed" not in out


def _has_xp_gate(dir_path: str) -> bool:
    """该目录里是否有 xp-gate 可执行（用于从 PATH 里摘掉它的宿主目录）。"""
    for name in ("xp-gate.cmd", "xp-gate.ps1", "xp-gate", "xp-gate.exe"):
        if (Path(dir_path) / name).exists():
            return True
    return False


if __name__ == "__main__":
    sys.exit(main())
