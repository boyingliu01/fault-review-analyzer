# Sprint Decisions (sprint-20260904-37)

## Decision DR-001
- **Phase**: 2/6 DESIGN
- **Question**: 三场景任务模型（同步 vs 异步）
- **Options**: 统一异步+单任务可选同步 / 仅批量异步 / 全部同步
- **Choice**: 统一异步 + 单任务可选同步
- **Rationale**: 单耗 5-15 分钟（D8），批量同步必超时；研发云集成需要异步受理；单任务按钮场景保留同步快捷方式
- **Timestamp**: 2026-09-04

## Decision DR-002
- **Phase**: 2/6 DESIGN
- **Question**: Incident 附加信息用途
- **Options**: 进分析输入+展示 / 仅展示 / 配置开关
- **Choice**: 进 LLM 分析输入 + 报告展示
- **Rationale**: 信息更全结论可能更准；需回归验证 prompt 变更影响
- **Timestamp**: 2026-09-04

## Decision DR-003
- **Phase**: 2/6 DESIGN
- **Question**: Excel 格式适配策略
- **Options**: 内置模板+灵活列映射 / 仅预定义模板 / 模板注册机制
- **Choice**: 内置模板 + 灵活列映射
- **Rationale**: eDo 真实列结构已由用户提供样例确认；关键词词典兜底；识别失败可显式传 column_mapping
- **Timestamp**: 2026-09-04

## Decision DR-004
- **Phase**: 2/6 DESIGN
- **Question**: 批量输出物形式
- **Options**: JSON汇总+报告文件 / Excel为主 / 对接Streamlit UI
- **Choice**: JSON 汇总 + 报告文件（Excel 汇总 + HTML/MD 落盘可下载）
- **Rationale**: 复用现有 ReportGenerator 与报告体系；对接外部系统需要 JSON
- **Timestamp**: 2026-09-04

## Decision DR-005
- **Phase**: 2/6 DESIGN
- **Question**: 非缺陷类 Incident（补充需求/配置错误）处理
- **Choice**: 分析所有关联了 urId 的单子；没有单号的无法分析（校验跳过并记录 skipped_rows）
- **Rationale**: 用户原话："分析所有关联了urID的单子。没有这个单号的你也分析不了"
- **Timestamp**: 2026-09-04

## Decision DR-006
- **Phase**: 2/6 DESIGN
- **Question**: 完成通知方式
- **Choice**: 轮询 + 可选回调（callback_url，失败重试 3 次）
- **Rationale**: 研发云自动触发适合回调；人工批量用轮询
- **Timestamp**: 2026-09-04

## Decision DR-007
- **Phase**: 2/6 DESIGN
- **Question**: 人工结论列（泄漏原因/改进措施）是否进 LLM 输入
- **Choice**: 不进 LLM 输入（防反向锚定），仅透传报告展示（设计中待用户最终确认项）
- **Rationale**: 项目教训（LLM prompt 反向锚定风险）；系统独立分析才有与人工结论对照的价值
- **Timestamp**: 2026-09-04

## Decision DR-008
- **Phase**: 1/6 PREP
- **Question**: 旧 sprint 残留状态（sprint-1788494963272）
- **Choice**: --force 覆盖（自动备份到 .sprint-history/）
- **Rationale**: 旧 sprint 的 PR #20 已合并且交付完成，状态卡在验收环节属历史残留
- **Timestamp**: 2026-09-04

## Decision DR-009
- **Phase**: 2/6 DESIGN（独立评审 C1 修复衍生）
- **Question**: 幂等语义（原 v1 设计错误声称"结论命中缓存不重复 LLM"）
- **Choice**: 受理层幂等 + job 内断点续跑；跨触发默认重算
- **Rationale**: 现有 cache 仅缓存原始 task_data，结论无任何持久化；LLM 非确定性下旧结论复用违背准确性第一；成本后果显式告知调用方
- **Timestamp**: 2026-09-04

## Decision DR-010
- **Phase**: 2/6 DESIGN（评审降级记录）
- **Question**: Delphi 多专家共识评审（R1/R2）
- **Choice**: 降级为单独立评审员（GeneralPurpose 子代理）
- **Rationale**: 三个 delphi-* 专家代理底层模型（Qwen3.7-Max/GLM-5.2/DeepSeek-V4-Pro）均已弃用不可用（error 40506）；按 sprint-flow 失败处理原则"工具缺失 SKIP 不 BLOCK"执行
- **Timestamp**: 2026-09-04

## Decision DR-011
- **Phase**: 2/6 DESIGN（用户反馈，取代 DR-009 的单一重算语义）
- **Question**: 同一单重复触发复盘的语义
- **Choice**: conclusion_mode 双模式：force（强制重算并覆盖，默认）/ reuse（已有结论直接返回）；新增结论级持久化（data/jobs.db conclusions 表，task_id 单版本覆盖式）
- **Rationale**: 用户原话要求 API 区分"返回之前已有的复盘结论"与"强制重新复盘并覆盖"；默认 force 保持准确性优先
- **Timestamp**: 2026-09-04

## Decision DR-012
- **Phase**: 2/6 DESIGN（用户确认）
- **Question**: DR-007 防锚定最终确认
- **Choice**: 人工结论列（泄漏原因/改进措施/有效预防措施）不进 LLM 输入，仅报告对照展示
- **Rationale**: 用户选择推荐项；避免反向锚定，保持系统独立分析对照价值
- **Timestamp**: 2026-09-04

## Decision DR-013
- **Phase**: 2/6 DESIGN（用户指示）
- **Question**: 设计评审方式（用户未直接批准 v2）
- **Choice**: 启动 delphi-review 技能对设计文档 v3 做多专家评审
- **Rationale**: 用户明确选择"启动delphi-review"
- **Timestamp**: 2026-09-04

## Decision DR-014
- **Phase**: 5/6 SHIP
- **Question**: 分支完成决策（VERSION-GATE 后的 4 选项）
- **Options**: 本地合并 / 创建 PR / 仅 push 分支 / 暂停
- **Choice**: Commit + 直接本地 merge 到 master 并 push（无 PR 评审环节）
- **Rationale**: 用户完全信任 delphi 评审结果（3×APPROVED，consensus 1.0），立即进入 beta UAT
- **Timestamp**: 2026-09-06

## Decision DR-015
- **Phase**: 6/6 CLOSE
- **Question**: USER ACCEPTANCE（sprint-flow 强制手动验收）
- **Choice**: 验收通过——三场景 API 适配交付物 UAT 确认
- **Rationale**: 用户手动确认；授权 CLOSE 收尾（worktree/分支清理）
- **Timestamp**: 2026-09-06

## Decision DR-016
- **Phase**: 6/6 CLOSE（#369 返工指标）
- **Question**: 本 sprint 返工度量
- **Choice**: 代码返工 2 轮（delphi R1：3C+14M+23m；R2：2M+6m）+ SHIP 排障 2 项
  （hook ruff 误报 E-6 / tests mypy 25 处）；全部修复后全量基线一致（1892P/9S），
  无第三次修复循环
- **Rationale**: 返工集中在评审发现的真实缺陷，未出现回改已修复项（learnings 反馈闭环有效）
- **Timestamp**: 2026-09-06
