"""依赖卫生回归测试 — 阻断"单任务链路被聚类依赖栈拖累"的复发。

背景：`src/analysis/__init__.py` 直接 re-export `ClusteringAnalyzer`，任何
`from src.analysis.<x> import ...` 都会先执行该 `__init__.py`。一旦
`src/analysis/clustering.py` 在顶层 `import hdbscan` / `sklearn`，单故障复盘
链路就会被拖进聚类依赖栈（skill 封装要求单任务安装不含这些包）。

⚠️ 那个模块本身已在 #60 删除（`src/` 内零读者的重复实现），但**本文件的锁不是**：
"单任务安装面不得拉起聚类族"是持续契约，读者换成了 `src/analysis/__init__.py` 现在
re-export 的那几个模块，以及将来任何新加进去的 re-export。所以这里的判据一律写成
"import 之后 `sys.modules` 里不许出现 FORBIDDEN_ON_SINGLE_TASK_PATH"，而不是
"某个文件不许 import hdbscan"——前者对未来的改动仍然判假，后者会随文件消失变空转。

必须在**子进程**中测：pytest 进程内其他测试模块早已把 hdbscan/sklearn 载入
sys.modules，在当前进程断言恒为假阴性。
"""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

if TYPE_CHECKING:
    from types import ModuleType
    from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]

# 单任务复盘链路不应引入的重型模块
FORBIDDEN_ON_SINGLE_TASK_PATH = (
    "hdbscan",
    "sklearn",
    "umap",
    "sentence_transformers",
    "torch",
)

# 上面那些 import 名对应的 pyproject 包名（声明层用这套名字比对）
HEAVY_DISTRIBUTION_NAMES = {
    "sentence-transformers",
    "hdbscan",
    "scikit-learn",
    "umap-learn",
}

_PROBE = """
import sys
import src.analyzer  # noqa: F401
loaded = {m.split('.')[0] for m in sys.modules}
print('\\n'.join(sorted(loaded)))
"""


def _top_level_modules_after_import(entry: str) -> set[str]:
    """导入指定入口后，子进程 sys.modules 中的顶层模块名集合。"""
    script = _PROBE.replace("import src.analyzer", entry)
    proc = subprocess.run(  # noqa: S603
        [sys.executable, "-c", script],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"import failed: {proc.stderr[-2000:]}"
    return {line.strip() for line in proc.stdout.splitlines() if line.strip()}


def _load_pyproject() -> dict[str, Any]:
    """读 pyproject.toml。

    `tomllib` 是 3.11+ 标准库而仓库最低支持 3.10，所以 skip 放在函数里而不是模块头：
    放模块头会把本文件的运行期边界测试一起 skip 掉，那些在 3.10 上照样能跑。
    """
    tomllib = pytest.importorskip("tomllib", reason="tomllib 为 3.11+ 标准库")
    with (REPO_ROOT / "pyproject.toml").open("rb") as fh:
        data: dict[str, Any] = tomllib.load(fh)
    return data


def _distribution_names(specs: list[str]) -> set[str]:
    """PEP 508 声明串 -> 归一化包名集合（丢掉版本区间与 marker，只留名字）。"""
    names: set[str] = set()
    for spec in specs:
        match = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", spec)
        if match:
            names.add(match.group(1).lower().replace("_", "-"))
    return names


_SKIPPED_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def _is_type_checking_if(node: ast.If) -> bool:
    """该 if 是不是 `if TYPE_CHECKING:`（或 `if typing.TYPE_CHECKING:`）。

    只跳过这一种 if：`try: import x / except ImportError` 在顶层是真运行期依赖。
    """
    test = node.test
    return (
        getattr(test, "id", None) == "TYPE_CHECKING"
        or getattr(test, "attr", None) == "TYPE_CHECKING"
    )


def _imported_roots(node: ast.AST) -> set[str]:
    """单个 AST 节点直接声明的第三方包根名（不含子节点）。"""
    if isinstance(node, ast.Import):
        return {alias.name.split(".")[0] for alias in node.names}
    if isinstance(node, ast.ImportFrom):
        return _import_from_roots(node)
    return set()


def _import_from_roots(node: ast.ImportFrom) -> set[str]:
    """`from x import y` 的根名；相对导入（`level > 0`）与无模块名的不算。"""
    if not node.module:
        return set()
    if node.level:
        return set()
    return {node.module.split(".")[0]}


def _eagerly_imported_modules(path: Path) -> set[str]:
    """模块**顶层**（import 时就会执行）的第三方包根名。

    递归但不进函数/类体：函数体内的 import 属懒加载，正是 skill 不装聚类族还能跑
    的机制。`if TYPE_CHECKING:` 分支也不算——它只在类型检查器眼里存在。
    反过来，`try: import x / except ImportError` 在顶层是真运行期依赖，所以只跳过
    TYPE_CHECKING 这一种 if，不按"是否在 if 里"一刀切。
    """
    out: set[str] = set()

    def collect(node: ast.AST) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, _SKIPPED_DEFS):
                continue
            if isinstance(child, ast.If) and _is_type_checking_if(child):
                continue
            out.update(_imported_roots(child))
            collect(child)

    collect(ast.parse(path.read_text(encoding="utf-8"), filename=str(path)))
    return out


class TestSingleTaskDependencyBoundary:
    """单任务分析入口不得引入聚类/embedding 重型依赖。"""

    # @test REQ-69-1 数据库模型变更证据（#51/#69）
    # @covers AC-69-1-1
    def test_import_analyzer_package_stays_light(self) -> None:
        loaded = _top_level_modules_after_import("import src.analyzer")

        offenders = sorted(mod for mod in FORBIDDEN_ON_SINGLE_TASK_PATH if mod in loaded)
        assert not offenders, (
            f"import src.analyzer 拉起了不该出现的重型依赖 {offenders}；"
            "请检查 src/analysis/__init__.py 的 re-export 链与子模块顶层 import"
        )

    def test_import_analysis_package_stays_light(self) -> None:
        """`src.analysis` 是被 re-export 污染的第一现场，单独锁死。"""
        loaded = _top_level_modules_after_import("import src.analysis")

        offenders = sorted(mod for mod in FORBIDDEN_ON_SINGLE_TASK_PATH if mod in loaded)
        assert not offenders, (
            f"import src.analysis 拉起了 {offenders}："
            "包 __init__ 的 eager re-export 会使子模块的延迟导入失效"
        )

    def test_import_review_entry_stays_light(self) -> None:
        """skill 分发入口（issue #26）单独锁一次：它才是最容易被装到团队机器上那份。

        断言对象是 `src.cli.review_entry` 而不是 `src.cli.commands.analyze`——
        团队用的命令只经过前者，入口自己引到什么才算它的真实依赖面。
        """
        loaded = _top_level_modules_after_import("import src.cli.review_entry")

        offenders = sorted(mod for mod in FORBIDDEN_ON_SINGLE_TASK_PATH if mod in loaded)
        assert not offenders, (
            f"fault-review 的入口拉起了 {offenders}；"
            "skill 只装核心依赖集，链路上任何一步都不该 require 聚类族"
        )

    def test_clustering_still_importable_on_demand(self) -> None:
        """反向保险：延迟导入不等于不可用，真正调用聚类时必须能拿到 hdbscan。

        #60 删掉的是 `src/analysis/clustering.py`（零读者的重复实现），聚类唯一事实源
        一直是 `src/clustering/analyzer.py::ClusterAnalyzer`——本锁跟着换到真实调用面，
        否则"惰性可用"这件事会随被删模块一起失去守护。
        """
        script = """
import sys
import numpy as np
import src.clustering
assert 'hdbscan' not in {m.split('.')[0] for m in sys.modules}
from src.clustering import ClusterAnalyzer
data = np.array([[float(i), float(i % 3)] for i in range(12)])
result = ClusterAnalyzer(min_cluster_size=3, min_samples=1).fit_predict(data)
assert 'hdbscan' in {m.split('.')[0] for m in sys.modules}
print(result.n_clusters)
"""
        proc = subprocess.run(  # noqa: S603
            [sys.executable, "-c", script],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, f"on-demand clustering broken: {proc.stderr[-2000:]}"


class TestNoDeadDeclaredDependencies:
    """声明的依赖必须真的被使用，删除传递依赖不能靠运气。"""

    def test_langchain_not_referenced(self) -> None:
        """langchain 已从 pyproject 移除，防止无凭据的死依赖回流。"""
        hits = [
            path.relative_to(REPO_ROOT).as_posix()
            for path in REPO_ROOT.glob("src/**/*.py")
            if "langchain" in path.read_text(encoding="utf-8")
        ]
        assert not hits, f"src/ 中不应再出现 langchain 引用: {hits}"

    #: sklearn 的引用在懒加载改造后有两种写法，都得认：普通 `from sklearn... import`
    #: 与 `import_optional("sklearn...")`。只认前一种会让本测试在 #26 的 extra 拆分
    #: 之后假性失败（包其实还在用，只是换了调用形式）。
    _SKLEARN_REF = re.compile(
        r"^\s*(?:from\s+sklearn[\w.]*\s+import|import\s+sklearn\b)"
        r"""|import_optional\(\s*['"]sklearn""",
        re.MULTILINE,
    )

    def test_sklearn_still_referenced_and_declared(self) -> None:
        """sklearn 被直接引用，就必须在 pyproject 中显式声明而非依赖传递。

        ⚠️ 它的正确归属是 `[batch]` extra，不是核心 `dependencies`
        （单故障复盘运行期不 import sklearn，判据见下面
        `TestDeclarationLayerMatchesRuntimeBoundary`）。修这条失败时**不要**把它
        加回核心集——那等于让每次 `pip install` 重新背上 torch。
        """
        hits = [
            path.relative_to(REPO_ROOT).as_posix()
            for path in REPO_ROOT.glob("src/**/*.py")
            if self._SKLEARN_REF.search(path.read_text(encoding="utf-8"))
        ]
        assert hits, (
            "前提失效：src/ 已不引用 sklearn，本测试与 [batch] 里的 scikit-learn 可一并删除"
        )

        # sklearn 现归于 [clustering]（2026-12-03 从 [batch] 拆出，见 pyproject 注释）；
        # [batch] 是它的超集（自查引用 [clustering] + [local-embedding]），所以两者
        # 任一包含都满足"被声明"这条判据——但必须**真的**在某一处，不能两边都没有。
        extras = _load_pyproject()["project"]["optional-dependencies"]
        declared = _distribution_names(extras["clustering"]) | _distribution_names(extras["batch"])
        assert "scikit-learn" in declared, (
            f"{hits} 引用 sklearn，但 [clustering] / [batch] 都未声明 scikit-learn"
        )


class TestExtraNamesInHintsAreDeclared:
    """提示给用户执行的 extra 名，必须是 pyproject 真声明过的那个。

    为什么单独锁：这类字符串的全部价值是"照着敲就能跑"。实测 `src/report/generator.py`
    的 Excel 缺件提示曾写 `pip install 'fault-review-analyzer[excel]'`，而仓库**从未声明过**
    `[excel]`（openpyxl 一直是核心依赖）⇒ 用户敲下去只得到
    `does not provide the extra 'excel'`，包没装上、也不知道该装什么。更糟的是那条分支带
    `# pragma: no cover`（依赖缺失场景），没有任何测试会因为它拼错名字而变红。

    覆盖面包含**动态拼出来**的那条：`optional_deps` 用 f-string 插 `{extra}`，字面量扫不到，
    所以另扫 `extra=` 的实参与带注解默认值。
    """

    _HINT = re.compile(r"fault-review-analyzer\[([A-Za-z0-9][A-Za-z0-9._-]*)\]")
    _EXTRA_KWARG = re.compile(r'\bextra\s*(?::[\w\[\] ]+)?=\s*"([A-Za-z0-9][A-Za-z0-9._-]*)"')

    def _scan_src_extra_names(self) -> set[tuple[str, str]]:
        """扫 src/ 下所有 `.py`，收集 (相对路径, extra 名字)。"""
        found: set[tuple[str, str]] = set()
        for path in REPO_ROOT.glob("src/**/*.py"):
            text = path.read_text(encoding="utf-8")
            rel = path.relative_to(REPO_ROOT).as_posix()
            for pattern in (self._HINT, self._EXTRA_KWARG):
                found.update((rel, match.group(1)) for match in pattern.finditer(text))
        return found

    def test_src_names_only_declared_extras(self) -> None:
        declared = set(_load_pyproject()["project"]["optional-dependencies"])
        found = self._scan_src_extra_names()

        assert found, (
            "前提失效：src/ 里已不出现任何 extra 名字，本测试与上面两条正则可一并删除"
            "（注意别只删断言留下空扫描——那是恒绿）"
        )
        undeclared = sorted(item for item in found if item[1] not in declared)
        assert not undeclared, (
            f"提示里出现的 extra 没在 pyproject 声明，用户照敲必然失败: {undeclared}；"
            f"已声明的 extras = {sorted(declared)}"
        )

    def test_hint_pattern_actually_catches_invented_extra(self) -> None:
        """方向性自证：`_HINT` 确实能抓出编造的名字，而不是恒 0 命中的摆设。

        上面的字面量扫描在当前树上 0 命中（`[excel]` 已改成点名核心依赖），所以这里用
        夹具文本单独证明这条判据**会**变红——同 `TestHookBodyMypyScope` 的做法。
        """
        fixture = "pip install 'fault-review-analyzer[excel]' 或 pip install openpyxl"
        assert self._HINT.findall(fixture) == ["excel"]
        assert "excel" not in set(_load_pyproject()["project"]["optional-dependencies"])

    def test_excel_hint_gives_a_runnable_action(self) -> None:
        """Excel 缺件提示必须给出真实可执行动作（openpyxl 是核心依赖，不是 extra）。"""
        text = (REPO_ROOT / "src" / "report" / "generator.py").read_text(encoding="utf-8")
        assert "[excel]" not in text, "提示不得指向未声明的 [excel] extra"
        assert "pip install openpyxl" in text, "缺件提示要点名该装的包"


class TestStarletteUpperBound:
    """starlette / httpx 必须钉住 <1.0 上界——只写下界等于把 major 升级交给运气。

    为什么这里锁的是"声明层有没有上界"，而不是某个具体测试的成败：
    `<1.0` 挡的是 **major 破坏性变更线**——starlette 最后一个 0.x 是 0.52.1，
    1.0.0 起是 breaking 线；httpx 同理（starlette 1.x 的 `full` extra 要求
    `httpx<0.29.0,>=0.27.0`，仍在 0.x 线内）。不钉上界，`pip install` 会在某天
    把运行时依赖拉到未评估过的大版本上，而**升级本身不报错**——失效要到运行期才显现，
    届时"哪个依赖动的"与"哪里坏了"之间没有可见联系。所以约束写在声明层：
    **删掉这里的上界 ⇒ 本类立刻变红**。

    ⚠️ 本类**只**锁声明层的上界存在性。它**不**声称"有了上界 ⇒ 某些测试就恢复"：
    本仓曾有一批 `TestClient` 测试同时红，事后实测其真因是 `NO_PROXY` 里的 `[::1]`
    被 httpx 解析成畸形代理键、在建 `httpx.AsyncClient()` 时抛
    `InvalidURL: Invalid port: ':1]'`（`src/api/server.py`），与 starlette 版本无关，
    `TestClient` 的 `base_url` 默认值也没有变。**别把上界与那批失败绑成因果**。

    为什么直接声明 `starlette` 而不是只给 `fastapi` 加上界：starlette 是 fastapi 的
    传递依赖，fastapi 0.139.2 只声明 `starlette>=0.46.0`（无上界），所以对 fastapi
    的约束表达不了对 starlette 的约束。显式列出来，pip 才会在解析时把 starlette 挡在 1.0 之前。
    """

    #: 需要上界的包名 -> 该包当前**唯一**可接受的排他上界。
    #: 只认 `,<1.0` 这一种写法：`<=0.52.1` 之类的等价写法也没问题，但得先改本表，
    #: 免得"换了个写法"被误判成"上界还在"。
    REQUIRED_UPPER_BOUNDS = {
        "starlette": "<1.0",
        "httpx": "<1.0",
    }

    def _core_spec(self, name: str) -> str:
        """取核心 dependencies 里某个包的完整 PEP 508 声明串（含版本区间）。"""
        specs: list[str] = _load_pyproject()["project"]["dependencies"]
        for spec in specs:
            if name in _distribution_names([spec]):
                return spec
        return ""

    @pytest.mark.parametrize("name", sorted(REQUIRED_UPPER_BOUNDS))
    def test_core_dependency_has_starlette_upper_bound(self, name: str) -> None:
        bound = self.REQUIRED_UPPER_BOUNDS[name]
        spec = self._core_spec(name)

        assert spec, (
            f"pyproject 的 [project] dependencies 里没有 `{name}`。"
            f"`{name}` 是 FastAPI 服务面的运行期依赖，必须显式声明并带 `{bound}` 上界"
            f"（它经由 fastapi 传递引入，只给 fastapi 加上界表达不了对它的约束）。"
            f'恢复方法：把它加回 dependencies 并写成 `"{name}>=<下界>,{bound}"`。'
        )
        assert bound in spec, (
            f"`{name}` 的声明是 {spec!r}，缺 `{bound}` 上界。"
            f"没有上界时解析器某天会把它拉到 1.x，即未评估成本的 major 升级；"
            f"这类漂移不在安装期报错，只在运行期以别处的表象暴露，"
            f'届时很难回溯到"是依赖动了"。恢复方法：把声明改回含 `{bound}`，'
            f'即 `"{name}>=<下界>,{bound}"`。'
        )

    def test_starlette_absent_from_optional_extras(self) -> None:
        """上界只写在核心集一处；extra 里再抄一份就是下次升级只改一边的漂移源。"""
        extras = _load_pyproject()["project"]["optional-dependencies"]
        offenders = sorted(
            extra for extra, specs in extras.items() if "starlette" in _distribution_names(specs)
        )
        assert not offenders, (
            f"optional-dependencies 的 {offenders} 里也声明了 starlette。"
            "版本区间只允许有一份事实源（核心 dependencies），"
            "两处各锁一个区间就是升级只改一边的那条漂移。"
        )

    def test_regression_rationale_is_recorded_in_pyproject(self) -> None:
        """`<1.0` 这种裸上界看起来像洁癖，没有理由注释就会被"顺手清理"掉。

        本类前两个测试锁的是**约束在不在**，这条锁的是**后人能不能看懂为什么**——
        后人看到 `starlette<1.0` 只会觉得是历史洁癖，删掉它不会立刻有任何红。
        注释只需说明**可证的事实**：1.0 是 major breaking 线、未评估迁移成本前不放开。
        """
        pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        assert '"starlette' in pyproject, (
            "pyproject 里找不到 starlette 的显式声明条目"
            "（若同类的上界断言已失败，本测试失败不代表新问题）"
        )
        assert "starlette" in pyproject and "<1.0" in pyproject, (
            "pyproject 里找不到 starlette 的 <1.0 约束（前置测试失败时本测试失败不代表新问题）"
        )
        assert "breaking" in pyproject.lower() or "major" in pyproject.lower(), (
            "pyproject 缺少说明 starlette 上界**为什么**存在的注释："
            "应说明 1.0 是 major breaking 线、未评估迁移成本前不放开（这是可证表述）。"
            "⚠️ 不要写「因为某批 TestClient 测试变红」之类的因果——那种归因已被实测推翻，"
            "写进去等于把错误结论制度化。不给可证理由的裸上界会被后来人当成多余约束删掉。"
        )


class TestSecretsPinMatchesBaseline:
    """detect-secrets 的版本锁必须与 `.secrets.baseline` 的 `version` 同源。

    守的是"升级只改一边"这半边漂移：`gen_secrets_baseline.py --check` 在工具版本 ≠
    基线版本时 exit 2，CI 的 security job 会直接红。

    ⚠️ 本测试**抓不到** 2026-09-18 那次五 job 全红的形态——那次锁的是
    `==1.5.47`，一个公共 PyPI 上不存在（本机一份无 dist-info 拷贝）的版本，
    `pip install -e ".[dev]"` 在任何纯净环境都装不出来，离线检查无从发现，
    只有 CI 的 setup-env 会红。口径见 pyproject 里那条锁上方的注释。
    """

    def test_detect_secrets_pin_equals_baseline_version(self) -> None:
        pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        pin = re.search(r'"detect-secrets==([^"]+)"', pyproject)
        assert pin, "pyproject 未以 `detect-secrets==X` 锁版本；不锁就会与基线 version 漂移"

        baseline_version = json.loads(
            (REPO_ROOT / ".secrets.baseline").read_text(encoding="utf-8")
        )["version"]
        assert pin.group(1) == baseline_version, (
            f"pyproject 锁 detect-secrets=={pin.group(1)}，但 .secrets.baseline 由 "
            f"{baseline_version} 生成；CI 的 --check 会 exit 2。"
            "升级 = 改锁 + 重跑 scripts/gen_secrets_baseline.py + git add"
        )


class TestSecretToolConsistencySelfCheck:
    """#46 AC3：`scripts/check_secret_tool_consistency.py` 必须真实判定三版本一致。

    与上面的 `TestSecretsPinMatchesBaseline` **互补而非重复**：那条只比
    "pyproject 锁 == 基线 version"，**不看本机实际装了什么**——而 #46 的病灶正是
    "本机那份工具有 dist-info 缺失、与锁定版本不是同一构建"。

    这里锁三件事：
    ① 脚本此刻对本仓必须判绿（否则 AC3 是空话）；
    ② 三条差异判据各自存在且**能判红**（用子进程 + 临时改写 pyproject/baseline 做反证，
       证明"改任一个即红"——只验绿等于没验，本仓前科见 AGENTS.md）；
    ③ 脚本不扫描文件（只读元数据），保证它能在开发循环里秒级跑。
    """

    SCRIPT = REPO_ROOT / "scripts" / "check_secret_tool_consistency.py"

    def test_self_check_script_exists(self) -> None:
        assert self.SCRIPT.is_file(), f"缺少 {self.SCRIPT}（#46 AC3 的承载体）"

    def test_self_check_passes_on_clean_tree(self) -> None:
        """干净树上必须 exit 0，且输出里三个版本都被打印出来。

        ⚠️ 与 `test_mypy_src_reports_no_unused_ignore` 同族问题：本测试要起子进程去
        读 `detect-secrets` 的元数据，git hook 里 xdist 并行时实测会被系统资源掐死
        （`WinError 1450`）。此时 returncode 非零，旧断言会把它误报成
        "三版本不一致"。先用脚本自己的输出特征区分"判红"与"没跑起来"。
        """
        result = subprocess.run(  # noqa: S603
            [sys.executable, str(self.SCRIPT)],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        output = result.stdout + result.stderr
        ran = "版本三方核对" in output or "三者一致" in output or "不一致" in output
        assert ran, (
            "自检脚本没有产生任何预期输出 —— 这是**环境故障**（多为并行跑测试时"
            f"系统资源不足），不是版本不一致：\nreturncode={result.returncode}\n{output}"
        )
        assert result.returncode == 0, (
            f"三版本一致性自检在干净树上失败（#46 AC3 未达成）：\n{output}"
        )
        assert "三者一致" in result.stdout, result.stdout

    def test_counterproof_pin_mismatch_goes_red(self, tmp_path: Path) -> None:
        """**反证①**：改 pyproject 的锁 → 必须判红（证明它真读锁定版本）。"""
        self._assert_mutation_goes_red(
            tmp_path,
            pyproject_old='"detect-secrets==1.5.0"',
            pyproject_new='"detect-secrets==1.5.99"',
        )

    def test_counterproof_baseline_mismatch_goes_red(self, tmp_path: Path) -> None:
        """**反证②**：改基线的 version → 必须判红（证明它真读基线版本）。"""
        baseline = json.loads((REPO_ROOT / ".secrets.baseline").read_text(encoding="utf-8"))
        original = baseline["version"]
        mutated = "1.5.99" if original != "1.5.99" else "1.5.98"
        self._assert_mutation_goes_red(
            tmp_path,
            baseline_old=f'"version": "{original}"',
            baseline_new=f'"version": "{mutated}"',
        )

    def _stage_mutation_tree(self, tmp_path: Path) -> Path:
        """把 pyproject / .secrets.baseline / 自检脚本拷进临时树，返回该树根。"""
        root = tmp_path / "repo"
        (root / "scripts").mkdir(parents=True)
        for name in ("pyproject.toml", ".secrets.baseline"):
            (root / name).write_text(
                (REPO_ROOT / name).read_text(encoding="utf-8"), encoding="utf-8"
            )
        (root / "scripts" / self.SCRIPT.name).write_text(
            self.SCRIPT.read_text(encoding="utf-8"), encoding="utf-8"
        )
        return root

    @staticmethod
    def _mutate_file(path: Path, old: str | None, new: str | None) -> bool:
        """把 `path` 里的 `old` 替换成 `new`；返回"是否真的变了"。

        两个值任一为 None 即视为"本次不改这个文件"，返回 False。
        锚点缺失直接判失败（避免空变异把反证变成恒绿）。
        """
        if old is None or new is None:
            return False
        text = path.read_text(encoding="utf-8")
        assert old in text, f"变异锚点缺失：{old}"
        path.write_text(text.replace(old, new), encoding="utf-8")
        return True

    def _assert_mutation_goes_red(
        self,
        tmp_path: Path,
        pyproject_old: str | None = None,
        pyproject_new: str | None = None,
        baseline_old: str | None = None,
        baseline_new: str | None = None,
    ) -> None:
        """在临时副本树上做变异并断言判红（**不动真实仓库文件**）。

        做法：把 pyproject / .secrets.baseline / 脚本三者拷进 tmp 目录，保持它们的
        相对位置（脚本用 `Path(__file__).parent.parent` 找仓库根），再跑变异副本。
        """
        root = self._stage_mutation_tree(tmp_path)
        changed = [
            self._mutate_file(root / "pyproject.toml", pyproject_old, pyproject_new),
            self._mutate_file(root / ".secrets.baseline", baseline_old, baseline_new),
        ]
        assert any(changed), "本测试未施加任何变异——反证不成立"

        result = subprocess.run(  # noqa: S603
            [sys.executable, str(root / "scripts" / self.SCRIPT.name), "--quiet"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert result.returncode != 0, (
            f"改动了版本却仍判绿 ⇒ 自检是摆设（#46 AC3 的反证失败）：\n"
            f"{result.stdout}\n{result.stderr}"
        )
        assert "不一致" in (result.stdout + result.stderr), (
            "判红了但没给出'不一致'的判据文案，读者无从处置"
        )

    def test_self_check_does_not_scan_the_tree(self) -> None:
        """文本锁：自检只读元数据（不得调用 detect-secrets scan），保证秒级。"""
        source = self.SCRIPT.read_text(encoding="utf-8")
        code_lines = [line for line in source.splitlines() if not line.lstrip().startswith("#")]
        joined = "\n".join(code_lines)
        assert "subprocess" not in joined, (
            "自检引入了子进程调用；它应只读元数据（importlib.metadata + json），"
            "全树扫描交给 gen_secrets_baseline.py --check"
        )
        assert "scan" not in joined.replace("check_secret_tool_consistency", ""), (
            "自检里出现了 scan 调用——那会把 4-5 分钟的全树扫描带进开发循环"
        )


class TestDeclarationLayerMatchesRuntimeBoundary:
    """声明层必须与运行期边界一致——只改 import 不改 pyproject 等于没瘦身。

    批次 2 把聚类族改成函数内懒加载后，`import src.cli.review_entry` 的运行期依赖
    实测只剩 pandas；但 `dependencies` 里那四行声明还在，`pip install` 照旧经
    sentence-transformers 拖进 torch。对外分发的包里，用户感知到的"依赖"是 pip
    装了什么，不是 src/ 里写了什么，所以这半边得单独锁。
    """

    #: 归一化后的重依赖包名（`scikit-learn` 归一后就是它自己，无需特殊处理）
    _HEAVY = {n.lower().replace("_", "-") for n in HEAVY_DISTRIBUTION_NAMES}

    def test_core_dependencies_do_not_carry_clustering_stack(self) -> None:
        core = _distribution_names(_load_pyproject()["project"]["dependencies"])
        offenders = sorted(self._HEAVY & core)
        assert not offenders, (
            f"核心 dependencies 又出现了 {offenders}。单个故障复盘运行期不 import 它们，"
            "留在核心集等于让每个安装方白装 torch（实测 ~2GB）。"
            "需要聚类/本地向量通道请装 [batch]，不要加回这里。"
        )

    def test_clustering_extra_is_exactly_the_three_cpu_packages(self) -> None:
        """`[clustering]` 只放聚类三件——**不含** sentence-transformers。

        2026-12-03 拆分：`sentence-transformers` 会拉整套 torch + CUDA（实测 4.1 GB），
        而它只在 `EMBEDDING_PROVIDER=local` 时懒加载。把两者绑在一起，等于让每个
        "只要聚类"的人背 4 GB。现在：
          · `[clustering]` = hdbscan / scikit-learn / umap-learn（纯 CPU，约 250 MB）
          · `[local-embedding]` = sentence-transformers（含 torch）
          · `[batch]` = 两者之和（向后兼容，含义不变）
        本测试锁"三件"和"不得混入 sentence-transformers"两条。
        """
        extras = _load_pyproject()["project"]["optional-dependencies"]
        declared = _distribution_names(extras["clustering"])
        expected = self._HEAVY - {"sentence-transformers"}
        assert declared == expected, (
            f"[clustering] 现为 {sorted(declared)}，期望 {sorted(expected)}。"
            "多了会把无关包绑在聚类组上，少了会在某个懒加载点缺件"
            "（缺件时报错文案里的 extra 名也会失真）。"
        )
        assert "sentence-transformers" not in declared, (
            "sentence-transformers 必须留在 [local-embedding]：它会把 torch+CUDA（4.1 GB）"
            "拖进纯 CPU 聚类场景"
        )

    def test_batch_extra_stays_backward_compatible(self) -> None:
        """`[batch]` 必须仍是"聚类 + 本地向量"的并集（既有安装指引依赖它）。"""
        extras = _load_pyproject()["project"]["optional-dependencies"]
        batch = _distribution_names(extras["batch"])
        assert batch == {"fault-review-analyzer"}, (
            f"[batch] 应只由自查引用组成，现为 {sorted(batch)}；"
            "直接罗列包名会让版本区间出现第二份事实源"
        )
        refs = {spec.lower() for spec in extras["batch"]}
        assert refs >= {
            "fault-review-analyzer[clustering]",
            "fault-review-analyzer[local-embedding]",
        }, f"[batch] 未同时引用 clustering 与 local-embedding：{refs}"

    def test_dev_extras_inherit_versions_from_batch_and_ui_extras(self) -> None:
        """dev 要能跑聚类与 UI 测试，但版本区间只能各有一份事实源。

        CI 用 `pip install -e ".[dev]"`，所以 dev 必须拿到 batch 四件 + streamlit/plotly
        （tests/ui/ 顶层 `from streamlit.testing.v1 import AppTest`，缺了 CI 收集期就红）；
        同时 dev 里不许再逐条写一遍——两处各锁一个区间，就是下次升级只改一边的那条漂移。
        """
        extras = _load_pyproject()["project"]["optional-dependencies"]
        dev: list[str] = extras["dev"]
        self_referencing = [
            spec
            for spec in dev
            if spec.lower()
            .replace("_", "-")
            .startswith(("fault-review-analyzer[batch]", "fault-review-analyzer[ui]"))
        ]
        assert {s.lower() for s in self_referencing} >= {
            "fault-review-analyzer[batch]",
            "fault-review-analyzer[ui]",
        }, (
            "dev 未同时通过 `fault-review-analyzer[batch]` 与 `fault-review-analyzer[ui]` "
            "自查引用两组；改用手抄会让版本区间出现第二份事实源，"
            "丢 [ui] 则 CI 的 tests/ui 收集期直接 ImportError"
        )
        dup = sorted((self._HEAVY | {"streamlit", "plotly"}) & _distribution_names(dev))
        assert not dup, f"dev 里又逐条声明了 {dup}，请删掉并依赖上面的自查引用"

    def test_optional_stack_is_never_imported_at_module_top_level(self) -> None:
        """懒加载范式本身也要锁：任何一处退回顶层，skill 的入口就当场 ImportError。

        反证过：把 `from umap import UMAP` 挪回 `src/visualization/cluster_scatter.py`
        顶层，本测试立即变红。
        """
        offenders: list[str] = []
        for path in sorted((REPO_ROOT / "src").rglob("*.py")):
            eager = _eagerly_imported_modules(path) & set(FORBIDDEN_ON_SINGLE_TASK_PATH)
            if eager:
                offenders.append(f"{path.relative_to(REPO_ROOT).as_posix()} -> {sorted(eager)}")
        assert not offenders, (
            "以下文件在模块顶层 require 了可选组：\n  "
            + "\n  ".join(offenders)
            + "\n顶层 import 会让未装 [batch] 的安装直接崩在 import 上；"
            "请改用 `src.utils.optional_deps.import_optional(...)`，"
            "它会在缺件时给出该跑哪条 pip 命令。"
        )

    def test_review_single_entry_point_is_registered(self) -> None:
        """#26 的交付形态是"pip 包 + 一个命令"，入口没注册就等于没分发面。

        v0.7.0 命令名迁移（fault-review-single → fault-review）后主名断言换成
        fault-review；v0.8.0（#69）起 deprecated 别名 fault-review-single 已移除，
        只保主名与 fault-review-check 两个入口。
        """
        scripts = _load_pyproject()["project"]["scripts"]
        assert scripts.get("fault-review") == "src.cli.review_entry:main", (
            f"fault-review 当前指向 {scripts.get('fault-review')!r}；"
            "skill 的使用说明与 SKILL.md 都按这个命令名写，改指向得同步文档"
        )
        assert "fault-review-single" not in scripts, (
            "deprecated 别名 fault-review-single 已在 v0.8.0（#69）移除，不得回潮"
        )


class TestCodecovStepIsNotAVacuousGate:
    """#47：CI 里不许存在"无 token + 失败不阻塞"的覆盖率上传中间态。

    实测缺陷：`codecov/codecov-action@v4`（`ci.yml:69`）没传 `token`。tokenless 上传
    只对**公共仓库**开放，本仓 private ⇒ 这一步**从合并进来那天起就没成功过一次**，
    且不可能成功。而 job 结论仍是 `success`，因为 `fail_ci_if_error: false` 把结构性
    失败也吞掉了（实测日志：`Token required - not valid tokenless upload`）。

    两种合法终态，**只有两种**：
      A. 该步骤不存在（覆盖率判定全在 `Run tests` 里由 pytest-cov 本地完成）；
      B. 该步骤存在，且**同时**带 `token: ${{ secrets.CODECOV_TOKEN }}` 与
         `fail_ci_if_error: true`。
    「存在 + 无 token」或「存在 + fail_ci_if_error: false」都判红——那正是把
    "真去接 Codecov 时 token 配错"也一并吞成绿色的形态。

    本机取 A（2026-10-03）：`gh` 未认证、`CODECOV_TOKEN` 不在环境中，
    选 B 等于承诺一个**无法验证**的能力——本仓刚清理完一批"从没真正跑过"的门禁，
    不该再添一个。
    """

    CI = REPO_ROOT / ".github" / "workflows" / "ci.yml"

    def _codecov_step_bodies(self) -> list[str]:
        """本仓 ci.yml 里**实际调用** codecov action 的步骤块（判据见 `_codecov_blocks`）。"""
        return _codecov_blocks(self.CI)

    def test_no_vacuous_codecov_step(self) -> None:
        offenders = [
            b.strip() for b in self._codecov_step_bodies() if not _codecov_step_is_valid(b)
        ]
        assert not offenders, (
            "CI 里存在「无 token 或失败不阻塞」的 codecov 上传步骤（#47）：\n"
            + "\n---\n".join(offenders)
            + "\n合法终态只有两种：①该步骤不存在；②带 "
            "`token: ${{ secrets.CODECOV_TOKEN }}` **且** `fail_ci_if_error: true`。"
            "「无 token + 失败不阻塞」会让结构性失败永远变绿，"
            "与「上传服务抖动不该阻塞门禁」的原意相反。"
        )

    def test_coverage_gate_still_has_teeth(self) -> None:
        """#47 验收④：删掉上传步骤后，覆盖率门禁必须仍然在位。

        阈值判定的唯一事实源是 pyproject 的 `fail_under`（pytest-cov 自动读取），
        由 `Run tests` 该步本地完成 —— 断言那一步确实带 `--cov=src`。
        """
        text = self.CI.read_text(encoding="utf-8")
        assert "--cov=src" in text, "ci.yml 里没有 --cov=src；覆盖率门禁被连带删掉了（#47 不允许）"
        # `fail_under` 只允许出现在**注释**里（说明阈值来源）；出现可执行的赋值/参数
        # 即为双写漂移（历史上 pyproject=79.9 而文档宣称 80% 就是这么来的）。
        code_lines = [
            line
            for line in text.splitlines()
            if not line.lstrip().startswith("#") and "fail_under" in line
        ]
        assert not code_lines, (
            "ci.yml 的非注释行里出现了 fail_under —— 阈值只允许有一份事实源"
            f"（pyproject）：{code_lines}"
        )
        pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        assert "fail_under" in pyproject, (
            "覆盖率阈值从 pyproject 消失 —— pytest-cov 将不再有任何阈值"
        )

    def test_no_dangling_comment_promising_upload(self) -> None:
        """#47 验收③：不留「只在矩阵的一个版本上传」这类许诺无实体的文案。"""
        text = self.CI.read_text(encoding="utf-8")
        assert "只在矩阵的一个版本上传" not in text, (
            "ci.yml 仍留着说明「只在 3.12 上传」的注释，但该步骤已不存在 —— "
            "注释在许诺一个不存在的能力，读者会以为平台侧有覆盖率历史曲线"
        )

    def test_counterproof_vacuous_step_would_be_caught(self, tmp_path: Path) -> None:
        """**反证**：把"无 token + 失败不阻塞"的步骤塞回去，本锁必须判红。

        没有这条，上面那条断言可能只是"文件里没有 codecov 字样"的同义反复——
        而本仓的教训正是"门禁从没报过红，先证明它真会红"。
        """
        offenders = self._offenders_for(
            self._with_step_appended(
                "\n    - name: Upload coverage\n"
                "      uses: codecov/codecov-action@v4\n"
                "      with:\n"
                "        files: ./coverage.xml\n"
                "        fail_ci_if_error: false\n",
                tmp_path,
            )
        )
        assert offenders, (
            "无 token + 失败不阻塞的上传步骤**没有被判红** ⇒ 本锁是摆设（#47 反证失败）"
        )

    def test_counterproof_token_but_failures_not_blocking_is_caught(self, tmp_path: Path) -> None:
        """**反证②**：加了 token 但仍 `fail_ci_if_error: false` 也必须判红。

        这正是 #47 影响②：真去接 Codecov 时 token 配错同样只打印错误然后变绿。
        """
        offenders = self._offenders_for(
            self._with_step_appended(
                "\n    - name: Upload coverage\n"
                "      uses: codecov/codecov-action@v4\n"
                "      with:\n"
                "        token: ${{ secrets.CODECOV_TOKEN }}\n"
                "        files: ./coverage.xml\n"
                "        fail_ci_if_error: false\n",
                tmp_path,
            )
        )
        assert offenders, (
            "带 token 但失败不阻塞的步骤没有被判红 ⇒ 无法阻止「配错 token 也变绿」（#47 影响②）"
        )

    def test_counterproof_proper_step_would_pass(self, tmp_path: Path) -> None:
        """**正向对照**：带 token + `fail_ci_if_error: true` 的步骤必须**放行**。

        证明本锁判的是"配置对不对"，不是"有没有 codecov 字样"（后者会把合法终态 B
        也一起拦掉，等于强迫所有人都只能选 A）。
        """
        offenders = self._offenders_for(
            self._with_step_appended(
                "\n    - name: Upload coverage\n"
                "      uses: codecov/codecov-action@v4\n"
                "      with:\n"
                "        token: ${{ secrets.CODECOV_TOKEN }}\n"
                "        files: ./coverage.xml\n"
                "        fail_ci_if_error: true\n",
                tmp_path,
            )
        )
        assert not offenders, (
            "合法终态 B（带 token + fail_ci_if_error: true）被误拦 ⇒ 本锁判的是字样"
            f"而不是配置：{offenders}"
        )

    _ANCHOR = '      run: pytest tests/ -m "not e2e" --cov=src --cov-report=xml --cov-report=term\n'

    def _with_step_appended(self, step: str, tmp_path: Path) -> Path:
        """把给定步骤块追加到 `Run tests` 之后，落到临时文件，返回其路径。"""
        text = self.CI.read_text(encoding="utf-8")
        assert self._ANCHOR in text, "变异锚点缺失：Run tests 步骤的命令行"
        fake = tmp_path / "ci.yml"
        fake.write_text(text.replace(self._ANCHOR, self._ANCHOR + step, 1), encoding="utf-8")
        return fake

    @staticmethod
    def _offenders_for(ci_path: Path) -> list[str]:
        """对给定 ci.yml 路径求"不合法 codecov 步骤"清单（与主断言同一判据）。"""
        return [b for b in _codecov_blocks(ci_path) if not _codecov_step_is_valid(b)]


def _codecov_blocks(ci_path: Path) -> list[str]:
    """切出 ci.yml 里**实际调用** codecov action 的步骤块。

    ⚠️ 判据落在 `uses: codecov/...` 上，**不能**只是"块里出现了 codecov 字样"——
    删掉该步骤后注释里仍会写着为什么删（#47 可追溯性），用字样匹配会把注释块当成
    "仍存在上传步骤"，测试永远红。这正是本仓清理的同族病灶：
    判据比它要判的东西宽，就会得出与事实相反的结论。

    切法：以 `- ` 步骤项起头，到下一个**同一缩进的** `- ` 项为止（YAML 里 job 名
    顶格、步骤 4 空格、步骤内 `- uses:` 6 空格，层级不同）。
    """
    blocks: list[str] = []
    current: list[str] = []
    current_indent: int | None = None
    for line in ci_path.read_text(encoding="utf-8").splitlines():
        is_start, indent = _is_step_start(line, current_indent)
        if is_start:
            blocks.append("\n".join(current))
            current = [line]
            current_indent = indent
        else:
            current.append(line)
    blocks.append("\n".join(current))
    return [b for b in blocks if re.search(r"^\s*uses:\s*codecov/", b, re.MULTILINE)]


def _is_step_start(line: str, current_indent: int | None) -> tuple[bool, int]:
    """该行是否是一个新的步骤项起点；返回 (是否起点, 该行缩进)。"""
    stripped = line.lstrip()
    indent = len(line) - len(stripped)
    is_start = stripped.startswith("- ") and (current_indent is None or indent == current_indent)
    return is_start, indent


def _codecov_step_is_valid(block: str) -> bool:
    """codecov 步骤是否"真能传上去且失败会阻塞"：带 token 且 fail_ci_if_error: true。"""
    return "secrets.CODECOV_TOKEN" in block and "fail_ci_if_error: true" in block


def _mypy_actually_ran(combined: str) -> bool:
    """输出里是否出现 mypy 自己的特征串（用来区分"判红"与"没跑起来"）。

    mypy 任何真实输出都含 `: error:` / `: note:` / `Success:` / `Found N error` 之一，
    或显式打印了它自己的版本/用法。子进程被系统资源掐死时这四类都不会出现。
    """
    markers = (": error:", ": note:", "Success:", "error:", "mypy")
    return any(m in combined for m in markers)


class TestDeadTypeIgnoresAreGated:
    """#42：失效的 `# type: ignore` 必须被 CI type 门禁挡住，而不是靠人工清理。

    病灶：`src/report/generator.py` 与 `src/api/__init__.py` 里有一批
    `# type: ignore[import-untyped]` / `[union-attr]` / `[assignment]`，其中
    `openpyxl` 的几条在 `[[tool.mypy.overrides]]` 已 `ignore_missing_imports`
    之后**完全冗余**。它们不会让真实错误漏报，但会让读代码的人以为这里有类型问题。

    本类锁三件事：
      ① `warn_unused_ignores = true` 在 pyproject 里（否则下一条无从谈起）；
      ② 该开关**真的生效**——即 `mypy src/` 零 error（含 unused-ignore）；
      ③ **反证**：人为塞一个失效 ignore 进去，mypy 必须报 `unused-ignore`（判据不空转）。
    """

    PYPROJECT = REPO_ROOT / "pyproject.toml"
    SOURCE_FILES = ("src/report/generator.py", "src/api/__init__.py")

    @staticmethod
    def _tomllib() -> ModuleType:
        """按**函数内** `importorskip` 取 `tomllib` —— 本仓已定案的 3.10 兼容写法。

        `tomllib` 是 **3.11+** 标准库，本仓最低支持 3.10。直接 `import tomllib` 会让本类
        两个用例在 3.10 上以 `ModuleNotFoundError` **失败**（CI test (3.10) 实测 4 failed
        里这 2 条就是），而模块头 `importorskip` 会让整文件**静默消失**。故在函数内取。
        """
        module = pytest.importorskip(
            "tomllib", reason="tomllib 为 3.11+ 标准库，3.10 上跳过读 pyproject 的判据"
        )
        return cast("ModuleType", module)

    def test_warn_unused_ignores_is_enabled(self) -> None:
        tomllib = self._tomllib()

        with self.PYPROJECT.open("rb") as fh:
            data = tomllib.load(fh)
        assert data["tool"]["mypy"].get("warn_unused_ignores") is True, (
            "pyproject 里 `[tool.mypy] warn_unused_ignores` 不是 true —— "
            "死豁免会重新开始堆积（#42）"
        )

    def test_no_strict_mode_snuck_in(self) -> None:
        """#42 明确只开这一个开关：`strict = true` 会一次放出大批新错误。

        与"清死豁免"混在一起就无法判断每条改动是否必要，故本批**禁止**它。
        要上 strict 必须另立 issue 并单独出证据。
        """
        tomllib = self._tomllib()

        with self.PYPROJECT.open("rb") as fh:
            data = tomllib.load(fh)
        assert data["tool"]["mypy"].get("strict") is not True, (
            "`strict = true` 被顺手加进来了 —— #42 的范围只是清死豁免并开 "
            "`warn_unused_ignores`；上 strict 请另立 issue（会一次放出大批新错误）"
        )

    def test_mypy_src_reports_no_unused_ignore(self) -> None:
        """② 开关真的生效：`mypy src/` 必须零 error。

        ⚠️ **必须把"mypy 报了错"与"mypy 根本没跑起来"分开判**：git hook 里用 xdist
        并行跑全量时，本测试要起一个重型子进程，实测会撞上
        `OSError: [WinError 1450] 系统资源不足`——此时 mypy 的 returncode 也是非零，
        旧断言会把它误报成"存在类型错误"，读者会去翻根本不存在的 unused-ignore。
        所以先看输出里有没有 mypy 的特征串；没有就说明是环境故障，直接说明。
        """
        proc = subprocess.run(  # noqa: S603
            [sys.executable, "-m", "mypy", "src/"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        combined = proc.stdout + proc.stderr
        unused = [ln for ln in combined.splitlines() if "unused-ignore" in ln]
        assert not unused, (
            "`mypy src/` 仍报未使用的 type: ignore（#42 未清干净）：\n  " + "\n  ".join(unused)
        )
        if proc.returncode != 0:
            assert _mypy_actually_ran(combined), (
                "mypy 子进程非零退出，但输出里没有任何 mypy 特征串 —— "
                "这是**环境故障**（多为并行跑测试时系统资源不足），"
                "不是类型错误。请在资源空载时重跑本测试确认：\n"
                f"returncode={proc.returncode}\n{combined[-2000:]}"
            )
        assert proc.returncode == 0, f"`mypy src/` 非零退出：\n{combined[-2000:]}"

    def test_counterproof_a_dead_ignore_would_be_caught(self, tmp_path: Path) -> None:
        """**反证**：塞一个失效 ignore，mypy 必须当场报 `unused-ignore`。

        没有这条，"mypy src/ 零 error"可能只是因为开关没生效而看起来全绿
        ——本仓清理的正是一批"从没报过红"的门禁。
        """
        probe = tmp_path / "probe_dead_ignore.py"
        # `openpyxl` 已在 overrides 里 ignore_missing_imports ⇒ 这个 ignore 必然失效。
        # 同时满足本仓 disallow_untyped_defs：给函数加全注解。
        probe.write_text(
            "import openpyxl  # type: ignore[import-untyped]\n"
            "\n"
            "\n"
            "def _probe() -> None:\n"
            "    return None\n",
            encoding="utf-8",
        )
        proc = subprocess.run(  # noqa: S603
            [
                sys.executable,
                "-m",
                "mypy",
                "--warn-unused-ignores",
                "--no-error-summary",
                str(probe),
            ],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        combined = proc.stdout + proc.stderr
        assert "unused-ignore" in combined, (
            "人为塞入的失效 `# type: ignore[import-untyped]` **没有**被 mypy 报出来 ⇒ "
            f"本门禁的判据是空转的（#42 反证失败）。mypy 输出：\n{combined[-1500:]}"
        )

    @staticmethod
    def _lines_with_purged_codes(rel: str, purged_codes: tuple[str, ...]) -> list[str]:
        """`rel` 里带 `type: ignore` 且命中已清除错误码的行（含行号）。"""
        out: list[str] = []
        for lineno, line in enumerate(
            (REPO_ROOT / rel).read_text(encoding="utf-8").splitlines(), 1
        ):
            if "type: ignore" in line and any(code in line for code in purged_codes):
                out.append(f"{rel}:{lineno}: {line.strip()}")
        return out

    def test_source_files_have_no_dead_type_ignore(self) -> None:
        """③ 文本锁：这两个文件里不该再有 `[import-untyped]` / `[union-attr]` 这类
        **已证实失效**的豁免。

        ⚠️ 不能笼统断言"零个 `# type: ignore`"——`src/report/generator.py:1230`
        的 `# type: ignore[attr-defined]` 是**活的**（jinja2 的 `Template.source`
        无类型标注，mypy 确实需要它；实测 `warn_unused_ignores` 不报它）。
        把活豁免一起禁掉会逼出真实的类型错误，那不是 #42 的目标。

        故按**错误码白名单**判：本批清掉的三个码不得回归。新增的其它码若确实是
        活的，允许存在。
        """
        purged_codes = ("[import-untyped]", "[union-attr]", "[assignment]")
        offenders = [
            line
            for rel in self.SOURCE_FILES
            for line in self._lines_with_purged_codes(rel, purged_codes)
        ]
        assert not offenders, "本批已清除的失效豁免又出现了（#42 回退）：\n  " + "\n  ".join(
            offenders
        )

    def test_live_type_ignore_is_still_allowed(self) -> None:
        """正向对照：**活的** ignore 不该被本门禁误伤。

        `generator.py:1230` 的 `[attr-defined]` 是真实需要的。若把它也判红，
        门禁就会逼开发者删掉一个必要豁免，从而暴露出真实类型错误 ——
        那不是本批要判的东西。
        """
        text = (REPO_ROOT / "src/report/generator.py").read_text(encoding="utf-8")
        assert "[attr-defined]" in text, (
            "`generator.py` 里那条 **活的** `[attr-defined]` 豁免消失了 —— "
            "请确认它是被有意删除（并已解决 jinja2 Template.source 的类型问题），"
            "而不是被某个过宽的门禁误伤"
        )
