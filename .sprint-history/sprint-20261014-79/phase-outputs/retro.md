# Sprint Retro — sprint-20261012-67（#51 + #69）

**日期**: 2026-10-12

## 做得好的

1. **契约先行解锁**：Knife4j JS 渲染页不可直接 fetch → 沿 `v3/api-docs/swagger-config` 挖到完整 OpenAPI 规范（257 paths），契约文件入库 master 后成为 R1/R2 评审与实现的共同事实源。悬空 $ref 问题由 tech 专家 grep 实证揪出（deref depth 独立计数修复），避免了错误契约流入下游。
2. **红测先行纪律**：fixture 红测先行（6 failed/2 passed 全语义红留档 red-evidence.md），转绿后 mock provider 只验通道接线不验语义，测试金字塔没被污染。
3. **走查两轮真拦截**：初轮 1 blocker（第③级无差别探查错误归因）+ 确认轮 2 缺陷（skipped 补痕重复、FULLTEXT/SPATIAL 误归）都是真问题——链完整性回归测试（levels 无重复）把修复锁死，防回潮。

## 坑与改进

1. **本地门禁缓存复用漏网**：pre-commit 对同树重提交复用测试缓存（1 秒过），broad-except 基线/假 pipeline kwarg/secrets baseline 三问题只有 CI 抓到。**本轮 CI 又因账户账单全线未启动**——合并实际凭本地全量验证放行。改进：改门禁敏感面（基线数字、fixture kwarg、指纹文件）时本地强制 `pytest -p no:cacheprovider` 或全量重跑对应文件。
2. **#367 对齐工具对 pytest 命名盲区**：过滤器只认 `*.test.py`，`test_*.py` 全不可见——skip-evidence 通道用了 2 次（本 sprint 上限）。改进建议：给 #367 工具提 issue 支持 pytest 命名（工具在 xp-gate 仓）。
3. **requirements_hash 的 CRLF 坑二次确认**：Node 侧读原始字节 vs Python 文本模式——已固化到 memory，本轮直接绕开。
4. **CI 账单依赖**：GitHub Actions 分钟额度/spending limit 成为发布链路单点。改进：合并前先看 checks 状态是否为"真跑"，2 秒 fail 一律先拉 annotations 看是否基础设施问题。

## 数据

- 提交链 9 个（7dd4d52 → deb08a8），PR #71，release v0.8.0，open issue 清零。
- 测试：新增 10 个测试文件 + 追溯标记；本地全量门禁绿（2555+ 用例口径）。
- R1 三轮 22 gap / R2 三轮 17 issue 全部收敛 APPROVED。
