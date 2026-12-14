"""Streamlit 复盘结果页测试套件。

使用 streamlit.testing.v1.AppTest 做真实渲染测试，捕获 API 合约误用
（如 selection_mode="single" 会抛异常）。

覆盖 REQ-1（批次导览）、REQ-2（帕累托图）、REQ-4（联动筛选）、
REQ-5（urid 链接）、REQ-6（单起详情联动）。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

APP_PATH = Path(__file__).parent.parent.parent / "src" / "ui" / "streamlit_app.py"


@pytest.fixture
def app(tmp_path: Path, monkeypatch):
    """构造 AppTest 实例，数据源指向临时目录（含模拟数据）。"""
    # 创建模拟 progress 数据
    (tmp_path / "progress_1001.json").write_text(
        '{"urId": 1001, "title": "故障A", "root_causes": [{"cause_type": "编码错误", "description": "逻辑错误", "confidence": 0.9}], "violations": [{"rule_id": "security-001", "rule_name": "敏感信息泄露", "severity": "high"}], "improvements": [{"priority": "high", "measure": "加强审查"}], "has_code_change": true}',
        encoding="utf-8",
    )
    (tmp_path / "progress_1002.json").write_text(
        '{"urId": 1002, "title": "故障B", "root_causes": [{"cause_type": "设计缺陷", "description": "设计问题", "confidence": 0.8}], "violations": [{"rule_id": "J000025", "rule_name": "接口规范", "severity": "medium"}], "improvements": [{"priority": "medium", "measure": "重新设计"}], "has_code_change": false}',
        encoding="utf-8",
    )
    # 模拟 all_analysis 批次文件
    (tmp_path / "all_analysis_20260826_152545.json").write_text(
        '{"results": [{"urId": 1001, "root_causes": [{"cause_type": "编码错误"}]}, {"urId": 1002, "root_causes": [{"cause_type": "设计缺陷"}]}]}',
        encoding="utf-8",
    )
    # 将 review_data 的 _OUT_DIR 指向临时目录
    monkeypatch.setattr("src.ui.review_data._OUT_DIR", tmp_path)
    # default_timeout 覆盖的是**首次 run 的冷启动**：AppTest 把 `src/ui/streamlit_app.py` 的
    # 全部导入（pandas/plotly/分析链）算进这一秒数。原值 10 在本机是边际值——2026-09-30 实测
    # 全套跑时该文件第一条 `RuntimeError: AppTest script run timed out after 10(s)`，
    # 同一条命令单跑也超时，但整文件跑 24 条全绿；用同数据探针实测 warm run=1.79s、
    # 进程内首次 run≈5s 且 `at.exception` 为空。即"超时"而非渲染缺陷，故把预算抬到 30，
    # 断言（not app.exception）不放宽。
    at = AppTest.from_file(str(APP_PATH), default_timeout=30)
    return at


class TestAppRender:
    """AppTest 真实渲染测试。"""

    # @test REQ-1
    def test_app_runs_with_data(self, app):
        """应用在有数据时能正常渲染，不抛异常。"""
        app.run()
        assert not app.exception

    # @test REQ-1
    def test_app_shows_metrics(self, app):
        """显示顶层统计指标。"""
        app.run()
        assert not app.exception
        assert len(app.metric) >= 1

    # @test REQ-1
    def test_app_renders_batch_nav(self, app):
        """左侧批次导览渲染批次列表。"""
        app.run()
        assert not app.exception
        assert app.sidebar is not None

    # @test REQ-2
    def test_app_renders_pareto_chart(self, app):
        """渲染帕累托图（plotly_chart）。"""
        app.run()
        assert not app.exception

    # @test REQ-7
    def test_app_renders_improvement_pareto(self, app):
        """渲染改进措施帕累托图与措施筛选控件，不抛异常。"""
        app.run()
        assert not app.exception
        subheaders = [sh.value for sh in app.subheader]
        assert any("改进措施帕累托" in s for s in subheaders)
        labels = [sb.label for sb in app.selectbox]
        assert "按改进措施筛选" in labels

    # @test REQ-3
    def test_app_renders_violation_content(self, app):
        """规范违规分布含条款内容，不抛异常。"""
        app.run()
        assert not app.exception

    # @test REQ-4
    def test_app_renders_detail_table(self, app):
        """渲染缺陷明细表（含缺陷详情链接列）。"""
        app.run()
        assert not app.exception

    # @test REQ-6
    def test_app_renders_detail_section(self, app):
        """渲染单起缺陷详情区。"""
        app.run()
        assert not app.exception


class TestSelectionMode:
    """验证明细表 selection_mode 合法（捕获 API 误用）。"""

    # @test REQ-4
    def test_selection_mode_single_row_no_exception(self, app):
        """selection_mode=single-row 不抛异常（若用 single 会抛 StreamlitAPIException）。"""
        app.run()
        assert not app.exception


class TestDetailLink:
    """验证 urid 缺陷详情链接。"""

    # @test REQ-5
    def test_detail_link_url_format(self, monkeypatch):
        """缺陷详情链接 URL 格式正确（断言默认模板，故须清空本机覆盖值）。"""
        from src.ui.review_data import build_detail_url

        monkeypatch.delenv("RDEV_DETAIL_URL_TEMPLATE", raising=False)
        url = build_detail_url(1001)
        assert url == "https://platform.example.com/portal/devspace/spa/task/pc/1001"


class TestConclusionReviewRender:
    """结论域复审渲染冒烟（SLICE-4）：pending_rebuild/reviewer_error 单据不炸。

    结论域复审记录进入 progress 后，详情页真实渲染不得抛异常
    （expander/顶部提示/未复审标记均为渲染分支，由报告层文本断言
    与本冒烟共同锁定）。
    """

    @pytest.fixture
    def app_with_review(self, tmp_path: Path, monkeypatch):
        """数据源含 1 单 pending_rebuild + 1 单 diverged+reviewer_error。"""
        (tmp_path / "progress_2001.json").write_text(
            '{"urId": 2001, "title": "全撤单", "root_causes": [], "violations": [], '
            '"improvements": [], "conclusion_review": {"reviewed_at": "t", '
            '"method": "delphi_multi_expert_consensus", "conclusion_status": "pending_rebuild", '
            '"revoked": [{"cause_type": "设计缺陷", "conclusion_verdict": "refuted"}]}}',
            encoding="utf-8",
        )
        (tmp_path / "progress_2002.json").write_text(
            '{"urId": 2002, "title": "分歧单", "root_causes": [{"cause_type": "设计缺陷", '
            '"description": "d", "evidence": [], "conclusion_verdict": "diverged"}], '
            '"violations": [], "improvements": [], "conclusion_review": {"reviewed_at": "t", '
            '"method": "m", "revoked": [], "reviewer_error": true}}',
            encoding="utf-8",
        )
        (tmp_path / "all_analysis_20260902_000000.json").write_text(
            '{"results": [{"urId": 2001, "root_causes": []}, '
            '{"urId": 2002, "root_causes": [{"cause_type": "设计缺陷"}]}]}',
            encoding="utf-8",
        )
        monkeypatch.setattr("src.ui.review_data._OUT_DIR", tmp_path)
        return AppTest.from_file(str(APP_PATH), default_timeout=10)

    # @test REQ-6
    def test_renders_review_records_without_exception(self, app_with_review):
        """含结论域复审记录的数据全页渲染不抛异常。"""
        app_with_review.run()
        assert not app_with_review.exception


class TestViolationSelectionLink:
    """验证规范违规分布选中行 → 条款提取（REQ-4 违规联动）。"""

    @staticmethod
    def _fake_event(rows: list[int] | None):
        """模拟 Streamlit dataframe 选择事件（selection 提供 dict 式 get）。"""
        from types import SimpleNamespace

        class _Selection:
            def __init__(self, rows: list[int] | None) -> None:
                self._rows = rows

            def get(self, key: str, default=None):
                return self._rows if key == "rows" else default

        return SimpleNamespace(selection=_Selection(rows))

    @staticmethod
    def _violation_df():
        import pandas as pd

        return pd.DataFrame({"规范条款": ["SEC-J00033", "J000025"]})

    def test_extract_selected_rule(self):
        """选中违规分布第 0 行 → 提取该行规范条款。"""
        from src.ui.streamlit_app import FaultAnalysisUI

        event = self._fake_event([0])
        assert FaultAnalysisUI._violation_selected_rule(event, self._violation_df()) == "SEC-J00033"

    def test_none_event_returns_none(self):
        from src.ui.streamlit_app import FaultAnalysisUI

        assert FaultAnalysisUI._violation_selected_rule(None, self._violation_df()) is None

    def test_none_df_returns_none(self):
        from src.ui.streamlit_app import FaultAnalysisUI

        assert FaultAnalysisUI._violation_selected_rule(self._fake_event([0]), None) is None

    def test_missing_selection_returns_none(self):
        """事件无 selection 属性时返回 None（初始渲染未选中）。"""
        from types import SimpleNamespace

        from src.ui.streamlit_app import FaultAnalysisUI

        event = SimpleNamespace()
        assert FaultAnalysisUI._violation_selected_rule(event, self._violation_df()) is None

    def test_none_selection_returns_none(self):
        """selection 为 None 时返回 None。"""
        from types import SimpleNamespace

        from src.ui.streamlit_app import FaultAnalysisUI

        event = SimpleNamespace(selection=None)
        assert FaultAnalysisUI._violation_selected_rule(event, self._violation_df()) is None

    def test_empty_rows_returns_none(self):
        """取消选中（rows 为空）返回 None。"""
        from src.ui.streamlit_app import FaultAnalysisUI

        event = self._fake_event([])
        assert FaultAnalysisUI._violation_selected_rule(event, self._violation_df()) is None

    def test_out_of_range_row_returns_none(self):
        """行号越界时不抛异常，返回 None。"""
        from src.ui.streamlit_app import FaultAnalysisUI

        event = self._fake_event([99])
        assert FaultAnalysisUI._violation_selected_rule(event, self._violation_df()) is None


class TestImprovementSelectionLink:
    """验证改进措施帕累托选中点 → 措施文本提取（改进联动）。"""

    @staticmethod
    def _fake_pareto_event(x_value):
        """模拟 plotly_chart 选择事件（selection 提供 dict 式 get）。"""
        from types import SimpleNamespace

        class _Selection:
            def __init__(self, x_value) -> None:
                self._x = x_value

            def get(self, key: str, default=None):
                if key == "points" and self._x is not None:
                    return [{"curve_number": 0, "x": self._x}]
                return default

        return SimpleNamespace(selection=_Selection(x_value))

    def test_extract_selected_measure(self):
        """选中改进措施帕累托柱点 → 提取措施文本。"""
        from src.ui.streamlit_app import FaultAnalysisUI

        event = self._fake_pareto_event("加强审查")
        assert FaultAnalysisUI._improvement_selected_measure(event) == "加强审查"

    def test_none_event_returns_none(self):
        from src.ui.streamlit_app import FaultAnalysisUI

        assert FaultAnalysisUI._improvement_selected_measure(None) is None

    def test_none_selection_returns_none(self):
        """selection 为 None 时返回 None（初始渲染未选中）。"""
        from types import SimpleNamespace

        from src.ui.streamlit_app import FaultAnalysisUI

        event = SimpleNamespace(selection=None)
        assert FaultAnalysisUI._improvement_selected_measure(event) is None

    def test_missing_selection_returns_none(self):
        """事件无 selection 属性时返回 None。"""
        from types import SimpleNamespace

        from src.ui.streamlit_app import FaultAnalysisUI

        event = SimpleNamespace()
        assert FaultAnalysisUI._improvement_selected_measure(event) is None

    def test_bar_points_filtered_by_curve_number(self):
        """只认柱状 trace（curve_number==0），忽略累计占比线（curve 1）。"""
        from types import SimpleNamespace

        from src.ui.streamlit_app import FaultAnalysisUI

        class _Selection:
            def get(self, key: str, default=None):
                if key == "points":
                    return [
                        {"curve_number": 1, "x": 66.7},
                        {"curve_number": 0, "x": "加强审查"},
                    ]
                return default

        event = SimpleNamespace(selection=_Selection())
        assert FaultAnalysisUI._improvement_selected_measure(event) == "加强审查"

    def test_empty_points_returns_none(self):
        """取消选中（points 为空）返回 None。"""
        from types import SimpleNamespace

        from src.ui.streamlit_app import FaultAnalysisUI

        class _Selection:
            def get(self, key: str, default=None):
                return [] if key == "points" else default

        event = SimpleNamespace(selection=_Selection())
        assert FaultAnalysisUI._improvement_selected_measure(event) is None
