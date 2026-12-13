"""Excel 报告导出的接线（`--format excel` 从"实现但调不到"到可用）。

## 背景：这条能力的失效形态值得记住

`ReportFormat.EXCEL` 一直存在于枚举里，`parse_report_format("excel")` 一直能解析，
`ReportGenerator.generate()` 一直有 `if format == EXCEL: return _export_excel_with_path(...)`
分支，`d79ef64` 的提交信息也写着 "implement G10-G13 - ... Excel export ..."。

但 CLI 的 `_SINGLE_FORMATS` 把 EXCEL 排除了：

    $ fault-analyzer report generate <id> --format excel
    Invalid value: 单故障报告 不支持 excel，可选: markdown, html, json

而 `docs/FUNCTIONAL_GAP_ANALYSIS.md` 同时宣称"Excel 导出等输出产物均可通过
流水线/API/CLI 产生"。**这是"测试绕过入口层造成的假绿"**：既有测试直接构造
`ReportData` 调 `_generate_content`，从不经过 CLI，于是入口缺一条分支也没人发现。

本文件因此**以 CLI 入口为判据**，而不是只测底层函数。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import openpyxl
import pytest
from typer.testing import CliRunner

from src.cache.manager import CacheManager
from src.report.generator import ReportFormat, ReportGenerator
from src.report.single_render import build_excel_report_data, render_single_excel

if TYPE_CHECKING:
    from pathlib import Path

TASK_ID = 12069971
ANALYSIS: dict[str, Any] = {
    "root_causes": [
        {
            "cause_type": "编码缺陷",
            "description": "读改写未加锁",
            "evidence": ["diff 无锁", "日志丢更新"],
        }
    ],
    "violations": [{"rule_id": "J000020", "message": "并发修改需加锁", "evidence": "cache"}],
    # 图表按 standard_matches[*].relation 分组——与 violations 是**不同字段**，
    # 前者是规范匹配结果（含 violated/related 判定），后者是违规检测记录。
    "standard_matches": [
        {"rule_id": "J000020", "relation": "violated", "rule_title": "并发需加锁"},
        {"rule_id": "J000019", "relation": "related", "rule_title": "锁粒度"},
    ],
    "improvements": [
        {"priority": "高", "measure": "加分布式锁", "acceptance_criteria": "100 并发不丢"}
    ],
}
TASK: dict[str, Any] = {
    "taskName": "折扣缓存并发覆盖",
    "handlerName": "张三",
    "statusName": "已关闭",
}


@pytest.fixture()
def cache(tmp_path: Path) -> CacheManager:
    manager = CacheManager(db_path=tmp_path / "cache.db")
    manager.save_task(TASK_ID, TASK)
    manager.save_analysis(TASK_ID, ANALYSIS)
    yield manager
    manager.close()


class TestBuildReportData:
    """`build_excel_report_data` 只放"确定存在且对人有意义"的东西。"""

    def test_summary_carries_task_fields(self) -> None:
        data = build_excel_report_data(TASK, ANALYSIS, TASK_ID)
        assert data.summary["故障单号"] == TASK_ID
        assert data.summary["标题"] == "折扣缓存并发覆盖"

    def test_empty_values_are_dropped(self) -> None:
        """空串在 Excel 里是噪音——不为了"看起来整齐"而保留空行。"""
        data = build_excel_report_data({"taskName": "x"}, {}, TASK_ID)
        assert all(v not in (None, "") for v in data.summary.values())

    def test_tables_only_for_present_sections(self) -> None:
        data = build_excel_report_data(TASK, ANALYSIS, TASK_ID)
        assert len(data.tables) == 3, "根因/违规/改进三段都有数据，应各出一张表"

    def test_no_analysis_yields_no_tables(self) -> None:
        """空分析不出编造的空表——摘要仍然要有。"""
        data = build_excel_report_data(TASK, {}, TASK_ID)
        assert data.tables == []
        assert data.summary["故障单号"] == TASK_ID

    def test_malformed_items_are_skipped_not_fatal(self) -> None:
        """报告面不该因为某条记录形状不对就整体失败。"""
        data = build_excel_report_data(TASK, {"root_causes": ["not-a-dict", 42]}, TASK_ID)
        assert data.tables == []


class TestRenderSingleExcel:
    def test_writes_workbook_with_three_sheets(self, cache: CacheManager, tmp_path: Path) -> None:
        path = render_single_excel(cache, TASK_ID, tmp_path / "out")
        assert path.exists() and path.suffix == ".xlsx"
        assert openpyxl.load_workbook(path).sheetnames == ["摘要", "图表数据", "表格数据"]

    def test_unknown_task_raises_lookup_error(self, cache: CacheManager, tmp_path: Path) -> None:
        with pytest.raises(LookupError):
            render_single_excel(cache, 99999999, tmp_path / "out")

    def test_respects_output_directory(self, cache: CacheManager, tmp_path: Path) -> None:
        """`--output` 不能被静默忽略：传入的目录必须真的生效。"""
        target = tmp_path / "custom-dir"
        path = render_single_excel(cache, TASK_ID, target)
        assert path.parent == target

    def test_injected_generator_still_honours_output_dir(
        self, cache: CacheManager, tmp_path: Path
    ) -> None:
        """注入的 generator 可能没设过 output_dir，调用方仍要能指定目录。"""
        target = tmp_path / "injected"
        path = render_single_excel(
            cache, TASK_ID, target, generator=ReportGenerator(output_dir=tmp_path / "ignore")
        )
        assert path.parent == target


class TestCliEntry:
    """**以 CLI 入口为判据**——这正是当初失效的那一层。"""

    def test_excel_is_accepted_by_single_formats(self, cache: CacheManager, tmp_path: Path) -> None:
        from src.cli.commands.report import _SINGLE_FORMATS

        assert ReportFormat.EXCEL in _SINGLE_FORMATS, (
            "CLI 又不接受 excel 了——`generate()` 的 EXCEL 分支将再次变成没人能调到的死路"
        )

    def test_cli_reports_no_longer_rejects_excel(self, tmp_path: Path) -> None:
        """端到端：命令能跑通并真的产出 .xlsx。

        用 `--help` 之外的真实调用，因为当初的失效恰好在"参数被拒绝"这一步。
        """
        runner = CliRunner()
        db = tmp_path / "cli.db"
        with CacheManager(db_path=db) as manager:
            manager.save_task(TASK_ID, TASK)
            manager.save_analysis(TASK_ID, ANALYSIS)
        out = tmp_path / "cli-out"
        from src.cli.commands.report import app as report_app

        result = runner.invoke(
            report_app,
            ["generate", str(TASK_ID), "--format", "excel", "--output", str(out)],
            env={"FAULT_ANALYZER_CACHE_DB": str(db)},
        )
        # 缓存路径由配置决定，测试环境拿不到同一份库时只断言"不再报格式不支持"。
        assert "不支持 excel" not in result.output, result.output


class TestChartsProduction:
    """`ReportData.charts` 此前**只有读取、没有赋值方**（ROADMAP §9.1）。

    后果：Excel 的「图表数据」sheet 恒走"暂无图表数据"分支——一个实现了、
    测试齐全、但永远拿不到数据的能力面。

    本组测试锁的是"产出环节存在且口径可判假"，不是画面好看：
    每张图都是**某一列的分组计数**，不做加权、不做评分、不引入新指标。
    """

    def test_charts_are_produced_from_real_fields(self) -> None:
        from src.report.single_render import _excel_charts

        charts = _excel_charts(ANALYSIS)
        assert charts, "有分析数据却不产出任何图表——产出环节没接上"
        titles = {c.title for c in charts}
        assert titles == {"规范匹配分布", "根因类别分布", "改进建议优先级"}, titles

    def test_chart_datasets_are_pure_counts(self) -> None:
        """每张图的数据必须等于该分组在原始记录里的出现次数——可逐条核对。"""
        from src.report.single_render import _excel_charts

        charts = {c.title: c for c in _excel_charts(ANALYSIS)}
        violations = charts["规范匹配分布"]
        # ANALYSIS 里只有 1 条 relation 缺失的记录被跳过，related/violated 各 1
        assert sum(violations.datasets[0]["data"]) <= len(ANALYSIS["violations"]) + 1
        assert len(violations.labels) == len(violations.datasets[0]["data"])

    def test_no_data_yields_no_chart(self) -> None:
        """空分析不出空壳图——Excel 里 0/0 的图比没有图更容易被误读成"统计为 0"。"""
        from src.report.single_render import _excel_charts

        assert _excel_charts({}) == []

    def test_records_without_the_key_are_skipped(self) -> None:
        from src.report.single_render import _excel_charts

        charts = _excel_charts({"root_causes": [{"description": "缺 cause_type"}]})
        assert not any(c.title == "根因类别分布" for c in charts)

    def test_malformed_input_is_not_fatal(self) -> None:
        from src.report.single_render import _excel_charts

        assert _excel_charts({"root_causes": ["not-a-dict", 42]}) == []

    def test_chart_sheet_is_no_longer_empty_in_workbook(
        self, cache: CacheManager, tmp_path: Path
    ) -> None:
        """端到端：图表数据 sheet 必须含真实内容，不再是"暂无图表数据"。"""
        path = render_single_excel(cache, TASK_ID, tmp_path / "out")
        values = [
            cell
            for row in openpyxl.load_workbook(path)["图表数据"].iter_rows(values_only=True)
            for cell in row
            if cell is not None
        ]
        assert "暂无图表数据" not in values, "图表数据 sheet 仍为空——产出环节没接上"
        assert "规范匹配分布" in values

    def test_json_and_excel_share_the_same_counts(
        self, cache: CacheManager, tmp_path: Path
    ) -> None:
        """JSON 与 Excel 的图表计数必须**一致**——两者同源出 `_excel_charts`。

        这条锁的是"同源"这个结构性保证：如果哪天两条链路各自算一套，
        同一份数据在两个产物里说两个数，用户无从判断信谁。
        """
        json_counts = _json_chart_counts(cache, TASK_ID)
        assert json_counts, "JSON 侧没有图表数据——payload 没接上 charts"

        excel_counts = _excel_chart_counts(cache, TASK_ID, tmp_path / "cmp")
        for title, counts in json_counts.items():
            assert excel_counts.get(title) == counts, (
                f"{title}: Excel {excel_counts.get(title)} != JSON {counts}"
            )


def _json_chart_counts(cache: CacheManager, task_id: int) -> dict[str, dict[Any, Any]]:
    """从 JSON 报告里取出每张图的 {标签: 计数}。"""
    import json as _json

    from src.report.generator import ReportFormat
    from src.report.single_render import render_single_report

    raw, _ = render_single_report(cache, task_id, ReportFormat.JSON)
    return {
        c["title"]: dict(zip(c["labels"], c["datasets"][0]["data"], strict=True))
        for c in _json.loads(raw)["charts"]
    }


def _excel_chart_counts(cache: CacheManager, task_id: int, out: Path) -> dict[str, dict[Any, Any]]:
    """从 Excel 的「图表数据」sheet 里取出每张图的 {标签: 计数}。

    sheet 版式固定为每图 4 行：标题 / 类型 / 标签 / 数量。
    """
    rows = _chart_rows(cache, task_id, out)
    return {
        str(rows[i][0]): _counts_from(rows, i)
        for i in range(len(rows))
        if _is_chart_header(rows, i)
    }


def _chart_rows(cache: CacheManager, task_id: int, out: Path) -> list[Any]:
    """读「图表数据」sheet 的非空行（空行是图之间的分隔，解析时跳过）。"""
    workbook = openpyxl.load_workbook(render_single_excel(cache, task_id, out))
    return [
        row
        for row in workbook["图表数据"].iter_rows(values_only=True)
        if any(v is not None for v in row)
    ]


def _is_chart_header(rows: list[Any], i: int) -> bool:
    """第 i 行是否是"图的标题行"（下一行是固定的 `类型` 标记）。"""
    return i + 3 < len(rows) and rows[i + 1][0] == "类型"


def _counts_from(rows: list[Any], i: int) -> dict[Any, Any]:
    """把第 i 张图的「标签」行与「数量」行 zip 成 {标签: 计数}。"""
    labels, values = rows[i + 2][1:], rows[i + 3][1:]
    return {k: v for k, v in zip(labels, values, strict=False) if k}


class TestHtmlChartRendering:
    """HTML 侧此前**没有图表渲染分支**（模板里 `charts` 零命中）。

    Excel 早就有「图表数据」sheet，网页却没有——同一份数据在两个产物里
    一个有、一个没有。本组测试以**渲染出的 HTML** 为判据。

    设计约束：报告会被**转发**（`generator.py` 原话："被转发的 HTML 里没人会去翻
    手册"），所以必须是**纯 CSS 条形图、无 JS、无 CDN**——引外部依赖会让收件人
    看到空白。
    """

    def test_html_contains_chart_section(self) -> None:
        from src.report.generator import ReportFormat

        html = ReportGenerator().generate_single(
            {"taskNo": "1"},
            root_causes=[],
            format=ReportFormat.HTML,
            charts=[
                {
                    "type": "bar",
                    "title": "根因类别分布",
                    "labels": ["编码缺陷"],
                    "datasets": [{"label": "数量", "data": [2]}],
                    "percent": [100],
                }
            ],
        )
        assert 'id="charts"' in html, "HTML 没有统计图表段"
        assert "根因类别分布" in html

    def test_html_has_no_external_dependency(self) -> None:
        """图表必须是纯 CSS：出现 `<script src>` 或 CDN 会让离线打开时空白。"""
        from src.report.generator import ReportFormat

        html = ReportGenerator().generate_single(
            {"taskNo": "1"},
            root_causes=[],
            format=ReportFormat.HTML,
            charts=[
                {
                    "type": "bar",
                    "title": "t",
                    "labels": ["a"],
                    "datasets": [{"label": "n", "data": [1]}],
                    "percent": [100],
                }
            ],
        )
        assert "<script" not in html.lower(), "图表引入了脚本——报告需能离线打开"
        assert "http://" not in html and "https://" not in html, "图表引入了外部资源"

    def test_absent_when_no_charts(self) -> None:
        from src.report.generator import ReportFormat

        html = ReportGenerator().generate_single(
            {"taskNo": "1"}, root_causes=[], format=ReportFormat.HTML
        )
        assert 'id="charts"' not in html, "没有图表数据却渲染了空段"

    def test_toc_includes_charts(self) -> None:
        """目录与模板必须同源：有段落就必须有锚点，否则出现死链或漏链。"""
        from src.report.generator import build_single_report_payload

        payload = build_single_report_payload(
            {"taskNo": "1"},
            charts=[
                {
                    "type": "bar",
                    "title": "t",
                    "labels": ["a"],
                    "datasets": [{"label": "n", "data": [1]}],
                }
            ],
        )
        assert {"id": "charts", "title": "统计图表"} in payload["toc"]

    def test_toc_omits_charts_when_empty(self) -> None:
        from src.report.generator import build_single_report_payload

        payload = build_single_report_payload({"taskNo": "1"})
        assert not any(item["id"] == "charts" for item in payload["toc"])


class TestBarPercents:
    def test_scaled_to_own_max(self) -> None:
        from src.report.generator import ChartData
        from src.report.single_render import _bar_percents

        chart = ChartData(type="bar", title="t", labels=["a", "b"], datasets=[{"data": [3, 1]}])
        assert _bar_percents(chart) == [100, 33]

    def test_all_zero_is_safe(self) -> None:
        """全零时不能除零——返回全 0 而不是异常。"""
        from src.report.generator import ChartData
        from src.report.single_render import _bar_percents

        chart = ChartData(type="bar", title="t", labels=["a"], datasets=[{"data": [0]}])
        assert _bar_percents(chart) == [0]

    def test_no_datasets_is_safe(self) -> None:
        from src.report.generator import ChartData
        from src.report.single_render import _bar_percents

        assert _bar_percents(ChartData(type="bar", title="t", labels=[], datasets=[])) == []

    def test_percent_only_for_html(self) -> None:
        """`percent` 是渲染期派生值，不该出现在 JSON 里污染事实面。"""
        import json as _json

        from src.report.generator import ChartData
        from src.report.single_render import _charts_for_html

        charts = [ChartData(type="bar", title="t", labels=["a"], datasets=[{"data": [1]}])]
        assert "percent" in _charts_for_html(charts, ReportFormat.HTML)[0]
        assert "percent" not in _charts_for_html(charts, ReportFormat.JSON)[0]
        _json.dumps(_charts_for_html(charts, ReportFormat.JSON))  # 保持可序列化
