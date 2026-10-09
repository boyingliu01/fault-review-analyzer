# #67 analyze 产物落库 — 设计文档 v1 (sprint-20261009-01)

状态: 初版（方案 A 已裁定，DR-001/DR-002）→ 待 Delphi 评审
日期: 2026-10-09

## 1. 背景与目标

issue #67 实测：`analyze single <TID>` 产物只落盘文件不落库，`report generate <TID>`
只从缓存读 ⇒ AGENTS.md 宣称的 analyze→report 链路不可能成立，且两命令同名文件互相
覆盖（5392 → 854 字节）。根因是"读取面存在、写侧为空"（与 #65 同 failure class）。

目标：接通写侧（方案 A），并让"无分析产物"的 report generate 保持显式红（既有止血
行为不变），以双向锁测试钉住 AC3。

**不在本期范围**：API 侧 conclusions 表的任何改动；聚类报告链路；B 方案的"单事实源"
统一（留作后续重构）。

## 2. 数据面（src/cache/manager.py）

### 2.1 新表

```sql
CREATE TABLE IF NOT EXISTS analysis (
    task_id    INTEGER PRIMARY KEY,
    data       TEXT NOT NULL,        -- 分析产物 dict 的 JSON（键 = report 读取面契约）
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
)
```

- 在 `_init_db` 里与 `cache` 表一起建（老库文件升级即自动获得，无需迁移脚本）。
- TTL 语义与 `cache` 表一致（同一 `self.ttl`），惰性过期：`load_analysis` 读到过期行
  → 删行返回 None（与 `get_task` 同模式）。**不**在构造时清理（11955497 数据事故的
  既有纪律：构造无删除副作用）。

### 2.2 新方法

| 方法 | 行为 |
|---|---|
| `save_analysis(task_id, analysis: dict)` | 参数校验：task_id 须为正 int、analysis 须为 dict，违者 TypeError（写侧 bug 当场炸，不静默入库）；INSERT OR REPLACE；TTL 同 save_task |
| `load_analysis(task_id) -> dict \| None` | 惰性过期；非 dict 返回 None |
| `invalidate(task_id)` | **同时**删 `cache` 与 `analysis` 两表的该行（原始工单失效 ⇒ 其分析产物同失效） |
| `invalidate_all()` | 同上，两表全清 |
| `cleanup_expired()` | 两步：①两表各自清过期行（与现状同模式）；②**孤儿 GC**：`DELETE FROM analysis WHERE task_id NOT IN (SELECT task_id FROM cache)`——分析行的存在以对应工单行的存在为前提，工单被清则分析产物同轮被清（生命周期强绑定，回应 R1-C CI-01）。返回合计行数，调用方只当 bool 用，不破坏签名 |

`get_stats`/`get_index` 不动（CLI cache 命令的输出面不扩，控制回归面）。

## 3. 写侧（src/analyzer/pipeline.py）

### 3.1 产物映射（唯一一份）

模块级函数 `analysis_payload(result: PipelineResult) -> dict`：

```python
def analysis_payload(result: PipelineResult) -> dict[str, Any]:
    """PipelineResult → 分析产物（键 = report 命令读取面契约 _ANALYSIS_FIELDS）。"""
    payload: dict[str, Any] = {}
    if result.preprocessed and result.preprocessed.get("segments"):
        payload["segments"] = result.preprocessed["segments"]
    for key in ("labels", "root_causes", "violations", "code_change_analysis",
                "standard_matches", "standards_match_mode", "conclusion_review",
                "delphi_review", "improvements"):
        value = getattr(result, key, None)
        if value:
            payload[key] = value
    return payload
```

### 3.2 落库时机

`AnalysisPipeline._persist_analysis(result) -> None`：
- 仅当 `pipeline_config.use_cache` 为真（`--no-cache` = 完全不碰缓存，含写；
  文档注明该语义）且 `result.error` 为空且 payload 非空；
- `self._get_cache_manager().save_analysis(result.task_id, payload)`；
- 写失败（任何存储/序列化故障）不中断分析主流程：捕获后 `logger.warning` 降级登记，
  日志**必须含 task_id 与异常 repr**（回应 R1-B：无上下文的降级日志无法排查；
  对齐 #32 的降级纪律：显式说明，不靠日志反推）。

调用点：`run_single` 成功收尾处 + `run_batch` 循环内每个非 error 的 result。

## 4. 读侧（src/cli/commands/report.py）

- `generate` 单任务分支：`analysis = cache_manager.load_analysis(task_id) or {}`；
  `_analysis_kwargs(analysis)` / `_has_analysis(analysis)` / `_single_stem(analysis, tid)`
  改为吃 analysis 记录（`_ANALYSIS_FIELDS` 常量原样保留——它同时是读写两侧的契约键）。
- 批量分支：`load_analysis(tid)` 后同单任务口径。
- `_warn_if_no_analysis` 文案改为最终口径：*"任务 X 缓存中只有原始工单，无分析产物
  （analyze 的产物现在落库 analysis 表；此记录未执行过 analyze）。报告仅含基本信息
  （已另名落盘不覆盖），请先执行 `analyze single X`。"*——不再引用 #67 未完成时态。
- 既有止血行为**全部保留**：无分析产物 ⇒ `*_basic_report` 另名落盘 + exit 1
  （批量默认严格，`--allow-partial` 宽松出口）⇒ AC2 满足。

## 5. 行为矩阵（AC3 双向锁）

| 场景 | 预期 |
|---|---|
| fetch → analyze single → report generate | 渲染出标签/根因/规范匹配等小节，文件名 `task_<TID>_report.md`，exit 0 |
| fetch → （未 analyze）→ report generate | 仅基本信息，文件名 `task_<TID>_basic_report.md`，黄色警告，**exit 1** |
| analyze 后 invalidate 该任务 | `load_analysis` 返回 None（回退上一种） |
| analyze --no-cache | analysis 表无该行（不碰缓存语义） |
| analysis 行过期 | 同"未 analyze"（惰性过期） |
| 覆盖回归：analyze -o 与 report -o 同目录 | 不再同名：`task_<TID>_report.md` vs `task_<TID>_basic_report.md`；两份都含 "report" 保证 `report list` 可见 |

## 6. 测试计划

| 测试 | 锁什么 |
|---|---|
| tests/cache/test_analysis_store.py | save/load roundtrip；过期惰性删除；invalidate 双表联动；cleanup_expired 双表 |
| tests/analyzer/test_analysis_payload.py | 映射完整性：payload 键 ⊇ `_ANALYSIS_FIELDS` 中 result 侧 9 键 + segments；空 result ⇒ 空 payload（防读写两侧漂移，同 TestAnalysisFieldAlignment 思路） |
| tests/cli/test_report_chain.py（行为锁） | 用真实 CacheManager(tmp_path) + typer CliRunner：①analyze 后（直接 save_analysis 模拟 pipeline 写入）report 渲染出分析节 exit 0；②未 analyze exit 1 且 basic 另名；③同目录不覆盖 |
| pipeline 写侧 | run_single 后 save_analysis 被调用（mock/monkeypatch）；--no-cache 不写；error result 不写 |

## 7. 文档同步（AC4）

- `AGENTS.md` CLI 示例段：analyze→report 链路改为真实可成立口径（注明 --no-cache 不落库）。
- `src/cli/commands/report.py` 提示语：按 §4 文案。
- `docs/ARCHITECTURE.md`：数据流补"分析产物落 cache.db 的 analysis 表（TTL 同 cache 表）"。

## 8. 风险与边界

1. **老库升级**：`CREATE TABLE IF NOT EXISTS` 幂等，无迁移风险。
2. **双写不一致**：原始工单 TTL 与分析产物 TTL 各自独立计时（analyze 晚于 fetch）⇒
   可能出现"工单已过期被删、分析产物还在"。读侧 report 需先 `load_task` 成功才看
   analysis——工单不在缓存即提示 fetch（既有分支），天然规避"孤儿分析产物"。
3. **写入膨胀**：segments 可能大（长工单分词）；TTL 到期即清，且 invalidate 联动，
   与 cache 表同寿命，可接受。
4. **API 侧 run_single 复用**：若 API 作业也走 AnalysisPipeline.run_single，其产物会
   进 analysis 表——这是**收益**（report generate 因此能读 API 分析过的单），不改变
   API 自身 conclusions 链路，无回归面。

## 9. 对 R1 三专家意见的处置

### A（architecture）APPROVED(8)

| 意见 | 处置 |
|---|---|
| 双存储长期一致性（major） | 已在 §1 明确留作后续重构；本期范围外 |
| TTL 独立计时的读取顺序（major） | **升级为生命周期强绑定**（§2.2 孤儿 GC），读取顺序约束退居第二道防线 |
| segments 提取路径不同（minor） | §6 测试计划已含映射完整性测试，显式覆盖 segments 分支 |
| cache 命令可见性（minor） | `get_stats`/`get_index` 不扩（§2 已声明）；analysis 表对 `cache` CLI 不可见是本期有意的控制回归面决策 |
| 批量分支 load_analysis 口径（minor） | §4 已声明与单任务同口径 |

### B（technical）APPROVED(9)

| 意见 | 处置 |
|---|---|
| 空值丢写（minor） | 读写两侧共用 truthy 语义：空列表在写侧丢弃、读侧 `_analysis_kwargs` 本来就跳过 falsy——两侧对"空"的判定天然一致，不会丢合法状态。`standards_match_mode`（#64 的"空也有含义"信号）是非空字符串，恒存活 |
| 降级日志缺上下文（minor） | **吸收**：§3.2 日志必含 task_id + 异常 repr |
| analysis 表无版本标记（minor） | 本期不做：契约是仓内（report.py 常量 + 测试锁），schema 漂移由 tests/knowledge 式对齐测试判红；版本字段等真出现跨版本消费方再加 |
| save_analysis 无参数校验（minor） | **吸收**：§2.2 参数校验（task_id 正 int / data dict） |

### C（feasibility）REQUEST_CHANGES(8) → 待 Round 2 复审

| 意见 | 处置 |
|---|---|
| **CI-01 孤儿数据/TTL 不同步（critical）** | **接受并升级设计**：§2.2 cleanup_expired 增加孤儿 GC（`analysis.task_id NOT IN cache`），分析行存在性 ⇒ 工单行存在性，生命周期强绑定；invalidate 双表联动已有 |
| **CI-02 exit 0→1 破坏向后兼容（critical）** | **rebuttal（事实误报）**：exit 1 行为**不是本设计引入的**——v0.5.1 已上线（62af125 单任务另名落盘+exit 1；8055c71 批量同口径+--allow-partial 宽松出口），PUSH8 走查 3/3 APPROVED。本设计**保留**既有行为不动（§4）。CI/脚本兼容性在 v0.5.1 发布时已处理（--allow-partial 即迁移开关） |
| MC-01 SQLite 并发写（major） | rebuttal 为主：批量 analyze 是单进程顺序循环（run_batch 逐单 await），无多写者；跨进程场景由既有 busy_timeout=5000 + WAL + RLock 兜底，且写失败走 §3.2 显式降级登记（含 task_id）不静默丢 |
| MC-02 basic_report 文件名影响下游（major） | rebuttal：同 CI-02，另名落盘是 v0.5.1 已上线行为（62af125），非本设计变更；`report list` 的通配已兼容（仍含 "report"），下游按 `*_report*` 匹配不受影响 |
| MC-03 payload 映射维护成本（major/LOW） | §6 映射完整性测试锁（payload 键 ⊇ 契约键），漂移即红——与读侧 TestAnalysisFieldAlignment 同思路 |
| MI-01/MI-02（minor） | 接受现状：按 task_id 主键读，无需索引；invalidate_all 性能非本期面 |
