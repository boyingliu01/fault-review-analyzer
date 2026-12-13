"""改进措施可落地性判定（ROADMAP §1）。

判据层的设计原则写在 `src/analysis/root_cause/improvement_validator.py` 的模块
docstring 里，核心是**保守**：只判能确定性判定的部分，拿不准的记 `unsure`
——**不判不通过**。理由是不对称的：误杀合理建议的代价大于放过一条空话。

因此本文件的测试分三组，对应三态：
① `VAGUE` 必须**只在整句都是空话**时命中（子串匹配会误杀"加强测试覆盖率到 80%"）；
② `ACTIONABLE` 必须同时看到"动作"与"可指认产物"；
③ 其余一律 `UNSURE`，且**不允许**任何判据把它归为 VAGUE。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "src" / "analysis" / "root_cause" / "improvement_validator.py"


@pytest.fixture(scope="module")
def mod() -> Any:
    spec = importlib.util.spec_from_file_location("improvement_validator_ut", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def validator(mod: Any) -> Any:
    return mod.ImprovementValidator()


class TestVague:
    """空话必须判 VAGUE——这是本模块存在的理由。"""

    @pytest.mark.parametrize(
        "action",
        [
            "加强测试",
            "加强测试。",
            "提高质量意识",
            "提升安全意识",
            "增强规范意识",
            "完善流程",
            "重视相关工作",
            "严格执行规范",
        ],
    )
    def test_vague_phrases_are_flagged(self, validator: Any, action: str) -> None:
        verdict = validator.validate([action])[0]
        assert verdict.verdict.value == "vague", (
            f"{action!r} 应判空泛，实测 {verdict.verdict.value}（{verdict.reason}）"
        )

    def test_awareness_with_qualifier_is_still_vague(self, validator: Any) -> None:
        """「提高 <复合限定词> 意识」仍是空话——限定词再长也不构成可指认产物。"""
        verdict = validator.validate(["提高团队代码质量意识"])[0]
        assert verdict.verdict.value == "vague", (
            "带复合限定词的意识类表述被判成非空泛——模式覆盖不全"
        )

    def test_vague_requires_whole_sentence_match(self, validator: Any) -> None:
        """**子串匹配会误杀**：这句含"加强测试"，但带具体目标，不是空话。"""
        verdict = validator.validate(["加强测试覆盖率到 80%"])[0]
        assert verdict.verdict.value != "vague", (
            "带可度量目标的表述被判成空泛——判据退化成了子串匹配"
        )


class TestActionable:
    """可落地表述应判 ACTIONABLE。"""

    @pytest.mark.parametrize(
        "action",
        [
            "新增 order_discount 表的唯一索引",
            "补充并发修改折扣缓存的单元测试",
            "把 LOCK_TIMEOUT 从 3s 调到 10s",
            "在 order_service 里为 discount_cache 的读改写加锁",
            "增加订单金额字段的非空约束",
        ],
    )
    def test_actionable_phrases_pass(self, validator: Any, action: str) -> None:
        verdict = validator.validate([action])[0]
        assert verdict.verdict.value == "actionable", (
            f"{action!r} 应判可落地，实测 {verdict.verdict.value}（{verdict.reason}）"
        )


class TestUnsure:
    """拿不准的一律 UNSURE，**绝不**判 VAGUE。"""

    @pytest.mark.parametrize(
        "action",
        [
            "建立代码评审机制",
            "和业务方对齐折扣规则",
            "复盘流程增加一个评审节点",
        ],
    )
    def test_unclear_is_unsure_not_vague(self, validator: Any, action: str) -> None:
        verdict = validator.validate([action])[0]
        assert verdict.verdict.value == "unsure", (
            f"{action!r} 拿不准，应记 unsure 交人工/LLM 复审，实测 {verdict.verdict.value}；"
            "误判为空泛会误杀合理建议"
        )


class TestSummary:
    """汇总口径：三态并列，**不给通过率**。"""

    def test_summary_keeps_three_buckets(self, validator: Any) -> None:
        verdicts = validator.validate(
            ["加强测试", "新增 order_discount 表的唯一索引", "建立代码评审机制"]
        )
        summary = validator.summarize(verdicts)
        assert summary == {
            "total": 3,
            "actionable_indices": [1],
            "vague_indices": [0],
            "unsure_indices": [2],
        }

    def test_summary_has_no_pass_rate(self, validator: Any) -> None:
        """压成百分比会诱导"跳过 unsure 就算通过"——这是设计上明确拒绝的。"""
        summary = validator.summarize(validator.validate(["加强测试"]))
        assert "pass_rate" not in summary
        assert "passed" not in summary

    def test_empty_input(self, validator: Any) -> None:
        assert validator.summarize([]) == {
            "total": 0,
            "actionable_indices": [],
            "vague_indices": [],
            "unsure_indices": [],
        }

    def test_indices_align_with_input_order(self, validator: Any) -> None:
        actions = ["加强测试", "新增 a 表的索引", "完善流程"]
        verdicts = validator.validate(actions)
        assert [v.index for v in verdicts] == [0, 1, 2]
        assert [v.verdict.value for v in verdicts] == ["vague", "actionable", "vague"]


class TestAnalyzerIntegration:
    """接入点：`RootCauseAnalyzer._to_result` 必须把判定落进结果对象。

    ROADMAP §1 明确要求"落地时必须同时给出真实调用点（CLI 或 API），否则又会长成
    下一个零读者模块"。本组测试即那条要求的判据。
    """

    def test_result_carries_improvement_review(self) -> None:
        from src.analysis.root_cause.analyzer import RootCauseAnalyzer

        result = RootCauseAnalyzer._to_result(
            {
                "problem_category": "并发问题",
                "initial_cause": "缓存并发覆盖",
                "actionable_improvements": [
                    {"type": "直接改进", "action": "加强测试", "owner": "测试组", "priority": "高"},
                    {
                        "type": "直接改进",
                        "action": "新增 order_discount 表的唯一索引",
                        "owner": "DBA",
                        "priority": "高",
                    },
                ],
            }
        )
        assert result.improvement_review["vague_indices"] == [0]
        assert result.improvement_review["actionable_indices"] == [1]

    def test_no_improvements_yields_empty_summary(self) -> None:
        from src.analysis.root_cause.analyzer import RootCauseAnalyzer

        result = RootCauseAnalyzer._to_result(
            {"problem_category": "x", "initial_cause": "y", "actionable_improvements": []}
        )
        assert result.improvement_review["total"] == 0
