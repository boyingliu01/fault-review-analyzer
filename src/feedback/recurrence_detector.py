"""复发模式检测器 - 从故障单中发现重复出现的故障模式。

根据故障单的标题/描述/标签相似性，识别重复出现的故障模式，
生成 RecurrencePattern 供告警与改进参考。

GAP G10: 实现规范要求的 recurrence_detector.py 组件。
"""

from __future__ import annotations

import asyncio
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

        if self._embedding_generator is not None and _in_running_loop():
            # 静默退化是这里最贵的一种失败：调用方以为接上的是向量相似度，
            # 实际整批走的关键词 Jaccard（两种阈值语义根本不可比）。至少留一条 WARNING。
            logger.warning(
                "复发检测在事件循环内被调用，embedding 相似度不可用：本次检测整批退化为关键词"
                " Jaccard 相似度。需要向量相似度请经 asyncio.to_thread 调用 detect，"
                "且先修掉“每对样本单独 asyncio.run 一次 embedding”的实现（issue #38）"
            )

        # task_ids 与 tasks 必须一一对应，否则退化为从任务字段读取，避免索引越界
        if task_ids and len(task_ids) == len(tasks):
            ids = [str(tid) for tid in task_ids]
        else:
            ids = [str(t.get("task_id", i)) for i, t in enumerate(tasks)]

        # 提取每个任务的特征文本
        features = [self._extract_features(t) for t in tasks]

        # 基于相似度聚合
        clusters = self._cluster_by_similarity(features)

        patterns = []
        for cluster in clusters:
            if len(cluster["indices"]) < 2:
                continue  # 只报告出现 >= 2 次的模式
            pattern = self._build_pattern(cluster, tasks, ids)
            if pattern is not None:
                patterns.append(pattern)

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

            cluster: dict[str, Any] = {"indices": [order[pos]], "feature": feature}
            for other in range(pos + 1, len(sorted_features)):
                if other in assigned:
                    continue
                sim = self._compute_similarity(feature, sorted_features[other])
                if sim >= self._similarity_threshold:
                    indices = cluster["indices"]
                    if isinstance(indices, list):
                        indices.append(order[other])
                    assigned.add(other)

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
    def _cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
        """计算两个向量的余弦相似度。"""
        if not vec_a or not vec_b or len(vec_a) != len(vec_b):
            return 0.0
        dot = sum(a * b for a, b in zip(vec_a, vec_b, strict=False))
        norm_a = sum(a * a for a in vec_a) ** 0.5
        norm_b = sum(b * b for b in vec_b) ** 0.5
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

    def _build_pattern(
        self,
        cluster: dict[str, Any],
        tasks: list[dict[str, Any]],
        ids: list[str],
    ) -> RecurrencePattern | None:
        """根据聚类结果构建 RecurrencePattern。"""
        indices = cluster["indices"]
        member_tasks = [tasks[i] for i in indices]
        member_ids = [ids[i] for i in indices]

        # 汇总关键词
        keywords = self._aggregate_keywords(member_tasks)

        # 时间信息：仅采信可解析的时间戳，
        # 无法解析/缺失的值不伪造为当前时间，避免时间线失真
        parsed_ts = [
            dt
            for dt in (
                self._parse_timestamp(
                    t.get("create_time", t.get("created_at", t.get("createdDate", "")))
                )
                for t in member_tasks
            )
            if dt is not None
        ]
        first_seen = min(parsed_ts) if parsed_ts else datetime.now()
        last_seen = max(parsed_ts) if parsed_ts else datetime.now()

        # 严重程度：取最高
        severity = "medium"
        for t in member_tasks:
            sev = str(t.get("severity", "medium")).lower()
            if sev in {"high", "critical"}:
                severity = "high"
                break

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
    def _aggregate_keywords(tasks: list[dict[str, Any]]) -> list[str]:
        """从任务中聚合高频关键词。"""
        import re
        from collections import Counter

        counter: Counter[str] = Counter()
        for task in tasks:
            text = " ".join(
                [
                    str(task.get("title", "")),
                    str(task.get("description", "")),
                    str(task.get("problem_category", "")),
                ]
            )
            for word in re.findall(r"[a-zA-Z0-9_]{2,}", text.lower()):
                counter[word] += 1
            for char in re.findall(r"[\u4e00-\u9fff]", text):
                counter[char] += 1

        # 过滤常见停用词
        stopwords = {"the", "and", "for", "with", "that", "this", "are", "was"}
        keywords = [word for word, _ in counter.most_common(10) if word not in stopwords]
        return keywords

    @staticmethod
    def _parse_timestamp(value: Any) -> datetime | None:
        """将各种时间格式解析为 naive UTC datetime；无法解析时返回 None。

        aware 时间戳统一转为 UTC naive 后返回，
        避免与 naive 值混排时 min/max 比较抛出 TypeError。
        """
        if isinstance(value, datetime):
            parsed = value
        elif value is None or value == "":
            return None
        else:
            try:
                parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            except (ValueError, TypeError):
                return None
        if parsed.tzinfo is not None:
            return parsed.astimezone(timezone.utc).replace(tzinfo=None)
        return parsed
