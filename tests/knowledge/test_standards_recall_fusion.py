"""#88：规范召回必须有词面通道——纯全局稠密 Top-K 会把整族对口条款挤出去。

真实单（并发覆盖导致折扣缓存丢失）的实测：J000020（并发修改同一记录需加锁，强制级）
余弦排 **563/1036**，同族 J000018/19/22 分别排 48/113/24，Top-8 一条都进不来 ——
LLM 精排拿不到候选就不可能选中它。根因是 1036 条规范的余弦被压在 0.8676~0.8946 的窄带
里 + 全局截断，不是文本质量（清洗完整条款只换来 0.001 相似度 / 8 个名次）。

实现口径：稠密 Top-K ∪ 词面 BM25 Top-K，RRF 融合（只吃名次，因为余弦与 BM25 量纲
不可比），去重后封顶 2×top_k 送 LLM 精排。

本文件的锁面：
1. 稠密 Top-K 仍会把目标条款挡在门外（复现 #88 的机制，防"修好了"与"根本没用例"同形）；
2. 词面通道靠 IDF 排掉「使用/数据」这类噪声二字组，把同族条款排上来；
3. 融合后候选去重、封顶，且 `similarity` 仍是真实余弦（不许 BM25 分冒充"相似度"）；
4. LLM 精排真的能看到被词面救回的条款；
5. 关键词降级路径不受影响（阈值语义与自称方式仍由 #56/#75 锁定）。

合成库只用于**机制复现**：真实库里 J000020 排 563，这里用 40 条高相似度诱饵把它压到
第 41 名以后即可证明"稠密 Top-8 够不着"，不依赖真实 embedding 调用。
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import pytest

from src.analysis.standards_matcher import (
    DEFAULT_TOP_K,
    MAX_RULES_FOR_LLM,
    RRF_K,
    SIMILARITY_THRESHOLD,
    StandardMatch,
    StandardsMatcher,
)
from src.knowledge.manager import StandardsManager
from tests.knowledge.conftest import HAS_REAL_STANDARDS, SKIP_REASON_REAL_STANDARDS

pytestmark = pytest.mark.skipif(
    not HAS_REAL_STANDARDS,
    reason=SKIP_REASON_REAL_STANDARDS,
)


if TYPE_CHECKING:
    from src.embedding.generator import EmbeddingGenerator

REPO_ROOT = Path(__file__).resolve().parents[2]
PRODUCTION_DIR = REPO_ROOT / "data" / "standards" / "production"

DECOY_COUNT = 40
DECOY_COSINE = 0.99
TAIL_COSINE = 0.50

#: (标题, 余弦) —— 余弦取自 issue #88 的实测表（真实查询对这几条的相似度）
FAMILY: dict[str, tuple[str, float]] = {
    "J000018": ("高并发时，同步调用应该去考量锁的性能损耗", 0.8477),
    "J000019": ("对多个资源、数据库表、对象同时加锁时，需要保持一致的加锁顺序", 0.8280),
    "J000020": (
        "并发修改同一记录时，避免更新丢失，需要加锁。要么在应用层加锁，要么在缓存加锁",
        0.7681,
    ),
    "J000022": ("使用Lock类加锁时，必须确保锁范围内的所有代码都受到保护", 0.8557),
}

#: 取自 #88 的查询词汇形态（并发覆盖 / 读改写未加锁 / 更新丢失），不含真实单号与客户信息
OTC_QUERY = (
    "折扣缓存并发覆盖导致订单一次性费用不展示\n"
    "多个线程并发对同一个缓存 key 执行读缓存-合并-DEL-SADD，"
    "后执行 DEL 的线程删掉先执行线程刚写入的条目，更新丢失\n"
    "缓存读改写未加锁，也没有使用原子替换或 Lua 脚本，存在竞态窗口"
)


def _rule(rule_id: str, subcategory: str, title: str, content: str, level: str) -> dict[str, Any]:
    return {
        "id": rule_id,
        "subcategory": subcategory,
        "title": title,
        "content": content,
        "level": level,
        "code": "",
    }


def _synthetic_rules() -> list[dict[str, Any]]:
    rules: list[dict[str, Any]] = []
    for i in range(DECOY_COUNT):
        # 诱饵刻意不提「并发 / 加锁 / 更新丢失」，只共享「缓存」这类通用词
        rules.append(
            _rule(
                f"DECOY-{i:03d}",
                "缓存配置",
                f"Redis连接池参数{i}的取值建议",
                "连接池大小、超时与重试次数的默认值说明。",
                "推荐",
            )
        )
    for rule_id, (title, _) in FAMILY.items():
        rules.append(
            _rule(rule_id, "并发处理", title, "并发场景下的加锁与更新一致性要求。", "强制")
        )
    for i in range(5):
        rules.append(
            _rule(f"TAIL-{i:03d}", "日志", f"日志字段{i}的命名", "日志级别与字段含义。", "推荐")
        )
    return rules


def _write_library(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    payload = {
        "category": "java_coding",
        "name": "Java编码规范",
        "description": "合成库（#88 召回融合判据）",
        "rules": _synthetic_rules(),
    }
    (directory / "java_coding_standards.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return directory


class _RankedEmbedding:
    """按 rule_id 指定余弦的确定性 embedding：规则向量 [cos, √(1-cos²)]，查询 [1, 0]。

    `_rule_to_document()` 以 `rule.id` 开头，故能从文本还原每条规则要返回的余弦。
    """

    def __init__(self, cosines: dict[str, float]) -> None:
        self._cosines = cosines
        self.batch_calls: list[int] = []

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        self.batch_calls.append(len(texts))
        vectors: list[list[float]] = []
        for text in texts:
            rule_id = text.split()[0]
            cos = self._cosines.get(rule_id, TAIL_COSINE)
            vectors.append([cos, math.sqrt(max(0.0, 1.0 - cos * cos))])
        return vectors

    async def embed_text(self, text: str) -> list[float]:
        return [1.0, 0.0]


class _SpyLlm:
    """捕获精排 prompt；默认返回空判定数组（合法的"全部无关"响应）。"""

    def __init__(self, response: str = "[]") -> None:
        self.response = response
        self.prompts: list[str] = []

    async def generate(self, *, system: str, user: str) -> str:
        self.prompts.append(user)
        return self.response


def _cosines() -> dict[str, float]:
    cosines = {f"DECOY-{i:03d}": DECOY_COSINE for i in range(DECOY_COUNT)}
    cosines.update({f"TAIL-{i:03d}": TAIL_COSINE for i in range(5)})
    cosines.update({rule_id: cos for rule_id, (_, cos) in FAMILY.items()})
    return cosines


@pytest.fixture
def library_dir(tmp_path: Path) -> Path:
    return _write_library(tmp_path / "standards")


@pytest.fixture
def manager(library_dir: Path) -> StandardsManager:
    return StandardsManager(data_dir=library_dir)


@pytest.fixture
def matcher(manager: StandardsManager, tmp_path: Path) -> StandardsMatcher:
    return StandardsMatcher(
        standards_manager=manager,
        embedding_generator=cast("EmbeddingGenerator", _RankedEmbedding(_cosines())),
        llm_provider=None,
        cache_dir=tmp_path / "cache",
    )


def _rules_of(matcher: StandardsMatcher) -> list[Any]:
    return [
        rule
        for category in matcher._standards_manager.get_all_categories()
        for rule in category.rules
    ]


async def _dense_all(matcher: StandardsMatcher, query: str) -> list[Any]:
    return await matcher._retrieve_by_embedding(query, _rules_of(matcher))


class TestDenseOnlyMissesTheFamily:
    """复现 #88 的机制：目标条款在稠密通道里排在 Top-8 之外。"""

    async def test_family_is_outside_dense_top_k(self, matcher: StandardsMatcher) -> None:
        dense = await _dense_all(matcher, OTC_QUERY)
        ranks = {m.rule_id: rank for rank, m in enumerate(dense, 1)}
        for rule_id in FAMILY:
            assert ranks[rule_id] > DEFAULT_TOP_K, (
                f"{rule_id} 落在稠密 Top-{DEFAULT_TOP_K} 内（第 {ranks[rule_id]} 名）——"
                "本测试的前提塌了，无法证明词面通道救回了它"
            )

    async def test_j000020_is_ranked_by_its_measured_cosine(
        self, matcher: StandardsMatcher
    ) -> None:
        dense = await _dense_all(matcher, OTC_QUERY)
        match = next(m for m in dense if m.rule_id == "J000020")
        assert match.similarity == pytest.approx(0.7681)


class TestLexicalChannel:
    """词面通道：CJK 二字组 + BM25(IDF)。"""

    def test_tokens_are_cjk_bigrams_and_ascii_words(self) -> None:
        tokens = StandardsMatcher._lexical_tokens("并发修改同一记录 DEL Lua")
        assert {"并发", "修改", "同一", "一记", "记录"} <= tokens
        assert {"del", "lua"} <= tokens
        assert "并发修改同一记录" not in tokens, (
            "整段精确匹配是 _extract_terms 的口径，不是词面通道的"
        )

    def test_ubiquitous_bigrams_are_downweighted_by_idf(self, matcher: StandardsMatcher) -> None:
        """「缓存」在 40 条诱饵里都有，「并发 / 丢失」只在同族里——BM25 必须把后者排前。

        这条锁的是"为什么不用 Dice/重叠率"：等权重合度会被通用词淹没（实测 J000020 只排
        Dice 第 10），IDF 才是把稀有的对口术语顶上去的那一步。
        """
        ranked = matcher._rank_by_lexical(OTC_QUERY, _rules_of(matcher))
        assert set(ranked[: len(FAMILY)]) == set(FAMILY), (
            f"词面 Top{len(FAMILY)} 应是并发族，实测 {ranked[: len(FAMILY)]}"
        )

    def test_zero_score_rules_never_enter_candidates(self, matcher: StandardsMatcher) -> None:
        assert matcher._rank_by_lexical("ZZZQQQ xyzzy", _rules_of(matcher)) == []

    def test_real_library_ranks_j000020_first_for_the_reported_query(self, tmp_path: Path) -> None:
        """真实入库库 + #88 的查询形态：并发族必须整体进词面头部。

        这是回归判据：数据或分词口径被改动导致并发族掉出词面头部时，这里判红。

        2026-12-02 调整断言口径（原因见 #90/#88 评论）：此前要求 `J000020` **恰好排第 1**。
        在线规范库接入后（`java_online_coding_standards.json`），同一个条款以 `JAVA-0022`
        出现在新库里——标题与 J000020 几乎一致，且正文补全了"更新丢失"的完整说明段
        （旧 PDF 管道那份只剩一句"冲突概率<20% 用乐观锁"）。两库并存时它排第 1、J000020
        第 2，两个 id 指向**同一条规范**。把断言钉在单个 id 上，等于要求"同一条款的两份
        副本谁先谁后"，与 #88 真正要保证的事（并发族不被挤出头部）无关。

        现在断言（贴合词面通道的真实能力——它是 BM25 Top-K，不是全家桶）：
        ① 「更新丢失」这条规范的**至少一个载体**（J000020 或它的在线版 JAVA-0022）
           必须出现在词面头部；② 且必须比旧行为更靠前。#88 的现象是"召回到第 563 位
           等于没召回"，只要该条款稳定进头部，稠密+词面 RRF 融合后就能进候选池。
        """
        real_manager = StandardsManager(data_dir=PRODUCTION_DIR)
        real_matcher = StandardsMatcher(standards_manager=real_manager, cache_dir=tmp_path)
        rules = [rule for category in real_manager.get_all_categories() for rule in category.rules]
        ranked = real_matcher._rank_by_lexical(OTC_QUERY, rules)

        # 「并发修改同一记录需加锁」的两个载体：旧 PDF 库 J000020、在线库 JAVA-0022。
        # 两者是**同一条规范**的两份副本（JAVA-0022 是 J000020 的在线最新版，正文更完整）。
        carriers = {"J000020", "JAVA-0022"}
        head = set(ranked[:DEFAULT_TOP_K])
        hit = carriers & head
        assert hit, (
            f"『并发修改同一记录需加锁』的两种载体都没进词面 Top-{DEFAULT_TOP_K}"
            f"（#88 复发）：{ranked[:8]}"
        )
        # 至少一个载体排进前 3，保证 RRF 融合时拿到足够高的名次。
        assert any(ranked.index(cid) < 3 for cid in hit), (
            f"载体虽入选但名次靠后，RRF 融合可能仍被挤出：{ranked[:8]}"
        )
        # 收紧（Delphi 走查 AR-03）：上面"任一载体进前 3"在两个载体都在前 8 时，
        # 对内部次序不敏感——载体互换位置、甚至一个新条款插入把两个都往后挤一位，
        # 都能照样通过。这里补两条对**次序**有判别力的断言：
        # ① 在线版 JAVA-0022 是本条款的首选载体，必须排在旧版 J000020 之前
        #   （它正文更完整，BM25 得分应当更高；反了说明分词或权重被改坏）；
        # ② 该条款的最优载体必须是全库第 1 —— 这条查询形态里"更新丢失"是唯一强信号，
        #   任何其它条款排到它前面都意味着召回质量下降（#88 的原现象就是它排到 563）。
        assert "JAVA-0022" in head and "J000020" in head, (
            f"条文案的两份载体应**都在**词面头部（在线版优先）：{ranked[:8]}"
        )
        assert ranked.index("JAVA-0022") < ranked.index("J000020"), (
            f"在线版 JAVA-0022 应排在旧版 J000020 之前（正文更完整、BM25 更高）：{ranked[:8]}"
        )
        assert ranked[0] in carriers, (
            f"该查询形态的最优载体应为并发条款本身，实测首位是 {ranked[0]!r}：{ranked[:5]}"
        )


class TestFusion:
    """RRF 融合：去重、封顶、保留稠密余弦语义。"""

    async def test_rescued_family_reaches_the_candidate_pool(
        self, matcher: StandardsMatcher
    ) -> None:
        candidates, mode = await matcher._retrieve_candidates(OTC_QUERY)
        assert mode.value == "embedding"
        ids = [m.rule_id for m in candidates]
        for rule_id in FAMILY:
            assert rule_id in ids, f"{rule_id} 被词面通道救回后仍未进候选：{ids}"

    async def test_candidates_are_deduped_and_capped(self, matcher: StandardsMatcher) -> None:
        candidates, _ = await matcher._retrieve_candidates(OTC_QUERY)
        ids = [m.rule_id for m in candidates]
        assert len(ids) == len(set(ids)), f"融合后出现重复 rule_id：{ids}"
        assert len(ids) <= 2 * DEFAULT_TOP_K, f"候选未封顶 2×top_k：{len(ids)} 条"
        assert len(ids) <= MAX_RULES_FOR_LLM

    async def test_similarity_stays_the_dense_cosine(self, matcher: StandardsMatcher) -> None:
        """被词面救回的条款，`similarity` 必须仍是余弦——不许 BM25 分冒充"相似度"。"""
        candidates, _ = await matcher._retrieve_candidates(OTC_QUERY)
        by_id = {m.rule_id: m for m in candidates}
        assert by_id["J000020"].similarity == pytest.approx(0.7681)
        assert by_id["J000019"].similarity == pytest.approx(0.8280)

    def test_rrf_fuses_by_rank_not_by_raw_score(self) -> None:
        """构造一条稠密第 1、词面第 1 的规则与一条两通道都靠后的规则，名次必须可加。"""

        def _m(rule_id: str) -> StandardMatch:
            return StandardMatch(rule_id=rule_id, rule_title=rule_id)

        dense = [_m("A"), _m("B"), _m("C")]
        fused = StandardsMatcher._fuse_rrf(dense, ["C", "B", "A"], cap=10)
        assert [m.rule_id for m in fused] == ["A", "C", "B"], (
            f"A/B/C 在两条通道都满配时，前两名应再按名次加和排序，实测 {[m.rule_id for m in fused]}"
        )
        # 名次同权：A 稠密 1 + 词面 3 = C 稠密 3 + 词面 1，B 居中；平手按 rule_id 升序
        assert fused[0].rule_id == "A"

    async def test_no_lexical_overlap_keeps_the_dense_top_k(
        self, matcher: StandardsMatcher
    ) -> None:
        candidates, _ = await matcher._retrieve_candidates("ZZZQQQ xyzzy")
        assert len(candidates) == DEFAULT_TOP_K, (
            f"零词面重合时候选应等于稠密 Top-{DEFAULT_TOP_K}，实测 {len(candidates)}"
        )

    def test_rrf_constant_is_the_documented_one(self) -> None:
        assert RRF_K == 60


class TestLlmRerankSeesTheRescuedRule:
    """#88 的验收点：被救回的条款真的进了精排 prompt，并能被判为 violated。"""

    async def test_prompt_contains_the_rescued_rule(
        self, manager: StandardsManager, tmp_path: Path
    ) -> None:
        llm = _SpyLlm()
        matcher = StandardsMatcher(
            standards_manager=manager,
            embedding_generator=cast("EmbeddingGenerator", _RankedEmbedding(_cosines())),
            llm_provider=llm,
            cache_dir=tmp_path / "cache",
        )
        candidates, _ = await matcher._retrieve_candidates(OTC_QUERY)
        await matcher.match(OTC_QUERY)
        assert llm.prompts, "LLM 精排没有被调用"
        prompt = llm.prompts[0]
        for rule_id in FAMILY:
            assert rule_id in prompt, f"{rule_id} 进了候选却没进精排 prompt"
        assert prompt.count("### 候选") == min(len(candidates), MAX_RULES_FOR_LLM)

    async def test_mandatory_rule_can_be_judged_violated(
        self, manager: StandardsManager, tmp_path: Path
    ) -> None:
        llm = _SpyLlm(
            '[{"rule_id": "J000020", "relation": "violated", '
            '"evidence": "缓存读改写未加锁导致更新丢失"}]'
        )
        matcher = StandardsMatcher(
            standards_manager=manager,
            embedding_generator=cast("EmbeddingGenerator", _RankedEmbedding(_cosines())),
            llm_provider=llm,
            cache_dir=tmp_path / "cache",
        )
        result = await matcher.match(OTC_QUERY)
        assert [m.rule_id for m in result.violated] == ["J000020"]
        assert result.match_mode == "llm_rerank"


class TestDegradedPathsAreUnchanged:
    """词面通道不参与关键词降级路径（#56/#75 锁定的语义）。"""

    async def test_without_embedding_keyword_path_still_reports_degraded(
        self, manager: StandardsManager, tmp_path: Path
    ) -> None:
        matcher = StandardsMatcher(
            standards_manager=manager,
            embedding_generator=None,
            llm_provider=None,
            cache_dir=tmp_path / "cache",
        )
        # 「并发处理」是规则子类别的整段原文：关键词通道按"连续汉字最大段"精确匹配，
        # 这样才有候选可验证"有候选但被不可达阈值滤光"的降级自称。
        result = await matcher.match("并发处理")
        assert result.match_mode == "keyword_degraded_no_match"
        assert result.matches == []

    async def test_embedding_failure_does_not_silently_use_the_lexical_channel(
        self, manager: StandardsManager, tmp_path: Path
    ) -> None:
        """稠密通道抛异常时必须整体回落关键词通道，不能只偷偷用词面通道充数。"""

        class _BrokenEmbedding(_RankedEmbedding):
            async def embed_batch(self, texts: list[str]) -> list[list[float]]:
                raise RuntimeError("vector service down")

        matcher = StandardsMatcher(
            standards_manager=manager,
            embedding_generator=cast("EmbeddingGenerator", _BrokenEmbedding(_cosines())),
            llm_provider=None,
            cache_dir=tmp_path / "cache",
        )
        candidates, mode = await matcher._retrieve_candidates("并发处理")
        expected = matcher._retrieve_by_keywords("并发处理", _rules_of(matcher))
        assert mode.value == "embedding_failed"
        assert [c.rule_id for c in candidates] == [m.rule_id for m in expected], (
            "向量召回失败后应整体走关键词通道；候选被词面通道替换说明融合被接进了降级路径"
        )
        assert all(c.similarity < SIMILARITY_THRESHOLD for c in candidates)

    def test_threshold_constant_is_untouched(self) -> None:
        assert SIMILARITY_THRESHOLD == 0.55
