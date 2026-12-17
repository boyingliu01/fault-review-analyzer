"""零读者扫描的账本与报告渲染（从 scripts/scan_zero_reader_assets.py 拆出，Gate 4 large-file，2026-12-17）。

两块内聚内容一起搬出：

① 存量账本（`ALLOWLIST` / `KNOWN_DEAD_MODULES` / `_MAX_KNOWN_DEAD_MODULES` 及其
   "只准变短"的处置记录注释）——三张登记表连同写给后来人的证据注释是一个整体；
② 报告渲染（`_section` 分节 + A/B/C 类与陈旧记账四块 + 存量账行 + `_render` /
   `_result_json`）——只消费 `ScanResult`，不碰仓库状态、不读 REPO_ROOT、无缓存。

扫描器本体（判定逻辑）的 import 面保持 stdlib-only 原样；它顶部 re-export 本模块
全部名字，`scanner.ALLOWLIST` / `scanner.KNOWN_DEAD_MODULES` /
`scanner._MAX_KNOWN_DEAD_MODULES` / `s.main([])` 这些既有测试面一行不改。
依赖方向单向（扫描器 → 本模块）：本模块只在 `TYPE_CHECKING` 里引用 `ScanResult`，
没有运行时环。直接 `python scripts/scan_zero_reader_assets.py` 执行时由扫描器
先补仓库根进 sys.path（见其顶部注释）。
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from scripts.scan_zero_reader_assets import ScanResult

# ---------------------------------------------------------------------------
# 逃生门：**只准变短**。每条必须写清"读者在哪里、为什么不看 src/ 调用点"。
#
# 实测：本表当前**为空**，而且应当保持为空——一条 ALLOWLIST 条目等于把"零读者"
# 变成永久豁免，而 A 类模块只有两个合法归宿（删除 / 接线），见下面的处置记录。
# ---------------------------------------------------------------------------
ALLOWLIST: Final[dict[str, str]] = {}

# ---------------------------------------------------------------------------
# 存量清单（A 类）：**baseline，只准变短**。
#
# **2026-10-06 清空**（issue #60）。这里曾有 6 条，逐条归宿如下（判据 = 当场复跑的
# `git grep <module> -- src` 与调用点实测，不是回忆）：
#
#   · `src/utils/atomic_io.py` → **接线**，没有删。它其实一直有 13 处 `scripts/*.py`
#     真实调用（`atomic_write_json(...)`），只是扫描器按口径只认 `src/` 读者，于是
#     被记成"生产零引用"。现补进两处 src 调用点：`src/analyzer/image_evidence.py`
#     的图片证据缓存与 `src/analysis/standards_matcher.py` 的 embedding 缓存——
#     两者都是"已付费结果"，半截 JSON 会让下一次静默重算。
#   · `src/analysis/clustering.py` → **删除**。与在产的 `src/clustering/analyzer.py`
#     是同族重复实现（都产 `ClusterResult`），全仓读者只有 `src/analysis/__init__.py`
#     的 re-export。聚类能力唯一事实源现在是 `src.clustering`。
#   · `src/analysis/explainability.py` → **删除**。616 行 SHAP/plotly 归因，`src/` 内
#     零读者且**没有任何 CLI/API 入口可达**；`shap`/`matplotlib` 本机与 CI 均未安装
#     ⇒ 恒走降级分支。同批删掉只服务于它的 `[explain]` extra 与两条 mypy override
#     （留着就是"为一个不存在的调用点声明依赖"，#44 的路线 1 前提在此已不成立）。
#   · `src/visualization/charts.py` → **删除**。9 个符号零读者；报告侧另有自己在用的
#     chart 数据面（`src/report/generator.py`），同目录的 `cluster_scatter.py` 有 UI
#     读者——两者恰好说明"这条不是被漏接，是没人要"。
#   · `src/security/input_validator.py` → **删除**。`7-10 位数字`/`10-200 字符`两条规则
#     从未对着内部平台真实格式核实过，硬接进配置校验只会造出新的误拒面。
#   · `src/security/token_manager.py` → **删除**。它要"token 创建时间"，而本仓的 token
#     只走 `.env`/环境变量、从不记录落盘时间 ⇒ 没有真实调用方可接。
#
# ⚠️ 本表清空后 `_MAX_KNOWN_DEAD_MODULES = 0`：以后新长大的零读者模块**只能当场处置**，
# 没有"登记一下先放着"这条路了。`tests/test_zero_reader_assets.py` 的等值断言会当场
# 抓住"加了条目却没加额度"与"处置了却没销账"两个方向。
# ---------------------------------------------------------------------------
KNOWN_DEAD_MODULES: Final[dict[str, str]] = {}

# 存量上限：**只减不增**。#60 处置完毕后为 0——新增零读者模块必须当场删或接线。
_MAX_KNOWN_DEAD_MODULES: Final = 0


def _section(title: str, body: list[str]) -> list[str]:
    """一段报告：标题 + 缩进正文；正文为空则整段省略。"""
    return [title, *(f"  {line}" for line in body)] if body else []


def _dead_module_block(result: ScanResult) -> list[str]:
    if not result.dead_modules:
        return []
    body = [f"{f.path}  — {f.detail}" for f in result.dead_modules]
    return _section("== A 类：**新增**零读者模块（判定为红，必须当场处置）==", body)


def _stale_block(result: ScanResult) -> list[str]:
    if not result.stale_known_modules:
        return []
    body = [f"{path}  — 请从清单删除该条目" for path in result.stale_known_modules]
    return _section("== 陈旧记账：已处置但仍登记在 KNOWN_DEAD_MODULES（判定为红）==", body)


def _dead_symbol_block(result: ScanResult) -> list[str]:
    if not result.dead_symbols:
        return []
    title = (
        f"== B 类：模块内零引用公开符号（{len(result.dead_symbols)} 条，仅供人工复查，不判红）=="
    )
    return _section(title, [f"{f.path}::{f.symbol}" for f in result.dead_symbols])


def _orphan_block(result: ScanResult) -> list[str]:
    if not result.orphan_scripts:
        return []
    body = [f"{f.path}  — {f.detail}" for f in result.orphan_scripts]
    return _section("== C 类：零引用根目录脚本（#34；仅报告，由 exclude 锁负责）==", body)


def _ledger_line(result: ScanResult) -> str:
    return (
        f"存量账（KNOWN_DEAD_MODULES）：{len(result.known_dead_modules)} / "
        f"上限 {_MAX_KNOWN_DEAD_MODULES}（只减不增）"
    )


def _render(result: ScanResult) -> str:
    lines = [
        *_dead_module_block(result),
        *_stale_block(result),
        *_dead_symbol_block(result),
        *_orphan_block(result),
        "",
        _ledger_line(result),
    ]
    if not result.dead_modules and not result.stale_known_modules:
        lines.append("✅ 无新增零读者模块，存量账无陈旧条目")
    return "\n".join(lines)


def _result_json(result: ScanResult) -> str:
    """扫描结果的机器可读形态（`--json`）。"""
    payload = {
        "findings": [f.as_dict() for f in result.findings],
        "blocking": [f.as_dict() for f in result.blocking],
        "new_dead_module_count": len(result.dead_modules),
        "dead_symbol_count": len(result.dead_symbols),
        "orphan_root_script_count": len(result.orphan_scripts),
        "known_dead_modules": result.known_dead_modules,
        "known_dead_module_limit": _MAX_KNOWN_DEAD_MODULES,
        "stale_known_modules": result.stale_known_modules,
        "allowlist_size": len(ALLOWLIST),
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)
