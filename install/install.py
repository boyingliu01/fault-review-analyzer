"""一键安装 fault-review：建独立 venv、装 wheel、写 PATH shim。

设计约束（动它之前先读）：

- **只用标准库**：它必须在目标 venv 建好之前就能跑。所以不能用 rich/typer 之类。
- **必须能被 3.6+ 解释器解析**：本文件自己也负责"解释器太旧"这句提示，
  语法得先跑起来才谈得上提示。类型注解靠 `from __future__ import annotations`。
- **不用 `shell=True`**：路径里带空格或中文时 cmd 会二次解析，参数会被拆坏。
- **PATH 走注册表原始值**：`setx` 在 1024 字符处静默截断，还会把
  REG_EXPAND_SZ 降级成 REG_SZ（用户 PATH 里常见的 `%USERPROFILE%` 会变成死路径）。
  读取用 `winreg.QueryValueEx`（不展开），写回沿用原来的 value kind。
- **shim 不 cd**：命令必须在调用者当前目录运行，这样 `.env` 与 `output/` 都落在
  用户所在目录，而不是安装目录。

用法：
    install.cmd                     # 双击/命令行都行
    install.cmd -Wheel ..\\dist\\x.whl -NoPath
    uninstall.cmd
"""

from __future__ import annotations

import argparse
import contextlib
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn

if TYPE_CHECKING:
    from collections.abc import Sequence

MIN_VERSION = (3, 10)
PREFIX_LEAF = "fault-review"
DISTRIBUTION_NAME = "fault-review-analyzer"
SHIMS = {
    "fault-review.cmd": "fault-review.exe",
    "fault-review-check.cmd": "fault-review-check.exe",
}
# 顺序与安装器打印的提示一致：优先用 py 启动器指定的具体版本，再退回无参数形式。
PYTHON_CANDIDATES = (
    ("py", "-3.13"),
    ("py", "-3.12"),
    ("py", "-3.11"),
    ("py", "-3.10"),
    ("python",),
    ("python3",),
)
VERSION_PROBE = "import sys; print('%d.%d' % sys.version_info[:2])"


def _configure_streams() -> None:
    """重定向到文件/管道时按 UTF-8 写，避免 cp936 宿主上中文变乱码。

    控制台直连时 Python 走 WriteConsoleW，编码设置不影响显示。
    """
    for stream in (sys.stdout, sys.stderr):
        # 老解释器/被替换的流没有 reconfigure，失败就沿用默认
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        with contextlib.suppress(Exception):
            reconfigure(encoding="utf-8", errors="replace", line_buffering=True)


def step(message: str) -> None:
    print("==> " + message)


def ok(message: str) -> None:
    print("[OK] " + message)


def fail(message: str) -> NoReturn:
    print("[ERR] " + message)
    sys.exit(1)


def parse_version(text: str) -> tuple[int, int] | None:
    """从探测输出里取第一个 `X.Y` 行；拿不到就返回 None。"""
    for line in text.splitlines():
        parts = line.strip().split(".")
        if len(parts) != 2:
            continue
        if parts[0].isdigit() and parts[1].isdigit():
            return (int(parts[0]), int(parts[1]))
    return None


def version_ok(version: tuple[int, int] | None) -> bool:
    return version is not None and version >= MIN_VERSION


def probe_interpreter(exe: str, prefix_args: Sequence[str]) -> tuple[int, int] | None:
    """返回该解释器的 (major, minor)；不可用或版本探测失败时返回 None。

    只返回 None 而**不**抛异常：候选列表里坏掉一个（Store 存根、E→D 迁移后
    内嵌旧路径的 launcher）不该中断整次探测。
    """
    try:
        completed = subprocess.run(
            [exe, *prefix_args, "-c", VERSION_PROBE],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
    except OSError:
        return None
    if completed.returncode != 0:
        return None
    return parse_version(completed.stdout or "")


def find_python(
    candidates: Sequence[Sequence[str]] = PYTHON_CANDIDATES,
) -> tuple[list[str], tuple[int, int]] | None:
    """按候选顺序找第一个 >=3.10 的解释器，返回 (命令前缀, 版本)。"""
    for candidate in candidates:
        resolved = shutil.which(candidate[0])
        if resolved is None:
            continue
        version = probe_interpreter(resolved, tuple(candidate[1:]))
        if version_ok(version):
            assert version is not None
            return ([resolved, *candidate[1:]], version)
    return None


def newest_wheel(dist_dir: Path) -> Path | None:
    wheels = sorted(dist_dir.glob("*.whl"), key=lambda p: p.stat().st_mtime, reverse=True)
    return wheels[0] if wheels else None


def shim_body(exe_name: str) -> str:
    """shim 用 `%~dp0..` 定位 venv，所以安装目录可以整体搬走；不 cd 的理由见模块头。"""
    return f'@"%~dp0..\\venv\\Scripts\\{exe_name}" %*\r\n'


def split_path(raw: str) -> list[str]:
    return [part for part in raw.split(";") if part]


def path_contains(raw: str, entry: str) -> bool:
    """Windows 的 PATH 比较不分大小写，且尾部分隔符不影响指向同一目录。"""
    needle = _normalise_path_entry(entry)
    return any(_normalise_path_entry(part) == needle for part in split_path(raw))


def _normalise_path_entry(entry: str) -> str:
    return entry.strip().rstrip("\\").lower()


def append_path_entry(raw: str, entry: str) -> str:
    if path_contains(raw, entry):
        return raw
    trimmed = raw.rstrip(";")
    return trimmed + ";" + entry if trimmed else entry


def remove_path_entry(raw: str, entry: str) -> str:
    needle = _normalise_path_entry(entry)
    kept = [part for part in split_path(raw) if _normalise_path_entry(part) != needle]
    return ";".join(kept)


def read_user_path() -> tuple[str, int]:
    """读 HKCU\\Environment 的 Path **原始值**（不展开 %VAR%）与 value kind。"""
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
        try:
            value, kind = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            return ("", winreg.REG_EXPAND_SZ)
    return (value or "", kind)


def write_user_path(raw: str, kind: int) -> None:
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, "Path", 0, kind, raw)


def resolve_prefix(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit).expanduser()
    local_appdata = os.environ.get("LOCALAPPDATA")
    if not local_appdata:
        fail("拿不到 %LOCALAPPDATA%，请用 --prefix 指定安装目录。")
    return Path(local_appdata) / PREFIX_LEAF


def managed_prefix(prefix: Path) -> bool:
    """卸载只允许作用于本安装器建出来的目录（`<任意>\\fault-review`）。"""
    return prefix.name == PREFIX_LEAF


def _run(args: Sequence[str]) -> int:
    return subprocess.run(list(args)).returncode


def _capture(args: Sequence[str]) -> tuple[int, str]:
    completed = subprocess.run(
        list(args),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    return (completed.returncode, completed.stdout or "")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="install.py",
        description="安装/卸载 fault-review（Windows 一键脚本的实体）。",
    )
    parser.add_argument(
        "action",
        nargs="?",
        choices=("install", "uninstall"),
        default="install",
        help="默认 install；uninstall.cmd 等价于传 uninstall。",
    )
    parser.add_argument("--wheel", help="wheel 路径；缺省取仓库 dist\\ 下最新的 *.whl")
    parser.add_argument("--prefix", help="安装根目录，默认 <LOCALAPPDATA>\\fault-review")
    parser.add_argument("--index-url", dest="index_url", help="pip 索引（内网镜像）")
    parser.add_argument("--find-links", dest="find_links", help="离线安装时的本地包目录")
    parser.add_argument("--no-path", dest="no_path", action="store_true", help="不改 PATH")
    parser.add_argument("--force", action="store_true", help="删除已存在的 venv 后重建")
    return parser


def _resolve_interpreter_label() -> tuple[Sequence[str], tuple[int, int]]:
    step(f"查找 Python（需要 >= {MIN_VERSION[0]}.{MIN_VERSION[1]}）")
    found = find_python()
    if found is None:
        fail(
            f"没找到 Python {MIN_VERSION[0]}.{MIN_VERSION[1]}+。请先装 Python（建议 3.12），"
            "勾选 py launcher，然后重跑本脚本。"
        )
    python_cmd, version = found
    ok(f"使用 Python {version[0]}.{version[1]}：{' '.join(python_cmd)}")
    return python_cmd, version


def _resolve_wheel(explicit: str) -> Path:
    if explicit:
        wheel = Path(explicit)
    else:
        dist_dir = Path(__file__).resolve().parent.parent / "dist"
        candidate = newest_wheel(dist_dir)
        if candidate is None:
            fail(
                f"没找到 wheel，且 {dist_dir} 下没有 *.whl。请先跑：python scripts\\build_wheel.py"
            )
        wheel = candidate
    if not wheel.is_file():
        fail(f"wheel 不存在：{wheel}")
    wheel = wheel.resolve()
    ok(f"wheel：{wheel}")
    return wheel


def _ensure_prefix(args: argparse.Namespace, python_cmd: Sequence[str]) -> Path:
    prefix = resolve_prefix(args.prefix)
    venv_dir = prefix / "venv"
    venv_python = venv_dir / "Scripts" / "python.exe"
    if args.force and venv_dir.exists():
        step(f"重建 venv（--force）：删除 {venv_dir}")
        shutil.rmtree(str(venv_dir), ignore_errors=False)
    prefix.mkdir(parents=True, exist_ok=True)
    if not venv_python.is_file():
        step(f"创建虚拟环境：{venv_dir}")
        code = _run([*python_cmd, "-m", "venv", str(venv_dir)])
        if code != 0:
            fail(f"venv 创建失败（退出码 {code}）")
    ok(f"虚拟环境：{venv_dir}")
    return prefix


def _install_wheel(wheel: Path, venv_python: Path, args: argparse.Namespace) -> int:
    pip_args = [
        str(venv_python),
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        "--no-input",
        "--upgrade",
        str(wheel),
    ]
    if args.index_url:
        pip_args += ["--index-url", args.index_url]
    if args.find_links:
        pip_args += ["--find-links", args.find_links]
    step("安装依赖与程序（首次会下载依赖，可能需要几分钟）")
    code = _run(pip_args)
    if code != 0:
        print(
            f"pip install 失败（退出码 {code}）。\n"
            "内网环境常见原因：默认索引不可达。用镜像重试，例如：\n"
            "  install.cmd --index-url http://<内网镜像>/simple\n"
            "离线机器：把依赖 wheel 拷到同一目录后加 --find-links <目录>"
        )
        return code
    return 0


def _check_exe_help(exe: Path) -> None:
    if not exe.is_file():
        fail(f"装完却没有 fault-review.exe：{exe}（wheel 的 entry_points 可能损坏）")
    code, help_text = _capture([str(exe), "--help"])
    if code != 0:
        fail(f"fault-review --help 退出码 {code}\n{help_text}")
    if "publish" not in help_text:
        fail("fault-review --help 里没有 publish 子命令，装到的不是预期版本")


def _installed_version(venv_python: Path) -> str:
    code, version_text = _capture(
        [
            str(venv_python),
            "-c",
            f"from importlib.metadata import version; print(version('{DISTRIBUTION_NAME}'))",
        ]
    )
    if code == 0 and version_text.strip():
        return version_text.strip().splitlines()[0]
    return "?"


def _verify_install(venv_dir: Path, venv_python: Path) -> None:
    _check_exe_help(venv_dir / "Scripts" / "fault-review.exe")
    installed = _installed_version(venv_python)
    ok(f"已安装 {DISTRIBUTION_NAME} {installed}，--help 正常（含 review / publish）")


def _write_shims(prefix: Path, venv_dir: Path) -> None:
    bin_dir = prefix / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for shim_name, exe_name in SHIMS.items():
        target = venv_dir / "Scripts" / exe_name
        if not target.is_file():
            continue
        (bin_dir / shim_name).write_text(shim_body(exe_name), encoding="ascii", newline="")
        written.append(shim_name)
    ok("命令入口：{}（{}）".format(bin_dir, "、".join(written) if written else "无"))


def _print_install_success() -> None:
    print("")
    print("安装完成。下一步：")
    print("  1) 在你要工作的目录放一个 .env（DEVCLOUD_ACCESS_TOKEN / LLM_API_KEY / LLM_BASE_URL）")
    print("  2) fault-review-check        # 只读自检：token / llm-connect / embedding")
    print("  3) fault-review <单号>       # 产出 output\\review\\review_<单号>.json")
    print("  4) fault-review publish <单号> --user-id <你的userId>    # 默认 dry-run")
    print("")
    print("卸载：%s" % (Path(__file__).resolve().parent / "uninstall.cmd"))


def do_install(args: argparse.Namespace) -> int:
    python_cmd, _version = _resolve_interpreter_label()
    wheel = _resolve_wheel(args.wheel)
    prefix = _ensure_prefix(args, python_cmd)
    venv_dir = prefix / "venv"
    venv_python = venv_dir / "Scripts" / "python.exe"
    code = _install_wheel(wheel, venv_python, args)
    if code != 0:
        return code
    _verify_install(venv_dir, venv_python)
    _write_shims(prefix, venv_dir)
    _install_path(prefix / "bin", prefix, no_path=args.no_path)
    _print_install_success()
    return 0


def _install_path(bin_dir: Path, prefix: Path, no_path: bool) -> None:
    raw, kind = read_user_path()
    entry = str(bin_dir)
    if path_contains(raw, entry):
        ok(f"PATH 已包含 {entry}")
        return
    if no_path:
        print("")
        print("按 --no-path 要求未修改 PATH。手动追加下面这一项（当前用户 PATH）：")
        print("  " + entry)
        return
    backup = prefix / "user-path-before-install.txt"
    backup.write_text(raw, encoding="utf-8")
    write_user_path(append_path_entry(raw, entry), kind)
    ok(f"已把 {entry} 追加到当前用户 PATH（原值备份：{backup}）")
    print("  新开的终端才生效；当前窗口可临时执行：")
    print(f'  $env:PATH = "{entry};$env:PATH"')


def _remove_path_on_uninstall(prefix: Path, bin_dir: Path) -> None:
    raw, kind = read_user_path()
    updated = remove_path_entry(raw, str(bin_dir))
    if updated == raw:
        ok(f"PATH 里没有 {bin_dir}，无需修改")
        return
    backup = prefix / "user-path-before-uninstall.txt"
    if prefix.is_dir():
        backup.write_text(raw, encoding="utf-8")
    write_user_path(updated, kind)
    ok(f"已从当前用户 PATH 移除 {bin_dir}")


def do_uninstall(args: argparse.Namespace) -> int:
    prefix = resolve_prefix(args.prefix)
    if not managed_prefix(prefix):
        fail(
            f"拒绝卸载：{prefix} 不是本安装器建出来的目录（目录名必须是 {PREFIX_LEAF}）。\n"
            "手动移除请自行确认目标。"
        )
    bin_dir = prefix / "bin"
    if not args.no_path:
        _remove_path_on_uninstall(prefix, bin_dir)
    if prefix.is_dir():
        shutil.rmtree(str(prefix))
        ok(f"已删除 {prefix}")
    else:
        ok(f"目录不存在，无需删除：{prefix}")
    print("")
    print("卸载完成。已安装的 venv 与缓存随目录一并删除；当前终端已解析的 PATH 需重开窗口刷新。")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    _configure_streams()
    args = _build_parser().parse_args(list(sys.argv[1:] if argv is None else argv))
    if args.action == "uninstall":
        return do_uninstall(args)
    return do_install(args)


if __name__ == "__main__":
    sys.exit(main())
