"""改进措施推荐器 - 为高频根因生成专项改进措施"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, cast

from loguru import logger

DEFAULT_CATEGORY = "代码类"

# 证据不足类结论的 cause_type 值：全单仅剩该类结论时无可落地改进建议
INSUFFICIENT_CAUSE = "证据不足"

#: 关键词兜底分类的**优先级表**（顺序即优先级，先命中先返回）。
#: 顺序是语义的一部分：性能/数据库必须先于需求类，否则"SQL 性能需求"会被错归需求类
#: （这正是本表存在的原因，见 `_categorize_root_cause` 的历史注释）。
_FALLBACK_CATEGORY_RULES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("性能", "数据库", "sql", "索引", "全表扫描", "慢查询"), "性能/数据库类"),
    (("规范", "违规", "违反", "不符合", "未遵循"), "违规类"),
    (("设计", "架构", "方案"), "设计类"),
    (("代码", "bug", "缺陷", "实现", "逻辑"), "代码类"),
    (("测试", "用例", "覆盖"), "测试类"),
    (("运维", "部署", "配置", "发布", "变更"), "运维类"),
    (("需求",), "需求类"),
)

#: labels[].name → 内部类目的**优先级表**（顺序即优先级）。
#: 只映射与故障环节/性能强相关的标签；严重度（"严重程度-高"）、模块（"数据处理模块"）
#: 这类无关标签不映射（查表落空 ⇒ 返回 None）。
_LABEL_NAME_RULES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("SQL", "数据库", "性能"), "性能/数据库类"),
    (("设计",), "设计类"),
    (("编码", "代码"), "代码类"),
    (("运维", "发布"), "运维类"),
    (("测试",), "测试类"),
    (("需求",), "需求类"),
)


@dataclass
class ImprovementMeasure:
    """改进措施数据模型"""

    root_cause: str
    measure: str
    acceptance_criteria: str
    expected_impact: str
    priority: str = "medium"  # high, medium, low
    category: str = ""  # 改进措施类别
    responsible_role: str = ""  # 负责角色
    deadline: str = ""  # 建议完成时间
    rule_ids: list[str] = field(default_factory=list)  # 关联的规范条款编号（如 J000001）


@dataclass
class RootCauseFrequency:
    """根因频率统计"""

    root_cause: str
    count: int
    percentage: float
    is_violation: bool = False


class ImprovementRecommender:
    """改进措施推荐器 - 基于根因频率生成改进措施"""

    # 预定义的改进措施模板
    MEASURE_TEMPLATES: dict[str, dict[str, Any]] = {
        "违规类": {
            "high": {
                "measure": "开展专项规范培训，建立规范检查自动化流程",
                "acceptance_criteria": "规范培训覆盖率100%，自动化检查拦截率>90%",
                "expected_impact": "减少80%的规范违规类故障",
            },
            "medium": {
                "measure": "定期组织规范学习和代码审查",
                "acceptance_criteria": "每月至少1次规范学习，代码审查覆盖率>80%",
                "expected_impact": "减少50%的规范违规类故障",
            },
        },
        "需求类": {
            "high": {
                "measure": "建立需求评审checklist和评审机制",
                "acceptance_criteria": "所有需求必须经过评审，评审问题闭环率100%",
                "expected_impact": "减少60%的需求遗漏类故障",
            },
            "medium": {
                "measure": "完善需求文档模板，加强需求确认",
                "acceptance_criteria": "需求文档完整度>90%，需求确认签字率100%",
                "expected_impact": "减少40%的需求遗漏类故障",
            },
        },
        "设计类": {
            "high": {
                "measure": "引入设计评审机制，建立设计模式库",
                "acceptance_criteria": "核心模块必须经过设计评审，设计模式复用率>70%",
                "expected_impact": "减少50%的设计缺陷类故障",
            },
            "medium": {
                "measure": "加强设计文档编写，推广最佳实践",
                "acceptance_criteria": "设计文档覆盖率>80%，最佳实践推广率>60%",
                "expected_impact": "减少30%的设计缺陷类故障",
            },
        },
        "代码类": {
            "high": {
                "measure": "强化代码审查，引入静态代码分析工具",
                "acceptance_criteria": "代码审查覆盖率100%，静态分析问题清零",
                "expected_impact": "减少70%的代码bug类故障",
            },
            "medium": {
                "measure": "完善单元测试，提升测试覆盖率",
                "acceptance_criteria": "单元测试覆盖率>80%，核心逻辑覆盖率>90%",
                "expected_impact": "减少50%的代码bug类故障",
            },
        },
        "测试类": {
            "high": {
                "measure": "完善测试用例设计，引入自动化测试",
                "acceptance_criteria": "测试用例评审覆盖率100%，自动化测试率>60%",
                "expected_impact": "减少60%的测试遗漏类故障",
            },
            "medium": {
                "measure": "加强测试用例评审，完善边界测试",
                "acceptance_criteria": "测试用例评审覆盖率>80%，边界场景覆盖率>70%",
                "expected_impact": "减少40%的测试遗漏类故障",
            },
        },
        "运维类": {
            "high": {
                "measure": "建立完善的监控告警体系，完善应急预案",
                "acceptance_criteria": "核心指标监控覆盖率100%，应急预案演练通过率100%",
                "expected_impact": "减少70%的运维操作类故障",
            },
            "medium": {
                "measure": "规范变更流程，加强变更评审",
                "acceptance_criteria": "变更评审覆盖率>90%，变更回滚时间<30分钟",
                "expected_impact": "减少50%的运维操作类故障",
            },
        },
        # #73：性能/数据库类。旧分类把"性能问题/SQL 全表扫描/缺索引"这类根因
        # 误归到代码类（DEFAULT_CATEGORY），产出"强化代码审查+静态分析"这种
        # 不对症建议（静态分析恰恰最不擅长抓缺索引这类需业务语义+数据量的性能
        # 问题，12049314 实测）。静态分析工具对性能类故障覆盖弱，须落到数据库
        # 专项动作。
        "性能/数据库类": {
            "high": {
                "measure": "为高频查询列设计数据库索引，优化 SQL 访问路径与执行计划",
                "acceptance_criteria": "核心查询索引设计评审覆盖率100%，慢查询数下降>50%",
                "expected_impact": "减少70%的数据库性能类故障",
            },
            "medium": {
                "measure": "建立 SQL 性能基线，定期审查慢查询与全表扫描",
                "acceptance_criteria": "慢查询基线建立，关键 SQL 访问路径优化覆盖率>80%",
                "expected_impact": "减少40%的数据库性能类故障",
            },
        },
    }

    def __init__(self) -> None:
        self._templates = self.MEASURE_TEMPLATES

    def calculate_frequencies(
        self,
        root_causes: list[str],
        violation_causes: list[str] | None = None,
    ) -> list[RootCauseFrequency]:
        """计算根因频率

        Args:
            root_causes: 根因列表
            violation_causes: 违规类根因列表

        Returns:
            按频率排序的根因频率列表
        """
        if not root_causes:
            return []

        violation_set = set(violation_causes or [])
        cause_counts: dict[str, int] = {}

        for cause in root_causes:
            cause_counts[cause] = cause_counts.get(cause, 0) + 1

        total = len(root_causes)
        frequencies = []

        for cause, count in cause_counts.items():
            freq = RootCauseFrequency(
                root_cause=cause,
                count=count,
                percentage=round(count / total * 100, 1),
                is_violation=cause in violation_set,
            )
            frequencies.append(freq)

        frequencies.sort(key=lambda x: x.count, reverse=True)
        return frequencies

    def recommend_measures(
        self,
        root_causes: list[str],
        violation_causes: list[str] | None = None,
        top_n: int = 10,
        rule_ids_by_cause: dict[str, list[str]] | None = None,
        sql_change_summary: dict[str, Any] | None = None,
        evidence_category: str | None = None,
    ) -> list[ImprovementMeasure]:
        """推荐改进措施

        Args:
            root_causes: 根因列表
            violation_causes: 违规类根因列表
            top_n: 返回前N个改进措施
            rule_ids_by_cause: 根因到规范条款编号的映射（如 {"并发问题": ["J000066"]}）
            sql_change_summary: #73 数据库脚本证据摘要（#51 链路产物）——
                {category_counts, tables, columns, rollback_count, statement_count}。
                命中性能/数据库类根因时用于把措施落到具体索引/SQL 动作，避免
                "代码审查+静态分析"这类不对症模板。
            evidence_category: 由证据推导的**整单类目覆盖**（`evidence_override_category`
                的返回值）；非 None 时所有根因共用该类目，None 时逐根因关键词兜底。

        Returns:
            改进措施列表
        """
        if not root_causes:
            logger.warning("根因列表为空，无法生成改进措施")
            return []

        frequencies = self.calculate_frequencies(root_causes, violation_causes)
        measures = []

        for freq in frequencies[:top_n]:
            rule_ids = (rule_ids_by_cause or {}).get(freq.root_cause, [])
            measure = self._generate_measure_for_root_cause(
                freq,
                freq.is_violation,
                rule_ids=rule_ids,
                sql_change_summary=sql_change_summary,
                category_override=evidence_category,
            )
            if measure:
                measures.append(measure)

        measures = self._merge_duplicate_measures(measures)
        return self._sort_by_priority(measures)

    @staticmethod
    def _merge_causes(kept: ImprovementMeasure, m: ImprovementMeasure) -> None:
        """把 `m` 的根因并进 `kept.root_cause`（顿号连接、去重）。"""
        causes = [c for c in kept.root_cause.split("、") if c]
        if m.root_cause and m.root_cause not in causes:
            causes.append(m.root_cause)
        kept.root_cause = "、".join(causes)

    @staticmethod
    def _merge_rule_ids(kept: ImprovementMeasure, m: ImprovementMeasure) -> None:
        """把 `m` 的 rule_ids 并进 `kept.rule_ids`（保序、去重、滤空）。"""
        for rid in m.rule_ids:
            if rid and rid not in kept.rule_ids:
                kept.rule_ids.append(rid)

    @staticmethod
    def _merge_into(kept: ImprovementMeasure, m: ImprovementMeasure) -> None:
        """把 `m` 合并进 `kept`（**原地修改 kept**，不新建对象）。

        调用方已在 `result` 里持有 `kept` 的引用，所以必须原地改才有效。
        """
        ImprovementRecommender._merge_causes(kept, m)
        ImprovementRecommender._merge_rule_ids(kept, m)

    def _merge_duplicate_measures(
        self, measures: list[ImprovementMeasure]
    ) -> list[ImprovementMeasure]:
        """合并重复措施：不同根因命中同一类别同一优先级时共用同一模板。

        多个根因指向同一条措施文本时合并为一条，避免报告中罗列多遍；
        root_cause 用顿号连接保留全部根因，rule_ids 合并去重，
        expected_impact 保留最高频根因的占比。
        """
        merged: dict[tuple[str, str], ImprovementMeasure] = {}
        result: list[ImprovementMeasure] = []
        for m in measures:
            key = (m.category, m.priority)
            kept = merged.get(key)
            if kept is None:
                merged[key] = m
                result.append(m)
                continue
            self._merge_into(kept, m)
        return result

    @staticmethod
    def _priority_of(is_violation: bool, percentage: float) -> str:
        """违规一律 high；否则按占比分档（>=20 high / >=10 medium / 其余 low）。"""
        if is_violation or percentage >= 20:
            return "high"
        if percentage >= 10:
            return "medium"
        return "low"

    def _measure_text(
        self, template: dict[str, Any], category: str, sql_change_summary: dict[str, Any] | None
    ) -> str:
        """模板措辞；性能/数据库类且有脚本证据时追加具体 DB 动作。"""
        base = str(template["measure"])
        if category != "性能/数据库类" or not sql_change_summary:
            return base
        db_detail = self._build_db_measure_detail(sql_change_summary)
        if not db_detail:
            return base
        return f"{base}（{db_detail}）"

    def _generate_measure_for_root_cause(
        self,
        freq: RootCauseFrequency,
        is_violation: bool = False,
        rule_ids: list[str] | None = None,
        sql_change_summary: dict[str, Any] | None = None,
        category_override: str | None = None,
    ) -> ImprovementMeasure | None:
        """为单个根因生成改进措施"""
        root_cause = freq.root_cause
        percentage = freq.percentage
        priority = self._priority_of(is_violation, percentage)

        # 确定类别：生产路径传 evidence_category（强证据覆盖）；无则逐根因关键词兜底。
        # 注意：category_override 来自 evidence_override_category，不再用根因文本做优先判定。
        category = category_override or self._categorize_root_cause(root_cause)
        template = self._get_template(category, priority)

        # #73：性能/数据库类 + 脚本证据 → 把措施落到具体数据库动作（索引/表），
        # 替代通用"代码审查+静态分析"（对缺索引/全表扫描这类性能问题不对症）。
        return ImprovementMeasure(
            root_cause=root_cause,
            measure=self._measure_text(template, category, sql_change_summary),
            acceptance_criteria=template["acceptance_criteria"],
            expected_impact=f"预计减少{template['expected_impact'].replace('减少', '')}（当前占比{percentage}%）",
            priority=priority,
            category=category,
            rule_ids=list(rule_ids or []),
        )

    @staticmethod
    def _has_index_action(category_counts: dict[str, Any]) -> bool:
        """是否含**计数 > 0** 的索引/约束类动作。

        `category_counts` 恒含全部 11 个键，只看键存在会把零计数误报成
        "脚本已含建索引"（REQ-5 修正）。
        """
        for c in category_counts:
            upper = str(c).upper()
            if ("INDEX" in upper or "CONSTRAINT" in upper) and category_counts.get(c, 0) > 0:
                return True
        return False

    @staticmethod
    def _build_db_measure_detail(sql_change_summary: dict[str, Any]) -> str:
        """#73：从 sql_change_summary 提取索引/SQL 动作要点，追加进 DB 类措施。

        - 若脚本改动里含建索引相关类别（CREATE_INDEX）→ 提示已建索引动作；
        - 否则结合涉及表/列，提示为高频查询列设计索引、复查访问路径。
        """
        tables = sql_change_summary.get("tables") or []
        category_counts = sql_change_summary.get("category_counts") or {}
        if ImprovementRecommender._has_index_action(category_counts):
            return "脚本已含建索引/约束变更，需核对索引设计是否覆盖高频查询列"
        if not tables:
            return "优先为高频查询列设计索引、复查 SQL 访问路径与执行计划"
        table_hint = "、".join(tables[:3])
        return f"优先为 {table_hint} 的高频查询列设计索引、复查 SQL 访问路径"

    # ------------------------------------------------------------------
    # 关键词兜底分类（FALLBACK ONLY —— 不再用于生产路径）
    # ------------------------------------------------------------------
    # 历史根因文本关键词匹配曾因「需求类」排在「性能/数据库类」之前、且「遗漏/缺失/
    # 不明确」这类泛化词挂在需求类，导致"设计遗漏""测试遗漏""SQL 性能"等根因被错归
    # 需求类（见 issue：12028333 被配"需求评审 checklist"）。自本修复起，生产路径
    # （regenerate_improvements / pipeline）改用 evidence_override_category 由确定性
    # 证据推导类目；本方法仅作为「rec 无任何结构化证据」时的最后兜底（如纯文本单测
    # 入参），且已修正优先级（性能/数据库优先）与去歧（移除泛化词）。
    def _categorize_root_cause(self, root_cause: str) -> str:
        """关键词兜底分类 —— 仅当 rec 无任何结构化证据时使用（FALLBACK）。

        优先级已修正：性能/数据库 > 违规 > 设计 > 代码 > 测试 > 运维 > 需求。
        「遗漏/缺失/不明确」已从需求类移除（它们并非需求专属，会污染设计/测试类）。
        """
        cause_lower = root_cause.lower()
        for keywords, category in _FALLBACK_CATEGORY_RULES:
            if any(k in cause_lower for k in keywords):
                return category
        return DEFAULT_CATEGORY  # 默认类别

    # ------------------------------------------------------------------
    # 证据驱动的**强信号覆盖**（PRODUCTION PATH）
    # ------------------------------------------------------------------
    # 修复核心（issue 根因）：类目判定不再单纯依赖对 root_causes 自由文本的关键词扫描。
    # 设计取舍（见 decisions.md DR-006 / DR-007）：
    #   - 逐根因仍用**已修正的关键词兜底**（_categorize_root_cause）保留多因单粒度
    #     （12039738 三根因[性能/设计/测试] → 三类建议，不被压成单一 DB 类）；
    #   - 但**具体、高信号的规范/脚本证据**对**整单**具覆盖权：database_design/sql →
    #     性能/数据库类，security → 违规类，sql 建索引 → 性能/数据库类。
    #     于是 12028333（standard_matches=database_design，根因文本却是"设计遗漏"）
    #     被正确覆盖为性能/数据库类，彻底消除"DB 证据却归需求类"自相矛盾。
    #   - 宽泛的 java_coding **不覆盖**（几乎每单都有代码匹配，覆盖会把多因单压成单类，
    #     丢失设计/测试维度——AC4 要求 DB/设计/测试归位）。
    _OVERRIDE_EVIDENCE_CATEGORIES: tuple[str, ...] = ("性能/数据库类", "违规类")

    #: labels 环节/领域 → 内部类目（仅作**弱证据**，当且仅当本单无任何 std/violation/sql 时启用）
    _LABEL_CATEGORY_PRIORITY: tuple[str, ...] = (
        "性能/数据库类",
        "违规类",
        "设计类",
        "代码类",
        "测试类",
        "运维类",
        "需求类",
    )

    @staticmethod
    def _std_category_to_internal(category: str | None) -> str | None:
        """standard_matches[].category / violations[].category → 内部类目。"""
        if not category:
            return None
        c = str(category).lower()
        mapping = {
            "database_design": "性能/数据库类",
            "sql": "性能/数据库类",
            "security": "违规类",
            "requirement": "需求类",
            "design": "设计类",
            "architecture": "设计类",
            "java_coding": "代码类",
            "code": "代码类",
            "test": "测试类",
            "ops": "运维类",
        }
        return mapping.get(c)

    @staticmethod
    def _violation_to_internal(v: dict[str, Any]) -> str | None:
        """violation → 内部类目（供强证据覆盖）。

        生产 violations **不带 category**（`code_analysis._build_violations` /
        `report` 只写 rule_id/rule_name/severity/message/evidence），旧实现直接读
        `v["category"]` 恒为 None ⇒ 该覆盖分支是死代码（盲评 Issue 1）。改为按规则
        信号的确定性前缀推导：安全类规则（`SEC-`/`SEC_` 前缀，如 `SEC-J00002`）→ 违规类；
        数据库类规则（`DB-` 前缀）→ 性能/数据库类。显式 `category` 仍优先（向前兼容）。
        """
        explicit = ImprovementRecommender._std_category_to_internal(v.get("category"))
        if explicit:
            return explicit
        rid = str(v.get("rule_id") or "").upper()
        if rid.startswith(("SEC-", "SEC_")):
            return "违规类"
        if rid.startswith(("DB-", "DB_")):
            return "性能/数据库类"
        return None

    @classmethod
    def _label_name_to_internal(cls, name: str | None) -> str | None:
        """labels[].name（环节/领域/严重度混杂）→ 内部类目；无法映射返回 None。

        labels 字段含严重度（"严重程度-高"）、模块（"数据处理模块"）、问题类型
        （"SQL性能问题"）等多种标签，仅映射与故障环节/性能强相关的，其余忽略。
        顺序即优先级，见 `_LABEL_NAME_RULES`。
        """
        if not name:
            return None
        n = str(name)
        for keywords, category in _LABEL_NAME_RULES:
            if any(k in n for k in keywords):
                return category
        # 严重度/模块等无关标签 → 不映射
        return None

    def _override_category_of(self, raw: str | None) -> str | None:
        """把 standard_match 的原始 category 规整为可覆盖的类目；不可覆盖返回 None。"""
        cat = self._std_category_to_internal(raw)
        return cat if cat in self._OVERRIDE_EVIDENCE_CATEGORIES else None

    def _violation_override_of(self, v: dict[str, Any]) -> str | None:
        """violation → 可覆盖的类目；不可覆盖返回 None。

        ⚠️ `_violation_to_internal` 返回的**已经是内部类目**（"违规类"/"性能/数据库类"），
        不能再喂给 `_std_category_to_internal`（那是英文→中文的映射，会把中文类目
        转成 None 从而静默丢掉全部违规证据）。
        """
        cat = self._violation_to_internal(v)
        return cat if cat in self._OVERRIDE_EVIDENCE_CATEGORIES else None

    @staticmethod
    def _keep_known(cats: list[str | None]) -> list[str]:
        """过滤掉 None，保持原顺序。"""
        return [c for c in cats if c]

    def _std_specific_categories(self, rec: dict[str, Any]) -> list[str]:
        """standard_matches 部分的强证据类目。"""
        raw = [m.get("category") for m in rec.get("standard_matches") or []]
        return self._keep_known([self._override_category_of(c) for c in raw])

    def _violation_specific_categories(self, rec: dict[str, Any]) -> list[str]:
        """violations 部分的强证据类目。"""
        return self._keep_known(
            [self._violation_override_of(v) for v in rec.get("violations") or []]
        )

    def _collect_specific_categories(self, rec: dict[str, Any]) -> list[str]:
        """收集本单的**具体强证据**类目（按出现顺序，可重复，未去重）。

        顺序是语义的一部分：先全部 standard_matches、再全部 violations、最后 SQL 索引。
        """
        specific = self._std_specific_categories(rec) + self._violation_specific_categories(rec)
        if self._sql_has_index_change(rec):
            specific.append("性能/数据库类")
        return specific

    @staticmethod
    def _sql_has_index_change(rec: dict[str, Any]) -> bool:
        """sql_change_summary 里是否有计数 > 0 的建/删索引类别。"""
        sql_cats = (rec.get("sql_change_summary") or {}).get("category_counts") or {}
        return any(k.upper().endswith("INDEX") and sql_cats.get(k, 0) > 0 for k in sql_cats)

    @classmethod
    def _pick_by_priority(cls, cats: list[str], priority: tuple[str, ...]) -> str | None:
        """按 `priority` 顺序挑第一个出现的类目；都不在表里则返回首个出现的类目。

        两段语义缺一不可：优先级表只覆盖表内的类目，表外的类目要退回"首见"，
        否则会静默丢掉整单唯一的一条强证据。
        """
        if not cats:
            return None
        for prio in priority:
            if prio in cats:
                return prio
        return cats[0]

    @staticmethod
    def _label_name(label: Any) -> str | None:
        """label 可能是 dict（取 name）或裸字符串；其余形态视为无名称。"""
        if isinstance(label, dict):
            name = label.get("name")
            return None if name is None else str(name)
        return None if label is None else str(label)

    def _categories_from_labels(self, rec: dict[str, Any]) -> list[str]:
        """labels 环节/领域 → 内部类目（已过滤 None）。"""
        raw = [self._label_name(label) for label in rec.get("labels") or []]
        return self._keep_known([self._label_name_to_internal(n) for n in raw])

    @staticmethod
    def _has_structured_evidence(rec: dict[str, Any]) -> bool:
        """本单是否有任何结构化证据（std / violation / sql 计数）。"""
        sql_cats = (rec.get("sql_change_summary") or {}).get("category_counts") or {}
        return bool(rec.get("standard_matches") or rec.get("violations") or sql_cats)

    def _weak_label_category(self, rec: dict[str, Any], multi_cause: bool) -> str | None:
        """无强证据时的 labels 弱证据兜底；多因单或有结构化证据时返回 None。

        labels 是整单级标签，无法对应到具体根因，对多因单套用会压平粒度（盲评 Issue 2）。
        """
        if multi_cause or self._has_structured_evidence(rec):
            return None
        return self._pick_by_priority(
            self._categories_from_labels(rec), self._LABEL_CATEGORY_PRIORITY
        )

    def evidence_override_category(
        self, rec: dict[str, Any], *, multi_cause: bool = False
    ) -> str | None:
        """返回应**覆盖整单**逐根因分类的强证据类目；无则 None（→ 逐根因关键词兜底）。

        覆盖权仅授予**具体、高信号**的证据：
          - standard_matches / violations 的 database_design / sql → 性能/数据库类
          - standard_matches / violations 的 security              → 违规类
          - sql_change_summary 含建/删索引（create_index/drop_index>0）→ 性能/数据库类
        宽泛 java_coding 不覆盖（保护多因单粒度，AC4）。DB 优先于违规。
        当且仅当本单**完全无** std/violation/sql 证据时，才退回 labels 环节弱证据——
        且**仅限单因单**（`multi_cause=False`）：labels 是整单级标签，无法对应到具体
        根因，对多因单套用会压平粒度（盲评 Issue 2），故多因单直接返回 None 走逐根因兜底。
        """
        specific = self._collect_specific_categories(rec)
        if specific:
            return self._pick_by_priority(specific, self._OVERRIDE_EVIDENCE_CATEGORIES)
        return self._weak_label_category(rec, multi_cause)

    def _get_template(self, category: str, priority: str) -> dict[str, Any]:
        """获取改进措施模板"""
        category_templates = self._templates.get(category, self._templates[DEFAULT_CATEGORY])
        return cast(
            "dict[str, Any]", category_templates.get(priority, category_templates["medium"])
        )

    def _sort_by_priority(self, measures: list[ImprovementMeasure]) -> list[ImprovementMeasure]:
        """按优先级排序"""
        priority_order = {"high": 0, "medium": 1, "low": 2}
        return sorted(measures, key=lambda x: priority_order.get(x.priority, 3))

    def filter_by_priority(
        self,
        measures: list[ImprovementMeasure],
        priority: str,
    ) -> list[ImprovementMeasure]:
        """按优先级筛选改进措施"""
        return [m for m in measures if m.priority == priority]

    def generate_report(
        self,
        measures: list[ImprovementMeasure],
        title: str = "改进措施建议报告",
    ) -> str:
        """生成改进措施报告"""
        if not measures:
            return "暂无改进措施建议"

        lines = [f"# {title}", ""]

        priority_names = {"high": "高优先级", "medium": "中优先级", "low": "低优先级"}
        current_priority = None

        for measure in measures:
            if measure.priority != current_priority:
                current_priority = measure.priority
                lines.append(f"\n## {priority_names.get(current_priority, current_priority)}")
                lines.append("")

            lines.append(f"### {measure.root_cause}")
            lines.append("")
            lines.append(f"**改进措施**: {measure.measure}")
            lines.append("")
            lines.append(f"**验收标准**: {measure.acceptance_criteria}")
            lines.append("")
            lines.append(f"**预期影响**: {measure.expected_impact}")
            lines.append("")
            if measure.category:
                lines.append(f"**类别**: {measure.category}")
                lines.append("")
            lines.append("---")
            lines.append("")

        return "\n".join(lines)


def _actionable_cause_of(rc: dict[str, Any]) -> str | None:
    """单个 root_cause → 可落地根因文本；空或"证据不足"返回 None。"""
    cause = rc.get("cause_type") or rc.get("description")
    if not cause:
        return None
    return None if str(cause).strip() == INSUFFICIENT_CAUSE else str(cause)


def _collect_actionable_causes(rec: dict[str, Any]) -> list[str]:
    """收集可行动根因（滤掉"证据不足"这类不可落地的结论）。"""
    causes = [_actionable_cause_of(rc) for rc in rec.get("root_causes") or []]
    return [c for c in causes if c]


def _violation_name(v: dict[str, Any]) -> str | None:
    """violation 的展示名：优先 rule_name，其次 rule_id。"""
    name = v.get("rule_name") or v.get("rule_id")
    return str(name) if name else None


def _violation_rule_id(v: dict[str, Any]) -> str | None:
    """violation 的 rule_id（无则 None）。"""
    rid = v.get("rule_id")
    return str(rid) if rid else None


def _rule_id_of(m: dict[str, Any]) -> str | None:
    """standard_match 的 rule_id（无则 None）。"""
    rid = m.get("rule_id")
    return str(rid) if rid else None


def _keep_str(items: list[str | None]) -> list[str]:
    """过滤 None，保持原顺序。"""
    return [i for i in items if i]


def _violations_of(rec: dict[str, Any]) -> list[dict[str, Any]]:
    """rec["violations"]（缺省/None → 空列表）。"""
    return cast("list[dict[str, Any]]", rec.get("violations") or [])


def _standard_matches_of(rec: dict[str, Any]) -> list[dict[str, Any]]:
    """rec["standard_matches"]（缺省/None → 空列表）。"""
    return cast("list[dict[str, Any]]", rec.get("standard_matches") or [])


def _revoked_rule_ids(rec: dict[str, Any]) -> set[str]:
    """Delphi 违规域复审已撤销的 rule_id 集合（无复审记录时为空）。

    在线流水线在违规域复审**之后**才生成改进建议，正常不会有撤销项残留；
    本过滤是给离线重算脚本兜底——它们直接吃 progress 文件里的历史快照，
    其中的 `violations` 可能仍带着复审前的候选（issue #92）。
    """
    review = rec.get("delphi_review")
    revoked = review.get("revoked") if isinstance(review, dict) else None
    return set(_keep_str([_violation_rule_id(v) for v in _revoked_items(revoked)]))


def _revoked_items(revoked: Any) -> list[dict[str, Any]]:
    """撤销记录里形状合格的条目（非对象项一律忽略，不整体否决）。"""
    return [v for v in revoked or [] if isinstance(v, dict)]


def _collect_rule_evidence(rec: dict[str, Any]) -> tuple[list[str], list[str]]:
    """从 violations / standard_matches 收集 (violation 名称, rule_id 列表)。

    rule_id 口径：先 violations（保序），再 standard_matches；去重保序由调用方做。
    被 Delphi 违规域复审撤销的 rule_id 一律不进证据——「关联规范」不能挂一条
    系统自己判为误报的条款；共享同一编号的保留项一并剔除（宁可少挂）。
    """
    revoked = _revoked_rule_ids(rec)
    violations = _kept_violations(rec, revoked)
    names = _keep_str([_violation_name(v) for v in violations])
    rule_ids = _keep_str([_violation_rule_id(v) for v in violations])
    rule_ids += _keep_str([_rule_id_of(m) for m in _kept_matches(rec, revoked)])
    return names, rule_ids


def _kept_violations(rec: dict[str, Any], revoked: set[str]) -> list[Any]:
    return [v for v in _violations_of(rec) if _violation_rule_id(v) not in revoked]


def _kept_matches(rec: dict[str, Any], revoked: set[str]) -> list[Any]:
    return [m for m in _standard_matches_of(rec) if _rule_id_of(m) not in revoked]


def _apply_llm_measure(measures: list[ImprovementMeasure], rec: dict[str, Any]) -> None:
    """LLM 措辞增强（在线主驱动）：有有效措辞就**原地改写**每条 measure 的 measure 字段。"""
    llm_measure = _coalesce_llm_measure(rec.get("actionable_improvements") or [])
    if not llm_measure:
        return
    for m in measures:
        m.measure = llm_measure


def _measure_to_dict(m: ImprovementMeasure) -> dict[str, Any]:
    return {
        "root_cause": m.root_cause,
        "measure": m.measure,
        "acceptance_criteria": m.acceptance_criteria,
        "expected_impact": m.expected_impact,
        "priority": m.priority,
        "category": m.category,
        "rule_ids": list(m.rule_ids),
    }


def regenerate_improvements(rec: dict[str, Any]) -> list[dict[str, Any]]:
    """基于单据当前结构化证据重算 improvements（全仓唯一组装口径）。

    **分类逻辑（本修复核心）**：类目**证据优先、逐根因关键词兜底**——由确定性证据
    （standard_matches / violations / sql_change_summary / labels）具整单覆盖权；
    无证据时退回**已修正的逐根因关键词兜底**（不再有"需求类排在性能类之前""遗漏/缺失
    泛化词"的旧病灶）。root_cause 文本仅保留为人读标签。
    在线若有 LLM 证据化改进项（actionable_improvements）且校验通过，用作措施措辞
    （LLM 主驱动，类目仍以证据为准、rule_ids 以 standard_matches 为准）；缺省/离线走
    证据模板兜底。结论缺失、全部为"证据不足"时返回空（宁缺毋滥）。

    入参 rec 可含：root_causes / violations / standard_matches / labels /
    sql_change_summary / actionable_improvements。旧调用仅给 root_causes/violations 时
    退化为关键词兜底（无证据 → DEFAULT_CATEGORY）。返回新列表，不修改入参。
    """
    # 1) 收集可行动根因（过滤"证据不足"）
    actionable = _collect_actionable_causes(rec)
    if not actionable:
        return []

    # 2-4) 强证据覆盖类目 → rule 证据 → 生成措施
    recommender = ImprovementRecommender()
    measures = _build_measures(recommender, actionable, rec)

    # 5) LLM 措辞增强（在线主驱动，缺省跳过）
    _apply_llm_measure(measures, rec)
    return [_measure_to_dict(m) for m in measures]


def _build_measures(
    recommender: ImprovementRecommender, actionable: list[str], rec: dict[str, Any]
) -> list[ImprovementMeasure]:
    """第 2–4 步：定证据类目 → 收集 rule 证据 → 生成措施。

    多因单不套用 labels 整单弱证据（labels 无法对应到具体根因，会压平粒度，Issue 2）。
    """
    evidence_category = recommender.evidence_override_category(rec, multi_cause=len(actionable) > 1)
    violation_causes, ticket_rule_ids = _collect_rule_evidence(rec)
    # 单 ticket 证据级类目 → 所有可行动根因共享同一 evidence 类目的 rule_ids
    rule_ids_by_cause = {cause: list(dict.fromkeys(ticket_rule_ids)) for cause in actionable}
    return recommender.recommend_measures(
        root_causes=actionable,
        violation_causes=violation_causes or None,
        top_n=5,
        rule_ids_by_cause=rule_ids_by_cause or None,
        sql_change_summary=rec.get("sql_change_summary"),
        evidence_category=evidence_category,
    )


_VALID_LLM_PRIORITIES = frozenset({"high", "medium", "low", "高", "中", "低"})


def _llm_priority_ok(item: dict[str, Any]) -> bool:
    """priority 缺省视为合法；给了就必须在合法集合内。"""
    priority = item.get("priority")
    if priority is None:
        return True
    return str(priority).lower() in _VALID_LLM_PRIORITIES


def _llm_item_ok(item: object) -> bool:
    """该 action item 是否可用：必须是 dict 且 priority（若有）合法。"""
    return isinstance(item, dict) and _llm_priority_ok(item)


def _llm_action_text(item: object) -> str | None:
    """单条 actionable_improvement → 措施文本；无效项返回 None（跳过该项，不整体否决）。

    校验：必须是 dict、priority（若有）合法、action/measure 非空。
    """
    if not _llm_item_ok(item):
        return None
    return _action_of(cast("dict[str, Any]", item))


def _action_of(item: dict[str, Any]) -> str | None:
    """取 action（回退 measure）并 strip；空串视为无效。"""
    text = str(item.get("action") or item.get("measure") or "").strip()
    return text if text else None


def _coalesce_llm_measure(actionable_improvements: object) -> str | None:
    """从 LLM actionable_improvements 抽取措施措辞（在线主驱动）。

    校验：action 非空、priority（若有）合法。多个改进项用换行合并；无有效项返回 None
    回退证据模板。一致性（LLM 隐含类目 vs 证据类目）由调用方按证据类目定夺，此处只
    负责产出措辞文本，不臆造类目。
    """
    if not isinstance(actionable_improvements, list):
        return None
    texts = _keep_str([_llm_action_text(item) for item in actionable_improvements])
    return "\n".join(texts) if texts else None
