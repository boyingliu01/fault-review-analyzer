# 向其他 Agent 分发 fault-review skill（安装与引导）

本文档说明如何把「单故障复盘」能力作为一个 **skill** 分发给其他 Agent（质量/研发团队的
Agent 或你自己的其他 Agent 会话），以及回答一个常见疑问：**skill 里没有脚本，程序从哪来？**

> 版本：随仓库版本（以 `pyproject.toml` 为准）。skill 本体在 `skills/fault-review/`，执行程序是 pip 包
> `fault-review-analyzer` 提供的 `fault-review` 命令。

## TL;DR：skill 与程序是解耦的两层

**skill 是纯文档壳，不携带程序。** `skills/fault-review/` 只有三个文件：

```
skills/fault-review/
├── SKILL.md          # 给 LLM Agent 读的调用契约（何时用、产物是什么）
├── 安装指南.md        # 给人读：装/卸/验证/排障（**分发时重点交付这一份**）
└── 使用说明.md        # 给人读的详细手册（安装/凭据/退出码/排障）
```

> **2026-10-27 追加 `安装指南.md`**：首次在 5 个 Agent（WorkBuddy/Trae/Qoder/
> OpenCode/DSH）上做完整装机验证，暴露了两类"文档没说清就会踩"的坑 ——
> **装到哪个 Python 决定了谁能用**、**卸载是否干净**。这些属安装操作细节，
> 写进 `SKILL.md` 会被 LLM 当成每次调用前要执行的步骤，故单独成文。
> 分发时给同事的是这个文件，不是 `SKILL.md`。

没有 `scripts/`、没有二进制、没有 `skill-dependencies.json`。它**故意**不内置脚本，因为
真正干活的程序是独立的 Python 包：

```
fault-review-analyzer (pip 包)
  └── console script: fault-review   # 由 pyproject [project.scripts] 注册
```

所以**给 Agent 装 skill = 两件事，缺一不可**：

1. **装程序**：Windows 跑 `install\install.cmd`（自动建 venv + 装 wheel + 写 PATH shim）；
   已有 Python 环境则 `pip install <wheel>`。**本仓库未发布到 PyPI**（实测 404），
   wheel 由 `python scripts/build_wheel.py` 构建
2. **放 skill**：把 `skills/fault-review/` 目录放到目标 Agent 的 skill 目录

`SKILL.md` 只是告诉 Agent"有 `fault-review <单号>` 这条命令可用、用它做什么"——Agent 执行时
调用的是第 1 步装好的命令。**不需要 git clone 整个仓库再编译**，装的是现成 wheel/包。

## 为什么 skill 不自带 scripts（与 dingtalk-fault-review 的差异）

你可能会对比 `dingtalk-fault-review`（带 `scripts/*.py` + `skill-dependencies.json`），
问"为什么 fault-review 不这么做"。两者的模式差异是有意的：

| | dingtalk-fault-review | fault-review |
| --- | --- | --- |
| 程序形态 | skill 内置 Python 脚本，脚本调外部 `dws` CLI | 独立 pip 包，提供 `fault-review` 命令 |
| 分析链路 | 单进程脚本 + 读钉钉数据 | 完整分析管线（LLM/聚类/规则引擎），依赖较重 |
| 依赖 | Node.js + dws CLI | Python ≥3.10 + pip 包（`[batch]` 含 torch+CUDA 约 4.1 GB） |
| 关键区别 | 脚本轻、跟 skill 走 | 管线重、作为独立包分发，skill 只做调用契约 |

fault-review 的分析链路（LLM 标签 → Delphi 复审 → 规范匹配 → 违规检测 → 代码变更分析）
是一个**重 Python 管线**，不适合塞进 skill 目录当 `scripts/`。把它做成独立 pip 包，好处是：

- 程序与文档解耦：升级分析逻辑只重装包，不碰 skill 文档。
- 依赖清晰：核心依赖集 vs `[clustering]` 聚类族（纯 CPU ~250MB）/ `[local-embedding]`（含 torch+CUDA ~4.1 GB）/ `[batch]` 旧名（两者之和）分开装，避免每个 Agent 都拖 4GB。
- 复用同一套配置/分析实现，不复制逻辑（见 `src/cli/review_entry.py` 模块 docstring）。

**结论**：fault-review 属于"skill 文档 + 外部 pip 命令"模式，而非"skill 内置脚本"模式。
这是刻意的架构选择，不是遗漏。

## 分发方式（两种）

### 方式 A：源码检出（开发/自用）

```bash
git clone <repo-url>
cd fault-review-analyzer
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"                             # 含全部 extras，便于跑测试
```

### 方式 B：wheel 分发（交付给团队/其他 Agent 机器）

```bash
# 1. 把 wheel 分发给目标机器（规范库已随包，#48 方案 A）
pip install fault_review_analyzer-<版本>-py3-none-any.whl
#    核心即可跑 fault-review；需要批量聚类再加 [batch]，需要 Streamlit 再加 [ui]
#    Windows 不想让用户装 Python 环境：改为跑 install\install.cmd（自动建 venv + 写 shim）

# 2. 验证命令可用
fault-review --help     # 应看到 Usage: fault-review [OPTIONS] TASK_ID
```

## 给其他 Agent 装 skill 的完整步骤

以 WorkBuddy 类 Agent 平台（skill 放 `~/.workbuddy/skills/` 或项目 `.workbuddy/skills/`）为例：

1. **装程序**（在上述任一机器上）：
   ```bat
   install\install.cmd
   ```
   或已有 Python 环境时：
   ```bash
   pip install fault_review_analyzer-<版本>-py3-none-any.whl
   ```

2. **放 skill 目录**：把 `skills/fault-review/` 整个目录复制到目标 skill 目录。
   ```
   <目标skill目录>/fault-review/
   ├── SKILL.md
   └── 使用说明.md
   ```

3. **配置凭据**：在**运行 Agent 的工作目录**建 `.env`，至少填：
   ```bash
   DEVCLOUD_ACCESS_TOKEN=<内部平台令牌>          # 必填，缺失时命令拒绝启动
   LLM_API_KEY=<你的key>                # 走 LLM 必填
   # LLM_BASE_URL 通常不用填：config/skill_profile.yaml 已写死内网 example_platform 网关
   ```

4. **验证**：让 Agent 跑一次 `fault-review-check`（或直接 `fault-review <真实单号>`），
   应看到产物落到 `./output/review/review_<单号>.{json,html}`。

> 关键：**skill 目录只放文档，不放程序**。目标机器上必须已经装好 pip 包，否则
> `SKILL.md` 里写的 `fault-review <单号>` 对 Agent 而言是一条不存在的命令。

## 常见坑

### 1. 命令不在了 / 还是旧版？

console 脚本在 `pip install` 那一刻注册。源码改了或升级后要**重跑安装**：
```bash
pip install -e . --no-deps   # 源码态
# 或
pip install -U fault_review_analyzer-<新版>.whl   # wheel 态
```

### 2. "规范库为空"（退出码 2）

内部仓形态下规范库随 wheel 分发（`hatch_build.py` 按实际文件生成映射打进包内）；
**公开仓不含真实规范库**（公司资产），只带一套结构同构的 `example/` 合成样例
（8 条虚构规则，命中时打 WARNING）。公开仓安装态若"规范匹配为空"：
用 `STANDARDS_DATA_DIR` 指向含 `*_standards.json` 的目录，或把真实库放进
`data/standards/production/`。

### 3. 缺 `DEVCLOUD_ACCESS_TOKEN` / 有 `LLM_API_KEY` 没 `LLM_BASE_URL`

fail-closed 设计，拒绝启动（退出码 1/2）。在运行目录的 `.env` 补齐即可；`LLM_BASE_URL`
默认落到内网 example_platform 网关，通常无需手填。

### 4. Agent 跑完拿到 `null` 的 delphi_review / conclusion_review？

那不是"复核通过"，是"一次复核都没发生"（无 LLM 凭据时复审整步跳过）。产物
`degradations` 里会注明。要拿到完整复审，配好 `LLM_API_KEY` 后重跑。

## 关联文档

- `skills/fault-review/SKILL.md` —— skill 本体（调用契约）
- `skills/fault-review/使用说明.md` —— 581 行详细手册（安装/凭据/产物解读/排障）
- `docs/DEPLOYMENT.md` —— 安装部署全指南（含完整 env 表）
- `docs/API_SERVER_README.md` —— 若要以 REST API 形态分发

---

**最后更新**: 2026-12-17（对齐交接批次：依赖分层、规范库公开仓口径）
