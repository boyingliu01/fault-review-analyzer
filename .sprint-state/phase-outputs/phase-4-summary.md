# Phase 4/6: VERIFY（验证）— Phase 摘要

**Sprint**: sprint-20261003-43
**日期**: 2026-10-03
**状态**: completed

## 目标

对 22 条 A 类 issue 的修复做**独立复核**与**全员静止后的全量回归**，产出可作关单依据的验证报告。

## outputs

- `output/final-regression-record.md` —— **权威读数**：2555 passed / 0 failed / 89.13% / exit 0（Lead 亲跑，全员静止，独立 basetemp `.pytest_lead_final`）
- `output/verification-report.md` —— 独立验证者报告 **13 节**（§0–§11 原始 + §13 G6 复核）；每节标注【我核实过的】vs【我采信他人自述的】
- `output/issue-{27,28,29,30,31,32,33,34,35,36,37,38,39,40,42,43,44,46,47,49,50,52}-acceptance.md` —— **22/22** 逐条 AC 判据 + 锁面测试名 + RED→GREEN 证据
- `output/issue-44-ac3-g6-record.md` —— #44 AC3 专项（Lead 手写版 → G6 改为复用 `import_optional`）
- `output/_g6_counterproof_{30,38,44}.py`、`output/_g6_{38_RED_evidence,30_counterproof_evidence,38_green_after_fix,full_regression}.txt` —— 可复跑反证与原始证据
- `output/phase2-evidence-exception.md` —— Phase 2 审计型 `--skip-evidence` 的诚实记录（Delphi 工具不可用）

## 核心方法：反向变异（mutation）+ 双向判据

**不看"测试绿了"，只看"把修复点还原后测试是否变红"**。本批实测：

| 对象 | 变异 | 结果 |
|---|---|---|
| #27 只读访问器 | 改成 `return manager.load(...)`（自曝的坑） | 2 红 |
| #27 路由接线 | 云档依赖降级为只读档 | 3 红 |
| #35 校验器静默 | 注入 `from loguru import logger` | 红 |
| #31 掩蔽不变式 | 异常消息泄进 log / `result.error` | 两向皆红，对照绿 |
| #50 信封判定 | 还原 HEAD 的 `client.py` | 12/17 红 |
| #30 接线 5 处 | 还原成裸异常 | 全红 |
| #38 修复点 A | `_canonical_order` → identity | 2 红 |
| #44 AC3 | 换回手写 try/except | 3 红（`.extra` 断言承重） |
| #47 codecov 步 | 有 token + `fail_ci_if_error: true` | **必须绿**（正控：证明锁判配置而非字面量） |
| #42 | 活体 `# type: ignore` 必须存活 | **正控绿**（防把真类型错误逼出来） |

## decisions

- **DR-011 全员静止后重跑为唯一权威**：并行期出现 5 类假红（文件被并发删除、账本文件在编辑、`linecache` 取回他人源码、共享 basetemp 的 SQLite 锁、快照窗口），逐条复跑**无一真实回归**。各组中间态（2437/2440/2439/2555）**不作最终证据**。
- **DR-012 反向变异报 GREEN = 锁面缺陷，不是实现缺陷**（G6 发现、`verifier` 独立背书）。G6 第一次对 #38 变异时 A/D 两处出 `GREEN(异常!)`：原夹具 7! 种输入只产出 1 种分组，**根本触发不了缺陷**；D 被 A 掩盖故行为层无从覆盖、只能靠文本锁。若无此自觉会**留下不受任何测试保护的修复点**。
- **DR-013 `linecache` 定论为"并发改写的确定性后果"**，与 `test_sprint_gate.py` 的真 flaky（失败名随机）**不得合并归因**。
- **DR-014 Lead 早期的 `test_sprint_gate.py` 机制判断（`$PYTHON` 空串）经 `verifier` 实测不成立，已更正**并写入报告 §7。Lead 的错误与 teammate 的错误同等登记。
- **DR-015 手写 try/except 被判为"同一件事第二份实现"**：G6 指出既有 `src/utils/optional_deps.py::import_optional` 才是唯一事实源，Lead 采纳并授权替换。**Lead 自己犯了本批正在修的那类错。**

## 关键归因（三项反直觉，均有实测支撑）

1. **覆盖率不能当改动好坏的判据**：最终 89.13% 高于基线 88.99%，但中间态曾降至 83.18%；且 G4 实测**删掉高覆盖模块会让总覆盖率下降**（被删的 `metrics.py` 覆盖率高于全仓均值，离场把分子分母一起拉低）。
2. **`test_sprint_gate.py` 是真 flaky、非本批引入**（同命令 4 跑 3 绿 1 红、失败名随机；该文件与 `githooks/sprint-gate.sh` 本批均未改动）。
3. **`#44` 的 `OptionalDependencyError.extra` 属性断言承重**：换回手写字符串版会 3 红——**"复用一个暴露 `.extra` 的类型"比"拼一句正确的话"强，因为后者无法被机器判定**。

## 未验证面（不夸大，已登记）

- `tests/e2e/**` **未跑**（需内网可达 + 真实 `DEVCLOUD_TOKEN`）。本批改了 `src/api/`，按 `AGENTS.md` 属"**必须显式跑 `-m e2e`**"的情形 ⇒ **发版前必须补跑**。
- Delphi 门禁证据缺失（`delphi-review` 工具本会话不可用，`~/.dsh/plugins` 不存在）⇒ Phase 2 用审计型 `--skip-evidence`，**拒绝伪造**。
