from __future__ import annotations

import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from loguru import logger

from src.utils.diff_utils import is_test_file, iter_added_lines_by_file

from .models import Rule, RuleViolation

if TYPE_CHECKING:
    from collections.abc import Iterator

    from src.config.models import RulesConfig

#: 可检查代码内容的上限（500KB），防止大 diff 导致正则回溯性能问题。
_MAX_CONTENT_SIZE = 500_000
#: 证据行最多保留几条（再多对人工复核没帮助，只会淹没报告）。
_MAX_EVIDENCES = 5
#: 证据行截断长度。
_EVIDENCE_LINE_CHARS = 200

#: 自定义规则文件 → `Rule` 字段的映射表 `(字段名, 缺省值)`。
#: YAML 与 JSON 共用这一份：加字段只需改这里一处。
_RULE_FIELD_DEFAULTS: tuple[tuple[str, Any], ...] = (
    ("id", ""),
    ("name", ""),
    ("description", ""),
    ("category", "custom"),
    ("severity", "medium"),
    ("pattern", ""),
    ("condition", ""),
    ("message", ""),
    ("enabled", True),
    ("context_pattern", ""),
    ("exclude_pattern", ""),
    ("context_in_window", False),
)


def _rule_fields(rule_data: dict[str, Any]) -> dict[str, Any]:
    """按 `_RULE_FIELD_DEFAULTS` 从原始字典取值（缺字段用缺省值）。"""
    return {name: rule_data.get(name, default) for name, default in _RULE_FIELD_DEFAULTS}


def _load_rules_config() -> RulesConfig:
    """取 `AppConfig.rules`——规则装载旋钮的**唯一**事实源（#36）。

    本函数是 `.rules.builtin_enabled` / `.rules.custom_paths` 的第一个（也是唯一
    一个）读者。此前它们在 `src/` 内零读者：实测能把值读进 `AppConfig`
    （`builtin_enabled=True custom_paths=['./data/rules/custom/']`），但没有任何代码
    消费它们——"关掉内置规范""换自定义目录"两个旋钮改了什么都不生效。

    走 `ConfigManager()` 而不是 `os.getenv`：环境变量覆盖（含新增的
    `RULES_CUSTOM_PATH`）、仓库根 config.yaml 兜底、`.env` 解析三件事都归
    `ConfigManager` 一处，旁路读 env 正是"M5-3 判过的假配置"。
    """
    from src.config.manager import ConfigManager

    return ConfigManager().get_config().rules


def _parse_custom_paths(raw: str) -> list[str]:
    """把 `RULES_CUSTOM_PATH` 拆成路径列表（逗号或分号分隔，忽略空项）。

    单元素时容忍有/无尾分隔符——`RULES_CUSTOM_PATH=./data/rules/custom/` 这种
    以 `/` 结尾的写法极常见，绝不能靠 `split(",")` 的巧合。
    """
    return [item.strip() for item in re.split(r"[,;]", raw) if item.strip()]


BUILTIN_RULES: list[dict] = [
    {
        "id": "security-001",
        "name": "敏感信息泄露",
        "description": "检测代码中是否包含敏感信息如密码、令牌、密钥等",
        "category": "security",
        "severity": "critical",
        # 只匹配明确的凭证类变量名；旧正则含裸词 key|token，IGNORECASE
        # 下 cacheKey/KEY 等普通变量名大量误报（修正前 41/181 单命中，
        # 证据全为变量名，如 11964009）。要求值长度 >=6 以过滤占位符。
        # 2026-09 复核修正（181 单中 12 条敏感信息认定经逐条人工复核
        # 全为误报后收紧）：
        # 1. 值字符类排除空白与代码结构字符 ( ) { } , ;——消除跨引号
        #    假阳性（如 "&token=").append(getToken())、console.log('FCM
        #    Token:', x) 跨行吞到下一个引号的匹配）；
        # 2. value_exclude 过滤点分配置键路径（如 PWD_EXPIRE_DAYS =
        #    "ecare.user.pwd.expire-days"、APP_SECRET = "uc.appSecret"
        #    是配置键名常量，不是凭证本身）；eyJ 开头的 JWT 不受影响。
        "pattern": (
            r"\b(password|passwd|pwd|secret|token|api_?key|access_?key"
            r"|secret_?key|private_?key|auth_?token|app_?secret)\w*"
            r"\s*[:=]\s*['\"]([^\s'\"(){},;]{6,})['\"]"
        ),
        "flags": re.IGNORECASE,
        "message": "检测到敏感信息硬编码",
        "options": {
            "value_group": 2,
            "value_exclude": r"^(?!eyJ)(?:[a-z0-9_-]+\.){1,}[a-z0-9_-]+$",
        },
    },
    {
        "id": "security-002",
        "name": "SQL注入风险",
        "description": "检测是否存在SQL注入风险",
        "category": "security",
        "severity": "high",
        "pattern": r"(execute|exec|cursor\.execute)\s*\(\s*['\"].*\%s.*['\"]",
        "message": "存在SQL注入风险，建议使用参数化查询",
    },
    {
        "id": "code-001",
        "name": "未处理异常",
        "description": "检测是否有未捕获的异常",
        "category": "code",
        "severity": "medium",
        "pattern": r"except\s*:(\s*\n\s*(?!raise|return|pass))",
        "message": "检测到空的异常捕获",
    },
    {
        "id": "code-002",
        "name": "过长函数",
        "description": "检测函数是否过长",
        "category": "code",
        "severity": "low",
        "condition": "lines > 100",
        "message": "函数行数超过100行，建议拆分",
    },
    {
        "id": "perf-001",
        "name": "循环内字符串拼接",
        "description": "检测循环内是否使用字符串拼接",
        "category": "performance",
        "severity": "medium",
        "pattern": r"for\s+.*:\s*\n\s*[\+\=].*\+",
        "message": "循环内字符串拼接会影响性能，建议使用join",
    },
    {
        "id": "perf-002",
        "name": "N+1查询",
        "description": "检测是否存在N+1查询问题",
        "category": "performance",
        "severity": "high",
        "pattern": r"for\s+\w+\s+in\s+\w+:\s*\n\s*.*\.query\(",
        "message": "检测到循环内查询，可能存在N+1问题",
    },
    # ------------------------------------------------------------------
    # 以下 9 条原住在 `src/rules/builtin/{java,database}_rules.yaml`，但那份 YAML
    # **从来没有读者**（`_load_builtin_rules()` 读的是本常量），同一职责有三份
    # 事实源；而 YAML 表达不了 `flags` / `options`（security-001 的正则 flag 与
    # 捕获组排除项），也不能被 `AdvancedRule._load_builtin_rules()` 消费。
    # #36 的处置是"能配就必须被读，否则删"：把 YAML 里这份**唯一**的规则集
    # 并进常量（唯一事实源），删掉那两份零读者 YAML，并由
    # `tests/rules/test_builtin_rules_contract.py` 锁住"每条规则的 flags/options
    # 不被丢字段"。
    # ------------------------------------------------------------------
    {
        "id": "java-001",
        "name": "空指针未防御",
        "description": "方法返回值未判空直接调用，潜在 NullPointerException",
        "category": "code",
        "severity": "high",
        "pattern": r"\w+\.\w+\(\)\.\w+",
        # #72：裸正则命中几乎任何链式调用，getter 链（getX()/isX()/hasX()）按
        # 约定通常判空安全，先负向排除，降低 12049314 这类 getter 链误报。
        "exclude_pattern": r"\w+\.(get|is|has|contains|find|query)\w+\(\)\.\w+",
        "message": "链式调用未判空，可能引发 NullPointerException",
    },
    {
        "id": "java-002",
        "name": "吞异常",
        "description": "catch 块中仅 e.printStackTrace() 或为空，异常被静默吞掉",
        "category": "code",
        "severity": "high",
        "pattern": r"catch\s*\(.*\)\s*\{\s*(e\.printStackTrace\(\);?\s*)?\}",
        "message": "异常被吞掉，应至少记录日志或重新抛出",
    },
    {
        "id": "java-003",
        "name": "资源未关闭",
        "description": "InputStream/Connection 等资源未在 finally 或 try-with-resources 中关闭",
        "category": "code",
        "severity": "medium",
        "pattern": r"new\s+(FileInputStream|FileOutputStream|Connection|Statement|ResultSet)\s*\(",
        # #72：裸正则只认"创建资源"不看"是否关闭"，对已用 try-with-resources
        # 或显式 close() 管理的资源误报。命中关闭形态即负向排除。
        "exclude_pattern": r"try\s*\(|\.close\s*\(",
        "message": "资源应通过 try-with-resources 管理以确保关闭",
    },
    {
        "id": "java-004",
        "name": "使用非线程安全集合",
        "description": "多线程环境下使用 HashMap/ArrayList 等非线程安全集合",
        "category": "concurrency",
        "severity": "high",
        # 负向 lookbehind 排除 ConcurrentHashMap/CopyOnWrite*（旧裸正则把线程安全
        # 集合的子串当成 HashMap/ArrayList 误判，#72）；context_pattern 要求多线程
        # 上下文，单线程方法内局部集合不再误报。
        "pattern": r"\bnew\s+(?<!Concurrent)(?<!CopyOnWrite)(HashMap|ArrayList|LinkedList)\s*<",
        # 并发信号词表与 violation_detector 的 non_thread_safe_collection 对齐
        # （已验证可命中 Executors.newFixedThreadPool 等）。不含线程安全集合名。
        "context_pattern": (
            r"\b(Thread|Runnable|Callable|synchronized|Executors?Service?"
            r"|ThreadPoolExecutor|ThreadPoolTaskExecutor|newFixedThreadPool"
            r"|newCachedThreadPool|@Async|parallelStream|CompletableFuture"
            r"|ForkJoin|CountDownLatch|Semaphore|Atomic\w+|volatile)\b"
        ),
        # #72：并发上下文必须**紧邻**集合创建才有意义（跨方法/远距离的并发
        # 信号不能判同一方法内的单线程局部集合违规）。置 True 启用行窗口限定，
        # 与 violation_detector 对齐，避免同文件全局匹配误报。
        "context_in_window": True,
        "message": "多线程场景下应使用 ConcurrentHashMap / CopyOnWriteArrayList",
    },
    {
        "id": "java-005",
        "name": "System.out.println 调试代码残留",
        "description": "生产代码中残留 System.out.println 调试输出",
        "category": "code",
        "severity": "low",
        "pattern": r"System\.out\.println\s*\(",
        "message": "请移除 System.out.println，改用 SLF4J 日志框架",
    },
    {
        "id": "db-001",
        "name": "SQL 注入风险（字符串拼接）",
        "description": "SQL 语句通过字符串拼接构造，存在 SQL 注入漏洞",
        "category": "security",
        "severity": "critical",
        "pattern": r'(executeQuery|executeUpdate|execute)\s*\(\s*".*\+',
        "message": "SQL 语句不应拼接外部输入，请使用 PreparedStatement 参数化查询",
    },
    {
        "id": "db-002",
        "name": "SELECT * 查询",
        "description": "使用 SELECT * 会查询不必要的字段，影响性能",
        "category": "performance",
        "severity": "low",
        "pattern": r"SELECT\s+\*\s+FROM",
        "message": "避免 SELECT *，明确列出所需字段以提升查询性能",
    },
    {
        "id": "db-003",
        "name": "循环内数据库查询（N+1）",
        "description": "在循环体内执行数据库查询，导致 N+1 问题",
        "category": "performance",
        "severity": "high",
        "pattern": r"for\s+.*:\s*\n.*\.(query|find|select|fetch)\(",
        "message": "循环内查询会引发 N+1 问题，应改用批量查询或 JOIN",
    },
    {
        "id": "db-004",
        "name": "索引列上使用函数",
        "description": "WHERE 子句对索引列使用函数导致全表扫描",
        "category": "performance",
        "severity": "medium",
        "pattern": r"WHERE\s+(DATE|YEAR|MONTH|UPPER|LOWER|SUBSTRING)\s*\(",
        "message": "在索引列上使用函数会使索引失效，导致全表扫描",
    },
]


class RulesEngine:
    """规则引擎：**唯一**的规则装载入口（#36）。

    装载口径只有一套，且与 `AppConfig.rules` 一一对应：

    - `builtin_enabled=False` ⇒ 真的不装任何内置规则（此前该旋钮零读者）；
    - `custom_paths` ⇒ 逐个目录读取外部规则（此前 `load_custom_rules()` 需调用方
      显式传目录，而产线从不调用它，于是"换自定义目录"改了什么都不生效）。

    两个旋钮都由此闭环，并由 `tests/rules/test_reuse_config_loading.py` 用
    "配置取值 ↔ 实际行为"的双向用例钉住。

    不传 `rules_config` 时从 `ConfigManager()` 读 `AppConfig.rules`——这是
    `AppConfig.rules` 唯一的真实读者。要**跳过**配置（测试里只想拿内置规则、
    或调用方自带规则集）就显式传一个 `RulesConfig()` 默认实例。
    """

    def __init__(self, rules_config: Any | None = None) -> None:
        self._rules: dict[str, Rule] = {}
        if rules_config is None:
            rules_config = _load_rules_config()
        self._rules_config = rules_config
        if getattr(rules_config, "builtin_enabled", True):
            self._load_builtin_rules()
        for raw_path in getattr(rules_config, "custom_paths", None) or []:
            self.load_custom_rules(Path(raw_path))

    @property
    def rules_config(self) -> Any:
        """生效的规则装载配置（便于调用方/测试断言旋钮真被读了）。"""
        return self._rules_config

    def _load_builtin_rules(self) -> None:
        """Load built-in rules."""
        for rule_data in BUILTIN_RULES:
            rule = Rule(
                id=rule_data["id"],
                name=rule_data["name"],
                description=rule_data["description"],
                category=rule_data["category"],
                severity=rule_data["severity"],
                pattern=rule_data.get("pattern", ""),
                condition=rule_data.get("condition", ""),
                message=rule_data.get("message", ""),
                flags=rule_data.get("flags", re.IGNORECASE),
                options=rule_data.get("options", {}),
                context_pattern=rule_data.get("context_pattern", ""),
                exclude_pattern=rule_data.get("exclude_pattern", ""),
                context_in_window=rule_data.get("context_in_window", False),
            )
            self._rules[rule.id] = rule

    def load_custom_rules(self, rules_path: Path) -> int:
        """Load custom rules from YAML/JSON files."""
        count = 0
        if not rules_path.exists():
            return count

        for file_path in rules_path.glob("*.yaml"):
            count += self._load_rules_from_yaml(file_path)
        for file_path in rules_path.glob("*.json"):
            count += self._load_rules_from_json(file_path)

        return count

    def _add_rules_from_data(self, data: Any) -> int:
        """把已解析的 YAML/JSON 数据里的 rules 装载进 `self._rules`，返回条数。

        YAML 与 JSON 走**同一份**字段映射表：两个加载器此前各写一遍一模一样的
        14 行 `Rule(...)` 构造，任意一侧加字段都会漏掉另一侧（实测 YAML 侧加
        `context_in_window` 时就有过一次）。
        """
        if not data or "rules" not in data:
            return 0
        for rule_data in data["rules"]:
            rule = Rule(
                **_rule_fields(rule_data),
            )
            if rule.id:
                self._rules[rule.id] = rule
        return len(data["rules"])

    def _load_rules_from_yaml(self, file_path: Path) -> int:
        """Load rules from YAML file."""
        try:
            import yaml

            with file_path.open(encoding="utf-8") as f:
                return self._add_rules_from_data(yaml.safe_load(f))
        except Exception as e:
            logger.error(f"Failed to load rules from {file_path}: {e}")
            return 0

    def _load_rules_from_json(self, file_path: Path) -> int:
        """Load rules from JSON file."""
        try:
            with file_path.open(encoding="utf-8") as f:
                return self._add_rules_from_data(json.load(f))
        except Exception as e:
            logger.error(f"Failed to load rules from {file_path}: {e}")
            return 0

    def get_rule(self, rule_id: str) -> Rule | None:
        """Get a rule by ID."""
        return self._rules.get(rule_id)

    def get_all_rules(self) -> list[Rule]:
        """Get all loaded rules."""
        return list(self._rules.values())

    def get_rules_by_category(self, category: str) -> list[Rule]:
        """Get rules by category."""
        return [r for r in self._rules.values() if r.category == category]

    @staticmethod
    def _commit_parts(commit: dict[str, Any]) -> list[str]:
        """单个 commit 的可检查内容：有 diff 取新增行（跳过测试文件），否则降级取 message。"""
        diff = commit.get("diff", "")
        if not diff:
            # 降级：使用commit message
            return [commit.get("message", "")]
        return [
            added
            for file_path, added in iter_added_lines_by_file(diff)
            if not is_test_file(file_path)
        ]

    @staticmethod
    def _collect_dev_content(dev: dict[str, Any]) -> list[str]:
        """从 development 段收集可检查的代码内容（diff 新增行 / 降级 commit message / 新代码）。"""
        code_parts: list[str] = []
        # 首先尝试从commits中获取diff（按文件段拆分，只取新增行）
        for commit in dev.get("commits", []):
            code_parts.extend(RulesEngine._commit_parts(commit))
        # code_changes 只检测新代码；old_content 是变更前代码，
        # 混入会把"被删除的代码"误判为本次引入的违规
        for change in dev.get("code_changes", []):
            new_content = change.get("new_content", "")
            if new_content and not is_test_file(change.get("file_path", "")):
                code_parts.append(new_content)
        return code_parts

    @staticmethod
    def _collect_code_content(task_data: dict[str, Any]) -> str:
        """把 task_data 里所有可检查的代码内容拼成一段（限 500KB）。"""
        dev = task_data.get("development")
        code_parts = RulesEngine._collect_dev_content(dev) if isinstance(dev, dict) else []
        # 使用 join 代替 += 拼接，限制总大小
        return "\n".join(code_parts)[:_MAX_CONTENT_SIZE]

    def _context_gate_passes(self, rule: Rule, code_content: str) -> bool:
        """`context_pattern` 正向前提：代码里没有该上下文时不触发。

        #72：防 java-004 这类仅凭创建集合就误判的规则在单线程场景误报。
        """
        if not rule.context_pattern:
            return True
        if not rule.context_in_window:
            return bool(re.search(rule.context_pattern, code_content, rule.flags))
        # 作用域限定：只在主 pattern 命中行 ±窗口内找 context，
        # 避免同文件全局匹配把远距离并发信号误接到单线程集合
        # （12049314 实测 71%~83% 误报，见 #72）。
        return self._context_in_window(rule.pattern, rule.context_pattern, code_content, rule.flags)

    @staticmethod
    def _excluded(rule: Rule, code_content: str) -> bool:
        """`exclude_pattern` 负向排除：命中即不触发。

        #72：防 java-001 getter 链、java-003 已关闭资源等安全形态误报。
        """
        if not rule.exclude_pattern:
            return False
        return bool(re.search(rule.exclude_pattern, code_content, rule.flags))

    def _should_scan(self, rule: Rule, code_content: str) -> bool:
        """该规则是否要在当前内容上跑主 pattern：启用 + 过正向前提 + 未被负向排除。"""
        if not rule.enabled or not rule.pattern:
            return False
        return self._context_gate_passes(rule, code_content) and not self._excluded(
            rule, code_content
        )

    def _rule_violation(self, rule: Rule, code_content: str) -> RuleViolation | None:
        """单条规则对当前内容的判定结果；不触发返回 None。"""
        if not self._should_scan(rule, code_content):
            return None
        evidence = self._match_with_context(rule, code_content)
        if not evidence:
            return None
        return RuleViolation(
            rule_id=rule.id,
            rule_name=rule.name,
            severity=rule.severity,
            message=rule.message,
            evidence=evidence,
        )

    def check(self, task_data: dict[str, Any]) -> list[RuleViolation]:
        """Check task data against all rules.

        优先检查代码diff内容，如果没有diff则降级到检查commit message。
        diff 只检测新增行（+ 行）：删除行是本次被移除的代码、上下文行
        是未变更的历史代码，混入会把历史/已删除代码误判为本次引入的违规。

        按"检查单元"（diff 文件段 / code_change 文件）扫描并跳过
        测试/mock 文件：其中的 mock 凭证、示例值不部署到生产，不构成
        生产环境违规（如 11964009 在 __tests__/DeepLink.test.js 中的
        mock token 被误判为敏感信息硬编码）。
        """
        code_content = self._collect_code_content(task_data)
        violations: list[RuleViolation] = []
        for rule in self._rules.values():
            violation = self._rule_violation(rule, code_content)
            if violation is not None:
                violations.append(violation)
        return violations

    @staticmethod
    def _context_in_window(
        pattern: str,
        context_pattern: str,
        code_content: str,
        flags: int,
        window_lines: int = 60,
    ) -> bool:
        """#72：主 pattern 命中处**相邻窗口**内是否存在 context 信号。

        与 violation_detector._context_within_window 语义对齐：对每个主 pattern
        命中行，只在其上/下 window_lines 行窗口内找 context，任一命中返回 True。
        解决 java-004 旧全局 re.search 把同文件远距离并发信号误接到单线程局部
        集合的误报（12049314 实测 71%~83% 集合在并发窗口之外）。
        """
        lines = code_content.splitlines()
        try:
            for m in re.finditer(pattern, code_content, flags):
                match_line = code_content.count("\n", 0, m.start())
                lo = max(0, match_line - window_lines)
                hi = min(len(lines), match_line + window_lines + 1)
                window_text = "\n".join(lines[lo:hi])
                if re.search(context_pattern, window_text, flags):
                    return True
        except re.error:
            return False
        return False

    @staticmethod
    def _evidence_line(code_content: str, start: int, end: int) -> str:
        """取匹配区间所在的整行（去掉首尾空白），超长截断。"""
        line_start = code_content.rfind("\n", 0, start) + 1
        line_end = code_content.find("\n", end)
        if line_end == -1:
            line_end = len(code_content)
        return code_content[line_start:line_end].strip()[:_EVIDENCE_LINE_CHARS]

    @staticmethod
    def _group_value(match: re.Match[str], value_group: Any) -> str:
        """取指定捕获组的值；组不存在或超出 lastindex 时返回空串。"""
        if not match.lastindex:
            return ""
        if match.lastindex < value_group:
            return ""
        return match.group(value_group) or ""

    @staticmethod
    def _value_excluded(
        match: re.Match[str], value_group: Any, value_exclude: str | None, flags: int
    ) -> bool:
        """`options.value_group` + `options.value_exclude` 的捕获组后置排除。

        如 security-001 排除点分配置键路径误报：取值命中 exclude 正则时该匹配不算违规。
        两个旋钮缺一即不做后置排除；捕获组取不到值也算"不排除"。
        """
        if not value_group or not value_exclude:
            return False
        value = RulesEngine._group_value(match, value_group)
        if not value:
            return False
        return bool(re.fullmatch(value_exclude, value, flags))

    @staticmethod
    def _finditer_safe(rule: Rule, code_content: str) -> Iterator[re.Match[str]]:
        """按规则 flags 迭代匹配；非法正则只告警、返回空迭代（不中断整轮扫描）。"""
        try:
            yield from re.finditer(rule.pattern, code_content, rule.flags)
        except re.error as e:
            logger.warning(f"规则 {rule.id} 正则执行失败: {e}")

    @staticmethod
    def _evidence_of(
        match: re.Match[str],
        code_content: str,
        value_group: Any,
        value_exclude: str | None,
        flags: int,
    ) -> str:
        """单次匹配的证据行；被 value_exclude 排除或所在行为空时返回空串。"""
        if RulesEngine._value_excluded(match, value_group, value_exclude, flags):
            return ""
        return RulesEngine._evidence_line(code_content, match.start(), match.end())

    @staticmethod
    def _match_with_context(rule: Rule, code_content: str) -> list[str]:
        """正则匹配并返回带上下文的证据行（最多5条）。

        旧实现用 re.findall + str(m)：带分组的 pattern 只返回分组元组，
        证据沦为裸关键词（如 ['KEY','key',...]），无法复核。此处改为
        返回完整匹配所在的代码行；每条规则使用自己的 flags。

        规则可通过 options.value_group + options.value_exclude 对命中的
        捕获组做后置排除（如 security-001 排除点分配置键路径误报）。
        """
        evidences: list[str] = []
        options = rule.options or {}
        value_group = options.get("value_group")
        value_exclude = options.get("value_exclude")
        for m in RulesEngine._finditer_safe(rule, code_content):
            line = RulesEngine._evidence_of(m, code_content, value_group, value_exclude, rule.flags)
            if line:
                evidences.append(line)
            if len(evidences) >= _MAX_EVIDENCES:
                break
        return evidences
