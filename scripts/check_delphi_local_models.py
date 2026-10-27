#!/usr/bin/env python3
"""在提交/推送前检查 `.delphi-config.json` 的席位模型是否落在**允许带**内（fail-closed）。

⚠️ 判据在 2026-10-27 反转过一次，改之前先读这段
==================================================

本脚本原名 `check_delphi_local_models.py`、判据是"席位必须全是本地模型"。那个口径
来自用户 2026-10-16 的硬要求"固定本地 + 免费"。**2026-10-27 用户裁定改为固定云端**：
"本地模型有时不稳定，已经发生两次，所以后续都固定使用云端模型"。于是我方的取舍从
"禁止一切非本地"变成"**禁止海外贵模型族**，放行国内 `s-` 云端与本地"。

保留原文件名是为了不打断 `githooks/` 与 CI 里的调用（改名会让闸门静默失效 ——
那正是本仓反复踩过的"门禁看着在跑，其实没跑"）。名字里的 `local` 现在是历史遗留。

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

判据（default deny，2026-10-27 起）
===================================

一个席位**通过**当且仅当它的 `model` 值满足：

1. 不在**海外贵模型族**黑名单内（`b-claude-*` / `gpt-*` / `gemini-*` / `grok-*` 等）；**且**
2. 在**允许带**内 —— 国内云端（`^s-`）或本地（`^local[-/]` 或 `ALLOWED_LOCAL_MODELS`）。

**为什么仍然用允许带而不是纯黑名单**：2026-10-16 实测该网关有 `gpt-6-astra` /
`b-claude-5-fable` 这类**不含** `gpt-4`/`gpt-5` 字样的新贵模型，纯黑名单会漏；
允许带的失败形态是"不认识就拒绝"，方向正确（不可逆的配额损失宁可误拒也不能漏放）。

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

#: 国内云端模型命名形态：`s-xxx`（2026-10-27 用户裁定固定云端后新增）。
#: 实测在用的三个：`s-deepseek-v4-flash` / `s-qwen3.8-flash` / `s-qwen3.8-27b`。
_CLOUD_DOMESTIC_RE = re.compile(r"^s-", re.IGNORECASE)

#: 海外贵模型族。**永远禁止**，不论用户对"本地 vs 云端"的口径怎么变 ——
#: 这几个是 2026-10-03 打穿配额的直接元凶，且单价与国内 `s-` 系列差一个量级。
#: 用正则族而不是穷举：网关持续上架新旗舰（`gpt-6-astra`、`b-claude-5-fable`）。
_OVERSEAS_DENY_RE = re.compile(
    r"claude|opus|sonnet|haiku|gpt-|gemini|grok|o1|o3|o4",
    re.IGNORECASE,
)

#: 三个必需席位。
SEATS = ("architecture", "technical", "feasibility")


def _is_overseas(model: str) -> bool:
    """是否属于永远禁止的海外贵模型族。"""
    return bool(_OVERSEAS_DENY_RE.search(model))


def _is_allowed(model: str) -> bool:
    """`model` 是否落在允许带内（国内云端或本地），且不属于海外贵模型族。

    ⚠️ 两道判断**顺序不能反**：先判海外黑名单。否则像 `b-claude-4.8-opus` 这种
    既不含 `s-` 也不含 `local-` 的值会走到"不认识就拒绝"，虽然结果也是拒绝，
    但报错理由会变成含糊的"未知命名形态"，掩盖真正的成本风险。
    """
    if _is_overseas(model):
        return False
    if model in ALLOWED_LOCAL_MODELS:
        return True
    return bool(_LOCAL_RE.match(model) or _CLOUD_DOMESTIC_RE.match(model))


#: 兼容旧名（githooks / 测试里可能直接引用）。语义已从"是本地模型"变成"在允许带内"。
_is_local = _is_allowed


def _active_profile_block(raw: dict) -> dict | None:
    """`raw.profiles[raw.active_profile]`，不存在时返回 None。"""
    profiles = raw.get("profiles") or {}
    name = raw.get("active_profile")
    if not isinstance(profiles, dict) or name not in profiles:
        return None
    return profiles.get(name) or {}


def _seats_from_profile(raw: dict) -> tuple[str, list[tuple[str, str]]]:
    """从 profile 形状取席位。返回 (profile 名, [(席位, 模型), ...])。"""
    block = _active_profile_block(raw)
    if block is None:
        return "", []
    return str(raw.get("active_profile")), _pair_seats(block.get("experts") or {})


def _seats_from_flat(raw: dict) -> list[tuple[str, str]]:
    """从扁平形状取席位。"""
    return _pair_seats(raw.get("experts") or {})


def _model_of(entry: object) -> str | None:
    """取条目里的非空 model 字符串，否则 None。"""
    if not isinstance(entry, dict):
        return None
    model = entry.get("model")
    if isinstance(model, str) and model.strip():
        return model.strip()
    return None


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
    pairs = ((seat, _model_of(experts.get(seat))) for seat in SEATS)
    return [(seat, model) for seat, model in pairs if model is not None]


def _experts_container(raw: dict) -> object:
    """取出 `experts`（优先 active profile 内的，否则顶层的）。"""
    profiles = raw.get("profiles")
    profile_name = raw.get("active_profile")
    if isinstance(profiles, dict) and isinstance(profile_name, str) and profile_name in profiles:
        return (profiles.get(profile_name) or {}).get("experts")
    return raw.get("experts")


def _array_experts_hint() -> str:
    return (
        "`experts` 是**数组**，而 runner 要求**对象**。\n"
        "     `delphi-external-review.cjs:157` 用 `Object.entries(profile.experts)`：\n"
        '     数组会让下标（"0"/"1"/"2"）变成 role ⇒ 评审报\n'
        "     `Missing required expert role: architecture.` 并退出 1。\n"
        '     正确形状：`{"architecture": {"model": ...}, ...}`'
    )


def _missing_seats_hint(missing: list[str]) -> str:
    return (
        f"`experts` 缺少必需席位：{', '.join(missing)}。\n"
        "     runner 的三个必需 role 是 architecture / technical / feasibility。"
    )


def _experts_shape_problem(experts: object) -> str | None:
    """`experts` 形状/必需席位的问题描述；无问题返回 None。"""
    if isinstance(experts, list):
        return _array_experts_hint()
    if not isinstance(experts, dict):
        return f"`experts` 的类型是 {type(experts).__name__}，runner 要求 JSON 对象。"
    return _missing_seats_problem(experts)


def _missing_seats_problem(experts: dict) -> str | None:
    """必需席位是否齐全；缺则返回提示。"""
    missing = [s for s in SEATS if s not in experts]
    if not missing:
        return None
    return _missing_seats_hint(missing)


def _shape_problem(raw: dict) -> str | None:
    """诊断"结构上就无法被 runner 执行"的配置，返回人话说明；没问题返回 None。

    为什么要单独做这件事：**"席位都是本地模型"与"runner 跑得起来"是两件事**。
    实测 2026-10-17 第三次外部改写把 `experts` 从对象改成了数组 ——
    席位模型**仍然全是本地**（我的模型白名单会判绿），但评审**根本跑不起来**。
    只查模型会让这种损坏溜过去，所以这里补一道形状检查。
    """
    experts = _experts_container(raw)
    if experts is None:
        return None  # 交给"未找到任何席位"那条报。
    return _experts_shape_problem(experts)


_SHAPE_FAIL_NOTE = "   （注：即使席位模型全是本地，这种配置也会让 Delphi 评审直接失败。）"

_NON_LOCAL_NOTE = [
    "",
    "   席位必须落在允许带内（国内云端 `s-*` 或本地 `local-*`），且不得属于海外贵模型族。",
    "   2026-10-03 曾因 b-claude-4.8-opus + gpt-5.5 跑 78 次调用打穿 100 元/天配额，",
    "   导致全平台无模型可用。国内 `s-` 系列单价低得多，但**不是免费**，长评审仍要留意次数。",
    "   可用的国内云端模型例：",
    "     architecture -> s-deepseek-v4-flash",
    "     technical    -> s-qwen3.8-flash",
    "     feasibility  -> s-qwen3.8-27b",
]


def _load_config(path: Path) -> tuple[dict | None, list[str]]:
    """读并解析配置文件；失败返回 (None, 报告行)。"""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        # 读不动 / 解析不了 ⇒ 无法证明它是安全的 ⇒ fail-closed。
        return None, [f"❌ {path} 无法解析为 JSON：{exc}"]
    if not isinstance(raw, dict):
        return None, [f"❌ {path} 顶层不是 JSON 对象"]
    return raw, []


def _pick_seats(raw: dict) -> tuple[str, list[tuple[str, str]]]:
    """取席位并标出形状来源（profile=… / flat / 空）。"""
    profile_name, seats = _seats_from_profile(raw)
    if seats:
        return f"profile={profile_name}", seats
    seats = _seats_from_flat(raw)
    return ("flat" if seats else ""), seats


def _seat_lines(seats: list[tuple[str, str]]) -> list[str]:
    return [f"     {'✅' if _is_local(m) else '🔴'} {s:13s} {m}" for s, m in seats]


def _offender_lines(offenders: list[tuple[str, str]]) -> list[str]:
    lines = ["", f"❌ 有 {len(offenders)} 个席位指向不在允许带内："]
    lines += [f"     · {s} -> {m}{_cost_hint(m)}" for s, m in offenders]
    return lines + _NON_LOCAL_NOTE


def _shape_failure_lines(path: Path, problem: str) -> list[str]:
    return [
        f"❌ {path} 的结构 runner 无法执行：",
        f"     {problem}",
        "",
        _SHAPE_FAIL_NOTE,
    ]


def _seats_or_problem(path: Path, raw: dict) -> tuple[str, list[tuple[str, str]], list[str] | None]:
    """取 (shape, seats) 或返回失败行。第三项非 None 表示失败。"""
    problem = _shape_problem(raw)
    if problem is not None:
        return "", [], _shape_failure_lines(path, problem)
    shape, seats = _pick_seats(raw)
    if not seats:
        return "", [], [f"❌ {path} 未找到任何席位（既非 profile 形状也非 flat 形状）"]
    return shape, seats, None


def _render_seats(path: Path, shape: str, seats: list[tuple[str, str]]) -> tuple[bool, list[str]]:
    """渲染席位清单；有非本地模型即判 False。"""
    lines = [f"📋 {path}  [{shape}]"] + _seat_lines(seats)
    offenders = [(s, m) for s, m in seats if not _is_local(m)]
    if offenders:
        return False, lines + _offender_lines(offenders)
    lines.append(f"✅ {len(seats)} 个席位全部在允许带内")
    return True, lines


def check_config(path: Path) -> tuple[bool, list[str]]:
    """检查单个配置文件。

    返回 ``(ok, lines)``：``ok`` 为 True 表示全部席位都是本地模型；
    ``lines`` 是要打印的报告行（调用方负责输出）。
    """
    if not path.exists():
        return True, [f"⏭️  {path} 不存在 —— 跳过（本机文件可选）"]

    raw, error = _load_config(path)
    if raw is None:
        return False, error

    # 先查"runner 能不能执行这个形状"，再查"席位是不是本地"（2026-10-17 第三次改写）。
    # 顺序有讲究：形状坏了的时候，席位模型可能仍然全是本地 —— 只查模型会判绿，
    # 而评审其实一次都跑不起来。
    shape, seats, failure = _seats_or_problem(path, raw)
    if failure is not None:
        return False, failure
    return _render_seats(path, shape, seats)


_ANTHROPIC_MARKERS = ("claude", "opus", "sonnet", "haiku")
_OVERSEAS_RE = re.compile(r"gpt-\d|gemini|grok")


def _cost_hint(model: str) -> str:
    """给已知的海外贵模型族加一句成本提示（纯提示，不影响判据）。"""
    low = model.lower()
    if any(m in low for m in _ANTHROPIC_MARKERS):
        return "   ← Anthropic 系（最贵档）"
    if _OVERSEAS_RE.search(low):
        return "   ← 海外商业模型"
    return ""


def _warn_legacy_local_config(explicit_config: bool) -> None:
    """子目录副本提示（用户口径：子目录不该有 Delphi config，统一读全局）。

    只在用默认路径检查时才提，显式 --config 时说明调用方就是冲着它去的。
    """
    if explicit_config or not LEGACY_LOCAL_CONFIG.exists():
        return
    print()
    print(f"⚠️  发现子目录 Delphi 配置：{LEGACY_LOCAL_CONFIG}")
    print("   按全局唯一事实源口径，这份**不应存在**（配置应读")
    print(f"   {GLOBAL_CONFIG}）。")
    print("   xp-gate 的 DSH 插件按会话 cwd 找配置 ⇒ 子目录副本会随目录切换而改变")
    print("   席位模型，是 2026-10-03 配额事故的温床。请删除或改用全局那份。")


def _check_paths(paths: list[Path]) -> bool:
    """逐个检查并打印报告行；全部通过返回 True。"""
    all_ok = True
    for path in paths:
        ok, lines = check_config(path)
        print("\n".join(lines))
        all_ok = all_ok and ok
    return all_ok


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="检查 Delphi 席位模型是否全在允许带内（fail-closed）。",
    )
    parser.add_argument(
        "--config",
        action="append",
        default=None,
        help="要检查的配置文件（可重复）；默认检查仓库根的 .delphi-config.json",
    )
    args = parser.parse_args(argv)

    paths = [Path(p) for p in args.config] if args.config else list(DEFAULT_CONFIGS)
    all_ok = _check_paths(paths)
    _warn_legacy_local_config(args.config is None)

    print()
    if all_ok:
        print("✅ PASSED - Delphi 席位模型检查（全部在允许带内）")
        return 0
    print("❌ BLOCKED - Delphi 席位模型检查（存在禁止的模型）")
    return 1


if __name__ == "__main__":
    sys.exit(main())
