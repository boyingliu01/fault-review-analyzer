"""#43 接线锁面：聚类散点图必须**从 UI 层**被调用，而不是只测组件本身。

为什么单列一类测试（本文件就是 #43 的核心判据）：
`tests/visualization/test_cluster_scatter.py` 那 9 条全绿了**很久**，而
`ClusterScatterVisualizer` 在生产里一次都没被构造过——`git grep ClusterScatter -- src`
只在 `src/visualization/` 自己命中。组件级测试证明的是"这个类能用"，
不是"这个能力被用上了"；两者的差别正是这条 issue 的全部内容。

所以本文件用**真实的 Streamlit 渲染**（`AppTest`，非 mock）断言：
① 带 embedding + cluster_label 的数据会让 UI 层去构造 `ClusterScatterVisualizer` 并
   调用 `prepare_data` / `create_figure`（用 `sys.modules` 上的 spy 观测真实调用）；
② 缺向量/簇分配时**不**渲染，且给出可见提示（不画空图冒充降维）；
③ 可选组 `[batch]` 缺件（`umap` 缺失）时页面不炸、给安装指令；
④ `on_select` 联动：散点图选中点位 → 明细表只剩该 urId。

⚠️ 别把 `streamlit_app.py` 里帕累托图的 `go.Scatter` 当成聚类散点图：那是
`mode="lines+markers"` 的累计占比折线 trace，与 UMAP 降维无关。
"""

from __future__ import annotations

import types
from pathlib import Path
from typing import Any

import pytest
from streamlit.testing.v1 import AppTest

APP_PATH = Path(__file__).parent.parent.parent / "src" / "ui" / "streamlit_app.py"

# 每单都需要 embedding + cluster_label（见 review_data.build_cluster_scatter_data）：
# 两条记录组成两个簇，UMAP（被 spy 顶掉）不需要真的降维出有意义的坐标。
_RECS_WITH_CLUSTER = {
    "progress_3001.json": (
        '{"urId": 3001, "title": "故障甲", "root_causes": [{"cause_type": "编码错误"}], '
        '"violations": [{"rule_id": "R1", "rule_name": "n", "severity": "high"}], '
        '"improvements": [{"measure": "加强审查"}], "embedding": [0.1, 0.2, 0.3], '
        '"cluster_label": 0}'
    ),
    "progress_3002.json": (
        '{"urId": 3002, "title": "故障乙", "root_causes": [{"cause_type": "设计缺陷"}], '
        '"violations": [], "improvements": [], "embedding": [0.4, 0.5, 0.6], '
        '"cluster_label": 1}'
    ),
}

# 同一批但**不带** embedding / cluster_label —— 用于验"缺数据不渲染"。
_RECS_WITHOUT_CLUSTER = {
    "progress_4001.json": (
        '{"urId": 4001, "title": "无向量甲", "root_causes": [{"cause_type": "编码错误"}], '
        '"violations": [], "improvements": []}'
    ),
    "progress_4002.json": (
        '{"urId": 4002, "title": "无向量乙", "root_causes": [{"cause_type": "设计缺陷"}], '
        '"violations": [], "improvements": []}'
    ),
}


def _write_recs(tmp_path: Path, recs: dict[str, str]) -> None:
    for name, payload in recs.items():
        (tmp_path / name).write_text(payload, encoding="utf-8")


def _make_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, recs: dict[str, str]) -> AppTest:
    _write_recs(tmp_path, recs)
    monkeypatch.setattr("src.ui.review_data._OUT_DIR", tmp_path)
    # default_timeout 与 tests/ui/test_streamlit_app.py 同源（冷启动把整条导入链算进去）；
    # 2026-11-30 门禁 12 worker 并行实测偶发 "Timed out waiting for script to finish"，
    # 单独跑 3× / 全 ui 目录 3× / xdist 子集均绿 ⇒ 是并行争用下的冷启动，不是装配回归。
    return AppTest.from_file(str(APP_PATH), default_timeout=60)


class _SpyVisualizer:
    """顶替 `ClusterScatterVisualizer` 的探针：记录真实被调用的方法，返回一张最小图。

    **不 mock UMAP**：本文件要证明的是"UI 会去用它"，不是 UMAP 算得对不对
    （后者是 `tests/visualization/` 的职责）。用探针而不是真 UMAP 还能让本测试
    在只装核心集的环境里照样可跑。
    """

    instances: list[_SpyVisualizer] = []
    calls: list[str] = []
    fail_with: Exception | None = None

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        type(self).instances.append(self)
        type(self).calls.append("__init__")

    def prepare_data(self, embeddings, labels, task_ids, metadata=None):  # noqa: ANN001, ANN201
        type(self).calls.append("prepare_data")
        assert len(embeddings) == len(labels) == len(task_ids), "三段列表必须等长"
        return {
            "embeddings_2d": [[0.0, 0.0] for _ in embeddings],
            "labels": labels,
            "task_ids": task_ids,
            "metadata": metadata or [],
        }

    def create_figure(self, data, title="t", show_hover=True):  # noqa: ANN001, ANN201
        type(self).calls.append("create_figure")
        pending = type(self).fail_with
        if pending is not None:
            raise pending
        import plotly.graph_objects as go

        fig = go.Figure()
        # 与真实实现同形：每个簇一条 marker trace（x 是降维坐标，不是 urId）
        for label in sorted(set(data["labels"])):
            ids = [t for t, lb in zip(data["task_ids"], data["labels"], strict=True) if lb == label]
            fig.add_trace(
                go.Scatter(x=[0.0] * len(ids), y=[0.0] * len(ids), mode="markers", name=str(label))
            )
        return fig

    @classmethod
    def reset(cls) -> None:
        cls.instances = []
        cls.calls = []
        cls.fail_with = None


@pytest.fixture
def spy_visualizer(monkeypatch: pytest.MonkeyPatch):
    """把 UI 内联 import 的 `ClusterScatterVisualizer` 换成探针。

    改的是 `src.visualization.cluster_scatter` 模块属性，而 UI 侧是**函数内 import**
    （延迟导入，为了让只装核心集的人不 import 本模块就崩），所以每次渲染都会拿到探针。
    """
    _SpyVisualizer.reset()
    import src.visualization.cluster_scatter as real_module

    monkeypatch.setattr(real_module, "ClusterScatterVisualizer", _SpyVisualizer)
    yield _SpyVisualizer
    _SpyVisualizer.reset()


class TestScatterIsWiredFromUiLayer:
    """核心判据：散点图渲染**从 UI 层**被真实调用（不是组件自测的假绿）。"""

    def test_ui_constructs_and_renders_scatter(self, tmp_path, monkeypatch, spy_visualizer):
        """>=2 条带向量的记录 ⇒ UI 真的构造渲染器并调 prepare_data + create_figure。"""
        app = _make_app(tmp_path, monkeypatch, _RECS_WITH_CLUSTER)
        app.run()

        assert not app.exception, app.exception
        assert spy_visualizer.instances, (
            "UI 未构造 ClusterScatterVisualizer——散点图又回到『组件齐全但零引用』的状态（#43 复发）"
        )
        assert "prepare_data" in spy_visualizer.calls
        assert "create_figure" in spy_visualizer.calls

    def test_scatter_section_visible(self, tmp_path, monkeypatch, spy_visualizer):
        """聚类散点图有独立小节标题（人能看见，不只是对象被构造）。"""
        app = _make_app(tmp_path, monkeypatch, _RECS_WITH_CLUSTER)
        app.run()

        assert not app.exception, app.exception
        subheaders = [sh.value for sh in app.subheader]
        assert any("聚类散点图" in s for s in subheaders), subheaders

    def test_no_embeddings_does_not_render_but_explains(
        self, tmp_path, monkeypatch, spy_visualizer
    ):
        """缺 embedding/cluster_label ⇒ 不构造渲染器，且给出可见原因（不画空图冒充降维）。"""
        app = _make_app(tmp_path, monkeypatch, _RECS_WITHOUT_CLUSTER)
        app.run()

        assert not app.exception, app.exception
        assert not spy_visualizer.instances, "无向量数据时不应构造散点图渲染器"
        infos = [i.value for i in app.info]
        assert any("无法绘制聚类散点图" in text for text in infos), infos

    def test_missing_optional_extra_degrades_gracefully(
        self, tmp_path, monkeypatch, spy_visualizer
    ):
        """可选组 `[batch]` 缺件（rendered 侧抛 OptionalDependencyError）⇒ 页面不炸。"""
        from src.utils.optional_deps import OptionalDependencyError

        spy_visualizer.fail_with = OptionalDependencyError(
            "umap", "batch", feature="聚类散点图降维"
        )
        app = _make_app(tmp_path, monkeypatch, _RECS_WITH_CLUSTER)
        app.run()

        assert not app.exception, app.exception
        infos = [i.value for i in app.info]
        assert any("[batch]" in text for text in infos), infos

    def test_render_failure_does_not_break_page(self, tmp_path, monkeypatch, spy_visualizer):
        """渲染期任意异常 ⇒ 降级为 warning，不把整页打成 exception。"""
        spy_visualizer.fail_with = RuntimeError("boom")
        app = _make_app(tmp_path, monkeypatch, _RECS_WITH_CLUSTER)
        app.run()

        assert not app.exception, app.exception
        warnings = [w.value for w in app.warning]
        assert any("聚类散点图渲染失败" in text for text in warnings), warnings


class TestScatterSelectionLinksToDetail:
    """`on_select` 联动：散点图选中点位 → 明细表只剩该 urId。"""

    @staticmethod
    def _fake_point_event(curve_number: int | None, point_index: int | None, text: str = ""):
        from types import SimpleNamespace

        class _Selection:
            def get(self, key: str, default=None):
                if key != "points":
                    return default
                point: dict[str, Any] = {}
                if curve_number is not None:
                    point["curve_number"] = curve_number
                if point_index is not None:
                    point["point_index"] = point_index
                if text:
                    point["text"] = text
                return [point]

        return SimpleNamespace(selection=_Selection())

    def test_resolves_urid_via_group_table(self, monkeypatch):
        """curve_number + point_index → 该 trace 的第 N 个 urId（正常路径）。"""
        import streamlit as st

        from src.ui.streamlit_app import FaultAnalysisUI

        monkeypatch.setitem(
            st.session_state, "cluster_scatter_groups", [["3001", "3003"], ["3002"]]
        )
        assert FaultAnalysisUI._scatter_selected_urid(self._fake_point_event(0, 1)) == 3003
        assert FaultAnalysisUI._scatter_selected_urid(self._fake_point_event(1, 0)) == 3002

    def test_falls_back_to_hover_text(self, monkeypatch):
        """会话状态与图形不同步（切换批次后旧事件仍在）⇒ 回落到 hover 文本里的任务单号。"""
        import streamlit as st

        from src.ui.streamlit_app import FaultAnalysisUI

        monkeypatch.setitem(st.session_state, "cluster_scatter_groups", [])
        event = self._fake_point_event(9, 9, text="任务单: 3002<br>根因: 设计缺陷")
        assert FaultAnalysisUI._scatter_selected_urid(event) == 3002

    def test_unresolvable_returns_none_without_raising(self, monkeypatch):
        """两边都对不上 ⇒ None（联动是增强，不该让详情区变红）。"""
        import streamlit as st

        from src.ui.streamlit_app import FaultAnalysisUI

        monkeypatch.setitem(st.session_state, "cluster_scatter_groups", [])
        assert FaultAnalysisUI._scatter_selected_urid(self._fake_point_event(9, 9)) is None
        assert (
            FaultAnalysisUI._scatter_selected_urid(self._fake_point_event(9, 9, "无地址")) is None
        )

    def test_none_and_empty_selection_return_none(self):
        """初始渲染（无事件）与取消选中（points 空）都返回 None。"""
        from types import SimpleNamespace

        from src.ui.streamlit_app import FaultAnalysisUI

        assert FaultAnalysisUI._scatter_selected_urid(None) is None
        assert FaultAnalysisUI._scatter_selected_urid(SimpleNamespace(selection=None)) is None

        def _empty_get(_key: str, default: Any = None) -> list[Any]:
            return []

        empty = SimpleNamespace(selection=types.SimpleNamespace(get=_empty_get))
        assert FaultAnalysisUI._scatter_selected_urid(empty) is None

    def test_selection_filters_detail_table(self, monkeypatch):
        """端到端联动：选中散点 → `_render_detail_table` 把明细收窄到该 urId。

        走真实 Streamlit 脚本上下文（`AppTest` 之外的 `st.*` 调用需要 bare mode），
        断言的是"选中值真的进了筛选 mask"，而非仅提取函数返回对。
        """
        import streamlit as st

        from src.ui.review_data import build_detail_df
        from src.ui.streamlit_app import FaultAnalysisUI

        recs = {
            3001: {"urId": 3001, "root_causes": [{"cause_type": "编码错误"}]},
            3002: {"urId": 3002, "root_causes": [{"cause_type": "设计缺陷"}]},
        }
        detail_df = build_detail_df(recs)
        monkeypatch.setitem(st.session_state, "cluster_scatter_groups", [["3001"], ["3002"]])
        event = self._fake_point_event(1, 0)

        ui = FaultAnalysisUI()
        filtered, _ = ui._render_detail_table(detail_df, pareto_event=None, scatter_event=event)
        assert list(filtered["urId"]) == [3002]
