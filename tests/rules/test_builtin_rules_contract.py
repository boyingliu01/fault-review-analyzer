"""内置规则的完整性契约（#36）。

## 为什么要单独锁这个

`_load_builtin_rules()` 从 `BUILTIN_RULES` 常量逐字段**显式**构造 `Rule`，
只取 `pattern / condition / message / flags / options` 六项中的若干。

于是存在一类静默失败：常量里写了某字段，装载时**没被读**——规则照装、检查照跑，
只是那条规则悄悄少了个约束。这正是 `security-001` 最危险的形态：

- 丢了 `flags: re.IGNORECASE` ⇒ `PASSWORD = 'x'` 这种全大写写法不再命中；
- 丢了 `options.value_exclude` ⇒ 点分配置键路径（`PWD_EXPIRE_DAYS =
  "ecare.user.pwd.expire-days"`）重新变成误报——那正是 2026-09 复核逐条人工
  排除掉的 12 条误报。

## 为什么不能改成"读 YAML"

#36 的备选方案是"让内置规则读 `src/rules/builtin/*.yaml`"，**已实测否决**：

1. `yaml.safe_dump({"rules": BUILTIN_RULES})` 当场抛
   `RepresenterError: cannot represent an object re.IGNORECASE` —— 编译后的正则 flag
   对象**根本写不进 YAML**；
2. 那两份 YAML 的 9 条规则（java-* / db-*）与常量的 6 条 id **零重叠**，
   改读 YAML 等于把 `security-001` 整条换掉；
3. 即使把 flags 降级成字符串，`options` 这个嵌套 dict 也还得靠装载器单独认，
   而 `AdvancedRule._load_builtin_rules()` 连 `flags`/`options` 参数都不接。

⇒ 处置：**保留 Python 常量做唯一事实源**，把那 9 条 YAML 规则并进常量，
删掉两份零读者 YAML。本文件锁住"合并后没有丢字段"。
"""

from __future__ import annotations

import re

from src.rules.engine import BUILTIN_RULES, RulesEngine

#: 从 YAML 迁进常量的规则（原 src/rules/builtin/{java,database}_rules.yaml）。
MIGRATED_FROM_YAML = {
    "java-001",
    "java-002",
    "java-003",
    "java-004",
    "java-005",
    "db-001",
    "db-002",
    "db-003",
    "db-004",
}

#: 常量里必须存在的字段名（装载器会读的六项 + rule 身份四项）。
_REQUIRED_KEYS = {"id", "name", "description", "category", "severity", "message"}


class TestBuiltinConstantIntegrity:
    def test_all_builtin_rules_still_present_after_the_merge(self):
        """合并 YAML 规则进常量后，两份来源的 id 都还在——一条都不能少。"""
        ids = {rule["id"] for rule in BUILTIN_RULES}
        assert ids >= MIGRATED_FROM_YAML, f"迁移的规则丢了: {MIGRATED_FROM_YAML - ids}"
        assert "security-001" in ids

    def test_no_duplicate_ids(self):
        """重复 id 会让后一条静默覆盖前一条（`_rules` 是 dict）。"""
        ids = [rule["id"] for rule in BUILTIN_RULES]
        assert len(ids) == len(set(ids)), f"内置规则 id 重复: {ids}"

    def test_every_rule_declares_the_loader_read_keys(self):
        for rule in BUILTIN_RULES:
            missing = _REQUIRED_KEYS - rule.keys()
            assert not missing, f"{rule.get('id')} 缺字段 {missing}"

    def test_every_rule_has_a_pattern_or_a_condition(self):
        """既无 pattern 也无 condition 的规则在 `check()` 里永远不触发——假规则。"""
        for rule in BUILTIN_RULES:
            assert rule.get("pattern") or rule.get("condition"), (
                f"{rule['id']} 既无 pattern 也无 condition，永远不会命中"
            )

    def test_patterns_compile(self):
        """正则能编译（`flags` 是编译期对象，写错类型在这里就会红）。"""
        for rule in BUILTIN_RULES:
            pattern = rule.get("pattern")
            if pattern:
                re.compile(pattern, rule.get("flags", re.IGNORECASE))


class TestSecurity001FieldsSurviveLoading:
    """`flags` / `options` 这两个 YAML 表达不了的字段必须活着走到 `Rule` 上。"""

    def test_flags_are_carried_onto_the_loaded_rule(self):
        engine = RulesEngine()
        rule = engine.get_rule("security-001")
        assert rule is not None
        assert rule.flags & re.IGNORECASE, "security-001 丢了 IGNORECASE ⇒ 全大写写法漏报"

    def test_options_are_carried_onto_the_loaded_rule(self):
        engine = RulesEngine()
        rule = engine.get_rule("security-001")
        assert rule is not None
        assert rule.options.get("value_group") == 2
        assert rule.options.get("value_exclude")

    def test_every_declared_field_lands_on_the_rule_object(self):
        """逐条比对：常量里写了什么，装载后的 `Rule` 上就得有什么。

        这条是"通用防丢字段"，比上面两条硬编码 security-001 更耐久：
        以后新增带 `flags`/`options` 的规则若装载器不认，这里立刻红。
        """
        engine = RulesEngine()
        for declared in BUILTIN_RULES:
            loaded = engine.get_rule(declared["id"])
            assert loaded is not None, f"{declared['id']} 未被装载"
            for key, value in declared.items():
                actual = getattr(loaded, key, None)
                assert actual == value, (
                    f"{declared['id']} 的 {key} 装载后 != 常量值（{actual!r} != {value!r}）"
                )


class TestConditionOnlyRule:
    """`code-002` 只有 condition 没有 pattern —— 它是否参与检查要说清楚。"""

    def test_condition_only_rule_is_loaded_but_never_fires_by_pattern(self):
        """装载面保留它，但 `check()` 只跑 pattern 规则。（#36 AC1 已覆盖装载面；
        让 condition 真正执行是另一件事，本文件只锁"不会静默变成假的 pattern 规则"。）
        """
        engine = RulesEngine()
        rule = engine.get_rule("code-002")
        assert rule is not None
        assert rule.pattern == ""
        assert rule.condition == "lines > 100"

    def test_check_only_reports_pattern_rules(self):
        """`check()` 的输出来自 pattern 匹配；condition-only 规则不产出违规。"""
        engine = RulesEngine()
        violations = engine.check({"development": {"commits": [{"message": "noop"}]}})
        assert not any(v.rule_id == "code-002" for v in violations)
