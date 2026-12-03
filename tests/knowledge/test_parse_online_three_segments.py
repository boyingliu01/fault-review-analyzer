"""`scripts/parse_online_standards.py` 的三段切分契约（#90）。

三段指 **标题 / 正文 / 说明**。标题一直是独立字段；「说明」段此前一直混在
`content` 里，导致 LLM 精排与报告能判断"该加锁"，却给不出"该加哪种锁、重试几次"
这类可执行判据（J000020 的说明段正是选型依据，见 #88/#90）。

这组测试锁的是**语义**而不是实现细节：
① 有说明段时能切出来；② 没有时不许凭空造；③ 整条即说明时正文不能变空；
④ 切分**无损**——正文 + 说明合起来仍等于原文（去掉分隔空白）。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "parse_online_standards.py"


@pytest.fixture(scope="module")
def parser() -> Any:
    spec = importlib.util.spec_from_file_location("parse_online_standards_split", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class TestSplitThreeSegments:
    def test_splits_colon_form(self, parser: Any) -> None:
        body, explain = parser.split_three_segments("禁止发布大事务sql。说明：大事务极易产生事故。")
        assert body == "禁止发布大事务sql。"
        assert explain.startswith("说明：")

    def test_splits_space_form_without_colon(self, parser: Any) -> None:
        """在线库里 `说明 …`（空格、无冒号）也是合法段首。"""
        body, explain = parser.split_three_segments("规则正文。说明 后续解释文字。")
        assert body == "规则正文。"
        assert explain.startswith("说明")

    def test_splits_qualified_markers(self, parser: Any) -> None:
        for marker in ("重点说明：", "巡检说明："):
            body, explain = parser.split_three_segments(f"正文内容。{marker}配套解释。")
            assert body == "正文内容。", marker
            assert explain.startswith(marker), marker

    def test_no_marker_yields_empty_explain(self, parser: Any) -> None:
        body, explain = parser.split_three_segments("这是一条没有说明段的规则。")
        assert body == "这是一条没有说明段的规则。"
        assert explain == ""

    def test_word_containing_shuoming_is_not_a_marker(self, parser: Any) -> None:
        """『无说明段的普通规则』里的"说明"不是段首，不许切。"""
        text = "无说明段的普通规则。"
        body, explain = parser.split_three_segments(text)
        assert body == text
        assert explain == ""

    def test_leading_marker_keeps_body_non_empty(self, parser: Any) -> None:
        """整条即说明时（全库 420 条），正文不能变空——否则按 content 召回的那侧丢内容。"""
        text = "说明 PHOENIX stop 之后会断掉所有链接。"
        body, explain = parser.split_three_segments(text)
        assert body == text, "正文必须保留同一段文本作为兜底"
        assert explain == text

    def test_split_is_lossless(self, parser: Any) -> None:
        """正文 + 说明 去掉分隔空白后必须等于原文（切分不得吞字）。

        只对"段首在中间"的样本验证该恒等式。「整条即说明」是另一条规则：
        正文与说明**故意**取同一段文本（兜底，见上一个用例），相加会重复，
        不适用本恒等式——那种情况的不变量是"正文 == 说明 == 原文"。
        """
        samples = [
            "规则甲。说明：解释甲。",
            "规则乙。重点说明：解释乙。",
            "规则丙。巡检说明：解释丙。",
            "无标记的丁。",
        ]
        for text in samples:
            body, explain = parser.split_three_segments(text)
            assert (body + explain).replace(" ", "") == text.replace(" ", ""), text
