"""#52 AC2/AC3 的**传导**锁：diff 口径与可信度必须从 client 走到产物。

`client.get_commits()` 是唯一知道服务端返回形状的地方（它判定
`operType=modify` + 空 `latestContent` 这个假删除形态），但读产物的人看的是
`code_change_analysis`。若中间任何一跳把 `diff_scope` / `diff_unreliable` 丢掉，
`diff_stats.total_removed=1573` 就会重新变成"事实"——这正是 11802887 的失真路径。

本文件锁的就是这条链：`CommitInfo` → `to_analysis_commits` → `build_analysis`。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from unittest.mock import MagicMock

from src.analyzer.handlers.code_analysis import CodeAnalysisHandler, to_analysis_commits
from src.api.models import CodeChange, CommitInfo

UNRELIABLE_REASON = (
    "operType=modify 但 latestContent 为空（A.java）：服务端未返回修改后内容，"
    "diffContent 呈现为'整文件删除'，该文件 diff 不可信"
)


def _analyzer() -> MagicMock:
    analyzer = MagicMock()
    analyzer.analyze_code_changes.return_value = {
        "summary": {"total_commits": 1},
        "diff_stats": {"total_added": 0, "total_removed": 1573},
        "detected_patterns": [],
    }
    analyzer.generate_analysis_text.return_value = "整文件删除"
    return analyzer


def _commit(*, scope: str, unreliable: bool) -> CommitInfo:
    return CommitInfo(
        commit_id="a429a38e",
        message="[900118028] 5227a690..a429a38e",
        time=datetime(2026, 9, 22),
        changes=["A.java"],
        # #84 之后 client 已把不可信文件的 diff 排除，这里复刻真实形态
        diff=""
        if unreliable
        else "@@ -1,1 +1,2 @@\n-package com.example;\n+package com.example.v2;\n",
        diff_scope=scope,
        diff_unreliable=unreliable,
        code_changes=[
            CodeChange(
                file_path="A.java",
                change_type="modify",
                old_content="package com.example;",
                new_content="",
                diff_unreliable=unreliable,
                diff_unreliable_reason=UNRELIABLE_REASON if unreliable else "",
            )
        ],
    )


class TestCommitViewCarriesProvenance:
    """第一跳：`to_analysis_commits` 不得丢掉 #52 新增的字段。"""

    def test_scope_survives_the_mapping(self) -> None:
        view = to_analysis_commits(
            [_commit(scope="branch-aggregate 5227a690..a429a38e", unreliable=True)]
        )
        assert view[0]["diff_scope"] == "branch-aggregate 5227a690..a429a38e"

    def test_unreliable_flag_survives_the_mapping(self) -> None:
        view = to_analysis_commits([_commit(scope="s", unreliable=True)])
        assert view[0]["diff_unreliable"] is True

    def test_file_level_detail_survives_the_mapping(self) -> None:
        """原因在文件级，所以文件级明细必须一并带过去。"""
        view = to_analysis_commits([_commit(scope="s", unreliable=True)])
        assert view[0]["code_changes"][0]["diff_unreliable"] is True
        assert view[0]["code_changes"][0]["diff_unreliable_reason"] == UNRELIABLE_REASON


class TestBuildAnalysisExposesProvenance:
    """第二跳：产物 `code_change_analysis` 必须自解释。"""

    @staticmethod
    def _build(commits_data: list[dict[str, Any]]) -> dict[str, Any]:
        handler = CodeAnalysisHandler(code_change_analyzer_factory=_analyzer)
        return handler.build_analysis(commits_data, "")

    def test_scope_and_flag_reach_the_product(self) -> None:
        view = to_analysis_commits(
            [_commit(scope="branch-aggregate 5227a690..a429a38e", unreliable=True)]
        )
        product = self._build(view)

        assert product["diff_scope"] == "branch-aggregate 5227a690..a429a38e"
        assert product["diff_unreliable"] is True
        assert "latestContent" in product["diff_unreliable_reason"]

    def test_scope_present_even_when_reliable(self) -> None:
        """可信也要标口径——否则"没标记"与"是单提交 diff"同形。"""
        view = to_analysis_commits(
            [_commit(scope="branch-aggregate 5227a690..a429a38e", unreliable=False)]
        )
        product = self._build(view)

        assert product["diff_scope"] == "branch-aggregate 5227a690..a429a38e"
        assert product["diff_unreliable"] is False
        assert product["diff_unreliable_reason"] == ""

    def test_excluded_files_are_named_in_the_product(self) -> None:
        """#84：只说"不可信"不够——读的人要知道究竟哪些文件没进分析。"""
        view = to_analysis_commits([_commit(scope="s", unreliable=True)])
        product = self._build(view)

        assert product["diff_unreliable_files"] == ["A.java"]
        assert product["diff_unreliable"] is True

    def test_reliable_product_has_no_excluded_files(self) -> None:
        view = to_analysis_commits([_commit(scope="s", unreliable=False)])
        product = self._build(view)

        assert product["diff_unreliable_files"] == []

    def test_no_commits_yields_empty_scope(self) -> None:
        """ "没代码变更"与"有变更但不可信"必须分得开。"""
        product = self._build([])

        assert product["diff_scope"] == ""
        assert product["diff_unreliable"] is False
        assert product["diff_unreliable_files"] == []

    def test_all_views_reliable_yields_false(self) -> None:
        view = to_analysis_commits(
            [
                _commit(scope="branch-aggregate a..b", unreliable=False),
                _commit(scope="branch-aggregate a..b", unreliable=False),
            ]
        )
        product = self._build(view)

        assert product["diff_unreliable"] is False


class TestProvenanceHelperDirect:
    """`diff_provenance` 直测：多 commit 去重与拼接。"""

    def test_scope_is_first_non_empty(self) -> None:
        provenance = CodeAnalysisHandler.diff_provenance(
            [{"diff_scope": ""}, {"diff_scope": "branch-aggregate a..b"}]
        )
        assert provenance["diff_scope"] == "branch-aggregate a..b"

    def test_reasons_are_deduplicated(self) -> None:
        commit = {
            "diff_unreliable": True,
            "code_changes": [
                {"diff_unreliable_reason": "r1"},
                {"diff_unreliable_reason": "r1"},
                {"diff_unreliable_reason": "r2"},
            ],
        }
        provenance = CodeAnalysisHandler.diff_provenance([commit, commit])
        assert provenance["diff_unreliable_reason"] == "r1; r2"

    def test_flag_only_when_a_commit_is_unreliable(self) -> None:
        provenance = CodeAnalysisHandler.diff_provenance(
            [{"diff_unreliable": False, "code_changes": []}]
        )
        assert provenance["diff_unreliable"] is False

    def test_file_level_flag_drives_the_product_when_commit_flag_is_stale(self) -> None:
        """commit 级标记与文件级不一致时，以"确实排除了谁"为准（#84 走查 MC-03）。"""
        provenance = CodeAnalysisHandler.diff_provenance(
            [
                {
                    "diff_unreliable": False,
                    "code_changes": [
                        {"file_path": "A.java", "diff_unreliable": True},
                    ],
                }
            ]
        )
        assert provenance["diff_unreliable"] is True
        assert provenance["diff_unreliable_files"] == ["A.java"]

    def test_non_dict_code_changes_do_not_raise(self) -> None:
        """异常结构只跳过，不得让整份产物因一条脏数据崩掉。"""
        provenance = CodeAnalysisHandler.diff_provenance(
            [
                {
                    "diff_unreliable": True,
                    "code_changes": [
                        None,
                        "x",
                        1,
                        {"file_path": "A.java", "diff_unreliable": True},
                    ],
                }
            ]
        )
        assert provenance["diff_unreliable_files"] == ["A.java"]

    def test_excluded_files_are_deduplicated_and_ordered(self) -> None:
        commits = [
            {
                "code_changes": [
                    {"file_path": "B.java", "diff_unreliable": True},
                    {"file_path": "A.java", "diff_unreliable": True},
                    {"file_path": "C.java", "diff_unreliable": False},
                ]
            },
            {"code_changes": [{"file_path": "B.java", "diff_unreliable": True}]},
        ]
        assert CodeAnalysisHandler.unreliable_diff_files(commits) == ["B.java", "A.java"]
