"""publish 测试共用的假云端与产物夹具（全部 mock，绝不发真实请求）。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, TypeVar, cast

from src.publish.cloud import TokenCheck
from src.publish.models import ReadResult, Reason, WriteResult

if TYPE_CHECKING:
    from pathlib import Path

BJ = timezone(timedelta(hours=8))
FIXED = datetime(2026, 11, 3, 12, 0, 0, tzinfo=BJ)

_T = TypeVar("_T")


def clock() -> datetime:
    return FIXED


def domestic_ok(
    conclusion: object = None,
    is_confirm: object = None,
    *,
    status: int = 200,
    code: str | None = "0",
) -> ReadResult:
    return ReadResult(
        True,
        {"conclusion": conclusion, "isConfirm": is_confirm},
        status,
        code,
        None,
        "",
        "task-analysis",
    )


def domestic_fail(
    reason: Reason,
    *,
    status: int | None = None,
    code: str | None = None,
    detail: str = "",
) -> ReadResult:
    return ReadResult(False, None, status, code, reason.value, detail, "task-analysis")


def inter_ok(
    values: dict[str, str | None] | None = None,
    *,
    status: int = 200,
    code: str | None = "0",
) -> ReadResult:
    return ReadResult(
        True,
        values if values is not None else {"dev": None, "test": None, "mgr": None},
        status,
        code,
        None,
        "",
        "inter-analysis",
    )


def inter_fail(
    *,
    status: int | None = None,
    code: str | None = None,
    detail: str = "",
) -> ReadResult:
    return ReadResult(
        False, None, status, code, Reason.INTER_UNAVAILABLE.value, detail, "inter-analysis"
    )


def perm_ok(*, basic: bool = True, admin: bool = False) -> ReadResult:
    return ReadResult(
        True,
        {"basicEdit": basic, "admin": admin},
        200,
        "0",
        None,
        "",
        "task-analysis-priv",
    )


def perm_fail(
    reason: Reason = Reason.PERMISSION_DENIED,
    *,
    status: int | None = 200,
    code: str | None = "0",
    detail: str = "",
) -> ReadResult:
    return ReadResult(False, None, status, code, reason.value, detail, "task-analysis-priv")


class FakeCloud:
    """按调用顺序消费脚本；`domestic`/`international`/`permission` 可传单个或列表。"""

    def __init__(
        self,
        *,
        domestic: Any = None,
        international: Any = None,
        permission: Any = None,
        write: Any = None,
        token: TokenCheck | None = None,
    ) -> None:
        self._domestic_script = self._script(domestic)
        self._international_script = self._script(international)
        self._permission_script = self._script(permission)
        self._write_script = self._script(write)
        self.token = token if token is not None else TokenCheck(True, Reason.NONE.value)
        self.domestic_calls: list[tuple[int, str, str]] = []
        self.international_calls: list[str] = []
        self.permission_calls: list[int] = []
        self.write_calls: list[dict[str, Any]] = []
        self.token_calls = 0

    @staticmethod
    def _script(value: Any) -> list[Any] | None:
        if value is None:
            return None
        if isinstance(value, list):
            return list(value)
        return [value]

    def _next(self, script: list[Any] | None, default: _T) -> _T:
        if not script:
            return default
        # 脚本由测试自己写死，元素类型即 default 的类型；list[Any] 会让 _T 被解成 Any。
        return cast("_T", script.pop(0))

    async def verify_token(self) -> TokenCheck:
        self.token_calls += 1
        return self.token

    async def read_domestic(
        self,
        task_id: int,
        task_no: str,
        role: str = "dev",
        *,
        allow_retry: bool = True,
    ) -> ReadResult:
        self.domestic_calls.append((task_id, role, task_no))
        return self._next(self._domestic_script, domestic_ok())

    async def read_international(self, task_no: str) -> ReadResult:
        self.international_calls.append(task_no)
        return self._next(self._international_script, inter_ok())

    async def check_permission(self, task_id: int) -> ReadResult:
        self.permission_calls.append(task_id)
        return self._next(self._permission_script, perm_ok())

    async def write_conclusion(self, *, task_id: int, user_id: int, conclusion: str) -> WriteResult:
        self.write_calls.append({"task_id": task_id, "user_id": user_id, "conclusion": conclusion})
        return self._next(self._write_script, WriteResult(True, Reason.NONE.value, 200, "0"))


def write_artifact(
    tmp_path: Path,
    task_no: str = "123",
    payload: dict[str, Any] | None = None,
) -> Path:
    root = tmp_path / "output" / "review"
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"review_{task_no}.json"
    body = payload if payload is not None else {"root_causes": [{"description": "空指针未判空"}]}
    path.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
    return path


def audit_records(audit_root: Path) -> list[dict[str, Any]]:
    path = audit_root / "2026-11.jsonl"
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
