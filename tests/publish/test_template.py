"""R5 正文模板：逐字断言、清洗、空判据与 8000 码点截断。"""

from __future__ import annotations

import pytest

from src.publish.models import EmptyConclusionError, PublishError
from src.publish.template import FIRST_LINE, render_conclusion

FULL_PAYLOAD = {
    "root_causes": [
        {"cause_type": "代码缺陷", "description": "空指针未判空", "evidence": "src/a.py:10"},
        {"cause_type": "流程", "description": "缺少回归", "evidence": ["用例未覆盖", "评审漏过"]},
    ],
    "improvements": [
        {"priority": "高", "measure": "补充空值测试", "root_cause": "空指针"},
    ],
    "conclusion_review": {"verdict": "结论成立"},
}


# @test REQ-1
class TestExactTemplate:
    def test_full_template_is_verbatim(self) -> None:
        rendered = render_conclusion(FULL_PAYLOAD)
        assert rendered.text == (
            "【本结论由 AI 生成，仅供复盘参考，最终以人工复盘结论为准】\n"
            "根因：\n"
            "- 代码缺陷：空指针未判空\n"
            "  （证据：src/a.py:10）\n"
            "- 流程：缺少回归\n"
            "  （证据：用例未覆盖；评审漏过）\n"
            "改进建议：\n"
            "- [高] 补充空值测试\n"
            "复核：结论成立"
        )
        assert not rendered.text.endswith("\n")
        assert rendered.truncated is False
        assert rendered.original_chars == len(rendered.text)

    def test_first_line_is_fixed(self) -> None:
        assert FIRST_LINE == "【本结论由 AI 生成，仅供复盘参考，最终以人工复盘结论为准】"
        assert render_conclusion({"root_causes": [{"description": "x"}]}).text.startswith(
            FIRST_LINE + "\n"
        )

    def test_sections_omitted_when_no_items(self) -> None:
        rendered = render_conclusion({"conclusion_review": {"verdict": "通过"}})
        assert rendered.text == f"{FIRST_LINE}\n复核：通过"

    def test_no_review_line_when_verdict_absent(self) -> None:
        rendered = render_conclusion({"root_causes": [{"description": "x"}]})
        assert rendered.text == f"{FIRST_LINE}\n根因：\n- x"


class TestEntrySkipping:
    def test_missing_description_skips_item(self) -> None:
        rendered = render_conclusion(
            {
                "root_causes": [
                    {"cause_type": "A", "description": "   "},
                    {"cause_type": "B", "description": "保留", "evidence": "e"},
                    {"cause_type": "C"},
                    "not-a-dict",
                    {"cause_type": "D", "description": ["结构化"], "evidence": "e"},
                ]
            }
        )
        assert "保留" in rendered.text
        for skipped in ("- A：", "- C：", "结构化", "not-a-dict"):
            assert skipped not in rendered.text

    def test_improvement_missing_measure_skips_item(self) -> None:
        rendered = render_conclusion(
            {
                "improvements": [
                    {"priority": "高", "measure": ""},
                    {"priority": "中", "measure": "保留这条"},
                    {"priority": "低", "measure": {"bad": 1}},
                ]
            }
        )
        assert rendered.text.endswith("改进建议：\n- [中] 保留这条")
        assert "高" not in rendered.text.split("改进建议：", 1)[1]

    def test_takes_first_five_valid_items(self) -> None:
        causes = [{"description": f"c{i}"} for i in range(8)]
        rendered = render_conclusion({"root_causes": causes})
        assert "- c4" in rendered.text
        assert "- c5" not in rendered.text


class TestEvidence:
    def test_evidence_types(self) -> None:
        rendered = render_conclusion(
            {
                "root_causes": [
                    {"description": "dict-evidence", "evidence": {"k": "v"}},
                    {"description": "list-of-str", "evidence": ["a", "b"]},
                    {"description": "list-with-dict", "evidence": ["a", {"x": 1}]},
                    {"description": "empty", "evidence": []},
                ]
            }
        )
        lines = rendered.text.splitlines()
        assert "  （证据：a；b）" in lines
        assert not any("（证据：{'k'" in line for line in lines)
        # 非字符串证据元素被跳过，只有 a 留在一行里
        assert "  （证据：a）" in lines
        assert not any("empty" in line and "证据" in line for line in lines)

    def test_evidence_cut_to_300_codepoints(self) -> None:
        rendered = render_conclusion(
            {"root_causes": [{"description": "d", "evidence": ["x" * 400]}]}
        )
        marker = rendered.text.split("（证据：", 1)[1].split("）", 1)[0]
        assert len(marker) == 300
        assert marker == "x" * 300


class TestCleaning:
    def test_control_chars_and_ideographic_space(self) -> None:
        rendered = render_conclusion(
            {"root_causes": [{"description": "  a\r\n\tb\u3000\u3000c\x00d  "}]}
        )
        assert "- a b c d" in rendered.text.splitlines()

    def test_verdict_cleaned(self) -> None:
        rendered = render_conclusion({"conclusion_review": {"verdict": " a\n\tb "}})
        assert rendered.text.endswith("复核：a b")

    def test_lone_surrogate_is_removed(self) -> None:
        # artifact 的 json.loads 可产出孤立代理项：残留会让 encode("utf-8") 抛错。
        rendered = render_conclusion({"root_causes": [{"description": "a\ud800b"}]})
        assert "- ab" in rendered.text.splitlines()
        rendered.text.encode("utf-8")


class TestEmptiness:
    @pytest.mark.parametrize(
        "payload",
        [
            {},
            {"root_causes": [], "improvements": []},
            {"root_causes": [{"description": "  "}], "improvements": [{}]},
            {"root_causes": "not-a-list", "conclusion_review": "not-a-dict"},
            {"conclusion_review": {"verdict": 42}},
            {"conclusion_review": {"verdict": "   "}},
        ],
    )
    def test_rejects_empty_body(self, payload: dict) -> None:
        with pytest.raises(EmptyConclusionError):
            render_conclusion(payload)

    def test_evidence_only_counts_as_non_empty(self) -> None:
        rendered = render_conclusion(
            {"root_causes": [{"cause_type": "A", "description": "d", "evidence": "e"}]}
        )
        assert rendered.text != FIRST_LINE


class TestTruncation:
    def test_8000_codepoints_counting_astral_chars(self) -> None:
        payload = {"root_causes": [{"description": "🙂" * 9000}]}
        rendered = render_conclusion(payload)
        assert rendered.truncated is True
        assert len(rendered.text) == 8000
        assert rendered.text.endswith("…（已截断）")
        assert rendered.original_chars == len(FIRST_LINE) + 1 + len("根因：") + 1 + 2 + 9000
        assert rendered.original_chars > 8000

    def test_exactly_8000_not_truncated(self) -> None:
        head = f"{FIRST_LINE}\n根因：\n- "
        payload = {"root_causes": [{"description": "x" * (8000 - len(head))}]}
        rendered = render_conclusion(payload)
        assert len(rendered.text) == 8000
        assert rendered.truncated is False
        assert rendered.original_chars == 8000


class TestReportLink:
    """B1：摘要版结论可附带详细复盘报告 URL（空串不附带、只收 http(s)/站内路径）。"""

    def test_report_url_appended_as_last_line(self) -> None:
        rendered = render_conclusion(
            FULL_PAYLOAD, report_url="https://review.example.com/reports/review_12123326.html"
        )
        assert rendered.text.endswith(
            "详细复盘报告：https://review.example.com/reports/review_12123326.html"
        )

    def test_empty_report_url_keeps_exact_legacy_shape(self) -> None:
        rendered = render_conclusion(FULL_PAYLOAD, report_url="")
        assert "详细复盘报告" not in rendered.text

    def test_report_url_sanitized_and_rejected_when_not_http(self) -> None:
        rendered = render_conclusion(FULL_PAYLOAD, report_url="javascript:alert(1)")
        assert "详细复盘报告" not in rendered.text
        rendered2 = render_conclusion(FULL_PAYLOAD, report_url="  https://a.b/c  ")
        assert "详细复盘报告：https://a.b/c" in rendered2.text

    def test_protocol_relative_report_url_is_rejected(self) -> None:
        rendered = render_conclusion(FULL_PAYLOAD, report_url="//evil.example/x")
        assert "详细复盘报告" not in rendered.text

    def test_report_url_survives_truncation(self) -> None:
        rendered = render_conclusion(
            {"root_causes": [{"description": "x" * 9000}]},
            report_url="https://review.example.com/reports/review_12123326.html",
        )
        assert rendered.truncated is True
        assert len(rendered.text) <= 8000
        assert rendered.text.endswith(
            "详细复盘报告：https://review.example.com/reports/review_12123326.html"
        )

    def test_overlong_report_url_stays_within_limit(self) -> None:
        rendered = render_conclusion(
            FULL_PAYLOAD,
            report_url="https://a.b/" + "x" * 9000,
        )
        assert rendered.truncated is True
        assert len(rendered.text) <= 8000
        assert "详细复盘报告" not in rendered.text


def test_empty_conclusion_error_is_a_publish_error() -> None:
    assert issubclass(EmptyConclusionError, PublishError)
