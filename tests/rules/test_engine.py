"""Tests for the rules engine.

#36 清理说明：本文件原有的 `TestViolation` / `TestRule` / `TestRuleEngine`（单数
`RuleEngine`）/ `TestRuleSeverity` / `TestRuleResult` / `TestEngineConfig` 六个类，
锁的是 `engine.py` 里一层"向后兼容垫片"——`RuleEngine`（单数）、`Violation`、
`RuleResult`、`RuleSeverity` 和一个 monkey-patch 上去的 `Rule.execute`。

那层垫片**没有生产消费者**（`src/` 与 `scripts/` 全仓零构造），而且 `RuleEngine`
的 `register_rule()` 只 append 到自己的 `self.rules`、**从不喂** `self._engine`
——用它注册的规则对实际检查毫无作用，是"写了看起来生效、实际不生效"的又一例。

按 #36 的统一判据（"能配就必须被读，否则删"）已整层删除，对应的测试也一并删除；
真正被生产链路使用的 `RulesEngine` 的行为锁在 `tests/test_rules_engine.py`（内置
规则装载、自定义目录、检查语义）与 `tests/rules/` 下的三个专项文件（安全规则回归、
内置规则契约、配置装载闭环）。
"""

from src.rules.engine import BUILTIN_RULES, RulesEngine


class TestRulesEngineBasics:
    """`RulesEngine` 的最小可用性（详细语义见同目录其余文件）。"""

    def test_engine_loads_builtin_rules_by_default(self):
        engine = RulesEngine()
        assert len(engine.get_all_rules()) == len(BUILTIN_RULES)

    def test_get_rule_by_id(self):
        engine = RulesEngine()
        rule = engine.get_rule("security-001")
        assert rule is not None
        assert rule.id == "security-001"

    def test_get_rule_missing_returns_none(self):
        assert RulesEngine().get_rule("definitely-not-a-rule") is None

    def test_get_rules_by_category(self):
        engine = RulesEngine()
        rules = engine.get_rules_by_category("security")
        assert rules
        assert all(rule.category == "security" for rule in rules)

    def test_removed_backward_compat_layer_is_gone(self):
        """垫片整层删除后不该"复活"——它们的存在会让人以为注册的规则生效了。"""
        import src.rules.engine as engine_module

        for name in ("RuleEngine", "Violation", "RuleResult", "RuleSeverity"):
            assert not hasattr(engine_module, name), f"{name} 是零生产消费者的兼容垫片"

    def test_rule_has_no_monkey_patched_execute(self):
        """`Rule.execute` 的 monkey-patch 同样已删（它在 `Rule` dataclass 上凭空造方法）。"""
        from src.rules.models import Rule

        assert not hasattr(Rule, "execute")
