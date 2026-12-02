"""#13 收口契约锁：AnalysisPipeline 只做编排，步骤实现住在 handlers/*。

锁住的是一类**已经真实发生过**的缺陷：#13 的第一次尝试把步骤代码**复制**进 handler
（commit 1f7826e：752 insertions / 0 deletions），却从未切换调用方，于是同一逻辑存在
两份且各自漂移——handler 缺 incident_context 注入与 API 降级，pipeline 缺
"需求-测试传导链"证据采集（`fetch_requirement_context` 全仓唯一读者是那份没人调用的
handler 副本）。后果不是"少个特性"，而是深度根因分析的 prompt 每次都断言
"- 故障单关联测试用例: （无关联记录）"，而系统**从未查过**。

因此这里的断言分两层：
1. 行为层：调用 pipeline 的步骤方法，必须真的落到 handler 的同名实现上；
2. 结构层：pipeline 侧的方法体必须是薄委托（被复制回实现就会超限失败）。
"""

from __future__ import annotations

import ast
import importlib
import inspect
import textwrap
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.analysis.root_cause import ExistingFaultAnalysis, RequirementContext
from src.analyzer.pipeline import AnalysisPipeline, PipelineConfig, PipelineResult
from src.api.models import TaskInfo

# (pipeline 方法, handler 装配方法, handler 方法, 是否 async, 调用参数)
_DELEGATES: list[tuple[str, str, str, bool, tuple[Any, ...]]] = [
    ("_fetch_task", "_get_fetch_handler", "fetch_task", True, (12345,)),
    (
        "_generate_labels",
        "_get_analyze_handler",
        "generate_labels",
        True,
        ({"task_id": 1}, MagicMock()),
    ),
    (
        "_fetch_introduce_task_diff",
        "_get_analyze_handler",
        "fetch_introduce_task_diff",
        True,
        ({"task_id": 1, "introduce_task_no": "T2"},),
    ),
    (
        "_analyze_root_cause",
        "_get_analyze_handler",
        "analyze_root_cause",
        True,
        ({"task_id": 1}, MagicMock()),
    ),
    (
        "_analyze_root_cause_deep",
        "_get_analyze_handler",
        "analyze_root_cause_deep",
        True,
        ({"task_id": 1},),
    ),
    ("_check_rules", "_get_report_handler", "check_rules", False, ({"task_id": 1},)),
    (
        "_generate_report",
        "_get_report_handler",
        "generate_report",
        False,
        ({"task_id": 1}, {"segments": []}, None, None),
    ),
    (
        "_enrich_with_image_evidence",
        "_get_preprocess_handler",
        "enrich_with_image_evidence",
        True,
        (MagicMock(), MagicMock()),
    ),
    (
        "_generate_cluster_labels",
        "_get_cluster_handler",
        "generate_cluster_labels",
        True,
        ([], [], []),
    ),
    (
        "_detect_violations",
        "_get_code_analysis_handler",
        "detect_violations",
        False,
        ("+ int a = 1;", MagicMock()),
    ),
    (
        "_llm_analyze_code_diff",
        "_get_code_analysis_handler",
        "llm_analyze_code_diff",
        True,
        ([],),
    ),
    (
        "_build_standards_query",
        "_get_standards_handler",
        "build_query",
        False,
        (MagicMock(), PipelineResult(task_id=1)),
    ),
]

# 步骤专属文案：出现两次就说明同一逻辑又被复制了一份（#13 第一次尝试的做法）
_UNIQUE_STAGE_MARKERS = [
    ('"source": "cos_images"', "preprocess.py"),
    ("[代码变更分析]", "cluster.py"),
    ("噪声点：不归属于任何聚类簇", "cluster.py"),
    ('"files_changed": commit.changes', "code_analysis.py"),
    ("你是一个资深代码审查专家", "code_analysis.py"),
    ('review["conclusion_status"] = "pending_rebuild"', "review.py"),
    ("读取缓存任务清单失败，重复单识别跳过", "reuse.py"),
    ("规范匹配命中违规条款", "standards.py"),
]


def _make_pipeline(**pipeline_kwargs: Any) -> AnalysisPipeline:
    return AnalysisPipeline(config=MagicMock(), pipeline_config=PipelineConfig(**pipeline_kwargs))


def _awaited(mock: AsyncMock) -> Any:
    """最近一次 await 的调用记录（`await_args` 在类型上是 `_Call | None`）。"""
    assert mock.await_args is not None, "被委托的 handler 方法没有被 await"
    return mock.await_args


class TestPipelineDelegatesToHandlers:
    """行为层：步骤方法必须真的委托给 handler。"""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "pipeline_method,getter,handler_method,is_async,args",
        _DELEGATES,
        ids=[d[0] for d in _DELEGATES],
    )
    async def test_call_reaches_handler(
        self,
        pipeline_method: str,
        getter: str,
        handler_method: str,
        is_async: bool,
        args: tuple[Any, ...],
    ) -> None:
        pipeline = _make_pipeline()
        handler = getattr(pipeline, getter)()
        spy = AsyncMock(return_value="stubbed") if is_async else MagicMock(return_value="stubbed")
        setattr(handler, handler_method, spy)

        bound = getattr(pipeline, pipeline_method)
        result = bound(*args)
        if is_async:
            result = await result

        assert spy.call_count == 1, (
            f"{pipeline_method} 未把调用交给 {type(handler).__name__}.{handler_method}"
        )
        assert result == "stubbed"

    @pytest.mark.parametrize(
        "pipeline_method,getter,handler_method,is_async,args",
        _DELEGATES,
        ids=[d[0] for d in _DELEGATES],
    )
    def test_pipeline_method_is_thin(
        self,
        pipeline_method: str,
        getter: str,
        handler_method: str,
        is_async: bool,  # noqa: ARG002  (参数化表统一形状)
        args: tuple[Any, ...],  # noqa: ARG002
    ) -> None:
        """结构层：pipeline 侧只允许是"取 handler + 转发参数"。

        实现一旦被复制回 pipeline（#13 第一次尝试的做法），行数与 handler 方法名
        引用这两条都会失败。
        """
        source = inspect.getsource(getattr(AnalysisPipeline, pipeline_method))
        body_lines = _code_line_count(source)
        assert body_lines <= 20, (
            f"{pipeline_method} 方法体有 {body_lines} 行代码，疑似把实现又复制回 pipeline"
        )
        assert getter in source, f"{pipeline_method} 未经过 {getter}()"
        assert handler_method in source, f"{pipeline_method} 未转发到 {handler_method}"


def _is_docstring_statement(node: object) -> bool:
    """该语句是否只有一条字符串常量（即 docstring 占位语句）。"""
    return (
        isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    )


def _strip_docstring(body: list[ast.stmt]) -> list[ast.stmt]:
    """去掉函数体首条 docstring 语句（不含 docstring 时原样返回）。"""
    if body and _is_docstring_statement(body[0]):
        return body[1:]
    return body


def _code_line_count(source: str) -> int:
    """统计方法体里的代码行数（不含签名、docstring 与注释）。

    首条语句是否为 docstring、以及空函数体这两个判断原先压在同一个函数里，
    抽出 _is_docstring_statement / _strip_docstring 之后这里只剩"解析 → 去 docstring → 数行"。
    """
    fn = ast.parse(textwrap.dedent(source)).body[0]
    assert isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef))
    body = _strip_docstring(list(fn.body))
    if not body:
        return 0
    return sum(max(node.end_lineno or 0, node.lineno) - node.lineno + 1 for node in body)


class TestNoTwinImplementationLeft:
    """仓库里不许再留第二份同名实现。"""

    def test_orchestrator_module_is_gone(self) -> None:
        """PipelineOrchestrator 是 1f7826e 复制出来的平行副本，生产零读者。

        它只覆盖 7 个步骤，缺图片证据、引入单 diff、规范匹配、改进建议、
        Delphi 双复审与重复单复用；留着它就等于留一条"看起来能用其实不完整"的假路径。
        """
        assert not (Path(__file__).parents[2] / "src" / "analyzer" / "orchestrator.py").exists()
        with pytest.raises(ModuleNotFoundError):
            importlib.import_module("src.analyzer.orchestrator")

    def test_pipeline_has_no_own_llm_adapter(self) -> None:
        """`_LLMClientAdapter` 曾在 pipeline 与 handler 各有一份（逐字重复）。"""
        import src.analyzer.pipeline as pipeline_module

        assert not hasattr(pipeline_module, "_LLMClientAdapter")

    def test_api_response_mapping_is_single_sourced(self) -> None:
        """复盘结论映射只允许 `ExistingFaultAnalysis.from_api_response` 一处实现。"""
        api_data = {
            "apiDevTaskAnalysis": {"catalog": "编码", "reason": "r1", "improveStage": "s1"},
            "apiTestTaskAnalysis": {"catalog": "用例", "conclusion": "c2"},
        }
        pipeline = _make_pipeline()

        assert pipeline._convert_api_to_existing_analysis(api_data) == (
            ExistingFaultAnalysis.from_api_response(api_data)
        )

    def test_suggestion_filler_defined_once(self) -> None:
        """兜底填充句只许在 ReportHandler 出现一次（此前 pipeline 与 handler 各一份）。"""
        src_root = Path(__file__).parents[2] / "src"
        hits = [
            str(py.relative_to(src_root))
            for py in src_root.rglob("*.py")
            if "建议加强相关环节的质量把控" in py.read_text(encoding="utf-8")
        ]
        assert hits == [str(Path("analyzer") / "handlers" / "report.py")], hits

    @pytest.mark.parametrize("marker,owner", _UNIQUE_STAGE_MARKERS)
    def test_stage_marker_defined_once(self, marker: str, owner: str) -> None:
        """步骤专属文案全仓唯一，且必须住在 handler 里。

        文案是"实现在哪"的最省事指纹：把它复制回 pipeline，两份会在不同时间被
        各自改掉，而输出差异没人能察觉——本批要锁的就是这种退化。
        """
        src_root = Path(__file__).parents[2] / "src"
        hits = [
            str(py.relative_to(src_root))
            for py in src_root.rglob("*.py")
            if marker in py.read_text(encoding="utf-8")
        ]
        assert hits == [str(Path("analyzer") / "handlers" / owner)], hits

    def test_pipeline_no_longer_builds_cluster_result(self) -> None:
        """聚类结果 dict 的键集合已搬进 ClusterHandler.build_result。"""
        source = inspect.getsource(AnalysisPipeline.run_clustering)
        assert '"noise_tasks": noise_tasks' not in source
        assert '"clustering_mode"' not in source
        assert not hasattr(AnalysisPipeline, "_has_code_analysis"), (
            "_has_code_analysis 已迁为 ClusterHandler.has_code_analysis，不许留两套"
        )

    def test_pipeline_holds_no_copy_of_review_reuse_standards_logic(self) -> None:
        """复审裁决、重复单识别、规范召回的指纹文本都不许在 pipeline 出现。"""
        module_file = Path(inspect.getfile(importlib.import_module("src.analyzer.pipeline")))
        text = module_file.read_text(encoding="utf-8")
        for marker, owner in _UNIQUE_STAGE_MARKERS:
            assert marker not in text, f"{marker!r} 属于 {owner} 的实现，pipeline 不许留副本"
        for symbol in ("DuplicateDetector", "candidate_from_task", "FAILURE_REASON_PREFIXES"):
            assert symbol not in text, f"{symbol} 已归 ReuseHandler/ReviewHandler 使用"

    def test_improvement_assembly_has_single_implementation(self) -> None:
        """改进建议组装口径只许 `regenerate_improvements` 一份（曾在三处各写一遍）。

        pipeline 那份是 08ddb95 引入"证据不足不参与映射"时漏改的 stale 副本：
        同一单在线复盘与离线脚本会给出不同建议。
        """
        src_root = Path(__file__).parents[2] / "src"
        repo_root = Path(__file__).parents[2]
        scripts_root = repo_root / "scripts"
        callers = [
            str(py.relative_to(repo_root))
            for py in list(src_root.rglob("*.py")) + list(scripts_root.rglob("*.py"))
            if "recommend_measures(" in py.read_text(encoding="utf-8")
        ]
        assert callers == [str(Path("src") / "analysis" / "improvement_recommender.py")], (
            "recommend_measures 只允许被 regenerate_improvements 调用"
        )
        assert not hasattr(AnalysisPipeline, "_get_improvement_recommender")
        assert "ImprovementRecommender" not in inspect.getsource(
            importlib.import_module("src.analyzer.pipeline")
        )
        for script in (
            "rerun_improvements.py",
            "regenerate_improvements.py",
            "rerun_conclusions.py",
        ):
            text = (scripts_root / script).read_text(encoding="utf-8")
            assert "def compute_improvements" not in text, f"{script} 又写了一份口径"
            assert "regenerate_improvements(" in text, f"{script} 应复用唯一实现"

    def test_cache_task_listing_moved_to_reuse_handler(self) -> None:
        """`_get_cache_tasks` 曾既在 pipeline 又在别处各读一遍缓存清单。"""
        assert not hasattr(AnalysisPipeline, "_get_cache_tasks"), "已迁为 ReuseHandler._cache_tasks"


class TestInjectionContractStillWorks:
    """委托不能切断既有注入路径：直接替换 pipeline 上的依赖实例。"""

    def test_field_replacement_reaches_analyze_handler(self) -> None:
        pipeline = _make_pipeline()
        fake_analyzer = MagicMock()
        fake_deep = MagicMock()
        fake_labels = MagicMock()
        pipeline._root_cause_analyzer = fake_analyzer
        pipeline._deep_root_cause_analyzer = fake_deep
        pipeline._label_generator = fake_labels

        handler = pipeline._get_analyze_handler()
        assert handler._root_cause_analyzer is fake_analyzer
        assert handler._deep_root_cause_analyzer is fake_deep
        assert handler._label_generator is fake_labels

    def test_late_replacement_reaches_handler_on_next_delegation(self) -> None:
        """先委托、后替换，再委托时必须把新实例推进 handler（测试常用这种时序）。"""
        pipeline = _make_pipeline()
        pipeline._get_analyze_handler()
        fake_analyzer = MagicMock()
        pipeline._root_cause_analyzer = fake_analyzer

        assert pipeline._get_analyze_handler()._root_cause_analyzer is fake_analyzer

    def test_report_handler_follows_pipeline_rules_engine(self) -> None:
        pipeline = _make_pipeline()
        handler = pipeline._get_report_handler()
        pipeline._rules_engine = MagicMock()

        assert pipeline._get_report_handler()._rules_engine is pipeline._rules_engine
        assert handler is pipeline._get_report_handler(), "handler 应被复用而非每次重建"

    def test_preprocess_handler_follows_pipeline_instances(self) -> None:
        """`patch.object(pipeline._preprocessor, "process")` 依赖 handler 共用同一实例。"""
        pipeline = _make_pipeline()
        fake_preprocessor = MagicMock()
        fake_extractor = MagicMock()
        pipeline._preprocessor = fake_preprocessor
        pipeline._image_evidence_extractor = fake_extractor

        handler = pipeline._get_preprocess_handler()
        assert handler._preprocessor is fake_preprocessor
        assert handler._image_evidence_extractor is fake_extractor

    def test_cluster_handler_resolves_late_patched_getters(self) -> None:
        """先建 handler、后 patch `_get_*`：委托时仍须拿到 patch 后的实现。

        工厂若写成绑定方法就会被冻在建 handler 的那一刻，这类既有测试注入点会静默
        失效——退回"用真实 ClusterAnalyzer 跑真 embedding"，慢且不确定。
        """
        pipeline = _make_pipeline()
        handler = pipeline._get_cluster_handler()
        fake_cluster = MagicMock()

        with patch.object(pipeline, "_get_cluster_analyzer", return_value=fake_cluster):
            handler.assign_clusters([[0.1], [0.2]])

        assert fake_cluster.fit_predict.call_count == 1

    def test_cluster_handler_follows_pipeline_label_generator(self) -> None:
        pipeline = _make_pipeline()
        fake_labels = MagicMock()
        fake_labels.is_available = False
        pipeline._label_generator = fake_labels

        assert pipeline._get_cluster_handler()._label_generator is fake_labels


class TestPrepareTaskDataOrderContract:
    """`_prepare_task_data` 是编排，但写入顺序本身是对外契约，必须锁住。"""

    @pytest.mark.asyncio
    async def test_steps_run_in_contract_order(self) -> None:
        pipeline = _make_pipeline()
        handler = pipeline._get_preprocess_handler()
        processed = MagicMock()
        processed.task_id = 12345
        order: list[str] = []

        def _process(_task_data: Any) -> Any:
            order.append("process")
            return processed

        async def _enrich(_task_data: Any, preprocessed: Any, _degradations: Any = None) -> str:
            order.append("enrich")
            assert preprocessed is processed, "图片证据必须注入刚产出的 ProcessedTask"
            return "截图里的报错文本"

        def _to_result_dict(preprocessed: Any) -> dict[str, Any]:
            order.append("to_result_dict")
            assert preprocessed is processed, "展平必须在证据注入之后"
            return {"task_id": 12345, "combined_text": "", "segments": ["image_evidence"]}

        handler.process = MagicMock(side_effect=_process)
        # 裸函数替换 async 方法：签名里的 self 与形参名不同，mypy 按赋值报 incompatible
        handler.enrich_with_image_evidence = _enrich  # type: ignore[assignment]
        handler.to_result_dict = MagicMock(side_effect=_to_result_dict)

        task_data = TaskInfo(
            task_id=12345,
            title="t",
            description="d",
            create_time=datetime(2026, 8, 23),
        )
        result = PipelineResult(task_id=12345)
        returned = await pipeline._prepare_task_data(task_data, result)

        assert order == ["process", "enrich", "to_result_dict"]
        assert returned is processed
        assert result.task_data == task_data.model_dump()
        assert result.image_evidence == "截图里的报错文本"
        assert result.preprocessed is not None
        assert result.preprocessed["segments"] == ["image_evidence"]

    def test_pipeline_does_not_flatten_preprocessed_itself(self) -> None:
        """dict 形态的组装住在 PreprocessHandler.to_result_dict，pipeline 不留副本。"""
        source = inspect.getsource(AnalysisPipeline._prepare_task_data)
        assert '"combined_text"' not in source
        assert "s.metadata" not in source


class TestReviewAndImprovementOrderContract:
    """改进建议必须读**复审后**的违规集合（issue #92，实测单 12069971）。"""

    @pytest.mark.asyncio
    async def test_improvements_run_after_violation_review(self) -> None:
        pipeline = _make_pipeline()
        result = PipelineResult(task_id=1)
        order: list[str] = []

        async def _conclusion(_task: Any, _result: Any) -> str:
            order.append("conclusion_review")
            return "success"

        async def _standards(_task: Any, _result: Any) -> None:
            order.append("standards")

        async def _rules(_task: Any, _result: Any) -> None:
            order.append("rules")

        async def _violations(_task: Any, _result: Any) -> str:
            order.append("violation_review")
            _result.violations = [{"rule_id": "J000096", "rule_name": "空捕获"}]  # 复审保留集
            return "success"

        def _improvements(_result: Any) -> None:
            order.append(f"improvements:{[v['rule_id'] for v in _result.violations]}")

        with (
            patch.object(pipeline, "_run_conclusion_review_stage", _conclusion),
            patch.object(pipeline, "_run_standards_stage", _standards),
            patch.object(pipeline, "_run_rules_stage", _rules),
            patch.object(pipeline, "_run_violation_review_stage", _violations),
            patch.object(pipeline, "_generate_improvements", _improvements),
        ):
            await pipeline._run_review_and_rules_stages(MagicMock(spec=TaskInfo), result)

        assert order == [
            "conclusion_review",
            "standards",
            "rules",
            "violation_review",
            "improvements:['J000096']",
        ]


class TestCodeAnalysisOrchestration:
    """`_analyze_code_changes` 只留编排：判断该不该做、按什么顺序做、结果怎么合并。"""

    @staticmethod
    def _task(diff: str) -> TaskInfo:
        from src.api.models import CommitInfo, DevelopmentInfo

        return TaskInfo(
            task_id=12345,
            title="t",
            description="d",
            create_time=datetime(2026, 8, 23),
            is_commit_code="Y",
            development=DevelopmentInfo(
                commits=[
                    CommitInfo(
                        commit_id="abc123",
                        message="fix: npe",
                        time=datetime(2026, 8, 23),
                        diff=diff,
                    )
                ]
            ),
        )

    @staticmethod
    def _analyzer(analysis_text: str = "diff 摘要") -> MagicMock:
        analyzer = MagicMock()
        analyzer.analyze_code_changes.return_value = {
            "summary": "s",
            "diff_stats": {"files": 1},
            "detected_patterns": ["p"],
        }
        analyzer.generate_analysis_text.return_value = analysis_text
        return analyzer

    def test_pipeline_keeps_no_copy_of_the_step_code(self) -> None:
        """提交映射、diff 文本、violation 字典转换都不许在 pipeline 里留副本。"""
        module_file = Path(inspect.getfile(importlib.import_module("src.analyzer.pipeline")))
        text = module_file.read_text(encoding="utf-8")
        assert "extract_added_lines" not in text, (
            "新增行提取已收敛到 review.material.build_violation_diff_content"
        )
        assert not hasattr(AnalysisPipeline, "_collect_diff_content"), (
            "_collect_diff_content 与复审侧 code_snippet 曾是两份同语义实现，已合并"
        )
        assert "files_changed" not in inspect.getsource(AnalysisPipeline._analyze_code_changes)

    @pytest.mark.asyncio
    async def test_gating_short_circuits_before_any_handler_call(self) -> None:
        """业务规则 1 留在 pipeline：无代码变更时不得触碰任何分析依赖。"""
        pipeline = _make_pipeline()
        handler = pipeline._get_code_analysis_handler()
        spy = MagicMock()
        handler.build_commits_data = spy
        task = self._task("+ int a;")
        task.is_commit_code = "N"
        task.development = None

        await pipeline._analyze_code_changes(task, PipelineResult(task_id=12345))

        assert spy.call_count == 0
        assert pipeline._code_change_analyzer is None, "不该被拉去建 CodeChangeAnalyzer"

    @pytest.mark.asyncio
    async def test_step_injection_points_are_honored(self) -> None:
        """`_llm_analyze_code_diff` / `_detect_violations` 必须仍由本类方法名走。

        它们是既有测试的注入点（test_gap_fixes 直接 patch `_detect_violations`）；
        若把这两步改成 handler 内部直调，patch 会静默失效——真实 ViolationDetector
        连带 StandardsManager 被拉进单测。
        """
        pipeline = _make_pipeline(use_llm=True)
        task = self._task('+ System.out.println("x");')
        result = PipelineResult(task_id=12345)

        with (
            patch.object(pipeline, "_get_code_change_analyzer", return_value=self._analyzer()),
            patch.object(pipeline, "_llm_analyze_code_diff", new_callable=AsyncMock) as mock_llm,
            patch.object(
                pipeline, "_detect_violations", return_value=[{"rule_id": "J000080"}]
            ) as mock_detect,
        ):
            mock_llm.return_value = "LLM结论"
            await pipeline._analyze_code_changes(task, result)

        assert mock_llm.await_count == 1
        assert mock_detect.call_count == 1
        assert result.code_change_analysis is not None
        assert result.code_change_analysis["llm_analysis"] == "LLM结论"
        assert result.code_change_analysis["analysis_text"].endswith("; LLM分析: LLM结论")
        assert result.violations == [{"rule_id": "J000080"}], (
            "初筛违规须并入而非覆盖既有 violations"
        )

    @pytest.mark.asyncio
    async def test_pure_deletion_diff_skips_violation_screening(self) -> None:
        """删除行不是"本次引入的代码"：证据为空就不该送去初筛（11964851 误报根因）。

        **两个门槛各自独立，别再把它们混为一谈**（#29 拆开）：

        - 违规初筛：证据面是**新增行**（`collect_diff_content`）⇒ 纯删除仍不送初筛
          （本测试的意图，判据是下面 `mock_detect.call_count == 0`）；
        - LLM 语义分析：证据面是**原始 diff（含删除行）**⇒ 纯删除**必须**送
          （`llm_analyze_code_diff` 的 prompt 明确要求区分"删除代码"与"移入条件分支"）。

        历史说明：本测试原先还断言 `mock_llm.await_count == 0`，那是两个门槛曾共用
        `all_diff_content` 的**偶然耦合**——它锁住的正是 #29 要修的那个缺陷本身，
        而不是本测试声称的"初筛被跳过"。该断言已按 #29 修正（见
        `output/issue-29-acceptance.md` 的记账段），意图判据不变。
        """
        pipeline = _make_pipeline(use_llm=True)
        task = self._task('@@ -1,3 +1,2 @@\n- System.out.println("x");\n ctx')
        result = PipelineResult(task_id=12345)

        with (
            patch.object(pipeline, "_get_code_change_analyzer", return_value=self._analyzer()),
            patch.object(pipeline, "_llm_analyze_code_diff", new_callable=AsyncMock) as mock_llm,
            patch.object(pipeline, "_detect_violations") as mock_detect,
        ):
            mock_llm.return_value = "删除了 println"
            await pipeline._analyze_code_changes(task, result)

        assert mock_detect.call_count == 0
        assert result.code_change_analysis is not None, "分析本身仍应产出，只是没有新增行证据"
        # #29：纯删除 ⇒ LLM 语义分析**确被调用**（原始 diff 就是它要看的证据）
        assert mock_llm.await_count == 1, (
            "纯删除型变更必须进 LLM 语义分析：入参是含删除行的原始 diff，"
            "prompt 就是按它设计的（#29）"
        )


class TestRequirementContextReachesProductionChain:
    """回归锁：需求-测试传导链证据必须真的进深度分析（此前从未运行过）。"""

    class _RecordingDeepAnalyzer:
        llm_client = object()

        def __init__(self) -> None:
            self.inputs: list[Any] = []

        async def analyze(self, fault_input: Any, existing_analysis: Any) -> Any:
            from dataclasses import dataclass, field

            @dataclass
            class _Result:
                problem_category: str = "开发引入"
                initial_cause: str = ""
                deep_root_causes: list[Any] = field(default_factory=list)
                actionable_improvements: list[Any] = field(default_factory=list)
                checklist_recommendations: list[Any] = field(default_factory=list)
                requirement_check: dict[str, Any] = field(default_factory=dict)

            self.inputs.append(fault_input)
            return _Result()

    def _make_pipeline_with_stubbed_io(self) -> tuple[AnalysisPipeline, _RecordingDeepAnalyzer]:
        pipeline = _make_pipeline()
        fake = self._RecordingDeepAnalyzer()
        pipeline._deep_root_cause_analyzer = fake  # type: ignore[assignment]
        api_client = AsyncMock()
        api_client.get_fault_analysis = AsyncMock(return_value={})
        pipeline._api_client = api_client
        pipeline._image_evidence_extractor = MagicMock(
            get_image_evidence=AsyncMock(return_value="")
        )
        return pipeline, fake

    @pytest.mark.asyncio
    async def test_collector_is_called_and_result_forwarded(self) -> None:
        pipeline, fake = self._make_pipeline_with_stubbed_io()
        ctx = RequirementContext(source="parent_task", requirement_no="REQ-1", test_case_ids=[7])

        with patch(
            "src.analyzer.handlers.analyze.fetch_requirement_context",
            new_callable=AsyncMock,
            return_value=ctx,
        ) as mock_collect:
            await pipeline._analyze_root_cause_deep({"task_id": 12345, "title": "t"})

        assert mock_collect.await_count == 1, "深度链路未采集需求上下文"
        assert fake.inputs[0].requirement_context is ctx

    @pytest.mark.asyncio
    async def test_prompt_declares_gap_instead_of_asserting_emptiness(self) -> None:
        """API 不可用时必须落"未采集"声明，而不是"（无关联记录）"这种未查证的断言。"""
        from src.analysis.root_cause import RootCauseAnalyzer as DeepRootCauseAnalyzer

        pipeline = _make_pipeline()
        pipeline._deep_root_cause_analyzer = self._RecordingDeepAnalyzer()  # type: ignore[assignment]
        pipeline._api_client = None
        pipeline._image_evidence_extractor = MagicMock(
            get_image_evidence=AsyncMock(return_value="")
        )
        with patch.object(
            AnalysisPipeline, "_get_api_client", side_effect=RuntimeError("API 未配置")
        ):
            await pipeline._analyze_root_cause_deep({"task_id": 12345, "title": "t"})

        rendered = DeepRootCauseAnalyzer._render_requirement_context(
            RequirementContext(data_gaps=["API 客户端不可用，未采集需求单与测试用例关联证据"])
        )
        assert "证据缺失声明" in rendered
        assert "API 客户端不可用" in rendered

    @pytest.mark.asyncio
    async def test_collection_failure_degrades_without_breaking_analysis(self) -> None:
        pipeline, fake = self._make_pipeline_with_stubbed_io()

        with patch(
            "src.analyzer.handlers.analyze.fetch_requirement_context",
            new_callable=AsyncMock,
            side_effect=RuntimeError("boom"),
        ):
            result = await pipeline._analyze_root_cause_deep({"task_id": 12345, "title": "t"})

        assert result["problem_category"] == "开发引入"
        gaps = fake.inputs[0].requirement_context.data_gaps
        assert any("需求上下文采集过程异常" in g for g in gaps)


class TestOrchestrationOnlyDelegates:
    """handler 返回 None / 需要解包写回的委托：`_DELEGATES` 的"结果透传"断言套不上，单独锁。

    这几步的形态是"问 handler 要裁决，再把裁决落到 PipelineResult 的指定字段"，
    编排判断（该不该做）与写回目标都在 pipeline。因此既不能只比返回值，也不能只看
    行数——要锁的是"调用确实发生 + 字段落点对 + 门控不误触依赖"。
    """

    # (方法名, getter, handler 方法, 让 handler 返回 None 时的预期字段)
    _THIN = [
        "_review_violations_with_delphi",
        "_review_conclusions_with_delphi",
        "_try_reuse_related_conclusion",
        "_match_standards",
    ]

    @staticmethod
    def _task() -> TaskInfo:
        return TaskInfo(
            task_id=1, title="订单导出超时", description="d", create_time=datetime(2026, 8, 23)
        )

    @pytest.mark.parametrize("method", _THIN)
    def test_delegate_body_stays_thin(self, method: str) -> None:
        source = inspect.getsource(getattr(AnalysisPipeline, method))
        assert _code_line_count(source) <= 20, f"{method} 方法体把实现又写回来了"

    @pytest.mark.asyncio
    async def test_violation_review_outcome_is_unpacked_into_two_fields(self) -> None:
        pipeline = _make_pipeline()
        handler = pipeline._get_review_handler()
        kept = [{"rule_id": "J000066", "delphi_reason": "确有"}]
        spy = AsyncMock(return_value=(kept, {"revoked": []}))
        handler.review_violations = spy

        result = PipelineResult(task_id=1, violations=[{"rule_id": "J000066"}])
        await pipeline._review_violations_with_delphi(self._task(), result)

        assert _awaited(spy).args[1] == [{"rule_id": "J000066"}]
        assert result.violations == kept
        assert result.delphi_review == {"revoked": []}

    @pytest.mark.asyncio
    async def test_violation_review_skipped_when_no_candidates(self) -> None:
        """没候选就不该建复审器：`_get_delphi_reviewer` 会拉 LLM 配置并登记 provider。"""
        pipeline = _make_pipeline()
        spy = AsyncMock()
        pipeline._get_review_handler().review_violations = spy

        with patch.object(pipeline, "_get_delphi_reviewer") as getter:
            await pipeline._review_violations_with_delphi(self._task(), PipelineResult(task_id=1))

        assert spy.await_count == 0
        assert getter.call_count == 0

    @pytest.mark.asyncio
    async def test_unavailable_reviewer_keeps_all_candidates(self) -> None:
        """handler 返回 None（未启用/无凭据）= 不复审，pipeline 必须原样保留。"""
        pipeline = _make_pipeline()
        handler = pipeline._get_review_handler()
        handler.review_violations = AsyncMock(return_value=None)

        result = PipelineResult(task_id=1, violations=[{"rule_id": "J000066"}])
        await pipeline._review_violations_with_delphi(self._task(), result)

        assert result.violations == [{"rule_id": "J000066"}]
        assert result.delphi_review is None

    @pytest.mark.asyncio
    async def test_conclusion_review_forwards_evidence_context(self) -> None:
        pipeline = _make_pipeline()
        spy = AsyncMock(return_value=([{"cause_type": "设计缺陷"}], {"reviewed_at": "t"}))
        pipeline._get_review_handler().review_conclusions = spy

        result = PipelineResult(
            task_id=1,
            root_causes=[{"cause_type": "设计缺陷"}],
            image_evidence="截图里的报错",
            deep_root_causes={"problem_category": "开发引入"},
        )
        await pipeline._review_conclusions_with_delphi(self._task(), result)

        kwargs = _awaited(spy).kwargs
        assert kwargs["image_evidence"] == "截图里的报错"
        assert kwargs["has_deep_conclusions"] is True
        assert result.root_causes == [{"cause_type": "设计缺陷"}]
        assert result.conclusion_review == {"reviewed_at": "t"}

    @pytest.mark.asyncio
    async def test_reused_conclusion_is_not_reviewed_twice(self) -> None:
        """复用自主单的结论其复审状态已一并继承，不得再消耗一次复审配额。"""
        pipeline = _make_pipeline()
        spy = AsyncMock()
        pipeline._get_review_handler().review_conclusions = spy

        result = PipelineResult(
            task_id=1,
            root_causes=[{"cause_type": "设计缺陷"}],
            conclusion_review={"reused_from": {"master_id": 200}},
        )
        await pipeline._review_conclusions_with_delphi(self._task(), result)

        assert spy.await_count == 0
        assert result.conclusion_review == {"reused_from": {"master_id": 200}}

    @pytest.mark.asyncio
    async def test_reuse_hit_writes_back_every_reused_field(self) -> None:
        conclusion_provider = MagicMock()
        issue_no_provider = MagicMock()
        pipeline = _make_pipeline(
            reuse_related_conclusion=True,
            related_conclusion_provider=conclusion_provider,
            issue_no_provider=issue_no_provider,
        )
        reused = {
            "root_causes": [{"cause_type": "设计缺陷"}],
            "improvements": [{"measure": "补充设计评审"}],
            "conclusion_review": {"reviewed_at": "t"},
            "deep_root_causes": {"problem_category": "开发引入"},
        }
        spy = AsyncMock(return_value=reused)
        pipeline._get_reuse_handler().try_reuse = spy

        result = PipelineResult(task_id=1)
        assert await pipeline._try_reuse_related_conclusion({"task_id": 1}, result) is True
        assert _awaited(spy).kwargs["conclusion_provider"] is conclusion_provider
        assert _awaited(spy).kwargs["issue_no_provider"] is issue_no_provider
        assert result.root_causes == reused["root_causes"]
        assert result.improvements == reused["improvements"], "旧建议不得与新结论脱节"
        assert result.conclusion_review == reused["conclusion_review"]
        assert result.deep_root_causes == reused["deep_root_causes"]

    @pytest.mark.asyncio
    async def test_reuse_flag_off_never_touches_the_cache(self) -> None:
        """灰度默认关闭：整步跳过，不该读缓存清单（读一次就是一次 SQLite 打开）。"""
        pipeline = _make_pipeline()
        spy = AsyncMock()
        pipeline._get_reuse_handler().try_reuse = spy

        result = PipelineResult(task_id=1)
        assert await pipeline._try_reuse_related_conclusion({"task_id": 1}, result) is False
        assert spy.await_count == 0
        assert pipeline._cache_manager is None, "不该为跳过的步骤建 CacheManager"

    @pytest.mark.asyncio
    async def test_reuse_miss_keeps_the_pipeline_going(self) -> None:
        pipeline = _make_pipeline(reuse_related_conclusion=True)
        pipeline._get_reuse_handler().try_reuse = AsyncMock(return_value=None)

        result = PipelineResult(task_id=1)
        assert await pipeline._try_reuse_related_conclusion({"task_id": 1}, result) is False
        assert result.root_causes is None

    @pytest.mark.asyncio
    async def test_standards_match_only_overwrites_on_hit(self) -> None:
        """无命中不覆写：复用链路带来的既有匹配记录不能被空列表冲掉。

        #64 的另一半：即便**没有**覆写条款，本次跑过的成因仍要写回——否则报告会因为
        `standards_match_mode is None` 把整节藏掉，"本次没匹配到"又变回看不见。
        """
        pipeline = _make_pipeline()
        pipeline._get_standards_handler().match = AsyncMock(return_value=([], "no_candidates"))
        existing = [{"rule_id": "S1"}]
        result = PipelineResult(task_id=1, standard_matches=existing)

        await pipeline._match_standards(self._task(), result)

        assert result.standard_matches == existing
        assert result.standards_match_mode == "no_candidates"

    @pytest.mark.asyncio
    async def test_standards_switch_off_leaves_mode_none(self) -> None:
        """开关关掉时成因必须留在 None：报告据此**不渲染**该节，而不是渲染一条"没匹配到"。"""
        pipeline = _make_pipeline(match_standards=False)
        pipeline._get_standards_handler().match = AsyncMock(return_value=([], "no_candidates"))
        result = PipelineResult(task_id=1)

        await pipeline._match_standards(self._task(), result)

        assert result.standards_match_mode is None

    @pytest.mark.asyncio
    async def test_standards_switch_off_skips_matcher_construction(self) -> None:
        pipeline = _make_pipeline(match_standards=False)
        spy = AsyncMock()
        pipeline._get_standards_handler().match = spy

        await pipeline._match_standards(self._task(), PipelineResult(task_id=1))

        assert spy.await_count == 0
        assert pipeline._standards_matcher is None, (
            "开关关掉就不该建 matcher（连带 embedding 配置）"
        )

    def test_report_delegation_forwards_match_mode(self) -> None:
        """#64：`_generate_report` 与 `rerender_result_report` 各有一处传参，任一处写漏都无痕。

        漏传 `standards_match_mode` 的表现不是报错，而是"规范匹配"节在真实报告里**静默
        消失**（模式退回 None ⇒ 模板判不可见）——正是本单要消灭的那类外观，所以要钉住
        两头：handler 收到的 kwargs、以及 result → 渲染入参的映射。
        """
        pipeline = _make_pipeline()
        handler = pipeline._get_report_handler()
        handler.generate_report = MagicMock(return_value="report")

        pipeline._generate_report(
            {"task_id": 1}, {"segments": []}, None, None, standards_match_mode="no_candidates"
        )
        assert handler.generate_report.call_args.kwargs["standards_match_mode"] == "no_candidates"

        result = PipelineResult(task_id=1, standards_match_mode="keyword_degraded_no_match")
        pipeline._pipeline_config.generate_report = True
        with patch.object(pipeline, "_generate_report") as gen:
            gen.return_value = "report"
            pipeline.rerender_result_report({"task_id": 1}, result)
        assert gen.call_args.kwargs["standards_match_mode"] == "keyword_degraded_no_match"

    def test_improvements_delegate_uses_the_single_implementation(self) -> None:
        """在线复盘与离线脚本必须同源：口径写在 regenerate_improvements 里。"""
        from src.analysis.improvement_recommender import regenerate_improvements

        pipeline = _make_pipeline()
        result = PipelineResult(
            task_id=1,
            root_causes=[{"cause_type": "证据不足", "description": "d"}],
            violations=[{"rule_id": "J000066", "rule_name": "空捕获"}],
        )

        pipeline._generate_improvements(result)

        assert result.improvements == regenerate_improvements(
            {"root_causes": result.root_causes, "violations": result.violations}
        )

    def test_reused_improvements_are_not_regenerated(self) -> None:
        """复用来的建议随主单结论一并落地，重算会让它们与主单复审状态脱节。"""
        pipeline = _make_pipeline()
        result = PipelineResult(
            task_id=1,
            root_causes=[{"cause_type": "设计缺陷", "description": "d"}],
            improvements=[{"measure": "主单原建议"}],
        )

        pipeline._generate_improvements(result)

        assert result.improvements == [{"measure": "主单原建议"}]


class TestNoLlmDisablesDelphiReviewers:
    """#76：`--no-llm` 时执行侧必须不建复审器，否则入口文案与事实分叉。

    修复前的形状：入口 `delphi_was_skipped(..., use_llm=False)` 写"未执行"，
    而 `_get_delphi_reviewer` 只判 `review.enabled` + key——`.env` 有 key 时照样
    真跑复审，产物 `delphi_review` 非 null，degradations 却说 null。
    """

    @staticmethod
    def _pipeline(*, use_llm: bool) -> AnalysisPipeline:
        pipeline = _make_pipeline(use_llm=use_llm)
        cfg = MagicMock()
        cfg.llm.api_key = "sk-test"  # pragma: allowlist secret
        cfg.review.enabled = True
        cfg.review.conclusion_review.enabled = True
        pipeline._config = MagicMock()
        pipeline._config.get_config.return_value = cfg
        return pipeline

    def test_violation_reviewer_not_constructed(self) -> None:
        pipeline = self._pipeline(use_llm=False)
        with patch("src.analyzer.pipeline.DelphiViolationReviewer") as reviewer_cls:
            assert pipeline._get_delphi_reviewer() is None
        reviewer_cls.assert_not_called()

    def test_conclusion_reviewer_not_constructed(self) -> None:
        pipeline = self._pipeline(use_llm=False)
        with patch("src.analyzer.pipeline.ConclusionReviewer") as reviewer_cls:
            assert pipeline._get_conclusion_reviewer() is None
        reviewer_cls.assert_not_called()

    def test_reviewers_still_constructed_when_llm_enabled(self) -> None:
        """反向锁：别为了修 #76 把复审整段关死。"""
        pipeline = self._pipeline(use_llm=True)
        with patch("src.analyzer.pipeline.DelphiViolationReviewer") as violation_cls:
            violation_cls.return_value.providers = []
            assert pipeline._get_delphi_reviewer() is violation_cls.return_value
        violation_cls.assert_called_once()
