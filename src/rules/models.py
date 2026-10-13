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
    # #72：可选"正向前提"。非空且未在代码中命中时规则不触发——用于只凭
    # pattern 语义不成立/易误报的规则（如 java-004 并发集合需多线程上下文，
    # 语义同 violation_detector 的 context_pattern）。命中才检测主 pattern。
    context_pattern: str = ""
    # #72：可选"负向排除"。命中该模式时即使主 pattern 命中也不触发——用于
    # 排除常见安全形态（如 java-001 的 getter 链、java-003 已 try-with-resources
    # 关闭的资源），降低裸正则的误报率。排除优先级高于主 pattern。
    exclude_pattern: str = ""
    # #72：context_pattern 是否做**作用域（行窗口）限定**。旧实现用 re.search 对
    # 整段 code_content 全局匹配——只要文件任一处有并发关键词，全文件的
    # new HashMap<>() 都被判 java-004（12049314 实测 71%~83% 误报）。置 True 时
    # 改为在每个主 pattern 命中行 ±window_lines 行窗口内找 context，避免把跨方法/
    # 远距离的并发信号误接到单线程局部集合上（与 violation_detector 的
    # `_context_within_window` 对齐）。仅对"上下文必须紧邻集合创建"才成立的规则
    # （如 java-004 并发集合）启用；全局语义规则（如 java-001/003 的排除）不启用。
    context_in_window: bool = False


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
