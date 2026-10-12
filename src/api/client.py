import asyncio
import os
import re
from datetime import datetime
from typing import Any

import httpx
from loguru import logger

from src.api.exceptions import (
    APIConnectionError,
    APIError,
    AuthenticationError,
    NotFoundError,
    RateLimitError,
    ServerError,
)
from src.api.models import (
    CodeChange,
    CommitInfo,
    DevelopmentInfo,
    ProductionInfo,
    SqlScript,
    TaskInfo,
)
from src.utils.circuit_breaker import CircuitBreaker, CircuitBreakerError
from src.utils.rate_limiter import AdaptiveRateLimiter

#: 业务失败的**消息关键词 → 异常类型**分类表（#50）。
#:
#: 研发云对业务失败返回 **HTTP 200 + 信封**，所以按状态码分类的 401/404 分支在取数主路径上
#: 永远不触发（实测：`code='ZCM-AGILE-TASK-00002'`、`msg='单号[1]不存在，请检查输入'`、
#: `data=None`、状态码 200）。这里按服务器已给出的 `code`/`msg` 原文分类，让调用方能决定
#: "改单号"还是"换令牌"。
#:
#: **有意不把 code 写死成前缀枚举**：`ZCM-AGILE-TASK-*` 之外的码没人实测过（令牌失效走
#: 200+信封这一形态在 #50 里也标注为"尚未实测"），写死一张码表只会让未登记的码掉回
#: "静默成功"。这里改判 code/msg 里的**语义关键词**，未命中的码一律抛通用 `APIError`——
#: 未知状态当红。
_BUSINESS_FAILURE_CLASSIFIERS: tuple[tuple[tuple[str, ...], str], ...] = (
    (
        (
            "不存在",
            "not found",
            "no such",
            "does not exist",
            "invalid task",
            "task-00001",
            "task-00002",
            "task-00003",
        ),
        "not_found",
    ),
    (
        (
            "登录",
            "令牌",
            "未授权",
            "鉴权",
            "认证",
            "失效",
            "过期",
            "unauthorized",
            "unauthenticated",
            "token expired",
            "token invalid",
            "invalid token",
            "token missing",
            "auth failed",
            "auth error",
            "authentication failed",
            "authorization failed",
            "expired",
            "credential",
            # 研发云用户域错误码（令牌/登录态类）
            "user-000",
        ),
        "auth",
    ),
)

#: 视为成功的业务码。
#:
#: ⚠️ **不是猜的，是实测**（2026-10-03，真实研发云 `work-item/{taskNo}/detail`）：
#: 研发云成功响应返回 `code="9999"` + `msg="Operation success!"` + `data` 有值；
#: 失败响应返回 `code="ZCM-AGILE-TASK-00002"` 等 + `data=null`。
#: 曾误以为成功码是 `"0"`（见 #50 的合成信封），导致真实成功被 `_unwrap_envelope` 误判成失败，
#: e2e 真端点必现。`"0"` / `"200"` / `"0000"` / `"00000"` 保留以兼容其它端点与合成测试，
#: 但**真成功的判据来自接口实测**，不是这份集合的"合理猜测"。
#:
#: 🔴 **这是一条已知的脆弱外部依赖**（Delphi feasibility 第 1 轮 F2 指出，登记而非掩盖）：
#: 研发云的 OpenAPI 对 `code` 只声明 `type: string`、**没有任何枚举或成败语义**
#: （实测 621 个 `ResponseMessage*` 信封 schema，零个定义 enum），所以本集合没有契约可依据，
#: 只有观测。若对方把 `9999` 改成别的值，这里会再次静默失效——**症状与本条完全相同**
#: （真实成功被判成业务失败）。
#: ⇒ 复验判据不是读这段注释，而是跑一次真端点：
#:   `python tests/e2e/run_e2e_tests.py --cli`（或 `pytest tests/e2e/cli -m e2e`）。
#:   CI 五个 job 全是 `-m "not e2e"`，**CI 绿不代表这条仍然成立**（见 issue #59）。
_ENVELOPE_SUCCESS_CODES = frozenset({"0", "200", "0000", "00000", "9999"})


def _looks_like_envelope(payload: dict[str, Any]) -> bool:
    """响应体是否带**业务码**（信封形态的最小特征）。

    ⚠️ 判据**只看 `code`，不要求 `msg`/`message`**（Delphi 第二轮 architecture 实测）：
    原实现还要求 `msg`/`message` 是非空字符串，于是
    `{"code": "500", "data": {...}}`（非成功码但**没带 msg**）被判成"不是信封"，
    直接放行 —— 又回到"失败与成功外观一致"。服务端完全可能只回码不回文案，
    判形态时要求文案存在，等于把"服务端少给一个字段"变成"这次调用成功了"。

    `code` 必须是非空字符串：这排除了 `{"code": 0}`（数字码）与无 code 的裸响应；
    数字码形态本仓未实测（#50 已注明），故**有意不猜**，交由后续 `data` 形状处理。
    """
    code = payload.get("code")
    return isinstance(code, str) and bool(code.strip())


def _classify_business_failure(code: str, message: str) -> type[APIError]:
    """按 code/msg 语义把业务失败归到既有异常类型上；未命中回落到 `APIError`。

    **ASCII 关键词走词边界，CJK 关键词走子串**（Delphi 评审 A2/F2 实测）：
    `str.lower()` 上的裸子串匹配会把无关失败判成 `AuthenticationError`
    —— `author name is invalid`（含 `auth`）、`token_count mismatch`、
    `tokenizer failed to init`（含 `token`）都会命中，进而触发**错误的**
    重试/换令牌逻辑。CJK 无词边界，只能按子串匹配，故两套规则分开。
    """
    haystack = f"{code} {message}".lower()
    for keywords, kind in _BUSINESS_FAILURE_CLASSIFIERS:
        for keyword in keywords:
            if keyword.isascii():
                if re.search(rf"(?<![a-z0-9]){re.escape(keyword)}(?![a-z0-9])", haystack):
                    return NotFoundError if kind == "not_found" else AuthenticationError
            elif keyword in haystack:
                return NotFoundError if kind == "not_found" else AuthenticationError
    return APIError


#: "未关联代码分支"的业务码形态（实测：ZCM-AGILE-TASK-BRANCH-00004）。
#: 这是一个**数据状态**而不是错误——很多故障单本就没有独立代码分支。
#:
#: ⚠️ Delphi feasibility 第 1 轮 F1（High）：**不能用裸子串认前缀**。异常文本里可能带堆栈、
#: URL 或别的上下文，只要碰巧含 "ZCM-AGILE-TASK-BRANCH" 就会被误判成"没有代码分支"而静默降级
#: ——那是把真失败伪装成成功，比不修更糟。故锚定到**完整码形态**（前缀 + 数字后缀），
#: 并要求它出现在码应有的位置（前面不是标识符字符）。
_NO_LINKED_CODE_BRANCH_RE = re.compile(
    r"(?<![A-Z0-9_])ZCM-AGILE-TASK-BRANCH-\d+(?![A-Z0-9_-])",
)
#: 兜底文案（接口偶发只回 msg 不回 code 时用）。CJK 无词边界，只能子串；
#: 这是**已知的脆性**（Delphi F2）：文案改字即失效，但失效方向是**向上抛**（安全侧）。
_NO_LINKED_CODE_BRANCH_MSG = "还未关联代码分支"


def _is_no_linked_code_branch(exc: APIError) -> bool:
    """该 `APIError` 是否就是"单号未关联代码分支"这一业务态。

    ⚠️ 存在的理由：`APIError` 是本模块异常体系的**基类**，所以任何"顺手 `except APIError`
    就降级"的写法都会把令牌过期、限流也吞成"没有代码变更"。必须按**具体业务码**认，
    其余一律向上抛。（与 `_classify_business_failure` 同一套判据风格：ASCII 走词边界。）

    识别力收窄是有意的：宁可漏掉一次降级机会（表现为该单报错、可复现可排查），
    也不要误判成降级（表现为悄悄少一批代码变更、无人知晓）。
    """
    text = str(exc)
    if _NO_LINKED_CODE_BRANCH_RE.search(text.upper()):
        return True
    return _NO_LINKED_CODE_BRANCH_MSG in text


class APIClient:
    def __init__(
        self,
        base_url: str,
        token: str = "",  # nosec B107 - Default empty string for optional token
        api_key: str = "",  # nosec B107 - Default empty string for optional key
        timeout: int = 30,
        retry: int = 3,
        api_path_prefix: str = "/portal/ai-gateway/devspace/rpc/v3/work-item",
        code_api_prefix: str = "/portal/ai-gateway/devspace/rpc/v3",
        devspace_api_prefix: str = "/portal/ai-gateway/devspace",
        circuit_breaker: CircuitBreaker | None = None,
        rate_limit_qps: float = 0.0,
    ):
        self.base_url = base_url.rstrip("/")
        self.token = token or api_key
        self.timeout = timeout
        self.retry = retry
        self.api_path_prefix = api_path_prefix
        self.code_api_prefix = code_api_prefix
        self.devspace_api_prefix = devspace_api_prefix
        self._client: httpx.AsyncClient | None = None
        self._owns_client: bool = False
        self._circuit_breaker = circuit_breaker or CircuitBreaker(
            name="api_client",
            failure_threshold=5,
            reset_timeout=60.0,
        )
        # G17: 可选的自适应速率限制（rate_limit_qps=0 表示不启用）
        self._rate_limiter = (
            AdaptiveRateLimiter(initial_qps=rate_limit_qps) if rate_limit_qps > 0 else None
        )

    @property
    def circuit_breaker(self) -> CircuitBreaker:
        """Get the circuit breaker instance."""
        return self._circuit_breaker

    async def __aenter__(self) -> "APIClient":
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            timeout=self.timeout,
            headers=self._get_headers(),
            trust_env=False,  # 企业网络中避免系统代理干扰内网域名
        )
        self._owns_client = True
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: object,
    ) -> None:
        await self.close()

    async def close(self) -> None:
        """Close the HTTP client and release resources."""
        if self._client:
            await self._client.aclose()
            self._client = None
            self._owns_client = False

    def ensure_client(self) -> None:
        """Ensure the client is initialized for non-context-manager usage."""
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                timeout=self.timeout,
                headers=self._get_headers(),
                trust_env=False,  # 企业网络中避免系统代理干扰内网域名
            )

    def _get_headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if self.token:
            if self.token.startswith("Bearer "):
                headers["Authorization"] = self.token
            else:
                headers["Authorization"] = f"Bearer {self.token}"
        return headers

    async def _request(
        self,
        method: str,
        endpoint: str,
        **kwargs: Any,
    ) -> dict[str, Any]:
        if self._client is None:
            self.ensure_client()

        # G17: 速率限制（可选）
        if self._rate_limiter is not None:
            await self._rate_limiter.acquire()

        # Check circuit breaker before making request
        if not self._circuit_breaker.can_execute():
            raise CircuitBreakerError(
                self._circuit_breaker.name,
                self._circuit_breaker.reset_timeout,
            )

        last_error: Exception | None = None

        for attempt in range(self.retry):
            try:
                assert self._client is not None  # nosec B101 - Internal validation after ensure_client()
                response = await self._client.request(method, endpoint, **kwargs)

                if response.status_code == 200:
                    result = response.json()
                    self._circuit_breaker.record_success()
                    if self._rate_limiter is not None:
                        self._rate_limiter.record_success()
                    return self._unwrap_envelope(result)
                elif response.status_code == 401:
                    # Auth errors don't indicate service failure
                    raise AuthenticationError()
                elif response.status_code == 404:
                    # Not found errors don't indicate service failure
                    raise NotFoundError()
                elif response.status_code == 429:
                    # Rate limit - record as failure but don't retry
                    self._circuit_breaker.record_failure(RateLimitError())
                    if self._rate_limiter is not None:
                        self._rate_limiter.record_failure()
                    raise RateLimitError()
                elif response.status_code >= 500:
                    # Server errors indicate service failure
                    error = ServerError(f"Server error: {response.status_code}")
                    raise error
                else:
                    raise APIError(
                        f"API error: {response.status_code}",
                        status_code=response.status_code,
                    )

            except httpx.ConnectError as e:
                last_error = APIConnectionError(str(e))
                if attempt < self.retry - 1:
                    await asyncio.sleep(2**attempt)
            except httpx.TimeoutException as e:
                last_error = APIConnectionError(f"Timeout: {e}")
                if attempt < self.retry - 1:
                    await asyncio.sleep(2**attempt)
            except ServerError as e:
                last_error = e
                if attempt < self.retry - 1:
                    await asyncio.sleep(2**attempt)
            except (AuthenticationError, NotFoundError, RateLimitError):
                raise

        # All retries failed - record the logical request once
        if last_error:
            self._circuit_breaker.record_failure(last_error)
            if self._rate_limiter is not None:
                self._rate_limiter.record_failure()
        raise last_error or APIConnectionError("Unknown error")

    @staticmethod
    def _unwrap_envelope(result: Any) -> dict[str, Any]:
        """校验 HTTP 200 响应的**业务信封**，失败即抛（#50 的唯一判定点）。

        研发云把业务失败也走 200：`{"code": "ZCM-AGILE-TASK-00002",
        "msg": "单号[1]不存在，请检查输入", "data": null}`。不看信封就会把
        "单号不存在"带成下游的 `AttributeError`，被 `run_single` 兜底掩蔽成
        "internal error"——服务器已经给出的可执行原因被整条丢掉。

        判定规则：
        - 非 dict（数组/标量）不是本仓认识的任何信封形态 → 抛 `APIError`。
          旧实现 `return result if isinstance(result, dict) else {}` 会把它折成 `{}`，
          安静产出一份 `task_id=0 / title=""` 的空 TaskInfo，**比崩溃更难发现**。
        - 信封（带 `code` + `msg`/`message`）且 **code 不是成功码** → 抛。
          **与 `data` 是否存在无关**：失败信号是 `code`，`data` 的有无不是。
        - 无 `code` 的裸响应 → 放行（`get_production_info` 等直接返回对象的接口就长这样）。

        **"code 非成功码但 data 有值" 不是成功**（Delphi A1/F1/F2 实测，两模型独立提出）：
        旧实现在这里按 `data` 是否存在放行，于是
        `{"code": "ZCM-AGILE-TASK-00002", "msg": "单号不存在", "data": {"fallback": true}}`、
        `data=0` / `False` / `"error details"` **全部被当成成功透传**，下游再自己撞
        `AttributeError` —— 正是本 sprint 要消灭的"失败与成功外观一致"。
        `data` 的有无**不能**推翻 `code` 给出的失败结论。

        异常消息用服务器 `msg` 原文：它是**可外泄的用户可读信息**，不属 #9 要掩蔽的
        "意外异常细节"（URL/密钥/SQL）。没有 msg 时退回 code，再退回通用措辞。
        """
        if not isinstance(result, dict):
            raise APIError(
                f"Unexpected non-object JSON response: {type(result).__name__}",
                status_code=200,
            )

        if not _looks_like_envelope(result):
            return result

        code = str(result.get("code", "")).strip()
        if code in _ENVELOPE_SUCCESS_CODES:
            return result

        # 到达此处即 **code 不是成功码** ⇒ 这就是一次业务失败，**与 `data` 有无无关**。
        #
        # Delphi 评审（A1/F1/F2，两模型独立提出）指出旧实现按 `data` 是否存在放行，
        # 于是 `{"code":"ZCM-AGILE-TASK-00002","msg":"单号不存在","data":{"fallback":true}}`、
        # `data=0`/`False`/`"error details"` 全部被**当成成功透传**，下游再自己撞
        # `AttributeError` —— 正是本 sprint 要消灭的"失败与成功外观一致"。
        # 本文件原有测试 `test_dateless_success_envelope_still_returns` 的注释也已写明：
        # **失败信号是 code**，`data` 的有无不是。
        message = ""
        for key in ("msg", "message", "finalMessage"):
            value = result.get(key)
            if isinstance(value, str) and value:
                message = value
                break
        if not message:
            message = f"Business failure from API (code={code})"

        error_type = _classify_business_failure(code, message)
        logger.warning(f"API 业务失败信封: code={code} msg={message}")
        raise error_type(message)

    async def verify_token(self) -> bool:
        """Verify that the current API token is valid and can access the API.

        Makes a lightweight request to the user-info endpoint to check
        authentication. Raises clear errors for common failure modes.

        Returns:
            True if the token is valid.

        Raises:
            AuthenticationError: If token is missing, expired, or invalid.
            APIConnectionError: If the API server is unreachable.
            ServerError: If the server returns a 5xx error.
        """
        if not self.token:
            raise AuthenticationError(
                "No API token configured. Set DEVCLOUD_TOKEN environment "
                "variable or pass token to APIClient()."
            )

        if self._client is None:
            self.ensure_client()

        assert self._client is not None  # nosec B101

        try:
            response = await self._client.request(
                "POST",
                f"{self.api_path_prefix}/1/detail",
                json=self._get_default_detail_body(),
            )
        except httpx.ConnectError as e:
            raise APIConnectionError(f"Cannot reach API server: {e}") from e
        except httpx.TimeoutException as e:
            raise APIConnectionError(f"API server timeout: {e}") from e

        if response.status_code == 200:
            return True
        elif response.status_code == 401:
            raise AuthenticationError(
                "API token is expired or invalid. Please refresh your DEVCLOUD_TOKEN and try again."
            )
        elif response.status_code >= 500:
            raise ServerError(f"Server error during token verification: {response.status_code}")
        else:
            # Any other response (404, etc.) means the server accepted our token
            return True

    async def get_task(self, task_id: int) -> TaskInfo:
        response = await self._request(
            "POST", f"{self.api_path_prefix}/{task_id}/detail", json=self._get_default_detail_body()
        )
        task = self._parse_task(response)
        if task.task_id != task_id:
            task = TaskInfo(
                task_id=task_id,
                title=task.title,
                description=task.description,
                status=task.status,
                priority=task.priority,
                create_time=task.create_time,
                resolve_time=task.resolve_time,
                is_commit_code=task.is_commit_code,
                introduce_task_no=task.introduce_task_no,
                requirement=task.requirement,
                design=task.design,
                development=task.development,
                testing=task.testing,
                production=task.production,
            )
        return task

    def _get_default_detail_body(self) -> dict[str, Any]:
        return {
            "withTaskFlowStage": "false",
            "withOwnerUser": "false",
            "withProductModule": "false",
            "withAction": "false",
            "withParent": "false",
            "withTaskDoc": "false",
            "withDevCase": "false",
            "withTestCase": "false",
            "withTaskType": "false",
            "withProductVersion": "false",
            "withBranchVersion": "false",
            "withAttach": "false",
            "withEdo": "false",
            "withTaskImpact": "false",
            "withConfig": "false",
            "withAllTaskType": "false",
        }

    async def get_commits(self, task_id: int, *, with_content: bool = True) -> list[CommitInfo]:
        """获取任务的代码变更数据。

        调用研发云 POST /task-branch/{taskNo}/changes/content API，
        获取特性分支上的文件变动详情。

        ⚠️ **口径（#52 AC3）**：该接口按契约返回的是
        **特性分支创建点（headCommitId）→ 分支最新点（lastCommitId）的聚合 diff**，
        **不是修复提交的单次 diff**。返回值在 `CommitInfo.diff_scope` 上显式标注这一口径
        （`branch-aggregate <head8>..<last8>`），产物因此能区分"我拿到的是分支聚合"
        与"我拿到的是那个修复提交"——此前两者在产物里同形，人读时会当成提交记录。

        本批契约里**没有按 commit 取 diff 的接口**（调研结论见 `get_commit_diff`）。

        Args:
            task_id: 任务单号
            with_content: 是否返回文件内容和 diff（默认 True）。
                设为 False 时仅返回文件路径和变更类型，响应更轻量。

        Returns:
            合成的 CommitInfo 列表（通常一个元素，代表整个分支的变更）。
        """
        endpoint = f"{self.code_api_prefix}/task-branch/{task_id}/changes/content"
        response = await self._request("POST", endpoint, json={"withContent": with_content})

        data = response.get("data") if isinstance(response, dict) else None
        if not data:
            return []

        branch_info = data.get("branchInfo") or {}
        file_details = data.get("changeFileDetailList") or []

        if not file_details and not branch_info.get("branchName"):
            return []

        # --- 提取分支级信息 ---
        branch_name = branch_info.get("branchName", "")
        repo_name = branch_info.get("repoName", "")
        repo_url = branch_info.get("repoUrl", "")
        base_branch = branch_info.get("baseBranchName", "")
        head_commit_id = branch_info.get("headCommitId", "")
        last_commit_id = branch_info.get("lastCommitId", "")

        # --- 提取文件级变更 ---
        all_diffs: list[str] = []
        file_paths: list[str] = []
        code_changes: list[CodeChange] = []
        unreliable_files: list[str] = []

        for fd in file_details:
            file_path = fd.get("filePath", "") or ""
            oper_type = fd.get("operType", "modified") or "modified"
            diff_content = fd.get("diffContent") or ""
            head_content = (fd.get("headContent") or "") if with_content else ""
            latest_content = (fd.get("latestContent") or "") if with_content else ""
            fd_head_commit = fd.get("headCommitId") or ""
            fd_latest_commit = fd.get("latestCommitId") or ""

            file_paths.append(file_path)
            if with_content and diff_content:
                all_diffs.append(diff_content)

            change_type_map = {"added": "add", "modified": "modify", "removed": "delete"}
            change_type = change_type_map.get(oper_type, "modify")

            # #52 AC2：operType=modify 而 latestContent 为空 ⇒ diffContent 已是"整文件删除"
            # （实测 11802887：真实修复 3 插入 1 删除，链路拿到 -1573/+0）。服务端没给
            # 修改后内容，是**证据缺失**，不是"这个文件被删光了"。不得静默入库。
            unreliable_reason = ""
            if with_content and change_type == "modify" and not latest_content and diff_content:
                unreliable_reason = (
                    f"operType=modify 但 latestContent 为空（{file_path}）："
                    "服务端未返回修改后内容，diffContent 呈现为'整文件删除'，"
                    "该文件 diff 不可信"
                )
                unreliable_files.append(file_path)

            code_changes.append(
                CodeChange(
                    file_path=file_path,
                    old_content=head_content,
                    new_content=latest_content,
                    change_type=change_type,
                    head_commit_id=fd_head_commit,
                    latest_commit_id=fd_latest_commit,
                    diff_unreliable=bool(unreliable_reason),
                    diff_unreliable_reason=unreliable_reason,
                )
            )

        if unreliable_files:
            logger.warning(
                "diff 证据不可信（{} 个文件，operType=modify 但 latestContent 为空，"
                "diff 呈现为整文件删除）: task={} files={}",
                len(unreliable_files),
                task_id,
                ", ".join(unreliable_files[:5]),
            )

        combined_diff = "\n".join(all_diffs)
        commit_message = (
            f"[{branch_name}] {head_commit_id[:8]}..{last_commit_id[:8]}"
            if last_commit_id
            else branch_name
        )

        commit = CommitInfo(
            commit_id=last_commit_id or head_commit_id or "unknown",
            message=commit_message,
            author="",
            time=datetime.now(),
            changes=file_paths,
            diff=combined_diff,
            branch=branch_name,
            repository=repo_name,
            repo_url=repo_url,
            base_branch=base_branch,
            head_commit_id=head_commit_id,
            code_changes=code_changes,
            # #52 AC3：口径是**常态标注**，不是只在出错时才出现——产物必须能区分
            # "分支聚合 diff" 与 "单提交 diff"，拿不到 commit id 时显式写 unknown
            # 也不留空（空串会让人默认当成单提交口径）。
            diff_scope=(
                "branch-aggregate "
                f"{(head_commit_id or 'unknown')[:8]}..{(last_commit_id or 'unknown')[:8]}"
            ),
            diff_unreliable=bool(unreliable_files),
        )

        return [commit]

    async def get_change_files(self, task_id: int) -> list[dict[str, str]]:
        """轻量级获取任务单的代码变动文件列表（不含 diff 和文件内容）。

        调用研发云 GET /task/{taskNo}/change-file API。
        传入需求单号返回其下所有任务的变动文件汇总，
        传入任务/缺陷则返回特性分支上的变动文件。

        Args:
            task_id: 任务单号

        Returns:
            变动文件列表，每项包含 filePath 和 operType。
            按仓库分组返回，已展平为统一列表。
        """
        endpoint = f"{self.code_api_prefix}/task/{task_id}/change-file"
        response = await self._request("GET", endpoint)

        data = response.get("data") if isinstance(response, dict) else None
        if not data or not isinstance(data, list):
            return []

        result: list[dict[str, str]] = []
        for repo_info in data:
            repo_name = repo_info.get("repoName", "")
            for fileDto in repo_info.get("changeFileDtoList") or []:
                result.append(
                    {
                        "filePath": fileDto.get("filePath", ""),
                        "operType": fileDto.get("operType", "modified"),
                        "repoName": repo_name,
                    }
                )
        return result

    async def get_task_sql(self, task_no: str | int) -> list[SqlScript]:
        """获取任务单的数据库模型变更脚本（#51，契约锚定）。

        接口: GET /portal/ai-gateway/devspace/rpc/v3/task/{taskNo}/sql
        （契约：docs/研发云API/根据单号查询脚本内容_OpenAPI.json）

        系统令牌需要 `X-Operate-User-Code` 头（操作人工号），个人令牌不需要。
        该头**逐请求**在请求时从 env `DEVCLOUD_OPERATE_USER_CODE` 读取，
        非空才注入——不在构造期固化，env 变更即生效。

        Args:
            task_no: 任务/故障单号。

        Returns:
            脚本列表；`data` 为空/None 或结构异常时为空列表（失败语义由
            `_unwrap_envelope`/`_classify_business_failure` 与状态码分支负责）。
        """
        endpoint = f"{self.code_api_prefix}/task/{task_no}/sql"
        operate_user_code = os.environ.get("DEVCLOUD_OPERATE_USER_CODE", "").strip()
        kwargs: dict[str, Any] = {}
        if operate_user_code:
            kwargs["headers"] = {"X-Operate-User-Code": operate_user_code}
        response = await self._request("GET", endpoint, **kwargs)

        data = response.get("data") if isinstance(response, dict) else None
        if not data or not isinstance(data, list):
            return []
        scripts: list[SqlScript] = []
        for item in data:
            if isinstance(item, dict):
                scripts.append(SqlScript.model_validate(item))
        return scripts

    async def get_main_trunk_tasks(self, task_no: str | int) -> list[dict[str, Any]]:
        """查询任务单的主从单关系（#51 sql_evidence 回退链第③级，契约锚定）。

        接口: POST /portal/ai-gateway/devspace/rpc/v3/task/main-trunk-list
        （契约：docs/研发云API/根据单号查询脚本内容_OpenAPI.json，已解引用内联）。

        Returns:
            关联单列表，每项含 taskNo 与 relatedTaskList（含 apiTask.taskNo 等）；
            data 为空/None 或结构异常时为空列表。
        """
        endpoint = f"{self.code_api_prefix}/task/main-trunk-list"
        response = await self._request("POST", endpoint, json={"taskNoList": [str(task_no)]})
        data = response.get("data") if isinstance(response, dict) else None
        if not data or not isinstance(data, list):
            return []
        return [item for item in data if isinstance(item, dict)]

    async def get_commit_diff(self, task_id: int, commit_id: str) -> str:  # noqa: ARG002
        """获取单个 commit 的 diff —— **能力缺口，不是"待实现"**。

        #52 AC1 的调研结论（2026-10-03，逐份核对 `docs/研发云API/` 现存四份契约）：

        - 本批契约里的 paths 只有四个：`task-branch/{taskNo}/changes/content`、
          `task-branch/{taskNo}/commit-range`、`task-branch/repo-commit-range`、
          `task/{taskNo}/change-file`。**没有任何按 commit（或 commit-range）取 diff 的接口。**
        - `commit-range` 的返回体（`ApiFeatureBranchCommitRangeRespDto`）只有
          `branchName`/`baseBranchName`/`repoUrl`/`repoName`/`headCommitId`/`lastCommitId`
          ——**没有 commit 列表、没有 parent**，因此也无法靠 `parent..commit` 自行拼出单提交 diff。
        - `changes/content` 的请求体只有 `{"withContent": bool}`，不接受 commitId 参数。

        即：研发云 UI「提交记录」页能渲染单提交 diff，说明该数据在服务端存在，
        但**未开放到本批开放 API**。因此保留本桩，返回空串（既有契约：
        "API 不可用时 diff 为空"），并让调用方通过 `CommitInfo.diff_scope`
        知道手上那份 diff 是**分支聚合**口径。

        重启条件（须先有新契约或服务端确认）写在 `docs/ROADMAP.md` §6：
        一旦开放按 commit 取 diff 的接口，实现本方法并把 `get_commits()` 的
        `diff_scope` 从 `branch-aggregate` 切到单提交口径。
        """
        return ""

    async def get_code_diffs(self, task_id: int) -> list[CommitInfo]:
        """获取任务对应 commit 的代码 diff 内容（规范命名别名）。

        与 get_commits() 等价，但提供优雅降级：API 不可用时返回空列表
        （而非抛异常），符合规范"API不可用时diff为空"的要求。

        Args:
            task_id: 任务单号

        Returns:
            含 diff 内容的 CommitInfo 列表。
        """
        try:
            return await self.get_commits(task_id, with_content=True)
        except (APIConnectionError, ServerError):
            logger.warning(f"获取代码变更失败（降级为空）: task_id={task_id}")
            return []

    async def get_production_info(self, task_id: int) -> ProductionInfo:
        response = await self._request("GET", f"/task/{task_id}/production")
        return self._parse_production_info(response)

    async def get_full_task(self, task_id: int) -> TaskInfo:
        """获取完整任务信息（含开发代码变更、生产信息、复盘结论）。"""
        task = await self.get_task(task_id)

        try:
            commits = await self.get_commits(task_id)
            if commits:
                # 直接从 commit.code_changes 汇总，无需额外 hack
                all_code_changes: list[CodeChange] = []
                for c in commits:
                    all_code_changes.extend(c.code_changes)
                task.development = DevelopmentInfo(
                    commits=commits,
                    code_changes=all_code_changes,
                )
        except (NotFoundError, APIConnectionError, ServerError):
            # 代码变更不可用时优雅降级（视为无代码变更）
            pass
        except APIError as e:
            # ⚠️ 这里**不能**无差别降级：`APIError` 是本模块异常体系的**基类**
            # （NotFound/Authentication/RateLimit/Server/Connection 全都继承它，实测），
            # 裸 `except APIError` 会把"令牌过期""被限流"也一并吞成"这个单没有代码变更"——
            # 那正是本仓反复定性的最严重错误：**失败伪装成成功**。
            # 因此只认"未关联代码分支"这一种**业务态**，其余照旧向上抛。
            if not _is_no_linked_code_branch(e):
                raise
            # 任务主体数据此刻已经取到了（实测 get_task(11748712) 单独成功、仅 get_commits 抛），
            # 而代码变更对本工具是"有则更好"的输入而非前置条件 ⇒ 按无代码变更继续。
            logger.info(f"任务 {task_id} 未关联代码分支（{e}），按无代码变更继续")

        try:
            production = await self.get_production_info(task_id)
            task.production = production
        except NotFoundError:
            pass

        # G8: 将故障复盘结论纳入标准 fetch 流程（API 不可用时降级为 None）
        try:
            task.fault_analysis = await self.get_fault_analysis(str(task_id))
        except Exception:
            task.fault_analysis = None

        return task

    async def get_fault_analysis(self, task_no: str) -> dict[str, Any]:
        """
        获取故障复盘结论
        接口: POST /portal/ai-gateway/devspace/rpc/v3/{taskNo}/inter-analysis
        返回: {
            "apiDevTaskAnalysis": {...},  # 研发环节分析
            "apiTestTaskAnalysis": {...},  # 测试环节分析
            "apiMgrTaskAnalysis": {...}     # 管理环节分析
        }
        """
        url = f"{self.code_api_prefix}/{task_no}/inter-analysis"
        return await self._request("POST", url, json={})

    async def get_task_relationship(self, task_no: str) -> dict[str, Any]:
        """获取单据关系（父单、关联任务）。

        接口: GET /portal/ai-gateway/devspace/rpc/v3/work-item/{taskNo}/relationship

        Returns:
            含 apiTask/parentTask/relatedTaskList 的响应 dict。
        """
        return await self._request("GET", f"{self.api_path_prefix}/{task_no}/relationship")

    async def get_related_test_case_ids(self, internal_task_id: int) -> list[int]:
        """获取任务关联的测试用例 ID 列表（含子单）。

        接口: GET /portal/ai-gateway/devspace/rpc/task/{taskId}/list/related/test-case

        Args:
            internal_task_id: 内部 taskId（relationship 响应中的 taskId，
                非业务单号；传业务单号会报"单号不存在"）。

        Returns:
            测试用例 ID 列表；无关联或结构异常时为空列表。
        """
        endpoint = f"{self.devspace_api_prefix}/rpc/task/{internal_task_id}/list/related/test-case"
        response = await self._request("GET", endpoint)
        data = response.get("data")
        ids = data.get("testCaseIdList") if isinstance(data, dict) else None
        if not isinstance(ids, list):
            return []
        return [int(i) for i in ids if str(i).lstrip("-").isdigit()]

    async def list_introduce_bugs(self, internal_task_id: int) -> list[dict[str, Any]]:
        """查询需求/任务单引入的缺陷列表（需求→缺陷的反向关联）。

        接口: GET /portal/ai-gateway/devspace/user-story/{taskId}/list-introduce-bug

        Args:
            internal_task_id: 内部 taskId（非业务单号）。

        Returns:
            引入的缺陷列表；未录入引入关系或结构异常时为空列表。
        """
        endpoint = f"{self.devspace_api_prefix}/user-story/{internal_task_id}/list-introduce-bug"
        response = await self._request("GET", endpoint)
        data = response.get("data")
        return data if isinstance(data, list) else []

    def _parse_task(self, data: dict[str, Any]) -> TaskInfo:
        """从详情响应解析 `TaskInfo`（形状容错，见 #50）。

        `data.get("data", {}).get("apiTask", data)` 有两个"默认值不生效"的坑：
        键存在而值为 null 时 `.get(key, default)` 返回的是 **None** 而不是默认值。
        于是 `{"data": null}` 会在下一句炸成 `AttributeError`（被 `run_single` 掩蔽成
        internal error），`{"data": {"apiTask": null}}` 同理。

        这里逐层归一：非 dict 的载荷（含 None）按空 dict 处理，`apiTask` 为 null 时回落到
        **`data` 层**（而不是整份信封——信封顶层的 `taskId` 是单号回显，取它会把"响应没带
        任务体"伪装成"任务解析成功"），`data` 层没有任务字段时才回落到顶层。
        **注意这只是第二层防线**——真正的判据在 `_unwrap_envelope`：形状容错
        不能把"单号不存在"变成一份 `task_id=0 / title=""` 的空 TaskInfo 继续流向产物。
        """
        payload: dict[str, Any] = data if isinstance(data, dict) else {}
        envelope_data = payload.get("data")
        nested: dict[str, Any] = envelope_data if isinstance(envelope_data, dict) else {}
        api_task = nested.get("apiTask")
        task_data: dict[str, Any]
        if isinstance(api_task, dict):
            task_data = api_task
        elif nested:
            task_data = nested
        else:
            task_data = payload
        create_time = self._parse_datetime(
            task_data.get("createdDate", task_data.get("create_time", ""))
        )
        resolve_time = self._parse_datetime(
            task_data.get("finishDate", task_data.get("resolveTime"))
        )
        from datetime import datetime as dt

        now = dt.now()
        # 归一成声明类型：信封里这些键可能是 null，`Any | None` 不能直接喂给
        # TaskInfo 的非 Optional 字段（mypy arg-type）。缺失/null 都退回默认值，
        # 与"字段没有给出"同义。
        raw_task_id = task_data.get("taskId", task_data.get("task_id", 0))
        raw_title = task_data.get("taskTitle", task_data.get("title", ""))
        raw_description = task_data.get("comments", task_data.get("description", ""))
        return TaskInfo(
            task_id=int(raw_task_id)
            if isinstance(raw_task_id, (int, str)) and raw_task_id != ""
            else 0,
            title="" if raw_title is None else str(raw_title),
            description="" if raw_description is None else str(raw_description),
            status="closed" if task_data.get("finishFlag") == 1 else "open",
            priority=self._map_priority(task_data.get("taskPriId")),
            create_time=create_time or now,
            resolve_time=resolve_time,
            is_commit_code=self._parse_is_commit_code(
                task_data.get("isCommitCode", task_data.get("is_commit_code"))
            ),
            introduce_task_no=self._parse_introduce_task_no(task_data),
        )

    @staticmethod
    def _parse_is_commit_code(value: Any) -> str:
        """将 API 返回的 isCommitCode 归一化为 'Y' / 'N'。

        API 可能返回布尔、字符串 'Y'/'N'、'true'/'false' 或 1/0。
        """
        if value is None:
            return "N"
        if isinstance(value, bool):
            return "Y" if value else "N"
        if isinstance(value, (int, float)):
            return "Y" if value else "N"
        normalized = str(value).strip().lower()
        return "Y" if normalized in {"y", "yes", "true", "1"} else "N"

    @staticmethod
    def _parse_introduce_task_no(task_data: dict[str, Any]) -> str | None:
        """提取引入此缺陷的任务单号（单据未填写/为空时返回 None）。

        详情接口响应是否回显 introduceTaskNo 取决于服务端版本，
        缺失时防御性降级为 None，不影响主流程。
        """
        value = task_data.get("introduceTaskNo") or task_data.get("introduce_task_no")
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    def _map_priority(self, pri_id: int | None) -> str:
        if pri_id is None:
            return "medium"
        priority_map = {5: "low", 10: "medium", 15: "high", 20: "critical"}
        return priority_map.get(pri_id, "medium")

    def _parse_commit(self, data: dict[str, Any]) -> CommitInfo:
        from datetime import datetime as dt

        commit_time = self._parse_datetime(data.get("time", data.get("commitTime", "")))
        return CommitInfo(
            commit_id=data.get("commitId", data.get("commit_id", "")),
            message=data.get("message", ""),
            author=data.get("author", ""),
            time=commit_time or dt.now(),
            changes=data.get("changes", data.get("files", [])),
            diff=data.get("diff", data.get("diffContent", data.get("patch", ""))),
            branch=data.get("branch", data.get("branchName", "")),
            repository=data.get("repository", data.get("repoName", "")),
        )

    def _parse_production_info(self, data: dict[str, Any]) -> ProductionInfo:
        from datetime import datetime as dt

        incident_time = self._parse_datetime(
            data.get("incidentTime", data.get("incident_time", ""))
        )
        return ProductionInfo(
            incident_time=incident_time or dt.now(),
            symptoms=data.get("symptoms", ""),
            logs=data.get("logs", []),
            stack_traces=data.get("stackTraces", data.get("stack_traces", [])),
            resolution=data.get("resolution", ""),
        )

    def _parse_datetime(self, value: str | None) -> datetime | None:
        if not value:
            return None

        if isinstance(value, datetime):
            return value

        # 处理数值类型的时间戳
        if isinstance(value, (int, float)):
            try:
                return datetime.fromtimestamp(value)
            except (ValueError, OSError):
                pass

        value_str = str(value).strip()
        if not value_str:
            return None

        formats = [
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%dT%H:%M:%S.%f",
            "%Y-%m-%d",
            "%Y/%m/%d %H:%M:%S",
            "%Y/%m/%d",
        ]

        for fmt in formats:
            try:
                return datetime.strptime(value_str, fmt)
            except ValueError:
                continue

        # 尝试解析 ISO 格式（带时区）
        try:
            return datetime.fromisoformat(value_str.replace("Z", "+00:00"))
        except ValueError:
            pass

        # 作为最后手段，不抛出异常，返回 None
        logger.warning(f"Cannot parse datetime: {value}")
        return None
