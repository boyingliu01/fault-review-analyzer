---
name: fault-review
description: 单个故障复盘分析。输入一个内部平台故障单号，产出一份给 LLM 读的 JSON 和一份给人读的 HTML，内容含智能标签、根因结论、规范匹配、违规初筛与 Delphi 复审、代码变更分析与改进建议。Use when 用户要求"复盘某一个故障单/分析单个缺陷/给这份故障做根因分析"，或提供一个 urId 单号要你出复盘材料。NOT for: 批量故障聚类与模式发现（那需要聚类链路，走 fault-analyzer analyze batch）、以及替人工做出复盘结论。
---

# 单个故障复盘（fault-review）

一条命令把**一个**故障单跑完整复盘链路，产出两份文件：JSON 给 LLM 读，HTML 给人读。

分析链路是完整的：LLM 标签 → 根因结论 → 结论域 Delphi 复审 → 规范匹配 → 违规初筛 →
违规域 Delphi 复审 → 代码变更分析 → 改进建议 → 规则引擎检查。默认值就是"全开"，
不需要调用方去拼开关（拼错就会拿到一份少了复审的产物还以为拿到了完整结论）。

## 前置条件

| 项 | 要求 |
| --- | --- |
| 安装 | 仓库内跑 `install\install.cmd`（一键：建 venv + 装 wheel + 写 PATH shim）；已有 Python 环境可 `pip install <wheel>`。**本仓库未发布到 PyPI**，没有 `pip install fault-review-analyzer` 这条渠道 |
| 凭据 | 当前工作目录的 `.env`：`API_BASE_URL`、`DEVCLOUD_ACCESS_TOKEN`；走 LLM 再加 `LLM_API_KEY` + `LLM_BASE_URL` + `LLM_MODEL`（必须是你网关上真实可对话的模型） |
| 席位归属 | 默认 `REQUIRE_INTERNAL_MODEL=true`：所有模型席位（主模型/视觉/复审/远端嵌入）必须是本地部署渠道；外部渠道或无法核对归属会在自检与运行入口被拒绝 |
| 规范库 | **随 wheel 分发**（#48 方案 A）：源码检出与 pip 安装都会自动探测到非空规范库，通常无需设置；仅换库时才用 `STANDARDS_DATA_DIR` 指向含 `*_standards.json` 的目录 |
| Python | >= 3.10 |

凭据缺必需项时启动即拒绝（`API_BASE_URL` / `DEVCLOUD_ACCESS_TOKEN` 必填；`LLM_API_KEY`
非空而 `LLM_BASE_URL` 为空也会拒绝）。

### 开始之前：先确认命令真的存在

调用前先跑一次自检。**不要跳过**——最常见的失败不是分析出错，而是
`fault-review` 根本没装到当前 Agent 能找到的那个 Python 里（装在项目 venv 里、
而 Agent 用系统 Python，就会 command not found）。

```bash
fault-review-check
```

退出码 0 才往下走。逐行 `ok/FAIL/WARN/skip <项> …`，判定规则：

- `FAIL`（必需项）：`config` / `token` / `llm-connect` / **`llm-model`** / **`llm-seats`** /
  `standards` / `output`。**如实报告失败行里的模型名、用途与子因（凭据/路由/席位归属/连通），
  不要重试性地瞎跑。**
- `llm-model` 失败 = 模型可见但不可对话（404 或 `503 no_eligible_route`）——`/v1/models`
  里有不等于能用，这也是本项存在的原因。
- `llm-seats` 失败 = 席位配到了外部渠道，或无法核对归属；默认拒绝启动，
  `REQUIRE_INTERNAL_MODEL=false` 才是显式放行（产物 `degradations` 会留痕）。
- `WARN`：`embedding`（规范匹配退化为关键词+LLM）、`install` / `env-file`（安装形态与
  `.env` 位置）——可以继续，但把 WARN 原文转述给用户。

若命令不存在或自检有失败项，**安装/排障步骤见同目录的 `安装指南.md`**
（那里区分了"工具误报"与"真的内网不可达"，2026-10-27 实测两种误报都已修复）。

## 用法

```bash
fault-review <urId>                      # 默认：产出 JSON + HTML 到 ./output/review
fault-review <urId> -o ./out -f markdown # 换目录、加一种格式
fault-review <urId> --no-llm             # 只要规则初筛（不调 LLM）
fault-review <urId> --fresh              # 忽略本地缓存，强制重拉重跑
```

完整参数以 `fault-review --help` 为准。给人看的详细说明（含产物解读与排障）：
`skills/fault-review/使用说明.md`。

## 产物

- `review_<urId>.json` — 单一渲染载荷，四种格式同源；顶层键
  `task_data / labels / root_causes / violations / standard_matches / code_change_analysis
  / conclusion_review / delphi_review / improvements / degradations / stage_status
  / sql_change_summary / sql_probe_chain / metadata`（后两者为 #51 数据库脚本证据的
  解析事实与取数留痕，**不含原始脚本内容**——脱敏边界，脚本原文只进内网 LLM 通道）
- `review_<urId>.html` — 同一份内容的人读版本，顶部在**有降级时**渲染"证据缺口"区块，
  各章节头带阶段状态徽标（success/no_material/degraded/failed），页脚带边界声明
- `stage_status`（阶段执行状态，机器可判）：`failed` 的辅助阶段对应章节不可采信；
  `degraded` = 在降级状态下得出；`no_material` = 该阶段无素材（非问题）。详见使用说明 §5.1
- 退出码：`0` 成功 / `1` 配置校验未通过或分析失败 / `2` 参数用法错误或缺 LLM 凭据 /
  `3` 内部渲染缺失

## 读产物时的四条口径

1. **这是参考输入，不是复盘结论。** 每条判定都附证据，是否采纳由人工复盘会议决定；
   这句声明也写在产物里（`metadata.disclaimer`、HTML 页脚），因为实际用法是把文件
   转发出去，手册不会跟着走。
2. **根因结论不带模型自评置信度。** LLM 自报的置信度未校准、曾以高分误导复盘结论，
   所以 `root_causes[*]` 里没有 `confidence`；标签与规范匹配的 `confidence`/`similarity`
   是检索分数，含义不同，仍保留。
3. **`conclusion_review` / `delphi_review` 为 `null` 不代表"复核通过"，而是"一次都没复核"**
   （无 LLM 凭据时复审器整步跳过）。要让它们非空：配好 `LLM_API_KEY` + `LLM_BASE_URL`
   后重跑即可——缓存里只存故障单原始数据，分析每次都重算（`--fresh` 只管"重拉单"）。
4. **先看 `degradations`。** 它是本次执行的**事实陈述**清单（本次没走向量通道 / 本次没做
   Delphi 复审 / 某类证据没拿到），空数组 = 链路完整。它只陈述执行事实、不评价结论质量
   （不给降级打分）；被单独转发的产物没有 stderr 与退出码，只有这一块能替本次运行说话。

## 边界

- 只做单号进、单号出。**不做**批量复盘、HDBSCAN 聚类、跨单模式发现。
- `-f pdf` 会被直接拒绝（PDF 转换从未接入），不要让调用方跑到一半才发现。
- 产物含真实故障内容：分享前按团队的数据出口规范处理，不要提交进任何仓库。
