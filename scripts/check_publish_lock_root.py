"""发布前自检：锁目录必须与仓库根同一个本地卷，且可写（AC-23 / 设计 §8.2）。

锁只在**单机**内互斥；`output/publish-locks` 若落在网络盘/共享卷上，`O_CREAT|O_EXCL`
的互斥语义与 mtime 都不可信，多副本还会互相看不见锁。`st_dev` 是这里唯一可自动化
的判据：比较锁目录与仓库根的设备号，不一致或取不到（目录建不出来/不可访问）一律
`exit 1`（fail-closed）。另外真实建删一个独占探针文件——只读目录能通过 `st_dev`，
但到 `--apply` 才会在取锁时失败。

POSIX 上某些网络挂载仍可能报同一个 `st_dev`（NFS 无通用探测手段），那部分由部署
签字接受——本脚本不声称能检出所有网络盘。
"""

from __future__ import annotations

import argparse
import contextlib
import os
import sys
import uuid
from pathlib import Path

from src.config.manager import REPO_ROOT
from src.publish.lock import DEFAULT_LOCK_DIR


def _device(path: Path) -> int:
    """`st_dev`：同一设备（卷）返回同一个值；取不到由调用方转成失败。"""
    return path.stat().st_dev


def _probe_writable(lock_root: Path) -> None:
    """建一个独占探针文件再删除：`os.access` 在 Windows 只看只读位，证明不了能建锁。"""
    probe = lock_root / f".lock-probe-{os.getpid()}-{uuid.uuid4().hex}"
    try:
        fd = os.open(probe, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
    finally:
        with contextlib.suppress(FileNotFoundError):
            probe.unlink()


def check(repo_root: Path, lock_root: Path) -> tuple[bool, str]:
    """返回（是否通过, 说明）。不通过时说明里写清是哪一步、看到什么。"""
    try:
        lock_root.mkdir(parents=True, exist_ok=True)
        repo_device = _device(repo_root)
        lock_device = _device(lock_root)
        _probe_writable(lock_root)
    except OSError as exc:
        return False, f"无法判定：锁目录 {lock_root} 不可用（{exc}）"

    if repo_device != lock_device:
        return False, (
            f"锁目录与仓库根不在同一卷：{lock_root} st_dev={lock_device}，"
            f"{repo_root} st_dev={repo_device}。"
            "`--apply` 需要单机本地卷（网络盘/共享卷上的 O_EXCL 与 mtime 不可信）。"
        )
    return True, f"锁目录与仓库根同卷（st_dev={repo_device}）：{lock_root}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--lock-root",
        type=Path,
        default=None,
        help=f"锁目录；缺省为 <仓库根>/{DEFAULT_LOCK_DIR}",
    )
    args = parser.parse_args(argv)
    lock_root = args.lock_root if args.lock_root is not None else REPO_ROOT / DEFAULT_LOCK_DIR
    ok, message = check(REPO_ROOT, lock_root)
    print(("OK " if ok else "FAIL ") + message)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
