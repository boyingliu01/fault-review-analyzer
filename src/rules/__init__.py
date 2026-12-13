"""规则引擎模块

⚠️ 本包曾另有一套"增强规则引擎"（`engine_enhanced.py` + `advanced_models.py` +
`condition_evaluator.py`：结构化条件、评估结果包装、watchdog 规则热重载）。issue #65
把读者判定从"名字撞上了"改成"可归因证据"后实测：它在 `src/` 内**零读者**，过去只靠
`check`/`create`/`load_custom_rules` 这些**别人家的同名符号**顶命。`docs/ARCHITECTURE.md`
早就写明 `EnhancedRulesEngine.load_custom_rules()` 不在生产调用链上，本次据此删除，
`[rules-watch]` extra 与其 mypy override 同批退场（留着就是"为一个不存在的调用点声明
依赖"，#44 要治的病）。
**规则装载的唯一入口是 `RulesEngine`**（#36：内置规则事实源 = `engine.py::BUILTIN_RULES`，
外部目录由 `RULES_CUSTOM_PATH` 决定）。将来要做热重载，先写清"哪个入口调用它"再重建。
"""

from .engine import RulesEngine
from .models import Rule, RuleCheckResult, RulesConfig, RuleViolation

__all__ = [
    "Rule",
    "RuleViolation",
    "RuleCheckResult",
    "RulesConfig",
    "RulesEngine",
]
