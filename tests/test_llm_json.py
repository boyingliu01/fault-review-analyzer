"""`src.utils.llm_json` 的解析辅助测试。"""

from src.utils.llm_json import strip_code_fence


def test_strip_code_fence():
    assert strip_code_fence('```json\n{\n  "a": 1\n}\n```') == '{\n  "a": 1\n}'
    assert strip_code_fence('```json\n{"a": 1}\n```') == '{"a": 1}'
    assert strip_code_fence('```{"a": 1}```') == '{"a": 1}'
    assert strip_code_fence('{"a": 1}') == '{"a": 1}'
    assert strip_code_fence('```\n{"a": 1}```') == '{"a": 1}'
    assert strip_code_fence('```json {"a": 1}\n```') == '{"a": 1}'
    assert strip_code_fence('```json {"a": 1}```') == '{"a": 1}'
    assert strip_code_fence("```json\n[1, 2]\n```") == "[1, 2]"
    assert strip_code_fence("```\n42\n```") == "42"
