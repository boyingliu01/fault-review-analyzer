# SLICE-2+5 红态证据（tests/analyzer/test_database_model_change_category.py，R-9 TDD red-first）

运行：`pytest tests/analyzer/test_database_model_change_category.py -n0` ⇒ **6 failed, 2 passed**（2026-10-13，实现前）。

2 passed 为两条反向守卫（无脚本 ⇒ 不注入、不铸造），红态下预期即绿。

## 红因逐条（全部为语义红：类目缺失 / 注入缺失，无 import 错误级红）

E   AssertionError: CAUSE_TYPES 缺 database_model_change 类目——数据库模型变更根因在现有根因轴上不可表达（红因：类目缺失）
E   AssertionError: prompt 未携带脚本证据 ⇒ 铸造 provider 回落'编码错误'；根因结论无 database_model_change（红因：注入缺失）
E   AssertionError: Java+SQL 共存样本中脚本证据被代码变更证据淹没 ⇒ 未铸造数据库类目（红因：注入缺失/吞并）
E   AssertionError: prompt 缺数据库脚本证据段（红因：注入缺失）
E   AssertionError: 脚本原文头部（预算内）未进 prompt
E   AssertionError: Delphi 结论复审输入（fault_info）缺数据库脚本证据段（红因：注入缺失）
FAILED tests/analyzer/test_database_model_change_category.py::TestCauseTypeRegistry::test_cause_types_contains_database_model_change
FAILED tests/analyzer/test_database_model_change_category.py::TestSqlOnlyFixture::test_sql_only_scripts_cast_database_model_change
FAILED tests/analyzer/test_database_model_change_category.py::TestCoexistingFixture::test_java_and_sql_evidence_coexist
FAILED tests/analyzer/test_database_model_change_category.py::TestPromptInjection::test_reasoning_and_labeling_prompts_carry_script_evidence
FAILED tests/analyzer/test_database_model_change_category.py::TestPromptInjection::test_script_head_truncated_to_budget
FAILED tests/analyzer/test_database_model_change_category.py::TestDelphiConclusionReviewInput::test_conclusion_review_fault_info_carries_sql_evidence

## 完整输出

```
============================= test session starts =============================
platform win32 -- Python 3.12.10, pytest-9.1.1, pluggy-1.6.0
rootdir: D:\Study\LLM\Bug聚类分析\.worktrees\sprint-20261012-235834
configfile: pyproject.toml
plugins: anyio-4.12.1, Faker-40.8.0, langsmith-0.7.12, asyncio-1.3.0, base-url-2.1.0, cov-7.0.0, mock-3.15.1, playwright-0.9.0, xdist-3.8.0, syrupy-5.5.3
asyncio: mode=Mode.AUTO, debug=False, asyncio_default_fixture_loop_scope=None, asyncio_default_test_loop_scope=function
collected 8 items

tests\analyzer\test_database_model_change_category.py FF.FFFF.           [100%]

================================== FAILURES ===================================
____ TestCauseTypeRegistry.test_cause_types_contains_database_model_change ____
tests\analyzer\test_database_model_change_category.py:260: in test_cause_types_contains_database_model_change
    assert "database_model_change" in CAUSE_TYPES, (
E   AssertionError: CAUSE_TYPES 缺 database_model_change 类目——数据库模型变更根因在现有根因轴上不可表达（红因：类目缺失）
E   assert 'database_model_change' in ['需求不明确', '需求理解偏差', '需求变更管理', '设计缺陷', '设计遗漏', '架构不合理', ...]
_____ TestSqlOnlyFixture.test_sql_only_scripts_cast_database_model_change _____
tests\analyzer\test_database_model_change_category.py:279: in test_sql_only_scripts_cast_database_model_change
    assert any(rc["cause_type"] == "database_model_change" for rc in result.root_causes), (
E   AssertionError: prompt 未携带脚本证据 ⇒ 铸造 provider 回落'编码错误'；根因结论无 database_model_change（红因：注入缺失）
E   assert False
E    +  where False = any(<generator object TestSqlOnlyFixture.test_sql_only_scripts_cast_database_model_change.<locals>.<genexpr> at 0x000001F0AE646740>)
__________ TestCoexistingFixture.test_java_and_sql_evidence_coexist ___________
tests\analyzer\test_database_model_change_category.py:333: in test_java_and_sql_evidence_coexist
    assert any(rc["cause_type"] == "database_model_change" for rc in result.root_causes), (
E   AssertionError: Java+SQL 共存样本中脚本证据被代码变更证据淹没 ⇒ 未铸造数据库类目（红因：注入缺失/吞并）
E   assert False
E    +  where False = any(<generator object TestCoexistingFixture.test_java_and_sql_evidence_coexist.<locals>.<genexpr> at 0x000001F0AE745490>)
---------------------------- Captured stderr call -----------------------------
2026-10-13 01:31:17.688 | INFO     | src.knowledge.manager:_load_category_file:108 - 加载规范类别: java_coding, 规则数: 143
2026-10-13 01:31:17.690 | INFO     | src.knowledge.manager:_load_category_file:108 - 加载规范类别: security, 规则数: 40
_ TestPromptInjection.test_reasoning_and_labeling_prompts_carry_script_evidence _
tests\analyzer\test_database_model_change_category.py:352: in test_reasoning_and_labeling_prompts_carry_script_evidence
    assert SQL_EVIDENCE_HEADING in prompt, (
E   AssertionError: prompt 缺数据库脚本证据段（红因：注入缺失）
E   assert '数据库脚本证据' in '故障单信息：\n- 标题：合成故障单-数据库模型变更回归夹具\n- 描述：订单表缺少状态列导致写入失败的合成描述\n- 状态：resolved\n- 优先级：high\n\n\n\n**注意**：如果上面的“commit”部分包含代码变更(diff)，请以代码变更作为分析的第一依据，故障描述仅作为背景参考。\n\n请分析并生成标签。'
__________ TestPromptInjection.test_script_head_truncated_to_budget ___________
tests\analyzer\test_database_model_change_category.py:370: in test_script_head_truncated_to_budget
    assert _IN_BUDGET_MARKER in all_prompts, "脚本原文头部（预算内）未进 prompt"
E   AssertionError: 脚本原文头部（预算内）未进 prompt
E   assert 'SQL-HEAD-IN-BUDGET-MARKER' in '故障单信息：\n- 标题：合成故障单-数据库模型变更回归夹具\n- 描述：订单表缺少状态列导致写入失败的合成描述\n- 状态：resolved\n- 优先级：high\n\n\n\n**注意**：如果上面的“commit”部分包含代码...作本身或修复后代码的设计形态定性为缺陷。\n3. 【引入缺陷任务单的代码变更】区块（若存在）来自引入该缺陷的任务单，其中的变更是缺陷引入的直接候选证据，优先级高于故障单自身的修复性变更。\n\n请进行根因分析，找出导致该故障的根本原因。'
_ TestDelphiConclusionReviewInput.test_conclusion_review_fault_info_carries_sql_evidence _
tests\analyzer\test_database_model_change_category.py:392: in test_conclusion_review_fault_info_carries_sql_evidence
    assert SQL_EVIDENCE_HEADING in blob, (
E   AssertionError: Delphi 结论复审输入（fault_info）缺数据库脚本证据段（红因：注入缺失）
E   assert '数据库脚本证据' in '{"task_id": 12345, "title": "合成故障单-数据库模型变更回归夹具", "description": "订单表缺少状态列导致写入失败的合成描述", "code_snippet": "--- a/Foo.jav...-- a/Foo.java\\n+++ b/Foo.java\\n+if (order.getStatus() == null) { order.setStatus(DEFAULT); }", "image_evidence": ""}'
---------------------------- Captured stderr call -----------------------------
2026-10-13 01:31:17.737 | INFO     | src.knowledge.manager:_load_category_file:108 - 加载规范类别: java_coding, 规则数: 143
2026-10-13 01:31:17.738 | INFO     | src.knowledge.manager:_load_category_file:108 - 加载规范类别: security, 规则数: 40
============================== warnings summary ===============================
tests/analyzer/test_database_model_change_category.py::TestSqlOnlyFixture::test_sql_only_scripts_cast_database_model_change
tests/analyzer/test_database_model_change_category.py::TestSqlOnlyFixture::test_no_scripts_no_cast_no_injection
tests/analyzer/test_database_model_change_category.py::TestCoexistingFixture::test_java_and_sql_evidence_coexist
tests/analyzer/test_database_model_change_category.py::TestPromptInjection::test_reasoning_and_labeling_prompts_carry_script_evidence
tests/analyzer/test_database_model_change_category.py::TestPromptInjection::test_script_head_truncated_to_budget
tests/analyzer/test_database_model_change_category.py::TestDelphiConclusionReviewInput::test_conclusion_review_fault_info_carries_sql_evidence
tests/analyzer/test_database_model_change_category.py::TestDelphiConclusionReviewInput::test_conclusion_review_input_without_scripts_has_no_sql_section
  D:\Study\LLM\Bug聚类分析\.venv\Lib\site-packages\pydantic\main.py:250: UserWarning: llm.temperature=0.7 达到/超过复盘分析类调用的建议上限 0.2（AGENTS.md/CLAUDE.md 口径）。高温度会让根因结论把「修复动作」脑补成「设计缺陷」（实测 11757372）。本次不阻断（#62 方案 B），但请确认这是有意为之；要强制拒绝请走方案 A（收紧为 lt=0.2）。
    validated_self = self.__pydantic_validator__.validate_python(data, self_instance=self)

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
=========================== short test summary info ===========================
FAILED tests/analyzer/test_database_model_change_category.py::TestCauseTypeRegistry::test_cause_types_contains_database_model_change
FAILED tests/analyzer/test_database_model_change_category.py::TestSqlOnlyFixture::test_sql_only_scripts_cast_database_model_change
FAILED tests/analyzer/test_database_model_change_category.py::TestCoexistingFixture::test_java_and_sql_evidence_coexist
FAILED tests/analyzer/test_database_model_change_category.py::TestPromptInjection::test_reasoning_and_labeling_prompts_carry_script_evidence
FAILED tests/analyzer/test_database_model_change_category.py::TestPromptInjection::test_script_head_truncated_to_budget
FAILED tests/analyzer/test_database_model_change_category.py::TestDelphiConclusionReviewInput::test_conclusion_review_fault_info_carries_sql_evidence
=================== 6 failed, 2 passed, 7 warnings in 1.76s ===================
```
