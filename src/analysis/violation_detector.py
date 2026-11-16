"""违规检测器 - 检测故障单是否涉及规范违规"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from loguru import logger

from src.core.models import ViolationDetection

if TYPE_CHECKING:
    from src.knowledge.manager import StandardsManager

VIOLATION_PATTERNS: dict[str, dict[str, Any]] = {
    # === Java编码规范 ===
    "empty_catch": {
        "pattern": r"catch\s*\([^)]+\)\s*\{\s*\}",
        "category": "java_coding",
        "subcategory": "异常处理",
        "description": "捕获异常后不做任何处理（J000096）",
        "rule_id": "J000096",
    },
    "print_stack_trace": {
        "pattern": r"\.printStackTrace\s*\(\)",
        "category": "java_coding",
        "subcategory": "异常处理",
        "description": "使用printStackTrace输出异常（应使用Logger，J000095）",
        "rule_id": "J000095",
    },
    "database_connection_leak": {
        "pattern": r"(Connection|Statement|ResultSet|PreparedStatement).*getConnection\(\)",
        "category": "java_coding",
        "subcategory": "资源管理",
        "description": "数据库连接未关闭（J000043）",
        "rule_id": "J000043",
    },
    "non_thread_safe_collection": {
        # 负向 lookbehind 排除 ConcurrentHashMap / CopyOnWriteArrayList /
        # CopyOnWriteHashSet：它们以 HashMap/ArrayList/HashSet 结尾，旧裸正则
        # 会把「已用线程安全集合」经子串反向误判成「用了非线程安全集合」
        # （12049314 的 new ConcurrentHashMap<>() 即被 J000025 误报）。
        "pattern": r"\b(new\s+)?(?<!Concurrent)(?<!CopyOnWrite)(HashMap|ArrayList|HashSet)<",
        # 集合创建本身不构成违规，只有处于多线程上下文时才违反 J100114；
        # 旧逻辑不看上下文导致大量单线程场景误报（修正前 16/181 单命中
        # 多数不可信）。context_pattern 命中才检测主 pattern。
        # 注意：并发信号**不含**线程安全集合名（ConcurrentHashMap/CopyOnWrite*/
        # BlockingQueue）——它们出现恰恰说明代码已选用安全集合，不是并发风险信号。
        "context_pattern": (
            r"\b(Thread|Runnable|Callable|synchronized|Executors?Service?"
            r"|ThreadPoolExecutor|ThreadPoolTaskExecutor|newFixedThreadPool"
            r"|newCachedThreadPool|@Async|parallelStream|CompletableFuture"
            r"|ForkJoin|CountDownLatch|Semaphore|Atomic\w+"
            r"|volatile|join\(\)|wait\(\)|notify\w*)\b"
        ),
        "category": "java_coding",
        "subcategory": "并发处理",
        "description": "多线程环境下使用非线程安全集合（J100114）",
        "rule_id": "J100114",
    },
    "system_out_println": {
        "pattern": r"System\.(out|err)\.(print|println)",
        "category": "java_coding",
        "subcategory": "日志规约",
        "description": "使用System.out输出日志（J000095）",
        "rule_id": "J000095",
    },
    "static_simple_date_format": {
        "pattern": r"static\s+.*SimpleDateFormat\s+",
        "category": "java_coding",
        "subcategory": "并发处理",
        "description": "SimpleDateFormat定义为静态变量（线程不安全，J000017）",
        "rule_id": "J000017",
    },
    "string_concat_in_loop": {
        "pattern": r"(for|while)\s*\(.*\{[\s\S]*?\w+\s*\+=\s*[\"']",
        "category": "java_coding",
        "subcategory": "集合处理",
        "description": "循环中使用字符串拼接（应使用StringBuilder，J000120）",
        "rule_id": "J000120",
    },
    # === 安全编码规范 ===
    "sql_injection": {
        "pattern": r"(executeQuery|execute|exec)\s*\(\s*[\"'].*\+",
        "category": "security",
        "subcategory": "数据校验",
        "description": "存在SQL注入风险（SEC-J00002）",
        "rule_id": "SEC-J00002",
    },
    "sql_string_concat": {
        "pattern": r"[\"']\s*(SELECT|INSERT|UPDATE|DELETE|FROM|WHERE)\s.*[\"']\s*\+\s*\w+",
        "category": "security",
        "subcategory": "数据校验",
        "description": "SQL语句拼接用户输入（SEC-J00002）",
        "rule_id": "SEC-J00002",
    },
    "command_injection": {
        "pattern": r"Runtime\.getRuntime\(\)\.exec\s*\(\s*\w+",
        "category": "security",
        "subcategory": "数据校验",
        "description": "Runtime.exec使用变量参数（命令注入风险 SEC-J00006）",
        "rule_id": "SEC-J00006",
    },
    "path_traversal": {
        "pattern": r"new\s+File\s*\(\s*(request\.|getParameter|\w+Input|userInput)",
        "category": "security",
        "subcategory": "数据校验",
        "description": "文件路径使用不可信输入（目录遍历风险 SEC-J00007）",
        "rule_id": "SEC-J00007",
    },
    "sensitive_info_in_log": {
        # 2026-09 复核修正：旧正则 [^)]*(password|...|key) 会命中日志
        # 消息文本里的普通词汇（如 "expire token cache end"、缓存 key
        # 输出），复核 6/181 单全部误报。改为跳过字符串字面量后仅匹配
        # 参数中的敏感词"标识符"（输出敏感变量才算泄露），并从词表移除
        # 裸 key（缓存键命名极常见，密钥通常以 secret/api_key 出现）。
        # 交替分支不跨行，避免一个 log 调用吞到后续语句的误匹配。
        "pattern": (
            r"(?:log|logger|LOG|LOGGER)\.\w+\("
            r"(?:[^\"'\n]|\"[^\"\n]*\"|'[^'\n]*')*?"
            r"\b(password|passwd|pwd|secret|token|credential|api_?key|密钥|密码|口令)\w*"
        ),
        "category": "security",
        "subcategory": "其他安全规则",
        "description": "日志中输出敏感信息（SEC-J00033）",
        "rule_id": "SEC-J00033",
    },
    "hardcoded_secret": {
        "pattern": r"(password|passwd|secret|api_?key|token)\s*=\s*[\"'][^\"']{3,}[\"']",
        "category": "security",
        "subcategory": "其他安全规则",
        "description": "硬编码敏感信息（SEC-J00036）",
        "rule_id": "SEC-J00036",
    },
    "weak_encryption": {
        # 双侧词边界；DES/DESede/RC4 仅匹配大写算法常量（历史缺陷：旧正则缺少
        # 词头 \\b 且全局 IGNORECASE，导致 JS 的 .includes() 词尾 "des" 误报，
        # 见故障单 11964851）；md5/sha1 允许大小写（JS 中常以小写出现）。
        "pattern": r"\b(DES|DESede|RC4)\b|\b[Mm][Dd]5\b|\b[Ss][Hh][Aa]-?1\b",
        "flags": re.MULTILINE,  # 大小写敏感（覆盖默认 IGNORECASE）
        "category": "security",
        "subcategory": "其他安全规则",
        "description": "使用弱加密算法（SEC-J00034）",
        "rule_id": "SEC-J00034",
    },
    "xml_injection": {
        "pattern": r"(DocumentBuilder|SAXParser|XMLReader).*\+.*request",
        "category": "security",
        "subcategory": "数据校验",
        "description": "XML拼接不可信数据（SEC-J00003）",
        "rule_id": "SEC-J00003",
    },
    "function_in_index": {
        "pattern": r"WHERE\s+\w+\s*\([^)]+\)\s*(=|>|<|LIKE)",
        "category": "database_design",
        "subcategory": "索引设计",
        "description": "在索引列上使用函数",
        "rule_id": "",
    },
    "exception_info_leak": {
        "pattern": r"(catch\s*\([^)]+\)\s*\{[\s\S]*?)(e\.getMessage\(\)|e\.toString\(\)).*?(response|result|return)",
        "category": "security",
        "subcategory": "异常行为",
        "description": "异常信息泄露给外部（SEC-J00010）",
        "rule_id": "SEC-J00010",
    },
}


class ViolationDetector:
    """违规检测器 - 基于规范知识库检测故障是否涉及违规"""

    def __init__(self, standards_manager: StandardsManager) -> None:
        self._standards_manager = standards_manager
        self._violation_patterns = VIOLATION_PATTERNS

    def _pattern_is_applicable(
        self, pattern: str, pattern_info: dict[str, Any], code_snippet: str, flags: int
    ) -> bool:
        """带 context 前提的模式，须在命中行相邻窗口内找到 context 才算成立。"""
        context_pattern = pattern_info.get("context_pattern")
        if not context_pattern:
            return True
        return self._context_within_window(pattern, context_pattern, code_snippet, flags)

    def _build_evidence_text(self, pattern_info: dict[str, Any], hit_lines: list[str]) -> str:
        """证据文本：规则描述 + 最多 3 条命中行（各截断到 200 字符）。"""
        evidence_text = f"{pattern_info['description']}"
        for hl in hit_lines[:3]:
            evidence_text += f"\n命中行: {hl[:200]}"
        return evidence_text

    def _build_rule_detail(
        self,
        violation_name: str,
        pattern_info: dict[str, Any],
        rule_label: str,
        hit_lines: list[str],
    ) -> dict[str, Any]:
        """单条规则的命中详情，供 pipeline 对齐 message/evidence。"""
        return {
            "rule_label": rule_label,
            "rule_id": pattern_info.get("rule_id", ""),
            "pattern_key": violation_name,
            "description": pattern_info["description"],
            "category": pattern_info["category"],
            "evidence": hit_lines,
        }

    def _match_violation(
        self, violation_name: str, pattern_info: dict[str, Any], code_snippet: str
    ) -> tuple[str, dict[str, Any], str] | None:
        """单个违规模式的判定：命中则返回 (rule_label, detail, evidence_text)。"""
        pattern = pattern_info["pattern"]
        flags = pattern_info.get("flags", re.IGNORECASE | re.MULTILINE)
        # 部分模式需要代码中存在特定上下文才成立（如非线程安全集合需要多线程特征），
        # 避免脱离语境的误报。
        if not self._pattern_is_applicable(pattern, pattern_info, code_snippet, flags):
            return None
        if not re.search(pattern, code_snippet, flags):
            return None

        rule_id = pattern_info.get("rule_id", "")
        rule_label = f"{rule_id}:{violation_name}" if rule_id else violation_name
        hit_lines = self._extract_hit_lines(pattern, code_snippet, flags)
        detail = self._build_rule_detail(violation_name, pattern_info, rule_label, hit_lines)
        return rule_label, detail, self._build_evidence_text(pattern_info, hit_lines)

    def _collect_matches(
        self, code_snippet: str
    ) -> tuple[list[str], list[str], list[str], list[str], list[dict[str, Any]]]:
        """遍历全部违规模式，返回 (规则标签, 类型, 类别, 证据, 命中详情)。

        五个列表**按命中顺序一一对应**：pipeline 转换 violation 时依赖
        `rule_details` 与其余三者的下标对齐（旧实现所有规则共用
        violation_types[0]，多规则命中时 message 错位）。
        """
        violated_rules: list[str] = []
        violation_types: list[str] = []
        violation_categories: list[str] = []
        evidences: list[str] = []
        rule_details: list[dict[str, Any]] = []

        for violation_name, pattern_info in self._violation_patterns.items():
            matched = self._match_violation(violation_name, pattern_info, code_snippet)
            if matched is None:
                continue
            rule_label, detail, evidence_text = matched
            violated_rules.append(rule_label)
            violation_types.append(pattern_info["description"])
            violation_categories.append(pattern_info["category"])
            rule_details.append(detail)
            evidences.append(evidence_text)
        return violated_rules, violation_types, violation_categories, evidences, rule_details

    @staticmethod
    def _first_or_none(values: list[str]) -> str | None:
        return values[0] if values else None

    def detect(self, fault_info: dict[str, Any]) -> ViolationDetection:
        """检测故障是否涉及违规

        Args:
            fault_info: 故障信息字典，包含task_id, title, description, code_snippet等

        Returns:
            ViolationDetection: 违规检测结果
        """
        code_snippet = fault_info.get("code_snippet", "")
        description = fault_info.get("description", "")
        title = fault_info.get("title", "")

        combined_text = f"{title} {description} {code_snippet}"
        violated_rules, violation_types, violation_categories, evidences, rule_details = (
            self._collect_matches(code_snippet)
        )

        related_standards = self._find_related_standards(combined_text)

        is_violation = len(violated_rules) > 0

        confidence = self._calculate_confidence(is_violation, code_snippet, related_standards)

        return ViolationDetection(
            is_violation=is_violation,
            violation_type=self._first_or_none(violation_types),
            violation_category=self._first_or_none(violation_categories),
            violated_rules=violated_rules,
            evidence="\n".join(evidences) if evidences else "",
            confidence=confidence,
            relevant_standards=related_standards,
            rule_details=rule_details,
        )

    @staticmethod
    def _context_within_window(
        pattern: str,
        context_pattern: str,
        code_snippet: str,
        flags: int,
        window_lines: int = 60,
    ) -> bool:
        """#72：主 pattern 命中处**相邻窗口**内是否存在 context 信号。

        旧逻辑用 `re.search(context_pattern, 整段 code_snippet)` 全局匹配——只要
        文件任一处有并发关键词，全文件的 new HashMap<>() 都被判 J000025。此处改为
        对每个主 pattern 命中行，只在其上/下 window_lines 行窗口内找 context，
        避免把跨方法/远距离的并发信号误接到单线程局部集合上（12049314 实测）。
        任一命中在窗口内找到 context 即返回 True。
        """
        lines = code_snippet.splitlines()
        try:
            for m in re.finditer(pattern, code_snippet, flags):
                match_line = code_snippet.count("\n", 0, m.start())
                lo = max(0, match_line - window_lines)
                hi = min(len(lines), match_line + window_lines + 1)
                window_text = "\n".join(lines[lo:hi])
                if re.search(context_pattern, window_text, re.IGNORECASE):
                    return True
        except re.error:
            return False
        return False

    @staticmethod
    def _line_at(code_snippet: str, start: int, end: int) -> str:
        """取出命中区间所在的整行（去首尾空白）。"""
        line_start = code_snippet.rfind("\n", 0, start) + 1
        line_end = code_snippet.find("\n", end)
        if line_end == -1:
            line_end = len(code_snippet)
        return code_snippet[line_start:line_end].strip()

    @staticmethod
    def _distinct_lines(matches: Any, code_snippet: str, limit: int) -> list[str]:
        """按命中顺序收集去重后的代码行，最多 limit 条。"""
        lines: list[str] = []
        for m in matches:
            line = ViolationDetector._line_at(code_snippet, m.start(), m.end())
            if line and line not in lines:
                lines.append(line)
            if len(lines) >= limit:
                break
        return lines

    @staticmethod
    def _extract_hit_lines(
        pattern: str, code_snippet: str, flags: int, limit: int = 3
    ) -> list[str]:
        """提取正则命中所在的代码行（最多 limit 条），作为可复核证据。"""
        try:
            matches = list(re.finditer(pattern, code_snippet, flags))
        except re.error as e:
            logger.warning(f"违规模式命中行提取失败: {e}")
            return []
        return ViolationDetector._distinct_lines(matches, code_snippet, limit)

    @staticmethod
    def _rule_matches_keywords(rule: Any, text_lower: str) -> bool:
        """规则标题/子类目命中，或其内容前 5 个词出现在文本里。"""
        if rule.title.lower() in text_lower or rule.subcategory.lower() in text_lower:
            return True
        return any(keyword in text_lower for keyword in rule.content.lower().split()[:5])

    def _find_related_standards(self, text: str) -> list[str]:
        """查找相关规范"""
        text_lower = text.lower()
        related = []

        for category in self._standards_manager.get_all_categories():
            for rule in category.rules:
                if self._rule_matches_keywords(rule, text_lower):
                    related.append(rule.id)

        return related[:5]

    @staticmethod
    def _violation_confidence(code_snippet: str, related_standards: list[str]) -> float:
        """命中违规后的置信度：0.5 起步，按代码长度与是否有相关规范逐步加分。

        ⚠️ 必须**逐步累加**（0.5 +0.2 +0.2 +0.1），不能先把加分项求和再加：
        `0.5+0.2+0.2+0.1 = 0.9999999999999999`，而 `0.5+(0.2+0.2+0.1) = 1.0`。
        两者 repr 不同，会改变报告里打印的置信度数字（本轮等价比对抓到）。
        """
        confidence = 0.5
        if len(code_snippet) > 10:
            confidence += 0.2
        if len(related_standards) > 0:
            confidence += 0.2
        if len(code_snippet) > 50:
            confidence += 0.1
        return min(confidence, 1.0)

    def _calculate_confidence(
        self, is_violation: bool, code_snippet: str, related_standards: list[str]
    ) -> float:
        """计算违规置信度"""
        if not is_violation:
            if not code_snippet:
                return 0.0
            return 0.3
        return self._violation_confidence(code_snippet, related_standards)

    def detect_by_llm(self, fault_info: dict[str, Any], llm_provider: Any) -> ViolationDetection:
        """使用LLM进行更深入的违规检测

        Args:
            fault_info: 故障信息字典
            llm_provider: LLM提供商实例

        Returns:
            ViolationDetection: 违规检测结果
        """
        prompt = self._build_llm_prompt(fault_info)

        try:
            response = llm_provider.generate(prompt)
            return self._parse_llm_response(response, fault_info)
        except Exception as e:
            logger.error(f"LLM违规检测失败: {e}")
            return self.detect(fault_info)

    def _build_llm_prompt(self, fault_info: dict[str, Any]) -> str:
        """构建LLM违规检测提示词"""
        categories = self._standards_manager.get_all_categories()

        standards_text = ""
        for cat in categories:
            standards_text += f"\n## {cat.name}\n"
            for rule in cat.rules[:5]:
                standards_text += f"- {rule.id}: {rule.title} ({rule.level})\n"

        return f"""你是一个代码规范审查专家。请分析以下故障是否涉及违规。

## 故障信息
- 标题: {fault_info.get("title", "")}
- 描述: {fault_info.get("description", "")}
- 代码片段:
```
{fault_info.get("code_snippet", "无")}
```

## 可用规范
{standards_text}

请分析并返回JSON格式的违规检测结果:
{{
    "is_violation": true/false,
    "violation_type": "违规类型描述",
    "violation_category": "违规类别",
    "violated_rules": ["规则ID列表"],
    "evidence": "违规证据",
    "confidence": 0.0-1.0,
    "relevant_standards": ["相关规范ID"]
}}
"""

    def _parse_llm_response(self, response: str, fault_info: dict[str, Any]) -> ViolationDetection:
        """解析LLM响应"""
        import json

        try:
            json_match = re.search(r"\{[^{}]*\}", response, re.DOTALL)
            if json_match:
                data = json.loads(json_match.group())
                return ViolationDetection(
                    is_violation=data.get("is_violation", False),
                    violation_type=data.get("violation_type"),
                    violation_category=data.get("violation_category"),
                    violated_rules=data.get("violated_rules", []),
                    evidence=data.get("evidence", ""),
                    confidence=data.get("confidence", 0.5),
                    relevant_standards=data.get("relevant_standards", []),
                )
        except Exception as e:
            logger.error(f"解析LLM响应失败: {e}")

        return self.detect(fault_info)
