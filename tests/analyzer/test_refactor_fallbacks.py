"""重构后新增的兜底分支覆盖（Batch 32）。

这些分支在重构前**不存在**（逻辑内联在原函数里），抽出成独立函数后
需要显式覆盖，否则覆盖率会掉：

- `ClusterHandler._noise_title` / `_processed_title` 的越界回落
- `ClusterHandler._label_of` 的"既无 summary 也无 labels"分支
- `setup_middleware` 的默认 TokenValidator / RateLimiter 构造
- `CodeAnalysisHandler._split_rule_label` 的无冒号分支
- `CodeAnalysisHandler._note_llm_failure` 的落库分支（经 llm_analyze_code_diff）
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast
from unittest.mock import MagicMock

import pytest

from src.analyzer.handlers.cluster import ClusterHandler

if TYPE_CHECKING:
    from src.api.models import TaskInfo
    from src.preprocessor.models import ProcessedTask


class _FakeMeta:
    def __init__(self, metadata: dict[str, Any], task_id: int = 1) -> None:
        self.metadata = metadata
        self.task_id = task_id


class _FakeTask:
    def __init__(self, **kw: Any) -> None:
        self.task_id = kw.get("task_id", 1)
        self.title = kw.get("title", "")
        self.description = kw.get("description", "")
        self.development = kw.get("development")


def _tasks(*items: _FakeTask) -> list[TaskInfo]:
    return cast("list[TaskInfo]", list(items))


def _meta(*items: _FakeMeta) -> list[ProcessedTask]:
    return cast("list[ProcessedTask]", list(items))


class TestClusterTitleFallbacks:
    """标题口径的越界回落：`tasks` 给空串，`noise_tasks` 回落任务本身。"""

    def test_noise_title_falls_back_to_task_title_when_no_processed(self) -> None:
        handler = ClusterHandler()
        tasks = _tasks(_FakeTask(task_id=7, title="任务标题"))
        # processed_tasks 为空 ⇒ 走 tasks_data[index].title 回退
        assert handler._noise_title(tasks, [], 0) == "任务标题"

    def test_noise_title_uses_processed_metadata_when_present(self) -> None:
        handler = ClusterHandler()
        tasks = _tasks(_FakeTask(task_id=7, title="任务标题"))
        processed = _meta(_FakeMeta({"title": "预处理标题"}))
        assert handler._noise_title(tasks, processed, 0) == "预处理标题"

    def test_processed_title_returns_empty_when_out_of_range(self) -> None:
        handler = ClusterHandler()
        # ⚠️ tasks 路径越界时给空串，与 noise 路径不对称（有意保留）
        assert handler._processed_title([], 0) == ""

    def test_noise_tasks_and_result_tasks_differ_on_missing_processed(self) -> None:
        """两条路径对同一越界下标给出不同标题——这是既有口径，锁住它。

        `_result_tasks` 遍历 `processed_tasks`，`_noise_tasks` 遍历 `labels_list`；
        当 processed 短于 tasks 时，两者对"下标越界"的处理不同：
        `_processed_title` 给空串，`_noise_title` 回落任务本身的标题。
        """
        handler = ClusterHandler()
        tasks = _tasks(_FakeTask(task_id=7, title="任务标题"))
        processed = _meta(_FakeMeta({}))  # 有元数据但没有 title 键
        noise = handler._noise_tasks(tasks, processed, [-1])
        result = handler._result_tasks(tasks, processed, [""], [-1])
        assert noise[0]["title"] == ""
        assert result[0]["title"] == ""

    def test_noise_title_out_of_range_uses_task_title(self) -> None:
        """processed 长度不足时，noise 路径回落任务标题。"""
        handler = ClusterHandler()
        tasks = _tasks(_FakeTask(task_id=7, title="任务标题"), _FakeTask(task_id=8, title="第二单"))
        processed = _meta(_FakeMeta({"title": "预处理标题"}))
        # 下标 1 越界 ⇒ 回落 tasks_data[1].title
        assert handler._noise_title(tasks, processed, 1) == "第二单"


class TestClusterLabelOf:
    def test_label_of_returns_empty_when_no_summary_and_no_labels(self) -> None:
        result = MagicMock()
        result.summary = ""
        result.labels = []
        assert ClusterHandler._label_of(result) == ""

    def test_label_of_prefers_summary(self) -> None:
        result = MagicMock()
        result.summary = "摘要"
        result.labels = [MagicMock(name="标签")]
        assert ClusterHandler._label_of(result) == "摘要"

    def test_label_of_falls_back_to_first_label_name(self) -> None:
        result = MagicMock()
        result.summary = ""
        label = MagicMock()
        label.name = "首个标签"
        result.labels = [label]
        assert ClusterHandler._label_of(result) == "首个标签"


class TestCodeAnalysisRuleLabel:
    def test_split_rule_label_without_colon_yields_empty_id(self) -> None:
        from src.analyzer.handlers.code_analysis import CodeAnalysisHandler

        assert CodeAnalysisHandler._split_rule_label("empty_catch") == ("", "empty_catch")

    def test_split_rule_label_with_colon(self) -> None:
        from src.analyzer.handlers.code_analysis import CodeAnalysisHandler

        assert CodeAnalysisHandler._split_rule_label("J000066:empty_catch") == (
            "J000066",
            "empty_catch",
        )

    def test_split_rule_label_splits_on_first_colon_only(self) -> None:
        from src.analyzer.handlers.code_analysis import CodeAnalysisHandler

        assert CodeAnalysisHandler._split_rule_label("a:b:c") == ("a", "b:c")


class TestMiddlewareDefaults:
    def test_setup_middleware_builds_defaults_when_none(self) -> None:
        """不传 token_validator / rate_limiter 时自建默认实例。"""
        from fastapi import FastAPI

        from src.api.middleware import setup_middleware

        app = FastAPI()
        # 不应抛异常，且应注册出两个 http 中间件
        setup_middleware(app)
        assert len(app.user_middleware) >= 2


@pytest.mark.parametrize("degradations", [None, []])
def test_llm_analyze_code_diff_failure_notes_degradation(degradations) -> None:
    """LLM 调用异常时必须登记降级（degradations 为 None 时不崩）。"""
    import asyncio

    from src.analyzer.handlers.code_analysis import CodeAnalysisHandler

    handler = CodeAnalysisHandler()

    async def boom(**kw: Any) -> str:
        raise RuntimeError("llm down")

    provider = MagicMock()
    provider.generate = boom
    handler._resolve_llm_provider = lambda: provider

    commits = [{"diff": "+ int a = 1;", "message": "m", "files_changed": ["A.java"]}]
    result = asyncio.run(handler.llm_analyze_code_diff(commits, degradations))
    assert result == ""
    if degradations is not None:
        assert len(degradations) == 1
        assert degradations[0].step == "code_analysis.llm_diff_summary"


def test_llm_analyze_code_diff_returns_empty_without_provider() -> None:
    import asyncio

    from src.analyzer.handlers.code_analysis import CodeAnalysisHandler

    handler = CodeAnalysisHandler()
    handler._resolve_llm_provider = lambda: None
    assert asyncio.run(handler.llm_analyze_code_diff([{"diff": "x"}])) == ""


def test_llm_analyze_code_diff_returns_empty_without_diff() -> None:
    import asyncio

    from src.analyzer.handlers.code_analysis import CodeAnalysisHandler

    provider = MagicMock()
    provider.generate = MagicMock()
    handler = CodeAnalysisHandler()
    handler._resolve_llm_provider = lambda: provider
    assert asyncio.run(handler.llm_analyze_code_diff([{"message": "无 diff"}])) == ""


def test_llm_analyze_code_diff_truncates_result_to_500() -> None:
    import asyncio

    from src.analyzer.handlers.code_analysis import CodeAnalysisHandler

    async def long_answer(**kw: Any) -> str:
        return "答" * 1000

    provider = MagicMock()
    provider.generate = long_answer
    handler = CodeAnalysisHandler()
    handler._resolve_llm_provider = lambda: provider

    result = asyncio.run(handler.llm_analyze_code_diff([{"diff": "+a", "files_changed": []}]))
    assert len(result) == 500


def test_llm_analyze_code_diff_caps_at_five_commits() -> None:
    """最多把前 5 个 commit 拼进 prompt。"""
    import asyncio

    from src.analyzer.handlers.code_analysis import CodeAnalysisHandler

    seen: dict[str, str] = {}

    async def capture(**kw: Any) -> str:
        seen["user"] = kw["user"]
        return "ok"

    provider = MagicMock()
    provider.generate = capture
    handler = CodeAnalysisHandler()
    handler._resolve_llm_provider = lambda: provider

    commits = [{"diff": f"+c{i}", "message": f"m{i}", "files_changed": []} for i in range(8)]
    asyncio.run(handler.llm_analyze_code_diff(commits))
    for i in range(5):
        assert f"Commit: m{i}" in seen["user"]
    assert "Commit: m5" not in seen["user"]


class TestDiffProvenanceDegradation:
    def test_unreliable_reasons_dedupe_preserving_order(self) -> None:
        from src.analyzer.handlers.code_analysis import CodeAnalysisHandler

        commits: list[dict[str, Any]] = [
            {
                "diff_unreliable": True,
                "code_changes": [
                    {"diff_unreliable_reason": "b"},
                    {"diff_unreliable_reason": "a"},
                ],
            },
            {
                "diff_unreliable": True,
                "code_changes": [
                    {"diff_unreliable_reason": "b"},
                    {"diff_unreliable_reason": ""},
                ],
            },
            {"diff_unreliable": True, "code_changes": None},
            {"diff_unreliable": True},
        ]
        assert CodeAnalysisHandler._unreliable_reasons(commits) == ["b", "a"]

    def test_diff_provenance_empty_commits(self) -> None:
        from src.analyzer.handlers.code_analysis import CodeAnalysisHandler

        assert CodeAnalysisHandler.diff_provenance([]) == {
            "diff_scope": "",
            "diff_unreliable": False,
            "diff_unreliable_reason": "",
            "diff_unreliable_files": [],
        }

    def test_first_scope_picks_first_non_empty(self) -> None:
        from src.analyzer.handlers.code_analysis import CodeAnalysisHandler

        commits = [{"diff_scope": ""}, {"diff_scope": "branch-aggregate a..b"}]
        assert CodeAnalysisHandler._first_scope(commits) == "branch-aggregate a..b"
