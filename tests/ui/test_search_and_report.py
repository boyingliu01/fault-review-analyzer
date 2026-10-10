"""#18a 文本搜索入口行为锁。

issue #18 判据原文：输入 urId 或标题关键字 → 过滤明细表；**输入不存在的
urId 时结果集为 0 且有明确空态提示**。

两层覆盖：`_search_mask` 纯函数单测（判据数学面）+ AppTest 真实渲染
（空态提示的用户可见面）。
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from src.ui.streamlit_app import FaultAnalysisUI

APP_PATH = Path(__file__).parent.parent.parent / "src" / "ui" / "streamlit_app.py"


@pytest.fixture
def detail_df() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "urId": [1001, 11844486, 1002],
            "标题": ["数据库连接池耗尽", "主从同步延迟导致脏读", "缓存击穿引发DB过载"],
            "首要根因": ["编码错误", "设计缺陷", "容量不足"],
        }
    )


class TestSearchMask:
    """判据数学面：urId 精确匹配 / 标题子串 / 空查询不干预。"""

    def test_digit_query_matches_urid_exactly(self, detail_df):
        mask = FaultAnalysisUI._search_mask(detail_df, "1001")
        assert mask is not None
        assert mask.tolist() == [True, False, False]  # "1001" 不是 "11844486" 的误伤子串

    def test_digit_query_no_hit(self, detail_df):
        mask = FaultAnalysisUI._search_mask(detail_df, "99999")
        assert mask is not None
        assert mask.sum() == 0  # 判据：不存在的 urId ⇒ 结果集 0

    def test_title_substring(self, detail_df):
        mask = FaultAnalysisUI._search_mask(detail_df, "数据库")
        assert mask is not None
        assert mask.tolist() == [True, False, False]

    def test_title_substring_case_insensitive(self, detail_df):
        # "db" 命中标题里的 "DB"（不区分大小写）
        mask = FaultAnalysisUI._search_mask(detail_df, "db")
        assert mask is not None
        assert mask.tolist() == [False, False, True]

    def test_empty_query_returns_none(self, detail_df):
        assert FaultAnalysisUI._search_mask(detail_df, "") is None
        assert FaultAnalysisUI._search_mask(detail_df, "   ") is None
        assert FaultAnalysisUI._search_mask(detail_df, None) is None  # type: ignore[arg-type]


class TestSearchEmptyState:
    """判据用户可见面：AppTest 真实渲染，输入不存在的 urId ⇒ 空态提示。"""

    @pytest.fixture
    def at(self, tmp_path: Path, monkeypatch):
        (tmp_path / "progress_1001.json").write_text(
            '{"urId": 1001, "title": "故障A", "root_causes": [{"cause_type": "编码错误", "description": "x", "confidence": 0.9}], "violations": [], "improvements": [], "has_code_change": false}',
            encoding="utf-8",
        )
        (tmp_path / "progress_1002.json").write_text(
            '{"urId": 1002, "title": "故障B", "root_causes": [{"cause_type": "设计缺陷", "description": "y", "confidence": 0.8}], "violations": [], "improvements": [], "has_code_change": false}',
            encoding="utf-8",
        )
        (tmp_path / "all_analysis_20260826_152545.json").write_text(
            '{"results": [{"urId": 1001}, {"urId": 1002}]}',
            encoding="utf-8",
        )
        monkeypatch.setattr("src.ui.review_data._OUT_DIR", tmp_path)
        return AppTest.from_file(str(APP_PATH), default_timeout=30)

    def test_nonexistent_urid_shows_empty_state(self, at):
        at.run()
        assert not at.exception
        search_box = [ti for ti in at.text_input if ti.key == "detail_search"]
        assert search_box, "明细表必须提供搜索入口（#18a）"

        at.text_input(key="detail_search").set_value("99999").run()
        assert not at.exception
        assert any("没有匹配" in info.value for info in at.info), (
            "判据：不存在的 urId 必须有明确空态提示"
        )

    def test_valid_keyword_keeps_rows(self, at):
        at.run()
        # 标题"故障A"只命中 1001 → 明细表只剩 1 行（通过 caption 文案断言行数）
        at.text_input(key="detail_search").set_value("故障A").run()
        assert not at.exception
        assert any("筛选结果: 1 起" in c.value for c in at.caption)
