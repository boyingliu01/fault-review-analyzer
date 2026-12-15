"""#48 方案 A：规范库随 wheel 分发，安装态不再依赖 `STANDARDS_DATA_DIR`。

## 病灶（修复前）

`pyproject` 的 `[tool.hatch.build.targets.wheel] packages = ["src"]` 意味着 **wheel 里没有
`data/`**。pip 装完后 `_get_default_data_dir()` 按包位置推出的
`<site-packages>/data/standards/production` 必然不存在 ⇒ 规范匹配整块**静默为空**
（只有 manager.py 一行 WARNING）。外部团队 `pip install` 完拿不到规范库，却看不出坏了。

## 本文件锁三件事

1. **git 跟踪面**：两份 production `*_standards.json` 必须在索引里（否则 wheel 也无从打包）。
   且 `.gitignore` 的放开必须**精准**——cache.db / mock 仍被忽略。
2. **wheel 内容面**：构建出的 wheel 必须真的含这两份 JSON（force-include 生效）。
3. **安装态解析面**：`_get_default_data_dir()` 在"仓库根 data/ 不可达"时必须回落到
   **包内** `src/data/standards/production`（candidate #2），而不是返回一个不存在的目录。

⚠️ 第 2 条会**真跑一次 `python -m build --wheel`**（约数秒）。若 CI 环境无 `build`，该用例 skip
而非假绿——skip 是显式的"没验到"，比默默通过诚实。
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest

from tests.knowledge.conftest import (
    HAS_REAL_STANDARDS,
    HAS_TRACKED_STANDARDS,
    SKIP_REASON_REAL_STANDARDS,
)


def _pyproject() -> dict:
    """读 pyproject.toml。

    `tomllib` 是 **3.11+** 标准库，而本仓最低支持 3.10 —— 直接 import 会让整个文件
    在 3.10 上**收集期报错**（不是 skip）。用 `importorskip` 把"没有 tomllib"
    变成"跳过"，与 `tests/test_skill_docs_sync.py` 的既有做法一致。
    """
    tomllib = pytest.importorskip("tomllib", reason="读 pyproject 需要 3.11+ 的 tomllib")
    return tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))


REPO_ROOT = Path(__file__).resolve().parents[2]
PRODUCTION = REPO_ROOT / "data" / "standards" / "production"
STANDARDS_JSONS = [
    "data/standards/production/java_coding_standards.json",
    "data/standards/production/security_standards.json",
    # #51 REQ-6（v0.8.0）：数据库设计规范随 wheel 分发
    "data/standards/production/database_design_standards.json",
    # 2026-10-14：公司在线规范库各分册随 wheel 分发（fetch/parse_online_standards.py 链路）
    "data/standards/production/sql_development_standards.json",
    "data/standards/production/database_ops_standards.json",
    "data/standards/production/database_design_online_standards.json",
    "data/standards/production/java_runtime_standards.json",
    "data/standards/production/cpp_coding_standards.json",
    "data/standards/production/ios_coding_standards.json",
    "data/standards/production/android_coding_standards.json",
    "data/standards/production/rn_coding_standards.json",
    "data/standards/production/react_coding_standards.json",
    "data/standards/production/vue_coding_standards.json",
    "data/standards/production/framework_dev_standards.json",
]


def _git_ls_files(path: str) -> set[str]:
    out = subprocess.run(
        ["git", "ls-files", path],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return {line for line in out.stdout.splitlines() if line.strip()}


@pytest.mark.skipif(
    not HAS_TRACKED_STANDARDS,
    reason=SKIP_REASON_REAL_STANDARDS
    + '（本组断言的是"真实库已入库以便打包"，公开仓里前提不成立）',
)
class TestStandardsAreTracked:
    """#48 前置：规范库先入库，wheel 才谈得上打包。

    ⚠️ 本组**只在有真实库时执行**：公开仓里 production/ 被 .gitignore 排除，
    "是否入库"这个问题本身不适用——跳过它，比改成断言"被忽略"更诚实。
    """

    @pytest.mark.parametrize("rel", STANDARDS_JSONS)
    def test_production_json_is_tracked(self, rel: str) -> None:
        tracked = _git_ls_files("data/standards")
        assert rel in tracked, f"{rel} 不在 git 索引 ⇒ wheel 无法打包它（#48 方案 A 的前提）"

    def test_ignore_negation_is_precise(self) -> None:
        """放开只针对 production/*.json；cache.db 与 mock 必须仍被忽略。"""

        def ignored(rel: str) -> bool:
            r = subprocess.run(
                ["git", "check-ignore", "-q", rel],
                cwd=REPO_ROOT,
                capture_output=True,
            )
            return r.returncode == 0

        assert ignored("data/cache.db"), "cache.db 应仍被忽略（放开了就是数据泄漏面）"
        assert ignored("data/standards/mock/java_coding_standards.json"), (
            "mock 规范应仍被忽略——只有 production 那两份要分发"
        )


@pytest.mark.skipif(
    not HAS_REAL_STANDARDS,
    reason=SKIP_REASON_REAL_STANDARDS + "（wheel 里没有规范库时无法断言它被打包）",
)
class TestWheelBundlesStandards:
    """同时校验真实规范库是否被打进 wheel。

    公开仓里 wheel 不含任何真实规范——本组跳过，不是通过。
    """

    @pytest.fixture(scope="class")
    def wheel_names(self) -> list[str]:
        if importlib.util.find_spec("build") is None:
            pytest.skip("python -m build 不在环境，跳过 wheel 内容验证（skip ≠ 已验）")
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            r = subprocess.run(
                [sys.executable, "-m", "build", "--wheel", "--outdir", td],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
            )
            # ⚠️ Delphi architecture 第 1 轮 A2：`build` 在场却构建失败**不能 skip**——
            # 那正是打包回归本身（如 force-include 路径写错），skip 会把它伪装成"没验到"。
            # 只有"工具缺失"才是合法的 skip。故这里直接判失败并附 stderr。
            assert r.returncode == 0, f"wheel 构建失败（打包回归？）：{r.stderr[-800:]}"
            whl = next(Path(td).glob("*.whl"))
            return zipfile.ZipFile(whl).namelist()

    @pytest.mark.parametrize("name", STANDARDS_JSONS)
    def test_wheel_contains_bundled_copy(self, wheel_names: list[str], name: str) -> None:
        # 源 data/standards/production/x.json → 打进 src/data/standards/production/x.json
        bundled = "src/" + name
        assert bundled in wheel_names, (
            f"wheel 缺 {bundled} ⇒ pip 装完规范库为空（#48 病灶未修）。实测 wheel 内 standards 项："
            f"{[n for n in wheel_names if 'standards' in n and n.endswith('.json')]}"
        )


class TestInstalledModePathResolution:
    """安装态解析面：仓库根 data/ 不可达时**必须**回落到包内路径（#48 的核心分支）。"""

    def _resolve_with_fake_layout(
        self, monkeypatch, tmp_path: Path, *, repo_has_data: bool, pkg_has_data: bool
    ) -> Path:
        """把 manager 模块的"包位置"改指到临时目录，隔离地驱动两条候选分支。

        ⚠️ Delphi feasibility F1：原测试在 editable 安装下恒命中 candidate #1，
        **从不真正执行 candidate #2 分支**——它验的是环境状态而非回落机制。
        这里用 monkeypatch 把 `manager.__file__` 换成一个假布局里的路径，让
        `_get_default_data_dir()` 按我们设定的"仓库根有/无、包内有/无"四象限走位。
        """
        import src.knowledge.manager as manager_mod
        from src.knowledge.manager import StandardsManager

        monkeypatch.delenv("STANDARDS_DATA_DIR", raising=False)

        # 假布局：<root>/data/standards/production = candidate #1；
        #        <root>/src/data/standards/production = candidate #2（manager.py 在 <root>/src/knowledge）
        root = tmp_path / "fakepkg"
        here = root / "src" / "knowledge"
        here.mkdir(parents=True)
        repo_prod = root / "data" / "standards" / "production"
        pkg_prod = root / "src" / "data" / "standards" / "production"
        if repo_has_data:
            repo_prod.mkdir(parents=True)
            (repo_prod / "java_coding_standards.json").write_text('{"rules": []}', encoding="utf-8")
        if pkg_has_data:
            pkg_prod.mkdir(parents=True)
            (pkg_prod / "java_coding_standards.json").write_text('{"rules": []}', encoding="utf-8")

        fake_file = here / "manager.py"
        fake_file.write_text("", encoding="utf-8")
        monkeypatch.setattr(manager_mod, "__file__", str(fake_file))

        m = StandardsManager.__new__(StandardsManager)
        return m._get_default_data_dir()

    def test_prefers_repo_root_when_present(self, tmp_path: Path, monkeypatch) -> None:
        got = self._resolve_with_fake_layout(
            monkeypatch, tmp_path, repo_has_data=True, pkg_has_data=True
        )
        # 两条候选都以 .../data/standards/production 收尾，唯一区别是包内那条在 data 前多一层 src。
        parts = got.parts
        i = parts.index("data")
        assert parts[i:] == ("data", "standards", "production"), f"路径形态异常：{got}"
        assert parts[i - 1] != "src", (
            f"data 前出现了 src ⇒ 命中的是包内候选而非仓库根候选（应优先仓库根）：{got}"
        )

    def test_falls_back_to_package_when_repo_missing(self, tmp_path: Path, monkeypatch) -> None:
        """仓库根没有规范库 ⇒ 必须走包内候选（这正是 pip 安装态的真实形态）。"""
        got = self._resolve_with_fake_layout(
            monkeypatch, tmp_path, repo_has_data=False, pkg_has_data=True
        )
        parts = got.parts
        i = parts.index("data")
        assert parts[i:] == ("data", "standards", "production"), f"路径形态异常：{got}"
        assert parts[i - 1] == "src", f"data 前不是 src ⇒ 没走包内候选分支（#48 回落未生效）：{got}"
        assert any(got.glob("*_standards.json")), "回落到的包内目录里没有规范 ⇒ #48 未真正修好"

    def test_env_override_still_wins(self, tmp_path: Path, monkeypatch) -> None:
        """`STANDARDS_DATA_DIR` 仍是最高优先级出口（运维换库用）。"""
        from src.knowledge.manager import StandardsManager

        target = tmp_path / "custom"
        target.mkdir()
        (target / "x_standards.json").write_text('{"rules": []}', encoding="utf-8")
        monkeypatch.setenv("STANDARDS_DATA_DIR", str(target))
        m = StandardsManager.__new__(StandardsManager)
        assert m._get_default_data_dir() == target


class TestBuildHookHandlesMissingLibrary:
    """规范库缺席时**仍要能构建**（公开仓形态）。

    **这条来自一次真实的 CI 全红**：`force-include` 对不存在的源直接抛
    `FileNotFoundError: Forced include not found`，而公开仓把公司规范库
    `.gitignore` 掉了 ⇒ `pip install -e ".[dev-slim]"` 在 setup 阶段就失败，
    9 个 job 全部红在"装依赖"，没有一个跑到测试。

    修法是把映射移进 `hatch_build.py`，按实际存在的文件生成。本组只锁
    "钩子的判据正确"（不跑构建——构建已在本地双形态验证过）：
    有库时全部映射、没库时零映射。
    """

    def test_hook_registered(self) -> None:
        hooks = _pyproject()["tool"]["hatch"]["build"].get("hooks", {})
        assert hooks.get("custom", {}).get("path") == "hatch_build.py", (
            "构建钩子未注册——force-include 若留在静态配置里，公开仓构建必失败"
        )

    def test_static_force_include_is_gone(self) -> None:
        """静态 force-include 会绕过钩子，重新引入"缺文件即失败"。"""
        wheel = _pyproject()["tool"]["hatch"]["build"]["targets"]["wheel"]
        assert "force-include" not in wheel, (
            "wheel.force-include 又出现了——它对不存在的源直接抛错，公开仓会红"
        )

    def test_hook_maps_every_present_file(self, tmp_path: Path) -> None:
        """有库时：每个 `*_standards.json` 都要被映射到包内路径。"""
        build_data: dict = {}
        _run_hook(tmp_path, build_data, files=["a_standards.json", "b_standards.json"])
        force = build_data["force_include"]
        assert len(force) == 2
        assert all(v.startswith("src/data/standards/production/") for v in force.values())

    def test_hook_maps_nothing_when_absent(self, tmp_path: Path) -> None:
        """没库时：零映射，构建照常（不是"造个占位文件糊弄过去"）。"""
        build_data: dict = {}
        _run_hook(tmp_path, build_data, files=None)
        assert build_data.get("force_include", {}) == {}


def _seed(directory: Path, names: list[str]) -> None:
    """在临时目录里造一组占位 json 文件。"""
    directory.mkdir(parents=True, exist_ok=True)
    for name in names:
        (directory / name).write_text("{}", encoding="utf-8")


def _run_hook(
    root: Path,
    build_data: dict,
    *,
    files: list[str] | None,
    example_files: list[str] | None = None,
) -> None:
    """在临时目录里跑一次 build hook。`files=None` 表示不建 production 目录。

    直接调用 `initialize()` 是安全的：它只读 `self.root` 并改 `build_data`，
    不碰 hatchling 的 builder 状态。构造走真实的 `__init__`（hatchling 的
    `root` 是只读 property，`__new__` + 手工塞属性会失败）。
    """
    import importlib.util

    # hatchling 是**构建期**依赖，不在 dev-slim 里 ⇒ 没装时跳过而不是报错。
    pytest.importorskip("hatchling", reason="构建钩子测试需要 hatchling")
    spec = importlib.util.spec_from_file_location("hatch_build_ut", REPO_ROOT / "hatch_build.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    if files is not None:
        _seed(root / module.SOURCE_DIR, files)
    if example_files is not None:
        _seed(root / module.EXAMPLE_DIR, example_files)

    hook = module.StandardsForceIncludeHook.__new__(module.StandardsForceIncludeHook)
    # hatchling 的 root 是 property，底层存 `_root`；测试里直接设它。
    object.__setattr__(hook, "_BuildHookInterface__root", str(root))
    hook.initialize("standard", build_data)


class TestExampleLibraryAlwaysShips:
    """合成样例库必须**无条件**随包分发。

    **这条来自一次真实的发版事故**：v0.18.0 首次构建的 wheel 里两种库都没有——
    构建钩子只映射了 `data/standards/production/`（公开仓里不存在），
    忘了映射 `data/standards/example/`。于是公开仓装出来的包**完全没有规范可比**，
    用户看到的是"规范匹配为空"，而那是本仓最核心的能力之一。

    公开仓里 example 是唯一可用的规范库，所以它与 production 的映射语义**不同**：
    - example：存在即打包（我们自己的数据，不受外置影响）
    - production：存在才打包（公司资产，公开仓没有）
    """

    def test_hook_maps_example_library(self, tmp_path: Path) -> None:
        build_data: dict = {}
        _run_hook(tmp_path, build_data, files=None, example_files=["demo_coding_standards.json"])
        force = build_data["force_include"]
        assert any("standards/example" in v for v in force.values()), (
            f"合成样例库没被映射进 wheel：{force}——公开仓装出来将没有规范可比"
        )

    def test_example_mapped_even_without_production(self, tmp_path: Path) -> None:
        """公开仓形态（无 production）下，example 仍必须被打包。"""
        build_data: dict = {}
        _run_hook(tmp_path, build_data, files=None, example_files=["demo_coding_standards.json"])
        targets = list(build_data["force_include"].values())
        assert all("production" not in t for t in targets), "不该凭空映射 production"
        assert any("example" in t for t in targets)


class TestExampleLibraryFallback:
    """没有真实库时要回退到**合成样例**，而不是落到不存在的 mock。

    **这条来自一次发版事故的二次发现**：v0.18.0 修好了"合成库进 wheel"，
    但 `_get_default_data_dir()` 的探测链只认 `production/`——
    库在包里却**装载不到**，干净环境装完仍是"规范匹配为空"。

    "包装进去了"与"用得上"是两件事，必须分别验。
    """

    def _resolve_with_example_only(self, monkeypatch: Any, tmp_path: Path) -> Path:
        """建一个只有 `data/standards/example/` 的假布局，驱动探测。"""
        import importlib

        manager = importlib.import_module("src.knowledge.manager")
        fake_pkg = tmp_path / "pkg" / "src" / "knowledge"
        fake_pkg.mkdir(parents=True)
        fake_pkg.joinpath("__init__.py").write_text("", encoding="utf-8")
        example = tmp_path / "pkg" / "data" / "standards" / "example"
        example.mkdir(parents=True)
        (example / "demo_coding_standards.json").write_text("{}", encoding="utf-8")
        monkeypatch.setattr(manager, "__file__", str(fake_pkg / "manager.py"))
        monkeypatch.delenv("STANDARDS_DATA_DIR", raising=False)
        return manager.StandardsManager()._data_dir

    def test_falls_back_to_example_when_production_absent(
        self, monkeypatch: Any, tmp_path: Path
    ) -> None:
        resolved = self._resolve_with_example_only(monkeypatch, tmp_path)
        assert resolved.name == "example", (
            f"没有真实库时应回退到 example，实际解析到 {resolved}——公开仓装完会得到『规范匹配为空』"
        )

    def test_production_wins_over_example(self, monkeypatch: Any, tmp_path: Path) -> None:
        """两者都在时必须选 production：样例的规则内容是虚构的。"""
        import importlib

        manager = importlib.import_module("src.knowledge.manager")
        fake_pkg = tmp_path / "pkg" / "src" / "knowledge"
        fake_pkg.mkdir(parents=True)
        fake_pkg.joinpath("__init__.py").write_text("", encoding="utf-8")
        for sub in ("production", "example"):
            d = tmp_path / "pkg" / "data" / "standards" / sub
            d.mkdir(parents=True)
            (d / "x_standards.json").write_text("{}", encoding="utf-8")
        monkeypatch.setattr(manager, "__file__", str(fake_pkg / "manager.py"))
        monkeypatch.delenv("STANDARDS_DATA_DIR", raising=False)
        resolved = manager.StandardsManager()._data_dir
        assert resolved.name == "production", f"真实库在场时不该选样例，实际 {resolved}"
