"""#36：规则装载面的"配置取值 ↔ 实际行为"闭环测试。

## 这条 issue 的形态

`AppConfig.rules` 有两个字段（`builtin_enabled` / `custom_paths`），实测**能读进来**
但 `src/` 内零代码消费它们——即"关掉内置规范""换自定义目录"两个旋钮改了什么都不生效。
同时 `RULES_CUSTOM_PATH` 只在 `.env.example` 里被文档化，`env_prefix_map` 里没有它。

本文件的判据统一为：**配了 false 就真的没有内置规则；配了目录就真的从那里装载。**

## 为什么不用 mock 断言"读了这个字段"

`mock.assert_called_with(builtin_enabled=False)` 只能证明"传参了"，证明不了
"行为变了"。所以下面每条都断言**引擎实际持有的规则集**——这是本仓在
`tests/config/test_validator.py::TestRangeChecksDelegateToPydantic` 上已经用过一次的
口径：锁行为，不锁调用形状。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from src.config.models import RulesConfig
from src.rules.engine import BUILTIN_RULES, RulesEngine

if TYPE_CHECKING:
    from pathlib import Path

BUILTIN_IDS = {rule["id"] for rule in BUILTIN_RULES}


@pytest.fixture
def custom_dir(tmp_path: Path) -> Path:
    """一个含两条自定义规则的目录（yaml + json 各一份，覆盖两种装载格式）。"""
    directory = tmp_path / "custom_rules"
    directory.mkdir()
    (directory / "one.yaml").write_text(
        """
rules:
  - id: probe-yaml-001
    name: YAML 探针规则
    description: 用于验证 custom_paths 真的被装载
    category: custom
    severity: medium
    pattern: 'PROBE_YAML_MARKER'
    message: 命中 YAML 探针
""",
        encoding="utf-8",
    )
    (directory / "two.json").write_text(
        """
{"rules": [{"id": "probe-json-001", "name": "JSON 探针规则",
            "description": "用于验证 json 也被装载", "category": "custom",
            "severity": "low", "pattern": "PROBE_JSON_MARKER",
            "message": "命中 JSON 探针"}]}
""",
        encoding="utf-8",
    )
    return directory


class TestBuiltinEnabledKnob:
    """`rules.builtin_enabled` 必须真的决定"装不装内置规则"。"""

    def test_default_config_loads_the_builtin_rules(self):
        """不传配置时的兜底路径（读 AppConfig.rules，默认 builtin_enabled=True）。"""
        engine = RulesEngine()
        loaded = {rule.id for rule in engine.get_all_rules()}
        assert loaded >= BUILTIN_IDS, "默认就必须装齐全部内置规则"

    def test_builtin_enabled_true_loads_them(self):
        engine = RulesEngine(RulesConfig(builtin_enabled=True))
        loaded = {rule.id for rule in engine.get_all_rules()}
        assert loaded >= BUILTIN_IDS

    def test_builtin_enabled_false_really_removes_all_builtin_rules(self):
        """配了 false 就**真的**一条内置规则都没有——这是本条 issue 的核心判据。

        反向断言（"loaded 与 BUILTIN_IDS 不相交"）不能省：只断言
        `len(rules) == 0` 会被"以后加了自定义目录"悄悄放过。
        """
        engine = RulesEngine(RulesConfig(builtin_enabled=False))
        loaded = {rule.id for rule in engine.get_all_rules()}
        assert loaded == set(), f"builtin_enabled=False 时不该有任何规则，实际: {loaded}"
        assert not (loaded & BUILTIN_IDS)

    def test_builtin_enabled_false_actually_changes_check_outcome(self):
        """行为级判据：同一段违规代码，关掉内置规则后不再产出违规。

        上面两条断言的是"规则集里没有"，这条断言的是"检查结果真的变了"——
        万一将来有人把内置规则旁路到另一份容器里（像旧的 `RuleEngine.register_rule`
        只 append 到自己列表、从不喂 `self._engine`），前两条会绿而这条会红。
        """
        task_data = {"development": {"commits": [{"message": "password='SuperSecret123'"}]}}

        on = RulesEngine(RulesConfig(builtin_enabled=True)).check(task_data)
        off = RulesEngine(RulesConfig(builtin_enabled=False)).check(task_data)

        assert any(v.rule_id == "security-001" for v in on)
        assert off == []


class TestCustomPathsKnob:
    """`rules.custom_paths` 必须真的决定"从哪些目录装外部规则"。"""

    def test_custom_paths_loads_yaml_and_json_from_the_directory(self, custom_dir: Path):
        engine = RulesEngine(RulesConfig(custom_paths=[str(custom_dir)]))
        assert engine.get_rule("probe-yaml-001") is not None
        assert engine.get_rule("probe-json-001") is not None

    def test_custom_rules_are_actually_applied_by_check(self, custom_dir: Path):
        """闭环到行为：自定义目录里的规则真的参与违规判定。"""
        engine = RulesEngine(RulesConfig(custom_paths=[str(custom_dir)]))
        violations = engine.check(
            {"development": {"commits": [{"message": "printf('PROBE_YAML_MARKER')"}]}}
        )
        assert any(v.rule_id == "probe-yaml-001" for v in violations)

    def test_empty_custom_paths_loads_nothing_extra(self):
        engine = RulesEngine(RulesConfig(custom_paths=[]))
        loaded = {rule.id for rule in engine.get_all_rules()}
        assert loaded == BUILTIN_IDS

    def test_nonexistent_directory_is_tolerated(self, tmp_path: Path):
        """配置指向一个不存在的目录不该让引擎构造失败（与 load_custom_rules 同口径）。"""
        engine = RulesEngine(RulesConfig(custom_paths=[str(tmp_path / "nope")]))
        assert {rule.id for rule in engine.get_all_rules()} == BUILTIN_IDS

    def test_builtin_off_and_custom_on_compose(self, custom_dir: Path):
        """两个旋钮正交：可以"关内置 + 只跑自己的规则集"。"""
        engine = RulesEngine(RulesConfig(builtin_enabled=False, custom_paths=[str(custom_dir)]))
        loaded = {rule.id for rule in engine.get_all_rules()}
        assert loaded == {"probe-yaml-001", "probe-json-001"}

    def test_multiple_paths_all_load(self, tmp_path: Path):
        first = tmp_path / "a"
        second = tmp_path / "b"
        for directory, rule_id in ((first, "multi-a"), (second, "multi-b")):
            directory.mkdir()
            (directory / "r.yaml").write_text(
                f"rules:\n  - id: {rule_id}\n    name: {rule_id}\n    pattern: 'x'\n",
                encoding="utf-8",
            )
        engine = RulesEngine(RulesConfig(custom_paths=[str(first), str(second)]))
        assert engine.get_rule("multi-a") is not None
        assert engine.get_rule("multi-b") is not None


class TestRulesEngineReadsAppConfigRules:
    """兜底路径真的落到 `AppConfig.rules`（而不是"又读了个寂寞"）。"""

    def test_no_arg_constructor_reads_the_app_config_rules(self, monkeypatch):
        """无参构造读的是 `ConfigManager().get_config().rules`，不是硬编码默认值。

        用 monkeypatch 换掉 `ConfigManager.get_config` 的返回值——这是"该字段有没有
        读者"最容易判假的形态：只要引擎真的调了它，换掉值行为就必须跟着变。
        """
        from src.config.manager import ConfigManager

        def _fake_get_config(_self: ConfigManager) -> object:
            return _stub_app_config(RulesConfig(builtin_enabled=False))

        monkeypatch.setattr(ConfigManager, "get_config", _fake_get_config)

        engine = RulesEngine()

        assert engine.get_all_rules() == []

    def test_rules_config_property_exposes_the_effective_knobs(self):
        """生效配置可被调用方/运维读回，避免"配了什么"只能靠猜。"""
        config = RulesConfig(builtin_enabled=False, custom_paths=["/tmp/x"])
        engine = RulesEngine(config)
        assert engine.rules_config is config
        assert engine.rules_config.builtin_enabled is False


def _stub_app_config(rules: RulesConfig):
    """最小 AppConfig 替身：本文件的引擎只需要 `.rules`。"""

    class _Stub:
        pass

    stub = _Stub()
    stub.rules = rules  # type: ignore[attr-defined]
    return stub
