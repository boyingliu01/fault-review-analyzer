"""#90：规范条款文本质量 —— J000020 数据修复的判据与入库告警。

issue #90 的现象是 PDF 抽取把 J000020 劈坏：

- `title` 停在「要么在**应**」，`content` 从「**⽤**层加锁」开始（字段边界在词中间）；
- 正文混入页脚 `公司云计算科技股份有限公司 版权所有 第 25/121 ⻚`；
- 「说明」段（冲突概率 <20% 用乐观锁、否则悲观锁、乐观锁重试 ≥3 次）整段缺失。

修复口径：用**仓库内**的干净来源 `data/standards/online-source/docs/119586.md`
补回标题与说明段（源 PDF 未入库，按 #63 无法重跑抽取管道）。本文件同时锁住
`scripts/standards_text_quality.py` 的识别能力——它挂在两个入库脚本的写盘前，
让这一类缺陷在下次入库时**告警**而不是静默潜入。
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

from scripts import standards_text_quality as _tq
from src.analysis.standards_matcher import StandardsMatcher
from src.core.models import StandardRule
from src.knowledge.manager import StandardsManager, normalize_radicals
from tests.knowledge.conftest import HAS_REAL_STANDARDS, SKIP_REASON_REAL_STANDARDS

pytestmark = pytest.mark.skipif(
    not HAS_REAL_STANDARDS,
    reason=SKIP_REASON_REAL_STANDARDS,
)


REPO_ROOT = Path(__file__).resolve().parents[2]
PRODUCTION_DIR = REPO_ROOT / "data" / "standards" / "production"
JAVA_RULES_FILE = "java_coding_standards.json"
SOURCE_TXT = REPO_ROOT / "docs" / "规范库内容.txt"
PARSE_SCRIPT = REPO_ROOT / "scripts" / "parse_standards.py"

FINDING_FOOTER = _tq.FINDING_FOOTER
FINDING_RADICAL = _tq.FINDING_RADICAL
FINDING_TRUNCATED_TITLE = _tq.FINDING_TRUNCATED_TITLE
find_radical = _tq.find_radical
format_report = _tq.format_report
has_footer_noise = _tq.has_footer_noise
scan_rule = _tq.scan_rule
summarize_findings = _tq.summarize_findings
title_looks_truncated = _tq.title_looks_truncated

EXPECTED_TITLE = (
    "并发修改同一记录时，避免更新丢失，需要加锁。要么在应用层加锁，"
    "要么在缓存加锁，要么在数据库层使用乐观锁，使用version作为更新依据"
)
EXPECTED_CONTENT = (
    "说明：如果每次访问冲突概率小于20%，推荐使用乐观锁，否则使用悲观锁。"
    "乐观锁的重试次数不得小于3次。"
)


def _load_parse_module() -> Any:
    spec = importlib.util.spec_from_file_location("parse_standards_for_text_quality", PARSE_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _shipped_rules() -> list[dict[str, Any]]:
    data = json.loads((PRODUCTION_DIR / JAVA_RULES_FILE).read_text(encoding="utf-8"))
    return list(data["rules"])


def _j000020() -> dict[str, Any]:
    return next(rule for rule in _shipped_rules() if rule["id"] == "J000020")


class TestJ000020IsRepaired:
    """入库那条必须段落完整、字段边界正确、无抽取噪声。"""

    def test_title_carries_the_whole_clause(self) -> None:
        assert _j000020()["title"] == EXPECTED_TITLE

    def test_content_restores_the_explanation(self) -> None:
        assert _j000020()["content"] == EXPECTED_CONTENT

    def test_no_pdf_noise_left(self) -> None:
        rule = _j000020()
        blob = f"{rule['title']} {rule['content']}"
        assert not has_footer_noise(blob)
        assert find_radical(blob) == ""

    def test_scanner_reports_nothing(self) -> None:
        assert scan_rule(_j000020()) == []

    def test_the_selection_criteria_reach_vector_text(self) -> None:
        """说明段是精排最需要的选型判据，必须进入向量化文档文本。"""
        rule = _j000020()
        standard = StandardRule(
            id=rule["id"],
            category=rule["category"],
            subcategory=rule["subcategory"],
            title=rule["title"],
            content=rule["content"],
            level=rule["level"],
            code=rule["code"],
        )
        document = StandardsMatcher._rule_to_document(standard)
        assert "重试次数不得小于3次" in document
        assert "推荐使用乐观锁" in document

    def test_footer_debt_no_longer_lists_j000020(self) -> None:
        summary = summarize_findings(_shipped_rules())
        assert "J000020" not in summary.get(FINDING_FOOTER, [])


class TestScannerDetectsTheDefectClasses:
    """识别器本身要有判据——否则"修好了"与"检查器瞎了"外观相同。"""

    @pytest.mark.parametrize(
        "text",
        [
            "公司云计算科技股份有限公司 版权所有",
            "说明：某条款 第 25/121 ⻚",
        ],
    )
    def test_footer_noise(self, text: str) -> None:
        assert has_footer_noise(text)

    @pytest.mark.parametrize("char", ["⼀", "⽤", "⻚"])
    def test_radical_codepoints(self, char: str) -> None:
        assert find_radical(f"正常汉字{char}") == char

    def test_truncated_title_is_flagged(self) -> None:
        assert title_looks_truncated("要么在应", "⽤层加锁，要么在缓存加锁")

    def test_clean_rule_is_not_flagged(self) -> None:
        rule = {"id": "J9", "title": EXPECTED_TITLE, "content": EXPECTED_CONTENT}
        assert scan_rule(rule) == []

    def test_content_fallback_to_title_is_not_a_split(self) -> None:
        """解析器把空正文回落为 title 时，两字段相同，不是"标题被劈开"。"""
        assert not title_looks_truncated("某条规范标题", "某条规范标题")

    def test_independent_paragraph_start_is_not_a_split(self) -> None:
        assert not title_looks_truncated("某条规范标题", "检查工具：SonarQube")

    @pytest.mark.parametrize(
        "content",
        [
            "检查方式：工具检查(eslint: vue/multi-word-component-names)",
            "查询方法：SELECT * FROM v$session",
            "> [UseBoxedExpression](http://docs.oclint.org)",
            "-XX:+HeapDumpOnOutOfMemoryError",
        ],
    )
    def test_online_library_block_starts_are_not_splits(self, content: str) -> None:
        """在线分册的正文块（检查方式/查询方法/引用/启动参数）不是标题续行。

        缺这两条判据时，干净 markdown 分册会被整批误报（VUE 35/40、RN 42/48）。
        """
        assert not title_looks_truncated("组件名必须为多单词", content)

    def test_summary_groups_by_kind(self) -> None:
        rules = [
            {"id": "J1", "title": "要么在应", "content": "⽤层加锁"},
            {"id": "J2", "title": "条款", "content": "说明：正文 版权所有"},
        ]
        summary = summarize_findings(rules)
        assert summary[FINDING_TRUNCATED_TITLE] == ["J1"]
        assert FINDING_RADICAL in summary
        assert FINDING_FOOTER in summary


class TestIngestionGateWouldHaveCaughtIt:
    """把登记输入重跑一遍：J000020 必须出现在截断告警里。"""

    def test_registered_input_flags_j000020_title_split(self) -> None:
        parser = _load_parse_module()
        lines = SOURCE_TXT.read_text(encoding="utf-8").splitlines()
        summary = summarize_findings(parser.parse_java_standards(lines)["rules"])
        assert "J000020" in summary.get(FINDING_TRUNCATED_TITLE, [])

    def test_format_report_is_silent_when_clean(self) -> None:
        assert format_report({}, "x_standards.json") == ""

    def test_format_report_names_kind_and_ids(self) -> None:
        report = format_report({FINDING_FOOTER: ["J1", "J2"]}, "java_coding_standards.json")
        assert FINDING_FOOTER in report
        assert "J1, J2" in report

    def test_format_report_truncates_long_lists(self) -> None:
        report = format_report({FINDING_FOOTER: [f"J{i}" for i in range(7)]}, "x.json")
        assert "共 7 条" in report


class TestLoaderNormalizesRadicalsAtLoadTime:
    """#90 剩余缺口之一：全库部首/异码位归一。

    归一发生在装载层（`StandardsManager`）而不是改写入库 JSON——库文件是 PDF 抽取的
    原貌（出处清单记录的就是那份字节），但规范匹配、LLM 提示词与人读报告必须拿到
    常用汉字，否则 `常⻅`/`⻓度`/`⻛险` 会同时伤害词面通道与精排。
    """

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("常\u2ec5", "常见"),  # 无 NFKC 分解的简化部首形（⻅→见）
            ("\u2ed3度", "长度"),  # ⻓→长
            ("\u2edb险", "风险"),  # ⻛→风
            ("第 25/121 \u2eda", "第 25/121 页"),  # ⻚→页
            ("\u2f00些\u2f45法", "一些方法"),  # Kangxi 部首（U+2F00 ⼀、U+2F45 ⽅）走 NFKC
        ],
    )
    def test_known_forms_are_restored(self, raw: str, expected: str) -> None:
        assert normalize_radicals(raw) == expected

    def test_unlisted_radical_is_preserved(self) -> None:
        """表外且 NFKC 无分解的部首原样保留：宁可留一处可见噪声，也不猜一个错字。"""
        assert normalize_radicals("\u2e80") == "\u2e80"

    def test_plain_text_is_untouched(self) -> None:
        text = "并发修改同一记录时，避免更新丢失，需要加锁。"
        assert normalize_radicals(text) == text

    def test_shipped_library_loads_without_radicals(self) -> None:
        """装载后的全库正文不得再含任何部首区字符（这才是消费面看到的文本）。"""
        manager = StandardsManager(data_dir=PRODUCTION_DIR)
        offenders = [
            rule.id
            for category in manager.get_all_categories()
            for rule in category.rules
            if find_radical(f"{rule.subcategory}{rule.title}{rule.content}")
        ]
        assert offenders == [], f"装载后仍有部首异码位：{offenders[:5]}"
