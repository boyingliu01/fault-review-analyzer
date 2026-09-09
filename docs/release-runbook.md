# 交付 Runbook：内部开源分支构建与发布

本仓库包含一段内部开发历史（含脱敏前的中间态）。对外分发一律通过
**单次提交的交付分支**（`internal-open-source`），且提交对象元数据必须
匿名化——任何真实人名 / 内部邮箱随 `git push` 公开即视为泄漏。
本 runbook 是唯一受认可的交付构建流程，禁止在交付分支上追加第二笔提交。
**但请注意：下文「构建」小节经实测复现不了现存交付树，在其脚本化更正完成前不得照跑，
务必先读该小节开头的告警。**

## 工具准备

- Python >= 3.10 及开发依赖：`pip install -e ".[dev]"`。
- gitleaks >= 8.19（密钥扫描必装；`gitleaks git` 子命令需 8.19+）：`winget install Gitleaks.Gitleaks`
  或 `scoop install gitleaks`，亦可从其 GitHub Releases 下载对应平台
  二进制加入 PATH。验证：`gitleaks version`。

## 前置验证（全部通过才可构建）

```bash
# 1. 工作树干净
git status --short          # 预期: 无输出

# 2. 全量质量门禁
python -m ruff check src/ tests/ scripts/
python -m mypy src/
python -m pytest -q         # 单元全绿（e2e 视网络环境）

# 3. 密钥扫描（git 历史口径 = CI 口径；预期 "no leaks found"）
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

> ⛔ **本小节流程当前禁止执行。**
> 第 1 步的 `TREE=$(git rev-parse HEAD^{tree})` 直接把主线树当作交付树，但实测二者**双向分叉**：
> 主线有而交付无 **127** 条路径、交付有而主线无 **10** 条路径（6 个净新增文件 + 4 条改名且改写）、
> 406 个同名文件里 **122** 个内容已被改写（真实单号→`90000001..39`、客户名→`Customer`、
> 内网端点→占位），另 **18** 个只差可执行位。也就是说**本小节从未产生过
> 现存的交付树**。照它执行会一次性造成两个后果：把 `swagger.json`、`生产环境api.txt`、
> `task_117*.json` 等真实客户故障数据整体带回交付包（违反"禁止提交生产故障数据"），同时丢掉主线
> 尚未持有的 `src/utils/atomic_io.py` 等修复。
> ⚠️ 另注：`docs/研发云API/*` **并未真正从交付物中移除**——它以改名后的 `docs/task-api-specs/*`
> 留存（仅置空 `host`/`schemes`、替换文档域名，端点路径与参数名原样保留）。凡按路径核对脱敏结果
> 均会漏判，必须**按 blob 逐项核对**。
> 解锁条件：`docs/研发云集成改造方案.md` 的 M1.1 交付构建成文化（`scripts/build_delivery_tree.py`）
> 落地，并以 M1.2 三段式验收通过（改写集与 `a0aedc7` **按文件** blob 相等——M1.0 执行后现算
> **109** 个，方案 §1.1 计数方法——+ 20 个功能文件
> 齐备 + 敏感词残扫 0 命中）。上文 127/10/122/18 为 M1.0 前口径快照；2026-09-09 M1.0 已把
> `githooks/` 可执行位与 rank-2/4/5 修复回并主线，现算为 A 5 / D 126 / M 109。
> ⚠️ **`a0aedc7` 不是可用的交付目标。** 上述 127 条**并非全是主动排除项**：其中 **20 条**是该树切出
> 之后主线新增的功能文件。因此该树**没有异步作业子系统**（缺 `src/api/` 的 `job_store`/`job_runner`/`job_notifier`/
> `worker_lease`/`file_parsers`/`routes/reviews` 6 个模块 + 14 个测试），也就不能提供
> `POST /reviews/jobs`。它的正确角色是**脱敏映射 oracle**：无秘钥、无内网域、无真实单号，
> 但比主线旧。若当前只为**止漏**而回退，可 `git branch -f internal-open-source a0aedc7`；
> 若为**交付**，必须以主线树为构建目标、经 M1.1 脚本脱敏，**不得直接沿用 `a0aedc7`**。

```bash
# 1. 取当前工作树快照（树对象与分支/历史解耦）
TREE=$(git rev-parse HEAD^{tree})

# 2. 准备提交消息（mktemp 临时文件，不入库。提交消息属于交付对象，
#    同样不得含内部人名/邮箱/域名/公司名/平台旧名）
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
- 验证: pytest 全绿, ruff clean, mypy 严格模式零错, gitleaks 全历史 0 findings

开发历史(含逐项修复过程)保留于内部私有分支, 不随本交付分发。
EOF

# 3. 以匿名身份构造无父提交（author 与 committer 必须同时覆盖）
export GIT_AUTHOR_NAME="Fault Review Analyzer"
export GIT_AUTHOR_EMAIL="maintainer@example.com"
export GIT_COMMITTER_NAME="$GIT_AUTHOR_NAME"
export GIT_COMMITTER_EMAIL="$GIT_AUTHOR_EMAIL"
NEW=$(git commit-tree "$TREE" -F "$MSG")

# 4. 移动交付分支（分支指针替换，不动工作树、不触发 hooks）
git branch -f internal-open-source "$NEW"

# 5. 校验单提交 + 元数据匿名 + 消息脱敏
test "$(git rev-list --count internal-open-source)" = "1" || echo "FATAL: 非单提交"
git log --format="%an <%ae> / %cn <%ce>" internal-open-source   # 预期均为匿名身份
git cat-file commit internal-open-source \
  | grep -qiE "iw[h]alecloud|w[h]alecloud|浩[鲸]|研[发]云" && echo "FATAL: 提交消息含敏感词"
rm -f "$MSG"
```

## 发布约束

- 仅推送 `internal-open-source` 到远端私有仓库；**禁止推送含开发历史的
  工作分支**（其历史含脱敏前中间态，push 即泄漏且 CI 全历史扫描会拦截）。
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
| 树与主线差异受控 | `git ls-tree -r` 两树逐 blob 差分 | **预期不相等**（相等即说明未脱敏）。差异须全部归入三类并可解释：主线有交付无（A 类数据与内部过程产物）、交付有主线无（尚未回并的修复）、同名内容改写（单号/客户名/端点占位）。差分脚本化前须人工核对清单，见 `docs/研发云集成改造方案.md` §1.1 |
| hook 可执行位 | `git ls-files -s githooks/` | 均为 `100755` |
| 密钥零命中 | gitleaks git 全量 | `no leaks found` |
| 敏感词零残留 | 前置验证第 4 步残扫 | 0 命中 |
| README 前置步骤 | 「首次运行前置步骤」节 | fresh clone 可按步骤跑通 |
