"""#52 diff 取数口径是"分支聚合 diff"，且 `latestContent` 为空时静默合成整文件删除。

两条缺陷同处 `APIClient.get_commits()`：

1. **口径**：`POST /task-branch/{taskNo}/changes/content` 按契约返回
   **分支创建点（headCommitId）→ 分支最新点（lastCommitId）的聚合 diff**，
   不是修复提交的单次 diff。产物不标注口径，人读时会当成"提交记录"。
2. **假删除**：某文件 `operType="modify"` 而 `latestContent=""` 时，
   `diffContent` 已是"整文件删除"（`@@ -1,1 +1,0 @@` + `@@ -3,1572 +2,0 @@`），
   代码不做任何一致性检查，把一份**假删除 diff** 原样送进分析链路。

实测失真样本（urId=11802887，本文件用**合成** fixture 复刻其形状）：
真实修复是 3 插入 1 删除，链路却拿到 `-1573/+0`，`diff_stats.total_added == 0`。

本文件的所有数据都是**合成的**（假单号 900001+、虚构文件与代码），
由 `sample_data/` 的口径再生，可安全入库。
"""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest

from src.api.client import APIClient

TASK_NO = 900118028

#: 复刻 11802887 的失真形状：modify + latestContent 空 + diffContent 已是整文件删除。
FAKE_DELETION_FILE: dict[str, Any] = {
    "filePath": "src/main/java/com/example/VoucherCouponServiceImpl.java",
    "operType": "modify",
    "headCommitId": "5227a690",
    "latestCommitId": "a429a38e",
    "headContent": "package com.example;\n\npublic class VoucherCouponServiceImpl {\n    void edit() {}\n}\n",
    "latestContent": "",  # ← 空：服务端没给修改后的内容
    "diffContent": (
        "--- a/src/main/java/com/example/VoucherCouponServiceImpl.java (head)\n"
        "+++ b/src/main/java/com/example/VoucherCouponServiceImpl.java (latest)\n"
        "@@ -1,1 +1,0 @@\n"
        "-package com.example;\n"
        "@@ -3,1572 +2,0 @@\n"
        "-public class VoucherCouponServiceImpl {\n"
        "-    void edit() {}\n"
        "-}\n"
    ),
}


def _branch_payload(*files: dict[str, Any]) -> dict[str, Any]:
    return {
        "data": {
            "branchInfo": {
                "branchName": str(TASK_NO),
                "repoName": "sic92-product",
                "repoUrl": "https://git.example.com/sic92-product",
                "baseBranchName": "control",
                "headCommitId": "5227a690",
                "lastCommitId": "a429a38e",
            },
            "changeFileDetailList": list(files),
        }
    }


@pytest.fixture
def client() -> APIClient:
    return APIClient(base_url="http://test", api_key="key", timeout=5, retry=1)


async def _commits(client: APIClient, payload: dict[str, Any]) -> Any:
    async def mock_request(method: str, endpoint: str, **kwargs: object) -> object:
        return payload

    with patch.object(client, "_request", side_effect=mock_request):
        return await client.get_commits(TASK_NO)


class TestFakeDeletionIsNotSilent:
    """AC2：`operType=modify` + `latestContent` 空 → 不得静默合成整文件删除。"""

    async def test_warning_is_logged(self, client: APIClient) -> None:
        """至少 `logger.warning`——不能一声不吭地把假删除送进证据链。"""
        from loguru import logger

        messages: list[str] = []
        sink_id = logger.add(lambda msg: messages.append(msg), level="WARNING")
        try:
            commits = await _commits(client, _branch_payload(FAKE_DELETION_FILE))
        finally:
            logger.remove(sink_id)

        assert commits, "文件仍在返回里，只是它的 diff 不可信"
        assert any("latestContent" in m or "整文件删除" in m for m in messages), (
            f"须有 warning 说明假删除形态，实得：{messages}"
        )

    async def test_change_carries_unreliable_marker(self, client: APIClient) -> None:
        """产物侧要能表达"这份 diff 不可信"，而不是只有一个日志行。"""
        commits = await _commits(client, _branch_payload(FAKE_DELETION_FILE))
        change = commits[0].code_changes[0]

        assert change.change_type == "modify", "operType=modify 不得被改写成 delete"
        assert change.diff_unreliable is True
        assert change.diff_unreliable_reason, "必须带原因，否则读的人不知道哪一步缺证据"
        assert "latestContent" in change.diff_unreliable_reason

    async def test_commit_carries_diff_scope(self, client: APIClient) -> None:
        """AC3：产物显式标注 diff 基线（分支聚合），与"单提交 diff"区分。"""
        commits = await _commits(client, _branch_payload(FAKE_DELETION_FILE))
        commit = commits[0]

        assert commit.diff_scope == "branch-aggregate 5227a690..a429a38e"
        assert commit.diff_unreliable is True

    async def test_healthy_modify_is_not_flagged(self, client: APIClient) -> None:
        """反向判据：正常 modify（有 latestContent）不得被误标——否则标记无信息量。"""
        healthy = dict(FAKE_DELETION_FILE, latestContent="package com.example;\n// edited\n")
        commits = await _commits(client, _branch_payload(healthy))

        assert commits[0].code_changes[0].diff_unreliable is False
        assert commits[0].diff_unreliable is False
        assert commits[0].diff_scope == "branch-aggregate 5227a690..a429a38e"

    async def test_added_file_with_empty_latest_is_not_flagged(self, client: APIClient) -> None:
        """`operType=added` 的旧内容是空——那是正常形态，不是假删除。"""
        added = {
            "filePath": "src/New.java",
            "operType": "added",
            "headContent": "",
            "latestContent": "class New {}",
            "diffContent": "--- /dev/null\n+++ b/src/New.java (latest)\n@@ -0,0 +1,1 @@\n+class New {}",
        }
        commits = await _commits(client, _branch_payload(added))

        assert commits[0].code_changes[0].diff_unreliable is False
        assert commits[0].diff_unreliable is False

    async def test_removed_file_with_empty_latest_is_not_flagged(self, client: APIClient) -> None:
        """`operType=removed` + 空 latestContent 是**真删除**，不该标不可信。"""
        removed = {
            "filePath": "src/Old.java",
            "operType": "removed",
            "headContent": "class Old {}",
            "latestContent": "",
            "diffContent": "--- a/src/Old.java (head)\n+++ /dev/null\n@@ -1,1 +0,0 @@\n-class Old {}",
        }
        commits = await _commits(client, _branch_payload(removed))

        assert commits[0].diff_unreliable is False

    async def test_with_content_false_does_not_trigger_the_marker(self, client: APIClient) -> None:
        """`with_content=False` 时本来就不取内容，空是**请求方选择**，不是服务端缺数据。"""
        commits = await _commits(client, _branch_payload(FAKE_DELETION_FILE))
        assert commits  # 先确认同 payload 在 with_content=True 下会被标记

        async def mock_request(method: str, endpoint: str, **kwargs: object) -> object:
            return _branch_payload(FAKE_DELETION_FILE)

        with patch.object(client, "_request", side_effect=mock_request):
            lean = await client.get_commits(TASK_NO, with_content=False)

        assert lean[0].diff_unreliable is False, (
            "with_content=False 是显式请求轻量形态，不该报成证据缺口"
        )


class TestUnreliableDiffIsExcludedFromAnalysis:
    """#84：假 diff 不得进入 commit.diff / diff_stats / LLM 输入。"""

    async def test_unreliable_file_diff_is_not_joined(self, client: APIClient) -> None:
        """整文件删除 hunk 不得出现在 commit.diff，CodeChange 仍保留原因。"""
        commits = await _commits(client, _branch_payload(FAKE_DELETION_FILE))
        commit = commits[0]

        assert commit.diff == "", "不可信文件的 diff 已在数据层剔除"
        change = commit.code_changes[0]
        assert change.file_path == FAKE_DELETION_FILE["filePath"]
        assert change.diff_unreliable is True
        assert change.diff_unreliable_reason

    async def test_mixed_commits_keep_only_trusted_diff(self, client: APIClient) -> None:
        """可信 + 不可信混合：可信文件照常进 diff，不可信文件被排除。"""
        trusted = {
            "filePath": "src/Trusted.java",
            "operType": "modify",
            "headCommitId": "5227a690",
            "latestCommitId": "a429a38e",
            "headContent": "class Trusted { int a; }",
            "latestContent": "class Trusted { int a; int b; }",
            "diffContent": "@@ -1,1 +1,1 @@\n-class Trusted { int a; }\n+class Trusted { int a; int b; }",
        }
        commits = await _commits(client, _branch_payload(FAKE_DELETION_FILE, trusted))

        commit = commits[0]
        assert "Trusted.java" not in commit.diff
        assert "+class Trusted { int a; int b; }" in commit.diff
        assert "VoucherCouponServiceImpl" not in commit.diff
        assert commit.diff_unreliable is True


class TestDiffScopeAlwaysStatesTheBaseline:
    """AC3：口径标注是**常态**，不是只在出错时才出现。"""

    async def test_scope_present_even_without_commit_ids(self, client: APIClient) -> None:
        """拿不到 commit id 时也必须显式表达"基线未知"，不能留空让人当单提交 diff。"""
        payload = _branch_payload(FAKE_DELETION_FILE)
        payload["data"]["branchInfo"]["headCommitId"] = ""
        payload["data"]["branchInfo"]["lastCommitId"] = ""

        commits = await _commits(client, payload)
        assert commits[0].diff_scope, "口径不许为空"
        assert "branch-aggregate" in commits[0].diff_scope
        assert "unknown" in commits[0].diff_scope

    async def test_scope_names_the_endpoint_semantics(self, client: APIClient) -> None:
        """口径字符串要自解释：它标的是"分支聚合"，不是某个提交。"""
        commits = await _commits(client, _branch_payload(FAKE_DELETION_FILE))
        scope = commits[0].diff_scope
        assert scope.startswith("branch-aggregate ")
        assert "single-commit" not in scope
