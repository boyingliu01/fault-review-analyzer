"""`scripts/parse_online_standards.py` 的三段切分契约（#90）。

三段指 **标题 / 正文 / 说明**。标题一直是独立字段；「说明」段此前一直混在
`content` 里，导致 LLM 精排与报告能判断"该加锁"，却给不出"该加哪种锁、重试几次"
这类可执行判据（J000020 的说明段正是选型依据，见 #88/#90）。

这组测试锁的是**语义**而不是实现细节：
① 有说明段时能切出来；② 没有时不许凭空造；③ 整条即说明时正文不能变空；
④ 切分**无损**——正文 + 说明合起来仍等于原文（去掉分隔空白）。
"""

from __future__ import annotations

import ast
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


def _rule_to_document_body() -> Any:
    """取 `_rule_to_document` 的 AST 函数节点（找不到即失败，不返回 None）。"""
    src = (REPO_ROOT / "src" / "analysis" / "standards_matcher.py").read_text(encoding="utf-8")
    nodes = ast.walk(ast.parse(src))
    funcs = [n for n in nodes if isinstance(n, ast.FunctionDef) and n.name == "_rule_to_document"]
    assert funcs, "未找到 _rule_to_document"
    return funcs[0]


def _rule_attrs(node: ast.AST) -> set[str]:
    """该 AST 里所有 `rule.<attr>` 形式的属性名集合。

    只看 Attribute 节点，因此 docstring / 注释 / 字符串里的同名字样都不会误伤。
    """
    return {
        n.attr
        for n in ast.walk(node)
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "rule"
    }


def _recall_document_attrs() -> set[str]:
    """`_rule_to_document` 实际引用的 `rule.<attr>` 名集合。"""
    return _rule_attrs(_rule_to_document_body())


class TestFieldContract:
    """`content` / `description` 的字段契约（Delphi 走查 TC-02 / FC-02）。

    评审担心"整条即说明"时两字段相同会导致下游重复召回。事实是：
    · 召回侧（`StandardsMatcher._rule_to_document`）**只拼 content**，不读 description；
    · 但下游若把两者拼接，必须先去重。
    这组测试把这条契约钉死，避免以后有人改了召回面却不知道会重复计数。
    """

    def test_content_is_the_only_recall_field(self) -> None:
        """召回文档只由 id/subcategory/title/content 组成，不含 description。

        用 **AST** 而不是源码文本匹配（Delphi 走查 TC-04/FC-01）：文本匹配会被
        docstring、注释、变量名里的 `rule.description` 误伤，也会在重构后静默失效。
        """
        attrs = _recall_document_attrs()
        assert "content" in attrs, "召回文档必须包含 content"
        assert "description" not in attrs, (
            "召回文档不得读 rule.description——整条即说明的规则会让同一段文字重复计分"
        )

    def test_whole_item_rules_have_equal_fields(self, parser: Any) -> None:
        """整条即说明时 content == description —— 这是兜底，不是缺陷。"""
        body, explain = parser.split_three_segments("说明 整条都是说明段的规则。")
        assert body == explain, "整条即说明时两字段应相同（保证 content 不为空）"

    def test_split_rules_have_distinct_fields(self, parser: Any) -> None:
        """正常的"正文 + 说明"切分后两字段必须不同，否则下游去重会误删。"""
        body, explain = parser.split_three_segments("规则正文。说明：解释文字。")
        assert body != explain


class TestUnmatchedVariantGuard:
    """未覆盖的说明段段首必须**告警**，而不是静默漏切（Delphi 走查 TC-03）。

    段首集合是封闭的（说明/重点说明/巡检说明 + markdown 强调）。上游若引入新变体
    （如 `备注说明：`），静默漏切会让说明段留在正文里，而下游靠"有没有 description"
    判断能否给出可执行判据——漏了没人知道。
    """

    def test_bold_variant_is_supported(self, parser: Any) -> None:
        """`**说明：**` 是实测存在的第 5 种写法（J000124）。"""
        body, explain = parser.split_three_segments("正则匹配速度 **说明：**使用时注意")
        assert body == "正则匹配速度"
        assert explain.startswith("**说明：**")

    def test_unknown_variant_warns(self, parser: Any, capsys: pytest.CaptureFixture[str]) -> None:
        """未知变体不切分，但要打告警。"""
        parser._WARNED_UNMATCHED.clear()
        body, explain = parser.split_three_segments("正文内容。备注说明：新的排版变体")
        assert explain == "", "未知变体不应被强行切分"
        assert body == "正文内容。备注说明：新的排版变体", "内容保持原样"
        err = capsys.readouterr().err
        assert "未识别的说明段段首" in err, f"必须告警，实测 stderr={err!r}"

    def test_warning_is_deduplicated(self, parser: Any, capsys: pytest.CaptureFixture[str]) -> None:
        """同一形态只报一次，避免 2000+ 条解析刷屏。"""
        parser._WARNED_UNMATCHED.clear()
        for _ in range(3):
            parser.split_three_segments("正文。备注说明：同样的变体")
        assert capsys.readouterr().err.count("未识别的说明段段首") == 1

    def test_no_warning_for_normal_rules(
        self, parser: Any, capsys: pytest.CaptureFixture[str]
    ) -> None:
        parser._WARNED_UNMATCHED.clear()
        parser.split_three_segments("这是一条普通的、没有任何说明段的规则。")
        assert "未识别的说明段段首" not in capsys.readouterr().err
