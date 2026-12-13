"""复发模式检测器 - 从故障单中发现重复出现的故障模式。

根据故障单的标题/描述/标签相似性，识别重复出现的故障模式，
生成 RecurrencePattern 供告警与改进参考。

GAP G10: 实现规范要求的 recurrence_detector.py 组件。
"""

from __future__ import annotations

import asyncio
from collections import Counter
from datetime import datetime, timezone
from typing import Any

from loguru import logger

from src.feedback.models import RecurrencePattern, pattern_fingerprint

_DEFAULT_SIMILARITY_THRESHOLD = 0.7
#: 公开常量：UI/API 调用方从这里取默认阈值（单一来源，避免文案与行为漂移）
DEFAULT_SIMILARITY_THRESHOLD = _DEFAULT_SIMILARITY_THRESHOLD


def _in_running_loop() -> bool:
    """当前线程是否已在事件循环内（决定能否同步 `asyncio.run`）。"""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


class RecurrenceDetector:
    """复发模式检测器。

    基于关键词重叠与可选 embedding 余弦相似度，将相似故障单聚合成复发模式。
    不依赖外部向量库，核心逻辑为关键词/Jaccard 相似度，可独立运行。
    """

    def __init__(
        self,
        similarity_threshold: float = _DEFAULT_SIMILARITY_THRESHOLD,
        embedding_generator: Any | None = None,
    ) -> None:
        self._similarity_threshold = similarity_threshold
        self._embedding_generator = embedding_generator

    def _warn_if_degraded_in_loop(self) -> None:
        """在事件循环内被调用且配了 embedding 时，留一条 WARNING（整批会退化成 Jaccard）。

        静默退化是这里最贵的一种失败：调用方以为接上的是向量相似度，
        实际整批走的关键词 Jaccard（两种阈值语义根本不可比）。
        """
        if self._embedding_generator is None or not _in_running_loop():
            return
        logger.warning(
            "复发检测在事件循环内被调用，embedding 相似度不可用：本次检测整批退化为关键词"
            " Jaccard 相似度。需要向量相似度请经 asyncio.to_thread 调用 detect，"
            "且先修掉“每对样本单独 asyncio.run 一次 embedding”的实现（issue #38）"
        )

    @staticmethod
    def _resolve_ids(tasks: list[dict[str, Any]], task_ids: list[str] | None) -> list[str]:
        """确定每单的 id。

        `task_ids` 与 `tasks` 必须**一一对应**才采用；否则退化为从任务字段读取，
        避免索引越界。
        """
        if task_ids and len(task_ids) == len(tasks):
            return [str(tid) for tid in task_ids]
        return [str(t.get("task_id", i)) for i, t in enumerate(tasks)]

    def _patterns_from_clusters(
        self,
        clusters: list[dict[str, Any]],
        tasks: list[dict[str, Any]],
        ids: list[str],
    ) -> list[RecurrencePattern]:
        """把成簇结果转成模式列表（只报告出现 >= 2 次的簇）。"""
        patterns: list[RecurrencePattern] = []
        for cluster in clusters:
            if len(cluster["indices"]) < 2:
                continue  # 只报告出现 >= 2 次的模式
            pattern = self._build_pattern(cluster, tasks, ids)
            if pattern is not None:
                patterns.append(pattern)
        return patterns

    def detect(
        self,
        tasks: list[dict[str, Any]],
        task_ids: list[str] | None = None,
    ) -> list[RecurrencePattern]:
        """检测复发模式。

        Args:
            tasks: 故障单字典列表，每项含 title/description/labels 等字段
            task_ids: 与 tasks 一一对应的故障单ID列表（可选，缺省用 task_id 字段）

        Returns:
            检测到的复发模式列表（出现次数 >= 2 的相似簇）
        """
        if not tasks:
            return []
        self._warn_if_degraded_in_loop()
        ids = self._resolve_ids(tasks, task_ids)
        # 提取每个任务的特征文本
        features = [self._extract_features(t) for t in tasks]
        # 基于相似度聚合
        clusters = self._cluster_by_similarity(features)
        patterns = self._patterns_from_clusters(clusters, tasks, ids)
        # 按出现次数降序排序。**同数时必须有确定的次级键**（issue #38 第 1 条）：
        # 原先只按 occurrence_count 排，同数项的相对顺序取决于成簇顺序（即输入顺序），
        # 于是"模式列表"本身也在抖。用 name（内容派生指纹）作次级键即可稳定。
        patterns.sort(key=lambda p: (-p.occurrence_count, p.name))
        return patterns

    def _extract_features(self, task: dict[str, Any]) -> str:
        """提取任务的特征文本用于相似度比较。"""
        parts = [
            task.get("title", ""),
            task.get("description", ""),
            task.get("problem_category", ""),
        ]
        # 标签
        labels = task.get("labels", [])
        if isinstance(labels, list):
            parts.extend(
                str(label.get("name", label)) if isinstance(label, dict) else str(label)
                for label in labels
            )
        elif isinstance(labels, str):
            parts.append(labels)

        return " ".join(parts).strip()

    def _similar_unassigned(
        self,
        seed: str,
        start: int,
        sorted_features: list[str],
        assigned: set[int],
    ) -> list[int]:
        """从 `start` 起，找出与 `seed` 相似度达阈值、且尚未分配的所有位置（保序）。"""
        return [
            other
            for other in range(start, len(sorted_features))
            if other not in assigned
            and self._compute_similarity(seed, sorted_features[other]) >= self._similarity_threshold
        ]

    def _cluster_by_similarity(
        self,
        features: list[str],
    ) -> list[dict[str, Any]]:
        """基于特征文本相似度聚合任务（**确定性**）。

        ## 为什么需要排序（issue #38 第 1 条）

        原实现是"以第一个未分配项为种子"的贪心成簇，**输入顺序直接决定分组**：
        种子不同 ⇒ 相似度关系是"传递但不完备"的那些项会跟不同的族走。
        实测（issue 原文，真实 181 单）：倒序喂入时阈值 0.7 共现对对称差 4、
        0.5 差 10、0.4 差 6。而 API 侧输入顺序由 SQLite 返回顺序决定 ⇒
        **同一份数据两次请求可能给出不同的复发分组**。

        ## 修法：先按特征文本规范化排序，再在**排序后的位置**上贪心

        关键点是"排序必须发生在成簇之前，且排序键只依赖内容"：
        本方法在入口把 `features` 按 `(规范化文本, 原下标)` 排序，得到一份
        **输入排列无关**的序列，贪心只在这份序列上进行 ⇒ 同一个多重集合
        （不管以什么顺序到达）都会得到同一组共现对。

        `_canonical_order` 里用"原下标"作次级键只是为了**同文本内部的稳定性**
        （相同文本彼此相似度必然 >= 阈值，谁先谁后不影响结果），
        不参与跨文本的排序决策——故不破坏顺序不变性。
        """
        order = self._canonical_order(features)
        sorted_features = [features[i] for i in order]

        clusters: list[dict[str, Any]] = []
        assigned: set[int] = set()

        for pos, feature in enumerate(sorted_features):
            if pos in assigned:
                continue

            members = self._similar_unassigned(feature, pos + 1, sorted_features, assigned)
            cluster: dict[str, Any] = {
                "indices": [order[pos]] + [order[other] for other in members],
                "feature": feature,
            }
            assigned.update(members)
            assigned.add(pos)
            clusters.append(cluster)

        return clusters

    @staticmethod
    def _canonical_order(features: list[str]) -> list[int]:
        """输入下标的**内容派生**排列：同一多重集合必得同一排列。

        规范化（折叠空白、大小写）保证"看起来相同的文本"不会被排到不同位置；
        原下标仅作同文本内的稳定次级键（用 `list.sort` 的稳定性即可，无需显式比较）。
        """
        import re

        def normalize(text: str) -> str:
            return re.sub(r"\s+", " ", text).strip().casefold()

        return sorted(range(len(features)), key=lambda i: (normalize(features[i]), i))

    def _compute_similarity(self, text_a: str, text_b: str) -> float:
        """计算两个文本的相似度（0~1）。

        优先使用 embedding 余弦相似度（若提供 embedding_generator），
        否则退化为基于关键词集合的 Jaccard 相似度。
        """
        if not text_a or not text_b:
            return 0.0

        if self._embedding_generator is not None:
            try:
                return self._embedding_similarity(text_a, text_b)
            except Exception as e:
                logger.debug(f"Embedding 相似度计算失败，退化为关键词相似度: {e}")

        return self._keyword_similarity(text_a, text_b)

    def _embedding_similarity(self, text_a: str, text_b: str) -> float:
        """基于 embedding 的余弦相似度（同步包装）。

        已在事件循环内时无法同步 `asyncio.run`，只能退回关键词相似度；那件事在
        `detect()` 入口一次性告警，不在这里逐对刷日志（逐对 degeneration 是 O(n²) 条日志）。
        """
        generator = self._embedding_generator
        if generator is None:
            return self._keyword_similarity(text_a, text_b)

        if _in_running_loop():
            return self._keyword_similarity(text_a, text_b)

        async def _compute() -> float:
            vectors = await generator.embed_batch([text_a, text_b])
            if len(vectors) < 2:
                return 0.0
            va, vb = vectors[0], vectors[1]
            return float(self._cosine_similarity(va, vb))

        return float(asyncio.run(_compute()))

    @staticmethod
    def _usable_vector_pair(
        vec_a: list[float], vec_b: list[float]
    ) -> tuple[list[float], list[float]] | None:
        """两个向量能否比较：都非空且长度相同。不能则返回 None。"""
        if not vec_a or not vec_b or len(vec_a) != len(vec_b):
            return None
        return vec_a, vec_b

    @staticmethod
    def _norm_of(vec: list[float]) -> float:
        """向量 L2 范数。"""
        return float(sum(value * value for value in vec) ** 0.5)

    @staticmethod
    def _cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
        """计算两个向量的余弦相似度。"""
        pair = RecurrenceDetector._usable_vector_pair(vec_a, vec_b)
        if pair is None:
            return 0.0
        left, right = pair
        dot = sum(a * b for a, b in zip(left, right, strict=False))
        norm_a = RecurrenceDetector._norm_of(left)
        norm_b = RecurrenceDetector._norm_of(right)
        if norm_a == 0 or norm_b == 0:
            return 0.0
        return float(dot / (norm_a * norm_b))

    @staticmethod
    def _keyword_similarity(text_a: str, text_b: str) -> float:
        """基于关键词集合的 Jaccard 相似度。"""
        import re

        def tokenize(text: str) -> set[str]:
            # 中文按字符切分，英文按词切分
            words = re.findall(r"[a-zA-Z0-9_]+", text.lower())
            chars = re.findall(r"[\u4e00-\u9fff]", text)
            return set(words) | set(chars)

        set_a = tokenize(text_a)
        set_b = tokenize(text_b)
        if not set_a or not set_b:
            return 0.0
        intersection = set_a & set_b
        union = set_a | set_b
        return len(intersection) / len(union)

    @staticmethod
    def _task_timestamp(task: dict[str, Any]) -> Any:
        """取任务的创建时间原值（三种键名兼容）。"""
        return task.get("create_time", task.get("created_at", task.get("createdDate", "")))

    def _timeline(self, member_tasks: list[dict[str, Any]]) -> tuple[datetime, datetime]:
        """`(first_seen, last_seen)`：仅采信可解析的时间戳。

        无法解析/缺失的值**不伪造为当前时间**（那会让时间线失真）—— 两者皆缺时
        才回落到 `datetime.now()`。
        """
        parsed = [
            parsed_ts
            for parsed_ts in (self._parse_timestamp(self._task_timestamp(t)) for t in member_tasks)
            if parsed_ts is not None
        ]
        if not parsed:
            # 原实现是 `first_seen = ... if parsed_ts else datetime.now()` 与
            # `last_seen = ... if parsed_ts else datetime.now()` 两条独立表达式，
            # 即**各取一次 now()**。这里如实复刻两次调用（值通常只差几微秒，
            # 但"两次独立取时"是既有行为，不在这里改写）。
            return datetime.now(), datetime.now()
        return min(parsed), max(parsed)

    @staticmethod
    def _max_severity(member_tasks: list[dict[str, Any]]) -> str:
        """严重程度取最高：任一条 high/critical ⇒ high，否则 medium。"""
        for task in member_tasks:
            if str(task.get("severity", "medium")).lower() in {"high", "critical"}:
                return "high"
        return "medium"

    def _build_pattern(
        self,
        cluster: dict[str, Any],
        tasks: list[dict[str, Any]],
        ids: list[str],
    ) -> RecurrencePattern | None:
        """根据聚类结果构建 RecurrencePattern。"""
        member_tasks = [tasks[i] for i in cluster["indices"]]
        member_ids = [ids[i] for i in cluster["indices"]]

        keywords = self._aggregate_keywords(member_tasks)
        first_seen, last_seen = self._timeline(member_tasks)
        severity = self._max_severity(member_tasks)
        # 置信度：基于相似度
        confidence = min(0.95, 0.6 + 0.05 * (len(member_tasks) - 1))

        # issue #38 第 2 条：成员必须**排序**，且 name 由**内容**派生。
        # 原实现 `name=f"复发模式 #{indices[0]+1}"` 把输入下标写进名字——
        # 顺序一变名字就变，面板/告警无从按 name 去重。
        # issue #61：`pattern_id` 同源（此前每次 uuid4()，同样不能作跟踪键），
        # 两者都由 `pattern_fingerprint(stable_ids)` 派生，成员集合就是同一性。
        stable_ids = sorted(str(tid) for tid in member_ids)

        return RecurrencePattern(
            name=self._pattern_name(stable_ids),
            description=cluster["feature"][:200],
            keywords=keywords,
            task_ids=stable_ids,
            occurrence_count=len(member_tasks),
            first_seen=first_seen,
            last_seen=last_seen,
            similarity_threshold=self._similarity_threshold,
            confidence=round(confidence, 2),
            severity=severity,
        )

    @staticmethod
    def _pattern_name(stable_ids: list[str]) -> str:
        """内容派生的稳定模式名（issue #38 第 2 条）。

        形如 `复发模式 #a1b2c3d4e5f6`，后缀是 `pattern_fingerprint` 的指纹，与
        `pattern_id` **同一个值**（issue #61：一个模式只该有一个身份来源）。

        为什么是哈希而不是"用第一个 task_id"：成员集合才是这个模式的**同一性**；
        用任意单成员当代表会让"成员增加一个"看起来像"换了个模式"，
        而去重键要的正是"同一族 → 同一 name"。
        指纹只依赖集合内容（已排序），故与输入顺序无关，可跨请求作去重键。
        """
        return f"复发模式 #{pattern_fingerprint(stable_ids)}"

    @staticmethod
    @staticmethod
    def _keyword_text(task: dict[str, Any]) -> str:
        """一个任务参与关键词统计的文本（标题 + 描述 + 问题分类）。"""
        return " ".join(
            [
                str(task.get("title", "")),
                str(task.get("description", "")),
                str(task.get("problem_category", "")),
            ]
        )

    @staticmethod
    def _count_tokens(text: str) -> Counter[str]:
        """分词计数：英文/数字按词（>=2 字符），中文按单字。"""
        import re

        counter: Counter[str] = Counter()
        counter.update(re.findall(r"[a-zA-Z0-9_]{2,}", text.lower()))
        counter.update(re.findall(r"[\u4e00-\u9fff]", text))
        return counter

    @staticmethod
    def _aggregate_keywords(tasks: list[dict[str, Any]]) -> list[str]:
        """从任务中聚合高频关键词（取前 10，过滤常见英文停用词）。"""
        counter: Counter[str] = Counter()
        for task in tasks:
            counter.update(RecurrenceDetector._count_tokens(RecurrenceDetector._keyword_text(task)))

        # 过滤常见停用词
        stopwords = {"the", "and", "for", "with", "that", "this", "are", "was"}
        return [word for word, _ in counter.most_common(10) if word not in stopwords]

    @staticmethod
    def _to_datetime(value: Any) -> datetime | None:
        """把时间原值转成 datetime；无法解析时返回 None（**不做时区归一**）。"""
        if isinstance(value, datetime):
            return value
        if value is None or value == "":
            return None
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (ValueError, TypeError):
            return None

    @staticmethod
    def _parse_timestamp(value: Any) -> datetime | None:
        """将各种时间格式解析为 naive UTC datetime；无法解析时返回 None。

        aware 时间戳统一转为 UTC naive 后返回，
        避免与 naive 值混排时 min/max 比较抛出 TypeError。
        """
        parsed = RecurrenceDetector._to_datetime(value)
        if parsed is None:
            return None
        if parsed.tzinfo is not None:
            return parsed.astimezone(timezone.utc).replace(tzinfo=None)
        return parsed
