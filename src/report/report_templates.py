"""报告渲染模板：单故障 / 聚类 / 批量的 markdown 与 HTML 模板串。

从 `src/report/generator.py` 拆出（2026-12-17，随 `report_data` 同批）：四个
模板常量共 700+ 行，是**渲染资产**而非数据容器，与数据容器分开放。
`generator` 在 `ReportGenerator` 的渲染点直接 import 使用，既有
`from src.report.generator import DEFAULT_TEMPLATE` 的测试读法因回流绑定不变。
"""

DEFAULT_TEMPLATE = """# 故障复盘分析报告

## 基本信息

- **任务ID**: {{ task_id }}
- **标题**: {{ title }}
- **概要**: {{ summary }}

{% if degradations %}
## ⚠️ 证据缺口（本次结论是在缺少这些证据的情况下得出的）

下列条目是本次执行的**事实陈述**，不是对结论质量的评价：它们说明本次没有拿到哪类证据、因此哪些维度缺少依据。

{% for note in degradations %}
- **[{{ note.step }}]** {{ note.reason }}{% if note.impact %} —— 影响：{{ note.impact }}{% endif %}
{% endfor %}
{% endif %}{% if segments %}
## 故障详情

{% for segment in segments %}
### {{ segment.type }}

{{ segment.content }}

{% endfor %}
{% endif %}

{% if code_change_analysis %}
## 代码变更分析

{% if code_change_analysis.summary %}
### 变更概览

- 提交次数: {{ code_change_analysis.summary.total_commits }}
- 变更文件数: {{ code_change_analysis.summary.total_files_changed }}
{% if code_change_analysis.summary.authors %}
- 作者: {{ code_change_analysis.summary.authors | join(', ') }}
{% endif %}
{% if code_change_analysis.summary.modules %}
- 涉及模块: {{ code_change_analysis.summary.modules | join(', ') }}
{% endif %}
{% endif %}

{% if code_change_analysis.diff_stats %}
### Diff统计

- 新增行数: {{ code_change_analysis.diff_stats.total_added }}
- 删除行数: {{ code_change_analysis.diff_stats.total_removed }}
{% endif %}

{% if code_change_analysis.detected_patterns %}
### 检测到的代码模式

{% for pattern in code_change_analysis.detected_patterns %}
- {{ pattern.type }}
{% endfor %}
{% endif %}

{% if code_change_analysis.analysis_text %}
### 分析摘要

{{ code_change_analysis.analysis_text }}
{% endif %}
{% if code_change_analysis.diff_unreliable %}
> ⚠️ **本次 diff 口径不可靠**{% if code_change_analysis.diff_scope %}（scope: {{ code_change_analysis.diff_scope }}）{% endif %}{% if code_change_analysis.diff_unreliable_reason %}：{{ code_change_analysis.diff_unreliable_reason }}{% endif %}。不可信文件的 diff 已从代码分析中排除，相关代码结论请人工核对。
{% elif code_change_analysis.diff_scope %}
- diff 口径: {{ code_change_analysis.diff_scope }}
{% endif %}
{% endif %}

{%- if sql_change_summary %}
## 数据库脚本证据

数据库模型变更脚本的确定性解析结果（不含脚本原文，脱敏口径见使用说明 §5.1）：

{% if sql_change_summary.category_counts %}
### 语句类别

| 类别 | 语句数 |
| --- | --- |
{% for category, count in sql_change_summary.category_counts.items() %}
| {{ category }} | {{ count }} |
{% endfor %}
{% endif %}

{% if sql_change_summary.tables %}
- 涉及表: {{ sql_change_summary.tables | join(', ') }}
{% endif %}
{% if sql_change_summary.columns %}
- 涉及列: {{ sql_change_summary.columns | join(', ') }}
{% endif %}
- 回滚脚本数: {{ sql_change_summary.rollback_count }}
- 语句总数: {{ sql_change_summary.statement_count }}

{% if sql_probe_chain %}
### 取数回退链

| 级别 | 单号 | 结果 | 说明 |
| --- | --- | --- | --- |
{% for attempt in sql_probe_chain %}
| {{ attempt.level }} | {{ attempt.request }} | {{ attempt.outcome }} | {{ attempt.detail }} |
{% endfor %}
{% endif %}
{% endif %}

{% if violations %}
## 规范违规检测

{% for violation in violations %}
- **[{{ violation.severity }}] {{ violation.rule_name }}{{ ' (' + violation.rule_id + ')' if violation.rule_id }}**: {{ violation.message }}
{% if violation.evidence %}
  - 证据: {{ violation.evidence | join(' ｜ ') if violation.evidence is not string else violation.evidence | truncate(400) }}
{% endif %}
{% if violation.justification %}
  - 认定说明: {{ violation.justification }}
{% endif %}
{% if violation.delphi_verdict %}
  - Delphi 复审: {{ '共识确认' if violation.delphi_verdict == 'violation' else ('专家分歧，待人工裁决' if violation.delphi_verdict == 'diverged' else ('复审撤销（证据不足）' if violation.delphi_verdict == 'insufficient_evidence' else '复审撤销')) }}{% if violation.delphi_reason %} — {{ violation.delphi_reason | truncate(200) }}{% endif %}
{% endif %}
{% endfor %}
{% endif %}

{% if standards_section_visible %}
## 规范匹配

故障分析结论与研发规范库的语义匹配结果：
{% if standards_match_note %}
> {{ standards_match_note }}
{% endif %}
{% for match in standard_matches %}
- **{{ match.rule_id }} {{ match.rule_title }}** [{{ '违反' if match.relation == 'violated' else '相关' }}] ({{ match.level }}) - 相似度: {{ "%.2f"|format(match.similarity) }}
  {% if match.evidence %}证据: {{ match.evidence }}{% endif %}

{% endfor %}
{% if not standard_matches %}
- 本次无匹配条款
{% endif %}
{% endif %}

{% if labels %}
## 分类标签

{% for label in labels %}
- **{{ label.name }}** ({{ label.category }})
  {% if label.description %}{{ label.description }}{% endif %}

{% endfor %}
{% endif %}

{% if root_causes %}
## 根因分析

{% for group in root_cause_groups %}
### {{ group.cause_type }}

{% for cause in group.causes %}
{{ cause.description }}

**证据**:
{% for evidence in cause.evidence %}
- {{ evidence }}
{% endfor %}
{% if cause.conclusion_verdict %}
  - 结论域复审: {{ '复审确认' if cause.conclusion_verdict == 'confirmed' else ('专家分歧，待人工裁决' if cause.conclusion_verdict == 'diverged' else ('复审撤销（证据不足）' if cause.conclusion_verdict == 'insufficient_evidence' else '复审撤销（与事实不符）')) }}{% if cause.conclusion_reason %} — {{ cause.conclusion_reason | truncate(200) }}{% endif %}
{% endif %}

{% endfor %}
{% endfor %}
{% endif %}

{% if deep_root_causes %}
### 深度根因（5 层追问）
{% for cause in deep_root_causes %}
- **[{{ cause.layer }}]** {{ cause.root_cause }}{% if cause.why_reason %}（依据: {{ cause.why_reason | truncate(200) }}）{% endif %}{% if cause.evidence %}（证据: {{ cause.evidence | truncate(200) }}）{% endif %}
{% endfor %}
{% endif %}

{% if conclusion_review %}
## 结论域复审

多专家匿名共识裁决复盘结论（Delphi）：

{% if conclusion_review.conclusion_status == 'pending_rebuild' %}
> ⚠️ 本单复盘结论已全部被复审撤销，标记**待人工重建**（不自动重算）。
{% endif %}
{% if conclusion_review.reviewer_error %}
> ⚠️ 复审专家全部调用失败，结论未经真实复核（保守保留），**复审失败待人工甄别**。
{% endif %}
{% for item in conclusion_review.revoked or [] %}
{% set conclusion_labels = {'refuted': '复审撤销（与事实不符）', 'insufficient_evidence': '复审撤销（证据不足）', 'confirmed': '复审确认', 'diverged': '专家分歧，待人工裁决'} %}
- **[{{ item.cause_type }}] {{ item.description | truncate(120) }}** — {{ conclusion_labels.get(item.conclusion_verdict, '复审撤销') }}{% if item.conclusion_reason %} — {{ item.conclusion_reason | truncate(200) }}{% endif %}
{% endfor %}
{% if not conclusion_review.revoked %}
- 无撤销项
{% endif %}
{% endif %}

{% if delphi_review %}
## 违规复审审计（Delphi）

- 复审时间: {{ delphi_review.reviewed_at }} ｜ 方法: {{ delphi_review.method }} ｜ 专家: {{ delphi_review.reviewers | join(', ') }} ｜ 轮次上限: {{ delphi_review.max_rounds }}
{% for item in delphi_review.revoked or [] %}
{% set verdict_labels = {'false_positive': '撤销（误报）', 'insufficient_evidence': '撤销（证据不足）', 'violation': '保留（共识确认）', 'diverged': '保留（专家分歧，待人工裁决）'} %}
- **{{ item.rule_name or item.rule_id }}{{ ' (' + item.rule_id + ')' if item.rule_id and item.rule_name }}**: {{ item.message }} — {{ verdict_labels.get(item.delphi_verdict, item.delphi_verdict) }}{% if item.delphi_reason %} ｜ {{ item.delphi_reason | truncate(200) }}{% endif %}
{% endfor %}
{% if not delphi_review.revoked %}
- 无撤销项
{% endif %}
{% endif %}

{% if improvements %}
## 改进建议与行动项

{% for imp in improvements %}
{{ loop.index }}. **[{{ imp.priority }}] {{ imp.measure }}**
   - 针对根因: {{ imp.root_cause }}
{% if imp.category %}   - 类别: {{ imp.category }}
{% endif %}{% if imp.acceptance_criteria %}   - 验收标准: {{ imp.acceptance_criteria }}
{% endif %}{% if imp.expected_impact %}   - 预期效果: {{ imp.expected_impact }}
{% endif %}{% if imp.rule_ids %}   - 关联规范: {{ imp.rule_ids | join(', ') }}
{% endif %}
{% endfor %}
{% elif suggestions %}
## 改进建议

{% for suggestion in suggestions %}
{{ loop.index }}. {{ suggestion }}
{% endfor %}
{% endif %}

---
*{{ metadata.disclaimer }}*

*报告生成时间: {{ metadata.generated_at }}*
"""


# 单故障 HTML 的兜底模板 DEFAULT_HTML_TEMPLATE 定义在 BATCH_TEMPLATE 之后：
# 与 templates/single.html.j2 内容等价（契约测试逐字节比对两份）。仅在自定义
# template_dir 没带 single.html.j2 时才会走到这里。渲染时必须开 autoescape——
# 故障单标题/描述是外部文本，原来的内联模板用 Template(...) 默认不转义，
# 等于把工单内容当 HTML 注入。

CLUSTER_TEMPLATE = """# 故障聚类分析报告

## 聚类概览

- **聚类ID**: {{ cluster_id }}
- **任务数量**: {{ task_count }}

## 聚类标签

{% for label in labels %}
- {{ label.name }} ({{ label.category }})
{% endfor %}

## 共同特征

{{ summary }}

{% if common_root_causes %}
## 共同根因

{% for cause in common_root_causes %}
- {{ cause.cause_type }}: {{ cause.description }}
{% endfor %}
{% endif %}

{% if suggestions %}
## 改进建议

{% for suggestion in suggestions %}
{{ loop.index }}. {{ suggestion }}
{% endfor %}
{% endif %}

{% if tasks %}
## 成员故障单

| 任务ID | 标题 |
| --- | --- |
{% for task in tasks %}
| {{ task.task_id }} | {{ task.title }} |
{% endfor %}
{% endif %}

---
*聚类分析报告*
"""


BATCH_TEMPLATE = """# 批量故障分析报告

## 总体概览

- **总任务数**: {{ total_tasks }}
- **聚类数量**: {{ cluster_count }}

{% if overall_summary %}
{{ overall_summary }}
{% endif %}

## 聚类汇总

{% for cluster in cluster_reports %}
### 聚类 {{ cluster.cluster_id }} ({{ cluster.task_count }} 个任务)

{{ cluster.summary[:300] }}

{% if cluster.labels %}
标签: {{ cluster.labels|map(attribute='name')|join(', ') }}
{% endif %}

{% if cluster.tasks %}
| 任务ID | 标题 |
| --- | --- |
{% for task in cluster.tasks %}
| {{ task.task_id }} | {{ task.title }} |
{% endfor %}
{% endif %}

{% endfor %}

{% if recommendations %}
## 整体建议

{% for rec in recommendations %}
{{ loop.index }}. {{ rec }}
{% endfor %}
{% endif %}

---
*批量分析报告 - 生成时间: {{ generated_at }}*
"""

DEFAULT_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>故障复盘分析报告 - {{ task_id }}</title>
<style>
/* `overflow-wrap: anywhere`：长路径 / 提交哈希 / SQL 标识符是单个不可断 token，
   390 宽度下会把整页撑出横向滚动（实测 375 → 1256px），列表项与表格尤其如此。 */
body { font-family: "Microsoft YaHei", Arial, sans-serif; line-height: 1.6; overflow-wrap: anywhere; max-width: 1100px; margin: 0 auto; padding: clamp(16px, 4vw, 40px); color: #1a202c; }
h1 { color: #2c3e50; }
h2 { color: #34495e; border-bottom: 2px solid #eee; padding-bottom: 10px; }
h3 { color: #4a5568; }
/* #82 可读性：正文限宽居中；长文本与代码保留原始换行；表格改为可横向滚动。 */
.prose { white-space: pre-wrap; word-break: break-word; }
.code { background: #f6f8fa; border: 1px solid #e1e4e8; border-radius: 4px; padding: 10px 12px; white-space: pre-wrap; word-break: break-word; max-height: 60vh; overflow: auto; font-size: 0.9em; }
.table-wrap { overflow-x: auto; }
.table-wrap table { border-collapse: collapse; }
.table-wrap th, .table-wrap td { border: 1px solid #e1e4e8; padding: 6px 10px; text-align: left; }
.toc { background: #f7fafc; border: 1px solid #e2e8f0; border-radius: 4px; padding: 10px 16px; margin: 16px 0 24px; }
.toc ul { margin: 6px 0 0 0; padding-left: 20px; }
.toc a { color: #2b6cb0; text-decoration: none; }
.toc a:hover { text-decoration: underline; }
.match-note { background: #eef2f7; padding: 10px 15px; border-left: 4px solid #718096; margin: 8px 0; }
.section { margin-bottom: 30px; }
.label { display: inline-block; background: #e3f2fd; padding: 5px 10px; margin: 5px; border-radius: 4px; }
.root-cause { background: #fff3e0; padding: 15px; border-left: 4px solid #ff9800; margin: 10px 0; }
.violation { background: #fde8e8; padding: 10px 15px; border-left: 4px solid #e53e3e; margin: 8px 0; }
.match { background: #ebf8ff; padding: 10px 15px; border-left: 4px solid #3182ce; margin: 8px 0; }
.review { background: #edf2f7; padding: 12px 15px; border-left: 4px solid #4a5568; margin: 8px 0; }
/* 图表：**纯 CSS 条形图，无 JS、无外部依赖**——报告要能被转发、离线打开，
   引 CDN 会让收件人看到空白。宽度用百分比内联给出（见模板循环），
   这里只管外观。 */
.chart { margin: 14px 0 22px; }
.chart-title { font-weight: 600; color: #4a5568; margin-bottom: 6px; }
.chart-row { display: flex; align-items: center; gap: 8px; margin: 3px 0; font-size: 0.92em; }
.chart-label { flex: 0 0 auto; min-width: 6em; max-width: 14em; color: #4a5568; overflow-wrap: anywhere; }
.chart-bar-wrap { flex: 1 1 auto; background: #edf2f7; border-radius: 3px; overflow: hidden; }
.chart-bar { height: 14px; background: #4299e1; }
.chart-value { flex: 0 0 auto; font-variant-numeric: tabular-nums; color: #2d3748; min-width: 2em; text-align: right; }
.improvement { background: #e8f5e9; padding: 10px 15px; margin: 5px 0; border-radius: 4px; }
.meta { color: #666; font-size: 0.9em; }
/* 边界声明要盖过 .meta 的浅灰小字：它是这份文件对读者唯一 self-describing 的
   "我只是参考输入"提示，被转发的 HTML 里没人会去翻手册。 */
.disclaimer { color: #b31d1d; font-size: 0.95em; font-weight: 600; }
/* 证据缺口区块（#32）：结论是在缺证据的情况下得出的，这件事必须在结论**前面**被看到。
   转发的 HTML 里没有手册、也没有 stderr——只有这一块能替本次运行说话。 */
.gap { background: #fffbea; border: 1px solid #f6c343; border-left: 5px solid #e0a800; padding: 12px 16px; margin: 10px 0; }
.gap h2 { border-bottom: none; margin-top: 0; color: #8a6100; }
.gap ul { margin: 8px 0 0 0; }
.gap li { margin-bottom: 6px; }
/* 阶段状态徽标（#26 REQ-3）：六阶段执行状态的机器可判枚举，同源呈现给人看。
   degraded ≠ failed：前者是"在降级状态下得出"，后者是"这一步没有产出"。 */
.badge { display: inline-block; font-size: 12px; padding: 1px 8px; border-radius: 10px; margin-left: 8px; vertical-align: middle; border: 1px solid; }
.badge-success { background: #e6f6e6; color: #1a7f37; border-color: #1a7f37; }
.badge-no_material { background: #eef2f7; color: #57606a; border-color: #57606a; }
.badge-degraded { background: #fff8e1; color: #9a6700; border-color: #9a6700; }
.badge-failed { background: #ffebe9; color: #cf222e; border-color: #cf222e; }
</style>
</head>
<body>
{%- macro stage_badge(stage) -%}
{%- set st = stage_status.get(stage) if stage_status else none -%}
{%- set labels = {'success': '成功', 'no_material': '无素材', 'degraded': '降级', 'failed': '失败'} -%}
{%- if st -%}<span class="badge badge-{{ st }}">{{ labels.get(st, st) }}</span>{%- endif -%}
{%- endmacro -%}
<h1>故障复盘分析报告</h1>
{% if toc %}
<nav class="toc">
<p class="meta">章节导航</p>
<ul>
{% for item in toc %}
<li><a href="#{{ item.id }}">{{ item.title }}</a></li>
{% endfor %}
</ul>
</nav>
{% endif %}
{% if degradations %}
<div class="section">
<div class="gap">
<h2 id="evidence-gaps">⚠️ 证据缺口（本次结论是在缺少这些证据的情况下得出的）</h2>
<p class="meta">下列条目是本次执行的<strong>事实陈述</strong>，不是对结论质量的评价：它们说明本次没有拿到哪类证据、因此哪些维度缺少依据。判断结论是否可用时请先看这里。</p>
<ul>
{% for note in degradations %}
<li><strong>[{{ note.step }}]</strong> {{ note.reason }}{% if note.impact %} —— 影响：{{ note.impact }}{% endif %}</li>
{% endfor %}
</ul>
</div>
</div>
{%- endif %}
<div class="section">
<h2 id="basic">基本信息{{ stage_badge('fetch') }}</h2>
<p><strong>任务ID:</strong> {{ task_id }}</p>
<p><strong>标题:</strong> {{ title }}</p>
{% if summary %}
<p class="prose"><strong>概要:</strong> {{ summary }}</p>
{% endif %}
</div>

{% if segments %}
<div class="section">
<h2 id="segments">故障详情{{ stage_badge('preprocess') }}</h2>
{% for segment in segments %}
<h3>{{ segment.type }}</h3>
{% if segment.type in ('commit', 'log', 'stack_trace', 'introduce_task_diff', 'image_evidence') %}
<pre class="code">{{ segment.content }}</pre>
{% else %}
<p class="prose">{{ segment.content }}</p>
{% endif %}
{% endfor %}
</div>
{% endif %}

{% if code_change_analysis %}
<div class="section">
<h2 id="code-change">代码变更分析{{ stage_badge('code_change') }}</h2>
{% if code_change_analysis.summary %}
<h3>变更概览</h3>
<ul>
<li>提交次数: {{ code_change_analysis.summary.total_commits }}</li>
<li>变更文件数: {{ code_change_analysis.summary.total_files_changed }}</li>
{% if code_change_analysis.summary.authors %}
<li>作者: {{ code_change_analysis.summary.authors | join(', ') }}</li>
{% endif %}
{% if code_change_analysis.summary.modules %}
<li>涉及模块: {{ code_change_analysis.summary.modules | join(', ') }}</li>
{% endif %}
</ul>
{% endif %}
{% if code_change_analysis.diff_stats %}
<h3>Diff统计</h3>
<ul>
<li>新增行数: {{ code_change_analysis.diff_stats.total_added }}</li>
<li>删除行数: {{ code_change_analysis.diff_stats.total_removed }}</li>
</ul>
{% endif %}
{% if code_change_analysis.detected_patterns %}
<h3>检测到的代码模式</h3>
<ul>
{% for pattern in code_change_analysis.detected_patterns %}
<li>{{ pattern.type }}</li>
{% endfor %}
</ul>
{% endif %}
{% if code_change_analysis.analysis_text %}
<h3>分析摘要</h3>
<p>{{ code_change_analysis.analysis_text }}</p>
{% endif %}
{% if code_change_analysis.diff_unreliable %}
<p class="violation">⚠️ <strong>本次 diff 口径不可靠</strong>{% if code_change_analysis.diff_scope %}（scope: {{ code_change_analysis.diff_scope }}）{% endif %}{% if code_change_analysis.diff_unreliable_reason %}：{{ code_change_analysis.diff_unreliable_reason }}{% endif %}。不可信文件的 diff 已从代码分析中排除，相关代码结论请人工核对。</p>
{% elif code_change_analysis.diff_scope %}
<p class="meta">diff 口径: {{ code_change_analysis.diff_scope }}</p>
{% endif %}</div>
{% endif %}

{%- if sql_change_summary %}
<div class="section">
<h2 id="sql">数据库脚本证据{{ stage_badge('sql_evidence') }}</h2>
<p class="meta">数据库模型变更脚本的确定性解析结果（不含脚本原文，脱敏口径见使用说明 §5.1）：</p>
{% if sql_change_summary.category_counts %}
<h3>语句类别</h3>
<div class="table-wrap">
<table>
<thead><tr><th>类别</th><th>语句数</th></tr></thead>
<tbody>
{% for category, count in sql_change_summary.category_counts.items() %}
<tr><td>{{ category }}</td><td>{{ count }}</td></tr>
{% endfor %}
</tbody>
</table>
</div>
{% endif %}
<ul>
{% if sql_change_summary.tables %}
<li>涉及表: {{ sql_change_summary.tables | join(', ') }}</li>
{% endif %}
{% if sql_change_summary.columns %}
<li>涉及列: {{ sql_change_summary.columns | join(', ') }}</li>
{% endif %}
<li>回滚脚本数: {{ sql_change_summary.rollback_count }}</li>
<li>语句总数: {{ sql_change_summary.statement_count }}</li>
</ul>
{% if sql_probe_chain %}
<h3>取数回退链</h3>
<div class="table-wrap">
<table>
<thead><tr><th>级别</th><th>单号</th><th>结果</th><th>说明</th></tr></thead>
<tbody>
{% for attempt in sql_probe_chain %}
<tr><td>{{ attempt.level }}</td><td>{{ attempt.request }}</td><td>{{ attempt.outcome }}</td><td>{{ attempt.detail }}</td></tr>
{% endfor %}
</tbody>
</table>
</div>
{% endif %}
</div>
{% endif %}

{% if violations %}
<div class="section">
<h2 id="violations">规范违规检测{{ stage_badge('rules') }}</h2>
{% for violation in violations %}
<div class="violation">
<p><strong>[{{ violation.severity }}] {{ violation.rule_name }}{{ ' (' + violation.rule_id + ')' if violation.rule_id }}</strong>: {{ violation.message }}</p>
{% if violation.evidence %}
<p><strong>证据:</strong> {{ violation.evidence | join(' ｜ ') if violation.evidence is not string else violation.evidence | truncate(400) }}</p>
{% endif %}
{% if violation.justification %}
<p class="meta">认定说明: {{ violation.justification }}</p>
{% endif %}
{% if violation.delphi_verdict %}
<p class="meta">Delphi 复审: {{ '共识确认' if violation.delphi_verdict == 'violation' else ('专家分歧，待人工裁决' if violation.delphi_verdict == 'diverged' else ('复审撤销（证据不足）' if violation.delphi_verdict == 'insufficient_evidence' else '复审撤销')) }}{% if violation.delphi_reason %} — {{ violation.delphi_reason | truncate(200) }}{% endif %}</p>
{% endif %}
</div>
{% endfor %}
</div>
{% endif %}

{% if standards_section_visible %}
<div class="section">
<h2 id="standards">规范匹配{{ stage_badge('standards_match') }}</h2>
<p>故障分析结论与研发规范库的语义匹配结果：</p>
{% if standards_match_note %}
<p class="match-note">{{ standards_match_note }}</p>
{% endif %}
{% for match in standard_matches %}
<div class="match">
<p><strong>{{ match.rule_id }} {{ match.rule_title }}</strong> [{{ '违反' if match.relation == 'violated' else '相关' }}] ({{ match.level }}) - 相似度: {{ "%.2f"|format(match.similarity) }}</p>
{% if match.evidence %}
<p class="meta">证据: {{ match.evidence }}</p>
{% endif %}
</div>
{% endfor %}
{% if not standard_matches %}
<p class="meta">本次无匹配条款</p>
{% endif %}
</div>
{% endif %}

{% if labels %}
<div class="section">
<h2 id="labels">分类标签{{ stage_badge('analysis') }}</h2>
{% for label in labels %}
<span class="label"><strong>{{ label.name }}</strong> ({{ label.category }}){% if label.description %} - {{ label.description }}{% endif %}</span>
{% endfor %}
</div>
{% endif %}

{% if charts %}
<div class="section">
<h2 id="charts">统计图表{{ stage_badge('analysis') }}</h2>
<p class="meta">每张图都是某一列的分组计数（不做加权、不做评分）。条形长度以本图最大值为基准。</p>
{% for chart in charts %}
<div class="chart">
<div class="chart-title">{{ chart.title }}</div>
{% for label in chart.labels %}
<div class="chart-row">
<span class="chart-label">{{ label }}</span>
<span class="chart-bar-wrap"><span class="chart-bar" style="width: {{ chart.percent[loop.index0] }}%"></span></span>
<span class="chart-value">{{ chart.datasets[0].data[loop.index0] }}</span>
</div>
{% endfor %}
</div>
{% endfor %}
</div>
{% endif %}

{% if root_causes %}
<div class="section">
<h2 id="root-causes">根因分析{{ stage_badge('analysis') }}</h2>
{% for group in root_cause_groups %}
<h3>{{ group.cause_type }}</h3>
{% for cause in group.causes %}
<div class="root-cause">
<p>{{ cause.description }}</p>
{% if cause.evidence %}
<p><strong>证据:</strong></p>
<ul>
{% for evidence in cause.evidence %}
<li>{{ evidence }}</li>
{% endfor %}
</ul>
{% endif %}
{% if cause.conclusion_verdict %}
<p class="meta">结论域复审: {{ '复审确认' if cause.conclusion_verdict == 'confirmed' else ('专家分歧，待人工裁决' if cause.conclusion_verdict == 'diverged' else ('复审撤销（证据不足）' if cause.conclusion_verdict == 'insufficient_evidence' else '复审撤销（与事实不符）')) }}{% if cause.conclusion_reason %} — {{ cause.conclusion_reason | truncate(200) }}{% endif %}</p>
{% endif %}
</div>
{% endfor %}
{% endfor %}
</div>
{% endif %}
{% if deep_root_causes %}
<h3>深度根因（5 层追问）</h3>
{% for cause in deep_root_causes %}
<div class="root-cause">
<p><strong>[{{ cause.layer }}]</strong> {{ cause.root_cause }}</p>
{% if cause.why_reason %}
<p class="meta">判断依据: {{ cause.why_reason | truncate(200) }}</p>
{% endif %}
{% if cause.evidence %}
<p class="meta">证据: {{ cause.evidence | truncate(200) }}</p>
{% endif %}
</div>
{% endfor %}
{% endif %}

{% if conclusion_review %}
<div class="section">
<h2 id="conclusion-review">结论域复审{{ stage_badge('delphi_review') }}</h2>
<p>多专家匿名共识裁决复盘结论（Delphi）：</p>
{% if conclusion_review.conclusion_status == 'pending_rebuild' %}
<p class="violation">⚠️ 本单复盘结论已全部被复审撤销，标记<strong>待人工重建</strong>（不自动重算）。</p>
{% endif %}
{% if conclusion_review.reviewer_error %}
<p class="violation">⚠️ 复审专家全部调用失败，结论未经真实复核（保守保留），<strong>复审失败待人工甄别</strong>。</p>
{% endif %}
{% set conclusion_labels = {'refuted': '复审撤销（与事实不符）', 'insufficient_evidence': '复审撤销（证据不足）', 'confirmed': '复审确认', 'diverged': '专家分歧，待人工裁决'} %}
{% for item in conclusion_review.revoked or [] %}
<div class="review"><p><strong>[{{ item.cause_type }}]</strong> {{ item.description | truncate(120) }} — {{ conclusion_labels.get(item.conclusion_verdict, '复审撤销') }}{% if item.conclusion_reason %} — {{ item.conclusion_reason | truncate(200) }}{% endif %}</p></div>
{% endfor %}
{% if not conclusion_review.revoked %}
<p class="meta">无撤销项</p>
{% endif %}
</div>
{% endif %}

{% if delphi_review %}
<div class="section">
<h2 id="delphi-audit">违规复审审计（Delphi）{{ stage_badge('delphi_review') }}</h2>
<p class="meta">复审时间: {{ delphi_review.reviewed_at }} ｜ 方法: {{ delphi_review.method }} ｜ 专家: {{ delphi_review.reviewers | join(', ') }} ｜ 轮次上限: {{ delphi_review.max_rounds }}</p>
{% set verdict_labels = {'false_positive': '撤销（误报）', 'insufficient_evidence': '撤销（证据不足）', 'violation': '保留（共识确认）', 'diverged': '保留（专家分歧，待人工裁决）'} %}
{% for item in delphi_review.revoked or [] %}
<div class="review"><p><strong>{{ item.rule_name or item.rule_id }}{{ ' (' + item.rule_id + ')' if item.rule_id and item.rule_name }}</strong>: {{ item.message }} — {{ verdict_labels.get(item.delphi_verdict, item.delphi_verdict) }}{% if item.delphi_reason %} ｜ {{ item.delphi_reason | truncate(200) }}{% endif %}</p></div>
{% endfor %}
{% if not delphi_review.revoked %}
<p class="meta">无撤销项</p>
{% endif %}
</div>
{% endif %}

{% if improvements %}
<div class="section">
<h2 id="improvements">改进建议与行动项{{ stage_badge('analysis') }}</h2>
{% for imp in improvements %}
<div class="improvement">
<p><strong>{{ loop.index }}. [{{ imp.priority }}] {{ imp.measure }}</strong></p>
<p class="meta">针对根因: {{ imp.root_cause }}{% if imp.category %} ｜ 类别: {{ imp.category }}{% endif %}</p>
{% if imp.acceptance_criteria %}
<p>验收标准: {{ imp.acceptance_criteria }}</p>
{% endif %}
{% if imp.expected_impact %}
<p>预期效果: {{ imp.expected_impact }}</p>
{% endif %}
{% if imp.rule_ids %}
<p class="meta">关联规范: {{ imp.rule_ids | join(', ') }}</p>
{% endif %}
</div>
{% endfor %}
</div>
{% elif suggestions %}
<div class="section">
<h2 id="suggestions">改进建议</h2>
{% for suggestion in suggestions %}
<div class="improvement">{{ loop.index }}. {{ suggestion }}</div>
{% endfor %}
</div>
{% endif %}

<div class="meta">
<p class="disclaimer">{{ metadata.disclaimer }}</p>
<p>报告生成时间: {{ metadata.generated_at }}</p>
</div>
</body>
</html>
"""
