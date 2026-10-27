import re
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from src.api.client import APIClient
from src.api.exceptions import (
    APIConnectionError,
    APIError,
    AuthenticationError,
    NotFoundError,
    RateLimitError,
    ServerError,
)
from src.api.models import CommitInfo, DevelopmentInfo, ProductionInfo, TaskInfo

# 代码变更类子资源的 URL 关键字。
_CHANGE_URL_MARKERS = ("changes/content", "commit-range", "task-branch")
# 可选的"空字典"子资源关键字。
_EMPTY_OBJECT_URL_MARKERS = ("production", "inter-analysis")


def _is_commit_url(url: str) -> bool:
    """判定 url 是否落在代码变更类子资源（commit-range / task-branch / changes/content）。

    抽成模块级 helper 而不是写在 mock 里：两处打桩要判同一组 URL，
    条件链留在函数体内会把 mock_request 的 CCN 顶过 5（Gate 3）。
    """
    return any(marker in url for marker in _CHANGE_URL_MARKERS)


def _is_empty_object_url(url: str) -> bool:
    """判定 url 是否属于"允许返回空字典"的可选子资源。"""
    return any(marker in url for marker in _EMPTY_OBJECT_URL_MARKERS)


class TestAPIClient:
    @pytest.fixture
    def api_client(self):
        return APIClient(
            base_url="https://api.example.com",
            token="test-token",
            timeout=30,
            retry=3,
        )

    @pytest.mark.asyncio
    async def test_get_task_detail(self, api_client):
        mock_response = {
            "taskId": 12345,
            "taskTitle": "SQL查询导致OOM",
            "comments": "生产环境执行大表查询时发生内存溢出",
            "finishFlag": 1,
            "taskPriId": 15,
            "createdDate": "2024-01-15T10:00:00",
            "finishDate": "2024-01-15T12:00:00",
        }

        with patch.object(api_client, "_request", new_callable=AsyncMock) as mock_request:
            mock_request.return_value = mock_response

            task = await api_client.get_task(12345)

            assert task.task_id == 12345
            assert task.title == "SQL查询导致OOM"
            assert task.status == "closed"

    @pytest.mark.asyncio
    async def test_authentication(self, api_client):
        headers = api_client._get_headers()
        assert "Authorization" in headers
        assert headers["Authorization"] == "Bearer test-token"

    @pytest.mark.asyncio
    async def test_retry_on_failure(self, api_client):
        call_count = 0

        async def mock_http_request(method, url, **kwargs):
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                raise httpx.ConnectError("Connection error")
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {
                "taskId": 12345,
                "taskTitle": "Test",
                "comments": "Test task",
                "finishFlag": 0,
                "taskPriId": 10,
                "createdDate": "2024-01-15T10:00:00",
                "finishDate": None,
            }
            return mock_resp

        api_client.ensure_client()
        with (
            patch("asyncio.sleep"),
            patch.object(api_client._client, "request", side_effect=mock_http_request),
        ):
            result = await api_client.get_task(12345)
            assert call_count == 3
            assert result.task_id == 12345

    @pytest.mark.asyncio
    async def test_retries_transient_server_errors_until_success(self, api_client):
        api_client.retry = 6
        responses = [MagicMock(status_code=500) for _ in range(5)]
        responses.append(MagicMock(status_code=200))
        responses[-1].json.return_value = {"result": "recovered"}

        api_client.ensure_client()
        with (
            patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep,
            patch.object(api_client._client, "request", side_effect=responses) as mock_request,
            patch.object(
                api_client.circuit_breaker,
                "record_success",
                wraps=api_client.circuit_breaker.record_success,
            ) as mock_success,
            patch.object(
                api_client.circuit_breaker,
                "record_failure",
                wraps=api_client.circuit_breaker.record_failure,
            ) as mock_failure,
        ):
            result = await api_client._request("GET", "/health")

        assert result == {"result": "recovered"}
        assert mock_request.call_count == 6
        assert [call.args[0] for call in mock_sleep.await_args_list] == [1, 2, 4, 8, 16]
        mock_success.assert_called_once_with()
        mock_failure.assert_not_called()
        assert api_client.circuit_breaker._failure_count == 0
        assert api_client.circuit_breaker.is_closed

    @pytest.mark.asyncio
    async def test_exhausted_server_error_retries_raise_last_error(self, api_client):
        responses = [MagicMock(status_code=503) for _ in range(api_client.retry)]

        api_client.ensure_client()
        with (
            patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep,
            patch.object(api_client._client, "request", side_effect=responses) as mock_request,
            pytest.raises(ServerError, match="Server error: 503") as exc_info,
        ):
            await api_client._request("GET", "/health")

        assert exc_info.value.status_code == 500
        assert mock_request.call_count == api_client.retry
        assert [call.args[0] for call in mock_sleep.await_args_list] == [1, 2]
        assert api_client.circuit_breaker._failure_count == 1

    @pytest.mark.asyncio
    async def test_exhausted_connection_retries_record_one_failure(self, api_client):
        api_client.ensure_client()
        with (
            patch("asyncio.sleep", new_callable=AsyncMock),
            patch.object(
                api_client._client,
                "request",
                side_effect=httpx.ConnectError("Connection error"),
            ),
            pytest.raises(APIConnectionError, match="Connection error"),
        ):
            await api_client._request("GET", "/health")

        assert api_client.circuit_breaker._failure_count == 1

    @pytest.mark.asyncio
    async def test_rate_limit_records_one_non_retryable_failure(self, api_client):
        api_client.ensure_client()
        with (
            patch.object(
                api_client._client,
                "request",
                return_value=MagicMock(status_code=429),
            ) as mock_request,
            pytest.raises(RateLimitError),
        ):
            await api_client._request("GET", "/health")

        assert mock_request.call_count == 1
        assert api_client.circuit_breaker._failure_count == 1

    @pytest.mark.asyncio
    async def test_error_handling_401(self, api_client):
        with patch("httpx.AsyncClient.request") as mock_request:
            mock_request.return_value = MagicMock(
                status_code=401,
                json=lambda: {"message": "Unauthorized"},
            )

            async with api_client:
                with pytest.raises(AuthenticationError):
                    await api_client._request("GET", "/task/12345")

        assert api_client.circuit_breaker._failure_count == 0

    @pytest.mark.asyncio
    async def test_error_handling_404(self, api_client):
        with patch("httpx.AsyncClient.request") as mock_request:
            mock_request.return_value = MagicMock(
                status_code=404,
                json=lambda: {"message": "Not found"},
            )

            async with api_client:
                with pytest.raises(NotFoundError):
                    await api_client._request("GET", "/task/99999")

        assert api_client.circuit_breaker._failure_count == 0

    @pytest.mark.asyncio
    async def test_get_commits(self, api_client):
        mock_response = {
            "data": {
                "branchInfo": {
                    "branchName": "feature-123",
                    "repoName": "my-repo",
                    "headCommitId": "abc123",
                    "lastCommitId": "def456",
                },
                "changeFileDetailList": [
                    {
                        "filePath": "src/query.py",
                        "operType": "modified",
                        "diffContent": "--- a/src/query.py (head)\n+++ b/src/query.py (latest)\n@@ -1 +1 @@\n-old\n+new",
                        "headContent": "old",
                        "latestContent": "new",
                    }
                ],
            }
        }

        with patch.object(api_client, "_request", new_callable=AsyncMock) as mock_request:
            mock_request.return_value = mock_response

            commits = await api_client.get_commits(12345)

            assert len(commits) == 1
            assert commits[0].commit_id == "def456"
            assert commits[0].branch == "feature-123"

    @pytest.mark.asyncio
    async def test_get_production_info(self, api_client):
        mock_response = {
            "incidentTime": "2024-01-15T11:30:00",
            "symptoms": "内存使用率达到98%",
            "logs": ["ERROR: OutOfMemoryError"],
            "stackTraces": ["java.lang.OutOfMemoryError"],
            "resolution": "优化SQL查询",
        }

        with patch.object(api_client, "_request", new_callable=AsyncMock) as mock_request:
            mock_request.return_value = mock_response

            info = await api_client.get_production_info(12345)

            assert info.symptoms == "内存使用率达到98%"
            assert len(info.logs) == 1

    @pytest.mark.asyncio
    async def test_context_manager(self, api_client):
        async with api_client as client:
            assert client is api_client

    @pytest.mark.asyncio
    async def test_close_client(self, api_client):
        api_client.ensure_client()
        assert api_client._client is not None
        await api_client.close()
        assert api_client._client is None

    def test_ensure_client(self, api_client):
        api_client.ensure_client()
        assert api_client._client is not None

    def test_get_headers_with_bearer_prefix(self):
        client = APIClient(
            base_url="https://api.example.com",
            token="Bearer existing-token",
        )
        headers = client._get_headers()
        assert headers["Authorization"] == "Bearer existing-token"

    def test_get_headers_with_api_key(self):
        client = APIClient(
            base_url="https://api.example.com",
            api_key="api-key-value",
        )
        headers = client._get_headers()
        assert headers["Authorization"] == "Bearer api-key-value"

    @pytest.mark.asyncio
    async def test_get_task_with_nested_response(self, api_client):
        mock_response = {
            "data": {
                "apiTask": {
                    "taskId": 12345,
                    "taskTitle": "SQL查询导致OOM",
                    "comments": "生产环境执行大表查询时发生内存溢出",
                    "finishFlag": 1,
                    "taskPriId": 15,
                    "createdDate": "2024-01-15T10:00:00",
                    "finishDate": "2024-01-15T12:00:00",
                }
            }
        }

        with patch.object(api_client, "_request", new_callable=AsyncMock) as mock_request:
            mock_request.return_value = mock_response

            task = await api_client.get_task(12345)

            assert task.task_id == 12345
            assert task.title == "SQL查询导致OOM"

    @pytest.mark.asyncio
    async def test_get_task_with_alternative_fields(self, api_client):
        mock_response = {
            "task_id": 12345,
            "title": "SQL查询导致OOM",
            "description": "生产环境执行大表查询时发生内存溢出",
            "finishFlag": 0,
            "taskPriId": 10,
            "create_time": "2024-01-15T10:00:00",
        }

        with patch.object(api_client, "_request", new_callable=AsyncMock) as mock_request:
            mock_request.return_value = mock_response

            task = await api_client.get_task(12345)

            assert task.task_id == 12345
            assert task.title == "SQL查询导致OOM"
            assert task.status == "open"


class TestAPIDataModels:
    def test_task_info_model(self):
        task = TaskInfo(
            task_id=12345,
            title="SQL查询导致OOM",
            description="生产环境执行大表查询时发生内存溢出",
            status="resolved",
            priority="high",
            create_time=datetime(2024, 1, 15, 10, 0, 0),
        )

        assert task.task_id == 12345
        assert task.title == "SQL查询导致OOM"
        assert task.status == "resolved"

    def test_commit_info_model(self):
        commit = CommitInfo(
            commit_id="abc123",
            message="添加查询功能",
            author="developer",
            time=datetime(2024, 1, 15, 9, 0, 0),
            changes=["src/query.py", "src/db.py"],
        )

        assert commit.commit_id == "abc123"
        assert len(commit.changes) == 2

    def test_production_info_model(self):
        info = ProductionInfo(
            incident_time=datetime(2024, 1, 15, 11, 30, 0),
            symptoms="内存使用率达到98%",
            logs=["ERROR: OutOfMemoryError"],
            stack_traces=["java.lang.OutOfMemoryError"],
            resolution="优化SQL查询",
        )

        assert info.symptoms == "内存使用率达到98%"
        assert len(info.logs) == 1

    def test_task_info_with_resolve_time(self):
        task = TaskInfo(
            task_id=1,
            title="Test",
            description="Test",
            status="closed",
            priority="medium",
            create_time=datetime(2024, 1, 1),
            resolve_time=datetime(2024, 1, 2),
        )

        assert task.resolve_time is not None

    def test_task_info_with_development(self):
        task = TaskInfo(
            task_id=1,
            title="Test",
            description="Test",
            status="open",
            priority="low",
            create_time=datetime(2024, 1, 1),
            development=DevelopmentInfo(),
        )

        assert task.development is not None

    def test_task_info_with_production(self):
        task = TaskInfo(
            task_id=1,
            title="Test",
            description="Test",
            status="open",
            priority="low",
            create_time=datetime(2024, 1, 1),
            production=ProductionInfo(
                incident_time=datetime(2024, 1, 1),
                symptoms="Test symptom",
            ),
        )

        assert task.production is not None


class TestAPIClientExtended:
    """扩展 API Client 测试 - 覆盖未测试的方法"""

    @pytest.fixture
    def api_client(self):
        return APIClient(
            base_url="https://api.example.com",
            token="test-token",
            timeout=30,
            retry=3,
        )

    @pytest.mark.asyncio
    async def test_get_full_task(self, api_client):
        """测试获取完整任务信息"""
        mock_task_response = {
            "taskId": 12345,
            "taskTitle": "Test Task",
            "comments": "Test description",
            "finishFlag": 0,
            "taskPriId": 10,
            "createdDate": "2024-01-15T10:00:00",
        }
        mock_commits_response = {
            "data": {
                "branchInfo": {
                    "branchName": "feature-123",
                    "repoName": "repo",
                    "headCommitId": "abc",
                    "lastCommitId": "def",
                },
                "changeFileDetailList": [
                    {
                        "filePath": "file.py",
                        "operType": "modified",
                        "diffContent": "diff",
                        "headContent": "old",
                        "latestContent": "new",
                    }
                ],
            }
        }
        mock_production_response = {
            "incidentTime": "2024-01-15T11:00:00",
            "symptoms": "Error occurred",
            "logs": ["ERROR log"],
            "stackTraces": ["stack"],
            "resolution": "Fixed",
        }

        async def mock_request(method, url, **kwargs):
            if "changes/content" in url:
                return mock_commits_response
            elif "production" in url:
                return mock_production_response
            else:
                return {"data": {"apiTask": mock_task_response}}

        with patch.object(api_client, "_request", new_callable=AsyncMock) as mock_req:
            mock_req.side_effect = mock_request

            task = await api_client.get_full_task(12345)

            assert task.task_id == 12345
            assert task.title == "Test Task"
            assert task.development is not None

    @pytest.mark.asyncio
    async def test_get_full_task_commits_not_found(self, api_client):
        """测试获取完整任务时 commits 不可用"""
        mock_task_response = {
            "taskId": 12345,
            "taskTitle": "Test Task",
            "comments": "Test",
            "finishFlag": 0,
            "taskPriId": 10,
            "createdDate": "2024-01-15T10:00:00",
        }
        mock_production_response = {
            "incidentTime": "2024-01-15T11:00:00",
            "symptoms": "Error",
            "logs": [],
            "resolution": "Fixed",
        }

        async def mock_request(method, url, **kwargs):
            if "production" in url:
                return mock_production_response
            elif "inter-analysis" in url:
                return {}
            return {"data": {"apiTask": mock_task_response}}

        with patch.object(api_client, "_request", new_callable=AsyncMock) as mock_req:
            mock_req.side_effect = mock_request

            task = await api_client.get_full_task(12345)

            assert task.task_id == 12345

    @pytest.mark.asyncio
    async def test_get_full_task_commits_business_error_degrades_not_aborts(self, api_client):
        """**回归（实测缺陷）**："单号还未关联代码分支"是业务码，不得掀翻整次 fetch。

        真实形态：`get_commits` 对未关联代码分支的单号返回业务失败信封
        `code=ZCM-AGILE-TASK-BRANCH-00004`，`_classify_business_failure` 未命中
        not_found/auth 关键词 ⇒ 回落到裸 `APIError`，**不在** get_full_task 原先那个
        `(NotFoundError, APIConnectionError, ServerError)` 降级元组里 ⇒ 任务主体数据已取到，
        却因一个可选子资源缺失而整次 fetch 抛错退出（实测 11748712 / 11743724 均如此）。

        修复前本测试必红（会 raise）；修复后 development 应为 None 且任务正常返回。
        """
        mock_task_response = {
            "taskId": 11748712,
            "taskTitle": "创建唯一索引和主键约束",
            "comments": "Test",
            "finishFlag": 0,
            "taskPriId": 10,
            "createdDate": "2024-01-15T10:00:00",
        }

        async def mock_request(method, url, **kwargs):
            if _is_commit_url(url):
                # 真实研发云对未关联代码分支的返回形态
                raise APIError("单号[11748712]还未关联代码分支！")
            if _is_empty_object_url(url):
                return {}
            return {"data": {"apiTask": mock_task_response}}

        with patch.object(api_client, "_request", new_callable=AsyncMock) as mock_req:
            mock_req.side_effect = mock_request

            task = await api_client.get_full_task(11748712)

        assert task.task_id == 11748712, "任务主体必须照常返回，不因代码分支缺失而丢"
        assert task.development is None, "无代码变更时应降级为 None，而不是抛异常中断 fetch"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("exc", "why"),
        [
            pytest.param(
                AuthenticationError("token expired"),
                "令牌过期被吞成'没有代码变更' = 运维永远不知道该重新登录",
                id="authentication",
            ),
            pytest.param(
                RateLimitError("too many requests"),
                "限流被吞会让整批数据静默缺代码变更",
                id="rate_limit",
            ),
            pytest.param(
                APIError("internal error while reading changes"),
                "与本业务态无关的裸 APIError 不得顺手降级",
                id="unrelated_api_error",
            ),
        ],
    )
    async def test_get_full_task_does_not_swallow_other_errors(self, api_client, exc, why):
        """**反向锁**：只有"未关联代码分支"这一业务态可降级，其余必须照旧抛出。

        `APIError` 是本模块异常体系的基类（NotFound/Auth/RateLimit/Server/Connection 全继承它），
        所以"加一个 `except APIError` 就完事"会把一切失败伪装成"这个单没有代码变更"。
        本测试就是拦这个写法的——包括拦我自己第一版的实现。
        """
        mock_task_response = {
            "taskId": 12345,
            "taskTitle": "T",
            "comments": "c",
            "finishFlag": 0,
            "taskPriId": 10,
            "createdDate": "2024-01-15T10:00:00",
        }

        async def mock_request(method, url, **kwargs):
            if _is_commit_url(url):
                raise exc
            if _is_empty_object_url(url):
                return {}
            return {"data": {"apiTask": mock_task_response}}

        with patch.object(api_client, "_request", new_callable=AsyncMock) as mock_req:
            mock_req.side_effect = mock_request

            with pytest.raises(type(exc), match=re.escape(str(exc))) as raised:
                await api_client.get_full_task(12345)

        assert type(raised.value) is type(exc), why

    def test_is_no_linked_code_branch_matches_only_that_state(self) -> None:
        """判据函数本身要可判假：认业务码、认文案，且**不得**认其它文本。"""
        from src.api.client import _is_no_linked_code_branch

        assert _is_no_linked_code_branch(APIError("单号[11748712]还未关联代码分支！"))
        assert _is_no_linked_code_branch(APIError("code=ZCM-AGILE-TASK-BRANCH-00004"))
        assert _is_no_linked_code_branch(APIError("zcm-agile-task-branch-00004"))  # 大小写不敏感
        for no in (
            "token expired",
            "not found",
            "单号不存在",
            "internal error while reading changes",
            "",
        ):
            assert not _is_no_linked_code_branch(APIError(no)), f"不该把 {no!r} 认成未关联代码分支"

    def test_is_no_linked_code_branch_does_not_overmatch_substrings(self) -> None:
        """**Delphi F1（High）**：裸子串会把提到该码字样的其它上下文误判成降级。

        误判的后果比不修更糟——真失败被静默降级成"这个单没有代码变更"，无人知晓。
        故只认完整码形态（前缀 + 数字后缀）。
        """
        from src.api.client import _is_no_linked_code_branch

        # 正例：真实形态
        assert _is_no_linked_code_branch(APIError("ZCM-AGILE-TASK-BRANCH-00004"))
        assert _is_no_linked_code_branch(
            APIError("API 业务失败信封: code=ZCM-AGILE-TASK-BRANCH-00004 msg=还未关联代码分支")
        )

        # 反例：只是**提到**了这个前缀，不是这个码本身
        for no in (
            "failed to load module zcm-agile-task-branch-utils",  # 同族标识符，无数字后缀
            "see docs ZCM-AGILE-TASK-BRANCH for the list of codes",  # 文档引用
            "ZCM-AGILE-TASK-BRANCH-LATEST is deprecated",  # 有后缀但不是数字
        ):
            assert not _is_no_linked_code_branch(APIError(no)), (
                f"过度匹配：{no!r} 不是该业务码，却被当成'未关联代码分支'而静默降级"
            )

    @pytest.mark.asyncio
    async def test_get_fault_analysis(self, api_client):
        """测试获取故障复盘结论"""
        mock_response = {
            "apiDevTaskAnalysis": {
                "catalog": "开发阶段",
                "catalogDetail": "代码问题",
                "reason": "代码逻辑错误",
                "conclusion": "修复代码",
                "improveStage": "代码评审",
            },
            "apiTestTaskAnalysis": {
                "catalog": "测试阶段",
                "reason": "测试不足",
            },
            "apiMgrTaskAnalysis": {},
        }

        with patch.object(api_client, "_request", new_callable=AsyncMock) as mock_request:
            mock_request.return_value = mock_response

            result = await api_client.get_fault_analysis("12345")

            assert "apiDevTaskAnalysis" in result
            assert result["apiDevTaskAnalysis"]["catalog"] == "开发阶段"

    @pytest.mark.asyncio
    async def test_get_fault_analysis_empty(self, api_client):
        """测试获取空的故障复盘结论"""
        with patch.object(api_client, "_request", new_callable=AsyncMock) as mock_request:
            mock_request.return_value = {}

            result = await api_client.get_fault_analysis("99999")

            assert result == {}

    def test_parse_datetime_various_formats(self, api_client):
        """测试各种日期时间格式解析"""
        # YYYY-MM-DD HH:MM:SS
        result = api_client._parse_datetime("2024-01-15 10:30:45")
        assert result is not None
        assert result.year == 2024
        assert result.month == 1
        assert result.day == 15

        # YYYY-MM-DDTHH:MM:SS
        result = api_client._parse_datetime("2024-01-15T10:30:45")
        assert result is not None

        # YYYY-MM-DDTHH:MM:SS.fffff
        result = api_client._parse_datetime("2024-01-15T10:30:45.123456")
        assert result is not None

        # YYYY-MM-DD
        result = api_client._parse_datetime("2024-01-15")
        assert result is not None

        # YYYY/MM/DD HH:MM:SS
        result = api_client._parse_datetime("2024/01/15 10:30:45")
        assert result is not None
        assert result.year == 2024

        # YYYY/MM/DD
        result = api_client._parse_datetime("2024/01/15")
        assert result is not None

        # ISO format with timezone
        result = api_client._parse_datetime("2024-01-15T10:30:45+08:00")
        assert result is not None

        # ISO format with Z
        result = api_client._parse_datetime("2024-01-15T10:30:45Z")
        assert result is not None

        # Timestamp
        result = api_client._parse_datetime(1705294245)
        assert result is not None
        assert result.year == 2024

        # None/empty
        result = api_client._parse_datetime("")
        assert result is None

        result = api_client._parse_datetime(None)
        assert result is None

        # Invalid format should return None (not raise)
        result = api_client._parse_datetime("invalid-date")
        assert result is None

        result = api_client._parse_datetime("abc123")
        assert result is None

    def test_map_priority(self, api_client):
        """测试优先级映射"""
        assert api_client._map_priority(5) == "low"
        assert api_client._map_priority(10) == "medium"
        assert api_client._map_priority(15) == "high"
        assert api_client._map_priority(20) == "critical"
        assert api_client._map_priority(99) == "medium"  # unknown maps to medium
        assert api_client._map_priority(None) == "medium"

    @pytest.mark.asyncio
    async def test_context_manager_creates_client(self, api_client):
        """测试上下文管理器创建 client"""
        async with api_client as client:
            assert client._client is not None
            assert client._owns_client is True

    @pytest.mark.asyncio
    async def test_request_timeout_handling(self, api_client):
        """测试超时错误处理"""
        # patch asyncio.sleep：重试退避是 asyncio.sleep(2**attempt)，不 patch 的话
        # 本用例真睡 ~3.7s（实测单元层最慢 50 榜上有名）。同文件其余 retry 用例
        # 均已 patch，此前唯独这里漏了。
        with (
            patch("asyncio.sleep"),
            patch("httpx.AsyncClient.request") as mock_request,
        ):
            mock_request.side_effect = httpx.TimeoutException("Timeout")

            with pytest.raises(APIConnectionError):  # Should raise APIConnectionError
                await api_client._request("GET", "/test")

        assert api_client.circuit_breaker._failure_count == 1

    @pytest.mark.asyncio
    async def test_request_api_error(self, api_client):
        """测试 API 错误处理"""
        with patch("httpx.AsyncClient.request") as mock_request:
            mock_resp = MagicMock()
            mock_resp.status_code = 400
            mock_request.return_value = mock_resp

            with pytest.raises(APIError):  # Should raise APIError
                await api_client._request("GET", "/test")
