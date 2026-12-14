"""分发面契约：wheel 内容与一键安装脚本。

这些断言不跑构建（构建由 `scripts/build_wheel.py` 当场自校验），只锁"声明面"
与"脚本形态"——它们失效时用户拿到的是**装得上但跑不起来**的包，而源码检出
一切正常，所以必须由测试而不是肉眼来守。
"""

from __future__ import annotations

import ast
import importlib.util
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, cast

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
PYPROJECT = REPO_ROOT / "pyproject.toml"
INSTALL_DIR = REPO_ROOT / "install"
STANDARDS_DIR = REPO_ROOT / "data" / "standards" / "production"


def _pyproject() -> dict[str, Any]:
    tomllib = pytest.importorskip("tomllib", reason="tomllib 为 3.11+ 标准库")
    with PYPROJECT.open("rb") as fh:
        return cast("dict[str, Any]", tomllib.load(fh))


def _load_installer() -> Any:
    """按文件路径加载 install/install.py——它不是包，装到别处也不会被 import 到。"""
    spec = importlib.util.spec_from_file_location(
        "fault_review_installer", INSTALL_DIR / "install.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class TestWheelContents:
    def test_standards_are_mapped_by_the_build_hook(self) -> None:
        """规范库的打包映射由 `hatch_build.py` 生成，**不在静态配置里**。

        原因：`force-include` 对不存在的源直接抛 `FileNotFoundError`，而公开仓
        把公司规范库 `.gitignore` 掉了 ⇒ `pip install -e` 会红在 setup 阶段。
        钩子按实际存在的文件生成映射，两种形态都能构建。

        本断言检查"钩子真的会映射每个存在的文件"——用临时目录起一个假源，
        不依赖仓库里当前是否真有规范库。
        """
        import importlib.util

        pytest.importorskip("hatchling", reason="构建钩子测试需要 hatchling")
        spec = importlib.util.spec_from_file_location("hb", REPO_ROOT / "hatch_build.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            prod = root / module.SOURCE_DIR
            prod.mkdir(parents=True)
            for name in ("a_standards.json", "b_standards.json"):
                (prod / name).write_text("{}", encoding="utf-8")
            hook = module.StandardsForceIncludeHook.__new__(module.StandardsForceIncludeHook)
            object.__setattr__(hook, "_BuildHookInterface__root", str(root))
            build_data: dict = {}
            hook.initialize("standard", build_data)

        force = build_data["force_include"]
        assert len(force) == 2, f"钩子未映射全部规范库：{force}"
        assert all(v.startswith("src/data/standards/production/") for v in force.values())

    def test_build_hook_is_registered(self) -> None:
        """钩子必须注册：留在静态配置里的话，公开仓构建必失败。"""
        hooks = _pyproject()["tool"]["hatch"]["build"].get("hooks", {})
        assert hooks.get("custom", {}).get("path") == "hatch_build.py"

    def test_no_static_force_include_left(self) -> None:
        """静态 force-include 会绕过钩子，重新引入"缺文件即失败"。"""
        wheel = _pyproject()["tool"]["hatch"]["build"]["targets"]["wheel"]
        assert "force-include" not in wheel


class TestEntryPoints:
    def test_both_user_facing_commands_are_declared(self) -> None:
        scripts = _pyproject()["project"]["scripts"]
        assert scripts.get("fault-review") == "src.cli.review_entry:main"
        assert scripts.get("fault-review-check") == "src.cli.review_check:app"


class TestInstallerFiles:
    def test_expected_files_exist(self) -> None:
        for name in ("install.py", "install.cmd", "uninstall.cmd", "README.md"):
            assert (INSTALL_DIR / name).is_file(), f"install/{name} 缺失"

    def test_no_powershell_installer(self) -> None:
        # 仓库没有 Pester 测试，Gate 5 的 PowerShell 覆盖率分支对任何 staged .ps1
        # 都硬阻断（coverage.xml 无处可来）。安装器因此留在 Python 里。
        assert list(INSTALL_DIR.glob("*.ps1")) == []

    @pytest.mark.parametrize(
        ("cmd", "extra"), [("install.cmd", ""), ("uninstall.cmd", "uninstall")]
    )
    def test_cmd_wrappers_call_the_python_module(self, cmd: str, extra: str) -> None:
        lines = [
            line
            for line in (INSTALL_DIR / cmd).read_text(encoding="ascii").splitlines()
            if not line.strip().lower().startswith("rem")
        ]
        text = "\n".join(lines)
        assert "%~dp0install.py" in text
        assert "exit /b %errorlevel%" in text
        assert "powershell" not in text.lower()
        if extra:
            assert f'"%~dp0install.py" {extra} %*' in text


def _shell_true_lines(tree: ast.AST) -> list[int]:
    """所有 `shell=True` 调用点的行号。"""
    offenders: list[int] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _calls_shell_true(node):
            offenders.append(node.lineno)
    return offenders


def _calls_shell_true(node: ast.Call) -> bool:
    return any(
        keyword.arg == "shell" and getattr(keyword.value, "value", None) is True
        for keyword in node.keywords
    )


class TestInstallerPathHandling:
    def test_never_uses_a_shell(self) -> None:
        # shell=True 会把带空格/中文的路径交给 cmd 二次解析。用 AST 只看调用点，
        # 免得解释原因的注释/文档字符串把自己判红。
        tree = ast.parse((INSTALL_DIR / "install.py").read_text(encoding="utf-8"))
        offenders = _shell_true_lines(tree)
        assert offenders == [], f"install/install.py 第 {offenders} 行用了 shell=True"

    def test_preserves_raw_path_and_value_kind(self) -> None:
        text = (INSTALL_DIR / "install.py").read_text(encoding="utf-8")
        # QueryValueEx 不展开 %VAR%，SetValueEx 沿用读到的 kind；
        # 换成展开读 + 固定 kind 会把用户 PATH 里的 %USERPROFILE% 写成死路径。
        assert "winreg.QueryValueEx" in text
        assert "winreg.SetValueEx" in text
        assert "REG_EXPAND_SZ" in text

    def test_shims_target_the_venv_console_scripts(self) -> None:
        installer = _load_installer()
        assert installer.SHIMS == {
            "fault-review.cmd": "fault-review.exe",
            "fault-review-check.cmd": "fault-review-check.exe",
        }
        body = installer.shim_body("fault-review.exe")
        # shim 必须相对自身定位 venv，且不能 cd：否则用户的 .env / output 会落到
        # 安装目录而不是调用处。
        assert body == '@"%~dp0..\\venv\\Scripts\\fault-review.exe" %*\r\n'
        assert "cd " not in body

    def test_uninstall_refuses_foreign_prefix(self) -> None:
        installer = _load_installer()
        assert installer.managed_prefix(Path("C:/Users/x/AppData/Local/fault-review"))
        assert not installer.managed_prefix(Path("C:/Users/x/AppData/Local/other"))


class TestPathEntryHelpers:
    def test_append_is_idempotent_and_case_insensitive(self) -> None:
        installer = _load_installer()
        raw = "C:\\Windows;%USERPROFILE%\\bin;"
        entry = "C:\\Users\\x\\AppData\\Local\\fault-review\\bin"
        once = installer.append_path_entry(raw, entry)
        assert once == "C:\\Windows;%USERPROFILE%\\bin;" + entry
        # 同一目录的大小写/尾斜杠变体也算已存在，避免重复追加
        assert installer.append_path_entry(once, entry.upper()) == once
        assert installer.append_path_entry(once, entry + "\\") == once

    def test_append_to_empty_path(self) -> None:
        installer = _load_installer()
        assert installer.append_path_entry("", "C:\\bin") == "C:\\bin"

    def test_remove_keeps_other_entries_untouched(self) -> None:
        installer = _load_installer()
        entry = "C:\\Users\\x\\AppData\\Local\\fault-review\\bin"
        raw = "C:\\Windows;%USERPROFILE%\\bin;" + entry + ";C:\\Last"
        assert installer.remove_path_entry(raw, entry) == "C:\\Windows;%USERPROFILE%\\bin;C:\\Last"
        # 不在里面的目录不动
        assert installer.remove_path_entry("C:\\Windows", entry) == "C:\\Windows"


class TestInterpreterDiscovery:
    def test_version_floor(self) -> None:
        installer = _load_installer()
        assert installer.version_ok((3, 10))
        assert installer.version_ok((3, 12))
        assert not installer.version_ok((3, 9))
        assert not installer.version_ok(None)

    def test_parse_version_ignores_noise(self) -> None:
        installer = _load_installer()
        assert installer.parse_version("warning: something\n3.12\n") == (3, 12)
        assert installer.parse_version("Py 3.12.4") is None
        assert installer.parse_version("") is None

    def test_newest_wheel_wins(self, tmp_path: Path) -> None:
        installer = _load_installer()
        old = tmp_path / "a-0.1.0-py3-none-any.whl"
        new = tmp_path / "b-0.2.0-py3-none-any.whl"
        old.write_bytes(b"old")
        new.write_bytes(b"new")
        os.utime(old, (1_000_000_000, 1_000_000_000))
        assert installer.newest_wheel(tmp_path) == new
        assert installer.newest_wheel(tmp_path / "missing") is None


class TestSdistExcludesLocalArtifacts:
    """sdist 不得把本地临时/缓存目录打进去（CI build 实测红过）。

    **失效形态值得记住**：hatchling 的 sdist 默认打包**整个仓库**，它**不读
    `.gitignore`**。于是任何人本地跑过 `pytest` 之后执行 `python -m build`，
    `.pytest-tmp/` 就会进 sdist——那里有测试自建的**悬空符号链接**，
    Python 3.14 的 `tarfile` 在解包校验阶段直接抛 `AbsoluteLinkError`：

        tarfile.AbsoluteLinkError: '.../.pytest-tmp/.../review_123.json'
                                  is a link to an absolute path

    当时 CI 的景象是 **9 个 job 全绿、只有 build 红**——因为 CI 的 checkout 是干净的，
    只有本地产物会让它红，很容易被误判成"构建工具的问题"。

    本测试只锁**声明面**（不跑构建），与文件里其余契约测试同口径。
    """

    def test_sdist_target_declares_excludes(self) -> None:
        sdist = _pyproject()["tool"]["hatch"]["build"]["targets"].get("sdist")
        assert sdist is not None, (
            r"sdist 未声明 exclude——hatchling 默认打包整个仓库（不读 .gitignore），"
            r"本地跑过 pytest 后 build 会因 .pytest-tmp 的悬空符号链接失败"
        )
        excludes = " ".join(sdist.get("exclude", []))
        for pattern in (".pytest-tmp", ".mypy_cache", ".ruff_cache", "output"):
            assert pattern in excludes, f"sdist exclude 漏了 {pattern!r}：{excludes}"

    def test_sdist_still_includes_sources_and_standards(self) -> None:
        """排除不能过度：源码与规范库必须仍在 include 里，否则发出去的包是空的。"""
        sdist = _pyproject()["tool"]["hatch"]["build"]["targets"]["sdist"]
        includes = " ".join(sdist.get("include", []))
        assert "src" in includes, "sdist 丢了源码"
        assert "data/standards/production" in includes, "sdist 丢了规范库"
