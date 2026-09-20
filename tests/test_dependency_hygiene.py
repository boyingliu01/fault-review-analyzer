"""依赖卫生回归测试 — 阻断"单任务链路被聚类依赖栈拖累"的复发。

背景：`src/analysis/__init__.py` 直接 re-export `ClusteringAnalyzer`，任何
`from src.analysis.<x> import ...` 都会先执行该 `__init__.py`。一旦
`src/analysis/clustering.py` 在顶层 `import hdbscan` / `sklearn`，单故障复盘
链路就会被拖进聚类依赖栈（skill 封装要求单任务安装不含这些包）。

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
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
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
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                continue
            if isinstance(child, ast.If):
                test = child.test
                if (
                    getattr(test, "id", None) == "TYPE_CHECKING"
                    or getattr(test, "attr", None) == "TYPE_CHECKING"
                ):
                    continue
            if isinstance(child, ast.Import):
                out.update(alias.name.split(".")[0] for alias in child.names)
            elif isinstance(child, ast.ImportFrom) and child.module and not child.level:
                out.add(child.module.split(".")[0])
            collect(child)

    collect(ast.parse(path.read_text(encoding="utf-8"), filename=str(path)))
    return out


class TestSingleTaskDependencyBoundary:
    """单任务分析入口不得引入聚类/embedding 重型依赖。"""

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
            f"fault-review-single 的入口拉起了 {offenders}；"
            "skill 只装核心依赖集，链路上任何一步都不该 require 聚类族"
        )

    def test_clustering_still_importable_on_demand(self) -> None:
        """反向保险：延迟导入不等于不可用，真正调用聚类时必须能拿到 hdbscan。"""
        script = """
import sys
import src.analysis
assert 'hdbscan' not in {m.split('.')[0] for m in sys.modules}
from src.analysis import ClusteringAnalyzer
data = [[float(i), float(i % 3)] for i in range(12)]
result = ClusteringAnalyzer().cluster_hdbscan(data, min_cluster_size=3, min_samples=1)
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

        ⚠️ 它的正确归属是 `[clustering]` extra，不是核心 `dependencies`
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
            "前提失效：src/ 已不引用 sklearn，本测试与 [clustering] 里的 scikit-learn 可一并删除"
        )

        clustering = _load_pyproject()["project"]["optional-dependencies"]["clustering"]
        assert "scikit-learn" in _distribution_names(clustering), (
            f"{hits} 引用 sklearn，但 [clustering] 未声明 scikit-learn"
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
            "需要聚类/本地向量通道请装 [clustering]，不要加回这里。"
        )

    def test_clustering_extra_is_exactly_the_heavy_four(self) -> None:
        extras = _load_pyproject()["project"]["optional-dependencies"]
        declared = _distribution_names(extras["clustering"])
        assert declared == self._HEAVY, (
            f"[clustering] 现为 {sorted(declared)}，期望 {sorted(self._HEAVY)}。"
            "多了会把无关包绑在聚类组上，少了会在某个懒加载点缺件"
            "（缺件时报错文案里的 extra 名也会失真）。"
        )

    def test_dev_extras_inherit_versions_from_clustering_extra(self) -> None:
        """dev 要能跑聚类测试，但版本区间只能有一份事实源。

        CI 用 `pip install -e ".[dev]"`，所以 dev 必须拿到这四件；同时 dev 里不许
        再逐条写一遍——两处各锁一个区间，就是下次升级只改一边的那条漂移。
        """
        extras = _load_pyproject()["project"]["optional-dependencies"]
        dev: list[str] = extras["dev"]
        self_referencing = [
            spec
            for spec in dev
            if spec.lower().replace("_", "-").startswith("fault-review-analyzer[clustering]")
        ]
        assert self_referencing, (
            "dev 未通过 `fault-review-analyzer[clustering]` 自查引用聚类组；"
            "改用手抄四行会让版本区间出现第二份事实源"
        )
        dup = sorted(self._HEAVY & _distribution_names(dev))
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
            + "\n顶层 import 会让未装 [clustering] 的安装直接崩在 import 上；"
            "请改用 `src.utils.optional_deps.import_optional(...)`，"
            "它会在缺件时给出该跑哪条 pip 命令。"
        )

    def test_review_single_entry_point_is_registered(self) -> None:
        """#26 的交付形态是"pip 包 + 一个命令"，入口没注册就等于没分发面。"""
        scripts = _load_pyproject()["project"]["scripts"]
        assert scripts.get("fault-review-single") == "src.cli.review_entry:app", (
            f"fault-review-single 当前指向 {scripts.get('fault-review-single')!r}；"
            "skill 的使用说明与 SKILL.md 都按这个命令名写，改指向得同步文档"
        )
