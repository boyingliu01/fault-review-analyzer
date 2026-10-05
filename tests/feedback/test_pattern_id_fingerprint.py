"""#61：`pattern_id` 的语义定为**模式指纹**，且与 `name` 同一个来源。

## 病灶（实测）

`src/feedback/models.py` 原本写 `pattern_id: str = Field(default_factory=lambda:
str(uuid.uuid4()))` —— **每次构造都是新值**，字段名却叫"模式标识"。#38 只把 `name`
改成内容派生，id 仍是实例 UUID，于是：

- 同一族故障重跑一次分析 ⇒ 两个不同的 `pattern_id` ⇒ 关联不回历史模式；
- 跨批次跟踪（#51）与面板/告警去重拿它当 join 键必然失效；
- `GET /recurrences` 每次调用都给同一族发一个新 id（route 现场重算，无缓存）。

这是"字段名与语义不符 ⇒ 能骗人的字段"（同 #28 已删的 `llm.provider`）。本批定的语义是
**指纹**：`pattern_id = pattern_fingerprint(task_ids)`，与 `name` 的后缀同源。

## 判据是双向的（issue AC4）

同一模式构造两次 ⇒ 必须同值；成员集合不同 ⇒ 必须不同值。只测一个方向会放过两种相反的
错误（恒定制成常量、随机制成 uuid）。`TestOneSourceForIdAndName` 另锁"两处不再各算一遍
哈希"——那正是 #38 之后会漂移的地方。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from src.feedback.models import RecurrencePattern, pattern_fingerprint
from src.feedback.recurrence_detector import RecurrenceDetector

# 两族 + 一个无关项：阈值 0.7 下恰好产出两个复发模式
CORPUS: list[dict[str, Any]] = [
    {"task_id": "T1", "title": "数据库连接超时导致接口失败", "description": "连接池耗尽"},
    {"task_id": "T2", "title": "数据库连接超时导致接口失败", "description": "连接池耗尽"},
    {"task_id": "T3", "title": "数据库连接池超时导致接口失败", "description": "连接池耗尽"},
    {"task_id": "T4", "title": "缓存击穿导致数据库压力激增", "description": "热点 key 失效"},
    {"task_id": "T5", "title": "缓存击穿导致数据库压力激增", "description": "热点 key 失效"},
    {"task_id": "T7", "title": "登录失败次数过多被锁定", "description": "风控策略"},
]

FINGERPRINT_RE = re.compile(r"^[0-9a-f]{12}$")


def _ids_by_membership(patterns: list[RecurrencePattern]) -> dict[frozenset[str], str]:
    """把结果规范成"成员集合 → pattern_id"（列表顺序本来就可以变，比的不是它）。"""
    return {frozenset(p.task_ids): p.pattern_id for p in patterns}


class TestFingerprintIsContentDerived:
    def test_two_constructions_of_same_pattern_share_id(self) -> None:
        """修复前必红：uuid4 让两次构造拿到两个 id。"""
        first = RecurrencePattern(name="同族", task_ids=["T1", "T2"])
        second = RecurrencePattern(name="同族", task_ids=["T1", "T2"])
        assert first.pattern_id == second.pattern_id

    def test_member_order_does_not_change_id(self) -> None:
        ascending = RecurrencePattern(name="同族", task_ids=["T1", "T2", "T3"])
        descending = RecurrencePattern(name="同族", task_ids=["T3", "T2", "T1"])
        assert ascending.pattern_id == descending.pattern_id

    def test_different_membership_gives_different_id(self) -> None:
        """反方向：成员集合才是同一性，加一个成员就不是同一族。"""
        base = RecurrencePattern(name="族", task_ids=["T1", "T2"])
        grown = RecurrencePattern(name="族", task_ids=["T1", "T2", "T3"])
        assert base.pattern_id != grown.pattern_id

    def test_derived_id_is_fingerprint_not_uuid(self) -> None:
        """形态锁：12 位十六进制。uuid4 是 36 位带连字符，故这一条也在锁语义。"""
        pattern = RecurrencePattern(name="族", task_ids=["T1", "T2"])
        assert FINGERPRINT_RE.match(pattern.pattern_id), pattern.pattern_id
        assert pattern.pattern_id == pattern_fingerprint(["T1", "T2"])

    def test_explicit_id_is_never_overwritten(self) -> None:
        """调用方给了 id 就必须用它的值——补齐只发生在缺省时。"""
        pattern = RecurrencePattern(name="族", task_ids=["T1"], pattern_id="fixed-id")
        assert pattern.pattern_id == "fixed-id"


class TestDetectorSurface:
    def test_pattern_ids_are_stable_across_detector_instances(self) -> None:
        """同一份数据、换一个 detector 实例、换一次输入顺序 ⇒ id 集合一致。"""
        first = _ids_by_membership(RecurrenceDetector(similarity_threshold=0.7).detect(CORPUS))
        reordered = list(reversed(CORPUS))
        second = _ids_by_membership(RecurrenceDetector(similarity_threshold=0.7).detect(reordered))
        assert first == second, "同一复发族在两次检测里拿到不同 pattern_id"
        assert len(first) >= 2, "语料本应产出至少两个复发族"

    def test_distinct_patterns_get_distinct_ids(self) -> None:
        patterns = RecurrenceDetector(similarity_threshold=0.7).detect(CORPUS)
        assert len({p.pattern_id for p in patterns}) == len(patterns)

    def test_id_matches_membership_fingerprint(self) -> None:
        for pattern in RecurrenceDetector(similarity_threshold=0.7).detect(CORPUS):
            assert pattern.pattern_id == pattern_fingerprint(pattern.task_ids)


class TestOneSourceForIdAndName:
    def test_name_and_id_carry_the_same_fingerprint(self) -> None:
        """一个模式只该有一个身份来源：name 的后缀就是 pattern_id。"""
        for pattern in RecurrenceDetector(similarity_threshold=0.7).detect(CORPUS):
            assert pattern.name == f"复发模式 #{pattern.pattern_id}"

    def test_detector_does_not_compute_its_own_digest(self) -> None:
        """文本锁：`_pattern_name` 曾自带一份 sha256，与 id 各算各的迟早漂移。"""
        source = (
            Path(__file__).parents[2] / "src" / "feedback" / "recurrence_detector.py"
        ).read_text(encoding="utf-8")
        assert "hashlib" not in source, "检测器不应再有第二个指纹实现"
        assert "sha256" not in source
        assert "pattern_fingerprint" in source
