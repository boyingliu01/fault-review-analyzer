"""输出面快照回归（syrupy）—— Issue #14：report / labeling / reasoning 三处。

快照防的是"重构无意中改了输出形状"。它只在两个条件同时成立时才有价值：
① 喂进去的是**生产真实形状**（不是为测试编的形状）；② 锁的是**整个结果**，
而不是手工挑出来的几个字段。这两条就是本次重建基线时改掉的东西：

- 旧 `TestReportSnapshot.test_single_report_snapshot` 把根因证据渲染成"每行一个字符"
  （`- 第` / `- 4` / `- 2` …）当基线锁了下来。那不是格式漂移而是渲染缺陷：LLM 把
  `evidence` 输出成整段字符串时，模板的 `{% for ev in cause.evidence %}` 就逐字符成条，
  而旧测试自己传的正是一整段字符串，没人看出来。给缺陷盖章当基线，比没有快照更糟。
  修复在 `build_single_report_payload`：证据统一过 `normalize_evidence`（该实现原在
  `src/analyzer/review/base.py`，两个域都要用，搬到 `src/utils/helpers.py` 只留一份）。
- 旧 labeling 快照只挑了 `labels[].{name,confidence,category,description}` 四个字段重组成
  dict，`cluster_id` / `summary` / `reasoning` 一个没锁——结果模型加字段、改名、换语义都
  测不出来。现改为整体 `dataclasses.asdict(result)`。
- AC#3 要的 reasoning 快照此前完全不存在。

时间戳不靠事后正则洗掉：洗一遍等于承认"快照里允许出现真实时间"，而故障单正文里本来就
可能有日期，正则会把它们一起洗成 TIMESTAMP，真漂移反而看不见。这里直接冻结
`ReportGenerator._get_timestamp`。
"""

from __future__ import annotations

import dataclasses
import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.analyzer.labeling.generator import LabelGenerator
from src.analyzer.reasoning.generator import RootCauseAnalyzer
from src.report.generator import ReportGenerator
from src.report.models import BatchReport, ClusterReport

#: 冻结值：出现在四种格式里，一眼可辨，且不会与业务文本里的日期撞车
FROZEN_TIMESTAMP = "FROZEN-GENERATED-AT"


@pytest.fixture
def frozen_generator(monkeypatch: pytest.MonkeyPatch) -> ReportGenerator:
    """装配一个时间戳恒定的 ReportGenerator（走包内 .j2 模板的真实渲染路径）。"""

    def _frozen_timestamp() -> str:
        return FROZEN_TIMESTAMP

    monkeypatch.setattr(ReportGenerator, "_get_timestamp", staticmethod(_frozen_timestamp))
    return ReportGenerator()


def _single_report_inputs() -> dict[str, Any]:
    """单故障报告的生产真实形状入参（覆盖模板的每一个章节）。

    字段形状取自 `handlers/analyze.py` 与 `handlers/report.py` 实际透传的结构：
    根因证据是**列表**（LLM 按 prompt 要求输出列表的正常情形），违规项证据是**字符串**
    （`violation_detector` 把多条证据 `join` 成一整段），复审记录带 `revoked` 审计。
    """
    return {
        "task_data": {
            "task_id": 12345,
            "title": "空指针异常导致订单服务崩溃 <script>",
            "summary": "生产环境订单提交链路不可用，持续 12 分钟",
            "status": "closed",
            "priority": "high",
        },
        "segments": [
            {"type": "需求", "content": "需求未说明入参可空", "metadata": {}},
            {"type": "开发", "content": "修复空指针检查", "metadata": {}},
            {"type": "测试", "content": "补充边界测试用例", "metadata": {}},
            {
                "type": "introduce_task_diff",
                "content": "+  String name = user.getName().trim();",
                "metadata": {},
            },
        ],
        "labels": [
            {
                "name": "空异常捕获",
                "confidence": 0.95,
                "category": "代码质量",
                "description": "未正确处理空值",
            },
            {
                "name": "缺少边界检查",
                "confidence": 0.8,
                "category": "测试覆盖",
                "description": "边界条件未覆盖",
            },
        ],
        "root_causes": [
            {
                "cause_type": "代码缺陷",
                "description": "未对返回结果进行空值检查",
                "evidence": ["第 42 行直接调用 getName() 未判空", "上游接口文档标注可空"],
                "conclusion_verdict": "confirmed",
                "conclusion_reason": "三位专家均以 diff 原文为反证锚点确认",
            },
            {
                "cause_type": "流程缺陷",
                "description": "代码评审未覆盖空值路径",
                "evidence": ["评审记录中无该文件的空值讨论"],
            },
        ],
        "suggestions": ["加强空值检查编码规范", "补充边界条件测试用例"],
        "improvements": [
            {
                "priority": "P0",
                "measure": "对订单入参统一加非空断言与契约测试",
                "root_cause": "未对返回结果进行空值检查",
                "category": "代码质量",
                "acceptance_criteria": "契约测试覆盖全部可空入参",
                "expected_impact": "消除同类空指针崩溃",
                "rule_ids": ["J000066", "J000102"],
            },
        ],
        "violations": [
            {
                "rule_id": "J000066",
                "rule_name": "空 catch 块",
                "severity": "warning",
                "message": "捕获异常后未做任何处理",
                "evidence": "OrderService.java:88 catch (Exception e) {}\nOrderDao.java:23",
                "justification": "异常被吞掉导致故障静默",
                "delphi_verdict": "violation",
                "delphi_reason": "共识确认",
            },
        ],
        "code_change_analysis": {
            "summary": {
                "total_commits": 2,
                "total_files_changed": 3,
                "authors": ["张三", "李四"],
                "modules": ["order-service", "order-dao"],
            },
            "diff_stats": {"total_added": 128, "total_removed": 17},
            "detected_patterns": [
                {"type": "null_check_removed"},
                {"type": "method_signature_change"},
            ],
            "analysis_text": "本次变更移除了入参判空分支。",
        },
        "standard_matches": [
            {
                "rule_id": "J000102",
                "rule_title": "外部入参必须校验",
                "relation": "violated",
                "level": "强制",
                "confidence": 0.91,
                "similarity": 0.8734,
                "evidence": "规范原文要求对所有外部入参做非空校验",
            },
        ],
        "conclusion_review": {
            "conclusion_status": "reviewed",
            "revoked": [
                {
                    "cause_type": "配置缺陷",
                    "description": "配置项缺失导致空指针",
                    "conclusion_reason": "diff 中无相关配置改动",
                },
            ],
        },
        "delphi_review": {
            "reviewed_at": "2026-09-01T10:00:00",
            "method": "delphi_unanimous",
            "reviewers": ["expert-a", "expert-b", "expert-c"],
            "max_rounds": 2,
            "revoked": [
                {
                    "rule_id": "J000999",
                    "rule_name": "魔法数字",
                    "message": "出现未命名常量",
                    "delphi_verdict": "false_positive",
                    "delphi_reason": "该数字为协议规定的固定值",
                },
            ],
        },
    }


class TestSingleReportSnapshot:
    """单故障报告的三种可读输出形态（markdown / HTML / JSON）逐字节基线。"""

    def test_markdown_snapshot(self, frozen_generator: ReportGenerator, snapshot: Any) -> None:
        assert frozen_generator.generate_single(**_single_report_inputs()) == snapshot

    def test_html_snapshot(self, frozen_generator: ReportGenerator, snapshot: Any) -> None:
        from src.report.generator import ReportFormat

        html = frozen_generator.generate_single(**_single_report_inputs(), format=ReportFormat.HTML)
        assert html == snapshot

    def test_json_snapshot(self, frozen_generator: ReportGenerator, snapshot: Any) -> None:
        """JSON 面锁解析后的载荷：键集与取值都固定，但不锁缩进风格。

        `test_output_surface.py` 已经锁过"payload 里每个字段都在"，这里补的是**值**的形状
        （尤其是 evidence 被归一成了列表）——两者防的是不同的回归。
        """
        from src.report.generator import ReportFormat

        raw = frozen_generator.generate_single(**_single_report_inputs(), format=ReportFormat.JSON)
        assert json.loads(raw) == snapshot

    def test_string_evidence_renders_as_one_bullet(self, frozen_generator: ReportGenerator) -> None:
        """#14 重建基线时发现的渲染缺陷：整段字符串证据曾被逐字符成条。

        不用快照而用断言，是因为要防的正是快照本身：旧基线把逐字符渲染当成了"正确输出"。
        """
        inputs = _single_report_inputs()
        inputs["root_causes"] = [
            {
                "cause_type": "代码缺陷",
                "description": "未判空",
                "evidence": "第 42 行直接调用 getName()\n上游文档标注可空",
            },
        ]

        report = frozen_generator.generate_single(**inputs)
        # 只取"**证据**:"到下一个二级标题之间那段，避免把后面章节的 bullet（结论域复审的
        # 撤销项也是 `- ` 开头）算进来。
        evidence_section = report.split("**证据**:", 1)[1].split("\n## ", 1)[0]
        bullets = [line for line in evidence_section.splitlines() if line.startswith("- ")]

        assert bullets == ["- 第 42 行直接调用 getName()", "- 上游文档标注可空"]


class TestDegenerateReportSnapshot:
    """空分析产物（缓存里只有故障单、没有任何结论）也必须渲染得出来。"""

    def test_markdown_snapshot(self, frozen_generator: ReportGenerator, snapshot: Any) -> None:
        report = frozen_generator.generate_single(
            task_data={"task_id": 99999, "title": "", "description": ""},
            segments=[],
            labels=[],
            root_causes=[],
            suggestions=[],
        )
        assert report == snapshot


class TestBatchReportSnapshot:
    """批量报告（`analyze --output` 落盘的那份）的 markdown 基线。"""

    def test_markdown_snapshot(self, frozen_generator: ReportGenerator, snapshot: Any) -> None:
        batch = BatchReport(
            total_tasks=3,
            cluster_count=2,
            cluster_reports=[
                ClusterReport(
                    cluster_id=1,
                    task_count=2,
                    labels=[{"name": "空指针", "count": 2}],
                    common_root_causes=[
                        {"cause_type": "代码缺陷", "description": "未判空", "count": 2}
                    ],
                    summary="两单同类：入参未判空",
                    suggestions=["统一入参断言"],
                    tasks=[{"task_id": 12345, "title": "订单服务崩溃"}],
                ),
                ClusterReport(
                    cluster_id=2,
                    task_count=1,
                    labels=[{"name": "配置错误", "count": 1}],
                    common_root_causes=[],
                    summary="配置项缺失",
                    suggestions=[],
                    tasks=[],
                ),
            ],
            overall_summary="3 单 2 簇，主因是入参校验缺失",
            recommendations=["把入参非空断言加进提交前检查"],
        )
        assert frozen_generator.generate_batch(batch) == snapshot


class TestLabelGenerationResultSnapshot:
    """LabelGenerationResult 的整体形状（此前只锁了手工挑出的 4 个字段）。"""

    @pytest.mark.asyncio
    async def test_snapshot(self, snapshot: Any) -> None:
        provider = MagicMock()
        provider.generate = AsyncMock(
            return_value=(
                '{"labels": ['
                '{"name": "空指针", "confidence": 0.9, "category": "代码质量",'
                ' "description": "空值未检查"},'
                '{"name": "边界缺失", "confidence": 0.6, "category": "测试覆盖",'
                ' "description": ""}'
                '], "summary": "入参未判空导致崩溃", "reasoning": "diff 显示判空分支被删除"}'
            )
        )

        result = await LabelGenerator(llm_provider=provider).generate(
            {"task_id": 12345, "title": "测试任务", "description": "测试描述"},
            [{"type": "开发", "content": "开发内容"}],
        )

        assert dataclasses.asdict(result) == snapshot


class TestRootCauseAnalysisResultSnapshot:
    """RootCauseAnalysisResult 的整体形状（AC#3，此前无任何基线）。"""

    @pytest.mark.asyncio
    async def test_snapshot(self, snapshot: Any) -> None:
        provider = MagicMock()
        provider.generate = AsyncMock(
            return_value=json.dumps(
                {
                    "root_causes": [
                        {
                            "cause_type": "代码缺陷",
                            "description": "未对返回结果判空",
                            "evidence": ["第 42 行 getName() 未判空", "接口文档标注可空"],
                        },
                    ],
                    "analysis_summary": "变更删除了判空分支",
                    "technical_factors": ["判空分支被移除"],
                    "process_factors": ["评审未覆盖空值路径"],
                    "management_factors": [],
                },
                ensure_ascii=False,
            )
        )

        result = await RootCauseAnalyzer(llm_provider=provider).analyze(
            {"task_id": 12345, "title": "订单服务崩溃", "description": "提交订单后 500"},
            [{"type": "开发", "content": "移除判空"}],
        )

        assert dataclasses.asdict(result) == snapshot
