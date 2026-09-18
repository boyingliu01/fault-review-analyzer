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

**质量面的唯一事实源是 CI 的五个 job（`.github/workflows/ci.yml`）**，本地只是等价复现，
以便在没有远端时自查；两边不一致时以 CI 为准并修正本节命令。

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

# 4. 敏感面残扫（预期均 0 命中；敏感词以 [x] 掩码书写，
#    避免本文档自身成为泄漏源，grep 匹配语义不变）
git -c core.quotepath=false grep -c "iw[h]alecloud\.com" -- .  # 内网域名
git -c core.quotepath=false grep -c "研[发]云" -- .            # 内部平台旧名
git -c core.quotepath=false grep -c "浩[鲸]" -- .              # 公司名(中文)
git -c core.quotepath=false grep -ci "w[h]alecloud" -- .       # 公司英文名
git -c core.quotepath=false grep -cP "(?<!\d)11[0-9]{6}(?!\d)" -- .  # 真实单号形态(人工复核)
```

## 构建单提交交付分支

> ⛔ **第 2 步（移动交付分支指针）当前禁止执行；第 1 步（构建 + 验收）是只读的，可以跑。**
> 阻断原因已经变更，请勿被旧理由误导：
> - ~~构建本体没有脚本、只能取主线树~~ —— M1.1 起由 `scripts/build_delivery_tree.py`
>   按 `scripts/delivery_policy.py` 的显式清单构建（排除 / 改名 / token 改写 / 版本覆盖），
>   末端做敏感词残扫与未知单号扫描，命中即 fail-closed 退出非零。主线树**不再**直接当交付树，
>   因此"把 `swagger.json`、`生产环境api.txt`、`task_117*.json` 等真实数据带回交付包"这条路
>   已被脚本封死。
> - **当前的阻断项是验收清单未重基线**：`python scripts/verify_delivery.py` 对 HEAD 判红
>   A1（清单外 blob 不等）与 A2（意外缺失 **4** 条：`src/analyzer/orchestrator.py`、
>   `src/rules/pdf_parser.py`、`tests/test_logger_enhanced.py`、`tests/test_pdf_parser.py`
>   为主线主动删除的死代码）。这些都是工程债清理批次主线演进的正当结果，但**尚未逐条登记进
>   `delivery_policy.INTENTIONAL_DIFF` / `ORACLE_ONLY_ALLOWED`**。登记完成前，"验收通过"
>   这个结论拿不到——细节告警写在 `delivery_policy.INTENTIONAL_DIFF` 头部，作业项见 **issue #41**。
>   ⚠️ **本文件故意不给 A1 条数**：`verify_delivery.py` 的构建源是 **HEAD（已提交树）**，
>   每个改到未登记文件的提交都会推高它，粘贴一次数字就等于埋一条会腐烂的事实源。
>   要数字就当场跑第 1 步（只读，随时可跑）。A2 的 4 条只在主线删文件时才变，故可写死。
>
> ⚠️ 核对脱敏结果**必须按 blob 逐项核对，按路径核对会漏判**：`docs/研发云API/*` 看似被排除，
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

# 1b. 三段式验收 A1-A5：清单外任何 blob 不等 / 缺失即红
python scripts/verify_delivery.py
```

两条命令都必须**退出 0**。第 1b 步报红时不得凭"看着无害"放行：把新差异**连同理由**登记进
`delivery_policy.INTENTIONAL_DIFF`（或删除已失效的条目）并重跑，同时回写
`docs/研发云集成改造方案.md` 的 M1 小节——清单是账本，验收是查账，跳查账等于账本作废。

> ⚠️ A1 目前只查单向（`diff ⊆ 清单`），**清单里的陈旧项不会判红**，只在末尾打一条
> "提示（非违例）：清单中已回等 [...]"。本次清单烂掉就是这么烂掉的：见 issue #41 待办 4。
> 见到该提示就必须当次收敛，不要留着。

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
- 验证: CI 五 job（lint/type/test/smoke/security）全绿, gitleaks 全历史 0 findings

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

> ⚠️ 交付分支上的 CI 会跑与本仓同一份 `.github/workflows/ci.yml`。其中 security job 的
> `gen_secrets_baseline.py --check` 拿主线生成的 `.secrets.baseline` 去核对**脱敏后**的树，
> 而带 finding 的文件里有 20 个在 T' 侧内容与主线不同——该步在交付树上是否可行**尚未实测**。
> 重基线时必须连带验证（做法：`build_delivery_tree.py --out <目录>` 导出后在独立仓库跑
> `--check`），否则就是把一个开盒即红的门禁发出去。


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
| 树与主线差异受控 | `python scripts/verify_delivery.py`（A1-A5） | **预期不相等**（相等即说明未脱敏）。差异须全部归入三类并可解释：主线有交付无（A 类数据与内部过程产物）、交付有主线无（尚未回并的修复）、同名内容改写（单号/客户名/端点占位）。差分已脚本化，允许面逐条记在 `scripts/delivery_policy.py`（`INTENTIONAL_DIFF` / `ORACLE_ONLY_ALLOWED`）；口径由来见 `docs/研发云集成改造方案.md` §1.1 |
| hook 可执行位 | `git ls-files -s githooks/` | 均为 `100755` |
| 密钥零命中 | gitleaks git 全量 | `no leaks found` |
| 敏感词零残留 | 前置验证第 4 步残扫 | 0 命中 |
| README 前置步骤 | 「首次运行前置步骤」节 | fresh clone 可按步骤跑通 |
