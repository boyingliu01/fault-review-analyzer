"""取数契约 grep 门禁（REQ-1/R-11，#51）。

设计 §5 R-11：契约文件必须含 ≥5 个脚本字段键，且 0 个悬空 `$ref`（所有引用
已解引用内联）。这是一个"契约漂移即红"的门禁：契约文件被改坏（字段被删、
$ref 回流）时 CI 直接失败，而不是等真实取数时静默炸掉。
"""

from pathlib import Path

import pytest

#: 取数契约是**内部资产**（平台 OpenAPI 定义），不随公开仓分发。
#: 公开仓里本文件不存在 ⇒ 整组用例 `skip`（不是 pass）：看到 skipped 就知道
#: "契约漂移门禁这次没跑"，而不是"跑过且没问题"。
CONTRACT_PATH = (
    Path(__file__).resolve().parent.parent
    / "docs"
    / "研发云API"
    / "根据单号查询脚本内容_OpenAPI.json"
)

pytestmark = pytest.mark.skipif(
    not CONTRACT_PATH.is_file(),
    reason="取数契约（内部平台 OpenAPI 定义）不随公开仓分发，公开仓跳过本门禁",
)

#: 契约必须命中的字段键（≥1 次出现即算命中——键在 properties 里至少声明一次）
REQUIRED_FIELDS = ("sqlContent", "isRed", "isRollBack", "dbType", "scripTypeName")


# @test REQ-51-1 数据库模型变更证据（#51/#69）
# @covers AC-51-1-1
def test_contract_file_exists() -> None:
    assert CONTRACT_PATH.is_file(), f"取数契约文件缺失: {CONTRACT_PATH}"


def test_required_script_fields_present() -> None:
    text = CONTRACT_PATH.read_text(encoding="utf-8")
    for field in REQUIRED_FIELDS:
        assert text.count(field) >= 1, f"契约中缺少脚本字段键: {field}"


def test_no_dangling_ref() -> None:
    text = CONTRACT_PATH.read_text(encoding="utf-8")
    assert text.count('"$ref"') == 0, "契约必须全部解引用内联，不允许残留 $ref"
