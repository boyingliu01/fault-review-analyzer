"""单故障 HTML 的可读性判据（#82）。

判据分两层：
- **静态**：模板里该有的声明（viewport / max-width / pre-wrap）真的在，且内联兜底
  常量与 `.j2` 同源（那条由 `test_output_surface.py::TestTemplateSourceContract` 锁）。
- **行为**：渲染出的 HTML 里，长文本没被截断、代码段保留换行、目录锚点与章节一一对应。

为什么不用"肉眼在浏览器里看过"当判据：滚动宽度依赖字体与视口，快照会随宿主漂移；
这里锁的是**导致横向滚动的那几个声明**与**内容完整性**，回归时能指名道姓地红。
"""

from __future__ import annotations

import re
from typing import Any

import pytest

from src.report.generator import ReportFormat, ReportGenerator, build_single_report_payload

FULL_KWARGS: dict[str, Any] = {
    "segments": [{"type": "description", "content": "改了配置未回归"}],
    "labels": [{"name": "配置变更", "category": "change"}],
    "root_causes": [{"cause_type": "流程执行缺失", "description": "上线未做回归"}],
    "violations": [{"rule_id": "R-001", "rule_name": "变更未评审", "severity": "high"}],
    "code_change_analysis": {"diff_stats": {"total_added": 1, "total_removed": 1}},
    "standard_matches": [
        {"rule_id": "R-002", "rule_title": "上线前回归", "relation": "violated", "similarity": 0.7}
    ],
    "conclusion_review": {"revoked": []},
    "delphi_review": {"revoked": []},
    "improvements": [{"root_cause": "流程执行缺失", "measure": "强制回归清单"}],
    "degradations": ["LLM 未配置，标签为关键词降级"],
    "sql_change_summary": {"statement_count": 2, "rollback_count": 1},
}


def _task_data(summary: str = "合成概要") -> dict[str, object]:
    return {"task_id": 900001, "title": "合成标题", "summary": summary}


@pytest.fixture(autouse=True)
def _frozen_generated_at(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        ReportGenerator, "_get_timestamp", staticmethod(lambda: "FROZEN-GENERATED-AT")
    )


def _render(**kwargs: Any) -> str:
    return ReportGenerator().generate_single(
        _task_data(),
        format=ReportFormat.HTML,
        **kwargs,  # type: ignore[arg-type]
    )


def _toc_ids(html: str) -> list[str]:
    nav = html.split('<nav class="toc">', 1)
    assert len(nav) == 2, "有章节时应渲染目录"
    body = nav[1].split("</nav>", 1)[0]
    return re.findall(r'href="#([^"]+)"', body)


def _h2_ids(html: str) -> list[str]:
    return re.findall(r'<h2 id="([^"]+)"', html)


class TestStaticDeclarations:
    """手机端与宽屏的布局声明（缺一条就是"页面级横向滚动"的那条路径）。"""

    def test_viewport_meta_present(self) -> None:
        assert '<meta name="viewport" content="width=device-width, initial-scale=1">' in _render()

    def test_body_is_width_capped_and_centered(self) -> None:
        html = _render()
        assert "max-width: 1100px" in html
        assert "margin: 0 auto" in html
        # 固定 40px 在 390 宽度下占比过大；clamp 让边距随视口收缩。
        assert "padding: clamp(16px, 4vw, 40px)" in html

    def test_tables_scroll_instead_of_overflowing_page(self) -> None:
        html = _render(
            sql_change_summary={
                "category_counts": {"add_column": 1},
                "tables": ["t_order"],
                "statement_count": 1,
                "rollback_count": 0,
            }
        )
        assert ".table-wrap { overflow-x: auto; }" in html
        assert '<div class="table-wrap">' in html, "SQL 表格必须包在可横向滚动的容器里"
        assert "</table>\n</div>" in html

    def test_long_text_wraps_without_losing_content(self) -> None:
        html = _render()
        assert ".prose { white-space: pre-wrap; word-break: break-word; }" in html
        # 长路径/哈希/SQL 标识符是单个不可断 token，会把整页撑宽（390 下实测 1256px）。
        assert "overflow-wrap: anywhere" in html


class TestSegmentCompleteness:
    """#82 现象 3/4：不再静默截断，代码段保留换行。"""

    def test_long_segment_renders_in_full(self) -> None:
        tail = "根因线索就在结尾这一行-END-MARKER"
        content = "填充" * 1500 + tail  # 3000+ 字符，远超旧的 500 上限
        html = _render(segments=[{"type": "description", "content": content}])
        assert tail in html
        assert content in html, "内容必须完整出现（未截断，无需展开入口）"

    def test_code_segments_keep_newlines(self) -> None:
        diff = "--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-return None\n+return 0"
        html = _render(segments=[{"type": "commit", "content": diff}])
        assert f'<pre class="code">{diff}</pre>' in html
        assert "white-space: pre-wrap" in html

    def test_log_and_stack_trace_also_use_pre(self) -> None:
        for seg_type in ("log", "stack_trace", "introduce_task_diff", "image_evidence"):
            html = _render(segments=[{"type": seg_type, "content": "line1\nline2"}])
            assert '<pre class="code">line1\nline2</pre>' in html, seg_type

    def test_plain_text_segments_do_not_use_pre(self) -> None:
        html = _render(segments=[{"type": "description", "content": "普通描述"}])
        assert '<p class="prose">普通描述</p>' in html

    def test_markdown_also_renders_segment_in_full(self) -> None:
        """同一处 `[:500]` 在 markdown 模板里也是静默丢内容（#82 同族）。"""
        tail = "结尾标记-MD-END"
        content = "填充" * 1000 + tail
        md = ReportGenerator().generate_single(
            _task_data(),
            format=ReportFormat.MARKDOWN,
            segments=[{"type": "description", "content": content}],
        )
        assert tail in md


class TestSummaryAndNoteStyling:
    def test_empty_summary_hides_the_heading(self) -> None:
        html = ReportGenerator().generate_single(_task_data(summary=""), format=ReportFormat.HTML)
        assert "概要:" not in html

    def test_standards_no_match_note_is_neutral_not_violation(self) -> None:
        """无命中是事实陈述，不是违规——红色 `.violation` 会误导读者。"""
        html = _render(standard_matches=[], standards_match_mode="no_candidates")
        assert 'class="match-note"' in html
        assert "本次无匹配条款" in html
        section = html.split('id="standards"', 1)[1].split("</div>\n</div>", 1)[0]
        assert "violation" not in section


class TestVerdictWording:
    """审计项按 verdict 说人话（#82 现象 5 的最后一条）。"""

    def test_delphi_insufficient_evidence_is_not_called_false_positive(self) -> None:
        html = _render(
            delphi_review={
                "revoked": [
                    {
                        "rule_id": "R-009",
                        "rule_name": "存疑规则",
                        "delphi_verdict": "insufficient_evidence",
                    }
                ]
            }
        )
        assert "撤销（证据不足）" in html
        assert "撤销（误报）" not in html

    def test_conclusion_insufficient_evidence_label(self) -> None:
        html = _render(
            conclusion_review={
                "revoked": [
                    {
                        "cause_type": "流程执行缺失",
                        "description": "无记录",
                        "conclusion_verdict": "insufficient_evidence",
                    }
                ]
            }
        )
        assert "复审撤销（证据不足）" in html

    def test_markdown_uses_the_same_verdict_wording(self) -> None:
        md = ReportGenerator().generate_single(
            _task_data(),
            format=ReportFormat.MARKDOWN,
            delphi_review={
                "revoked": [
                    {
                        "rule_id": "R-009",
                        "rule_name": "存疑规则",
                        "delphi_verdict": "insufficient_evidence",
                    }
                ]
            },
            conclusion_review={
                "revoked": [
                    {"cause_type": "流程执行缺失", "conclusion_verdict": "insufficient_evidence"}
                ]
            },
        )
        assert "撤销（证据不足）" in md
        assert "复审撤销（证据不足）" in md


class TestTableOfContents:
    """目录只列真的会渲染的章节，且双向可跳（防死链与漏项）。"""

    def test_toc_anchors_match_rendered_sections(self) -> None:
        html = _render(**FULL_KWARGS)
        assert _toc_ids(html) == _h2_ids(html)
        assert _toc_ids(html)[0] == "evidence-gaps"
        assert "root-causes" in _toc_ids(html)
        assert "改进建议与行动项" in html

    def test_bare_report_has_only_basic_section(self) -> None:
        html = _render()
        assert _toc_ids(html) == ["basic"]

    def test_absent_sections_are_not_linked(self) -> None:
        html = _render(segments=[{"type": "description", "content": "x"}])
        ids = _toc_ids(html)
        assert ids == ["basic", "segments"]
        assert "root-causes" not in html

    def test_payload_toc_is_derived_not_hardcoded(self) -> None:
        payload = build_single_report_payload(_task_data(), **FULL_KWARGS)
        assert [item["id"] for item in payload["toc"]] == _h2_ids(_render(**FULL_KWARGS))
