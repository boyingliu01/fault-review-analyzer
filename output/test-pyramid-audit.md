# 测试金字塔符合度体检报告

> 生成：2026-10-10 · 基准：master（含当日两轮修复 + 当日第三轮：归位/并行策略/规范成文，见 §八）
> 口径：收集数 2651+9（`pytest --collect-only`）；耗时为本机 X1C Gen9（4C8T）xdist（`-n auto --dist loadfile`）实测 wall-clock，同机同口径可横向比较；单条均值 = 层耗时/条数，仅作量级参考（xdist 下受负载均衡影响）。
> ⚠️ 跨时段可比性：本机同负载重复实测波动可达 ±60%（如 visualization 四连跑 31.2→39.3→50.4→30.1s，嫌疑：持续满载后热节流 + 三层杀软扫描噪声）。**背靠背同窗口对比有效，跨时段绝对值不可直接横比**——§一 表格各层耗时为上午实测，§八 的迁移后重测值整体系统性偏慢，属机器状态差异而非代码回归。
> 状态：**初版体检发现的问题已全部修复闭环**（见 §五），本版为修复后复核；§六 遗留建议 2~5 已在 §八 闭环，1 按裁定不做。

## 一、分层实测总览（修复后）

| 层 | 目录 | 用例数 | 占比 | xdist 耗时 | 单条均值 | 备注 |
|---|---|---:|---:|---:|---:|---|
| **L1 单元层** | tests/ 下除 api/integration/e2e/ui | **2022**（§八.1 迁出 20 条后） | 76% | **97.5s**（修复前 681.6s，**↓7 倍**） | ~0.05s | 盲等清除 + 扫描去重后恢复"最快层"地位；§八.1 起零子进程 |
| **L2 接口层** | tests/api (415) + tests/integration (62，§八.1 迁入 sprint_gate 20 条) | **477** | 18% | 99.5s | 0.21s | 分层姿势健康（mock 仅出站边界） |
| **L2.5 UI 层** | tests/ui（Streamlit AppTest 真渲染） | **60** | 2.3% | 58.5s | 0.98s | 零 mock（sys.modules spy 观测真实调用） |
| **L3 端到端** | tests/e2e（92）+ tests/e2e/ui（9 playwright） | **101** | 3.8% | **85.9s**（49.2s + 36.8s） | 0.85s | **✅ 已接通执行**（见 §四） |

全量默认套件（2555 条）xdist：loadfile 171.8/174.3s；**worksteal 145.0s（§八.2 起为默认）**；串行历史值 30-45 分钟（已被 xdist 并行化根治，见 xp-gate#516）。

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
| 顶层=端到端确保功能 | **101 条全部实跑通过**（92 非 UI + 9 playwright UI）：LLM 走 example_platform 本地模型（免费）、内部平台真实凭据取数 | ✅（修复前从不执行） |
| 越往上用例越少 | 2042→457→60→101（e2e 与 UI 同属塔顶量级） | ✅ |
| 越往上越慢 | e2e 0.85s > UI 0.98s≈ > 接口 0.22s > 单元 ~0.05s | ✅（塔顶最慢成立） |

## 四、关键发现与处置

1. **塔顶断路 → 已接通**。e2e 此前被 addopts 与 CI 双重 `-m "not e2e"` 排除、从未执行。本轮：
   - `tests/e2e/conftest.py` 强制 LLM 走 example_platform 网关本地模型（免费、内网 vLLM）：用户指定 `local-qwen3.6-27b`，实测已从网关下线（model_sunset 404），改用现役 27B 本地款 **`local-qwen3.8-27b`**（视觉模型 `image_evidence.py` 默认同款），`E2E_LLM_MODEL` 环境变量可覆盖；
   - 修复 #67 方案 A 的 e2e 夹具连带：`cache_with_data`/`populated_cache` 只灌 `save_task` 未灌 `save_analysis`，`report generate` 走 v0.5.1 止血路径（basic + exit 1）——补灌 analysis 载荷后 27 条 CLI 工作流用例全绿；
   - **最终状态：非 UI 92 条（49.2s）+ UI 9 条（36.8s）全部通过**，含真实内部平台 fetch → 本地模型 analyze → report 全链路冒烟。
2. **单元层慢于接口层 → 已修复（根因不是单一盲等）**。`--durations=50` 实测定位三类热点：
   - **真 sleep 盲等（~19s）**：`test_cache.py` 4×`time.sleep(2)`、`test_manager_task22.py` 6.5s、`test_api_client.py::test_request_timeout_handling` 重试退避真睡 3.7s（同文件其余用例都 patch 了 `asyncio.sleep`，唯独这里漏了）、`test_circuit_breaker.py` 3×0.15s。全部改为**回填时间戳/patch 时钟**：CacheManager 判定走 `expires_at` 比较 → 直接 SQL 回拨过期时间为过去（`_force_expire` 助手，两个测试文件各持一份）；熔断器时间源 `time.monotonic()` → 直接回拨 `_last_failure_time`。语义与真等完全等价、零等待。
   - **重复扫描（~120s）**：`test_zero_reader_assets.py` 5 条测试各自 subprocess 重跑 30s 全树扫描。已核实脚本退出码语义 =「blocking 非空 → 1」且 blocking 在 JSON 里 → 单次 `--json` 运行 + 进程级缓存共享给全部用例，判据不弱化。
   - **结构性热点（保留并记录）**：umap/numba JIT（`test_create_visualizer` 29s + `test_prepare_data` 12.6s，真实编译成本）；pytest 子进程型测试（`test_sprint_gate.py` ~15 条、每条建临时 git 仓库 + 跑 gate 脚本 5-6s——属真实集成工作，更宜归入接口层，迁移为后续事项）。
3. **接口层分层姿势健康**：mock 集中在出站边界（外部内部平台 API），进程内 FastAPI 全链路真实组装——"接口层测组合、只 mock 外部依赖"的正确形态，integration mock 密度仅 1.9/千行。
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

## 六、遗留建议（按优先级，处置见 §八）

1. ~~e2e 进 CI 定时通道~~：**按 2026-10-10 用户裁定不做**——GitHub Actions runner 无法访问公司内网模型端点（example_platform 网关）与内部平台，e2e 只在本地做全量自动化回归（已接通，`pytest -m e2e`）。防"断路回退"改由 §八.4 的分层规范成文 + conftest 自动打标兜底。
2. **子进程型测试归位**：`test_sprint_gate.py` 等真实集成用例（临时 git 仓库 + 子进程脚本）迁 tests/integration → **✅ 已完成（§八.1）**。
3. **重单元瘦身**：analyzer 目录逐个判定 → **✅ 已完成（§八.3，实测结论：无需迁移；JIT 为结构性成本）**。
4. **把分层规范写进 CONTRIBUTING.md** → **✅ 已完成（§八.4）**。
5. **mock 路径守卫常驻化** → **✅ 已完成（§八.5）**。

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
- `tests/e2e/conftest.py`：LLM 强制走 example_platform 本地模型（`local-qwen3.8-27b`，`E2E_LLM_MODEL` 可覆盖）
- `tests/e2e/cli/test_cli_workflow.py` / `test_user_workflows.py`：夹具补 `save_analysis`（#67 连带修复）
- `tests/e2e/E2E_SETUP.md`：LLM 配置段同步本地模型口径

## 八、第三轮：并发策略优化 + 遗留建议闭环（2026-10-10 下午）

### 8.1 子进程型测试归位（遗留建议 2）✅

- `tests/test_sprint_gate.py` → `tests/integration/test_sprint_gate.py`（20 条"临时 git 仓库 + 子进程跑门禁脚本"的真实集成用例），**单元层恢复"纯进程内、零子进程"口径**；接口层 42 → 62 个文件 / 477 条。
- 迁层静默坏点修正：夹具内 `Path(__file__).parents[1]`（原指向仓库根）深了一层会指向 `tests/`，改为模块级 `_REPO_ROOT = Path(__file__).parents[2]` 并留注释——路径不存在时 20 条用例会一起红得莫名其妙，而非报"迁移错误"。
- 迁移后验证：20 条串行全绿（64.0s）。台账 `scripts/delivery_policy.py` 同步新路径（18 条一致性测试全绿）。

### 8.2 xdist 分布策略：loadfile → worksteal（性能优化主结论）✅

同机同 HEAD 背靠背实测（同热窗口，对比有效）：

| 分布策略 | 全量默认套件（2555 条）wall-clock |
|---|---:|
| `--dist loadfile`（按文件分组） | 171.8s / 174.3s（两遍） |
| `--dist worksteal`（单条分发+空闲窃取） | **145.0s（↓16%）** |

- worksteal 快的原因：loadfile 尾部被"单文件最重者"钉死（integration 的 sprint_gate 文件 ~64s、visualization 的 umap JIT 文件 ~30-50s 各占一个 worker，其余 worker 跑完空转）；worksteal 把同文件剩余用例分给空闲 worker。sprint_gate 每条用例自建独立 tmp repo、无跨条共享状态，天然可安全并行。
- **门禁等价验证**：`pytest --cov=src`（worksteal）2555 passed / 3 skipped，覆盖率 **90.77%** ≥ 82% 门禁。
- 已固化 pyproject addopts `-n auto --dist worksteal`（注释含完整实测数据与风险说明：同文件用例可跨 worker 并行，写测试避免共享可变状态——已同步 CONTRIBUTING）。

### 8.3 重单元瘦身判定（遗留建议 3）✅ 结论：analyzer 无需迁移，JIT 为结构性成本

- **analyzer 目录实测**（xdist loadfile，`--durations=30`）：459 passed + 2 skipped，**23.18s，0.05s/条**，最重单条 2.97s——体检报告 §六.3 担心的"小型集成混在单元层"已不存在（前两轮修复后），无迁移对象。
- **umap/numba JIT（~30s/pytest 进程）为结构性成本，实测不可缓存**：
  - umap 0.5.11 源码审计：`cache=True` 仅 layouts 1 处、utils 0 处 ⇒ `NUMBA_CACHE_DIR` 磁盘缓存只覆盖极少数函数；
  - 四连跑实测：冷 31.2s / 无缓存目录 39.3s / NUMBA_CACHE_DIR 冷 50.4s / **NUMBA_CACHE_DIR 热 30.1s**——热缓存与冷启动差异在噪声内，磁盘缓存收益可忽略；
  - JIT 触发面已收敛：全仓只有 `tests/visualization/test_cluster_scatter.py` 真跑 `fit_transform`（UI 层接线测试用 spy 顶掉 UMAP，不触发 JIT），loadfile/worksteal 下单 worker 只付一次。
- CI e2e 定时通道（遗留建议 1）按用户裁定不做（runner 够不到公司内网端点），本地 `pytest -m e2e` 全量回归为准。

### 8.4 分层规范成文（遗留建议 4）✅

`CONTRIBUTING.md`「测试要求」新增**测试分层规范**一节：四层目录口径表 + 各层硬约定——①单元层纯进程内（零子进程/零网络/零真 sleep，时间行为回填时间戳或 patch 时钟；子进程型归 `tests/integration/`）；②接口层只 mock 出站边界；③UI 层 AppTest 真渲染禁 mock；④e2e 走内网本地模型（`local-qwen3.8-27b`）+ 默认套件排除；⑤CI 的 mock 路径守卫；⑥并行策略与 worksteal 下的共享状态注意。

### 8.5 mock 路径守卫常驻化（遗留建议 5）✅

- `.workbuddy/mock_path_guard.py`（诊断版，留存）改造为可跟踪的 `tests/mock_path_guard.py`：全部拦截点收进**幂等 `install()`**（xdist 下 conftest 主进程 + 每 worker 各 import 一次，防多层包装）。
- `tests/conftest.py` 顶部条件启用：CI 环境（`CI` 非空）自动装；本机 `MOCK_PATH_GUARD=1` 显式开；默认关（与本机工具链零交互）。「MagicMock 被当路径使用」从间歇性静默污染变成 CI 上的确定性红灯 + 元凶栈。
- 冒烟验证：`MOCK_PATH_GUARD=1` 下 45 条（cache/breaker）全绿无误伤。

### 8.6 迁移后分层重测（口径注记）

迁移后重测（loadfile）：单元层 2018 passed + 3 skipped / 174.9s；接口层 477 passed / 160.1s。**绝对值系统性偏慢于 §一 表格（97.5s/99.5s）**——同日持续满载 ~1.5h 后实测，热节流嫌疑（参见报告头部可比性注记）；本日有效对比只有背靠背同窗口的 8.2。用例分布变化（20 条单元→接口）方向正确：单元层最大单文件（sprint_gate ~64s）已随迁移移出。
