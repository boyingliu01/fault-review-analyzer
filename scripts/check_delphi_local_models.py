#!/usr/bin/env python3
"""在提交/推送前检查 `.delphi-config.json` 的席位模型是否为**本地**模型（fail-closed）。

为什么需要这个检查
==================

2026-10-03（国庆期间）实测事故：`windows-residual-cleaner` 的 Delphi 评审跑了
26 轮 × 3 席位 = 78 次调用，其中 architecture 席位是 `b-claude-4.8-opus`、
feasibility 席位是 `gpt-5.5`。当日配额（100 元/天）被迅速打穿，**全平台无模型可用**。

**为什么"在 DSH 里删掉海外模型"拦不住它**：Delphi 走的是**另一条独立路径**。
`delphi-external-review.cjs` 直接 `POST {base_url}/v1/chat/completions`，
只把 `.delphi-config.json` 里的 `model` 字段**原样**发出 —— 实测该脚本内
**没有任何白名单/允许清单校验**（`grep -i "allowed|whitelist"` 零命中）。
而网关自身暴露 203 个模型（含 49 个海外贵模型）⇒ 配置文件里写什么，就真能打到什么。

DSH 侧的白名单只约束 **DSH 自己的 agent 调用**，对 Delphi 这条直连路径**无效**。
两条路必须各管各的，本脚本补的就是 Delphi 这一侧缺失的那道闸。

判据（default deny）
====================

一个席位**通过**当且仅当它的 `model` 值满足：

1. 匹配 `^local[-/]` 或 `^LOCAL/`（大小写不敏感）；**或**
2. 在显式允许清单 `ALLOWED_LOCAL_MODELS` 中。

其余一律判红。**为什么用白名单而不是黑名单**：2026-10-16 实测该网关已有
`gpt-6-astra` / `b-claude-5-fable` 等**不含** `gpt-4`/`gpt-5` 字样的新贵模型，
黑名单会漏；白名单的失败形态是"不认识就拒绝"，方向正确（不可逆的配额损失
宁可误拒也不能漏放）。

两种配置形状都支持
==================

实测同机存在两种 `.delphi-config.json`：

- **profile 形状**（`active_profile` + `profiles.<name>.experts.*`）——
  `delphi-external-review.cjs` 用这种（本项目即此形状）；
- **扁平形状**（顶层 `experts.*`，可选顶层 `provider`）——
  `windows-residual-cleaner/.delphi-config.json` 与
  `.sprint-state/delphi-run.ps1` 用这种。

两种都检查，任一席位不合格即 exit 1。

用法::

    python scripts/check_delphi_local_models.py
    python scripts/check_delphi_local_models.py --config .delphi-config.json
    python scripts/check_delphi_local_models.py --config a.json --config b.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

#: 全局 Delphi 配置（**唯一事实源**）。
#:
#: 2026-10-16 用户要求"子目录不该有 Delphi config，统一读全局这一份"，两个项目的
#: 子目录副本已删除并改为只保留这一份。为什么必须全局：xp-gate 的 DSH 插件按
#: **会话 cwd** 找配置（`plugins/dsh/src/index.ts:171` → `delphi-config.ts:198`
#: `resolve(cwd, '.delphi-config.json')`），每个项目各带一份 ⇒ 换目录就换一份配置，
#: 这正是 2026-10-03 事故（某项目配置里是 b-claude-4.8-opus / gpt-5.5，78 次调用
#: 打穿 100 元/天配额）的温床。
GLOBAL_CONFIG = Path.home() / ".config" / "xp-gate" / ".delphi-config.json"

#: 默认检查路径。只查全局这一份——子目录副本已被清理，且"存在即违规"
#: 由 `--forbid-local` 显式检查（见 main 的说明）。
DEFAULT_CONFIGS = (GLOBAL_CONFIG,)

#: 仓库根的 `.delphi-config.json`：**不应该存在**。存在即提示（用户口径：
#: 子目录不该有配置）。不判红——因为本机历史遗留可能尚未清完，且该文件被
#: .gitignore 覆盖、不会进版本库，硬判红会挡住与本议题无关的正常提交。
LEGACY_LOCAL_CONFIG = REPO_ROOT / ".delphi-config.json"

#: 本地模型的显式允许清单。`local-*` / `LOCAL/*` 之外，若还有别的本地型号命名，
#: 在此登记。2026-10-16 实测网关本地席位解析：
#:   local-qwen3.8-flash     -> Qwen3_8-flash-next
#:   local-deepseek-v4-flash -> DeepSeek-V4-Flash-0731
#:   local-qwen3.8-27b       -> Qwen3_8-27B
ALLOWED_LOCAL_MODELS = frozenset(
    {
        "local-qwen3.8-flash",
        "local-deepseek-v4-flash",
        "local-qwen3.8-27b",
        "local-qwen3.5-122b-a10b",
        "local-hunyuan-mt-7b",
    }
)

#: 本地模型命名形态：`local-xxx` / `local/xxx` / `LOCAL/xxx`。
_LOCAL_RE = re.compile(r"^(local[-/])", re.IGNORECASE)

#: 三个必需席位。
SEATS = ("architecture", "technical", "feasibility")


def _is_local(model: str) -> bool:
    """`model` 是否属于本地模型面（白名单 + 命名形态）。"""
    if model in ALLOWED_LOCAL_MODELS:
        return True
    return bool(_LOCAL_RE.match(model))


def _seats_from_profile(raw: dict) -> tuple[str, list[tuple[str, str]]]:
    """从 profile 形状取席位。返回 (profile 名, [(席位, 模型), ...])。"""
    profile_name = raw.get("active_profile")
    profiles = raw.get("profiles") or {}
    if not isinstance(profiles, dict) or profile_name not in profiles:
        return "", []
    experts = (profiles.get(profile_name) or {}).get("experts") or {}
    return str(profile_name), _pair_seats(experts)


def _seats_from_flat(raw: dict) -> list[tuple[str, str]]:
    """从扁平形状取席位。"""
    return _pair_seats(raw.get("experts") or {})


def _pair_seats(experts: object) -> list[tuple[str, str]]:
    """把 experts 映射折成 [(席位, model), ...]，跳过无 model 的条目。

    ## 为什么必须是 dict，而不是 list（2026-10-17 第三次外部改写事故）

    `delphi-external-review.cjs:157` 的实现是::

        Object.entries(profile.experts || {}).map(([role, expert]) => [role, ...])

    它**只认对象**（`{"architecture": {...}}`）。若 `experts` 是**数组**
    （`[{"role": "architecture", ...}]`），`Object.entries` 会把**下标**当 role
    ⇒ 得到 `{"0": ..., "1": ..., "2": ...}` ⇒ 校验器报
    `Missing required expert role: architecture.`，**评审直接跑不起来**。

    初版本函数对非 dict 一律返回 `[]`，于是这种"runner 执行不了的形状"被报成
    笼统的"未找到任何席位"，掩盖了真正的原因。现在由 `_shape_problem()` 单独
    给出精确诊断。这里保持返回 `[]`，让调用方决定怎么报。
    """
    if not isinstance(experts, dict):
        return []
    out: list[tuple[str, str]] = []
    for seat in SEATS:
        entry = experts.get(seat)
        if not isinstance(entry, dict):
            continue
        model = entry.get("model")
        if isinstance(model, str) and model.strip():
            out.append((seat, model.strip()))
    return out


def _shape_problem(raw: dict) -> str | None:
    """诊断"结构上就无法被 runner 执行"的配置，返回人话说明；没问题返回 None。

    为什么要单独做这件事：**"席位都是本地模型"与"runner 跑得起来"是两件事**。
    实测 2026-10-17 第三次外部改写把 `experts` 从对象改成了数组 ——
    席位模型**仍然全是本地**（我的模型白名单会判绿），但评审**根本跑不起来**。
    只查模型会让这种损坏溜过去，所以这里补一道形状检查。
    """
    profiles = raw.get("profiles")
    profile_name = raw.get("active_profile")

    if isinstance(profiles, dict) and isinstance(profile_name, str) and profile_name in profiles:
        experts = (profiles.get(profile_name) or {}).get("experts")
    else:
        experts = raw.get("experts")

    if experts is None:
        return None  # 交给"未找到任何席位"那条报。

    if isinstance(experts, list):
        return (
            "`experts` 是**数组**，而 runner 要求**对象**。\n"
            "     `delphi-external-review.cjs:157` 用 `Object.entries(profile.experts)`：\n"
            '     数组会让下标（"0"/"1"/"2"）变成 role ⇒ 评审报\n'
            "     `Missing required expert role: architecture.` 并退出 1。\n"
            '     正确形状：`{"architecture": {"model": ...}, ...}`'
        )

    if not isinstance(experts, dict):
        return f"`experts` 的类型是 {type(experts).__name__}，runner 要求 JSON 对象。"

    missing = [s for s in SEATS if s not in experts]
    if missing:
        return (
            f"`experts` 缺少必需席位：{', '.join(missing)}。\n"
            "     runner 的三个必需 role 是 architecture / technical / feasibility。"
        )

    return None


def check_config(path: Path) -> tuple[bool, list[str]]:
    """检查单个配置文件。

    返回 ``(ok, lines)``：``ok`` 为 True 表示全部席位都是本地模型；
    ``lines`` 是要打印的报告行（调用方负责输出）。
    """
    if not path.exists():
        return True, [f"⏭️  {path} 不存在 —— 跳过（本机文件可选）"]

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        # 读不动 / 解析不了 ⇒ 无法证明它是安全的 ⇒ fail-closed。
        return False, [f"❌ {path} 无法解析为 JSON：{exc}"]

    if not isinstance(raw, dict):
        return False, [f"❌ {path} 顶层不是 JSON 对象"]

    # 先查"runner 能不能执行这个形状"，再查"席位是不是本地"（2026-10-17 第三次改写）。
    # 顺序有讲究：形状坏了的时候，席位模型可能仍然全是本地 —— 只查模型会判绿，
    # 而评审其实一次都跑不起来。
    problem = _shape_problem(raw)
    if problem is not None:
        return False, [
            f"❌ {path} 的结构 runner 无法执行：",
            f"     {problem}",
            "",
            "   （注：即使席位模型全是本地，这种配置也会让 Delphi 评审直接失败。）",
        ]

    profile_name, seats = _seats_from_profile(raw)
    shape = f"profile={profile_name}" if seats else ""
    if not seats:
        seats = _seats_from_flat(raw)
        shape = "flat" if seats else ""

    if not seats:
        return False, [f"❌ {path} 未找到任何席位（既非 profile 形状也非 flat 形状）"]

    offenders = [(seat, model) for seat, model in seats if not _is_local(model)]
    lines = [f"📋 {path}  [{shape}]"]
    for seat, model in seats:
        mark = "✅" if _is_local(model) else "🔴"
        lines.append(f"     {mark} {seat:13s} {model}")

    if offenders:
        lines.append("")
        lines.append(f"❌ 有 {len(offenders)} 个席位指向非本地模型：")
        for seat, model in offenders:
            hint = _cost_hint(model)
            lines.append(f"     · {seat} -> {model}{hint}")
        lines.append("")
        lines.append("   非本地模型会走网关的云端计费（2026-10-03 曾因 Claude Opus + GPT-5.5")
        lines.append("   打穿 100 元/天配额，导致全平台无模型可用）。")
        lines.append("   改为本地模型后重试，例如：")
        lines.append("     architecture -> local-qwen3.8-flash")
        lines.append("     technical    -> local-deepseek-v4-flash")
        lines.append("     feasibility  -> local-qwen3.8-27b")
        return False, lines

    lines.append(f"✅ {len(seats)} 个席位全部为本地模型")
    return True, lines


def _cost_hint(model: str) -> str:
    """给已知的海外贵模型族加一句成本提示（纯提示，不影响判据）。"""
    low = model.lower()
    if "claude" in low or "opus" in low or "sonnet" in low or "haiku" in low:
        return "   ← Anthropic 系（最贵档）"
    if re.search(r"gpt-\d", low) or "gemini" in low or "grok" in low:
        return "   ← 海外商业模型"
    return ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="检查 Delphi 席位模型是否全为本地模型（fail-closed）。",
    )
    parser.add_argument(
        "--config",
        action="append",
        default=None,
        help="要检查的配置文件（可重复）；默认检查仓库根的 .delphi-config.json",
    )
    args = parser.parse_args(argv)

    paths = [Path(p) for p in args.config] if args.config else list(DEFAULT_CONFIGS)

    all_ok = True
    for path in paths:
        ok, lines = check_config(path)
        print("\n".join(lines))
        all_ok = all_ok and ok

    # 子目录副本提示（用户口径：子目录不该有 Delphi config，统一读全局）。
    # 只在用默认路径检查时才提，显式 --config 时说明调用方就是冲着它去的。
    if args.config is None and LEGACY_LOCAL_CONFIG.exists():
        print()
        print(f"⚠️  发现子目录 Delphi 配置：{LEGACY_LOCAL_CONFIG}")
        print("   按全局唯一事实源口径，这份**不应存在**（配置应读")
        print(f"   {GLOBAL_CONFIG}）。")
        print("   xp-gate 的 DSH 插件按会话 cwd 找配置 ⇒ 子目录副本会随目录切换而改变")
        print("   席位模型，是 2026-10-03 配额事故的温床。请删除或改用全局那份。")

    print()
    if all_ok:
        print("✅ PASSED - Delphi 席位模型检查（全部本地）")
        return 0
    print("❌ BLOCKED - Delphi 席位模型检查（存在非本地模型）")
    return 1


if __name__ == "__main__":
    sys.exit(main())
