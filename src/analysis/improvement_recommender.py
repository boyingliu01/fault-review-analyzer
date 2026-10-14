"""改进措施推荐器 - 为高频根因生成专项改进措施"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, cast

from loguru import logger

DEFAULT_CATEGORY = "代码类"

# 证据不足类结论的 cause_type 值：全单仅剩该类结论时无可落地改进建议
INSUFFICIENT_CAUSE = "证据不足"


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
            causes = [c for c in kept.root_cause.split("、") if c]
            if m.root_cause and m.root_cause not in causes:
                causes.append(m.root_cause)
            kept.root_cause = "、".join(causes)
            for rid in m.rule_ids:
                if rid and rid not in kept.rule_ids:
                    kept.rule_ids.append(rid)
        return result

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

        # 确定优先级
        if is_violation or percentage >= 20:
            priority = "high"
        elif percentage >= 10:
            priority = "medium"
        else:
            priority = "low"

        # 确定类别：生产路径传 evidence_category（强证据覆盖）；无则逐根因关键词兜底。
        # 注意：category_override 来自 evidence_override_category，不再用根因文本做优先判定。
        category = category_override or self._categorize_root_cause(root_cause)

        # 获取模板
        template = self._get_template(category, priority)

        # #73：性能/数据库类 + 脚本证据 → 把措施落到具体数据库动作（索引/表），
        # 替代通用"代码审查+静态分析"（对缺索引/全表扫描这类性能问题不对症）。
        measure_text = template["measure"]
        if category == "性能/数据库类" and sql_change_summary:
            db_detail = self._build_db_measure_detail(sql_change_summary)
            if db_detail:
                measure_text = f"{template['measure']}（{db_detail}）"

        return ImprovementMeasure(
            root_cause=root_cause,
            measure=measure_text,
            acceptance_criteria=template["acceptance_criteria"],
            expected_impact=f"预计减少{template['expected_impact'].replace('减少', '')}（当前占比{percentage}%）",
            priority=priority,
            category=category,
            rule_ids=list(rule_ids or []),
        )

    @staticmethod
    def _build_db_measure_detail(sql_change_summary: dict[str, Any]) -> str:
        """#73：从 sql_change_summary 提取索引/SQL 动作要点，追加进 DB 类措施。

        - 若脚本改动里含建索引相关类别（CREATE_INDEX）→ 提示已建索引动作；
        - 否则结合涉及表/列，提示为高频查询列设计索引、复查访问路径。
        """
        tables = sql_change_summary.get("tables") or []
        category_counts = sql_change_summary.get("category_counts") or {}
        table_hint = "、".join(tables[:3]) if tables else ""
        # 只有**计数 > 0** 才算真正含索引/约束动作（category_counts 恒含全部 11 个键，
        # 旧实现只看键存在 → 零计数也误报"脚本已含建索引"，REQ-5 同步修正）。
        index_related = [
            c
            for c in category_counts
            if ("INDEX" in str(c).upper() or "CONSTRAINT" in str(c).upper())
            and category_counts.get(c, 0) > 0
        ]
        if index_related:
            return "脚本已含建索引/约束变更，需核对索引设计是否覆盖高频查询列"
        if table_hint:
            return f"优先为 {table_hint} 的高频查询列设计索引、复查 SQL 访问路径"
        return "优先为高频查询列设计索引、复查 SQL 访问路径与执行计划"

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
        perf_db_keywords = ["性能", "数据库", "sql", "索引", "全表扫描", "慢查询"]
        violation_keywords = ["规范", "违规", "违反", "不符合", "未遵循"]
        design_keywords = ["设计", "架构", "方案"]
        code_keywords = ["代码", "bug", "缺陷", "实现", "逻辑"]
        test_keywords = ["测试", "用例", "覆盖"]
        ops_keywords = ["运维", "部署", "配置", "发布", "变更"]
        demand_keywords = ["需求"]

        if any(k in cause_lower for k in perf_db_keywords):
            return "性能/数据库类"
        elif any(k in cause_lower for k in violation_keywords):
            return "违规类"
        elif any(k in cause_lower for k in design_keywords):
            return "设计类"
        elif any(k in cause_lower for k in code_keywords):
            return "代码类"
        elif any(k in cause_lower for k in test_keywords):
            return "测试类"
        elif any(k in cause_lower for k in ops_keywords):
            return "运维类"
        elif any(k in cause_lower for k in demand_keywords):
            return "需求类"
        else:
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
        """
        if not name:
            return None
        n = str(name)
        if any(k in n for k in ("SQL", "数据库", "性能")):
            return "性能/数据库类"
        if "设计" in n:
            return "设计类"
        if "编码" in n or "代码" in n:
            return "代码类"
        if "运维" in n or "发布" in n:
            return "运维类"
        if "测试" in n:
            return "测试类"
        if "需求" in n:
            return "需求类"
        # 严重度/模块等无关标签 → 不映射
        return None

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
        specific: list[str] = []
        for m in rec.get("standard_matches") or []:
            cat = self._std_category_to_internal(m.get("category"))
            if cat in self._OVERRIDE_EVIDENCE_CATEGORIES:
                specific.append(cat)
        for v in rec.get("violations") or []:
            cat = self._violation_to_internal(v)
            if cat in self._OVERRIDE_EVIDENCE_CATEGORIES:
                specific.append(cat)
        sql = rec.get("sql_change_summary") or {}
        sql_cats = sql.get("category_counts") or {}
        if any(k.upper().endswith("INDEX") and sql_cats.get(k, 0) > 0 for k in sql_cats):
            specific.append("性能/数据库类")

        if specific:
            for prio in self._OVERRIDE_EVIDENCE_CATEGORIES:
                if prio in specific:
                    return prio
            return specific[0]

        # 无具体强证据：仅当本单无任何结构化证据、且非多因单时，才用 labels 环节作弱证据
        if multi_cause:
            return None
        has_structured = bool(rec.get("standard_matches") or rec.get("violations") or sql_cats)
        if not has_structured:
            label_cats = [
                self._label_name_to_internal(
                    label.get("name") if isinstance(label, dict) else label
                )
                for label in rec.get("labels") or []
            ]
            label_cats = [c for c in label_cats if c]
            if label_cats:
                for prio in self._LABEL_CATEGORY_PRIORITY:
                    if prio in label_cats:
                        return prio
                return label_cats[0]
        return None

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
    actionable: list[str] = []
    for rc in rec.get("root_causes") or []:
        cause = rc.get("cause_type") or rc.get("description")
        if cause and str(cause).strip() != INSUFFICIENT_CAUSE:
            actionable.append(str(cause))
    if not actionable:
        return []

    # 2) 强证据覆盖类目（无则 None → 逐根因关键词兜底，保留多因单粒度）。
    #    多因单不套用 labels 整单弱证据（labels 无法对应到具体根因，会压平粒度，Issue 2）。
    evidence_category = ImprovementRecommender().evidence_override_category(
        rec, multi_cause=len(actionable) > 1
    )

    # 3) violation / standard_matches → rule_id 关联（保留既有口径并补全 standard_matches）
    ticket_rule_ids: list[str] = []
    violation_causes: list[str] = []
    for v in rec.get("violations") or []:
        name = v.get("rule_name") or v.get("rule_id")
        if name:
            violation_causes.append(str(name))
        if v.get("rule_id"):
            ticket_rule_ids.append(str(v["rule_id"]))
    for m in rec.get("standard_matches") or []:
        if m.get("rule_id"):
            ticket_rule_ids.append(str(m["rule_id"]))
    # 单 ticket 证据级类目 → 所有可行动根因共享同一 evidence 类目的 rule_ids
    rule_ids_by_cause = {cause: list(dict.fromkeys(ticket_rule_ids)) for cause in actionable}

    # 4) 生成措施（证据类目 + 模板 / SQL 细节）
    measures = ImprovementRecommender().recommend_measures(
        root_causes=actionable,
        violation_causes=violation_causes or None,
        top_n=5,
        rule_ids_by_cause=rule_ids_by_cause or None,
        sql_change_summary=rec.get("sql_change_summary"),
        evidence_category=evidence_category,
    )

    # 5) LLM 措辞增强（在线主驱动，缺省跳过）：actionable_improvements 提供措施文本
    llm_measure = _coalesce_llm_measure(rec.get("actionable_improvements") or [])
    if llm_measure:
        for m in measures:
            m.measure = llm_measure

    return [
        {
            "root_cause": m.root_cause,
            "measure": m.measure,
            "acceptance_criteria": m.acceptance_criteria,
            "expected_impact": m.expected_impact,
            "priority": m.priority,
            "category": m.category,
            "rule_ids": list(m.rule_ids),
        }
        for m in measures
    ]


def _coalesce_llm_measure(actionable_improvements: object) -> str | None:
    """从 LLM actionable_improvements 抽取措施措辞（在线主驱动）。

    校验：action 非空、priority（若有）合法。多个改进项用换行合并；无有效项返回 None
    回退证据模板。一致性（LLM 隐含类目 vs 证据类目）由调用方按证据类目定夺，此处只
    负责产出措辞文本，不臆造类目。
    """
    if not isinstance(actionable_improvements, list) or not actionable_improvements:
        return None
    texts: list[str] = []
    for item in actionable_improvements:
        if not isinstance(item, dict):
            continue
        action = str(item.get("action") or item.get("measure") or "").strip()
        if not action:
            continue
        priority = item.get("priority")
        if priority is not None:
            p = str(priority).lower()
            if p not in ("high", "medium", "low", "高", "中", "低"):
                # 单条 priority 非法 → 跳过该项（不整体否决，保持健壮）
                continue
        texts.append(action)
    return "\n".join(texts) if texts else None
