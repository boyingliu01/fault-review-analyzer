"""analysis_payload 映射完整性测试（#67 方案 A，design.md §3.1）。

读写两侧的契约：payload 键集 == report 命令读取面 `_ANALYSIS_FIELDS` 中
由 PipelineResult 承载的部分（segments 来自 preprocessed，其余 9 键来自 result）。
映射漂移（PipelineResult 加字段忘了同步 / report 读取面加键没入 payload）必须在
这里判红——与 tests/report/test_output_surface.py::TestAnalysisFieldAlignment 同思路。

空值语义（R1-C Round 2 MC-01 的测试强制约束）：truthy 过滤是**读写两侧共用**的
约定——空列表在写侧丢弃、读侧 `_analysis_kwargs` 同样跳过 falsy，两侧一致即无
合法状态丢失；但 `standards_match_mode`（#64 的"空也有含义"信号）是非空字符串，
必须恒存活。
"""

from __future__ import annotations

from src.analysis.root_cause.models import RootCause, RootCauseAnalysisResult
from src.analysis.sql_change_analyzer import SqlChangeSummary
from src.analyzer.pipeline import PipelineResult, analysis_payload
from src.cli.commands.report import _ANALYSIS_FIELDS
from src.core.models import SqlProbeAttempt


class TestPayloadMapping:
    # @test REQ-51-2 数据库模型变更证据（#51/#69）
    # @covers AC-51-2-1
    def test_full_result_maps_every_result_side_field(self) -> None:
        result = PipelineResult(
            task_id=50001,
            preprocessed={"segments": [{"type": "标题", "content": "t"}]},
            labels=[{"name": "l"}],
            root_causes=[{"description": "r"}],
            violations=[{"rule": "v"}],
            code_change_analysis={"summary": "c"},
            standard_matches=[{"standard_id": "J000101"}],
            standards_match_mode="related",
            conclusion_review={"verdict": "APPROVED"},
            delphi_review={"rounds": 1},
            improvements=[{"action": "a"}],
            stage_status={"fetch": "success", "analysis": "success"},
            sql_change_summary=SqlChangeSummary(statement_count=2),
            sql_probe_chain=[SqlProbeAttempt(level="fault", request="50001", outcome="hit")],
            # 深度根因是 dataclass 形态（不是 pydantic），`_jsonify_value` 走 asdict 分支。
            deep_root_causes=RootCauseAnalysisResult(
                problem_category="并发",
                initial_cause="缓存覆盖",
                deep_root_causes=[
                    RootCause(layer="现象", root_cause="丢失", why_reason="并发", evidence="证据")
                ],
            ),
        )
        payload = analysis_payload(result)
        expected = {"segments"} | {k for k in _ANALYSIS_FIELDS if k != "segments"}
        assert expected <= set(payload), f"payload 缺键: {expected - set(payload)}"
        assert payload["stage_status"] == {"fetch": "success", "analysis": "success"}

    def test_empty_result_yields_empty_payload(self) -> None:
        assert analysis_payload(PipelineResult(task_id=50001)) == {}

    def test_empty_stage_status_dropped(self) -> None:
        """空 stage_status（老缓存/未跑 run_single）在写侧丢弃，与 truthy 语义一致。"""
        assert "stage_status" not in analysis_payload(PipelineResult(task_id=50001))

    def test_empty_list_dropped_but_match_mode_survives(self) -> None:
        """空列表可丢（读写两侧 truthy 语义一致）；match_mode 非空字符串恒存活。"""
        result = PipelineResult(
            task_id=50001,
            standard_matches=[],
            standards_match_mode="related",
        )
        payload = analysis_payload(result)
        assert "standard_matches" not in payload
        assert payload["standards_match_mode"] == "related"

    def test_error_and_bookkeeping_fields_never_leak(self) -> None:
        """error/report/cluster_id 等非分析产物字段不得混进 payload。"""
        result = PipelineResult(
            task_id=50001,
            error="Analysis failed",
            report="# 报告",
            reports={"html": "<p/>"},
            cluster_id=3,
            processing_time=1.5,
        )
        assert analysis_payload(result) == {}
