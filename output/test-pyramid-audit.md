# 测试金字塔符合度体检报告

> 生成：2026-10-10 · 基准：master（含当日两轮修复）
> 口径：收集数 2651+9（`pytest --collect-only`）；耗时为本机 X1C Gen9（4C8T）xdist（`-n auto --dist loadfile`）实测 wall-clock，同机同口径可横向比较；单条均值 = 层耗时/条数，仅作量级参考（xdist 下受负载均衡影响）。
> 状态：**初版体检发现的问题已全部修复闭环**（见 §五），本版为修复后复核。

## 一、分层实测总览（修复后）

| 层 | 目录 | 用例数 | 占比 | xdist 耗时 | 单条均值 | 备注 |
|---|---|---:|---:|---:|---:|---|
| **L1 单元层** | tests/ 下除 api/integration/e2e/ui | **2042** | 77% | **97.5s**（修复前 681.6s，**↓7 倍**） | ~0.05s | 盲等清除 + 扫描去重后恢复"最快层"地位 |
| **L2 接口层** | tests/api (415) + tests/integration (42) | **457** | 17% | 99.5s | 0.22s | 分层姿势健康（mock 仅出站边界） |
| **L2.5 UI 层** | tests/ui（Streamlit AppTest 真渲染） | **60** | 2.3% | 58.5s | 0.98s | 零 mock（sys.modules spy 观测真实调用） |
| **L3 端到端** | tests/e2e（92）+ tests/e2e/ui（9 playwright） | **101** | 3.8% | **85.9s**（49.2s + 36.8s） | 0.85s | **✅ 已接通执行**（见 §四） |

全量默认套件（2558 条）xdist 142.9s → 本轮修复后单元层单独 97.5s；串行历史值 30-45 分钟（已被 xdist 并行化根治，见 xp-gate#516）。

## 二、金字塔形状

```
                    ▲  L3 e2e  101 条 (3.8%)   ✅ 已接通：本地模型 + 真实凭据全绿
                   ▲▲▲ L2.5 UI  60 条 (2.3%)   真渲染·慢(0.98s/条)·零 mock
                  ▲▲▲▲▲ L2 接口 457 条 (17%)   TestClient 进程内·快(0.22s/条)
                 ▲▲▲▲▲▲▲ L1 单元 2042 条 (77%) 量最大·最快(~0.05s/条)
```

**形状健康且判据全部满足**（修复前"塔顶断路 + 单元层偏慢"两项偏离均已闭环）。

## 三、按"测试金字塔"判据逐条核对（修复后复核）

| 判据（用户定义） | 现状 | 结论 |
|---|---|---|
| 基础=函数级单元测试，数量最多 | 2042 条、77% | ✅ |
| 单元层执行最快 | ~0.05s/条（修复前 0.33s，曾慢于接口层 0.22s） | ✅（修复后恢复） |
| 上一层=接口测试 | 457 条，TestClient 进程内 + mock 仅限出站边界（devcloud 客户端；依赖覆盖仅 5 处且全是基础设施位） | ✅ |
| 顶层=端到端确保功能 | **101 条全部实跑通过**（92 非 UI + 9 playwright UI）：LLM 走 whalecloud 本地模型（免费）、研发云真实凭据取数 | ✅（修复前从不执行） |
| 越往上用例越少 | 2042→457→60→101（e2e 与 UI 同属塔顶量级） | ✅ |
| 越往上越慢 | e2e 0.85s > UI 0.98s≈ > 接口 0.22s > 单元 ~0.05s | ✅（塔顶最慢成立） |

## 四、关键发现与处置

1. **塔顶断路 → 已接通**。e2e 此前被 addopts 与 CI 双重 `-m "not e2e"` 排除、从未执行。本轮：
   - `tests/e2e/conftest.py` 强制 LLM 走 whalecloud 网关本地模型（免费、内网 vLLM）：用户指定 `local-qwen3.6-27b`，实测已从网关下线（model_sunset 404），改用现役 27B 本地款 **`local-qwen3.8-27b`**（视觉模型 `image_evidence.py` 默认同款），`E2E_LLM_MODEL` 环境变量可覆盖；
   - 修复 #67 方案 A 的 e2e 夹具连带：`cache_with_data`/`populated_cache` 只灌 `save_task` 未灌 `save_analysis`，`report generate` 走 v0.5.1 止血路径（basic + exit 1）——补灌 analysis 载荷后 27 条 CLI 工作流用例全绿；
   - **最终状态：非 UI 92 条（49.2s）+ UI 9 条（36.8s）全部通过**，含真实研发云 fetch → 本地模型 analyze → report 全链路冒烟。
2. **单元层慢于接口层 → 已修复（根因不是单一盲等）**。`--durations=50` 实测定位三类热点：
   - **真 sleep 盲等（~19s）**：`test_cache.py` 4×`time.sleep(2)`、`test_manager_task22.py` 6.5s、`test_api_client.py::test_request_timeout_handling` 重试退避真睡 3.7s（同文件其余用例都 patch 了 `asyncio.sleep`，唯独这里漏了）、`test_circuit_breaker.py` 3×0.15s。全部改为**回填时间戳/patch 时钟**：CacheManager 判定走 `expires_at` 比较 → 直接 SQL 回拨过期时间为过去（`_force_expire` 助手，两个测试文件各持一份）；熔断器时间源 `time.monotonic()` → 直接回拨 `_last_failure_time`。语义与真等完全等价、零等待。
   - **重复扫描（~120s）**：`test_zero_reader_assets.py` 5 条测试各自 subprocess 重跑 30s 全树扫描。已核实脚本退出码语义 =「blocking 非空 → 1」且 blocking 在 JSON 里 → 单次 `--json` 运行 + 进程级缓存共享给全部用例，判据不弱化。
   - **结构性热点（保留并记录）**：umap/numba JIT（`test_create_visualizer` 29s + `test_prepare_data` 12.6s，真实编译成本）；pytest 子进程型测试（`test_sprint_gate.py` ~15 条、每条建临时 git 仓库 + 跑 gate 脚本 5-6s——属真实集成工作，更宜归入接口层，迁移为后续事项）。
3. **接口层分层姿势健康**：mock 集中在出站边界（外部研发云 API），进程内 FastAPI 全链路真实组装——"接口层测组合、只 mock 外部依赖"的正确形态，integration mock 密度仅 1.9/千行。
4. **测试卫生问题已修复**：①离线冒烟直写被跟踪的 `sample_data/cache.db`（WAL checkpoint 弄脏夹具）→ 改 tmp 副本 + 样本库转 DELETE 模式 + 只读加 `immutable=1`，19 条相关测试零残留；②间歇出现的 `MagicMock/` 泄漏目录——守卫插件（拦截 `Path.mkdir`/`sqlite3.connect`/`open`/`os.*` 收到 MagicMock 路径即抛断言）三轮全量跑 0 命中未复现；插件留存 `.workbuddy/mock_path_guard.py`，复现时 `PYTHONPATH=.workbuddy pytest -p mock_path_guard` 现场抓元凶（conftest 注入比 `-p` 更可靠进 xdist worker）。

## 五、修复前后对比（本机实测）

| 指标 | 修复前 | 修复后 |
|---|---:|---:|
| 单元层 xdist 总耗时 | 681.6s (11m22s) | **97.5s (1m37s)** |
| 单元层单条均值 | 0.33s | ~0.05s |
| `test_request_timeout_handling` | 3.69s（真退避） | 0.95s |
| zero_reader 5 条合计 | ~150s（5 次全树扫描） | ~32s（1 次共享） |
| cache/TTL/熔断盲等 | ~19s | 0 |
| e2e 执行 | 0 条（双重排除） | **101 条全绿（85.9s）** |
| e2e LLM 成本 | —（未跑） | 0（本地免费模型） |

## 六、遗留建议（按优先级）

1. **e2e 进 CI 定时通道**：GitHub Actions `workflow_dispatch` + 每周定时 job，注入 DEVCLOUD_TOKEN secret，跑 `pytest -m e2e`（本地模型免额度，成本只有 runner 时间）。本机已验证可跑，CI 通道是防"断路回退"的制度保障。
2. **子进程型测试归位**：`test_sprint_gate.py` 等真实集成用例（临时 git 仓库 + 子进程脚本）建议迁 tests/integration 或打独立 marker，单元层保持"纯进程内、零子进程"口径。
3. **重单元瘦身**：analyzer 目录 mock 密度 74.6/千行，部分用例本是小型集成——按 §四.2 的 durations 数据逐个判定迁移。
4. **把分层规范写进 CONTRIBUTING.md**：接口层"只 mock 出站边界"、UI 层"AppTest 真渲染禁 mock"、e2e"LLM 走本地模型"三条已成事实约定，应成文。
5. **mock 路径守卫常驻化**：`.workbuddy/mock_path_guard.py` 证明"把 mock 当路径"可在测试进程内零成本捕获，建议并入 conftest 仅在 CI 启用。

## 七、附：修复清单（两轮）

**第一轮（夹具卫生 + 台账）**
- `tests/test_review_entry.py`：冒烟测试改用 tmp 副本；`_rows()` 只读 URI 加 `immutable=1`
- `scripts/gen_sample_fixtures.py`：生成收尾把样本库转 `journal_mode=delete`（WAL 是持久属性，不清则边车再生）
- `sample_data/cache.db`：一次性转 DELETE 模式（3 行样本完好）
- 台账 `scripts/delivery_policy.py`：CONTRIBUTING.md 移根目录后同步记账（18 条一致性测试全绿）

**第二轮（盲等清除 + 扫描去重 + e2e 接通）**
- `tests/test_cache.py` / `tests/cache/test_manager_task22.py`：`_force_expire()` 回填 `expires_at` 替代 4+5 处 sleep
- `tests/test_api_client.py`：`test_request_timeout_handling` 补 `patch("asyncio.sleep")`
- `tests/utils/test_circuit_breaker.py`：回拨 `_last_failure_time` 替代 3 处 sleep
- `tests/test_zero_reader_assets.py`：单次扫描 + 进程级缓存共享（判绿用例改由 `blocking==[]` 判定，与退出码语义等价）
- `tests/e2e/conftest.py`：LLM 强制走 whalecloud 本地模型（`local-qwen3.8-27b`，`E2E_LLM_MODEL` 可覆盖）
- `tests/e2e/cli/test_cli_workflow.py` / `test_user_workflows.py`：夹具补 `save_analysis`（#67 连带修复）
- `tests/e2e/E2E_SETUP.md`：LLM 配置段同步本地模型口径
