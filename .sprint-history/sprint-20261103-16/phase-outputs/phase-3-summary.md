# Phase 3/6 BUILD Summary — 故障复盘结论回写 `fault-review publish`

- **切片**：S1~S8 全部落地（`slices-manifest.json`），文件面 = `src/publish/`（8 个模块）
  + `src/api/client.py::request_raw` + `src/cli/review_entry.py`（命令组）+ `scripts/check_publish_lock_root.py`。
- **测试**：`tests/publish/` 318 passed；全仓 `pytest -q` = **3267 passed / 19 skipped**（132.5s）。
  全部 HTTP 走 `MockTransport`，**没有任何真实研发云写请求**；真实写入仍需用户指定测试单 + 显式授权。
- **静态检查**：`ruff check src/ tests/ scripts/` 全绿；`ruff format --check` 417 文件全绿；
  `mypy src/`（132 files）与 `mypy scripts/`（56 files）均 Success。
- **CLI 兼容（D1 / AC-18）**：`main()` 在 argv 首位归一化注入 `review`，`fault-review <单号>`
  用法不变；`review` / `publish` 进入命令组帮助；拼写相近的命令给 stderr 提示但不改退出码。
- **发布硬门禁**：`DEVCLOUD_WRITEBACK_ALLOW` 只被 `src/publish/runner.py` 读取，
  CI workflow 文本零引用；`scripts/check_publish_lock_root.py` 同卷自检实测 exit 0。
- **降级/失败语义**：AC-17 写超时建 `.uncertain` 标记并保留锁；HTTP 5xx 不建标记；
  dry-run 审计记录权限探针的真实 `http_status` / `business_code`。
- **交付面**：新增文件均为 T'-only（oracle 无同路径），不触发 A1 差异面/A3 必备面登记；
  品牌名由 `REPLACE_EXACT` 统一改写，残扫口径不变。**本机无法执行 `verify_delivery.py`**：
  它依赖的 `fix/pre-share-blockers` 与 `delivery-oracle-v0.10.13` 两个 ref 在本地仓库不存在
  （`git branch -a` 零命中，构建在 `ls_tree` 处以 128 退出）——属环境缺口，非本批改动引入。
- **文档**：`docs/DEPLOYMENT.md` 增补 publish 用法/双钥匙/锁与审计目录/共享卷禁令/误写处置；
  `CHANGELOG.md` 增 `[Unreleased]` 条目；`pyproject.toml` 保持 `fault-review -> main` 并注明命令组归一化。
- **未提交**：本阶段改动仍在工作树（未 commit、未 push）；真实 `--apply` 未执行。

status: completed
outputs: [src/publish/, tests/publish/, tests/api/test_client_raw.py, src/api/client.py, src/cli/review_entry.py, scripts/check_publish_lock_root.py, docs/DEPLOYMENT.md, CHANGELOG.md, pyproject.toml]
decisions: [BUILD 只交付 dry-run, 命令组 argv 归一化保 D1, 写失败分级 connect/timeout/5xx, 锁目录同卷 fail-closed]
next_phase_context: [真实写入仍待用户指定测试单+显式授权, verify_delivery 因缺 ref 无法本机执行, 需在 VERIFY 跑 delphi code-walkthrough 与 test-spec-alignment]
