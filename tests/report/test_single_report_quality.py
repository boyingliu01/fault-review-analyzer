"""#64：单故障报告渲染层两处"缺失与空外观一致"。

现象 A：`{% for cause in root_causes %}### {{ cause.cause_type }}` 每条根因各起一个标题，
于是同一类别的两根因产出**两个一模一样的 `###`**（真实报告 `11748712` 实测）。Markdown/HTML
的目录与侧边导航按标题生成，同名锚点互相覆盖；读者会误读成"两个不同类别"。

现象 B：`{% if standard_matches %}` 让空结果**整节消失**，于是"跑了向量确实没相关规范"
"该单无 diff 可比"与 #56 的"关键词降级、恒空"三种状态在报告里长得一模一样。#56 已在**数据层**
把它们分开（`match_mode`），渲染层却把这个区别抹平。

判据口径：**双向**。既锁"降级态必须出现且写明不得读作不违反"，也锁"确实无相关规范必须出另一种
说法"、以及"匹配阶段根本没跑（mode=None）时不许凭空造一节"。
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from src.report.generator import (
    DEFAULT_HTML_TEMPLATE,
    DEFAULT_TEMPLATE,
    ReportFormat,
    ReportGenerator,
    build_single_report_payload,
    group_root_causes,
)

TASK = {"task_id": 11748712, "title": "在表上创建唯一索引和主键约束", "summary": "约束缺失"}

TWO_SAME_TYPE_CAUSES: list[dict[str, Any]] = [
    {"cause_type": "设计遗漏", "description": "修复前缺少主键/唯一约束", "evidence": ["DDL 无 PK"]},
    {"cause_type": "设计遗漏", "description": "修复前缺少外键约束", "evidence": ["无 FK 引用"]},
    {"cause_type": "测试遗漏", "description": "回归未覆盖约束变更", "evidence": []},
]


@pytest.fixture
def generator() -> ReportGenerator:
    return ReportGenerator()


def _render(generator: ReportGenerator, fmt: ReportFormat, **kwargs: Any) -> str:
    return generator.generate_single(TASK, format=fmt, **kwargs)


class TestRootCausesGroupedByType:
    """A：同类根因共用一个标题，标题集合无重复。"""

    def test_markdown_duplicate_cause_type_yields_single_heading(
        self, generator: ReportGenerator
    ) -> None:
        md = _render(generator, ReportFormat.MARKDOWN, root_causes=TWO_SAME_TYPE_CAUSES)
        assert md.count("### 设计遗漏") == 1, "同名标题重复 ⇒ 锚点互相覆盖、读者误读成两类"
        assert md.count("### 测试遗漏") == 1

    def test_markdown_keeps_every_cause_description(self, generator: ReportGenerator) -> None:
        md = _render(generator, ReportFormat.MARKDOWN, root_causes=TWO_SAME_TYPE_CAUSES)
        for text in ("缺少主键/唯一约束", "缺少外键约束", "回归未覆盖约束变更"):
            assert text in md, f"分组只许改标题层级，不许丢根因：{text}"

    def test_markdown_keeps_first_appearance_order(self, generator: ReportGenerator) -> None:
        """分组必须保留**首次出现顺序**：根因列表本身按重要性排过，重排就是丢信息。

        实测否决了模板里直接 `root_causes | groupby('cause_type')`：jinja 的 `groupby`
        内部先 `sorted()`，`测试遗漏`(U+6D4B) 会排到 `设计遗漏`(U+8BBE) 前面，
        于是模型给出的排序被字典序悄悄替换。分组因此挪到 Python 侧（`group_root_causes`）。
        """
        causes = [
            {"cause_type": "设计遗漏", "description": "缺主键", "evidence": []},
            {"cause_type": "测试遗漏", "description": "缺回归", "evidence": []},
            {"cause_type": "设计遗漏", "description": "缺外键", "evidence": []},
        ]
        groups = group_root_causes(causes)
        assert [g["cause_type"] for g in groups] == ["设计遗漏", "测试遗漏"]
        assert len(groups[0]["causes"]) == 2

        md = _render(generator, ReportFormat.MARKDOWN, root_causes=causes)
        assert md.index("### 设计遗漏") < md.index("### 测试遗漏")

    def test_html_duplicate_cause_type_yields_single_heading(
        self, generator: ReportGenerator
    ) -> None:
        html = _render(generator, ReportFormat.HTML, root_causes=TWO_SAME_TYPE_CAUSES)
        assert html.count("<h3>设计遗漏</h3>") == 1
        assert "缺少外键约束" in html

    def test_single_cause_per_type_unchanged(self, generator: ReportGenerator) -> None:
        """对照组：每类一根因时输出不得因分组而少任何东西（防止分组把单子吞掉）。"""
        causes = [{"cause_type": "编码错误", "description": "漏写 where", "evidence": ["diff"]}]
        md = _render(generator, ReportFormat.MARKDOWN, root_causes=causes)
        assert "### 编码错误" in md and "漏写 where" in md


class TestStandardsSectionIsNeverSilent:
    """B：只要匹配阶段跑过，这一节就必须在，并按 match_mode 解释为什么空。"""

    def test_degraded_no_match_renders_section_with_capability_note(
        self, generator: ReportGenerator
    ) -> None:
        md = _render(
            generator,
            ReportFormat.MARKDOWN,
            standard_matches=[],
            standards_match_mode="keyword_degraded_no_match",
        )
        assert "## 规范匹配" in md, "降级态整节消失 ⇒ 读者无法区分'没判定'与'没违反'"
        assert "没能力判定" in md
        assert "不违反" in md, "必须显式禁止'不违反任何规范'的误读"

    def test_similarity_only_empty_says_it_is_a_verdict_not_incapability(
        self, generator: ReportGenerator
    ) -> None:
        """空结果里"召回跑过但没到阈值"必须明确**不是**没能力判定。

        真实运行实测（2026-10-06，`analyze single 11748712 --no-llm`）：模式是
        `similarity_only` 且条款为空，而该模式的通道说明只讲"未经精排"，读者仍无从
        知道这个空是判定出来的 ⇒ 空态必须补一句成因。
        """
        md = _render(
            generator,
            ReportFormat.MARKDOWN,
            standard_matches=[],
            standards_match_mode="similarity_only",
        )
        assert "相似度阈值" in md
        assert "不是没能力判定" in md

    def test_no_candidates_renders_section_with_recall_note(
        self, generator: ReportGenerator
    ) -> None:
        md = _render(
            generator,
            ReportFormat.MARKDOWN,
            standard_matches=[],
            standards_match_mode="no_candidates",
        )
        assert "## 规范匹配" in md
        assert "向量召回" in md
        # 双向：两种空态必须**读起来不同**，否则等于没区分
        degraded = _render(
            generator,
            ReportFormat.MARKDOWN,
            standard_matches=[],
            standards_match_mode="keyword_degraded_no_match",
        )
        assert md != degraded

    def test_html_renders_empty_section_too(self, generator: ReportGenerator) -> None:
        html = _render(
            generator, ReportFormat.HTML, standard_matches=[], standards_match_mode="no_candidates"
        )
        assert "规范匹配" in html and "向量召回" in html

    def test_mode_none_renders_no_section(self, generator: ReportGenerator) -> None:
        """匹配阶段没跑（开关关闭 / 老缓存）⇒ 不许凭空造一节，也不许造一条"没匹配到"的假结论。"""
        md = _render(generator, ReportFormat.MARKDOWN, standard_matches=[])
        assert "## 规范匹配" not in md

    def test_matches_without_mode_still_render(self, generator: ReportGenerator) -> None:
        """只给条款、不给成因的老调用点（老缓存 / 未接线的第三方）不许因此把已有结论吞掉。

        这是"用 mode 判渲染"引入的向后兼容面：判据必须是 `条款非空 或 跑过匹配`，
        单看 mode 会让 #56 之前存下的匹配记录在报告里凭空消失。
        """
        matches = [
            {
                "rule_id": "J000025",
                "rule_title": "导出须分页",
                "level": "建议",
                "relation": "related",
                "confidence": 0.6,
                "similarity": 0.7,
                "evidence": "",
            }
        ]
        md = _render(generator, ReportFormat.MARKDOWN, standard_matches=matches)
        assert "## 规范匹配" in md and "J000025" in md
        assert "本次无匹配条款" not in md

    def test_matches_present_renders_rules(self, generator: ReportGenerator) -> None:
        matches = [
            {
                "rule_id": "SEC-001",
                "rule_title": "变更必须回归",
                "level": "强制",
                "relation": "violated",
                "confidence": 0.9,
                "similarity": 0.7,
                "evidence": "未回归",
            }
        ]
        md = _render(
            generator,
            ReportFormat.MARKDOWN,
            standard_matches=matches,
            standards_match_mode="llm_rerank",
        )
        assert "SEC-001" in md and "## 规范匹配" in md


class TestWordingHasOneSource:
    """说明文案住在 Python，四份渲染面（文件模板 + 内联常量）只渲染变量。"""

    @pytest.mark.parametrize(
        "template", [DEFAULT_TEMPLATE, DEFAULT_HTML_TEMPLATE], ids=["md-constant", "html-constant"]
    )
    def test_templates_do_not_hardcode_wording(self, template: str) -> None:
        assert "没能力判定" not in template
        assert "向量召回" not in template
        assert "standards_match_note" in template, (
            "模板必须渲染 Python 侧算好的说明，而不是各写一份"
        )
        assert "root_cause_groups" in template and "groupby(" not in template

    def test_payload_carries_mode_and_note(self) -> None:
        payload = build_single_report_payload(
            TASK, standard_matches=[], standards_match_mode="keyword_degraded_no_match"
        )
        assert payload["standards_match_mode"] == "keyword_degraded_no_match"
        assert "没能力判定" in payload["standards_match_note"]

    def test_payload_note_empty_when_stage_never_ran(self) -> None:
        payload = build_single_report_payload(TASK, standard_matches=[])
        assert payload["standards_match_mode"] is None
        assert payload["standards_match_note"] == ""

    def test_json_keeps_mode_for_machine_readers(self, generator: ReportGenerator) -> None:
        out = _render(
            generator, ReportFormat.JSON, standard_matches=[], standards_match_mode="no_candidates"
        )
        data = json.loads(out)
        assert data["standards_match_mode"] == "no_candidates"
        assert "向量召回" in data["standards_match_note"]

    def test_unknown_mode_falls_back_to_visible_note(self) -> None:
        """新增 match_mode 却忘了配文案 ⇒ 报告里必须仍然出现该节并带上模式名，而不是静默变空话。"""
        payload = build_single_report_payload(
            TASK, standard_matches=[], standards_match_mode="brand_new"
        )
        assert "brand_new" in payload["standards_match_note"]


class TestModeVocabularyIsCovered:
    """模式清单与文案表同源：`standards_matcher` 里出现的每个 `match_mode` 都必须有登记。

    用文本锁而非 import：文案表住在 `src/report/`，让它反向 import 匹配器会把渲染层
    绑到 numpy/embedding 面上（`report generate` 是无凭据离线命令，必须跑得动）。
    """

    def test_every_emitted_mode_has_a_note_entry(self) -> None:
        import re
        from pathlib import Path

        from src.report.standards_wording import MATCH_MODE_NOTES

        matcher_src = (
            Path(__file__).resolve().parents[2] / "src" / "analysis" / "standards_matcher.py"
        ).read_text(encoding="utf-8")
        emitted = set(re.findall(r'match_mode="([a-z_]+)"', matcher_src))
        emitted |= {
            str(default) for default in re.findall(r'match_mode: str = "([a-z_]+)"', matcher_src)
        }
        assert emitted, "匹配器里一个 match_mode 字面量都没扫到 ⇒ 本锁已失效（写错了正则）"
        missing = emitted - set(MATCH_MODE_NOTES)
        assert not missing, f"新模式未登记文案，报告将无法解释该状态: {sorted(missing)}"

    @pytest.mark.parametrize(
        "filename", ["single.md.j2", "single.html.j2"], ids=["md-file", "html-file"]
    )
    def test_on_disk_templates_render_the_note(self, filename: str) -> None:
        from pathlib import Path

        text = (
            Path(__file__).resolve().parents[2] / "src" / "report" / "templates" / filename
        ).read_text(encoding="utf-8")
        assert "standards_match_note" in text
        assert "standards_section_visible" in text
        assert "root_cause_groups" in text, "模板必须按分组渲染，否则同名标题会复发"
        assert "groupby(" not in text, "jinja groupby 会把类别排成字典序，分组只许在 Python 侧做"
        assert "没能力判定" not in text, "措辞只许住在 Python"
