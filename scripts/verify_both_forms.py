"""双形态验证：同一棵树在"内部形态"与"公开形态"下都要能跑。

## 为什么需要这个脚本

本仓同时存在两种形态，两者的差别**全部来自"某些公司资产在不在"**：

| 形态 | 特征 | 谁在跑 |
|---|---|---|
| 内部形态 | 公司资产齐全（规范库、席位配置等） | 开发者本机、内部仓 CI |
| 公开形态 | 上面这些被 `.gitignore` 排除 | 公开仓 CI |

公开形态**第一次在 CI 上跑**时，实测一次性暴露 51 个测试失败 + 7 个 error + 构建全红。
它们不是新 bug——是"一直只在内部形态下验证过"。

靠人手 `mv` 目录来模拟公开形态有两个问题：容易漏（忘记恢复、漏掉某个资产）、
**无法重复**。本脚本把那套动作固化下来，任何改动后都能一条命令复核。

## 它做什么

1. 把"公开形态下会缺席的路径"临时移到仓库外的临时目录
2. 跑 `pytest tests/`
3. **无论成功失败都恢复**（`finally`），并校验恢复完整
4. 两种形态各跑一次，输出对照

## 它不做什么

- **不跑 e2e**（`-m "not e2e"`）：e2e 需要真实凭据与浏览器，不属于形态差异的判据
- **不判覆盖率**：公开形态天然少测一些代码，覆盖率阈值是 CI 的事
- **不改 CI**：这是本地自证工具

## 判据

两种形态都必须 `0 failed / 0 error`。**跳过（skip）是允许的**——前提是它在
公开形态下 `skip` 有明确原因（见 `tests/knowledge/conftest.py` 的两条 SKIP_REASON）。
脚本把 skipped 数一并打出来，好让人看见"哪些没验证"。
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

#: 公开形态下会缺席的路径（相对仓库根）。
#:
#: **留空目录也算"缺席"**：`.gitignore` 里的 `data/standards/production/` 在干净
#: checkout 里根本不存在，而不只是文件被过滤掉。
PUBLIC_ABSENT: tuple[str, ...] = (
    "data/standards/production",
    ".delphi-config.json",
    ".env",
)

#: 上面这些路径的说明（打印给人看）。
ABSENT_REASONS: dict[str, str] = {
    "data/standards/production": "公司规范库（知识产权）",
    ".delphi-config.json": "本机席位配置（含网关指向）",
    ".env": "本地凭据",
}


@dataclass(frozen=True)
class FormResult:
    """一种形态的跑测结果。"""

    name: str
    returncode: int
    passed: int
    failed: int
    skipped: int
    errors: int

    @property
    def ok(self) -> bool:
        """判成功**同时看退出码与计数**。

        只看计数会漏掉一类失败：pytest 因收集错误/内部错误退出 1 时，末行
        可能不含 `failed`/`error` 字样（解析成全 0），于是"0 failed 0 error"看起来
        像全绿。退出码是唯一不会撒谎的信号，必须一起用。
        """
        return self.returncode == 0 and self.failed == 0 and self.errors == 0

    def line(self) -> str:
        mark = "✅" if self.ok else "❌"
        return (
            f"  {mark} {self.name:12} passed={self.passed:<5} skipped={self.skipped:<4} "
            f"failed={self.failed:<3} error={self.errors}"
        )


def _stash(paths: list[str], stash_dir: Path) -> list[tuple[Path, Path]]:
    """把 paths 移到 stash_dir，返回 (原路径, 暂存路径) 列表，供恢复。"""
    moved: list[tuple[Path, Path]] = []
    stash_dir.mkdir(parents=True, exist_ok=True)
    for rel in paths:
        src = REPO_ROOT / rel
        if not src.exists():
            continue
        dst = stash_dir / rel.replace("/", "__")
        shutil.move(str(src), str(dst))
        moved.append((src, dst))
    return moved


def _restore(moved: list[tuple[Path, Path]]) -> list[str]:
    """恢复暂存路径，返回**恢复失败**的清单（不该有，有就是脚本自身出错）。"""
    broken: list[str] = []
    for src, dst in reversed(moved):
        try:
            if dst.exists():
                shutil.move(str(dst), str(src))
        except OSError as exc:  # pragma: no cover - 只在磁盘异常时触发
            broken.append(f"{src}: {exc}")
        if not src.exists():
            broken.append(f"{src} 恢复后仍不存在")
    return broken


def _parse_counts(out: str) -> tuple[int, int, int, int]:
    """从 pytest 末行解析 passed/failed/skipped/error。

    找不到就返回全 0 —— 调用方只看 `returncode` 判成败，计数仅用于展示。
    """
    import re

    def grab(word: str) -> int:
        m = re.search(rf"(\d+) {word}", out)
        return int(m.group(1)) if m else 0

    return grab("passed"), grab("failed"), grab("skipped"), grab("error")


def run_form(name: str, *, hide_public: bool, quiet: bool) -> FormResult:
    """跑一种形态。`hide_public=True` 表示模拟公开形态（把公司资产移走）。"""
    stash_dir = Path(tempfile.mkdtemp(prefix="form-"))
    moved: list[tuple[Path, Path]] = []
    try:
        if hide_public:
            moved = _stash(list(PUBLIC_ABSENT), stash_dir)
        out, rc = _pytest_output()
        passed, failed, skipped, errors = _parse_counts(out)
        return FormResult(name, rc, passed, failed, skipped, errors)
    finally:
        broken = _restore(moved)
        shutil.rmtree(stash_dir, ignore_errors=True)
        if broken:  # pragma: no cover - 恢复失败必须显眼地报出来
            print("❌ 恢复失败（仓库可能处于不一致状态）：", file=sys.stderr)
            for b in broken:
                print(f"   {b}", file=sys.stderr)


def _pytest_output() -> tuple[str, int]:
    """跑测试，返回 (输出, 退出码)。"""
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "tests/",
        "-m",
        "not e2e",
        "-q",
        "--no-cov",
        "-p",
        "no:cacheprovider",
    ]
    proc = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    return proc.stdout + proc.stderr, proc.returncode


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="双形态验证（内部形态 / 公开形态）")
    parser.add_argument("--only", choices=("internal", "public"), help="只跑一种形态")
    parser.add_argument("--quiet", action="store_true", help="不打印 pytest 细节")
    return parser.parse_args(argv)


def _announce() -> None:
    """开跑前说明会动什么——这是破坏性动作，必须先讲清楚。"""
    print("双形态验证：同一棵树在两种资产配置下都要能跑\n")
    print("公开形态会临时移走：")
    for rel in PUBLIC_ABSENT:
        print(f"  - {rel:32} {ABSENT_REASONS.get(rel, '')}")
    print()


def _run_selected(only: str | None, *, quiet: bool) -> list[FormResult]:
    """按 --only 跑指定形态（缺省全跑）。"""
    plan = [
        ("内部形态", False),
        ("公开形态", True),
    ]
    wanted = {"internal": "内部形态", "public": "公开形态"}
    return [
        run_form(name, hide_public=hide, quiet=quiet)
        for name, hide in plan
        if only is None or wanted.get(only) == name
    ]


def _report(results: list[FormResult]) -> int:
    print("\n结果：")
    for r in results:
        print(r.line())
    if all(r.ok for r in results):
        print(
            "\n✅ 两种形态均无失败"
            "（skipped 的含义见 tests/knowledge/conftest.py 的 SKIP_REASON）"
        )
        return 0
    print("\n❌ 存在失败——修完再跑本脚本", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    _announce()
    return _report(_run_selected(args.only, quiet=args.quiet))


if __name__ == "__main__":
    raise SystemExit(main())
