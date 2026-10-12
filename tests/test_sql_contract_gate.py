"""取数契约 grep 门禁（REQ-1/R-11，#51）。

设计 §5 R-11：契约文件必须含 ≥5 个脚本字段键，且 0 个悬空 `$ref`（所有引用
已解引用内联）。这是一个"契约漂移即红"的门禁：契约文件被改坏（字段被删、
$ref 回流）时 CI 直接失败，而不是等真实取数时静默炸掉。
"""

from pathlib import Path

CONTRACT_PATH = (
    Path(__file__).resolve().parent.parent
    / "docs"
    / "研发云API"
    / "根据单号查询脚本内容_OpenAPI.json"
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
