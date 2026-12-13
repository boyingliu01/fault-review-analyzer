"""S6: Incident 注入普通链路与 pipeline 透传测试（design.md §5, REQ-5）。

普通链路：run_single(incident_context=...) → _analyze_root_cause 向 segments
追加 incident 段（introduce_task_diff 同款，2000 截断由 build_segment_details
既有规则承担，generator 补 label 映射）；深度链路：_analyze_root_cause_deep
构造 FaultAnalysisInput 时透传 incident_context 字段。
注入通道互斥、各 prompt 恰好一次（AC-5.2）；DR-007 人工结论列过滤。
"""

import inspect
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.analyzer.introduce_diff import IntroduceDiffOutcome
from src.analyzer.pipeline import AnalysisPipeline, PipelineConfig, PipelineResult
from src.analyzer.reasoning.generator import build_segment_details
from src.analyzer.reasoning.models import RootCauseAnalysisResult

_INCIDENT: dict = {
    "issue_no": "defect-7",
    "title": "内存泄漏",
    "extra": {"泄漏原因": "人工结论X", "备注": "ok"},
}


class _RecordingRootCauseAnalyzer:
    """普通链路 analyzer 替身：记录 segments。"""

    is_available = True

    def __init__(self) -> None:
        self.calls: list[list[dict[str, Any]]] = []

    async def analyze(
        self,
        task_data: dict[str, Any],
        segments: list[dict[str, Any]] | None = None,
        labels: list[dict[str, Any]] | None = None,
    ) -> RootCauseAnalysisResult:
        self.calls.append(segments or [])
        return RootCauseAnalysisResult(
            task_id=1,
            root_causes=[],
            analysis_summary="",
            technical_factors=[],
            process_factors=[],
            management_factors=[],
        )


class _RecordingDeepAnalyzer:
    """深度链路 analyzer 替身：记录 FaultAnalysisInput。"""

    llm_client = object()

    def __init__(self) -> None:
        self.inputs: list[Any] = []

    async def analyze(self, fault_input: Any, existing_analysis: Any) -> Any:
        from src.analysis.root_cause.models import RootCauseAnalysisResult as DeepResult

        self.inputs.append(fault_input)
        return DeepResult(
            problem_category="开发引入",
            initial_cause="",
            deep_root_causes=[],
            actionable_improvements=[],
            checklist_recommendations=[],
            requirement_check={},
        )


def _make_pipeline() -> tuple[AnalysisPipeline, _RecordingRootCauseAnalyzer]:
    pipeline = AnalysisPipeline(config=MagicMock(), pipeline_config=PipelineConfig())
    fake = _RecordingRootCauseAnalyzer()
    pipeline._root_cause_analyzer = fake  # type: ignore[assignment]
    return pipeline, fake


class TestIncidentSegment:
    """普通链路：incident 段注入 segments（introduce_task_diff 同款）。"""

    @pytest.mark.asyncio
    async def test_incident_segment_appended(self) -> None:
        pipeline, fake = _make_pipeline()
        await pipeline._analyze_root_cause(
            {},
            SimpleNamespace(segments=[]),  # type: ignore[arg-type]
            incident_context={"issue_no": "defect-7"},
        )
        incident = [s for s in fake.calls[0] if s["type"] == "incident"]
        assert len(incident) == 1
        assert "defect-7" in incident[0]["content"]

    @pytest.mark.asyncio
    async def test_no_incident_segment_without_context(self) -> None:
        pipeline, fake = _make_pipeline()
        await pipeline._analyze_root_cause({}, SimpleNamespace(segments=[]))  # type: ignore[arg-type]
        assert all(s["type"] != "incident" for s in fake.calls[0])

    @pytest.mark.asyncio
    async def test_coexists_with_introduce_diff_segment(self) -> None:
        pipeline, fake = _make_pipeline()
        await pipeline._analyze_root_cause(
            {},
            SimpleNamespace(segments=[]),  # type: ignore[arg-type]
            introduce_task_diff="diff text",
            incident_context={"issue_no": "defect-7"},
        )
        types = [s["type"] for s in fake.calls[0]]
        assert "introduce_task_diff" in types
        assert "incident" in types

    @pytest.mark.asyncio
    async def test_human_conclusion_filtered(self) -> None:
        """DR-007: 人工结论列不进普通链路 segments。"""
        pipeline, fake = _make_pipeline()
        await pipeline._analyze_root_cause(
            {},
            SimpleNamespace(segments=[]),  # type: ignore[arg-type]
            incident_context=_INCIDENT,
        )
        content = next(s for s in fake.calls[0] if s["type"] == "incident")["content"]
        assert "人工结论X" not in content
        assert "ok" in content


def _stub_deep_dependencies(pipeline: AnalysisPipeline) -> None:
    """stub 深度链路外部依赖（API client + 图片证据提取），避免真实构造。"""
    api_client = AsyncMock()
    api_client.get_fault_analysis = AsyncMock(return_value={})
    # 需求链采集会读 relationship / 关联用例的返回值结构（真实客户端返回 dict/list）。
    # 不显式配置时子 Mock 返回协程，采集会走"拉取失败"降级分支，测不到正常路径。
    api_client.get_task_relationship = AsyncMock(return_value={})
    api_client.get_related_test_case_ids = AsyncMock(return_value=[])
    pipeline._api_client = api_client  # type: ignore[assignment]
    pipeline._image_evidence_extractor = SimpleNamespace(  # type: ignore[assignment]
        get_image_evidence=AsyncMock(return_value="")
    )


class TestDeepChainPassthrough:
    """深度链路：_analyze_root_cause_deep 透传至 FaultAnalysisInput。"""

    def _make_deep_pipeline(self) -> tuple[AnalysisPipeline, _RecordingDeepAnalyzer]:
        pipeline = AnalysisPipeline(config=MagicMock(), pipeline_config=PipelineConfig())
        fake = _RecordingDeepAnalyzer()
        pipeline._deep_root_cause_analyzer = fake  # type: ignore[assignment]
        _stub_deep_dependencies(pipeline)
        return pipeline, fake

    @pytest.mark.asyncio
    async def test_deep_chain_receives_incident_context(self) -> None:
        pipeline, fake = self._make_deep_pipeline()
        await pipeline._analyze_root_cause_deep(
            {"task_id": 12345, "title": "t", "description": "d"},
            incident_context={"issue_no": "defect-9"},
        )
        assert fake.inputs[0].incident_context == {"issue_no": "defect-9"}

    @pytest.mark.asyncio
    async def test_deep_chain_defaults_none(self) -> None:
        pipeline, fake = self._make_deep_pipeline()
        await pipeline._analyze_root_cause_deep({"task_id": 12345})
        assert fake.inputs[0].incident_context is None


class TestAnalyzeWithLlmPassthrough:
    """run_single → _analyze_with_llm 一次透传，双链路同时收到。"""

    @pytest.mark.asyncio
    async def test_both_chains_receive_context_in_one_pass(self) -> None:
        pipeline = AnalysisPipeline(
            config=MagicMock(),
            pipeline_config=PipelineConfig(
                use_llm=True,
                generate_labels=False,
                analyze_root_cause=True,
                analyze_root_cause_deep=True,
            ),
        )
        root_fake = _RecordingRootCauseAnalyzer()
        deep_fake = _RecordingDeepAnalyzer()
        pipeline._root_cause_analyzer = root_fake  # type: ignore[assignment]
        pipeline._deep_root_cause_analyzer = deep_fake  # type: ignore[assignment]
        _stub_deep_dependencies(pipeline)
        pipeline._fetch_introduce_task_diff = AsyncMock(  # type: ignore[method-assign]
            return_value=IntroduceDiffOutcome()
        )
        result = PipelineResult(task_id=1)
        task_info = SimpleNamespace(
            model_dump=lambda: {"task_id": 1, "title": "t", "description": "d"}
        )
        await pipeline._analyze_with_llm(
            task_info,  # type: ignore[arg-type]
            SimpleNamespace(segments=[]),  # type: ignore[arg-type]
            result,
            incident_context={"issue_no": "defect-7"},
        )
        assert any(s["type"] == "incident" for s in root_fake.calls[0])
        assert deep_fake.inputs[0].incident_context == {"issue_no": "defect-7"}


class TestSegmentDetailsLabel:
    """generator.build_segment_details 的 incident label 映射。"""

    def test_incident_label_mapping(self) -> None:
        details = build_segment_details([{"type": "incident", "content": "x"}])
        assert details == "【关联 Incident 信息】x"

    def test_incident_content_truncated_to_2000(self) -> None:
        details = build_segment_details([{"type": "incident", "content": "a" * 2500}])
        assert len(details) == len("【关联 Incident 信息】") + 2000


class TestRunSingleSignature:
    def test_run_single_has_incident_context_kwarg(self) -> None:
        sig = inspect.signature(AnalysisPipeline.run_single)
        param = sig.parameters["incident_context"]
        assert param.kind is inspect.Parameter.KEYWORD_ONLY
        assert param.default is None
