"""mock 路径守卫：拦截「把 MagicMock 当路径使用」的测试污染。

背景：曾出现间歇性 `MagicMock/` 泄漏目录（目录名是 mock 的 repr，见
output/test-pyramid-audit.md §四.4）——某测试把 mock 对象传给了真实 I/O 层，
Python 会拿 `str(mock)` 建目录/文件，静默产生垃圾且测试假绿。守卫在
Path.mkdir / sqlite3.connect / builtins.open / Path.write_* / Path.touch /
os.makedirs / os.mkdir / os.open 收到含 "MagicMock" 的路径时抛 AssertionError
并打印调用栈，把"静默污染"变成"当场红 + 元凶栈"。

启用方式（常驻化，2026-10-10）：
- CI 环境（``CI`` 环境变量非空）自动启用——tests/conftest.py 顶部调用 install()；
- 本机想现场抓捕：``MOCK_PATH_GUARD=1 pytest ...``；
- 本机默认不启用（零成本开关，也避免与本机未知工具链交互）。

实现说明：
- install() 幂等：xdist 下 conftest 会在主进程与每个 worker 各 import 一次，
  重复包装会让栈里出现 N 层守卫帧，故用模块级标志防重入；
- 诊断版插件（-p 独立加载形态）留存于 .workbuddy/mock_path_guard.py，两个
  文件互为镜像，改这里时同步那边（或反之），不要让判据漂移。
"""

from __future__ import annotations

import builtins
import os
import pathlib
import sqlite3
import traceback


def _is_poisoned(p) -> bool:
    try:
        return "MagicMock" in str(p)
    except Exception:
        return False


def _report(tag: str, p) -> None:
    print(f"\n!!!! MOCK-PATH GUARD [{tag}] 捕获污染路径: {p!s:.200}")
    traceback.print_stack()
    print("!!!! guard 熔断（本条栈即元凶）\n", flush=True)


_INSTALLED = False


def install() -> None:
    """安装全部拦截点（幂等）。"""
    global _INSTALLED
    if _INSTALLED:
        return
    _INSTALLED = True

    _orig_mkdir = pathlib.Path.mkdir

    def mkdir(self, mode=0o777, parents=False, exist_ok=False):
        if _is_poisoned(self):
            _report("Path.mkdir", self)
            raise AssertionError(f"mock 路径污染: {self!s:.200}")
        return _orig_mkdir(self, mode, parents=parents, exist_ok=exist_ok)

    pathlib.Path.mkdir = mkdir

    _orig_connect = sqlite3.connect

    def connect(*args, **kwargs):
        if args and _is_poisoned(args[0]):
            _report("sqlite3.connect", args[0])
            raise AssertionError(f"mock 路径污染: {args[0]!s:.200}")
        return _orig_connect(*args, **kwargs)

    sqlite3.connect = connect

    # --- 扩展面：空文件可能由 open()/write_text()/touch() 创建 ---
    _orig_open = builtins.open

    def _guarded_open(file, *a, **kw):
        if _is_poisoned(file):
            _report("builtins.open", file)
            raise AssertionError(f"mock 路径污染: {file!s:.200}")
        return _orig_open(file, *a, **kw)

    builtins.open = _guarded_open

    _orig_wt = pathlib.Path.write_text
    _orig_wb = pathlib.Path.write_bytes
    _orig_touch = pathlib.Path.touch

    def _wt(self, *a, **kw):
        if _is_poisoned(self):
            _report("Path.write_text", self)
            raise AssertionError(f"mock 路径污染: {self!s:.200}")
        return _orig_wt(self, *a, **kw)

    def _wb(self, *a, **kw):
        if _is_poisoned(self):
            _report("Path.write_bytes", self)
            raise AssertionError(f"mock 路径污染: {self!s:.200}")
        return _orig_wb(self, *a, **kw)

    def _touch(self, *a, **kw):
        if _is_poisoned(self):
            _report("Path.touch", self)
            raise AssertionError(f"mock 路径污染: {self!s:.200}")
        return _orig_touch(self, *a, **kw)

    pathlib.Path.write_text = _wt
    pathlib.Path.write_bytes = _wb
    pathlib.Path.touch = _touch

    # --- os 级拦截：os.makedirs/os.mkdir/os.open 绕过 pathlib ---
    _orig_makedirs = os.makedirs
    _orig_osmkdir = os.mkdir
    _orig_osopen = os.open

    def _makedirs(name, *a, **kw):
        if _is_poisoned(name):
            _report("os.makedirs", name)
            raise AssertionError(f"mock 路径污染: {name!s:.200}")
        return _orig_makedirs(name, *a, **kw)

    def _osmkdir(path, *a, **kw):
        if _is_poisoned(path):
            _report("os.mkdir", path)
            raise AssertionError(f"mock 路径污染: {path!s:.200}")
        return _orig_osmkdir(path, *a, **kw)

    def _osopen(path, *a, **kw):
        if _is_poisoned(path):
            _report("os.open", path)
            raise AssertionError(f"mock 路径污染: {path!s:.200}")
        return _orig_osopen(path, *a, **kw)

    os.makedirs = _makedirs
    os.mkdir = _osmkdir
    os.open = _osopen
