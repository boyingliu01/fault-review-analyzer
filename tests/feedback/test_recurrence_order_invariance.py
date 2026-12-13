"""#38：`RecurrenceDetector.detect` 的**顺序不变性**与**模式名可作键**。

## 病灶（issue #38 第 1、2 条，实测）

`detect` 以"簇首为种子"贪心成簇：遍历 `features`，取第一个未分配的下标作种子，
再把其后所有相似度达标的项并进来。⇒ **输入顺序直接决定分组**。

真实后果不是"有点抖"：API 侧输入是
`manager.list_feedback(reviewed=None, limit=10000)`，顺序由 SQLite 返回顺序决定
⇒ **同一份数据两次请求可能给出不同的复发分组**（issue 原文实测：
阈值 0.7 时共现对对称差 4、0.5 时差 10、0.4 时 39/38 且差 6）。

第 2 条同源：`name=f"复发模式 #{indices[0] + 1}"` 把**输入下标**写进名字，
`pattern_id` 又是每次 `uuid4()` ⇒ 两者都不能作面板/告警去重键，
"复发模式被跟踪了 N 天"在数据模型上无从建立。

## 本文件是 RED→GREEN 的锁面

`TestOrderInvariance` 与 `TestStablePatternIdentity` 里的核心断言在**修复前必然失败**。
修复前的 RED 证据由 `output/_g6_counterproof_38.py` 生成（把修复 revert 掉再跑本文件），
不是靠嘴说。
"""

from __future__ import annotations

import itertools
import random

import pytest

from src.feedback.recurrence_detector import RecurrenceDetector

# 一份**故意能触发顺序依赖**的小语料：
#  - T1/T2/T3 是"数据库连接超时"族
#  - T4/T5/T6 是"缓存击穿"族
#  - T7 作为无关项穿插其间
CORPUS = [
    {"task_id": "T1", "title": "数据库连接超时导致接口失败", "description": "连接池耗尽"},
    {"task_id": "T2", "title": "数据库连接超时导致接口失败", "description": "连接池耗尽"},
    {"task_id": "T3", "title": "数据库连接池超时导致接口失败", "description": "连接池耗尽"},
    {"task_id": "T4", "title": "缓存击穿导致数据库压力激增", "description": "热点 key 失效"},
    {"task_id": "T5", "title": "缓存击穿导致数据库压力激增", "description": "热点 key 失效"},
    {"task_id": "T6", "title": "缓存穿透导致数据库压力激增", "description": "无效 key 查询"},
    {"task_id": "T7", "title": "登录失败次数过多被锁定", "description": "风控策略"},
]

# ⚠️ **顺序依赖的专用夹具**（探针实测，不是猜的）
#
# 上面那份 CORPUS 太对称，**测不出**贪心的顺序依赖：它的相似度结构让任何种子都得到
# 同一组共现对（实测：恒等排列下 7! 种输入只产出 1 种分组）。这是本测试的一个真实教训——
# 第一版反向变异跑出了 `GREEN(异常!)`，即"锁面看着在、其实没覆盖到修复点"。
#
# 下面这份是**实测能暴露**该缺陷的最小结构（探针实测 3 种排列 → **3 种不同分组**）：
#   C0-C1 = 0.895，C0-C2 = 0.895，C1-C2 = 0.789（阈值取 0.8 夹在中间）
# ⇒ 谁当种子就决定"另一个 0.789 的项"是否能进族：
#   perm (0,1,2): 0 为种子收 1、2 ⇒ 三对全出
#   perm (1,0,2): 1 为种子收 0（0.895），2 只有 0.789 收不进 ⇒ 只剩 C0-C1
#   perm (2,0,1): 2 为种子收 0（0.895），1 只有 0.789 收不进 ⇒ 只剩 C0-C2
ORDER_SENSITIVE_CORPUS = [
    {"task_id": "C0", "title": "数据库连接超时导致接口失败连接池耗尽问题排查", "description": ""},
    {"task_id": "C1", "title": "数据库连接超时导致接口失败连接池耗尽问题", "description": ""},
    {"task_id": "C2", "title": "数据库连接超时导致接口失败连接池耗尽排查", "description": ""},
]
ORDER_SENSITIVE_THRESHOLD = 0.8


def _cooccurrence_pairs(patterns: list) -> set[frozenset[str]]:
    """把分组结果化成"共现对"集合——与输入顺序**无关**的规范形式。

    这是判据的关键：不能直接比较 `patterns` 列表（它的顺序本来就可以变），
    要比的是"哪些 task_id 被判为同一族"这件事本身。
    """
    pairs: set[frozenset[str]] = set()
    for pattern in patterns:
        ids = sorted(pattern.task_ids)
        for i, a in enumerate(ids):
            for b in ids[i + 1 :]:
                pairs.add(frozenset((a, b)))
    return pairs


def _shuffle(tasks: list[dict], seed: int) -> list[dict]:
    shuffled = list(tasks)
    random.Random(seed).shuffle(shuffled)
    return shuffled


def _cluster_indices_sorted(clusters: list[dict], relocate=None) -> list[tuple[int, ...]]:
    """把 `_cluster_by_similarity` 的成簇结果化成"排序后的下标元组列表"。

    `relocate` 把簇内下标映射回原输入的下标（打乱后比较要用），
    这样"各簇成员、簇间顺序都可比"这件事只写一遍。
    """
    to_source = relocate or (lambda i: i)
    return sorted(tuple(sorted(to_source(i) for i in c["indices"])) for c in clusters)


def _cluster_layout(detector: RecurrenceDetector, features: list[str]) -> list[tuple[int, ...]]:
    """直接喂字符串列表给 `_cluster_by_similarity`，返回规范化后的成簇结构。"""
    return _cluster_indices_sorted(detector._cluster_by_similarity(features))


def _shuffled_cluster_layout(
    detector: RecurrenceDetector, features: list[str], perm: tuple[int, ...]
) -> list[tuple[int, ...]]:
    """按 `perm` 重排输入后再成簇，返回**映射回原下标**的成簇结构。"""
    shuffled = [features[i] for i in perm]
    return _cluster_indices_sorted(detector._cluster_by_similarity(shuffled), lambda i: perm[i])


def _names_by_member_set(patterns: list) -> dict[frozenset[str], set[str]]:
    """把一批模式按"成员集合"归并成 {成员集合: {出现过的 name}}。

    只看 name 是否随输入顺序漂移，故用集合收集、不必保序。
    """
    names_by_pair: dict[frozenset[str], set[str]] = {}
    for pattern in patterns:
        names_by_pair.setdefault(frozenset(pattern.task_ids), set()).add(pattern.name)
    return names_by_pair


def _has_occurrence_tie(patterns: list) -> bool:
    """是否存在"并列"——即两个模式的出现次数相同（counts 里有重复值）。

    这条判据原本是循环体里的一个 `if`：抽出来既让"并列"的定义有名字，
    也把穷举循环的分支数降下来（测试逻辑一字未改）。
    """
    counts = [p.occurrence_count for p in patterns]
    return len(set(counts)) != len(counts)


def _collect_tied_orders(detector: RecurrenceDetector, corpus: list[dict]) -> tuple[int, set]:
    """穷举排列，收集"出现次数存在并列"的那些排列下的模式列表顺序。

    返回 `(并列排列数, 顺序集合)`：前者的用途是**先断言前提成立**，
    避免"全部排列都无并列 ⇒ 顺序集合为空 ⇒ 误报为红"（第一版踩过的坑）。
    """
    orders: set[tuple[tuple[str, ...], ...]] = set()
    ties_seen = 0
    for perm in itertools.permutations(corpus):
        patterns = detector.detect(list(perm))
        # 少于两个模式、或出现次数互不相同 ⇒ 本排列不构成本测试的判据
        if len(patterns) < 2 or not _has_occurrence_tie(patterns):
            continue
        ties_seen += 1
        orders.add(tuple(tuple(p.task_ids) for p in patterns))
    return ties_seen, orders


class TestOrderInvariance:
    """**AC 核心**：打乱输入必须给出相同的共现对（修复前必红）。"""

    def test_order_sensitive_fixture_would_have_failed_before_the_fix(self) -> None:
        """**这条是本组最承重的断言**——用探针实测过"修复前确实会红"的夹具。

        背景（真实教训）：本文件第一版的 `CORPUS` 太对称，把确定性排序 revert 掉之后
        测试**依然全绿**（反向变异报 `GREEN(异常!)`）——即"锁面看着在、其实没覆盖到修复点"。
        故这里加一份**独立、不对称**的夹具，它的相似度结构（0.895 / 0.895 / 0.789 ×
        阈值 0.8）保证贪心种子选择会改变结果：实测修复前 3 种排列 → **3 种不同分组**。
        """
        detector = RecurrenceDetector(similarity_threshold=ORDER_SENSITIVE_THRESHOLD)
        results = {
            frozenset(map(frozenset, _cooccurrence_pairs(detector.detect(list(perm)))))
            for perm in itertools.permutations(ORDER_SENSITIVE_CORPUS)
        }
        assert len(results) == 1, (
            f"{len(results)} 种不同的分组结果来自同一批数据的排列——"
            f"确定性排序未生效（issue #38 第 1 条）：\n"
            + "\n".join(f"  {sorted(map(sorted, r))}" for r in results)
        )

    def test_order_sensitive_fixture_at_its_threshold(self) -> None:
        """同上，但用**字符串列表**直接走 `_cluster_by_similarity`（更贴实现层）。"""
        detector = RecurrenceDetector(similarity_threshold=ORDER_SENSITIVE_THRESHOLD)
        features = [t["title"] for t in ORDER_SENSITIVE_CORPUS]
        baseline = _cluster_layout(detector, features)
        for perm in itertools.permutations(range(len(features))):
            got = _shuffled_cluster_layout(detector, features, perm)
            assert got == baseline, f"排列 {perm} 下成簇结果变了：{baseline} -> {got}"

    @pytest.mark.parametrize("threshold", [0.4, 0.5, 0.7])
    def test_shuffled_input_gives_same_pairs(self, threshold: float) -> None:
        """对多个阈值都成立——issue 原文实测三个阈值全都有差异。"""
        detector = RecurrenceDetector(similarity_threshold=threshold)
        baseline = _cooccurrence_pairs(detector.detect(CORPUS))

        diffs: list[str] = []
        for seed in range(12):
            shuffled = _shuffle(CORPUS, seed)
            got = _cooccurrence_pairs(detector.detect(shuffled))
            if got != baseline:
                diffs.append(
                    f"seed={seed}: 少 {sorted(map(sorted, baseline - got))}，"
                    f"多 {sorted(map(sorted, got - baseline))}"
                )
        assert not diffs, (
            f"阈值 {threshold} 下打乱输入改变了复发分组（顺序不变性不成立，issue #38 第 1 条）：\n"
            + "\n".join(diffs[:6])
        )

    def test_reversed_input_gives_same_pairs(self) -> None:
        """issue 原文用的就是"倒序喂同一批"——原样复刻该判据。"""
        detector = RecurrenceDetector(similarity_threshold=0.7)
        forward = _cooccurrence_pairs(detector.detect(CORPUS))
        backward = _cooccurrence_pairs(detector.detect(list(reversed(CORPUS))))
        assert forward == backward, (
            f"倒序输入改变了分组：正序 {sorted(map(sorted, forward))} vs "
            f"倒序 {sorted(map(sorted, backward))}"
        )

    def test_pairs_are_identical_across_many_permutations(self) -> None:
        """穷举式：同一批语料的所有排列都给出同一组共现对（样本小，可全排）。"""
        import itertools

        detector = RecurrenceDetector(similarity_threshold=0.5)
        small = CORPUS[:5]
        results = {
            frozenset(map(frozenset, _cooccurrence_pairs(detector.detect(list(perm)))))
            for perm in itertools.permutations(small)
        }
        assert len(results) == 1, (
            f"{len(results)} 种不同的分组结果来自同一批数据的排列——贪心顺序依赖未消除"
        )

    def test_occurrence_counts_are_order_independent(self) -> None:
        """不只分组要稳，每个成员的**出现次数**也要稳。"""
        detector = RecurrenceDetector(similarity_threshold=0.5)
        baseline = sorted(
            (tuple(sorted(p.task_ids)), p.occurrence_count) for p in detector.detect(CORPUS)
        )
        for seed in range(8):
            got = sorted(
                (tuple(sorted(p.task_ids)), p.occurrence_count)
                for p in detector.detect(_shuffle(CORPUS, seed))
            )
            assert got == baseline, f"seed={seed} 下出现次数/成员集合变了"


class TestStablePatternIdentity:
    """issue #38 第 2 条：模式名必须**内容派生**，不能编码输入下标。"""

    def test_name_is_order_independent(self) -> None:
        """同一族在任意输入顺序下必须得到**同一个** name（修复前必红）。"""
        detector = RecurrenceDetector(similarity_threshold=0.5)
        names_by_pair: dict[frozenset[str], set[str]] = {}
        for seed in range(10):
            names_by_pair.update(_names_by_member_set(detector.detect(_shuffle(CORPUS, seed))))
        unstable = {k: v for k, v in names_by_pair.items() if len(v) > 1}
        assert not unstable, (
            "同一个复发族的 name 随输入顺序变化（name 不能作去重键，issue #38 第 2 条）：\n"
            + "\n".join(f"  {sorted(k)} -> {sorted(v)}" for k, v in list(unstable.items())[:5])
        )

    def test_name_does_not_encode_input_index(self) -> None:
        """`复发模式 #<小数下标>` 形态必须消失——下标是输入位置的函数，不是内容的函数。

        判据：`#` 后必须是**定长十六进制指纹**（12 位），而不是 1~4 位的下标数字。
        只断言 `not startswith("复发模式 #")` 会误伤修复后的名字（它同样以 `#` 开头），
        故这里判"`#` 后面那段的形状"。
        """
        import re

        pattern_re = re.compile(r"^复发模式 #(?P<fingerprint>[0-9a-f]{12})$")
        detector = RecurrenceDetector(similarity_threshold=0.5)
        patterns = detector.detect(CORPUS)
        assert patterns, "语料没检出任何模式，本断言无意义"
        for pattern in patterns:
            assert pattern_re.match(pattern.name), (
                f"模式名不是内容派生指纹（疑似仍编码输入下标）：{pattern.name!r}"
            )

    def test_name_does_not_depend_on_member_position(self) -> None:
        """在下标层面直接证伪"名字编码输入下标"：**只重排成员位置**，不改内容。

        做法：把 T1/T2/T3 那一族（下标 0,1,2）搬到语料**末尾**。
        成员内容一字未改、族的构成不变，唯一变的是它们的绝对下标。
        若 name 由 `indices[0]` 派生，这里必然红。
        """
        detector = RecurrenceDetector(similarity_threshold=0.5)
        moved = CORPUS[3:] + CORPUS[:3]  # 同一批数据，族的位置从下标 0 变到下标 4

        def names(tasks: list[dict]) -> dict[frozenset[str], str]:
            return {frozenset(p.task_ids): p.name for p in detector.detect(tasks)}

        base, shifted = names(CORPUS), names(moved)
        assert set(base) == set(shifted), (
            f"重排后族构成变了（说明本测试前提不成立）：{set(base)} vs {set(shifted)}"
        )
        for pair in base:
            assert base[pair] == shifted[pair], (
                f"成员绝对下标变化改变了 name：{sorted(pair)} 由 {base[pair]!r} "
                f"变成 {shifted[pair]!r}——名字仍与输入位置相关"
            )

    def test_name_is_stable_across_detector_instances(self) -> None:
        """换一个 detector 实例、换一次输入顺序，name 仍然一致（跨请求可去重）。"""
        first = RecurrenceDetector(similarity_threshold=0.5).detect(CORPUS)
        second = RecurrenceDetector(similarity_threshold=0.5).detect(_shuffle(CORPUS, 99))
        by_pair_first = {frozenset(p.task_ids): p.name for p in first}
        by_pair_second = {frozenset(p.task_ids): p.name for p in second}
        assert by_pair_first == by_pair_second, (
            f"跨实例/跨顺序的 name 不一致：\n  {by_pair_first}\n  {by_pair_second}"
        )

    def test_task_ids_are_sorted_within_pattern(self) -> None:
        """成员列表本身也要有确定顺序，否则下游 diff 永远在抖。"""
        detector = RecurrenceDetector(similarity_threshold=0.5)
        for pattern in detector.detect(CORPUS):
            assert pattern.task_ids == sorted(pattern.task_ids), (
                f"pattern.task_ids 未排序：{pattern.task_ids}"
            )

    def test_patterns_are_deterministically_ordered(self) -> None:
        """模式列表本身要有稳定排序（原先只按 occurrence_count 降序，同数则顺序不定）。

        ⚠️ **这条单独跑不出 D 修复点的价值**（实测：只还原次级键仍全绿），
        因为 `_canonical_order` 已经把成簇顺序钉死，tie-break 恰好因此稳定。
        真正的隔离断言在下面 `test_tie_break_key_is_present_in_source`。
        """
        detector = RecurrenceDetector(similarity_threshold=0.5)
        baseline = [tuple(p.task_ids) for p in detector.detect(CORPUS)]
        for seed in range(8):
            got = [tuple(p.task_ids) for p in detector.detect(_shuffle(CORPUS, seed))]
            assert got == baseline, f"seed={seed} 下模式列表顺序变了：\n  {baseline}\n  {got}"

    def test_tie_break_key_is_present_in_source(self) -> None:
        """**隔离 D 修复点**：排序键必须含确定性的次级键，不能只按出现次数。

        为什么需要一条源码结构锁：`occurrence_count` 相等是**真实会发生**的
        （实测本文件的 CORPUS：数据库族与缓存族都是 3 条 ⇒ 正好并列），
        此时若没有次级键，列表顺序就退回"成簇顺序"，即**输入顺序的函数**。
        行为测试抓不到它（`_canonical_order` 顺带掩盖了），故这里判源码结构。
        """
        import inspect

        source = inspect.getsource(RecurrenceDetector.detect)
        sort_lines = [ln.strip() for ln in source.splitlines() if "patterns.sort(" in ln]
        assert sort_lines, "detect() 里找不到 patterns 的排序语句"
        joined = " ".join(sort_lines)
        assert "occurrence_count" in joined and "name" in joined, (
            f"模式列表排序缺少确定性次级键（并列时顺序会退回输入顺序）：{joined}"
        )

    def test_tie_in_occurrence_count_is_broken_deterministically(self) -> None:
        """构造**明确并列**的两族，断言列表顺序与输入顺序无关。

        做法：本文件 CORPUS 天然给出两族各 3 条（实测 `[3, 3]`），
        即 `occurrence_count` **完全并列**，此时列表顺序只能靠次级键决定。
        穷举排列，断言"两个族的先后"恒定。

        （第一版这里用 `continue` 跳过非并列的排列，结果在全部排列都并列时
        `orders` 保持为空集 ⇒ 断言 `len(orders) == 1` 误报为红。
        改为**先断言前提成立**再比较，避免空集合造成的假红。）
        """
        detector = RecurrenceDetector(similarity_threshold=0.5)
        ties_seen, orders = _collect_tied_orders(detector, CORPUS)

        assert ties_seen > 0, (
            "语料在任何排列下都没有出现次数并列——本测试的前提不成立，"
            "请换一份能产生并列的语料，而不是让断言在空集上假红"
        )
        assert len(orders) == 1, (
            f"出现次数并列时列表顺序不唯一（{len(orders)} 种）：\n"
            + "\n".join(f"  {o}" for o in list(orders)[:5])
        )


class TestAlgorithmRegressionBaseline:
    """issue #38 第 6 条：给"规则被改松"一个信号——同一语料的**期望分组**基线。"""

    def test_expected_grouping_at_threshold_half(self) -> None:
        """阈值 0.5 下的期望分组（本批实测基线，修复后取证）。

        注意这是**回归基线**，不是"正确性证明"——issue 第 3 条已指出字符级 Jaccard
        与"同一根因复发"没有语义对应关系（"甲问题" vs "乙问题" = 0.5）。它的作用是：
        改算法时如果分组变了，必须有人来解释为什么，而不是无声漂移。
        """
        detector = RecurrenceDetector(similarity_threshold=0.5)
        grouping = sorted(tuple(sorted(p.task_ids)) for p in detector.detect(CORPUS))
        assert grouping == [("T1", "T2", "T3"), ("T4", "T5", "T6")], (
            f"阈值 0.5 下的分组与基线不符：{grouping}；若这是有意的算法变更，请重新取证并更新本基线"
        )

    def test_expected_grouping_at_high_threshold(self) -> None:
        """阈值 0.9 下 T4/T5 仍成族，但 T6 被挡在外面（它只有 0.636）。

        实测（本批）：`T1-T2 = T1-T3 = T2-T3 = T4-T5 = 1.000`，`T4-T6 = T5-T6 = 0.636`。
        故 0.9 下的期望是 `{T4,T5}` 成族、`T6` 落单——这条与上一条配对，
        才能说明"阈值真的在起作用"，而不只是"无论如何都分出同样两族"。
        """
        detector = RecurrenceDetector(similarity_threshold=0.9)
        grouping = sorted(tuple(sorted(p.task_ids)) for p in detector.detect(CORPUS))
        assert grouping == [("T1", "T2", "T3"), ("T4", "T5")], (
            f"阈值 0.9 下的分组与基线不符：{grouping}"
        )

    def test_threshold_actually_excludes_borderline_pair(self) -> None:
        """把阈值抬到 0.7（> 0.636）后，T6 必须从 T4/T5 那族里被排除。

        这条是"阈值有效"的**行为**证据：同一份语料、只改阈值，分组必须变。
        """
        loose = RecurrenceDetector(similarity_threshold=0.5)
        strict = RecurrenceDetector(similarity_threshold=0.7)
        loose_pairs = _cooccurrence_pairs(loose.detect(CORPUS))
        strict_pairs = _cooccurrence_pairs(strict.detect(CORPUS))
        assert frozenset(("T4", "T6")) in loose_pairs, "0.5 下 T4-T6 本应成对"
        assert frozenset(("T4", "T6")) not in strict_pairs, (
            "阈值抬到 0.7 后 T4-T6（相似度 0.636）仍成对——阈值没生效"
        )

    def test_known_recurrence_family_is_detected(self) -> None:
        """语义面锚点：同标题的三条必须成族（防"算法改稳了但不再检出"）。"""
        detector = RecurrenceDetector(similarity_threshold=0.5)
        patterns = detector.detect(CORPUS)
        families = [set(p.task_ids) for p in patterns]
        assert {"T1", "T2", "T3"} in families, f"未检出错别字族 T1/T2/T3：{families}"
        assert {"T4", "T5", "T6"} in families, f"未检出缓存族 T4/T5/T6：{families}"

    def test_unrelated_task_is_not_grouped(self) -> None:
        """T7（登录失败）与其余主题无关，不得被并进任何族。"""
        detector = RecurrenceDetector(similarity_threshold=0.5)
        for pattern in detector.detect(CORPUS):
            assert "T7" not in pattern.task_ids, f"无关故障单被并进了复发族：{pattern.task_ids}"

    def test_threshold_monotonicity_sanity(self) -> None:
        """阈值越高，成对的成员不应**变多**（宽松判据，只防方向性错误）。"""
        counts = {}
        for threshold in (0.3, 0.5, 0.7, 0.9):
            detector = RecurrenceDetector(similarity_threshold=threshold)
            counts[threshold] = len(_cooccurrence_pairs(detector.detect(CORPUS)))
        ordered = [counts[t] for t in (0.3, 0.5, 0.7, 0.9)]
        assert ordered == sorted(ordered, reverse=True), f"共现对数未随阈值单调不增：{counts}"

    def test_singleton_never_becomes_a_pattern(self) -> None:
        """只出现 1 次的项不得成为复发模式（`occurrence_count >= 2` 的既有契约）。"""
        detector = RecurrenceDetector(similarity_threshold=0.9)
        for pattern in detector.detect(CORPUS):
            assert pattern.occurrence_count >= 2, (
                f"出现了单例模式：{pattern.name} / {pattern.task_ids}"
            )
            assert pattern.occurrence_count == len(pattern.task_ids)

    def test_empty_and_single_inputs(self) -> None:
        detector = RecurrenceDetector()
        assert detector.detect([]) == []
        assert detector.detect([CORPUS[0]]) == []

    def test_explicit_task_ids_are_respected(self) -> None:
        """显式传入的 `task_ids` 必须被采用（且顺序不变性仍成立）。"""
        detector = RecurrenceDetector(similarity_threshold=0.5)
        ids = [f"X{i}" for i in range(len(CORPUS))]
        patterns = detector.detect(CORPUS, task_ids=ids)
        seen = {tid for p in patterns for tid in p.task_ids}
        assert seen <= set(ids), f"模式里出现了非显式传入的 id：{seen - set(ids)}"
        assert seen, "显式 id 下一条模式都没检出"
