"""产物诚实度（#32 / #49 / #31）的锁面。

这个文件锁的是三条同源缺陷："产物不表达自己缺了什么证据"：

- **#32**：降级只写日志 → `PipelineResult.degradations` 显式登记 + 进报告产物；
- **#49**：skill 的降级只说在 stderr/退出码 → 进唯一渲染载荷（转发后仍可见）；
- **#31**：`run_single` 兜底只留 `exception_type` → 补脱敏的结构化定位摘要。

三条都容易"改成看起来对、实际上读者还是分不清"：例如把 reason 写成异常原文（泄密）、
把缺省做成 None（老缓存要处理第二种空形状）、或把降级文案写成对结论质量的评价
（越界成"可信度打分"）。所以这里逐条锁**可判假的形状与边界**，而不锁散文措辞。
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from loguru import logger

from src.analyzer.pipeline import AnalysisPipeline, PipelineConfig, PipelineResult
from src.config.manager import ConfigManager
from src.core.models import DegradationNote
from src.report.generator import ReportFormat, ReportGenerator, build_single_report_payload

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = REPO_ROOT / "src" / "report" / "templates"


@pytest.fixture
def config_manager() -> Any:
    """最小可用 ConfigManager（不碰真实 .env；与 test_pipeline_refactored 同形）。"""
    with tempfile.TemporaryDirectory() as tmpdir:
        yield ConfigManager(
            config={
                "api": {
                    "base_url": "https://api.example.com",
                    "timeout": 30,
                    "retry": 3,
                    "api_key": "test-api-key",
                    "api_path_prefix": "/api/v1",
                },
                "llm": {
                    "provider": "openai",
                    "model": "gpt-4",
                    "api_key": "test-llm-key",
                    "temperature": 0.7,
                    "max_tokens": 4096,
                },
                "embedding": {
                    "provider": "openai",
                    "model": "text-embedding-3-small",
                    "api_key": "test-embedding-key",
                    "batch_size": 100,
                },
                "clustering": {
                    "algorithm": "hdbscan",
                    "min_cluster_size": 5,
                    "min_samples": 3,
                    "metric": "cosine",
                },
                "cache": {
                    "enabled": True,
                    "ttl": 86400,
                    "storage": "sqlite",
                    "db_path": str(Path(tmpdir) / "cache.db"),
                },
                "output": {"format": "markdown", "directory": str(Path(tmpdir) / "output")},
            }
        )


# ---------------------------------------------------------------------------
# #32 — 降级登记贯通到对外产物
# ---------------------------------------------------------------------------


class TestDegradationDefaults:
    """AC④：缺省必须是空列表，不是 None。"""

    def test_pipeline_result_defaults_to_empty_list(self) -> None:
        result = PipelineResult(task_id=1)
        assert result.degradations == []
        assert isinstance(result.degradations, list)

    def test_two_results_do_not_share_the_same_list(self) -> None:
        """`field(default_factory=list)` 的判据：两个实例不能共享同一个 list 对象。

        写成 `= []` 会让所有 PipelineResult 共用一份可变列表（经典 dataclass 陷阱），
        表现为"某一单的降级出现在另一单的产物里"。
        """
        first = PipelineResult(task_id=1)
        second = PipelineResult(task_id=2)
        first.degradations.append(DegradationNote(step="s", reason="r", impact="i"))
        assert second.degradations == []

    def test_old_cache_record_reads_back_as_empty_list(self) -> None:
        """老记录（没有 degradations 字段）读出来是 `[]`——批次4"缺字段以确定性空值表达"。

        判据取**真实反序列化路径**：用不含该键的 dict 构造，而不是断言默认值。
        """
        legacy: dict[str, Any] = {"task_id": 900001, "error": "", "image_evidence": ""}
        result = PipelineResult(**legacy)
        assert result.degradations == []

    def test_payload_defaults_to_empty_list(self) -> None:
        payload = build_single_report_payload({"task_id": 1, "title": "t"})
        assert payload["degradations"] == []


class TestDegradationNoteShape:
    """AC①：元素含 step / reason / impact。"""

    def test_note_carries_all_three_fields(self) -> None:
        note = DegradationNote(
            step="preprocess.image_evidence", reason="读图失败", impact="缺截图证据"
        )
        assert note.step == "preprocess.image_evidence"
        assert note.reason == "读图失败"
        assert note.impact == "缺截图证据"

    def test_payload_normalizes_notes_to_plain_dicts(self) -> None:
        payload = build_single_report_payload(
            {"task_id": 1, "title": "t"},
            degradations=[DegradationNote(step="s", reason="r", impact="i")],
        )
        assert payload["degradations"] == [{"step": "s", "reason": "r", "impact": "i"}]

    def test_payload_accepts_plain_strings_for_skill_facts(self) -> None:
        """#49 的 skill 链路写的是执行事实文案（str），也要能进同一份载荷。"""
        payload = build_single_report_payload(
            {"task_id": 1, "title": "t"},
            degradations=["本次未走向量通道（无 embedding 凭据）"],
        )
        assert payload["degradations"][0]["reason"] == "本次未走向量通道（无 embedding 凭据）"
        assert payload["degradations"][0]["step"] == "skill"

    def test_payload_drops_blank_entries(self) -> None:
        """空串不是一条降级——否则清单会被无声的空白项污染。"""
        payload = build_single_report_payload(
            {"task_id": 1, "title": "t"}, degradations=["", "   ", None]
        )
        assert payload["degradations"] == []


class TestDegradationReasonBoundary:
    """AC⑤：reason 不得含 URL / SQL / 异常消息本体。

    这是"修好第一条却引入第二条泄漏"的典型面：登记点很容易图省事写
    `f"失败: {e}"`，而 `e` 可能带内网地址、令牌、SQL 原文。与 `run_single`
    的兜底掩蔽同一判据，所以这里用同一批哨兵形态锁住。
    """

    SENTINELS = [
        "https://dev.internal.example.com/api/v2/bug/12345",
        "SELECT * FROM users WHERE password='x'",
        "SENTINEL-SECRET-exception-body",
    ]

    def test_scan_of_registration_sites_finds_no_messaging_of_raw_exception(self) -> None:
        """静态判据：四个登记点**不许**把 `str(e)` / `e` 插进 reason。

        锁的是源码文本而不是运行时某一单——因为这条边界是"写代码时的纪律"，
        只有文本锁能覆盖尚未被触发的分支（运行时测试只能覆盖构造出来的那一单）。
        """
        import re

        sites = {
            "preprocess.image_evidence": "src/analyzer/handlers/preprocess.py",
            "analyze.existing_fault_analysis": "src/analyzer/handlers/analyze.py",
            "code_analysis.llm_diff_summary": "src/analyzer/handlers/code_analysis.py",
            "requirement_context.data_gaps": "src/analyzer/requirement_context.py",
        }
        # 只扫 reason= 那一段（同一文件里的日志行**允许**带 str(e)[:100]，日志是排障面、
        # 不是对外产物面，两者判据不同）。reason 允许写成多行实参，故一直吃到该次
        # 调用闭合（`),` 行）为止。
        reason_arg = re.compile(r"reason=(.*?)^\s*\)", re.S | re.M)
        offenders: list[str] = []
        for step, rel in sites.items():
            text = (REPO_ROOT / rel).read_text(encoding="utf-8")
            for match in reason_arg.finditer(text):
                chunk = match.group(1)
                if "str(e" in chunk or "str(error" in chunk:
                    offenders.append(f"{rel}({step}): reason 里出现了异常原文插值")
        assert not offenders, offenders

    def test_runtime_registration_reason_has_no_secret(self) -> None:
        """运行时判据：真抛一个带哨兵消息的异常，登记出的 reason 不含它。"""
        from src.analyzer.handlers.preprocess import PreprocessHandler
        from src.preprocessor.models import ProcessedTask

        extractor = MagicMock()
        extractor.get_image_evidence = AsyncMock(
            side_effect=RuntimeError("https://dev.internal.example.com/x SELECT * FROM t")
        )
        handler = PreprocessHandler(image_evidence_extractor=extractor)
        task_data = MagicMock()
        task_data.task_id = 12345
        task_data.model_dump.return_value = {"description": "见截图 [图片]"}
        preprocessed = ProcessedTask(task_id=12345, segments=[], combined_text="")
        notes: list[DegradationNote] = []

        import asyncio

        asyncio.run(handler.enrich_with_image_evidence(task_data, preprocessed, notes))

        assert len(notes) == 1
        blob = json.dumps([n.model_dump() for n in notes], ensure_ascii=False)
        assert "https://dev.internal.example.com" not in blob
        assert "SELECT * FROM" not in blob
        assert "RuntimeError" not in blob


class TestImagePlaceholderDetectionIsTwoWay:
    """`_has_image_placeholders` 必须两向都对（Delphi B3/F2 + 收紧时自撞的回归）。

    这条判据决定"这单到底有没有截图"，直接决定降级清单里**有没有**那一条：

    - **过宽**（原实现比 `.png`/`.jpg` 裸子串）：散文提到"参见 wiki 上的 screenshot.png"
      也会被判成有图 ⇒ 对没有截图的单**多报**一条"读图失败"，降级清单失去可信度；
    - **过窄**（收紧时首版改成 `![](`）：真实故障单的图片是
      `![image.png](https://.../image.png)`（括号内是文件名，不是空串）⇒ **恒不命中**，
      对确实有截图的单**漏报** —— 而这正是本函数存在的意义。

    两个方向都实测过：过窄那版在真实 fixture 上返回 False，是收紧动作自己撞出来的回归。
    """

    @staticmethod
    def _task(description: str) -> Any:
        return SimpleNamespace(description=description, images=None, attachments=None)

    @pytest.mark.parametrize(
        ("label", "description"),
        [
            # 真实 fixture 形状（见 tests/analyzer/test_image_evidence.py:21）
            ("markdown-with-filename-alt", "![image.png](https://x/cos-devspace/task/a/b/i.png)"),
            ("markdown-empty-alt", "![](https://x/a.png)"),
            ("cjk-placeholder", "详见 [图片] 所示"),
            ("html-img", '<img src="x"/>'),
        ],
    )
    def test_real_image_markers_are_detected(self, label: str, description: str) -> None:
        from src.analyzer.handlers.preprocess import PreprocessHandler

        assert PreprocessHandler._has_image_placeholders(self._task(description)) is True, label

    @pytest.mark.parametrize(
        ("label", "description"),
        [
            ("prose-mentions-png", "参见 wiki 上的 screenshot.png"),
            ("prose-mentions-jpg", "附件 a.jpg 未上传"),
            ("plain-text", "纯文字描述，无图"),
            ("empty", ""),
        ],
    )
    def test_bare_extensions_do_not_fake_an_image(self, label: str, description: str) -> None:
        from src.analyzer.handlers.preprocess import PreprocessHandler

        assert PreprocessHandler._has_image_placeholders(self._task(description)) is False, label

    def test_structured_fields_still_count(self) -> None:
        """结构化字段是比描述文本更硬的证据，不得因收紧文本判据而被丢掉。"""
        from src.analyzer.handlers.preprocess import PreprocessHandler

        assert (
            PreprocessHandler._has_image_placeholders(
                SimpleNamespace(description="", images=["a"], attachments=None)
            )
            is True
        )
        assert (
            PreprocessHandler._has_image_placeholders(
                SimpleNamespace(description="", images=None, attachments=["b"])
            )
            is True
        )

    def test_object_without_the_fields_is_false_not_an_error(self) -> None:
        """老缓存记录/替身对象没有这些字段时保守返回 False（不登记），且不抛。"""
        from src.analyzer.handlers.preprocess import PreprocessHandler

        assert PreprocessHandler._has_image_placeholders(SimpleNamespace()) is False


class TestDegradationReachesProducts:
    """AC③：JSON 加 degradations 键；HTML/markdown 顶部渲染"证据缺口"。"""

    _NOTES = [DegradationNote(step="skill", reason="本次未走向量通道", impact="关键词召回")]

    def test_json_carries_degradations_key(self) -> None:
        raw = ReportGenerator().generate_single(
            {"task_id": 1, "title": "t"},
            format=ReportFormat.JSON,
            degradations=self._NOTES,
        )
        data = json.loads(raw)
        assert data["degradations"][0]["reason"] == "本次未走向量通道"

    @pytest.mark.parametrize("fmt", [ReportFormat.HTML, ReportFormat.MARKDOWN])
    def test_human_formats_render_gap_block(self, fmt: ReportFormat) -> None:
        out = ReportGenerator().generate_single(
            {"task_id": 1, "title": "t"},
            format=fmt,
            degradations=self._NOTES,
        )
        assert "证据缺口" in out
        assert "本次未走向量通道" in out
        assert "关键词召回" in out

    @pytest.mark.parametrize("fmt", list(ReportFormat))
    def test_no_gap_block_when_nothing_degraded(self, fmt: ReportFormat) -> None:
        """反方向判据：没有降级时**不许**出现"证据缺口"标题。

        只测正向会把"永远渲染一块空清单"当成通过——那块空清单会训练读者忽略它。

        注意判据取**标题行本身**而不是裸的"证据缺口"四个字：HTML 的 `<style>` 里有一段
        注释解释这个区块（CSS 不随条件开关，否则每次渲染都要带着条件判断），
        拿裸词断言会把注释当成"区块出现了"。
        """
        if fmt in (ReportFormat.PDF, ReportFormat.EXCEL):
            pytest.skip("PDF/Excel 未实现（generate_single 对这两者抛错）")
        out = ReportGenerator().generate_single({"task_id": 1, "title": "t"}, format=fmt)
        assert "证据缺口（本次结论是在缺少这些证据的情况下得出的）" not in out


class TestNoTrustScoreBoundary:
    """#49 AC③ 边界：不给降级打分、不引入"产物可信度"字段。"""

    def test_payload_has_no_confidence_or_trust_field(self) -> None:
        payload = build_single_report_payload({"task_id": 1, "title": "t"}, degradations=["x"])
        assert "trust" not in json.dumps(payload, ensure_ascii=False).lower()
        for note in payload["degradations"]:
            assert set(note) == {"step", "reason", "impact"}


class TestReportHandlerPassesDegradationsThrough:
    def test_handler_does_not_reword(self) -> None:
        """渲染层只透传，不改写登记点的文案（否则"产物里的文案"与"登记的事实"分叉）。"""
        from src.analyzer.handlers.report import ReportHandler

        handler = ReportHandler()
        payload = handler._report_generator
        assert payload is None  # 懒建：未调用前不存在
        out = handler.generate_report(
            {"task_id": 1, "title": "t"},
            {},
            format=ReportFormat.JSON,
            degradations=[DegradationNote(step="s", reason="原文", impact="i")],
        )
        assert json.loads(out)["degradations"] == [{"step": "s", "reason": "原文", "impact": "i"}]


# ---------------------------------------------------------------------------
# #31 — run_single 兜底的可诊断性
# ---------------------------------------------------------------------------


class TestExceptionSummary:
    """#31：兜底日志要有"炸在哪一步"的定位信息，且**不含异常消息体**。"""

    def test_summary_names_file_line_function_and_type(self) -> None:
        def _boom() -> None:
            raise RuntimeError("SENTINEL-SECRET-body")

        try:
            _boom()
        except RuntimeError as error:
            summary = AnalysisPipeline._exception_summary(error)

        assert "_boom" in summary
        assert "RuntimeError" in summary
        assert ":" in summary  # 文件:行号
        assert "SENTINEL-SECRET-body" not in summary

    def test_summary_takes_innermost_frame(self) -> None:
        """取最内层（真正抛出点），不是兜底那一帧——否则只报出 pipeline.py 自己。"""

        def _inner() -> None:
            raise ValueError("x")

        def _outer() -> None:
            _inner()

        try:
            _outer()
        except ValueError as error:
            summary = AnalysisPipeline._exception_summary(error)

        assert "_inner" in summary
        assert "_outer" not in summary

    def test_summary_survives_missing_traceback(self) -> None:
        """无 traceback 时退回降级形态，绝不为了凑信息去 str(error)。"""
        error = RuntimeError("SENTINEL-SECRET-body")
        assert error.__traceback__ is None
        summary = AnalysisPipeline._exception_summary(error)
        assert "SENTINEL-SECRET-body" not in summary
        assert "site unknown" in summary


class TestRunSingleDiagnosticsSentinel:
    """#31 与既有不变式共存：哨兵测试的契约必须继续成立。

    `tests/analyzer/test_pipeline_refactored.py::test_run_single_redacts_unexpected_exception`
    同时把"日志不含异常消息体"锁在 result 与 log 两侧。这里补的是**同一契约的另一半**：
    摘要必须在场（否则 #31 未修），而消息体必须仍然不在场（否则反转了被保护的语义）。
    """

    @pytest.mark.asyncio
    async def test_log_has_site_summary_and_still_hides_message(self, config_manager: Any) -> None:
        sentinel = "SENTINEL-SECRET-analysis-failure"
        messages: list[str] = []
        sink_id = logger.add(messages.append, format="{message} {extra}")
        pipeline = AnalysisPipeline(config_manager, PipelineConfig(use_llm=False))
        try:
            with patch.object(
                AnalysisPipeline,
                "_fetch_task_data",
                new=AsyncMock(side_effect=RuntimeError(sentinel)),
            ):
                result = await pipeline.run_single(12345)
        finally:
            logger.remove(sink_id)

        assert result.error == "Analysis failed due to an internal error"
        joined = "\n".join(messages)
        assert sentinel not in joined
        # 新能力：定位摘要进了 message 本体（console 格式也能看到）
        assert "site=" in joined
        assert "RuntimeError" in joined


# ---------------------------------------------------------------------------
# 模板/常量同源（我改了两种模板，这条保证没漏改另一份）
# ---------------------------------------------------------------------------


class TestTemplatesStayInSyncAfterDegradationBlock:
    @pytest.mark.parametrize(
        ("filename", "constant_name"),
        [("single.md.j2", "DEFAULT_TEMPLATE"), ("single.html.j2", "DEFAULT_HTML_TEMPLATE")],
    )
    def test_file_matches_inline_constant(self, filename: str, constant_name: str) -> None:
        from src.report import generator as gen

        on_disk = (TEMPLATES_DIR / filename).read_text(encoding="utf-8")
        assert on_disk == getattr(gen, constant_name)

    def test_both_templates_mention_degradations(self) -> None:
        for filename in ("single.md.j2", "single.html.j2"):
            text = (TEMPLATES_DIR / filename).read_text(encoding="utf-8")
            assert "degradations" in text, filename


# ---------------------------------------------------------------------------
# #52 AC3 展示侧（本任务承接：证据链侧由 G1 落，报告侧不显示就等于没达成）
# ---------------------------------------------------------------------------


class TestDiffUnreliableIsShown:
    """#52 AC3 展示侧：`diff_unreliable` / `diff_scope` 必须**进产物并被看见**。

    分工：`diff_scope` / `diff_unreliable` / `diff_unreliable_reason` 三个键由证据链侧
    （`src/analyzer/handlers/code_analysis.py`）写入 `code_change_analysis`；本任务负责
    让它们**原样带出到 JSON**、并在 HTML/markdown 的代码变更区显示。
    "写了键但报告不显示"等于 AC 未达成——产物是唯一被转发出去的东西。
    """

    _CCA: dict[str, Any] = {
        "summary": {"total_commits": 1, "total_files_changed": 2, "authors": ["a"], "modules": []},
        "diff_stats": {"total_added": 1, "total_removed": 0},
        "detected_patterns": [],
        "analysis_text": "改了一行",
        "llm_analysis": "",
        "diff_scope": "branch-aggregate abcd1234..ef567890",
        "diff_unreliable": True,
        "diff_unreliable_reason": "只能取到分支聚合范围，可能含非本单提交",
        "diff_unreliable_files": ["src/main/java/VoucherCouponServiceImpl.java"],
    }

    def test_json_carries_the_keys_verbatim(self) -> None:
        raw = ReportGenerator().generate_single(
            {"task_id": 1, "title": "t"},
            format=ReportFormat.JSON,
            code_change_analysis=self._CCA,
        )
        cca = json.loads(raw)["code_change_analysis"]
        assert cca["diff_scope"] == self._CCA["diff_scope"]
        assert cca["diff_unreliable"] is True
        assert cca["diff_unreliable_reason"] == self._CCA["diff_unreliable_reason"]

    @pytest.mark.parametrize("fmt", [ReportFormat.HTML, ReportFormat.MARKDOWN])
    def test_unreliable_is_visible_to_humans(self, fmt: ReportFormat) -> None:
        out = ReportGenerator().generate_single(
            {"task_id": 1, "title": "t"}, format=fmt, code_change_analysis=self._CCA
        )
        assert "diff 口径不可靠" in out
        assert self._CCA["diff_scope"] in out
        assert self._CCA["diff_unreliable_reason"] in out
        # #84：读的人要知道哪些文件被排除，而不是只看到"不可信"三个字
        assert self._CCA["diff_unreliable_files"][0] in out
        assert "已从代码分析中排除" in out

    @pytest.mark.parametrize("fmt", [ReportFormat.HTML, ReportFormat.MARKDOWN])
    def test_reliable_scope_shows_scope_without_alarm(self, fmt: ReportFormat) -> None:
        """可靠时也报出口径，但**不许**打"不可靠"——否则标记会因常见而失去意义。"""
        cca = {**self._CCA, "diff_unreliable": False, "diff_unreliable_files": []}
        cca.pop("diff_unreliable_reason", None)
        out = ReportGenerator().generate_single(
            {"task_id": 1, "title": "t"}, format=fmt, code_change_analysis=cca
        )
        assert "diff 口径不可靠" not in out
        assert cca["diff_scope"] in out

    @pytest.mark.parametrize("fmt", [ReportFormat.HTML, ReportFormat.MARKDOWN])
    def test_unreliable_without_file_list_uses_generic_wording(self, fmt: ReportFormat) -> None:
        """没有文件清单时不许写出"其余结论"这种指代不明的句子。"""
        cca = {**self._CCA, "diff_unreliable_files": []}
        out = ReportGenerator().generate_single(
            {"task_id": 1, "title": "t"}, format=fmt, code_change_analysis=cca
        )
        assert "diff 口径不可靠" in out
        assert "基于该 diff 的代码结论请人工核对" in out
        assert "已从代码分析中排除" not in out

    @pytest.mark.parametrize("fmt", [ReportFormat.HTML, ReportFormat.MARKDOWN])
    def test_absent_keys_render_nothing(self, fmt: ReportFormat) -> None:
        """老产物/旧调用点没有这两个键时不许渲染空提示。"""
        cca = {k: v for k, v in self._CCA.items() if not k.startswith("diff_")}
        out = ReportGenerator().generate_single(
            {"task_id": 1, "title": "t"}, format=fmt, code_change_analysis=cca
        )
        assert "diff 口径" not in out
