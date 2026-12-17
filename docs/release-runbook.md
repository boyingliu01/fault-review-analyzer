# 交付 Runbook：内部开源分支构建与发布

本仓库包含一段内部开发历史（含脱敏前的中间态）。对外分发一律通过
**单次提交的交付分支**（`internal-open-source`），且提交对象元数据必须
匿名化——任何真实人名 / 内部邮箱随 `git push` 公开即视为泄漏。
本 runbook 是唯一受认可的交付构建流程，禁止在交付分支上追加第二笔提交。
**构建本体已脚本化（M1.1/M1.3）**，但**下文「构建」小节第 2 步当前仍禁止执行**
——阻断原因见该小节开头的告警，务必先读。

## 工具准备

- Python >= 3.10 及开发依赖：`pip install -e ".[dev]"`。
- gitleaks（**版本须与 CI security job 的 pin 一致**，见 `.github/workflows/ci.yml`；
  `gitleaks git` 子命令需 8.19+）：`winget install Gitleaks.Gitleaks`
  或 `scoop install gitleaks`，亦可从其 GitHub Releases 下载对应平台
  二进制加入 PATH。验证：`gitleaks version`。

## 前置验证（全部通过才可构建）

**质量面的唯一事实源是 CI 的 job 结论（`.github/workflows/ci.yml`，现 11 个 job）**，本地只是等价复现，
以便在没有远端时自查；两边不一致时以 CI 为准并修正本节命令。

> **「本地门禁绿」能否当交付证据？（#45 AC3 裁决，2026-10-02）**
>
> **不能单独作为交付证据。** 只有当下面三条**同时**成立时，本节的本地输出才可引用为证据：
>
> 1. `git hook run pre-commit` 能跑起来（钩子可达，不是静默无门禁）——见 `AGENTS.md` 的
>    `core.hooksPath` 规则：只允许为空或**相对路径**，绝不写绝对盘符（E→D 迁移已因此全灭一次）；
> 2. `python scripts/sync_xp_gate.py --check` 退出 0（本机实际执行的适配器/钩子体与仓库口径一致，
>    不存在"改的是 `githooks/`、跑的是 `~/.config/xp-gate/`"的错位）；
> 3. 引用的**命令原文**一并给出（本节第 2~3 步那几条），而不是只写"本地门禁通过"。
>    阈值一律指向 `pyproject.toml [tool.coverage.report] fail_under`，**不要在正文里重抄数字**。
>
> 理由：本地门禁有三层可静默失效——钩子不可达（#53）、全局副本遮蔽仓库副本（#45 病灶一）、
> 覆盖率数值解析不到却仍判绿（#45 病灶二，现已 fail-closed）。任一层失效时，本地绿与"没门禁"
> 外观完全一致。**推论：发版证据以 CI 全部 job 的结论为准；本地命令只用于在无远端时自查，
> 且必须连命令一起引用。**

```bash
# 1. 工作树干净
git status --short          # 预期: 无输出

# 2. 质量门禁（对应 lint / type / test 三个 job；覆盖率阈值取
#    pyproject [tool.coverage.report] fail_under，不在命令行重抄）
python -m ruff check src/ tests/ scripts/
python -m ruff format --check src/ tests/ scripts/
python -m mypy src/
python -m mypy scripts/
python -m pytest -q -m "not e2e" --cov=src   # e2e 需网络，交付面不跑

# 3. 密钥面（对应 security job）
#    基线核对：检出基线外新密钥即退出 1（`detect-secrets scan --baseline` 恒退出 0，
#    用作门禁是摆设，故走自写 --check）
python scripts/gen_secrets_baseline.py --check
#    git 历史口径 = CI 口径；预期 "no leaks found"
gitleaks git --config .gitleaks.toml --redact --no-banner

# 4. 敏感面残扫 —— 判据在**交付树 T'**，不在主线：主线本就含内部词（内部平台文档、规范库、
#    脚本里的 allowlist 模式、由构建器自排除的全量映射表与真实数据文件），对主线跑出非零**不是**
#    泄漏信号（2026-09-29 实测：主线 example_platform 相关 47 文件、浩[鲸] 12 文件，全部落在排除/改写面内）。
#    机器化判据已内建且 fail-closed：`python scripts/verify_delivery.py` 的 A4 —— 构建器对 T'
#    逐文件残扫 `delivery_policy.RESIDUAL_PATTERNS`（真实单号 / example_platform / 浩[鲸] / singte[l] / 研[发]云）。
#    下面几条用于把 T' 检出到工作树后人工复核（敏感词以 [x] 掩码书写，
#    避免本文档自身成为泄漏源，grep 匹配语义不变）：
git -c core.quotepath=false grep -c "iw[h]alecloud\.com" -- .  # 内网域名
git -c core.quotepath=false grep -c "研[发]云" -- .            # 内部平台旧名
git -c core.quotepath=false grep -c "浩[鲸]" -- .              # 公司名(中文)
git -c core.quotepath=false grep -ci "w[h]alecloud" -- .       # 公司英文名
git -c core.quotepath=false grep -cP "(?<!\d)11[0-9]{6}(?!\d)" -- .  # 真实单号形态(人工复核)
```

## 构建单提交交付分支

> 🚦 **第 2 步（移动交付分支指针）是发布动作：只在第 1 步全绿、且发布时机已定之后执行；
> 未经明确指示不要动 `internal-open-source`。** 第 1 步（构建 + 验收）只读、随时可跑。
> 曾经的阻断项（构建无脚本、验收清单未重基线）均已消解，历史见 issue #41 与
> `docs/内部平台集成改造方案.md` D-R1（该文档是公司内部文档，公开仓不含——见 private 仓）。
> - 构建本体由 `scripts/build_delivery_tree.py` 按 `scripts/delivery_policy.py` 的显式清单构建
>   （排除 / 改名 / token 改写 / 版本覆盖），末端做敏感词残扫与未知单号扫描，命中即 fail-closed
>   退出非零。主线树**不再**直接当交付树，因此"把 `swagger.json`、`生产环境api.txt`、
>   `task_117*.json` 等真实数据带回交付包"这条路已被脚本封死。
> - 验收清单已于 2026-09-29 重基线（issue #41）：A1/A2 现在是**双向相等**（清单外 blob 不等 = FAIL，
>   清单条目回等/消失 = 陈旧记账，同样 FAIL）。**本文件故意不给 A1 条数**：构建源是 HEAD，
>   每个改到未登记文件的提交都会推高它，一律以 `python scripts/verify_delivery.py` 当场输出为准。
>
> ⚠️ 核对脱敏结果**必须按 blob 逐项核对，按路径核对会漏判**：`docs/内部平台API/*` 看似被排除，
> 实际以改名后的 `docs/task-api-specs/*` 留存（仅置空 `host`/`schemes`、替换文档域名，
> 端点路径与参数名原样保留）。
>
> ⚠️ **`a0aedc7`（现交付分支）不是可用的交付目标**，它只能当止漏回退点与脱敏映射 oracle：
> 该树比主线少 20 个功能文件、**没有异步作业子系统**（缺 `src/api/` 的 `job_store`/`job_runner`/
> `job_notifier`/`worker_lease`/`file_parsers`/`routes/reviews` 6 个模块 + 14 个测试），
> 直接沿用会交付一个不提供 `POST /reviews/jobs` 的包。若当前只为**止漏**而回退，
> 可 `git branch -f internal-open-source a0aedc7`；若为**交付**，必须走下面的脚本化构建。

### 1. 构建 + 验收（只读，不动任何分支）

```bash
# 1a. 重放脱敏，产出 tree 对象与构建报告（不写分支；报告在 output/ 下，不入库）
python scripts/build_delivery_tree.py --verify --report output/delivery-build-report.json

# 1b. 验收 A1-A6：清单外 blob 不等 / 缺漏 / 清单陈旧（双向）均判红；A6 跑交付树密钥基线
python scripts/verify_delivery.py
```

两条命令都必须**退出 0**。第 1b 步报红时不得凭"看着无害"放行：把新差异**连同理由**登记进
`delivery_policy.INTENTIONAL_DIFF`（或删除已失效的条目）并重跑，同时回写
`docs/内部平台集成改造方案.md` 的 M1 小节——清单是账本，验收是查账，跳查账等于账本作废。
双向口径下这两类动作都有牙齿：**漏登记**由"清单外"红直接拦下，**忘清理**由"陈旧"红拦下。

### 2. 匿名提交并移动交付分支（⛔ 第 1 步全绿前勿执行）

```bash
# 2a. 取上一步构建出的交付树（来源 = 构建报告，不再取 HEAD^{tree}）
TREE=$(python -c "import json;print(json.load(open('output/delivery-build-report.json',encoding='utf-8'))['tree'])")

# 2b. 准备提交消息（mktemp 临时文件，不入库。提交消息属于交付对象，
#     同样不得含内部人名/邮箱/域名/公司名/平台旧名）
MSG=$(mktemp)
cat > "$MSG" <<'EOF'
chore(release): 内部开源交付 initial commit（单次提交历史）

Fault Review Analyzer —— AI 驱动的故障复盘分析工具:
内部研发平台缺陷数据采集 + HDBSCAN 聚类发现故障模式 + LLM 根因提取
与规范冲突识别 + Delphi 多专家复审 + Markdown/Streamlit 报告。

交付说明:
- 本分支为内部开源交付分支, 采用单次提交历史; 提交对象元数据已匿名化
  (作者/提交者不含真实人名与内部邮箱, 构建流程见 docs/release-runbook.md)
- 全部真实故障单号已映射为 90000001..39 占位段
- 第三方客户名统一占位为 Customer
- 内网端点与内网域名已占位化或外置 config/env(.env.example /
  config.yaml.example 提供占位模板)
- 数据转储与生产数据不入库; output/ 产物分享前经 scripts/sanitize_output.py
  脱敏(默认映射段 90010001 起, 避开静态占位段)
- 验证: CI 全部 job 全绿（lint/type/test/smoke/security/standards/delivery/architecture/build）, gitleaks 全历史 0 findings

开发历史(含逐项修复过程)保留于内部私有分支, 不随本交付分发。
EOF

# 2c. 以匿名身份构造无父提交（author 与 committer 必须同时覆盖）
export GIT_AUTHOR_NAME="Fault Review Analyzer"
export GIT_AUTHOR_EMAIL="maintainer@example.com"
export GIT_COMMITTER_NAME="$GIT_AUTHOR_NAME"
export GIT_COMMITTER_EMAIL="$GIT_AUTHOR_EMAIL"
NEW=$(git commit-tree "$TREE" -F "$MSG")

# 2d. 移动交付分支（分支指针替换，不动工作树、不触发 hooks）
git branch -f internal-open-source "$NEW"

# 2e. 校验单提交 + 元数据匿名 + 消息脱敏
test "$(git rev-list --count internal-open-source)" = "1" || echo "FATAL: 非单提交"
git log --format="%an <%ae> / %cn <%ce>" internal-open-source   # 预期均为匿名身份
git cat-file commit internal-open-source \
  | grep -qiE "iw[h]alecloud|w[h]alecloud|浩[鲸]|研[发]云" && echo "FATAL: 提交消息含敏感词"
rm -f "$MSG"
```

> ✅ **交付仓 CI 可行性已实测（2026-09-29，issue #41 收尾）**：security job 的
> `gen_secrets_baseline.py --check` 曾在 T' 上**开盒即红**——报 4 处基线外 finding
> （`src/rules/engine.py`、`tests/rules/test_security001_regression.py` 的配置键常量）。
> 根因不是真密钥，而是**基线来源错了**：交付侧 token 改写改变了 finding 的哈希
> （同一条误报、不同占位文本），主线副本与 pre-share 副本都对不上。
> 现由 `build_delivery_tree.regen_secrets_baseline` 在 T' 内容上重生成（fail-closed：
> 缺文件 / 被 `OVERRIDE_FILES` 占用 / detect-secrets 版本与仓库锁定不符，均拒绝构建），
> 并由 `verify_delivery.py` 的 **A6** 在导出的 T' 上跑交付版 `--check` 常驻兜底。
> 同批抓到第二个更隐蔽的坑：**detect-secrets 在非 git 目录里会静默扫 0 个文件并 exit 0**
> （它默认只枚举 `git ls-files`）。重生成与 A6 都在临时目录里跑，若沿用默认枚举就会得到
> "空基线 + 永远绿的比对"——两个门禁同时变摆设。现由 `scan_tree` 自动补 `--all-files`
> （仓库根不变，仍走 git 跟踪面），A6 另加"基线非空却报 0 处扫描即判红"的非空性守卫。
> 自检手法：把主线 `.secrets.baseline` 换进 T' 跑 `--check` 必须 exit 1，换回重生成版必须
> exit 0 且回显非零 finding 数——只验"能过"不验"该红会红"，下一个空扫描还会溜过去。
> 第三个坑：`core.quotepath` 默认转义非 ASCII 路径，**中文名文件整类不进扫描面**
> （实测漏检 4 个，含 `docs/内部平台集成改造方案.md` 的 `api_key` 合成占位）；已由
> `gen_secrets_baseline._scan_env()` 注入 `GIT_CONFIG_*` 关闭。核对基线时若发现
> "某文件明明有疑似项却不在基线里"，先查枚举面再查规则面。
> 重生成还**必须字节稳定**：detect-secrets 的 `generated_at` 是墙钟值，直接写进 T' 会让
> 两次构建 tree hash 不同 → **A5 幂等判红**（实测踩过）；现取被重生成那份的时间戳。


## 发布约束

- 仅推送 `internal-open-source` 到远端私有仓库；**禁止推送含开发历史的
  工作分支**（其历史含脱敏前中间态，push 即泄漏）。注意 CI 的密钥扫描**只在
  `main` / `master` / `develop` 上触发**，特性分支推上去不会有任何门禁拦截——
  这条约束目前靠人，不靠机器。
- 交付分支发现问题时：在工作分支修复 → 重跑前置验证 → 重建单提交
  （分支指针替换即完成"重写"），不得在交付分支上直接提交。
- 每次重建后 `git rev-list --count` 必须为 1；若历史失控需回退，
  `git branch -f internal-open-source <旧交付hash>` 即可。

## 交付物核对清单

| 项 | 命令/位置 | 预期 |
|----|-----------|------|
| 单提交 | `git rev-list --count internal-open-source` | `1` |
| 匿名元数据 | `git log --format="%an %ae %cn %ce" internal-open-source` | 匿名身份 |
| 提交消息脱敏 | `git cat-file commit internal-open-source` + 敏感词 grep | 0 命中 |
| 树与主线差异受控 | `python scripts/verify_delivery.py`（A1-A6） | **exit 0**。交付树必然 ≠ 主线树（相等即说明未脱敏），但差异必须与账本**双向相等**：清单外 blob 不等、清单条目回等/消失、oracle-only 越界或陈旧，任一即红。允许面三份逐条记在 `scripts/delivery_policy.py`：`INTENTIONAL_DIFF`（两侧都有、内容不同）/ `ORACLE_ONLY_ALLOWED`（主动不放行）/ `MAINLINE_DELETED`（主线已删除）；口径由来见 `docs/内部平台集成改造方案.md` §1.1 |
| 交付树密钥基线自洽 | `verify_delivery.py` A6（在导出的 T' 上跑交付版 `--check`） | exit 0（= 交付仓 security job 同口径；基线由构建器重生成，见上方 ✅ 块） |
| hook 可执行位 | `git ls-files -s githooks/` | 均为 `100755` |
| 密钥零命中 | gitleaks git 全量 | `no leaks found` |
| 敏感词零残留 | 前置验证第 4 步残扫**在 T' 上**跑（机器化等价：`verify_delivery.py` A4） | 0 命中（主线非 0 属正常，见第 4 步说明） |
| README 前置步骤 | 「首次运行前置步骤」节 | fresh clone 可按步骤跑通 |
