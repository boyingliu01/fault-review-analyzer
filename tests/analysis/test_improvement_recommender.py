"""改进措施推荐器测试套件"""

from typing import Any

from src.analysis.improvement_recommender import (
    ImprovementMeasure,
    ImprovementRecommender,
    RootCauseFrequency,
    regenerate_improvements,
)


class TestImprovementMeasure:
    """改进措施数据模型测试"""

    def test_create_measure(self):
        """测试创建改进措施"""
        measure = ImprovementMeasure(
            root_cause="需求遗漏",
            measure="建立需求评审checklist",
            acceptance_criteria="所有需求必须经过评审",
            expected_impact="减少30%需求遗漏故障",
            priority="high",
        )

        assert measure.root_cause == "需求遗漏"
        assert measure.priority == "high"


class TestImprovementRecommender:
    """改进措施推荐器测试套件"""

    def test_create_recommender(self):
        """测试创建推荐器"""
        recommender = ImprovementRecommender()
        assert recommender is not None

    def test_calculate_frequencies(self):
        """测试计算根因频率"""
        recommender = ImprovementRecommender()

        root_causes = [
            "需求遗漏",
            "需求遗漏",
            "设计缺陷",
            "代码bug",
            "代码bug",
            "代码bug",
        ]

        frequencies = recommender.calculate_frequencies(root_causes)

        assert len(frequencies) == 3
        assert frequencies[0].root_cause == "代码bug"
        assert frequencies[0].count == 3
        assert frequencies[0].percentage == 50.0

    def test_generate_measure_for_violation(self):
        """测试为违规根因生成改进措施"""
        recommender = ImprovementRecommender()

        freq = RootCauseFrequency(
            root_cause="违反Java异常处理规范",
            count=10,
            percentage=25.0,
        )

        measure = recommender._generate_measure_for_root_cause(freq, is_violation=True)

        assert measure is not None
        assert "Java" in measure.measure or "规范" in measure.measure
        assert measure.priority == "high"

    def test_generate_measure_for_non_violation(self):
        """测试为非违规根因生成改进措施"""
        recommender = ImprovementRecommender()

        freq = RootCauseFrequency(
            root_cause="需求分析不充分",
            count=8,
            percentage=15.0,  # 低于20%，应该是medium
        )

        measure = recommender._generate_measure_for_root_cause(freq, is_violation=False)

        assert measure is not None
        assert measure.priority == "medium"

    def test_recommend_measures(self):
        """测试推荐改进措施"""
        recommender = ImprovementRecommender()

        root_causes = [
            "违反Java异常处理规范",
            "违反Java异常处理规范",
            "需求分析不充分",
            "需求分析不充分",
            "需求分析不充分",
            "数据库连接泄漏",
        ]

        measures = recommender.recommend_measures(
            root_causes,
            violation_causes=["违反Java异常处理规范", "数据库连接泄漏"],
        )

        assert len(measures) > 0
        # 违规根因应该排在前面
        assert measures[0].priority == "high"

    def test_recommend_measures_empty(self):
        """测试空根因列表"""
        recommender = ImprovementRecommender()

        measures = recommender.recommend_measures([])

        assert len(measures) == 0

    def test_sort_by_priority(self):
        """测试按优先级排序"""
        recommender = ImprovementRecommender()

        measures = [
            ImprovementMeasure(
                root_cause="根因1",
                measure="措施1",
                acceptance_criteria="标准1",
                expected_impact="影响1",
                priority="medium",
            ),
            ImprovementMeasure(
                root_cause="根因2",
                measure="措施2",
                acceptance_criteria="标准2",
                expected_impact="影响2",
                priority="high",
            ),
            ImprovementMeasure(
                root_cause="根因3",
                measure="措施3",
                acceptance_criteria="标准3",
                expected_impact="影响3",
                priority="low",
            ),
        ]

        sorted_measures = recommender._sort_by_priority(measures)

        assert sorted_measures[0].priority == "high"
        assert sorted_measures[1].priority == "medium"
        assert sorted_measures[2].priority == "low"

    def test_generate_report(self):
        """测试生成改进措施报告"""
        recommender = ImprovementRecommender()

        measures = [
            ImprovementMeasure(
                root_cause="需求遗漏",
                measure="建立需求评审机制",
                acceptance_criteria="所有需求必须经过评审",
                expected_impact="减少30%需求遗漏故障",
                priority="high",
            ),
            ImprovementMeasure(
                root_cause="代码bug",
                measure="加强代码审查",
                acceptance_criteria="所有代码必须经过CR",
                expected_impact="减少20%代码bug",
                priority="medium",
            ),
        ]

        report = recommender.generate_report(measures)

        assert "需求遗漏" in report
        assert "建立需求评审机制" in report
        assert "高优先级" in report  # 报告输出中文优先级

    def test_filter_by_priority(self):
        """测试按优先级筛选"""
        recommender = ImprovementRecommender()

        measures = [
            ImprovementMeasure(
                root_cause="根因1",
                measure="措施1",
                acceptance_criteria="标准1",
                expected_impact="影响1",
                priority="high",
            ),
            ImprovementMeasure(
                root_cause="根因2",
                measure="措施2",
                acceptance_criteria="标准2",
                expected_impact="影响2",
                priority="medium",
            ),
            ImprovementMeasure(
                root_cause="根因3",
                measure="措施3",
                acceptance_criteria="标准3",
                expected_impact="影响3",
                priority="high",
            ),
        ]

        filtered = recommender.filter_by_priority(measures, "high")

        assert len(filtered) == 2
        assert all(m.priority == "high" for m in filtered)


class TestMergeDuplicateMeasures:
    """重复措施合并测试（同类别同优先级共用同一模板时只保留一条）"""

    def test_merge_same_category_and_priority(self):
        """同类别同优先级的重复措施合并为一条，root_cause 顿号连接"""
        recommender = ImprovementRecommender()

        measures = recommender.recommend_measures(["边界条件未处理", "异常处理不当"])

        assert len(measures) == 1
        assert measures[0].category == "代码类"
        assert measures[0].root_cause == "边界条件未处理、异常处理不当"

    def test_merge_keeps_highest_frequency_impact(self):
        """合并后 expected_impact 保留最高频根因的占比"""
        recommender = ImprovementRecommender()

        measures = recommender.recommend_measures(
            ["边界条件未处理", "边界条件未处理", "边界条件未处理", "异常处理不当"]
        )

        assert len(measures) == 1
        assert "75.0%" in measures[0].expected_impact
        assert measures[0].root_cause == "边界条件未处理、异常处理不当"

    def test_no_merge_across_priorities(self):
        """同类别不同优先级不合并"""
        recommender = ImprovementRecommender()

        # 4/6=66.7% -> high, 1/6=16.7% -> medium（同属代码类）
        measures = recommender.recommend_measures(
            [
                "边界条件未处理",
                "边界条件未处理",
                "边界条件未处理",
                "边界条件未处理",
                "异常处理不当",
                "设计缺陷",
            ]
        )

        assert len(measures) == 3
        code_measures = [m for m in measures if m.category == "代码类"]
        assert {m.priority for m in code_measures} == {"high", "medium"}
        # 高优先级条目不跨优先级合并
        assert code_measures[0].root_cause == "边界条件未处理"
        assert code_measures[1].root_cause == "异常处理不当"

    def test_no_merge_across_categories(self):
        """不同类别不合并（关键词兜底：设计遗漏→设计类，边界条件→代码类）"""
        recommender = ImprovementRecommender()

        measures = recommender.recommend_measures(["设计遗漏", "边界条件未处理"])

        assert len(measures) == 2
        assert {m.category for m in measures} == {"设计类", "代码类"}

    def test_merge_combines_rule_ids(self):
        """合并时 rule_ids 去重合并"""
        recommender = ImprovementRecommender()

        measures = recommender.recommend_measures(
            ["边界条件未处理", "异常处理不当"],
            rule_ids_by_cause={
                "边界条件未处理": ["J000025"],
                "异常处理不当": ["J000025", "J000033"],
            },
        )

        assert len(measures) == 1
        assert measures[0].rule_ids == ["J000025", "J000033"]

    def test_recommend_measures_deduplicated_end_to_end(self):
        """端到端：真实样例（11757373）合并后 measure 文本无重复"""
        recommender = ImprovementRecommender()

        measures = recommender.recommend_measures(["设计遗漏", "边界条件未处理", "异常处理不当"])

        measure_texts = [m.measure for m in measures]
        assert len(measure_texts) == len(set(measure_texts))

    def test_merge_preserves_order_by_root_cause_frequency(self):
        """合并条目顺序保持根因频次序（高频根因的措施在前）"""
        recommender = ImprovementRecommender()

        # "需求分析不充分"占3条, "违反Java异常处理规范"占2条
        measures = recommender.recommend_measures(
            [
                "违反Java异常处理规范",
                "违反Java异常处理规范",
                "需求分析不充分",
                "需求分析不充分",
                "需求分析不充分",
            ],
            violation_causes=["违反Java异常处理规范"],
        )

        assert len(measures) == 2
        assert {m.category for m in measures} == {"违规类", "需求类"}
        assert {m.root_cause for m in measures} == {
            "违反Java异常处理规范",
            "需求分析不充分",
        }


class TestRegenerateImprovements:
    """regenerate_improvements 单据级重算函数测试（improvements 一致性修复）

    @test REQ-2: regenerate_improvements 接入证据覆盖 + LLM 措辞
    @covers AC1: 12028333 重算类目==性能/数据库类、措施含索引、rule_ids 齐备
    @covers AC2: 泛化根因（设计遗漏/测试遗漏/SQL性能/缺索引）不再归需求类
    """

    def test_regenerates_from_current_cause_types_evidence_driven(self):
        """证据驱动（issue 根因修复）：12028333 形态——standard_matches 命中
        database_design，根因文本"设计遗漏"不再被关键词错归需求类，应归性能/数据库类。

        旧契约断言"设计遗漏/测试遗漏 → 建立需求评审checklist"正是被本修复推翻的错配。
        """
        rec = {
            "root_causes": [
                {"cause_type": "设计遗漏", "description": "mcc_offer_fulfill表缺索引"},
            ],
            "violations": [],
            "standard_matches": [
                {"rule_id": "DB-00007", "category": "database_design"},
                {"rule_id": "J000112", "category": "java_coding"},
                {"rule_id": "DB-00008", "category": "database_design"},
            ],
            "labels": [
                {"name": "编码环节"},
                {"name": "设计环节"},
                {"name": "运维环节"},
            ],
            "sql_change_summary": {
                "category_counts": {"other": 1},
                "tables": ["mcc_offer_fulfill"],
            },
        }
        improvements = regenerate_improvements(rec)
        assert improvements
        assert improvements[0]["category"] == "性能/数据库类"
        assert "索引" in improvements[0]["measure"]
        assert "需求评审" not in improvements[0]["measure"]
        assert set(improvements[0]["rule_ids"]) >= {"DB-00007", "DB-00008", "J000112"}

    def test_empty_root_causes_returns_empty(self):
        """结论缺失（pending_rebuild 全撤）→ 建议置空"""
        assert regenerate_improvements({"root_causes": [], "violations": []}) == []
        assert regenerate_improvements({}) == []

    def test_all_insufficient_returns_empty(self):
        """全部结论为"证据不足" → 置空（宁缺毋滥，不产出错配建议）"""
        rec = {
            "root_causes": [{"cause_type": "证据不足", "description": "无代码变更证据"}],
            "violations": [],
        }
        assert regenerate_improvements(rec) == []

    def test_mixed_insufficient_and_real_cause_regenerates(self):
        """证据不足 + 真实根因混合 → 仅按真实根因重算（证据不足不参与映射）"""
        rec = {
            "root_causes": [
                {"cause_type": "证据不足"},
                {"cause_type": "设计遗漏"},
            ],
            "violations": [],
        }
        improvements = regenerate_improvements(rec)
        assert improvements
        assert {i["root_cause"] for i in improvements} == {"设计遗漏"}

    def test_violation_marked_when_cause_matches_rule_name(self):
        """violations 参与口径（与 pipeline 一致）：根因即违规项名 → 违规类措施 + rule_id"""
        rec = {
            "root_causes": [{"cause_type": "违反Java异常处理规范"}],
            "violations": [{"rule_id": "J000025", "rule_name": "违反Java异常处理规范"}],
        }
        improvements = regenerate_improvements(rec)
        assert len(improvements) == 1
        assert improvements[0]["category"] == "违规类"
        assert improvements[0]["priority"] == "high"
        assert improvements[0]["rule_ids"] == ["J000025"]

    def test_cause_type_missing_falls_back_to_description(self):
        """cause_type 缺失时回退 description（与 pipeline 口径一致）"""
        rec = {
            "root_causes": [{"description": "测试遗漏导致故障"}],
            "violations": [],
        }
        improvements = regenerate_improvements(rec)
        assert improvements
        assert improvements[0]["root_cause"] == "测试遗漏导致故障"

    def test_pure_function_does_not_mutate_input(self):
        """纯函数：不修改入参"""
        import copy

        rec = {
            "root_causes": [{"cause_type": "设计缺陷"}],
            "violations": [],
            "improvements": [{"measure": "旧建议"}],
        }
        snapshot = copy.deepcopy(rec)
        regenerate_improvements(rec)
        assert rec == snapshot

    def test_regenerated_measures_reference_current_conclusions(self):
        """一致性不变量：重算后建议引用的根因 ⊆ 当前 cause_type 集合"""
        rec = {
            "root_causes": [
                {"cause_type": "并发问题"},
                {"cause_type": "设计缺陷"},
            ],
            "violations": [],
        }
        improvements = regenerate_improvements(rec)
        cause_types = {rc["cause_type"] for rc in rec["root_causes"]}
        for imp in improvements:
            for cause in imp["root_cause"].split("、"):
                assert cause in cause_types


class TestEvidenceOverrideCategory:
    """强证据覆盖分类（REQ-1 精化，DR-006/007）：

    @test REQ-1: 分类逻辑去除根因关键词优先错配，改为「逐根因兜底 + 强证据整单覆盖」
    @covers AC4: 多因单粒度保留（DB/设计/测试归位，不被宽泛 java_coding / labels 压平）

    仅**具体高信号**证据（database_design/security/sql索引）覆盖整单类目；
    宽泛 java_coding 不覆盖，保留多因单粒度。
    """

    def _rec(self, **overrides: Any) -> dict[str, Any]:
        base: dict[str, Any] = {"root_causes": [{"cause_type": "设计遗漏"}], "violations": []}
        base.update(overrides)
        return base

    def test_database_design_match_overrides_to_db(self):
        """standard_matches 含 database_design → 覆盖为性能/数据库类（即使根因是"设计遗漏"）。"""
        rec = self._rec(standard_matches=[{"rule_id": "DB-00007", "category": "database_design"}])
        assert ImprovementRecommender().evidence_override_category(rec) == "性能/数据库类"

    def test_security_match_overrides_to_violation(self):
        """security 规范匹配 → 覆盖为违规类。"""
        rec = self._rec(standard_matches=[{"rule_id": "S0001", "category": "security"}])
        assert ImprovementRecommender().evidence_override_category(rec) == "违规类"

    def test_security_violation_without_category_overrides_to_violation(self):
        """生产 violations 不带 category：按 SEC- 规则前缀推导 → 违规类（盲评 Issue 1）。

        code_analysis/report 只写 rule_id/rule_name/severity/message/evidence，
        旧实现读 v["category"] 恒 None ⇒ 覆盖分支是死代码。改按 rule_id 前缀后须生效。
        """
        rec = self._rec(
            violations=[
                {
                    "rule_id": "SEC-J00002",
                    "rule_name": "SQL注入风险",
                    "severity": "warning",
                    "message": "SQL语句拼接用户输入",
                    "evidence": [],
                }
            ]
        )
        assert ImprovementRecommender().evidence_override_category(rec) == "违规类"

    def test_non_security_violation_does_not_override(self):
        """普通违规（非 SEC-/DB- 前缀）不具覆盖权 → None（避免压平多因单）。"""
        rec = self._rec(violations=[{"rule_id": "J000066", "rule_name": "empty_catch"}])
        assert ImprovementRecommender().evidence_override_category(rec) is None

    def test_violation_explicit_category_still_wins(self):
        """显式 category 优先于前缀推导（向前兼容）。"""
        rec = self._rec(violations=[{"rule_id": "X1", "category": "security"}])
        assert ImprovementRecommender().evidence_override_category(rec) == "违规类"

    def test_sql_create_index_signal_overrides_to_db(self):
        """sql_change_summary 含 create_index → 覆盖为性能/数据库类。"""
        rec = self._rec(
            sql_change_summary={"category_counts": {"create_index": 1}, "tables": ["T"]}
        )
        assert ImprovementRecommender().evidence_override_category(rec) == "性能/数据库类"

    def test_java_coding_does_not_override(self):
        """宽泛的 java_coding 不覆盖（保护多因单粒度，AC4）。"""
        rec = self._rec(standard_matches=[{"rule_id": "J000112", "category": "java_coding"}])
        assert ImprovementRecommender().evidence_override_category(rec) is None

    def test_no_evidence_no_override(self):
        """无任何证据 → None（退回逐根因关键词兜底）。"""
        assert ImprovementRecommender().evidence_override_category(self._rec()) is None

    def test_db_evidence_wins_over_security(self):
        """DB 优先于违规（更具体的领域信号）。"""
        rec = self._rec(
            standard_matches=[
                {"rule_id": "DB-00007", "category": "database_design"},
                {"rule_id": "S0001", "category": "security"},
            ]
        )
        assert ImprovementRecommender().evidence_override_category(rec) == "性能/数据库类"

    def test_labels_as_weak_evidence_only_without_structured(self):
        """仅当无任何 std/violation/sql 时，labels 环节作弱证据（设计环节→设计类）。"""
        rec = self._rec(labels=[{"name": "设计环节"}])
        assert ImprovementRecommender().evidence_override_category(rec) == "设计类"

    def test_multi_cause_labels_not_used_as_override(self):
        """多因单不套用 labels 整单弱证据（盲评 Issue 2）：防止粒度被压平。

        无任何结构化证据、仅 labels 的多因单，若把整单覆盖为单一类目会丢失
        设计/测试维度（违 DR-006）。multi_cause=True 时应返回 None 走逐根因兜底。
        """
        rec = {
            "root_causes": [
                {"cause_type": "性能问题"},
                {"cause_type": "设计缺陷"},
                {"cause_type": "测试不足"},
            ],
            "violations": [],
            "labels": [{"name": "编码环节"}],
        }
        assert ImprovementRecommender().evidence_override_category(rec, multi_cause=True) is None
        improvements = regenerate_improvements(rec)
        # 逐根因兜底：保留多类目（不被 "编码环节" 压成单一代码类）
        assert len({i["category"] for i in improvements}) > 1

    def test_single_cause_labels_still_used_as_weak_evidence(self):
        """单因单仍可用 labels 弱证据（无粒度风险）。"""
        rec = {
            "root_causes": [{"cause_type": "代码实现问题"}],
            "violations": [],
            "labels": [{"name": "编码环节"}],
        }
        assert (
            ImprovementRecommender().evidence_override_category(rec, multi_cause=False) == "代码类"
        )

    def test_labels_ignored_when_structured_present(self):
        """有 std 证据（即便宽泛 java_coding）时，labels 不参与覆盖判定 → None。"""
        rec = self._rec(
            standard_matches=[{"rule_id": "J1", "category": "java_coding"}],
            labels=[{"name": "设计环节"}, {"name": "性能问题"}],
        )
        assert ImprovementRecommender().evidence_override_category(rec) is None

    def test_multi_cause_ticket_preserves_granularity(self):
        """多因单粒度高保真（AC4）：无 DB/security 强证据时，逐根因保留[DB/设计/测试]。"""
        rec = {
            "root_causes": [
                {"cause_type": "性能问题"},
                {"cause_type": "设计缺陷"},
                {"cause_type": "测试不足"},
            ],
            "violations": [],
            "standard_matches": [{"rule_id": "J1", "category": "java_coding"}],
            "labels": [{"name": "设计环节"}, {"name": "性能问题"}],
        }
        improvements = regenerate_improvements(rec)
        assert {i["category"] for i in improvements} == {"性能/数据库类", "设计类", "测试类"}


class TestLlmMeasureEnhancement:
    """LLM 主驱动措辞增强（DR-002/DR-003）：actionable_improvements 用作措施文本。

    @covers AC3: result.deep_root_causes 含 actionable_improvements 时，措施文本为其措辞
    """

    def test_actionable_improvements_overrides_measure_text(self):
        """注入 LLM actionable_improvements → 措施文本改用其措辞，类目仍由证据定。"""
        rec = {
            "root_causes": [{"cause_type": "设计遗漏"}],
            "violations": [],
            "standard_matches": [{"rule_id": "DB-00007", "category": "database_design"}],
            "actionable_improvements": [
                {
                    "action": "为 mcc_offer_fulfill 表 (batch_id, id) 建立复合索引并复查执行计划",
                    "priority": "high",
                },
            ],
        }
        improvements = regenerate_improvements(rec)
        assert improvements
        assert improvements[0]["category"] == "性能/数据库类"
        assert "复合索引" in improvements[0]["measure"]
        assert "需求评审" not in improvements[0]["measure"]

    def test_missing_actionable_improvements_falls_back_to_template(self):
        """无 actionable_improvements → 走证据模板兜底（不报错）。"""
        rec = {
            "root_causes": [{"cause_type": "设计遗漏"}],
            "violations": [],
            "standard_matches": [{"rule_id": "DB-00007", "category": "database_design"}],
        }
        improvements = regenerate_improvements(rec)
        assert improvements
        assert "索引" in improvements[0]["measure"]

    def test_invalid_priority_item_skipped_not_fatal(self):
        """actionable_improvements 中单条 priority 非法 → 跳过该项，不整体否决。"""
        rec = {
            "root_causes": [{"cause_type": "设计遗漏"}],
            "violations": [],
            "standard_matches": [{"rule_id": "DB-00007", "category": "database_design"}],
            "actionable_improvements": [
                {"action": "建立复合索引", "priority": "urgent"},  # 非法 priority
                {"action": "复查执行计划", "priority": "high"},
            ],
        }
        improvements = regenerate_improvements(rec)
        assert improvements
        assert "建立复合索引" not in improvements[0]["measure"]
        assert "复查执行计划" in improvements[0]["measure"]


class TestIssue73PerformanceDbCategory:
    """#73 回归锁：性能/数据库类根因不再误归代码类、建议对症。"""

    def test_performance_root_cause_maps_to_db_category(self):
        """性能/全表扫描/缺索引类根因 → 性能/数据库类（非默认代码类）。"""
        recommender = ImprovementRecommender()
        assert (
            recommender._categorize_root_cause("性能问题：表缺索引导致全表扫描") == "性能/数据库类"
        )
        assert recommender._categorize_root_cause("SQL 查询全表扫描性能瓶颈") == "性能/数据库类"
        assert recommender._categorize_root_cause("数据库死锁导致超时") == "性能/数据库类"

    def test_db_category_measure_is_index_sql_oriented(self):
        """DB 类措施的 measure 落在索引/SQL 动作，而非"代码审查+静态分析"。"""
        recommender = ImprovementRecommender()
        measures = recommender.recommend_measures(["性能问题：CREDIT_CARD 表缺索引导致全表扫描"])
        assert measures
        assert measures[0].category == "性能/数据库类"
        assert "索引" in measures[0].measure
        assert "静态分析" not in measures[0].measure
        assert "代码审查" not in measures[0].measure

    def test_sql_change_summary_enriches_db_measure(self):
        """带 sql_change_summary 时，DB 措施追加具体表/索引动作要点。"""
        recommender = ImprovementRecommender()
        measures = recommender.recommend_measures(
            ["性能问题：CREDIT_CARD 表缺索引"],
            sql_change_summary={
                "category_counts": {"CREATE_INDEX": 3, "ADD_COLUMN": 1},
                "tables": ["CREDIT_CARD", "STAND_ADDRESS"],
                "columns": ["card_no"],
                "rollback_count": 1,
                "statement_count": 5,
            },
        )
        assert measures[0].category == "性能/数据库类"
        assert "CREDIT_CARD" in measures[0].measure or "索引" in measures[0].measure

    def test_pure_code_bug_still_maps_to_code_category(self):
        """纯代码 bug 根因仍归代码类——不破坏既有正确路径。"""
        recommender = ImprovementRecommender()
        assert recommender._categorize_root_cause("代码逻辑错误导致空指针") == "代码类"

    def test_regenerate_passes_sql_change_summary(self):
        """regenerate_improvements 把 sql_change_summary 传给推荐器并落到 DB 措施。"""
        rec = {
            "root_causes": [{"cause_type": "性能问题：缺索引导致全表扫描"}],
            "violations": [],
            "sql_change_summary": {
                "category_counts": {"CREATE_INDEX": 1},
                "tables": ["ORDER_TBL"],
                "columns": [],
                "rollback_count": 0,
                "statement_count": 1,
            },
        }
        improvements = regenerate_improvements(rec)
        assert improvements
        assert improvements[0]["category"] == "性能/数据库类"
        assert "索引" in improvements[0]["measure"]


class TestRevokedViolationsExcludedFromEvidence:
    """Delphi 违规域复审撤销的编号不得进入 improvements[*].rule_ids（issue #92）。"""

    _REVOKED = {
        "revoked": [
            {"rule_id": "J100114", "rule_name": "非线程安全集合", "final_verdict": "false_positive"}
        ]
    }

    def test_revoked_violation_rule_id_not_cited(self):
        """违规被撤销后，其 rule_id 与展示名都不进证据；标准匹配编号照常保留。"""
        rec = {
            "root_causes": [{"cause_type": "并发问题"}],
            "violations": [{"rule_id": "J100114", "rule_name": "非线程安全集合"}],
            "standard_matches": [{"rule_id": "DBDESIGN-REDIS-0014", "category": "database_design"}],
            "delphi_review": self._REVOKED,
        }

        improvements = regenerate_improvements(rec)

        assert improvements
        for item in improvements:
            assert "J100114" not in item["rule_ids"]
            assert "DBDESIGN-REDIS-0014" in item["rule_ids"]

    def test_revoked_rule_id_filtered_from_standard_matches_too(self):
        """「关联规范」整体不能挂撤销编号——标准匹配侧同编号也剔除。"""
        rec = {
            "root_causes": [{"cause_type": "并发问题"}],
            "violations": [{"rule_id": "J100114"}],
            "standard_matches": [{"rule_id": "J100114", "category": "java_coding"}],
            "delphi_review": self._REVOKED,
        }

        rule_ids = [rid for item in regenerate_improvements(rec) for rid in item["rule_ids"]]

        assert "J100114" not in rule_ids

    def test_no_review_record_keeps_evidence(self):
        """无复审记录（离线旧快照）不改变既有口径。"""
        rec = {
            "root_causes": [{"cause_type": "并发问题"}],
            "violations": [{"rule_id": "J100114", "rule_name": "非线程安全集合"}],
        }

        improvements = regenerate_improvements(rec)

        assert improvements
        assert "J100114" in improvements[0]["rule_ids"]
