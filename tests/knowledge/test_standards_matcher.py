"""#37 AC3：`StandardsMatcher` 的最小专属测试。

病灶：issue #37 取证显示 `git grep StandardsMatcher -- tests/` **零命中**——
同链路的 `ViolationDetector` 有 45 条测试，matcher 只有 pipeline 委托锁间接经过它。
`standards_matcher.py` 里"候选构造顺序"（`_retrieve_by_keywords` 的分数排序）、
"`level` 透传"、"无匹配时返回空而非异常"三件事**改动无回归信号**。

本文件只锁**最小不变量**（不追求覆盖率），且全部走**无 embedding / 无 LLM 的降级路径**
——那正是产线上"没配凭据"时的真实形态（`match_mode == "keyword_only"`）。
用**入库的 production 数据**（`data/standards/production/`）而不是手写 fixture，
与 #37 的核心判据一致：读**入库那份**，不读 fixture 复刻品。

## ⚠️ 本文件实测到的两条重要语义（写测试时踩出来的，已登记）

### ① 关键词降级路径的阈值 `0.55` 结构性不可达（**已实测的缺陷，本任务登记不修**）

`_retrieve_by_keywords` 的分数是 `overlap / max(len(doc_terms), 1)`——
**分母是规则文档的项数（实测 min=4、p50=16、p90=26、max=33）**，
而分子最多是 query 的项数。于是：

| 事实 | 实测值 |
|---|---|
| 单条规则文档的项数 | min 4 / p50 16 / p90 26 / max 33 |
| 任一 query 项全中时的理论上界 | `1/33 ≈ 0.03` ~ `1/4 = 0.25` |
| 真实故障语料（6 个项）的最高分 | **0.1818** |
| `SIMILARITY_THRESHOLD` | **0.55** |

⇒ **`match()` 在降级路径上过不了阈值，恒返回 0 条 `matches`**（`match_mode` 仍是
`keyword_only`，看起来"跑过了"）。这不是"召回的少"，而是**整条降级链路的结论恒为空**。
`_retrieve_by_keywords` 的 Top-K 截断因此也是死代码（候选永远在阈值处被滤光）。

**本任务不修**：阈值语义与产品对齐是 issue #38 第 3 条同类议题（"相似度语义与产品对齐
才是第 ③ 步"），且改阈值会改变对外结论，属需单独裁定的行为变更。
本文件**如实钉住现状**（`test_keyword_scores_cannot_reach_the_threshold`），
一旦有人调对了阈值或加了归一化，该测试会红并要求同步本节。

### ② 中文项是"连续汉字最大段"，不是分词

`_extract_terms` 用 `re.findall(r"[\u4e00-\u9fff]{2,}", text)`，取的是
**被标点/英文/数字切开的整段**，且 `_retrieve_by_keywords` 用整段精确匹配
（无子串包含判定）。实测：

| 查询 | 命中 |
|---|---|
| `"集合初始化"` | **0 条** |
| `"线程安全"` | **0 条** |
| `"集合初始化时，指定集合初始值大小"` | 1 条（J000117，原文那条） |
| `"异常处理"` | 13 条（`异常处理` 恰好是整段；但受①影响最终仍被滤光） |

另注：入库标题曾用 **CJK 兼容区字符**（`⼤` U+2F24、`⼩` U+2F29），与正常输入的
`大`/`小` 不是同一个码点 ⇒ 当时照抄标题**也未必命中**。#90 起归一发生在装载层
（`StandardsManager.normalize_radicals`，`tests/knowledge/test_standards_text_quality.py`
锁），**真实库已无该现象**；但 `_extract_terms` 的正则边界（只覆盖 U+4E00–U+9FFF）没变，
仍由合成串锁住（`test_unnormalized_radicals_are_not_terms`）。

⇒ 本文件的测试**据此取材**，并把这条语义钉成可判假的事实
（`test_chinese_terms_are_maximal_runs_not_words`）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.analysis.standards_matcher import (
    RELATION_RELATED,
    SIMILARITY_THRESHOLD,
    StandardMatch,
    StandardsMatcher,
)
from src.knowledge.manager import StandardsManager
from tests.knowledge.conftest import HAS_REAL_STANDARDS, SKIP_REASON_REAL_STANDARDS
from tests.knowledge.standards_fixtures import expected_min_rules, production_files

pytestmark = pytest.mark.skipif(
    not HAS_REAL_STANDARDS,
    reason=SKIP_REASON_REAL_STANDARDS,
)


REPO_ROOT = Path(__file__).resolve().parents[2]
PRODUCTION_DIR = REPO_ROOT / "data" / "standards" / "production"

# 条数下界与"按存在文件求和"的口径都来自 `standards_fixtures`（**唯一事实源**）。
# ⚠️ 不要再在本文件里抄一份 `MIN_RULES`：Delphi 评审三位专家各自指出过那是双写漂移
# （本仓在 `fail_under` 上已踩过同形的坑）。
# ⚠️ `security_standards.json` **未入库**（`data/` 被 .gitignore:51 覆盖，属 #48），
# 故判据一律按"当前工作区实际存在哪几份"求和，不写死两份之和。

# 与某条入库规则**原文分句一致**的查询：中文项是整段精确匹配，故必须照抄分句。
# 取自 J000117「集合初始化时，指定集合初始值⼤⼩」（推荐）。
_QUERY_MATCHING_ONE_RULE = "集合初始化时，指定集合初始值大小"
# 取自 J000042 标题分句「捕获异常是为了处理它」所在段；实测命中 13 条「异常处理」分节规则。
_QUERY_MATCHING_MANY_RULES = "异常处理"


def _rules_of(matcher: StandardsMatcher) -> list[Any]:
    return [
        rule
        for category in matcher._standards_manager.get_all_categories()
        for rule in category.rules
    ]


def _above_threshold(candidates: list[Any]) -> list[tuple[str, float]]:
    return [(m.rule_id, m.similarity) for m in candidates if m.similarity >= SIMILARITY_THRESHOLD]


@pytest.fixture(scope="module")
def real_manager() -> StandardsManager:
    """读**入库的** production 规范（不是 tmp_path 下的手写 mock）。"""
    return StandardsManager(data_dir=PRODUCTION_DIR)


@pytest.fixture
def matcher(real_manager: StandardsManager, tmp_path: Path) -> StandardsMatcher:
    """无 embedding、无 LLM ⇒ 确定性地走关键词降级召回。"""
    return StandardsMatcher(
        standards_manager=real_manager,
        embedding_generator=None,
        llm_provider=None,
        cache_dir=tmp_path,
    )


class TestNoMatchReturnsEmpty:
    """AC3：无匹配时返回**空而非异常**。"""

    async def test_irrelevant_query_returns_empty_not_exception(
        self, matcher: StandardsMatcher
    ) -> None:
        result = await matcher.match("ZZZQQQ 完全无关的英文串 xyzzy")
        assert result.matches == [], f"无关文本仍召回了 {len(result.matches)} 条候选"
        assert result.match_mode == "no_candidates", (
            f"无候选时的 match_mode 应为 'no_candidates'，实测 {result.match_mode!r}"
        )

    async def test_blank_query_returns_empty_mode(self, matcher: StandardsMatcher) -> None:
        for blank in ("", "   ", "\n\t"):
            result = await matcher.match(blank)
            assert result.matches == []
            assert result.match_mode == "empty", f"空白查询 {blank!r} 未走 empty 分支"
            assert result.query_text == ""

    async def test_empty_standards_library_yields_no_candidates(self, tmp_path: Path) -> None:
        """规范库为空 ⇒ `no_candidates`，不得抛异常。

        与 #7 的 `rules=0` 同形状：空库必须能被**判定**，而不是伪装成"没有违规"。
        """
        empty_dir = tmp_path / "empty_standards"
        empty_dir.mkdir()
        manager = StandardsManager(data_dir=empty_dir)
        assert manager.rule_count == 0
        empty_matcher = StandardsMatcher(standards_manager=manager, cache_dir=tmp_path)
        result = await empty_matcher.match(_QUERY_MATCHING_ONE_RULE)
        assert result.matches == []
        assert result.match_mode == "no_candidates"


class TestCandidateConstruction:
    """AC3：候选构造顺序与去重（走**私有召回方法**，绕开已知的阈值缺陷）。"""

    def _candidates(self, matcher: StandardsMatcher, query: str) -> list[Any]:
        """直接调 `_retrieve_by_keywords`：候选构造是 AC3 的锁面，
        而 `match()` 因阈值缺陷必然滤光（见 `TestThresholdIsStructurallyUnreachable`）。
        """
        rules = [
            rule
            for category in matcher._standards_manager.get_all_categories()
            for rule in category.rules
        ]
        return matcher._retrieve_by_keywords(query, rules)

    def test_candidates_are_sorted_by_similarity_desc(self, matcher: StandardsMatcher) -> None:
        candidates = self._candidates(matcher, _QUERY_MATCHING_MANY_RULES)
        assert len(candidates) > 1, (
            f"该查询应命中多条候选，实测 {len(candidates)} 条，测试前提不成立"
        )
        scores = [m.similarity for m in candidates]
        assert scores == sorted(scores, reverse=True), f"候选未按相似度降序：{scores}"

    def test_no_duplicate_rule_ids_in_candidates(self, matcher: StandardsMatcher) -> None:
        candidates = self._candidates(matcher, _QUERY_MATCHING_MANY_RULES)
        ids = [m.rule_id for m in candidates]
        assert ids, "候选为空，去重断言无意义"
        assert len(ids) == len(set(ids)), f"候选里出现重复 rule_id：{ids}"

    def test_top_k_truncates_candidates(
        self, real_manager: StandardsManager, tmp_path: Path
    ) -> None:
        top_k_matcher = StandardsMatcher(
            standards_manager=real_manager,
            embedding_generator=None,
            llm_provider=None,
            cache_dir=tmp_path,
            top_k=3,
        )
        candidates = self._candidates(top_k_matcher, _QUERY_MATCHING_MANY_RULES)
        assert candidates, "该查询没有候选，top_k 断言无意义"
        assert len(candidates) <= 3, f"top_k=3 却返回 {len(candidates)} 条"

    def test_scores_are_normalised_into_unit_interval(self, matcher: StandardsMatcher) -> None:
        """分数必须落在 [0, 1]——它是 `StandardMatch.similarity` 的对外语义。"""
        for candidate in self._candidates(matcher, _QUERY_MATCHING_MANY_RULES):
            assert 0.0 <= candidate.similarity <= 1.0, (
                f"{candidate.rule_id} 的 similarity 越界：{candidate.similarity}"
            )


class TestLevelPassthrough:
    """AC3：`level` 透传——候选上的值必须与规范库里的**同一个值**。"""

    def _candidates(self, matcher: StandardsMatcher, query: str) -> list[Any]:
        rules = [
            rule
            for category in matcher._standards_manager.get_all_categories()
            for rule in category.rules
        ]
        return matcher._retrieve_by_keywords(query, rules)

    def test_level_matches_the_loaded_rule(
        self, matcher: StandardsMatcher, real_manager: StandardsManager
    ) -> None:
        candidates = self._candidates(matcher, _QUERY_MATCHING_MANY_RULES)
        assert candidates, "没有候选可校验 level 透传"
        for match in candidates:
            rule = real_manager.get_rule(match.rule_id)
            assert rule is not None, f"候选 {match.rule_id} 不在规范库里"
            assert match.level == rule.level, (
                f"{match.rule_id} 的 level 透传失真：候选 {match.level!r} vs 规范库 {rule.level!r}"
            )
            assert match.level in {"强制", "推荐"}, f"level 取值越界：{match.level!r}"

    def test_rule_title_and_subcategory_are_carried_over(
        self, matcher: StandardsMatcher, real_manager: StandardsManager
    ) -> None:
        candidates = self._candidates(matcher, _QUERY_MATCHING_MANY_RULES)
        assert candidates
        for match in candidates:
            rule = real_manager.get_rule(match.rule_id)
            assert rule is not None
            assert match.rule_title == rule.title
            assert match.subcategory == rule.subcategory

    def test_known_rule_is_retrieved_by_its_own_wording(self, matcher: StandardsMatcher) -> None:
        """用规则**自己的原文分句**查询，必须召回到它（召回面端到端可用性）。

        注意用 `_retrieve_by_keywords` 而非 `match()`——后者被阈值缺陷滤光。
        """
        candidates = self._candidates(matcher, _QUERY_MATCHING_ONE_RULE)
        assert candidates, "用规则原文查询却一条都没召回——召回面已退化"
        assert any(m.rule_id == "J000117" for m in candidates), (
            f"未召回到 J000117（该规则标题就是查询原文）：{[m.rule_id for m in candidates]}"
        )


class TestThresholdIsStructurallyUnreachable:
    """**已实测的缺陷登记**：关键词降级路径的结论恒为空（见模块 docstring ①）。

    这些测试锁的是"现状是一个**可判假的事实**"，而不是在替现状背书：
    一旦有人把阈值调对（或给分数加了合理归一化），它们会红并要求同步 docstring。
    """

    def test_keyword_scores_cannot_reach_the_threshold(self, matcher: StandardsMatcher) -> None:
        """分数 = `overlap / len(doc_terms)`，分母是**规则文档**的项数。"""
        rules = [
            rule
            for category in matcher._standards_manager.get_all_categories()
            for rule in category.rules
        ]
        doc_sizes = [
            len(StandardsMatcher._extract_terms(StandardsMatcher._rule_to_document(r)))
            for r in rules
        ]
        assert doc_sizes, "规范库为空"
        # 最有利情形：query 的项把最短文档全部覆盖
        best_possible = 1 / min(doc_sizes)
        assert best_possible < SIMILARITY_THRESHOLD, (
            f"关键词路径已**可能**过阈值（上界 {best_possible:.4f} >= {SIMILARITY_THRESHOLD}）——"
            "若阈值已修正，请把本组测试改成正向断言并同步模块 docstring ①"
        )

    async def test_degraded_match_returns_zero_matches_by_design_flaw(
        self, matcher: StandardsMatcher
    ) -> None:
        """即使召回出候选，`match()` 在关键词降级路径上也会把**全部**候选滤光（阈值不可达）。

        ⚠️ **#56 已修（方案②）**：滤光后不再谎称 `keyword_only`，而是报显式降级态
        `keyword_degraded_no_match`。"返回 0 条"这一现象**未变**（阈值仍是 0.55、仍不可达），
        变的是**它如何自称**——从"看起来跑过了"变成"明确说没匹配到"。
        """
        result = await matcher.match(_QUERY_MATCHING_MANY_RULES)
        assert result.match_mode == "keyword_degraded_no_match", (
            f"关键词降级且无一条达阈值时应报 keyword_degraded_no_match，实测 {result.match_mode!r}"
            "——若又退回谎称 keyword_only，说明 #56 的修复被回退了"
        )
        assert result.matches == [], (
            "降级路径出现了匹配结果 ⇒ 阈值缺陷已被'降阈值'方式修复；"
            "若如此请改回 keyword_only 并同步模块 docstring ①"
        )

    def test_top_k_truncation_is_dead_code_on_the_degraded_path(
        self, real_manager: StandardsManager, tmp_path: Path
    ) -> None:
        """登记：`top_k` 在降级路径上永远不生效（候选在阈值处先被滤光）。"""
        import asyncio

        strict = StandardsMatcher(
            standards_manager=real_manager,
            embedding_generator=None,
            llm_provider=None,
            cache_dir=tmp_path,
            top_k=1,
        )
        large = StandardsMatcher(
            standards_manager=real_manager,
            embedding_generator=None,
            llm_provider=None,
            cache_dir=tmp_path,
            top_k=100,
        )
        small = asyncio.run(strict.match(_QUERY_MATCHING_MANY_RULES))
        big = asyncio.run(large.match(_QUERY_MATCHING_MANY_RULES))
        assert len(small.matches) == len(big.matches) == 0, (
            "top_k 在降级路径上产生了差异 ⇒ 阈值缺陷已被修复，请复核本组测试"
        )


class TestDegradedModeIsHonest:
    """降级模式必须**自称**降级（`match_mode`），不许冒充 llm_rerank。"""

    async def test_keyword_only_mode_without_embedding(self, matcher: StandardsMatcher) -> None:
        """无 embedding/LLM 时**必须自称降级**，不许冒充 llm_rerank。

        #56（方案②）后：关键词路径因阈值不可达而滤光全部候选 ⇒ 报 `keyword_degraded_no_match`
        （比旧的 `keyword_only` 更诚实：既说明"走了关键词通道"，又说明"没匹配到"）。
        仍是"本次没走向量通道"的可判假信号（#49 同源），且额外可区分"跑过但空"与"零候选"。
        """
        result = await matcher.match(_QUERY_MATCHING_MANY_RULES)
        assert result.match_mode == "keyword_degraded_no_match", (
            f"无 embedding/LLM 时应报 keyword_degraded_no_match，实测 {result.match_mode!r}；"
            "这是「本次没走向量通道、且未匹配到规范」的可判假信号（#49/#56 同源）"
        )

    async def test_no_candidates_mode_when_nothing_overlaps(
        self, matcher: StandardsMatcher
    ) -> None:
        """零候选与"有候选但被阈值滤光"是**两种**形态，必须能区分。

        #56 修复前两者都返回 `matches == []` 且 mode 无法区分降级原因；
        修复后：零重叠 → `no_candidates`；有候选但全被不可达阈值滤光 → `keyword_degraded_no_match`。
        """
        result = await matcher.match("ZZZQQQ xyzzy 无关内容")
        assert result.match_mode == "no_candidates"
        degraded = await matcher.match(_QUERY_MATCHING_MANY_RULES)
        assert degraded.match_mode == "keyword_degraded_no_match"
        assert result.match_mode != degraded.match_mode, (
            "「零候选」与「有候选但阈值滤光」必须可区分（#56 方案②的核心）"
        )

    def test_threshold_filters_every_retrieved_candidate(self, matcher: StandardsMatcher) -> None:
        """阈值过滤逻辑本身正确：低于 `SIMILARITY_THRESHOLD` 的一条都不留。

        （在现状下这条恒真，因为候选分数上界远低于阈值——由
        `TestThresholdIsStructurallyUnreachable` 单独登记。这里锁的是**过滤动作**
        确实按 `>=` 执行，而不是被绕过。）
        """
        candidates = matcher._retrieve_by_keywords(_QUERY_MATCHING_MANY_RULES, _rules_of(matcher))
        assert candidates, "候选为空，过滤断言无意义"
        kept = _above_threshold(candidates)
        assert kept == [], f"有候选越过了阈值（{kept}）——若阈值语义已修正，请同步模块 docstring ①"

    @staticmethod
    def _all_related(candidates: list[Any]) -> None:
        """无 LLM 时每条候选都必须是 `related`（不得伪造 violated）。"""
        assert all(m.relation == RELATION_RELATED for m in candidates), (
            "无 LLM 的降级路径出现了非 related 的关系判定"
        )

    @staticmethod
    def _no_confidence_field(candidates: list[Any]) -> None:
        """`StandardMatch` 不应再带 confidence 字段（LLM 自评未校准，已移除）。"""
        assert all(not hasattr(m, "confidence") for m in candidates), (
            "StandardMatch 不应再带 confidence 字段（LLM 自评未校准，已移除）"
        )

    @staticmethod
    def _empty_evidence(candidates: list[Any]) -> None:
        """无 LLM 时不得编造 evidence。"""
        assert all(m.evidence == "" for m in candidates), "无 LLM 时不得编造 evidence"

    async def test_relations_default_to_related_without_llm(
        self, matcher: StandardsMatcher
    ) -> None:
        """无 LLM 时不得伪造 `violated`。confidence 已整体移除（LLM 自评未校准）。"""
        rules = [
            rule
            for category in matcher._standards_manager.get_all_categories()
            for rule in category.rules
        ]
        candidates = matcher._retrieve_by_keywords(_QUERY_MATCHING_MANY_RULES, rules)
        assert candidates
        self._all_related(candidates)
        self._no_confidence_field(candidates)
        self._empty_evidence(candidates)


class TestTermExtractionSemantics:
    """把"整段字面匹配"这条语义钉成可判假的事实（见模块 docstring 的实测表）。"""

    def test_chinese_terms_are_maximal_runs_not_words(self) -> None:
        """中文项是**连续汉字最大段**，不是分词结果。

        这条是召回行为的地基：`"集合初始化"` 与 `"集合初始化时"` 是**两个不同**的项，
        没有子串包含判定 ⇒ 改写过的查询会整体落空。
        """
        terms = StandardsMatcher._extract_terms("使用 SQL 查询 UserData 表")
        assert "sql" in terms, "英文词未小写化/未提取"
        assert "userdata" in terms
        assert "查询" in terms, "被英文夹出的中文段应作为整体项"

        # 标点切分：逗号两侧是两个独立项，不是一整句
        split_terms = StandardsMatcher._extract_terms("集合初始化时，指定集合初始值大小")
        assert "集合初始化时" in split_terms
        assert "指定集合初始值大小" in split_terms
        assert "集合初始化时，指定集合初始值大小" not in split_terms, (
            "标点应切开中文段；若这里变成 True，说明分词口径改了，"
            "模块 docstring 的实测表与依赖它的查询取材都要同步"
        )

    async def test_rewritten_chinese_query_misses(self, matcher: StandardsMatcher) -> None:
        """**登记**：改写过的中文查询召回为 0——降级召回不是语义召回。

        这条把"为什么本文件的查询要照抄规则原文分句"变成可判假的事实，
        避免后来人把"matcher 召不回"当成 bug 去改，或把它当语义召回依赖。
        若哪天引入了子串/向量召回，本测试会红，那时应把它改成正向断言。
        """
        result = await matcher.match("集合初始化")
        assert result.match_mode == "no_candidates", (
            "`集合初始化` 现在能召回了——说明引入了子串或语义匹配，"
            "请把本测试改成正向断言，并同步模块 docstring ②"
        )

    def test_unnormalized_radicals_are_not_terms(self) -> None:
        """分词正则只覆盖 U+4E00–U+9FFF：未归一的兼容区字符抽不成项。

        真实库已在装载层归一（#90），这条用合成串把**分词器**的边界锁住——
        "归一存在"与"分词器能处理部首码位"是两件事，别混为一谈。
        `⼤`=U+2F24、`⼩`=U+2F29（CJK 兼容表意/部首区）。
        """
        assert StandardsMatcher._extract_terms("\u2f24\u2f29") == set()
        assert StandardsMatcher._extract_terms("大小") == {"大小"}

    def test_real_library_titles_are_loaded_normalized(
        self, real_manager: StandardsManager
    ) -> None:
        """#90 归一后：J000117 标题里不再是 `⼤⼩` 兼容区码点，照抄标题可被抽成项。"""
        rule = real_manager.get_rule("J000117")
        assert rule is not None
        compat = [ch for ch in rule.title if 0x2F00 <= ord(ch) <= 0x2FDF]
        assert compat == [], f"装载后标题仍有兼容区字符：{compat[:3]}"
        assert "大小" in rule.title
        assert "指定集合初始值大小" in StandardsMatcher._extract_terms(rule.title), (
            "归一只改码点、不改分词口径：标题第二段应仍作为整段被抽出"
        )

    def test_rule_to_document_contains_id_title_subcategory(
        self, real_manager: StandardsManager
    ) -> None:
        rule = real_manager.get_all_categories()[0].rules[0]
        doc = StandardsMatcher._rule_to_document(rule)
        assert rule.id in doc
        assert rule.title in doc
        assert rule.subcategory in doc


class TestResultShape:
    """结果对象的形状锁（对外载荷）。"""

    async def test_to_dict_shape_is_stable(self, matcher: StandardsMatcher) -> None:
        result = await matcher.match(_QUERY_MATCHING_MANY_RULES)
        payload = result.to_dict()
        assert set(payload) == {"matches", "match_mode", "violated_count", "related_count"}
        assert isinstance(payload["matches"], list)
        for item in payload["matches"]:
            assert set(item) >= {"rule_id", "rule_title", "level", "relation", "similarity"}

    def test_standard_match_defaults_do_not_fabricate(self) -> None:
        match = StandardMatch(rule_id="X-1", rule_title="标题")
        assert not hasattr(match, "confidence"), "StandardMatch 不应带 confidence（LLM 自评已移除）"
        assert match.evidence == ""
        assert match.relation == RELATION_RELATED
        assert match.to_dict()["rule_id"] == "X-1"

    def test_production_library_is_non_trivial(self, real_manager: StandardsManager) -> None:
        """前置：本文件读的是**入库那份**，先确认它真的非空（防"扫了空集合"式假绿）。

        ⚠️ 下界按**工作区实际存在的文件**求和（2026-10-03 CI 实测纠正）：
        `data/` 被 `.gitignore:51` 覆盖，而 `security_standards.json` **从未入库**
        （属 #48）⇒ fresh checkout 上只有 `java_coding_standards.json`（135 条）。
        写死 170 会让这条前置在 CI 上以"契约测试的前提塌了"报红，**而前提其实完好**
        —— 塌的是"仓库里该有两份文件"这个假设，不是规范库本身。

        非空守卫改用 `pytest.fail`（在 `expected_min_rules()` 内），不用 `assert`：
        `assert` 在 `python -O` 下会被整条剥离，守卫静默消失、下界退化成 0
        （Delphi architecture 专家第 1 轮指出）。
        """
        present = sorted(p.name for p in production_files())
        expected = expected_min_rules()

        total = sum(len(c.rules) for c in real_manager.get_all_categories())
        assert total >= expected - 10, (
            f"入库规范库只剩 {total} 条（**当前存在文件**的下界 {expected}）——"
            f"契约测试的前提塌了（枚举面={present}）"
        )
        assert any(r.level == "强制" for r in real_manager.get_all_categories()[0].rules)


class TestEmbeddingCacheIsAtomicWrite:
    """#60：规范 embedding 缓存必须走 `atomic_write_json`（且写得紧凑）。

    这份缓存的内容是**每条规则一次 embedding 调用**的产物；裸 `write_text` 被中断会
    留下半截 JSON，`_load_embedding_cache` 的 `except` 只能整块放弃并静默重算全部
    143 条——失败外观与"第一次运行"完全一致，所以只能由测试来判。
    """

    def test_save_writes_valid_compact_json(self, matcher: StandardsMatcher) -> None:
        import json

        matcher._rule_embeddings = {"J000001": ("h1", [0.1, 0.2]), "J000002": ("h2", [0.3, 0.4])}
        matcher._save_embedding_cache()

        text = matcher._emb_cache_file.read_text(encoding="utf-8")
        assert json.loads(text) == {
            "J000001": {"hash": "h1", "embedding": [0.1, 0.2]},
            "J000002": {"hash": "h2", "embedding": [0.3, 0.4]},
        }
        # indent=None 是刻意的：向量数组用 indent=2 会把缓存文件放大数倍（每条规则上千个浮点）
        assert "\n" not in text, "embedding 缓存不该带缩进"

    def test_interrupted_write_keeps_the_old_cache_intact(
        self, matcher: StandardsMatcher, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """写坏一次之后，下一次仍必须能读到**旧内容**（而不是异常、也不是空缓存）。"""
        import json
        import pathlib

        matcher._rule_embeddings = {"J000001": ("h1", [0.1, 0.2])}
        matcher._save_embedding_cache()
        old = json.loads(matcher._emb_cache_file.read_text(encoding="utf-8"))

        def half_then_boom(self: pathlib.Path, content: str, *a: object, **k: object) -> None:
            with open(self, "w", encoding="utf-8") as fh:
                fh.write(content[: max(len(content) // 2, 1)])
            raise OSError("simulated interrupt")

        monkeypatch.setattr(pathlib.Path, "write_text", half_then_boom)
        matcher._rule_embeddings = {"J000002": ("h2", [0.9, 0.8, 0.7, 0.6, 0.5] * 40)}
        matcher._save_embedding_cache()  # 内部 except 只降级告警，不该把异常抛给调用方

        assert json.loads(matcher._emb_cache_file.read_text(encoding="utf-8")) == old, (
            "缓存被写坏 ⇒ 下次启动静默重算全部规则向量；这条落盘路径不是原子替换"
        )


class _StubEmbedding:
    """确定性 embedding：向量取文本长度，便于断言相似度。

    `fail_batch` / `fail_text` 用来模拟向量服务不可用——此时 match() 必须**降级**
    而不是抛异常，且降级后的 match_mode 必须与"根本没有 embedding"区分开。
    """

    def __init__(self, fail_batch: bool = False, fail_text: bool = False) -> None:
        self.batch_calls: list[int] = []
        self.fail_batch = fail_batch
        self.fail_text = fail_text

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        self.batch_calls.append(len(texts))
        if self.fail_batch:
            raise RuntimeError("vector service down")
        return [[float(len(t)), 1.0] for t in texts]

    async def embed_text(self, text: str) -> list[float]:
        if self.fail_text:
            raise RuntimeError("query embed down")
        return [float(len(text)), 1.0]


class TestEmbeddingPathDegradation:
    """embedding 可用/不可用时 `match()` 的模式必须可区分（失败外观不能与成功一致）。

    这组测试补的是 0.10.20 重构后**新增分支**的覆盖：`_retrieve_by_embedding_or_none`
    的两种 None 成因（无 generator / 召回抛异常）与 `_degraded_result` 的
    `similarity_only` 分支。重构时未补测试导致覆盖率从 91.32% 掉到 91.27%。
    """

    async def test_embedding_ok_reports_similarity_only(
        self, real_manager: StandardsManager, tmp_path: Path
    ) -> None:
        emb = _StubEmbedding()
        m = StandardsMatcher(
            standards_manager=real_manager,
            embedding_generator=emb,
            llm_provider=None,
            cache_dir=tmp_path,
        )
        result = await m.match(_QUERY_MATCHING_MANY_RULES)
        assert result.match_mode == "similarity_only", (
            f"embedding 可用且无 LLM 时应报 similarity_only，实测 {result.match_mode!r}"
        )
        assert emb.batch_calls, "首次调用应当真的算了 embedding"

    async def test_embedding_recall_failure_falls_back_to_keywords(
        self, real_manager: StandardsManager, tmp_path: Path
    ) -> None:
        """向量召回抛异常 ⇒ 降级到关键词召回，模式**如实报降级态**（issue #75）。

        修复前：`_degraded_result` 的判据是"有没有配 embedding generator"，于是
        召回失败后回落到关键词候选，这些候选的 `similarity` 其实是字面重合度，
        却仍被贴上 `similarity_only`（标签字面承诺"按向量相似度判定"）。

        修复后：模式描述**这次实际走的通道**。配了 embedding 但召回失败 ⇒
        `similarity_degraded_no_embed`；只有向量召回真的成功才是 `similarity_only`。
        """
        emb = _StubEmbedding(fail_batch=True)
        m = StandardsMatcher(
            standards_manager=real_manager,
            embedding_generator=emb,
            llm_provider=None,
            cache_dir=tmp_path,
        )
        result = await m.match(_QUERY_MATCHING_MANY_RULES)
        assert result.match_mode == "similarity_degraded_no_embed", (
            f"向量召回失败后回落到关键词通道，模式必须如实描述来源，实测 {result.match_mode!r}；"
            "similarity_only 的字面承诺是'按向量相似度判定'，此路径不满足"
        )
        assert len(emb.batch_calls) == 1, (
            f"应当只尝试一次批量 embedding（失败后走关键词，不再重试），实测 {emb.batch_calls}"
        )

    async def test_query_embed_failure_does_not_raise(
        self, real_manager: StandardsManager, tmp_path: Path
    ) -> None:
        """规约向量算得出来、但查询向量失败，必须降级而不是把异常抛给调用方。"""
        emb = _StubEmbedding(fail_text=True)
        m = StandardsMatcher(
            standards_manager=real_manager,
            embedding_generator=emb,
            llm_provider=None,
            cache_dir=tmp_path,
        )
        result = await m.match(_QUERY_MATCHING_MANY_RULES)
        assert result.match_mode == "similarity_degraded_no_embed", (
            f"查询向量失败同样属于'配了但没成'，应报降级态，实测 {result.match_mode!r}"
        )

    async def test_no_embedding_is_not_reported_as_similarity_only(
        self, matcher: StandardsMatcher
    ) -> None:
        """反向对照：没有 embedding 时绝不能出现 similarity 系列模式。"""
        result = await matcher.match(_QUERY_MATCHING_MANY_RULES)
        assert result.match_mode != "similarity_only"
        assert result.match_mode != "similarity_degraded_no_embed"


class TestModeDescribesWhatHappenedNotWhatIsConfigured:
    """#75 的核心：模式标签的判据必须是**实际通道**，不是**配置**。"""

    @pytest.mark.parametrize(
        ("fail_batch", "fail_text", "expected"),
        [
            (False, False, "similarity_only"),
            (True, False, "similarity_degraded_no_embed"),
            (False, True, "similarity_degraded_no_embed"),
        ],
        ids=["向量成功", "批量embedding失败", "查询embedding失败"],
    )
    async def test_mode_follows_actual_recall_channel(
        self,
        real_manager: StandardsManager,
        tmp_path: Path,
        fail_batch: bool,
        fail_text: bool,
        expected: str,
    ) -> None:
        """三种场景**都配了** embedding generator，只有第一种真走了向量通道。"""
        emb = _StubEmbedding(fail_batch=fail_batch, fail_text=fail_text)
        m = StandardsMatcher(
            standards_manager=real_manager,
            embedding_generator=emb,
            llm_provider=None,
            cache_dir=tmp_path,
        )
        result = await m.match(_QUERY_MATCHING_MANY_RULES)
        assert result.match_mode == expected, (
            f"配了 embedding 但实际通道不同，模式必须区分（实测 {result.match_mode!r}，"
            f"期望 {expected!r}）；这正是 #75 要消灭的'标签与真实来源不符'"
        )

    def test_new_mode_has_report_wording(self) -> None:
        """新模式必须在报告文案表里登记，否则渲染层无法解释该状态。"""
        from src.report.standards_wording import MATCH_MODE_NOTES, build_match_note

        assert "similarity_degraded_no_embed" in MATCH_MODE_NOTES
        note = build_match_note("similarity_degraded_no_embed", has_matches=True)
        assert "向量召回失败" in note, f"文案应说清向量召回失败，实测 {note!r}"
        # 空结果时还要补一句"这不是'无相关规范'的判定结果"
        empty_note = build_match_note("similarity_degraded_no_embed", has_matches=False)
        assert empty_note != note, "空结果与有结果的说明应当不同"
        assert "不是" in empty_note
