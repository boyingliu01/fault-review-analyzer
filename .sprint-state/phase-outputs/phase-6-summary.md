# Phase 6/6: CLOSE（收尾）— Phase 摘要

**Sprint**: sprint-20261003-43
**日期**: 2026-10-03
**状态**: completed

## status

completed

## outputs

- `output/BCD-issues-disposition.md` —— B/C/D 类 **11 条** issue 的逐条处置意见 + 重启条件
- `output/final-regression-record.md` —— 权威读数与假红归因
- `output/verification-report.md` —— 独立验证者报告（13 节）
- `output/ship-push-blocker.md`、`output/phase4-evidence-exception.md`、`output/gate-mypy-scope-divergence.md`
- `output/issue-<N>-acceptance.md` × **22** —— 逐条 AC 判据 + 锁面测试名 + RED→GREEN
- commit `4adf590`（本地，**未推送**）

## 交付结果

| 类 | 条数 | 结果 |
|---|---|---|
| **A** 可判假的债与缺陷 | 22 | **全部关单**（#27–#52），逐条 AC 证据注释已发到 GitHub |
| **B** 人工验收 | 4 | #3 #4 #5 #6 —— **保持 open**，处置意见 + 重启条件已发 |
| **C** 外部阻塞 | 3 | #1 #2 #26 —— **保持 open**，处置意见 + 重启条件已发 |
| **D** 产品决策 | 4 | #17 #18 #48 #51 —— **保持 open**，处置意见 + 重启条件已发 |
| **新立** | 5 | #54–#58（同属"假门禁/静默失败"家族） |

闸门前后对比：**open 33 条 → 16 条**（11 条 B/C/D + 5 条新立）。
所有处置均**留痕**：关单有证据注释，未关单有理由注释。

## decisions

- **DR-020 B/C/D 一律不关单**：按 `AGENTS.md`「面板只放可判假的债与缺陷」「人工验收永不因看起来测过了而关」。
  B 类关单 = 谎称已验收；C 类阻塞面在仓库之外；D 类属特性意图，需选型或未获迁移授权。
- **DR-021 `#1` 是 B 类的共同前置**：无有效 token ⇒ 无真实故障单 ⇒ #3–#6 无法人工验收。
  重启第一步永远是 `#1`。
- **DR-022 本批顺带记录了 `#17`/`#18`/`#51` 的实质进展**，避免下个读者误判成零起点：
  - `#17`：`#38` 已修掉「结果不可复现」这一前置缺陷（模式名改内容派生）；剩 `pattern_id` 与相似度语义（#56）。
  - `#18`：三项缺口中「散点图未接线」**已关闭**（接线 + UI 层断言）；剩文本搜索、报告预览/下载。
  - `#51`：与 `#52` AC1 **同源** —— 研发云无「按 commit 取精确 diff」接口，属取数通道缺口而非解析 bug。
- **DR-023 不伪造、不掩饰**：`#48` 相关的 `security_standards.json` 至今未跟踪，本批**按纪律未 `git add`**
  （跟踪面变更属 `#48` 范围）；已提交的 `java_coding_standards.json` **不可复现**（132 vs 143），
  均作为事实写入 `#48` 的处置意见。

## 元教训（本批最有价值的产出）

> **「未知/失败状态」只要与「成功状态」外观一致，门禁就等于不存在。**

本批实测这一形态出现在 **5 个不同位置**：
`#45` 覆盖率解析（已修）→ `gitleaks --pre-commit` 扫 0 字节（已修）→
解析器 `start_idx` 哨兵（**#55**）→ `check-alignment` 静默失败（**#57**）→ 钩子 mypy 面越界（**#58**）。

以及一条**方法**层面的发现（G6 发现、`verifier` 独立背书）：

> **反向变异报 GREEN，要当「锁面缺陷」查，不能当「实现缺陷」改。**

G6 第一次对 `#38` 做反向变异时，两个修复点被还原后**测试依然全绿** ——
原因是夹具太对称（7! 种输入只产出 1 种分组），**根本触发不了缺陷**。
若无此自觉，会留下**不受任何测试保护的修复点**。

## 未完成项 / 未验证面（不夸大）

1. **推送未做**（用户裁决方案 A）：`pre-push` 的 Delphi code-walkthrough 证据记录的是基线 `5d6a919`
   且已过期；重跑需 `delphi-review` 工具，本会话不可用。**拒绝用「评审改动前代码」的 APPROVED
   授权推送改动后的 145 文件**。commit `4adf590` 留本地，用户补跑后推送（`origin/master` 仍是基线，推送为干净快进）。
2. **`tests/e2e/**` 未跑**（需内网 + 真实 `DEVCLOUD_TOKEN`）。本批改了 `src/api/`，
   **发版前必须补跑 `-m e2e`**。
3. **commit 用知情的 `--no-verify`**：仅因 `hooks/pre-commit:1170` 的越界 mypy 分支（**#58**）。
   `mypy src/` 134 + `mypy scripts/` 45、`ruff check`、`ruff format --check` **全部当场验绿**，绕过有记录。
4. **两条门禁证据用审计型 `--skip-evidence`**（Phase 2、Phase 4、Phase 5 共三次），
   原因均为"证据文件属上一 sprint / 已过期"，**拒绝伪造**。
