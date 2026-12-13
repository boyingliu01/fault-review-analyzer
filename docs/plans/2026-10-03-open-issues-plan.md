# Open Issues 整体处置规划（2026-10-03）

> 本文件是本批"处理项目所有 open issue"的**总规划**与**事实基线**。
> 纪律依据：`docs/ROADMAP.md` §0（面板处置判据）。

## 0. 事实基线（开工时实测，非推测）

| 项 | 值 | 取证命令 |
|---|---|---|
| 仓库 HEAD | `5d6a919` | `git rev-parse HEAD` |
| 与 origin 同步 | 0/0（无 ahead/behind） | `git rev-list --left-right --count origin/master...HEAD` |
| 全量测试 | **2299 passed, 93 deselected, 0 failed** | `python -m pytest --cov=src -q` |
| 覆盖率 | **88.99%**（阈值 82%，`pyproject` 唯一事实源） | 同上 |
| ruff | All checks passed | `ruff check src/ tests/ scripts/` |
| mypy src | Success: no issues found in 136 files | `mypy src/` |
| mypy scripts | Success: no issues found in 42 files | `mypy scripts/` |
| Python | 3.12.10（.venv） | `python -c "import sys;print(sys.version)"` |

**重要更正**：工作区 `output/open-issues.json`（2026-09-14，21 条）已过期，
与 GitHub 权威面不一致。本批一律以 `gh issue list --state open` 为准（33 条），
快照已重存为 `output/live-issues.json`。

## 1. 33 条 open issue 的四类处置

用户 2026-10-03 决策：**只做 A 类（22 条）代码债；B/C/D 类（11 条）出具处置意见但不改代码。**

### A 类：可判假的工程债 / 缺陷 —— 本批实做（22 条）

| # | 标题要点 | 主要落点 |
|---|---|---|
| 27 | API 服务面未接配置校验（fail-closed 只覆盖 CLI） | `src/api/dependencies.py`, `server.py` |
| 28 | `llm.provider` 是从不生效的装饰字段 | `src/analyzer/llm_provider.py`, config |
| 29 | 纯删除型代码变更不进 LLM 语义分析 | `src/analyzer/handlers/code_analysis.py`, `pipeline.py` |
| 30 | 10 个异常类零抛出点 | `src/core/exceptions.py` + 接线点 |
| 31 | `run_single` 兜底丢弃 traceback | `src/analyzer/pipeline.py` |
| 32 | 降级标记未贯通到产物 | `PipelineResult` + report 模板 |
| 33 | `src/utils/metrics.py` 零产线读者 | 接线或删 |
| 34 | 根目录 18 个未纳管脚本 | 逐文件删/收编 |
| 35 | fail-closed 日志早于 `setup_logging` | `src/cli/config_entry.py` |
| 36 | 规则装载面是假的 | `src/rules/engine.py`, config |
| 37 | 规范链路无锁面（183 条 production 无测试） | `tests/` 新增契约测试 |
| 38 | 复发检测算法级缺陷 | `src/feedback/recurrence_detector.py` |
| 39 | `RetrainingTrigger` 死代码 | `src/feedback/trigger.py` |
| 40 | gitleaks 漏检裸 key / 低熵 | `.gitleaks.toml` + fixture |
| 42 | mypy 豁免面腐烂（8/17 失效） | `pyproject.toml` + 删死 ignore |
| 43 | `ClusterScatterVisualizer` 生产零引用 | `src/ui/` 接线或删 |
| 44 | `src/` 三项未声明依赖 + plotly 连坐 | `pyproject.toml`, `explainability.py` |
| 46 | 本机 detect-secrets 不可复现拷贝 | 本机工具 + 自检脚本 |
| 47 | CI `Upload coverage` 恒失败被吞绿 | `.github/workflows/ci.yml` |
| 49 | 降级状态不进产物本体 | `build_single_report_payload` |
| 50 | 业务失败信封未识别（200+data:null） | `src/api/client.py` |
| 52 | diff 口径是分支聚合 + 假删除静默入库 | `src/api/client.py`, 产物面 |

### B 类：人工验收 —— 永不自动关单（4 条）

`#3` `#4` `#5` `#6`：P0 · 迭代2 的人工评判类验收（规范冲突/聚类质量/标签质量/5层根因）。
**保持 open**。依据 §0「人工验收，从未执行 → 保持 open（关掉等于谎称已验收）」。

阻塞源：`#1`（`DEVCLOUD_TOKEN` 已过期）⇒ 真实数据面不可用。
重启条件：① 取得有效令牌；② 由人工按各自 AC 逐条评判并留记录。

### C 类：被外部条件阻塞 —— 保持 open + 注明阻塞源（3 条）

| # | 阻塞源 |
|---|---|
| 1 | 令牌过期，属外部发放，非代码可解 |
| 2 | 端到端冒烟需真实数据；CI 现有 smoke job 是**离线**合成 fixture 冒烟，不含三件套 |
| 26 | 需外部团队实际使用并回收反馈（且 #48 未决） |

### D 类：特性 / 产品决策 —— 保持 open，本批不动（4 条）

| # | 待决事项 |
|---|---|
| 17 | 复发检测出口已可用，算法级缺陷 → 本批由 #38 处理；AC#3/#4（通知推送）未开工 |
| 18 | 三项 UI 缺口；AC1 真因 = #43（本批处理 #43 后其状态随之变化） |
| 48 | 规范库分发 A/B/C 需产品侧定性（"是否可外发资产"） |
| 51 | 需先确认内部平台是否有模型变更脚本取数契约（外部调研项） |

## 2. 关键依赖链（本批的施工顺序依据）

```
#50/#52（证据链真实性）
      ↓ 同源主题：产物不表达"我缺了什么证据"
#32/#49（降级标记贯通产物）
      ↓
#51（模型变更脚本通道，需外部契约确认 → 本批不动）

#38（复发算法）→ #17 AC#2 前置
#43 / #33 / #39 —— 同一形态：实现完整 + 测试齐全 + 生产零读者
      → 本批按 #43 自述的"一次性全量清面"口径处理
#36（规则装载面假）→ #48 的前置之一
```

## 3. 并行施工分组（不相交写面）

> 组间文件域不相交，避免并发写冲突。全量回归 2299 测试 ≈ 4.3 分钟/次。

| 组 | issues | 写面（不相交） |
|---|---|---|
| G1 API/证据链 | 50, 52, 29 | `src/api/client.py`, `src/analyzer/handlers/code_analysis.py` |
| G2 产物诚实度 | 32, 49, 31 | `src/core/models.py`(PipelineResult), `src/report/*`, `src/analyzer/pipeline.py` |
| G3 配置/规则面 | 27, 28, 35, 36 | `src/api/dependencies.py`, `src/analyzer/llm_provider.py`, `src/cli/config_entry.py`, `src/rules/*` |
| G4 清面（零读者资产） | 33, 34, 39, 43 | `src/utils/metrics.py`, 根目录脚本, `src/feedback/*`, `src/ui/*` |
| G5 门禁/依赖/类型 | 40, 42, 44, 46, 47 | `.gitleaks.toml`, `pyproject.toml`, `.github/workflows/ci.yml` |
| G6 测试面补锁 | 30, 37, 38 | `tests/*` 新增, `src/feedback/recurrence_detector.py` |

**G2 与 G6 对 `PipelineResult` 有交集风险** → G2 先行，G6 的 #30/#38 不碰 `models.py`。

## 4. 验证口径（用户 2026-10-03 决策）

- **每条 issue 完成后跑全量回归**（2299 测试 + 覆盖率 ≥82%）；
- 由**独立验证者**复核证据链/门禁类改动（#40/#46/#47/#50/#52）；
- 每条 issue 关单必须留**逐条 AC 判据注释**（附 commit 号与锁面测试名）；
- AC 部分达成的**不关单**，收窄标题与正文；
- 禁止在文档里钉住会随提交漂移的计数。

## 5. 明确不做（本批边界）

- 不关 #3~#6（人工验收）；
- 不代 #1 申请令牌、不伪造真实数据验证；
- 不动 #48 的 A/B/C 产品决策、不动 #51 的外部契约调研；
- 不做功能级交付动作（`docs/release-runbook.md`「构建」第 2 步移动交付分支指针）；
- 不运行 `pre-commit install`（会覆盖 xp-gate 门禁）。
