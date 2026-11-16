# 迁移交接 — Windows → WSL + dsh

**Sprint**: sprint-20261103-16
**日期**: 2026-11-14
**交接时状态**: 代码已合并并推送，**v0.12.0 已发**
（[release](https://github.com/boyingliu01/fault-review-analyzer/releases/tag/v0.12.0)，标记 Latest）；
**唯一未完成事项 = USER ACCEPTANCE（人工）**，可在 WSL 里做。

---

## 1. 一句话现状

`fault-review publish` 功能已实现、已测试（合并树全量 `3354 passed / 21 skipped @ 92.72%`）、
已合并到 master 并推送、**已发 v0.12.0**
（[release](https://github.com/boyingliu01/fault-review-analyzer/releases/tag/v0.12.0)，tag `a4f2c49` → 提交 `6b00e20`）。
**没有任何真实云端写入发生过**（默认 dry-run，
`DEVCLOUD_WRITEBACK_ALLOW` 实测 unset）。剩下的只有"你亲自跑一遍看输出"这件事。

---

## 2. 人工验收指引（唯一待办，AI 不得代做）

### 2.1 前置条件

| 条件 | 怎么确认 |
|---|---|
| **命令可解析** | `.venv/Scripts/fault-review.exe` 由 `pip install -e ".[dev]"` 生成，**已在仓库 venv 里**；它**不在系统 PATH 上**，须先激活 venv 或用全路径（见 §2.2 第 0 步）。判据：`fault-review --help` 退出 0 并列出 `review` / `publish` 两个子命令 |
| 内网可达 | 能访问研发云 API（WSL 里注意公司代理拦内网，见 §4.9） |
| `DEVCLOUD_ACCESS_TOKEN` | 在 `.env` 或环境变量里（**`.env` 不随 git 迁移，须重建**） |
| **`LLM_API_KEY` + `LLM_BASE_URL`** | ⚠️ **本机实测未配置**（`fault-review-check` 输出 `skip llm-connect`）。缺它时第 ① 步产物是降级的（根因/复核为空），`publish` 会命中"无可写入结论"护栏而不是给你一份能预览的结论。**要验收 happy path 必须先补这两项** |
| 本地复盘产物 | `output/review/review_<单号>.json` 必须存在。**本机实测为 0 份**（`output/` 只有 `jobs/`、`publish-locks/`），所以要先跑一次 review |
| 你的 userId | 研发云写入人 userId，**十进制正整数**；命令无缺省来源、不从令牌或配置推断 |

> ⚠️ **`fault-review` 这个名字有两个东西，别混**：`skills/fault-review/SKILL.md` 是 Qoder
> **Skill**（给我的说明文档，本会话已加载，它本身不产生可执行命令）；`pyproject.toml`
> `[project.scripts]` 里的 `fault-review = "src.cli.review_entry:main"` 才是**命令行程序**。
> 装了包（`pip install -e .`）就有命令，**不需要"安装 skill"**；反之 skill 在也命令不在。

### 2.2 步骤（全程零写入）

```powershell
# ⓪ 让命令可解析（PowerShell）——二选一
.\.venv\Scripts\Activate.ps1                                  # 激活 venv（推荐）
# 或本次会话临时加 PATH：
$env:PATH = "$PWD\.venv\Scripts;$env:PATH"
fault-review --help                                           # 判据：退出 0，列出 review / publish
```

```bash
# ⓪ 同上（Git Bash / WSL）
export PATH="$PWD/.venv/Scripts:$PATH"        # WSL 里改成 source .venv/bin/activate
```

```bash
# ① 先产出本地复盘结论（会调 LLM，耗时数分钟）
#    跑之前先自检（只读，不写任何数据）；token 或 llm-connect 失败就别往下跑
fault-review-check
fault-review <单号>

# ② dry-run 预览：不加 --apply 就是只预览，不发写请求
fault-review publish <单号> --user-id <你的userId>

# ③ 换一个云端已有结论的单号，重复 ②，确认它拒写并说明命中哪个源
fault-review publish <另一个单号> --user-id <你的userId>

# ④ 发布前自检（只读）：锁目录与仓库根同卷 + 可写探针
python scripts/check_publish_lock_root.py
```

等价的模块入口（console script launcher 有问题时用）：`python -m src.cli.review_entry publish …`。

### 2.3 判读要点

| # | 看什么 | 期望 |
|---|---|---|
| 1 | 默认行为 | 只打印 `预览：…` 与 `提示：DEVCLOUD_WRITEBACK_ALLOW=…` 两行加正文，**不发写请求** |
| 2 | 正文首行 | 固定 `【本结论由 AI 生成，仅供复盘参考，最终以人工复盘结论为准】` |
| 3 | 云端非空 | **拒写**，并说明命中国内 dev/test/mgr 或国际 dev/test/mgr 哪一处 |
| 4 | 云端已确认 | 拒写 |
| 5 | 超长正文 | 截到 8000 码点，首行声明保留 |
| 6 | 缺 `--user-id` | 报错拒绝 |
| 7 | 产物 | `output/publish-audit/YYYY-MM.jsonl`（16 键白名单、脱敏、北京时间分片）、`output/publish-locks/` |
| 8 | 本地结论为空 | **不发写请求**，报错退出 1：`本次分析没有可写入的结论（根因/改进建议/复核均为空）`（判据 `src/publish/template.py:119` → `runner.py:912`，在取锁与写入**之前**）。缺 `LLM_API_KEY` 跑①后再跑②，正常就会落到这一条 |

### 2.4 真实写入（**另行授权，不在本次验收范围**）

只有在你**指定测试单**并**显式授权**后，才人工执行：

```bash
DEVCLOUD_WRITEBACK_ALLOW=1 fault-review publish <测试单号> --user-id <id> --apply
```

- 双钥匙：该变量必须**精确等于 `1`**，且 **CI 环境一律拒写**（`TestCiNeverEnablesWrites` 三条锁）。
- UNC / Windows 网络卷目录拒绝写入。
- 写前查权限 → 取单号级 `O_EXCL` 锁 → **锁内重跑空判据** → 写只发一次、不重试。
- 写超时/结果未知 ⇒ 建 `.uncertain` 阻断再次 `--apply`；按审计里的
  `task_id`/`ts`/`conclusion_chars` 人工核对后在研发云页面删除。
- ⚠️ **写失败不影响本地产物**（这是设计约束，验收时可留意）。

### 2.5 验收完成后

- 通过 ⇒ 填 `emergent-issues.md` B 类空表，然后
  `npx --no-install xp-gate phase-transition 6 completed --render`，
  再跑 `sprint-status --rework-check` 拿 CLI 口径返工率。
- 发现问题 ⇒ 填 B 类；有 Critical 则按 Sprint 2 回 Phase 2 DESIGN。

---

## 3. 迁移时什么跟着走、什么不跟

### 3.1 随 git 走（clone 即得）

- 全部代码与测试：`src/publish/` 8 模块、`tests/publish/` 13 个测试文件、`src/cli/review_entry.py` 命令组。
- **`.sprint-state/` 154 份已跟踪记录**（本仓**未** gitignore 它）：规格、决策 DR-001~023、
  112 份 `cw-*.json` 真实裁决台账、对齐报告、feedback-log、各 phase summary。
- **`.sprint-history/sprint-20261103-16/`** 归档 152 份 + `ARCHIVE-NOTES.md`。
- `githooks/`（含 DR-019 的 `sprint-gate.sh --pre-commit` 兼容修复）、`scripts/`、
  `.delphi-config.json`（三席云端模型）、`.gitleaks.toml`、`.secrets.baseline`、
  `pyproject.toml`、`CHANGELOG.md`、`docs/`。

### 3.2 不随 git 走（本机独有，需要就重建）

| 东西 | 说明 |
|---|---|
| **`.env`** | 凭据唯一去处，**被忽略且未跟踪**。WSL 里按 `.env.example` 重建 |
| `.venv/` | 重建：`pip install -e ".[dev]"` |
| `output/` | 复盘产物、`publish-audit/`、`publish-locks/`。**验收前是空的，需重跑 review** |
| **546 份未跟踪评审材料** | `.sprint-state/` 下 316 `.err` + 199 `.json` + 30 `.md` + 1 `.txt`（`cw-*`/`r1-*`/`r2-*` 逐轮分片输入）。承 DR-018：**可再生**，裁决台账已入库，这些不必迁 |
| 全仓其余未跟踪 | 合计 699 份（含 `.verify-merged.log` 等临时日志） |
| `config/config.yaml` | ⚠️ **它被跟踪**（`.gitignore` 从不让已跟踪文件脱管），3 处 `api_key` 当前全为空串。**在 WSL 里也不要往里填真实密钥**，凭据只走 `.env` |
| `脱敏映射表/` | 在 `.sprint-state/` 内、**已跟踪** ⇒ 会跟着 clone 走。交付面整目录排除它，但**不得复制进任何对外分享物**（`.sprint-history/` 不在排除面内，本次归档刻意没复制它） |

### 3.3 机器级配置（**不会转移，必须在 WSL 重做**）

- `~/.config/xp-gate/`：全局 hooks/adapters 覆盖件与备份
  （`pre-sync-20260930`、`pre-covfix-20260930`、`delphi-global-before-cloud-sync-20261112T154332Z`）。
  WSL 有自己的 `$HOME` ⇒ 这些**都不存在**，需重新 `xp-gate install`。
- `~/.config/xp-gate/.delphi-config.json` 的 `channels: ["external"]` 偏好（机器级，未入库）。
- 全局 npm 安装的 `@boyingliu01/xp-gate`（本机在 `C:\Users\admin\AppData\Roaming\npm`）。
- Windows 用户 PATH 追加项（nodejs 等）、venv console-script launcher 的重生成修复
  （E→D 迁移后遗症）——**这些都是 Windows 专属病灶，WSL 里不存在，也不要照搬手册去"修"**。
- Qoder 侧 skills / agents / memory（`C:\Users\admin\.qoder\`）属桌面应用配置，与 WSL 环境各自独立。

> 口径承 AGENTS.md：**"恢复文件"只在本机存在，不能当跨机判据；判据一律写命令**（见 §5）。

---

## 4. WSL + dsh 落地建议顺序

1. **clone 到 WSL 原生 ext4**（如 `~/projects/fault-review`），不要放 `/mnt/d` 做开发
   （Git 性能差异显著；且 `/mnt/d` 是 drvfs，见第 8 条）。
2. Python ≥3.10 建 venv → `pip install -e ".[dev]"`。
   这一步会**自然对齐 `lizard==1.21.3`**（本机漂移 1.25.1，见 A-4）与 `detect-secrets==1.5.0`。
3. Node.js + `npm i -g @boyingliu01/xp-gate` → `xp-gate install`。
   ⚠️ 上游 [#712](https://github.com/boyingliu01/xp-gate/issues/712)：`install` = `init` + `doctor --fix`，
   **Delphi 那条链只有 `doctor delphi` 才跑** ⇒ 装完必须自己跑 §5 的逐席判据。
4. 重建 `.env`（按 `.env.example`）：`DEVCLOUD_ACCESS_TOKEN`、`LLM_API_KEY`、`EMBEDDING_API_KEY` 等。
   **`LLM_API_KEY` 非空而 `base_url` 为空会 fail-closed 拒绝启动**（防内部载荷无声外送公网）。
   `config/config.yaml` 的 `api_key` 保持空串。
5. gitleaks **8.30.1**（与 CI pin 对齐）+ detect-secrets **1.5.0**（与 `.secrets.baseline` 的 version 一致）。
   Gate 8 是 fail-closed：缺 gitleaks 直接阻断提交，不是 SKIP。
6. Delphi：仓库根 `.delphi-config.json` 已入库（三席
   `s-deepseek-v4.1-flash` / `s-glm-5.3-flash` / `g-ling-3.1-flash`，只写 `${OPENCODE_WHALECLOUD_API_KEY}`）。
   机器级偏好需设 `channels: ["external"]`，并确认**没有 native agent 残留**
   （上游 [#711](https://github.com/boyingliu01/xp-gate/issues/711)：`delphi-setup --model` 会无条件写回三个 agent 文件）。
7. `git config core.hooksPath` **只允许为空或相对路径**，绝不写绝对盘符路径
   （本机 E→D 迁移曾因此让一整批提交在零门禁下落地）。然后 `git hook run pre-commit` 自检可达。
8. ⚠️ **迁移专属待验项**：`--apply` 的"UNC/Windows 网络卷拒写"与"锁目录同 `st_dev`"判据
   **只在 Windows 原生验证过**。若仓库或 `output/` 落在 `/mnt/d`（drvfs）或任何网络挂载上，
   先跑 `python scripts/check_publish_lock_root.py`，并实测拒写判据在该文件系统上的行为。
   **这是本次迁移最可能冒出的 emergent issue**，请优先验。
9. **内网可达性**：公司代理在 WSL 内会拦内网请求。已有方案是 Windows 侧 `no_proxy` +
   `WSLENV=no_proxy` 透传（`10.*` 这种绕过写法 curl 7.81 不认，需显式 IP）。新终端才生效。
10. 跑 §5 全部判据 → 再做 §2 人工验收。

---

## 5. 跨机判据（一律是命令，不是本机恢复文件）

```bash
git hook run pre-commit                          # 钩子可达（不可达会静默零门禁）
python scripts/sync_xp_gate.py --check           # 全局副本与仓库口径一致（exit 1 即漂移）
python scripts/check_delphi_local_models.py      # 三席逐席精确相等 + native 残留判红
xp-gate doctor                                   # 工具齐备（注意它不报 Gate 8 旗标）
python scripts/gen_secrets_baseline.py --check   # 基线外新密钥即 exit 1
python scripts/check_publish_lock_root.py        # 锁目录与仓库根同 st_dev + 可写探针
python scripts/scan_zero_reader_assets.py        # 零读者模块（存量账上限 0）
python -m pytest -q --cov                        # 阈值取 pyproject fail_under，勿命令行重传
git rev-list --left-right --count origin/master...master   # 期望远端同步
```

- WSL 里**不需要** `--basetemp`；那是 Windows 宿主 safe-delete 守卫的规避手段。
- Windows 里跑 `verify_delivery.py` 必须把 `TMPDIR`/`TEMP`/`TMP` 指到仓内目录，同族病灶。
- 需要联网的 e2e 默认被排除（`-m "not e2e"` 在 pyproject addopts）；
  改过 `src/api/`、`src/cache/`、`tests/e2e/` 或发版前须显式 `pytest -m e2e`（内网 + 真 token）。

---

## 6. 未处置项 / 仍需你授权的动作

| # | 项 | 为什么没做 |
|---|---|---|
| 1 | **人工验收**（§2） | 必须人工，禁止代做 |
| 2 | **真实 `--apply`** | 需你指定测试单 + 显式授权 |
| 3 | 上游 `pre-push:1005` 的 `local:` 缺陷开单（A-3） | 开 issue 是对外可见动作，需授权；证据已留档可直接引用 |
| 4 | 交付包 `internal-open-source` 重建（A-8） | runbook 第 2 步是发布动作，未经明确指示不动；本次发的是 GitHub release，两条通道独立 |
| 5 | `lizard` 对齐 1.21.3（A-4） | 未擅自改本机环境；WSL 里 `pip install -e ".[dev]"` 自然解决 |
| 6 | 补建 PR 凑门禁第 1 项 | 不建议：DR-018 选的就是本地合并，DR-023 已记录式放行，补空 PR 只是做样子 |

**已开单的上游缺陷**：[#806](https://github.com/boyingliu01/xp-gate/issues/806)、
[#807](https://github.com/boyingliu01/xp-gate/issues/807)（均 bug / p1-should-do，OPEN）。
本机改动清单与**撤销条件**见 `feedback-log.md` §8（仓库内 `githooks/sprint-gate.sh` + 契约测试，
未动全局层）与 §10（机器级 delphi 三席同步）。