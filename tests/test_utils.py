import threading

import pytest

from src.utils.helpers import (
    chunk_text,
    count_tokens_estimate,
    extract_code_blocks,
    extract_sql_queries,
    extract_stack_traces,
    format_datetime,
    normalize_whitespace,
    sanitize_text,
    truncate_text,
)

# 日志装配（setup_logging / correlation_id / 文件 sink / 级别过滤）的用例已整体搬到
# tests/utils/test_logger.py ——#12 起那是日志面的唯一事实源，此处不再留第二份。


class TestHelpers:
    def test_truncate_text_short(self):
        text = "Short text"
        result = truncate_text(text, max_length=100)
        assert result == text

    def test_truncate_text_long(self):
        text = "A" * 200
        result = truncate_text(text, max_length=100)
        assert len(result) == 103
        assert result.endswith("...")

    def test_sanitize_text(self):
        text = "Hello\x00World\nNewLine\tTab"
        result = sanitize_text(text)
        assert "\x00" not in result
        assert "\n" in result
        assert "\t" in result

    def test_sanitize_text_remove_control_chars(self):
        text = "Hello\x1b\x1c\x1dWorld"
        result = sanitize_text(text)
        assert result == "HelloWorld"

    def test_format_datetime(self):
        from datetime import datetime

        dt = datetime(2024, 1, 15, 10, 30, 45)
        result = format_datetime(dt)

        assert result == "2024-01-15 10:30:45"

    def test_format_datetime_none(self):
        result = format_datetime(None)
        assert result == ""

    def test_extract_code_blocks(self):
        text = """
Here is some code:
```python
def hello():
    print("Hello World")
```
And more text.
"""
        result = extract_code_blocks(text)
        assert len(result) == 1
        assert "def hello():" in result[0]

    def test_extract_code_blocks_multiple(self):
        text = """
```python
code1
```
some text
```javascript
code2
```
"""
        result = extract_code_blocks(text)
        assert len(result) == 2

    def test_extract_stack_traces(self):
        text = """
Exception in thread "main" java.lang.NullPointerException
    at com.example.Main.main(Main.java:10)
RuntimeError: Something went wrong
"""
        result = extract_stack_traces(text)
        assert len(result) > 0

    def test_extract_sql_queries(self):
        text = """
SELECT * FROM users WHERE id = 1;
INSERT INTO logs VALUES ('test');
UPDATE users SET name = 'test';
"""
        result = extract_sql_queries(text)
        assert len(result) >= 3

    def test_normalize_whitespace(self):
        text = "Hello    World\n\nTest"
        result = normalize_whitespace(text)
        assert result == "Hello World Test"

    def test_count_tokens_estimate(self):
        text = "This is a test sentence"
        result = count_tokens_estimate(text)
        assert result == 5

    def test_chunk_text_short(self):
        text = "Short text"
        result = chunk_text(text, chunk_size=100)
        assert result == ["Short text"]

    def test_chunk_text_long(self):
        text = "A" * 2000
        result = chunk_text(text, chunk_size=500, overlap=50)
        assert len(result) > 1

    def test_chunk_text_no_spaces(self):
        text = "A" * 2000
        result = chunk_text(text, chunk_size=500, overlap=50)
        assert len(result) > 0

    @pytest.mark.parametrize("overlap", [10, 11, 15, 100])
    def test_chunk_text_terminates_when_overlap_not_smaller_than_chunk(self, overlap):
        """overlap >= chunk_size 时必须终止，不能死循环。

        回归：`start = end - overlap` 在 overlap 不小于块长时**游标不前进**，
        原实现会原地打转（该缺陷在 Gate 3 重构前就存在，无测试覆盖）。

        实现要点：不能用 `with ThreadPoolExecutor(...)`——异常抛出后 `__exit__`
        会 join 那个仍在死循环的线程，于是测试**整体挂死**而不是报红。
        这里用 daemon 线程 + Event 轮询，超时后直接判失败并放弃该线程。
        """
        text = "abcdefghijklmnopqrstuvwxyz" * 4  # 104 字符，无空格
        box: dict[str, list[str]] = {}

        def run() -> None:
            box["chunks"] = chunk_text(text, chunk_size=10, overlap=overlap)

        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        worker.join(timeout=5)

        assert not worker.is_alive(), f"chunk_text 未在 5 秒内返回（overlap={overlap} 死循环）"
        chunks = box["chunks"]
        assert chunks, "切块结果不应为空"
        # 每块都不能超过 chunk_size（回退只会更短）
        assert all(len(c) <= 10 for c in chunks)
        # 分块数量说明游标确实在前进（104 字符 / 每步最多 10 字符）
        assert len(chunks) >= len(text) // 10
