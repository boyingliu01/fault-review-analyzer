# Delphi 席位模型漂移事故排查报告

**排查时间**：2026-10-16
**触发**：用户核对本次 code-walkthrough 产物时发现，三个专家席位实际调用的是网关**云端**
模型（`g-deepseek-v4-pro` / `doubao-seed-2.0-pro` / `g-qwen3.7-plus`），而用户意图是
**三个本地 Flash**。用户并指出国庆期间（10-01~10-07）曾因模型漂移调用 Anthropic Claude /
OpenAI GPT，导致费用大幅上涨、打穿每日 100 元配额。

---

## 一、先说结论

| 问题 | 答案 |
|---|---|
| 本机有几份 Delphi 配置？ | **排查前 2 份**（各项目一份），**现已收敛为 1 份全局** |
| 是否真的调用过 Claude / GPT？ | **是，铁证**：`b-claude-4.8-opus` + `gpt-5.5`，各 26 次 |
| 本次会话是否发生漂移？ | **否**（我全程用显式 `--config` 指向本项目） |
| 漂移机制是什么？ | xp-gate 的 DSH 插件按**会话 cwd** 找配置 |
| 是为 DSH 的 bug？ | **不是 DSH 的 bug**，是上游插件的设计选择（有真实危害） |
| 为什么 DSH 侧清理拦不住？ | Delphi 走**直连网关**的独立路径，不经 DSH 白名单 |

---

## 二、事故铁证（2026-10-03）

`D:\Study\LLM\windows-residual-cleaner\.delphi-work\worktree-archive\.sprint-state\worktree-copy\delphi\`
目录下留有 **26 轮 × 3 席位 = 78 次**调用的原始记录：

```
r1-architecture : requested_model = b-claude-4.8-opus   provider = example_platform
r1-technical    : requested_model = g-deepseek-v4-pro   provider = example_platform
r1-feasibility  : requested_model = gpt-5.5             provider = example_platform
r22-architecture: requested_model = b-claude-4.8-opus   （最后一轮仍是同一个）
```

逐文件统计（`delphi/*.json`）：

| 模型 | 调用次数 | 性质 |
|---|---|---|
| `b-claude-4.8-opus` | **26** | 🔴 Anthropic 最贵档 |
| `gpt-5.5` | **26** | 🔴 OpenAI 旗舰 |
| `g-deepseek-v4-pro` | 26 | 网关云端 pro |

同一批证据还出现在 `phase-outputs/requirements-reviewed.json`（R1 需求评审，同一组模型）。
`delphi-reviewed.json` 记录该次评审 **4 轮未共识、最终 0/3 APPROVED**，但 `verdict` 字段被
人工置为 `APPROVED`（因为 Gate 11 硬要求该字面量）——**即：花了最贵的钱，跑了 22 轮，
结论是"没通过"，却以"通过"落库**。这是本次事故最刺眼的一面。

---

## 三、漂移机制（已定位到源码行）

### 3.1 两条路径，行为不同

| 路径 | 怎么找 config | 会漂移吗 |
|---|---|---|
| **xp-gate skill**：`delphi-external-review.cjs` | `--config` 是**必需参数**（`:52`），把值**原样** `fs.existsSync`（相对路径按 `process.cwd()` 解析） | ❌ 由调用方显式指定 |
| **DSH 插件**：`plugins/dsh/src/index.ts` | `:171` `const cwd = args.cwd ?? exec.agent?.session?.header?.cwd ?? process.cwd()` → `delphi-config.ts:198` `resolve(cwd, ".delphi-config.json")` | ⚠️ **会**——配置随会话 cwd 变 |

DSH 插件自己的工具描述写明了这一点：

> `description: "Project root containing .delphi-config.json (defaults to the session cwd)."`

### 3.2 为什么 OpenCode / WorkBuddy 没这问题

那两边的 skill 走**显式 `--config`**，没有"默认从 cwd 找"这条路径。
差别不在宿主，在**调用形态**。

### 3.3 为什么"在 DSH 里删掉海外模型"拦不住

`delphi-external-review.cjs` 直接 `POST {base_url}/v1/chat/completions`，把
`.delphi-config.json` 的 `model` 字段**原样**发出。实测该脚本内
`grep -i "allowed|whitelist"` **零命中** —— **没有任何白名单校验**。

而网关 `/v1/models` 暴露 **203 个模型**，其中 **49 个**是海外贵模型：

```
b-claude-4.6/4.7/4.8-opus, b-claude-5-fable, b-claude-5-sonnet,
gpt-4.1, gpt-4o-mini, gpt-5, gpt-5.1~5.5, gpt-6-astra, gpt-6-luna/sol,
gemini-3-flash, gemini-3.1-pro, gemini-3.5-flash, grok-4.6, grok-4.7, ...
```

**结论**：DSH 侧的模型白名单（现状 141 个模型、海外族 0 命中，用户已清理）只约束
**DSH 自己的 agent 调用**；Delphi 这条直连路径**完全绕过它**。
配置文件里写什么，就真能打到什么。

⚠️ 附带发现：`gpt-6-astra`、`b-claude-5-fable` 这类**名字里不含** `gpt-4`/`gpt-5` 的新贵模型
说明**黑名单会漏**（网关会持续上新）。所以防护必须是**白名单（default deny）**。

---

## 四、处置（已完成）

### 4.1 收敛为单一全局配置

用户口径："子目录不该有 Delphi config，统一读全局这一份。"

> ⚠️ **2026-11-02 更新**：用户要求"开发环境固定使用这三个本地模型"，事实源改回
> **仓库根的项目级配置**（`D:\projects\故障复盘\.delphi-config.json`，已入库）；
> 机器级全局配置降级为安全网。详见 §4.3。

| 动作 | 文件 |
|---|---|
| **新建全局**（唯一事实源） | `C:\Users\think\.config\xp-gate\.delphi-config.json` |
| **删除**子目录副本 | `D:\Study\LLM\Bug聚类分析\.delphi-config.json` |
| **删除**子目录副本 | `D:\Study\LLM\windows-residual-cleaner\.delphi-config.json` |

删除前已备份到 `.delphi-work/subdir-config-backup-20261016/`（可回滚）。
两份子目录副本**均未被 git 跟踪**（`.gitignore` 覆盖），删除不影响版本库。

全局配置三席位一律本地模型，实测网关解析互异（满足 Gate MW 的 distinct 不变量）：

| 席位 | 配置值 | 网关 resolved |
|---|---|---|
| architecture | `local-qwen3.8-flash` | `Qwen3_8-flash-next` |
| technical | `local-deepseek-v4-flash` | `DeepSeek-V4-Flash-0731` |
| feasibility | `local-qwen3.8-27b` | `Qwen3_8-27B` |

**已用全局配置跑通真实调用验证**（architecture 席位返回 `APPROVED`，
`model_used = example_platform/local-qwen3.8-flash`）。

### 4.2 新增可判假的防线

`scripts/check_delphi_local_models.py`（+ 21 条行为锁测试）：

- **判据**：项目配置的席位 `model` 必须与固定值**逐一相等**（2026-11-02 起）；
  `--config` 检查其他配置时仍按允许带（`^local[-/]` 或 `^s-`，海外族永远拒绝），
  否则 **exit 1**。
- **为什么白名单**：见 §3.3——黑名单会漏 `gpt-6-astra`/`b-claude-5-fable`。
- **默认检查仓库根项目配置**（2026-11-02 起；此前查全局），缺失即判红；
  全局配置存在时只做安全网检查。
- **形状兼容**：profile 形状与 flat 形状都认（两种在野实测并存）。
- **fail-closed**：JSON 解析失败、无席位、顶层非对象，一律判红。
- **已验证**：用 10-03 的事故配置（`b-claude-4.8-opus` + `gpt-5.5`）跑，正确判红并点名。

**与 Gate MW 互补**：Gate MW 只校验证据文件的**结构不变量**（三个 distinct 模型等），
**不校验模型是不是本地的**——它不关心花了多少钱。

### 4.3 2026-11-02：项目级固化 + 关闭 native 通道

用户要求："config 在 code 里面总是不能正常使用……希望自己在开发环境里用的时候，
能够固定使用这三个本地模型。" 处置如下：

| 动作 | 内容 |
|---|---|
| **项目配置入库** | `D:\projects\故障复盘\.delphi-config.json`，`.gitignore` 加 `!/.delphi-config.json` 仅放行仓库根这一份 |
| **三席固定值** | architecture=`local-qwen3.8-flash`、technical=`local-deepseek-v4-flash`、feasibility=`local-qwen3.8-27b` |
| **检查脚本加严** | 项目配置逐席**精确相等**；换成其他 `local-*` 或 `s-*` 云端同样判红。缺项目配置也判红 |
| **关闭 native** | 机器级配置置 `"channels": ["external"]`；`xp-gate delphi-setup --uninstall --global` 移除三个 native agent |

**为什么必须关 native**：Qoder 原生 subagent 派发会采纳 agent 提示词、**丢弃 model
绑定**（三席永远跑会话模型）。native 只能算"同模型三角色自查"，不构成多模型证据；
只有 `scripts/delphi-external-review.cjs` 会把 `.delphi-config.json` 里的 `model`
原样发给网关。

**复验判据（只读）**：

```bash
python scripts/check_delphi_local_models.py     # 项目三席逐一相等 + 全局安全网
xp-gate doctor delphi                           # 应报 native disabled (channels=external via config)
                                                # 且 config 行显示 [project: ...\.delphi-config.json]
```

实测 2026-11-02：doctor 的 config 行已从 `[global: ...]` 变为
`[project: D:\projects\故障复盘\.delphi-config.json]`，native 行为 SKIP（带理由），
`Delphi local-model guard (#574)` 通过；仅剩与本议题无关的 DSH 检查 FAIL（本机未装 DSH）。

### 4.4 2026-11-02（追加）：升级后不再复发的判据

`channels: ["external"]` 是 #646 引入的**偏好**，不是物理关闭。实测两条复发路径：

| 路径 | 实测行为 | 结果 |
|---|---|---|
| `xp-gate delphi-setup --model …` | 不读 `channels`，无条件写回三个 `~/.qoder/agents/delphi-*.md` | native 复活 |
| `xp-gate doctor delphi`（external-only） | native 检查整段 SKIP，不报告残留文件 | 复发不可见 |

项目级配置里的 `channels` 字段同样被忽略（`delphi-channel.js` 只读机器级）。

**已提上游**：

- [#711](https://github.com/boyingliu01/xp-gate/issues/711)——`channels: ["external"]` 覆盖不全（`delphi-setup --model` 无视偏好写回 agent；doctor 对残留只 SKIP；项目级 `channels` 被忽略）。
- [#712](https://github.com/boyingliu01/xp-gate/issues/712)——守卫在**安装链路没有执行点**（`install` = `init` + `doctor --fix`，而 `doctorDelphi()` 只有 `xp-gate doctor delphi` 会调用）、项目无法声明"固定席位"（建议项目配置加 `pinned_models`，由 doctor 判 FAIL），以及 doctor #574 的修复提示写着 `python scripts/check_delphi_local_models.py --probe`（包外脚本 + 本机实测**无此旗标**，照做必失败）。

**上游落地后本仓要撤销什么**（不要提前删）：#712 的 B 项实现后，把固定值从脚本常量
`REQUIRED_SEAT_MODELS` 迁进项目配置的 `pinned_models`，`check_native_channel()` 与
逐席精确校验都可删——那时安装/升级当场就会执行这条守卫；本脚本退化为
`--fix`（写机器级偏好）与历史 `--config` 入口。撤销动作必须与实际生效的
`xp-gate` 版本一起提交，并用 `xp-gate doctor delphi` 先证明它真的在跑。

本仓防线（与上游是否修复无关，升级后照样生效）：`check_native_channel()` 把
"用户级/项目级 `delphi-*.md` 存在"本身判红 —— #711 的复发路径必须先过这一关；
`--fix` 只写机器级 `channels: ["external"]`（保留其他字段，不删用户文件）。
无 agent 文件时只提示偏好未固化：CI 上没有机器级配置，判红会让 CI 恒红。

复验：

```bash
python scripts/check_delphi_local_models.py     # 末行应为 "native 通道已关闭"
ls ~/.qoder/agents/delphi-*.md 2>/dev/null      # 应无输出
```

---

## 五、向上游提缺陷（待办）

> **2026-11-02 更新**：以下 4 条是 DSH 插件时代的问题，后续版本已按 #541 / #646
> 处理（全局回退、模型守卫、doctor 回显均已落地）。**当前仍开的上游缺陷是
> [#711](https://github.com/boyingliu01/xp-gate/issues/711)**（见 §4.4）；
> 下面保留为历史记录，不代表现在仍未修。

**仓库**：`@boyingliu01/xp-gate`（本机 v0.20.0）
**位置**：`plugins/dsh/src/delphi-config.ts:193-212` + `plugins/dsh/src/index.ts:171`

**建议**（按优先级）：

1. **支持全局配置回退**：`loadDelphiConfig` 在 `resolve(cwd, ".delphi-config.json")` 失败时，
   回退到 `~/.config/xp-gate/.delphi-config.json`（用户级唯一事实源），并在日志里**明示
   实际读取的路径**。这样"每个项目各带一份"就不再是唯一选项。
2. **模型守卫**：在发出请求前校验 `model` 是否本地/允许清单，非本地时**要求显式
   `--allow-cloud` 才放行**。这是防止配额被打穿的直接手段——目前脚本零校验，
   配置文件里写 `b-claude-4.8-opus` 就能直达最贵档。
3. **回显实际模型**：工具返回里已经带 `model_used`，建议**在上层 UI/日志里回显**，
   使"这次用的是哪三个模型"在调用当场可见，而非事后翻 JSON 才发现。
4. **工具描述显式化**：`defaults to the session cwd` 这条语义目前只在参数说明里，
   建议在**工具描述首行**点明"配置随 cwd 变"，避免使用者误以为有全局配置。

**为什么值得报**：这不是本机配置问题，而是**任何用这个插件的项目都会踩**的默认行为——
配置随目录漂移 + 零模型校验 + 网关有 49 个海外贵模型三者叠加 = 配额随时可能被打穿。

---

## 六、未决 / 需用户确认

1. **费用归属**：本地模型走同一网关，实测 `local-qwen3.8-*` 解析为本地部署的 Qwen3_8 系列
   （`vllm` 指纹 `vllm-2.5.2-tp2-*`），但**是否计费我无法从网关响应判定**
   （`usage` 只有 token 数，无价格字段；网关 `/v1/models` 也不返回价格）。
   若本地模型仍计费，需向网关管理员确认计费口径。
2. **其他项目的残留**：本次只清理了 D:\Study 下 4 层内的两个项目。若有其他项目
   （如 `JavaCodeImpactAnalyze`、`钉钉群合并`、`SystemManagement`）曾用过 Delphi，
   其 `.delphi-config.json` 需另行确认——本次浅扫未覆盖它们的全部层级。
3. **历史产物**：10-03 那次"未共识却以 APPROVED 落库"的记录仍在
   `windows-residual-cleaner` 的归档里，是否需要在项目侧标注更正，由用户决定。

---

## 附录：排查期间发现的 CI 计费问题

**结论：与本仓代码无关，是 GitHub 账户计费问题；用户决定不付费 ⇒ CI 长期不可用。**

### 时间线（逐 run 核实）

| 时间 | run | 现象 |
|---|---|---|
| 2026-10-12 15:43 | `38272355047` | ✅ **最后一次全绿**（8 个 job 全过，lint 4m22s / test 12m17s） |
| 2026-10-12 18:29 | `38291235058` | ❌ 真跑了（type ✓ 5m39s，test 3.12 跑到测试阶段才失败）|
| 2026-10-13 14:46 | `38416198252` | ❌ 真跑了：**lint 4m24s 判红**，日志逐字 `--> src/rules/engine.py:436:36` |
| **2026-10-14 03:19** | `38505634615` | 🔴 **首次 2 秒被拒**（计费）——分界线 |
| 2026-10-14 05:59 | `38519597064` | 🔴 2 秒被拒 |
| 2026-10-17 | `38931828741` | 🔴 2 秒被拒（本次推送） |

GitHub 原话：

> `The job was not started because recent account payments have failed or your spending
> limit needs to be increased. Please check the 'Billing & plans' section in your settings.`

### 一个重要副产品

`38416198252`（10-13 14:46）的 CI 日志**逐字确认**了本批修复的第一条缺陷：
`lint` job 在 `src/rules/engine.py:436:36` 判"would be reformatted"。
即 `ef99e55` 提交时未跑 `ruff format` ⇒ **远端 CI lint job 在本次接手前就是红的**。
该缺陷已在 `e5d3ebd` 修复，并已用 CI 同版本 ruff（0.17.0）本地验证通过。

### 应对：本地 CI 等价验证

因 CI 长期不可用，"CI 是不是绿的"必须本地自证。新增：

- `scripts/verify_ci_locally.py` —— 复现 `ci.yml` 五个门禁 job 的判据。
- `scripts/verify_smoke_offline.py` —— 跨平台复刻 smoke job（保留 CI 的
  `grep -F` **内容断言**，见 ci.yml:137-138 的教训）。
- `tests/scripts/test_verify_ci_locally.py` —— 9 条行为锁，含一条**双向锁**：
  smoke 期望串必须与 `ci.yml` 的 `grep -F` 字面串一致。

**不假装等价**：脚本在结论里显式标注与 CI 的差异（Python 矩阵、OS、ruff 版本），
并单独说明**宿主依赖型判据**——CI 不装 `xp-gate` npm 包，故
`tests/test_gate_alignment_cli.py` 在 CI 上整域 skip（**已实测确认**：清掉 PATH 里的
npm 后 `2 skipped`）；本机装了它，那两条会真跑，故"本机红而 CI 绿"。

**首跑即自证价值**：该脚本第一次运行就抓出本次新增两个脚本自身的 ruff 未格式化与
一个未用 import —— 正是 CI `lint` job 会判红的东西。
