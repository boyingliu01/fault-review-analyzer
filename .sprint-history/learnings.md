# Learnings — 跨 sprint 教训台账

本文件由 sprint-flow Phase 6 CLOSE 追加。**只写可复用的判据与教训，不写会随提交漂移的计数。**
每条尽量给出"怎么判假"的命令或代码位置，而不是"要注意"。

---

## sprint-20261103-16（`fault-review publish`，2026-11-14）

### L1 前提会过期：执行前重测一次，比事后解释便宜

DR-018 认定"推 master 即 fast-forward"，两天后远端已被另一台机器推进 2 笔，本地变成
2 behind / 10 ahead。**没有机械执行既定 push**，而是先跑只读探针再报告差异、由用户重新裁定。

- 判据：`git fetch origin <branch>` + `git rev-list --left-right --count origin/<b>...<b>`；
  合并前用 `git merge-tree --write-tree --name-only <a> <b>`（只读，rc=0 且无冲突清单才动手）。
- 通用形态：**任何"上次看过是这样"的前提，在不可逆动作前都要重测**（远端指针、锁文件、
  配置取值、门禁实际执行的是哪份副本）。

### L2 merge vs rebase：台账引用 SHA 时，rebase 会毁掉跨机复核能力

本 sprint 有 112 份走查裁决台账与 DR-018~020 引用了 5 个提交号。rebase 会让它们全部指向
不存在的对象。**当记录已入库并引用 SHA 时，整合远端一律 merge。**

### L3 门禁的"关卡编号"不等于"执行顺序"

DR-018 以为推 master 会命中 Gate MW 的 `main_branch_push` 跳过；实测**先被 Gate MS 拦死**
（`githooks/sprint-gate.sh:222` Branch mismatch），根本没走到 MW。

- 判据：读**实际执行的那份钩子**（本机是 `~/.config/xp-gate/hooks/pre-push`）里的调用顺序，
  再读各关卡判据。不要按编号推断。
- 同族既有教训：`core.hooksPath` 死路径 ⇒ 静默零门禁（#53）；全局副本遮蔽仓库副本（#45）。

### L4 "门禁要求的字段没有写入入口"是上游流程空洞，不是让你造假的许可

`isolation.merged` 是 Gate MS 为已合并 sprint 设计的豁免键，但 npm 包 lib 只读不写、
`sprint-init` 只在建 sprint 时写 isolation、集成测试在夹具里直接赋值 ⇒ 真实流程只能手工写，
而 sprint-flow 明令禁止手写 `sprint-state.json`。

正确处置顺序（DR-022）：① 先用 git 判据证明事实成立
（`git merge-base --is-ancestor <sprint-branch> master` → rc=0）② 证明没有 CLI 写入点
（grep 包 lib + `--help`）③ 取得**显式授权** ④ 只写那一个字段 ⑤ 写后校验类型
（Gate MS 对非布尔 fail-closed）。**不要顺手改其他状态字段。**

### L5 证据文件会过期，而引用它的记录不会自动跟着过期

Phase 4/5 曾引用 `spec_hash=8d54cf95f381…` 的对齐 PASS 当本 sprint 证据；现算 hash 是
`11dfcafae5e2…` ⇒ 那份报告描述的**不是当前这份规范**。规格改过而报告未重生成。

- 判据：`python scripts/check_alignment_evidence.py`（它现算 spec hash 并比对）。
- 重生成走门禁自己的 hint：`python scripts/generate_alignment_report.py --spec <当前规格>`。
- **不要改判据、不要跳过**；并且要**公开纠正自己之前的引用**（DR-022 明写"已作废"）。

### L6 性能断言不要用墙钟上限

1 MiB 脱敏原用 **1.0s 墙钟**上限，在 `-n auto --cov` 插桩 + 抢占下假红。改成
**标度比 + 绝对 CPU 上限**双判（10 倍输入 ≤ 20 倍耗时；1 MiB < 5s CPU）后：
正向裸跑/coverage/16 路插桩三种负载都过，反向"故意二次的实现"被两条判据**各自**判红。

- 通用形态：**测复杂度，不是测机器多快**。墙钟阈值锁的是宿主负载，属依赖环境的假门禁。

### L7 依赖宿主布局的测试要自证前提

`test_release_gate.py` 两条用例假设 `tmp_path` 与仓库同卷（本机仓库 D:、TEMP C:）。
修法不是放宽断言，而是**两个锚点同取 `tmp_path`** + 新增"`DEFAULT_LOCK_DIR` 必须是相对路径"
钉住缺省配对由构造同卷。

### L8 密钥扫描白名单要窄到"路径 + 形态"，并且双向锁

只写 `paths` 会整文件豁免（既有实测教训）。正确形态：精确路径 + `regexTarget="secret"` 的
形态正则 + **双向锁**（夹具必须绿、同路径塞真形态高熵密钥必须仍红）。
夹具值在测试里**运行时构造**，避免门禁文件自指变红。

### L9 有界重试：同席同材料重跑会改判，继续循环只扩大噪声

实测 `cw-c-f1-tech-t1` r3/r4 APPROVED → r5 REQUEST_CHANGES；`cw-c-f2-tech-t2` r4 REQUEST_CHANGES
→ r5 APPROVED。**评审不收敛时，集中修一轮后同文本重跑；仍非全票就停下交人工裁决。**
跨轮 verdict 不可拼凑成"全票"。

### L10 拒绝伪造的四次岔路（本 sprint 全部没走）

R1 真实 2/3 → 走审计化 `--skip-evidence`（DR-013）；走查非全票 → **不写**
`.code-walkthrough-result.json`（DR-016/017，因为 schema 根本没有 override 字段，
写进去的每个字段都会与台账矛盾）；Gate MS → 先授权再写一个布尔字段；对齐证据过期 → 重生成。
**"更省事但造假"的岔路每次都会出现，识别它比抵抗它容易。**

### L11 活动状态目录会混入更早 sprint 的产物

实测 `.sprint-state/phase-outputs/phase-6-summary.md` 与 `retro.md` 属上一个 sprint、
`emergent-issues.md` 属更早一个，而顶层 `specification.yaml` 属本 sprint。
**写任何 phase 记录前先读首行的 sprint id**；归档时把陈旧原件单独登记（`ARCHIVE-NOTES.md`）。
对齐命令一律显式 `--spec <本 sprint 的那份>`。

### L12 归档路径的排除面与活动路径不同 ⇒ 敏感件不能照搬

`.sprint-state` 在 `delivery_policy.EXCLUDE_DIRS` 内，**`.sprint-history` 不在**。
把脱敏映射表（真实值 ↔ 占位值对照本体）从前者复制到后者，等于把脱敏密钥放到一条会被
token 改写、且可能随包的路径上。**归档前先查目标路径在不在交付排除面内。**

### L13 返工指标拿不到时，不要为了拿指标而提前关闭 sprint

`xp-gate sprint-status --rework-check` 只统计**已关闭**的 sprint（实测输出
`No closed sprints within 7 days`）。UAT 未做就不能标 completed ⇒ 改用 git 判据自算
（`merge-base` + `rev-list --count` + `grep -cE '^fix(\(.+\))?:'`）并**标注来源与口径**。
另注：conventional commits 的 `fix` 可能修的是**门禁工具**而非功能，报返工率时要区分。

### L14 合并提交不跑 pre-commit，别把全量回归冒充"门禁全绿"

本机钩子目录只有 `pre-commit`/`pre-push`/`post-commit`/`post-merge`，**没有 pre-merge-commit**
⇒ `git merge` 不触发门禁链。合并后的质量证据是**重跑的全量回归**，要如实这么写。
并且：合并前的绿灯不覆盖远端新提交，即使它们对 `src/` 零改动也要重跑。