import re
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Rule:
    """Represents a rule definition."""

    id: str
    name: str
    description: str
    category: str = ""
    severity: str = "medium"
    pattern: str = ""
    condition: str = ""
    message: str = ""
    enabled: bool = True
    # 正则匹配 flags；默认 IGNORECASE 保持历史行为，个别规则可覆写
    # （如弱加密等大小写敏感的检测，与 violation_detector 的
    # per-pattern flags 机制对齐）
    flags: int = re.IGNORECASE
    check_function: Any = None  # Backward compat: old-style check function
    options: dict[str, Any] = field(default_factory=dict)  # Backward compat


@dataclass
class RuleViolation:
    """Represents a rule violation."""

    rule_id: str
    rule_name: str
    severity: str
    message: str
    evidence: list[str] = field(default_factory=list)
    location: str = ""


@dataclass
class RuleCheckResult:
    """Result of rule checking."""

    task_id: int
    violations: list[RuleViolation] = field(default_factory=list)
    passed: bool = True
    summary: str = ""


@dataclass
class RulesConfig:
    """规则引擎的装载参数（**不入 AppConfig**）。

    规则装载的配置面只有一处：`src.config.models.RulesConfig`（`AppConfig.rules`），
    字段名是 `builtin_enabled` / `custom_paths`（复数列表）。本类是同名的
    **dataclass 影子**，字段名与语义都与那份对不上（`custom_path` 单数、多一个
    `cache_enabled`），且全仓零生产消费者——留着就是"M5-3 判过的假配置"的另一种
    形态：两个同名类型，改错一个不生效还查不出来。保留仅为兼容既有导入，
    **不要**在此新增字段；规则装载一律读 `AppConfig.rules`。
    """

    builtin_enabled: bool = True
    custom_path: str = "./data/rules/custom/"
    cache_enabled: bool = True
