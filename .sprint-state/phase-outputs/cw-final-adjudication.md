# Code Walkthrough 最终裁决材料（2026-11-04）

工作树快照：`df12e79` + 未提交的 publish 改造（本文件所述评审均针对**当前工作树**）。
三席模型：architecture=`whalecloud/s-deepseek-v4.1-flash`、technical=`whalecloud/s-glm-5.3-flash`、
feasibility=`whalecloud/g-ling-3.1-flash`（external 通道，`.delphi-config.json` 为事实源）。

## 1. 末轮各材料裁决

| 材料 | 覆盖面 | 架构 | 技术 | 可行性 |
|---|---|---|---|---|
| cw-a-f1 | models/template/audit | APPROVED (r14) | t1/t2 APPROVED | APPROVED (r11) |
| cw-a-f2 | artifact/lock/client 增量/pyproject | APPROVED | t1–t3 APPROVED | **REQUEST_CHANGES (r2)** |
| cw-b | cloud/review_entry 增量/check 脚本 | **REQUEST_CHANGES (r3)** | t1/t3 APPROVED，**t2 RC** | APPROVED (r3) |
| cw-c-f1 | runner 上半 | **REQUEST_CHANGES (r5)** | **t1 RC (r5)**，t2 APPROVED | **REQUEST_CHANGES (r4)** |
| cw-c-f2 | runner 下半 | **REQUEST_CHANGES (r5)** | t1–t3 APPROVED (r5) | **REQUEST_CHANGES (r4)** |

技术席 5 个分片中 4 个 APPROVED；唯 cw-c-f1-t1 的两条 major 均依赖它看不见的下半片
（令牌探测文案、ALLOW 门禁），见 §3。架构/可行性两席每轮都会派生出新的次要意见，已按
"集中修一轮后同文本重跑，仍非全票即交人工裁决"的有界重试规则停止。

## 2. 本轮（最后一轮）真实修复

| 缺陷 | 处置 | 判据 |
|---|---|---|
| `_network_kind` 的 `realpath` 异常返回 None（放行写入） | 改返回 `"unknown"` ⇒ `write_disabled`，符合 REQ-7"查询异常 fail-closed" | `tests/publish/test_runner_gates.py::TestWriteDisabled::test_realpath_failure_is_blocked` |
| `_audit_int` 对 4301 位全零串在 3.12 抛 ValueError、3.10 返回 0（审计形状随版本漂移） | 先去前导零判有效位；全零恒记 0；>4300 有效位归 null | `TestAuditInt`（全零 4301 位 ⇒ 0；4301 位有效数字 ⇒ null；`1_0`/`+5`/全角/小数/负号 ⇒ null） |
| `_run_apply` finally 里 `result is None` 时合成 LOCK_ERROR（异常路径下不可达，且与 REQ-7"未捕获异常 ⇒ http_error"冲突） | 删除该死分支，只保留释放失败告警；终态不再被改写 | `test_release_failure_keeps_lock_inner_terminal_state`、`test_release_failure_after_write_only_warns` |
| `_confirm_state` 的空串归属分散在否定集合里 | 空白串在 `_confirm_state` 内单点判空，集合只留字面否定词（行为不变） | 既有的 isConfirm 否定集合/类型矩阵用例 |
| `_marker_hint` 的冗余 `assert st is not None` | 删除（lstat 成功即返回 stat） | ruff/mypy 全绿 |

验证：`pytest tests/publish` = **375 passed / 2 skipped**；`ruff check`、`ruff format --check`、
`mypy src/` 全绿。

## 3. 阻塞意见与规格/代码对照（逐条可判假）

### cw-b-architecture-r3
- CI-01 `verify_token` 把 ServerError 记 `http_error` —— **规格原文** AC-14："401/连接/超时 ⇒
  token_invalid，**5xx ⇒ http_error**"。
- CI-02 200 + 解析失败建标记 —— AC-17 决策表"建 = …**HTTP 200 无成功码**…"，202 与解析失败
  同属"没有成功业务码"，建标记是表内行为。
- CI-03 `fault-review --apply 123` 归一化 —— REQ-8 原文："其余**把 review 注入到首位**（不插在
  选项后，否则 `--apply 123` / `--user-id 7 123` 会被吞值）"，规格测试清单直接写
  "`--apply 123` ⇒ `review --apply 123`"。实现与规格逐字一致，意见把"首位注入"读反了。

### cw-b-tech-t2
- MC-01 入口点未同步 —— `pyproject.toml` 已是 `src.cli.review_entry:main`，本轮新增
  `tests/publish/test_cli_compat.py::test_console_script_targets_main` 直接锁定；该文件不在 B 材料里。
- MC-02 探测复用 `_read_failure` —— `verify_token` 是独立方法，不经过 `_read_failure`；
  `tests/publish/test_runner_gates.py::TestTokenProbe` 锁"连接/超时 ⇒ token_invalid + 网络文案、
  510 ⇒ http_error"。

### cw-a-f2-feasibility-r2
- FC-01 称 `stale = age >= STALE_SECONDS` 符号反转 —— `age = (now - ts)`，≥1800 秒即陈旧，
  恰好 30 分钟及更久的锁**被判为陈旧**（可人工删除），意见把 age 的方向读反了。
- FC-02 称 `release()/keep()` 不感知 `.uncertain` —— 规格的时序是"标记先建、**建成功则正常释放锁**，
  建失败才 `lock.keep()`"（REQ-5 / AC-17）；标记的阻断职责在标记自身（step 1.5④ 检查），
  不在锁。锁被释放与标记残留并不冲突。
- FC-03/04/05/07/08 属锁文件 fsync/权限、RawResponse repr、流关闭、重试上限：均为此前轮次
  已答复的残余风险或实现细节，本轮未改代码。

### cw-c-f1-architecture-r5
- CI-01 国际读失败 ⇒ SKIP/3 —— AC-19 原文："国际失败（含 401）⇒ 3/inter_unavailable"。
- CI-02 `payload` 为空 dict/None 被当空 —— `PublishCloud.read_domestic` 在 ok=True 时恒返回
  含 `conclusion`/`isConfirm` 两键的 dict，空 payload 与 ok=True 在契约上互斥。
- CI-03 2xx/3xx 文案 —— 文案由 `_write_failure_message` 单点生成；"写入结果未知（HTTP 201）"
  表达的是"结果未知"，不是"错误码"。
- MC-01 `"false"` 字符串归 empty —— AC-13 的否定集合就是 `{n,false,0,no,""}`（规格原文）。
- MC-03 `_read_failure_message` 无条件用令牌文案 —— 读侧只有 HTTP 401 会产出 token_invalid；
  探测期的网络失败走 `TokenCheck.network` + `NETWORK_MESSAGE`，不经过本函数。
- MC-04 旧标记 ts 不刷新 —— 规格对标记的语义是"**只判 lstat 存在**、无自动过期"（AC-17/REQ-5），
  内容不参与判定。

### cw-c-f1-feasibility-r4
- FC-01 isConfirm 原文进 message/审计 —— 规格 AC-13/R6 要求 "已确认 source=… isConfirm=<值>"
  （测试断言 `startswith`）；该值不是结论正文，且渲染层对 CONFIRMED 有 50 码点截断。
- FC-02 国际读失败折叠 —— 同 AC-19。
- FC-03 标记与锁同目录 —— 规格把标记定为 `lock_root/<单号>.uncertain`（step 1.5④），
  改子目录会偏离已批准口径。
- FC-04 可移动盘 (DRIVE_REMOVABLE=1) 被 fail-closed —— 规格要求"卷类型不可判 ⇒ write_disabled"，
  实现选择把 0/1 都按不可判处理，属保守方向，不构成放行风险。

### cw-c-f1-tech-t1-r5
- MC-01 同 cw-c-f1-arch MC-03（跨片误读；探测文案在 f2）。
- MC-02 `_truthy` 用于 `DEVCLOUD_WRITEBACK_ALLOW` —— 写开关判定是
  `environ.get("DEVCLOUD_WRITEBACK_ALLOW") != "1"`（精确 `"1"`）；`_truthy` 只用于
  `CI`/`GITHUB_ACTIONS`。`ALLOW=no` 不会开启写入。

### cw-c-f2-architecture-r5 / feasibility-r4
- MC-01/FC-02 复读 shape 非法记 `READ_FAILED` —— AC-17 决策表把"复读**仍空或读失败**"统一
  建标记，三条固定文案里该条就是"写入结果未知，且复核读失败…"；复读路径不走 step 4/5 的
  AC-13 终态。
- MC-02/03、FC-01 属已答复或跨片误读（`_audit_int` 严格 `^[0-9]+$`、锁释放行为有测试）。

## 4. 结论与建议

代码侧没有发现新的、与已批准规格冲突的未修缺陷；末轮阻塞意见均可在规格原文、代码不变式
或既有测试中找到反证。按有界重试规则，现停止自动循环，交由人工裁决：沿用 DR-012/DR-013
的"记录真实裁决 + 审计化覆盖"方式进入 SHIP，或指定某几条意见要求继续修。

未执行且不得在无授权时执行的动作：真实研发云写入、`git push`、发布分支指针移动。
