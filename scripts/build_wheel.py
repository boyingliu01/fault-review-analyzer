"""构建可分发的 wheel，并当场验证它的内容（A-14 的修法之一）。

用法：
    python scripts/build_wheel.py                 # 产物落 dist/
    python scripts/build_wheel.py --out D:\\share   # 直接落到共享目录

为什么不用 `python -m build`：本仓的 build backend 是 hatchling，但 `build` 包
不是开发依赖；`pip wheel` 走同一套 PEP 517 后端且 pip 一定在。

验证项（缺任一即非零退出，不产出"看起来成功"的假象）：
1. 恰好产出一个 fault_review_analyzer-*.whl；
2. wheel 内含 `src/data/standards/production/*_standards.json`（#48 方案 A 的
   force-include；漏了它规范匹配在安装态会整块静默为空）；
3. `entry_points.txt` 里同时有 fault-review 与 fault-review-check。
"""

from __future__ import annotations

import argparse
import hashlib
import subprocess
import sys
import zipfile
from pathlib import Path

import tomllib

REPO_ROOT = Path(__file__).resolve().parents[1]
STANDARDS_DIR = REPO_ROOT / "data" / "standards" / "production"
REQUIRED_ENTRY_POINTS = ("fault-review", "fault-review-check")


def _project_name_and_version() -> tuple[str, str]:
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = data["project"]
    return str(project["name"]), str(project["version"])


def _build(out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        "-m",
        "pip",
        "wheel",
        str(REPO_ROOT),
        "--no-deps",
        "--wheel-dir",
        str(out_dir),
    ]
    print("$", " ".join(cmd))
    completed = subprocess.run(cmd, cwd=REPO_ROOT)
    if completed.returncode != 0:
        raise SystemExit(f"pip wheel 失败，退出码 {completed.returncode}")

    name, version = _project_name_and_version()
    pattern = f"{name.replace('-', '_')}-{version}-*.whl"
    wheels = sorted(out_dir.glob(pattern))
    if len(wheels) != 1:
        raise SystemExit(
            f"期望恰好一个 {pattern}，实际 {len(wheels)} 个：{[p.name for p in wheels]}"
        )
    return wheels[0]


def _require_standards_files(names: set[str]) -> None:
    expected = {
        f"src/data/standards/production/{p.name}" for p in STANDARDS_DIR.glob("*_standards.json")
    }
    missing = sorted(expected - names)
    if missing:
        raise SystemExit(
            "wheel 缺规范库文件（force-include 漏项，安装态规范匹配会静默为空）：\n  "
            + "\n  ".join(missing)
        )


def _entry_points_files(names: set[str]) -> list[str]:
    return [n for n in names if n.endswith(".dist-info/entry_points.txt")]


def _require_entry_points(zf: zipfile.ZipFile, names: set[str]) -> None:
    entry_points = _entry_points_files(names)
    if len(entry_points) != 1:
        raise SystemExit(f"wheel 里 entry_points.txt 数量异常：{entry_points}")
    text = zf.read(entry_points[0]).decode("utf-8")
    absent = [name for name in REQUIRED_ENTRY_POINTS if f"{name} =" not in text]
    if absent:
        raise SystemExit(f"entry_points 缺命令：{absent}\n{text}")


def _require_metadata(names: set[str]) -> None:
    if any(n.endswith(".dist-info/METADATA") for n in names):
        return
    raise SystemExit("wheel 缺 METADATA")


def _verify(wheel: Path) -> None:
    with zipfile.ZipFile(wheel) as zf:
        names = set(zf.namelist())
        _require_standards_files(names)
        _require_entry_points(zf, names)
        _require_metadata(names)


def main() -> int:
    parser = argparse.ArgumentParser(description="构建并验证 fault-review-analyzer 的 wheel")
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "dist", help="输出目录")
    args = parser.parse_args()

    if not STANDARDS_DIR.is_dir():
        raise SystemExit(f"规范库目录不存在：{STANDARDS_DIR}")

    wheel = _build(args.out)
    _verify(wheel)
    digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
    print()
    print(f"wheel  : {wheel}")
    print(f"size   : {wheel.stat().st_size / 1024 / 1024:.1f} MB")
    print(f"sha256 : {digest}")
    print("verified: 规范库文件齐全 + entry_points 含 fault-review / fault-review-check")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
