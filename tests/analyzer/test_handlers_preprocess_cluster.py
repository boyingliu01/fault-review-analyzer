"""PreprocessHandler / ClusterHandler 的独立单元测试（#13 AC「每个 Handler 有独立单测」）。

这些用例刻意**不经过 pipeline**：handler 的行为契约（段形状、降级、拼接顺序、
结果键集合）应当能被单独驱动，否则"拆分"只是把代码挪了个位置却没换来可测性。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.analyzer.handlers.cluster import ClusterHandler
from src.analyzer.handlers.preprocess import PreprocessHandler
from src.api.models import CommitInfo, DevelopmentInfo, TaskInfo
from src.preprocessor.models import ProcessedTask, TextSegment


def _task(task_id: int = 1, title: str = "故障单", description: str = "描述") -> TaskInfo:
    return TaskInfo(
        task_id=task_id,
        title=title,
        description=description,
        create_time=datetime(2026, 8, 23),
    )


def _task_with_diff(task_id: int = 1, *, diff: str = "+x") -> TaskInfo:
    return _task(task_id).model_copy(
        update={
            "development": DevelopmentInfo(
                commits=[
                    CommitInfo(
                        commit_id=f"c{task_id}",
                        message="fix",
                        author="dev",
                        time=datetime(2026, 8, 24),
                        changes=["a.py"],
                        diff=diff,
                        branch="main",
                        repository="repo",
                    )
                ]
            )
        }
    )


def _processed(task_id: int = 1, text: str = "正文", title: str = "故障单") -> ProcessedTask:
    return ProcessedTask(
        task_id=task_id,
        combined_text=text,
        segments=[TextSegment(task_id=task_id, type="description", content=text)],
        metadata={"title": title},
    )


class TestPreprocessHandler:
    def test_process_delegates_to_injected_preprocessor(self) -> None:
        preprocessor = MagicMock()
        preprocessor.process.return_value = "P"
        handler = PreprocessHandler(preprocessor=preprocessor)

        assert handler.process(_task()) == "P"
        assert preprocessor.process.call_args[0][0].task_id == 1

    def test_process_batch_preserves_order(self) -> None:
        preprocessor = MagicMock()
        preprocessor.process_batch.return_value = ["a", "b"]
        handler = PreprocessHandler(preprocessor=preprocessor)

        assert handler.process_batch([_task(1), _task(2)]) == ["a", "b"]

    def test_defaults_construct_without_injection(self) -> None:
        """不喂依赖也要能用（脚本里直接 new handler 的用法不该报错）。"""
        handler = PreprocessHandler()
        assert handler.process(_task()).combined_text

    def test_to_result_dict_shape(self) -> None:
        """对外 dict 的键集合是序列化契约。"""
        processed = _processed(text="正文")
        processed.segments.append(
            TextSegment(task_id=1, type="image_evidence", content="截图", metadata={"k": 1})
        )

        result = PreprocessHandler().to_result_dict(processed)

        assert set(result) == {"task_id", "combined_text", "segments"}
        assert result["task_id"] == 1
        assert result["combined_text"] == "正文"
        assert result["segments"] == [
            {"type": "description", "content": "正文", "metadata": {}},
            {"type": "image_evidence", "content": "截图", "metadata": {"k": 1}},
        ]

    @pytest.mark.asyncio
    async def test_enrich_appends_segment_and_syncs_combined_text(self) -> None:
        extractor = MagicMock()
        extractor.get_image_evidence = AsyncMock(return_value="截图里的报错")
        handler = PreprocessHandler(image_evidence_extractor=extractor)
        processed = _processed()

        evidence = await handler.enrich_with_image_evidence(_task(), processed)

        assert evidence == "截图里的报错"
        assert processed.segments[-1].type == "image_evidence"
        assert processed.segments[-1].metadata == {"source": "cos_images"}
        assert processed.combined_text.endswith("[图片证据]\n截图里的报错")

    @pytest.mark.asyncio
    async def test_enrich_without_evidence_leaves_task_untouched(self) -> None:
        extractor = MagicMock()
        extractor.get_image_evidence = AsyncMock(return_value="")
        handler = PreprocessHandler(image_evidence_extractor=extractor)
        processed = _processed()

        assert await handler.enrich_with_image_evidence(_task(), processed) == ""
        assert len(processed.segments) == 1
        assert processed.combined_text == "正文"

    @pytest.mark.asyncio
    async def test_enrich_partial_evidence_still_records_gap(self) -> None:
        """10 张读到 8 张时不能把漏读的 2 张在产物里藏起来。"""
        extractor = MagicMock()

        async def _partial(_data: object, *, gap_reasons: list[str] | None = None) -> str:
            assert gap_reasons is not None
            gap_reasons.append("已跳过 2 张 cos-devspace 截图")
            return "读到的一张图"

        extractor.get_image_evidence = AsyncMock(side_effect=_partial)
        handler = PreprocessHandler(image_evidence_extractor=extractor)
        processed = _processed()
        notes: list[Any] = []

        evidence = await handler.enrich_with_image_evidence(_task(), processed, notes)

        assert evidence == "读到的一张图"
        assert processed.segments[-1].type == "image_evidence"
        assert [note.step for note in notes] == ["preprocess.image_evidence"]
        assert "2 张" in notes[0].reason

    @pytest.mark.asyncio
    async def test_enrich_failure_degrades_to_no_evidence(self) -> None:
        """读图失败是"证据缺失"，不是"分析失败"——不得向上抛。"""
        extractor = MagicMock()
        extractor.get_image_evidence = AsyncMock(side_effect=RuntimeError("下载超时"))
        handler = PreprocessHandler(image_evidence_extractor=extractor)
        processed = _processed()

        assert await handler.enrich_with_image_evidence(_task(), processed) == ""
        assert processed.combined_text == "正文"


class TestClusterHandlerTexts:
    def _handler(self, code_analyzer: Any) -> ClusterHandler:
        return ClusterHandler(code_change_analyzer_factory=lambda: code_analyzer)

    def test_text_only_when_no_commits(self) -> None:
        analyzer = MagicMock()
        handler = self._handler(analyzer)

        texts, has_code = handler.build_cluster_texts([_task()], [_processed(text="纯文本")])

        assert texts == ["纯文本"]
        assert has_code is False
        analyzer.generate_analysis_text.assert_not_called()

    def test_commits_without_diff_do_not_switch_mode(self) -> None:
        """有提交但无 diff 时不能谎报 code_change_enhanced —— clustering_mode 是对外字段。"""
        analyzer = MagicMock()
        handler = self._handler(analyzer)

        texts, has_code = handler.build_cluster_texts(
            [_task_with_diff(diff="")], [_processed(text="纯文本")]
        )

        assert texts == ["纯文本"]
        assert has_code is False
        analyzer.generate_analysis_text.assert_not_called()

    def test_code_analysis_text_is_prepended(self) -> None:
        analyzer = MagicMock()
        analyzer.generate_analysis_text.return_value = "改了 a.py"
        handler = self._handler(analyzer)

        texts, has_code = handler.build_cluster_texts(
            [_task_with_diff(diff="+x")], [_processed(text="故障正文")]
        )

        assert texts == ["[代码变更分析] 改了 a.py [故障描述] 故障正文"]
        assert has_code is True
        commit = analyzer.generate_analysis_text.call_args[0][0][0]
        # 本测试的意图是"分析文本被前置"（见函数名与上面两行断言）；下面只核对提交视图
        # **透传的既有键**，用子集判据而不是全等：`to_analysis_commits` 的**精确键集**
        # 由 `test_handlers_code_analysis.py::TestToAnalysisCommits::test_maps_every_key_exactly`
        # 单点锁住；在这里再抄一遍全等式会让每次加字段变成两处维护，且失败信息指向本文件
        # （一个与"加字段"无关的测试），把根因指错地方。#52 加 3 个键时正是这样红过一次。
        assert {
            key: commit[key]
            for key in (
                "commit_id",
                "author",
                "message",
                "diff",
                "files_changed",
                "branch",
                "repository",
                "timestamp",
            )
        } == {
            "commit_id": "c1",
            "author": "dev",
            "message": "fix",
            "diff": "+x",
            "files_changed": ["a.py"],
            "branch": "main",
            "repository": "repo",
            "timestamp": "2026-08-24T00:00:00",
        }

    def test_missing_analyzer_factory_fails_loud(self) -> None:
        """依赖未装配要立刻报错，不能静默走出第二条路径。"""
        with pytest.raises(RuntimeError, match="CodeChangeAnalyzer"):
            ClusterHandler().build_cluster_texts([_task()], [_processed()])

    def test_assign_clusters_feeds_numpy_to_analyzer(self) -> None:
        import numpy as np

        analyzer = MagicMock()
        analyzer.fit_predict.return_value = MagicMock(labels=[0, -1])
        handler = ClusterHandler(cluster_analyzer_factory=lambda: analyzer)

        assert handler.assign_clusters([[0.1, 0.2], [0.3, 0.4]]) == [0, -1]
        passed = analyzer.fit_predict.call_args[0][0]
        assert isinstance(passed, np.ndarray)
        assert passed.shape == (2, 2)


class TestClusterHandlerLabels:
    def _label_gen(self, available: bool = True) -> MagicMock:
        gen = MagicMock()
        gen.is_available = available
        gen.generate_for_cluster = AsyncMock()
        return gen

    @pytest.mark.asyncio
    async def test_unavailable_generator_returns_empty(self) -> None:
        handler = ClusterHandler(label_generator=self._label_gen(available=False))

        assert await handler.generate_cluster_labels([_task()], [_processed()], [0]) == {}

    @pytest.mark.asyncio
    async def test_builds_generator_from_factory_when_not_injected(self) -> None:
        gen = self._label_gen()
        gen.generate_for_cluster.return_value = MagicMock(summary="数据库类", labels=[])
        built: list[str] = []

        def _factory() -> MagicMock:
            built.append("built")
            return gen

        handler = ClusterHandler(label_generator_factory=_factory)
        result = await handler.generate_cluster_labels(
            [_task(description="连接池耗尽")], [_processed()], [0]
        )

        assert result == {0: "数据库类"}
        assert built == ["built"]
        # 成员条目按簇聚合，携带 title/description 供 LLM 归纳
        assert gen.generate_for_cluster.call_args[0][0] == [
            {"cluster_id": 0, "title": "故障单", "description": "连接池耗尽"}
        ]

    @pytest.mark.asyncio
    async def test_noise_skipped_and_summary_falls_back_to_first_label(self) -> None:
        gen = self._label_gen()
        fallback = MagicMock(summary="")
        fallback.labels = [MagicMock()]
        fallback.labels[0].name = "兜底标签"
        gen.generate_for_cluster = AsyncMock(return_value=fallback)
        handler = ClusterHandler(label_generator=gen)

        result = await handler.generate_cluster_labels(
            [_task(1), _task(2)], [_processed(), _processed()], [0, -1]
        )

        assert result == {0: "兜底标签"}  # -1 是噪声点，不生成簇标签
        assert gen.generate_for_cluster.await_count == 1

    @pytest.mark.asyncio
    async def test_one_cluster_failure_does_not_drop_others(self) -> None:
        gen = self._label_gen()

        async def _by_cluster(members: list[dict[str, Any]]) -> Any:
            if members[0]["cluster_id"] == 0:
                msg = "LLM 超时"
                raise RuntimeError(msg)
            return MagicMock(summary="好的那簇", labels=[])

        gen.generate_for_cluster = AsyncMock(side_effect=_by_cluster)
        handler = ClusterHandler(label_generator=gen)

        result = await handler.generate_cluster_labels(
            [_task(1), _task(2)], [_processed(), _processed()], [0, 1]
        )

        assert result == {1: "好的那簇"}


class TestClusterHandlerResult:
    def _handler(self) -> ClusterHandler:
        return ClusterHandler(code_change_analyzer_factory=lambda: MagicMock())

    def test_result_keys_and_counts(self) -> None:
        handler = self._handler()
        long_text = "T" * 300

        result = handler.build_result(
            task_ids=[1, 2, 3],
            tasks_data=[_task_with_diff(1), _task(2), _task(3)],
            processed_tasks=[
                _processed(1, text=long_text, title="A"),
                _processed(2, text="x", title="B"),
                _processed(3, text="y", title="C"),
            ],
            texts=[long_text, "x", "y"],
            labels_list=[0, 0, -1],
            cluster_labels={0: "同题簇"},
            has_code_data=False,
        )

        assert set(result) == {
            "tasks",
            "cluster_count",
            "noise_count",
            "noise_tasks",
            "cluster_labels",
            "total_requested",
            "total_found",
            "clustering_mode",
        }
        assert result["cluster_count"] == 1  # -1 不计入簇数
        assert result["noise_count"] == 1
        assert result["noise_tasks"] == [
            {
                "task_id": 3,
                "title": "C",
                "reason": "噪声点：不归属于任何聚类簇，建议单独进行根因分析",
            }
        ]
        assert result["total_requested"] == 3
        assert result["total_found"] == 3
        assert result["clustering_mode"] == "text_only"
        # text 只回传前 200 字符（对外载荷要有界）
        assert result["tasks"][0]["text"] == "T" * 200
        assert result["tasks"][0]["has_code_analysis"] is True
        assert result["tasks"][1]["has_code_analysis"] is False

    def test_tasks_are_scoped_to_processed_results(self) -> None:
        """tasks 列表按 processed_tasks 产出：预处理缺条时不硬凑原始任务。"""
        result = self._handler().build_result(
            task_ids=[1, 2],
            tasks_data=[_task(1), _task(2)],
            processed_tasks=[_processed(1)],
            texts=["x", "y"],
            labels_list=[0, 1],
            cluster_labels={},
            has_code_data=False,
        )

        assert [t["task_id"] for t in result["tasks"]] == [1]
        assert result["total_found"] == 2


class TestHasCodeAnalysis:
    @pytest.mark.parametrize(
        "index,expected",
        [(0, True), (1, False), (2, False), (9, False)],
    )
    def test_boundaries(self, index: int, expected: bool) -> None:
        tasks = [
            _task_with_diff(1, diff="+x"),
            _task_with_diff(2, diff=""),
            _task(3),
        ]

        assert ClusterHandler.has_code_analysis(tasks, index) is expected
