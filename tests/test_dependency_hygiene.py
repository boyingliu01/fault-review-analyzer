"""依赖卫生回归测试 — 阻断"单任务链路被聚类依赖栈拖累"的复发。

背景：`src/analysis/__init__.py` 直接 re-export `ClusteringAnalyzer`，任何
`from src.analysis.<x> import ...` 都会先执行该 `__init__.py`。一旦
`src/analysis/clustering.py` 在顶层 `import hdbscan` / `sklearn`，单故障复盘
链路就会被拖进聚类依赖栈（skill 封装要求单任务安装不含这些包）。

必须在**子进程**中测：pytest 进程内其他测试模块早已把 hdbscan/sklearn 载入
sys.modules，在当前进程断言恒为假阴性。
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

# 单任务复盘链路不应引入的重型模块
FORBIDDEN_ON_SINGLE_TASK_PATH = (
    "hdbscan",
    "sklearn",
    "umap",
    "sentence_transformers",
    "torch",
)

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

    def test_scikit_learn_declared_for_direct_import(self) -> None:
        """sklearn 被直接 import，必须在 pyproject 中显式声明而非依赖传递。"""
        direct_imports = [
            path.relative_to(REPO_ROOT).as_posix()
            for path in REPO_ROOT.glob("src/**/*.py")
            if "from sklearn" in path.read_text(encoding="utf-8")
            or "import sklearn" in path.read_text(encoding="utf-8")
        ]
        assert direct_imports, "前提失效：sklearn 引用已被移除，本测试可删除"

        declared = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        assert "scikit-learn" in declared, (
            f"{direct_imports} 直接 import sklearn，但 pyproject 未声明 scikit-learn"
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
