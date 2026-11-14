# v0.12.0 — `fault-review publish`：结论回写研发云（默认 dry-run，仅云端为空时）

## ✨ Features

### `fault-review publish`：把本地复盘结论回写研发云

- 新增子命令 `fault-review publish <单号> --user-id <id> [--apply]`：**只在**国内
  dev/test/mgr 与国际 dev/test/mgr **六处结论都为空**时写入；任一非空或已确认 ⇒ **零写**
  并说明命中的是哪个源。
- **默认 dry-run**：只打印 `预览：…` 与 `提示：DEVCLOUD_WRITEBACK_ALLOW=…` 两行加正文，
  **不发任何写请求**。
- `--user-id` **必填**（十进制正整数 int32）：无缺省来源，**不从令牌或配置推断**。
- 正文上限 **8000 码点**，超长截断且**首行声明保留**：
  `【本结论由 AI 生成，仅供复盘参考，最终以人工复盘结论为准】`
- **既有用法不变**：`fault-review <单号>` 仍等价于 `fault-review review <单号>`；入口改为
  命令组，`fault-review --help` 现列出 `review` 与 `publish`。`publish` **不进 skill 分发面**。

### 🔒 写入安全边界

- `--apply` 需**双钥匙**：`DEVCLOUD_WRITEBACK_ALLOW` 精确等于 `1`，且 **CI 环境一律拒写**。
- **UNC / Windows 网络卷目录拒绝写入**（锁的原子性在共享卷上不成立）。
- 写前查权限 → 取**单号级 `O_EXCL` 锁** → **锁内重跑空判据** → **写只发一次、不重试**。
- 审计落 `output/publish-audit/YYYY-MM.jsonl`（16 键白名单、服务端文本脱敏、北京时间分片）；
  锁与未确认标记落 `output/publish-locks/`。
- 写超时 / 结果未知时建 `.uncertain` **阻断再次 `--apply`**：按审计里的
  `task_id` / `ts` / `conclusion_chars` 人工核对后，在研发云页面删除误写结论。
- **写失败不影响本地产物**：JSON / HTML 已落盘的内容不因回写失败而回退。
- 发布前自检：`python scripts/check_publish_lock_root.py`（锁目录与仓库根同 `st_dev`）。

## 📦 累积变更

本 release 同时收口 **v0.8.0 之后已入库但未发 release** 的 `0.9.0 → 0.11.2` 全部变更，
逐条见 [`CHANGELOG.md`](https://github.com/boyingliu01/fault-review-analyzer/blob/v0.12.0/CHANGELOG.md)。其中：

- **0.11.0**：项目质量门禁全量达标（含行为等价性验证方法与顺带修掉的真实缺陷 `P0-3`）。
- **0.11.1**：CCN 看板修复 + 测试代码复杂度清零；交付面"参赛材料改为携带面进包"；
  oracle 自指与账本误判修复；适配 xp-gate 0.31.2。
- **0.11.2**：xp-gate 0.32.1 全量核查——阻断项全部通过、无不符合项；Gate 4 的 18 项 warning
  登记为技术债；新发现并上报 xp-gate #665。

## 📌 手动验收项（**尚未执行**）

**本版本的真实云端写回路径从未在真单上验证**：开发期全部 HTTP 走 `httpx.MockTransport`，
`POST /adAnalysis/created/task-analysis` 的真实写入次数为 **0**，`DEVCLOUD_WRITEBACK_ALLOW`
在开发机上保持 unset，CI 全文不含该变量。

**① dry-run 验收（零写入，可随时做）**

```bash
fault-review <单号>                                    # 先产出 output/review/review_<单号>.json
fault-review publish <单号> --user-id <你的userId>      # 不加 --apply ⇒ 只打印预览
```

判读要点：默认不发写请求 / 首行 AI 声明固定 / 云端已有结论时拒写并说明命中哪个源（六处）/
云端已确认时拒写 / 超 8000 码点截断且首行保留 / 缺 `--user-id` 报错拒绝 /
审计与锁目录形态符合预期。

**② 真实写入验收（需显式授权，人工执行）**

仅在**用户指定的测试单**上、取得**显式授权**后，由人工设 `DEVCLOUD_WRITEBACK_ALLOW=1`
并加 `--apply` 执行，随后到研发云页面核对结论内容与写入人。**不得由自动化或 CI 触发。**

## ⚠️ 残余披露

- **USER ACCEPTANCE 未执行** ⇒ 本 sprint 未标 `completed`（不伪造验收）。
- **代码走查末轮非全票**（架构/可行性席 REQUEST_CHANGES，技术席 4/5 分片 APPROVED），
  合并与推送经用户显式授权放行，逐条反驳与台账见 `.sprint-state/phase-outputs/`。
- 门禁工具侧已知缺陷：xp-gate **#806 / #807** 已开单（OPEN）；`pre-push` 的
  `local: can only be used in a function` 缺陷已留档、尚未开单。
- `lizard` 钉版漂移（仓库 `1.21.3` vs 开发机 PATH `1.25.1`），按 `pip install -e ".[dev]"` 对齐。

## 安装 / 升级

```bash
git fetch --tags && git checkout v0.12.0
pip install -e ".[dev]"        # 单故障复盘只需核心集；批量分析/聚类装 .[batch]，本地 UI 装 .[ui]
fault-review --help            # 应列出 review 与 publish
```

版本单一事实源为 `pyproject.toml`（无 VERSION 文件、无 package.json、无同步链）。

**Full Changelog**: v0.8.0...v0.12.0