"""复发模式统计面板行为锁（#17 AC4）。

AppTest 真实渲染：面板与 API /recurrences 同一条 RecurrenceDetector。
夹具两单标题无相似性 ⇒ 空态提示（不造假面板）；
_similar 夹具另造一对相似单 ⇒ 面板出表。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

APP_PATH = Path(__file__).parent.parent.parent / "src" / "ui" / "streamlit_app.py"

RECORD_TMPL = (
    '{{"urId": {urId}, "title": "{title}", "description": "{desc}", '
    '"root_causes": [], "violations": [], "improvements": [], "has_code_change": false}}'
)


@pytest.fixture
def make_app(tmp_path: Path, monkeypatch):
    def _make(records: list[dict[str, str]]):
        for rec in records:
            (tmp_path / f"progress_{rec['urId']}.json").write_text(
                RECORD_TMPL.format(**rec), encoding="utf-8"
            )
        (tmp_path / "all_analysis_20260826_152545.json").write_text(
            json.dumps({"results": [{"urId": r["urId"]} for r in records]}),
            encoding="utf-8",
        )
        monkeypatch.setattr("src.ui.review_data._OUT_DIR", tmp_path)
        return AppTest.from_file(str(APP_PATH), default_timeout=30)

    return _make


class TestRecurrencePanel:
    def test_single_record_shows_hint(self, make_app):
        at = make_app([{"urId": 1001, "title": "故障A", "desc": "x"}])
        at.run()
        assert not at.exception
        assert any("不足 2 起" in info.value for info in at.info)

    def test_dissimilar_records_show_empty_state(self, make_app):
        at = make_app(
            [
                {"urId": 1001, "title": "缓存击穿导致数据库连接池耗尽", "desc": "扩容连接池"},
                {"urId": 1002, "title": "前端页面按钮样式错位", "desc": "样式回归"},
            ]
        )
        at.run()
        assert not at.exception
        assert any("未发现复发模式" in info.value for info in at.info)

    def test_similar_records_show_panel_table(self, make_app):
        at = make_app(
            [
                {"urId": 2001, "title": "缓存击穿导致数据库连接池耗尽", "desc": "连接池耗尽"},
                {"urId": 2002, "title": "缓存击穿导致数据库连接池耗尽", "desc": "连接池耗尽"},
            ]
        )
        at.run()
        assert not at.exception
        assert any("检测到 1 个复发模式" in c.value for c in at.caption)
        # 本 streamlit 版本 AppTest 的 Dataframe 元素不暴露 .key，用数量判定：
        # 相似对场景 = 违规分布表（空）+ 复发模式表，共 2 张
        assert len(at.dataframe) == 2, "复发模式表必须渲染（#17 AC4：违规表+复发表）"
