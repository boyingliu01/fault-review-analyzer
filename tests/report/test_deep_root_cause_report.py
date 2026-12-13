"""深度根因（5 层追问）进报告（ROADMAP §9 同族的"能力已产出但用户看不到"）。

## 问题

`RootCauseAnalysisResult.deep_root_causes` 承载 5 层追问链
（`layer` / `root_cause` / `why_reason` / `evidence`），由
`AnalysisPipeline._analyze_root_cause_deep` 生产。但改造前实测：

    $ git grep deep_root_causes -- src/report/ src/cli/
    （零命中）

即**分析跑了、结果存了、报告里一个字都没有**。用户只能拿到普通根因，
看不到"为什么认为这是根因"的追问过程。

## 设计取舍（写在这里，避免后人重蹈）

深度根因**并入**「根因分析」段渲染，**不新增 TOC 条目**：
`build_toc` 的 docstring 明确要求目录条件与模板 `{% if %}` 同源，
多一条目录项就要同步改 `_NAV_ITEMS` 与 `_toc_visible` 两处，
任一处漏改都会产出"点了没反应"的死链。并入则不触碰目录契约。

判据（`tests/report/test_single_html_readability.py::TestTableOfContents`）
仍会双向核对目录与渲染，本组测试不重复那件事，只锁"深度根因确实渲染了"。
"""

from __future__ import annotations

from typing import Any

import pytest

from src.report.generator import ReportGenerator, build_single_report_payload

DEEP = [
    {
        "layer": "现象",
        "root_cause": "折扣随机丢失",
        "why_reason": "并发 DEL 覆盖了先写入的条目",
        "evidence": "订单一次性费用为 0",
    },
    {
        "layer": "直接原因",
        "root_cause": "读改写未加锁",
        "why_reason": "读-合并-DEL-SADD 非原子",
        "evidence": "代码 diff 显示无锁",
    },
]


class TestPayload:
    """`build_single_report_payload` 是四种格式的唯一载荷源，字段必须在此出现。"""

    def test_field_present_by_default(self) -> None:
        payload = build_single_report_payload({"taskNo": "1"})
        assert "deep_root_causes" in payload, "载荷缺字段——四种格式都会丢"
        assert payload["deep_root_causes"] == [], (
            "缺省必须是空列表（老缓存/旧调用点读出来也要能迭代）"
        )

    def test_field_carries_input(self) -> None:
        payload = build_single_report_payload({"taskNo": "1"}, deep_root_causes=DEEP)
        assert payload["deep_root_causes"] == DEEP


class TestMarkdownRender:
    def test_section_rendered_when_present(self) -> None:
        md = ReportGenerator().generate_single(
            {"taskNo": "1"}, root_causes=[], deep_root_causes=DEEP
        )
        assert "深度根因" in md, "深度根因未进报告——分析跑了用户却看不到"
        for cause in DEEP:
            assert cause["root_cause"] in md, f"缺 {cause['root_cause']}"
            assert cause["layer"] in md, f"缺层级 {cause['layer']}"

    def test_absent_when_not_provided(self) -> None:
        md = ReportGenerator().generate_single({"taskNo": "1"}, root_causes=[])
        assert "深度根因" not in md, "没跑深度分析却在报告里出现该段（无中生有）"

    def test_empty_list_is_absent(self) -> None:
        md = ReportGenerator().generate_single({"taskNo": "1"}, root_causes=[], deep_root_causes=[])
        assert "深度根因" not in md


class TestHtmlRender:
    def test_section_rendered_when_present(self) -> None:
        from src.report.generator import ReportFormat

        html = ReportGenerator().generate_single(
            {"taskNo": "1"},
            root_causes=[],
            format=ReportFormat.HTML,
            deep_root_causes=DEEP,
        )
        assert "深度根因" in html
        assert DEEP[0]["root_cause"] in html

    def test_absent_when_not_provided(self) -> None:
        from src.report.generator import ReportFormat

        html = ReportGenerator().generate_single(
            {"taskNo": "1"}, root_causes=[], format=ReportFormat.HTML
        )
        assert "深度根因" not in html


class TestPipelineWiring:
    """pipeline → 报告 的解析必须真的把对象转成 dict 列表。"""

    def test_deep_result_to_dicts(self) -> None:
        from src.analysis.root_cause.analyzer import RootCauseAnalyzer
        from src.analyzer.pipeline import _deep_root_cause_dicts

        result = RootCauseAnalyzer._to_result(
            {
                "problem_category": "并发",
                "initial_cause": "缓存覆盖",
                "deep_root_causes": DEEP,
                "actionable_improvements": [],
            }
        )
        dicts = _deep_root_cause_dicts(result)
        assert dicts is not None
        assert [d["layer"] for d in dicts] == ["现象", "直接原因"]

    @pytest.mark.parametrize("value", [None, {}])
    def test_no_deep_result_yields_none(self, value: Any) -> None:
        from src.analyzer.pipeline import _deep_root_cause_dicts

        assert _deep_root_cause_dicts(value) is None, "未开启深度分析时不应产出空块"
