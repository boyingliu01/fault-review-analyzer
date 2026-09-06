"""S6: Incident 注入深度链路 prompt 测试（design.md §5, REQ-5 AC-5.1/5.2/5.3）。

深度链路不走 segments：经 FaultAnalysisInput.incident_context 字段 +
prompts.py 深度 USER 模板 {incident_block} 占位符注入（m4/m14：区块整体位于
变量值内，context=None 时占位符渲染空串，prompt 字节级不变）。
DR-007：人工结论列（泄漏原因/改进措施/有效预防措施）渲染时过滤，不进 LLM。
"""

import pytest

from src.analysis.root_cause.analyzer import RootCauseAnalyzer
from src.analysis.root_cause.models import (
    ExistingFaultAnalysis,
    FaultAnalysisInput,
)
from src.analysis.root_cause.prompts import (
    ROOT_CAUSE_ANALYSIS_PROMPT,
    render_incident_context,
)

_VALID_RESPONSE = (
    '{"problemCategory": "开发引入", "initialCause": "x", "deepRootCauses": [],'
    ' "actionableImprovements": [], "checklistRecommendations": []}'
)

_INCIDENT_META: dict = {
    "issue_no": "defect-100",
    "title": "内存泄漏",
    "request_type": "Defect",
    "extra": {"自定义备注": "备注文本", "泄漏原因": "人工结论A"},
}


class RecordingLLMClient:
    """记录 prompt 的 LLM client 替身。"""

    def __init__(self, response: str) -> None:
        self.response = response
        self.prompts: list[str] = []

    async def generate(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return self.response


def _make_input(**kwargs: object) -> FaultAnalysisInput:
    return FaultAnalysisInput(
        task_no="12345",
        title="服务崩溃",
        description="d",
        task_src="BUG_ON_SITE",
        created_date="2026-01-01",
        finish_date="2026-01-02",
        **kwargs,  # type: ignore[arg-type]
    )


class TestRenderIncidentContext:
    """render_incident_context：正文渲染（无标题）+ DR-007 过滤，两链路共享。"""

    def test_none_returns_empty_string(self) -> None:
        assert render_incident_context(None) == ""

    def test_empty_dict_returns_empty_string(self) -> None:
        assert render_incident_context({}) == ""

    def test_metadata_lines_rendered(self) -> None:
        text = render_incident_context(
            {"issue_no": "defect-100", "title": "内存泄漏", "request_type": "Defect"}
        )
        assert "defect-100" in text
        assert "内存泄漏" in text
        assert "Defect" in text

    def test_extra_columns_passed_through(self) -> None:
        text = render_incident_context({"extra": {"自定义备注": "备注文本"}})
        assert "自定义备注" in text
        assert "备注文本" in text

    def test_human_conclusion_columns_filtered(self) -> None:
        """DR-007: 人工结论列不进 LLM 输入（防锚定）。"""
        text = render_incident_context(
            {
                "extra": {
                    "泄漏原因": "人工结论A",
                    "改进措施": "人工措施",
                    "有效预防措施": "人工预防",
                    "自定义备注": "ok",
                }
            }
        )
        assert "人工结论A" not in text
        assert "人工措施" not in text
        assert "人工预防" not in text
        assert "ok" in text

    def test_discipline_included(self) -> None:
        """纪律条款随正文渲染（m4: 区块整体位于变量值内）。"""
        text = render_incident_context({"issue_no": "defect-100"})
        assert "人工结论列不可作为分析依据" in text
        assert "配置错误" in text


class TestDeepPromptInjection:
    """深度链路 {incident_block} 占位符注入（AC-5.1/5.2/5.3）。"""

    @pytest.fixture
    def analyzer(self) -> RootCauseAnalyzer:
        return RootCauseAnalyzer(RecordingLLMClient(_VALID_RESPONSE))

    @pytest.fixture
    def existing_analysis(self) -> ExistingFaultAnalysis:
        return ExistingFaultAnalysis()

    def test_template_has_placeholder_after_requirement_context(self) -> None:
        template = ROOT_CAUSE_ANALYSIS_PROMPT
        assert "{incident_block}" in template
        assert template.index("{incident_block}") > template.index("{requirement_context}")

    def test_none_context_prompt_has_no_incident_trace(
        self, analyzer: RootCauseAnalyzer, existing_analysis: ExistingFaultAnalysis
    ) -> None:
        """AC-5.1: context=None 时 prompt 无 incident 痕迹。"""
        prompt = analyzer._build_prompt(_make_input(), existing_analysis)
        assert "关联 Incident" not in prompt
        assert "人工结论列" not in prompt

    def test_none_context_byte_structure_unchanged(
        self, analyzer: RootCauseAnalyzer, existing_analysis: ExistingFaultAnalysis
    ) -> None:
        """AC-5.1: None 时 requirement_context 段与 '---' 之间的字节与改前一致
        （{incident_block} 占位行渲染为空串，空行控制位于变量值内，m14）。"""
        fault_input = _make_input()
        prompt = analyzer._build_prompt(fault_input, existing_analysis)
        req_text = analyzer._render_requirement_context(fault_input.requirement_context)
        assert f"{req_text}\n\n---\n" in prompt

    def test_incident_context_reaches_prompt_once(
        self, analyzer: RootCauseAnalyzer, existing_analysis: ExistingFaultAnalysis
    ) -> None:
        """AC-5.2/5.3: incident 文本在 prompt 恰好出现一次（防双通道重复）。"""
        prompt = analyzer._build_prompt(
            _make_input(incident_context=_INCIDENT_META), existing_analysis
        )
        assert "关联 Incident 信息" in prompt
        assert prompt.count("defect-100") == 1
        assert "内存泄漏" in prompt

    def test_human_conclusion_filtered_from_prompt(
        self, analyzer: RootCauseAnalyzer, existing_analysis: ExistingFaultAnalysis
    ) -> None:
        prompt = analyzer._build_prompt(
            _make_input(incident_context=_INCIDENT_META), existing_analysis
        )
        assert "人工结论A" not in prompt

    @pytest.mark.asyncio
    async def test_analyze_forwards_prompt_with_incident(
        self, existing_analysis: ExistingFaultAnalysis
    ) -> None:
        """经公开接口 analyze() 验证透传（RecordingLLMClient 捕获 prompt）。"""
        client = RecordingLLMClient(_VALID_RESPONSE)
        analyzer = RootCauseAnalyzer(client)
        await analyzer.analyze(_make_input(incident_context=_INCIDENT_META), existing_analysis)
        assert client.prompts
        assert "defect-100" in client.prompts[0]
