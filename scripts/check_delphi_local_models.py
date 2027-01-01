#!/usr/bin/env python3
"""在提交/推送前检查 Delphi 席位模型（fail-closed）。

**2027-01-01 起：仓库根 `.delphi-config.json` 仍是本项目的事实源，三席必须精确等于
用户当日确认的 tokensaver 网关模型**（architecture=deepseek-v4.1-flash /
technical=hy4-flash / security=qwen3.8-flash）；只查"在允许带内"挡不住换回别的型号。
此前 2026-11-04 的 whalecloud 三席（s-deepseek-v4.1-flash / s-glm-5.3-flash /
s-qwen3.8-flash）因 s-qwen3.8-flash 的 token-plan 配额耗尽而废止（历史保留在下方）。
注：xp-gate 0.41.163 起第三席 role 名为 `security`（此前为 `feasibility`）。
2026-11-02 的本地三席口径（local-qwen3.8-flash / local-deepseek-v4-flash /
local-qwen3.8-27b）因本地算力不稳定已废止，历史保留在下方。

⚠️ 判据在 2026-10-27 反转过一次，改之前先读这段
==================================================

本脚本原名 `check_delphi_local_models.py`、判据是"席位必须全是本地模型"。那个口径
来自用户 2026-10-16 的硬要求"固定本地 + 免费"。**2026-10-27 用户裁定改为固定云端**：
"本地模型有时不稳定，已经发生两次，所以后续都固定使用云端模型"。于是我方的取舍从
"禁止一切非本地"变成"**禁止海外贵模型族**，放行国内 `s-` 云端与本地"。

**2026-11-04 用户再次裁定**：内部本地算力经常调整、本地模型不稳定，改用 example_platform
云端三席（`s-deepseek-v4.1-flash` / `s-glm-5.3-flash` / `s-qwen3.8-flash`）；该口径已于
2027-01-01 切换到 tokensaver 三席（`deepseek-v4.1-flash` / `hy4-flash` / `qwen3.8-flash`）。
项目根这份配置仍由本脚本逐席精确校验。以下是 2026-11-02 的本地口径原文，保留作历史：

**2026-11-02 用户再次明确**：开发环境要"固定使用这三个本地模型"，并吐槽
"config 在 code 里面总是不能正常使用"。因此：
- 仓库根的配置文件**纳入版本库**、成为项目事实源（过去它被 .gitignore 覆盖，
  只能靠机器级 `~/.config/xp-gate/.delphi-config.json`，换机/被别人改写就漂移）；
- 对本项目这份配置做**席位逐一精确相等**校验（不是"在允许带内"就算过）；
- 允许带仍保留，作为 `--config` 检查其他配置时的安全下界（海外族永远拒绝）。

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
2. 在**允许带**内 —— tokensaver 固定三席（`ALLOWED_GATEWAY_MODELS` 显式条目）、
   国内云端（`^s-`）或本地（`^local[-/]` 或 `ALLOWED_LOCAL_MODELS` 的显式条目）。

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

    python scripts/check_delphi_local_models.py            # 项目配置 + native 通道守卫
    python scripts/check_delphi_local_models.py --fix      # 固化机器级 channels=external
    python scripts/check_delphi_local_models.py --config .delphi-config.json
    python scripts/check_delphi_local_models.py --config a.json --config b.json

native 通道守卫（2026-11-02，xp-gate #711）
==========================================

"机器级 `channels: ["external"]`" 只是**偏好**，不是物理关闭：实测
`xp-gate delphi-setup --model` 不读它、会无条件把三个 native agent 写回
（上游 #711 第 1 条），而 `doctor` 在 external-only 下只打 SKIP、看不见这些
残留文件（第 2 条）。本仓库的硬约束是三席真实互异，因此只要用户级或项目级
`delphi-*.md` 存在就判红 —— 那是"升级后跑一次修复命令就复发"的唯一入口。

没有 agent 文件时不判红（native 物理不可派发），只提示偏好尚未固化：CI 上
没有机器级配置，判红会让 CI 恒红。`--fix` 只写机器级配置，不删除用户文件。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# Windows 中文环境的默认 stdio 编码是 cp936；本脚本会打印 ✅/❌/emoji，
# 不切 UTF-8 会在打印处 UnicodeEncodeError（与用哪个 shell 无关）。
for _std_stream in (sys.stdout, sys.stderr):
    _reconfigure = getattr(_std_stream, "reconfigure", None)
    if _reconfigure is not None:
        _reconfigure(encoding="utf-8", errors="replace")

REPO_ROOT = Path(__file__).resolve().parent.parent

#: 本项目固定席位。**2027-01-01 用户确认改用 tokensaver 网关三席**（whalecloud
#: s-qwen3.8-flash 配额耗尽）；顺序/型号即事实源，改动需用户确认。
REQUIRED_SEAT_MODELS: dict[str, str] = {
    "architecture": "deepseek-v4.1-flash",
    "technical": "hy4-flash",
    "security": "qwen3.8-flash",
}

#: 项目级配置：**纳入版本库**的唯一事实源。
#:
#: 过去这里是"不应该存在"的 `LEGACY_LOCAL_CONFIG`，理由是 2026-10-16 用户要求
#: "子目录不该有 Delphi config，统一读全局"。实测后果是配置只能靠机器级文件，
#: 换机或被外部进程改写就静默漂移（2026-10-03 的配额事故、2026-10-17 的数组形状
#: 事故都发生在那份全局文件上）。2026-11-02 用户要求"在开发环境里固定这三个本地
#: 模型"，因此项目根这份配置重新入库，并由本脚本逐席精确校验。
PROJECT_CONFIG = REPO_ROOT / ".delphi-config.json"

#: 机器级配置。仅作为**安全网**检查（存在且含海外贵模型即判红）；席位以项目
#: 配置为准，避免"本机全局被改写 ⇒ 本仓库评审换模型"。
GLOBAL_CONFIG = Path.home() / ".config" / "xp-gate" / ".delphi-config.json"

#: 默认只检查项目配置。项目配置缺失即判红（"固定"不能靠"不存在就跳过"）。
DEFAULT_CONFIGS = (PROJECT_CONFIG,)

#: Qoder native Delphi agent 的落点（用户级 + 项目级）。只要有一个存活，native 通道
#: 就能被派发；而 Qoder 的 subagent 派发会丢弃 model 绑定（xp-gate #646 实测），
#: 三席会跑成同一个会话模型，评审结果不构成多模型交叉验证。
NATIVE_AGENT_DIRS = (Path.home() / ".qoder" / "agents", REPO_ROOT / ".qoder" / "agents")

#: tokensaver 固定三席的显式允许清单。它们的模型 ID 没有 `s-` / `local-` 前缀，
#: 但由用户 2027-01-01 明确选定，故逐条登记、不放行其它裸名；仍受海外黑名单约束。
ALLOWED_GATEWAY_MODELS = frozenset(
    {
        "deepseek-v4.1-flash",
        "hy4-flash",
        "qwen3.8-flash",
    }
)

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
        # 2026-11-04 用户指定的可行性席：网关目录实测存在且回显同名；
        # 前缀 `g-` 不在通配允许带内，故按显式条目放行。
        "s-qwen3.8-flash",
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
SEATS = ("architecture", "technical", "security")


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
    if model in ALLOWED_LOCAL_MODELS or model in ALLOWED_GATEWAY_MODELS:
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
        "     runner 的三个必需 role 是 architecture / technical / security。"
        "     （xp-gate 0.41.163 起第三席 role 由 feasibility 更名为 security）"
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
    "   席位必须落在允许带内（tokensaver 固定三席 / 国内云端 `s-*` / 本地 `local-*`），",
    "   且不得属于海外贵模型族。",
    "   2026-10-03 曾因 b-claude-4.8-opus + gpt-5.5 跑 78 次调用打穿 100 元/天配额，",
    "   导致全平台无模型可用。国内云端与 tokensaver 仍有用量限制，长评审请留意次数。",
    "   当前固定三席：",
    "     architecture -> deepseek-v4.1-flash",
    "     technical    -> hy4-flash",
    "     security     -> qwen3.8-flash",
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


def _exact_mismatch_lines(mismatches: list[tuple[str, str, str]]) -> list[str]:
    """项目配置与固定席位不一致的失败行。"""
    lines = ["", f"❌ 有 {len(mismatches)} 个席位与项目固定值不一致："]
    lines += [
        f"     · {seat}: 配置 {model} ≠ 要求 {required}" for seat, model, required in mismatches
    ]
    lines += [
        "",
        "   本项目要求三席固定为以下模型（2027-01-01 用户指定）：",
        *[f"     {seat:13s} {model}" for seat, model in REQUIRED_SEAT_MODELS.items()],
        "   Qoder 原生 subagent 派发会丢弃 model 绑定；只有 external 通道能把这三席真正发出去。",
    ]
    return lines


def _offenders(seats: list[tuple[str, str]]) -> list[tuple[str, str]]:
    return [(s, m) for s, m in seats if not _is_local(m)]


def _exact_mismatches(seats: list[tuple[str, str]]) -> list[tuple[str, str, str]]:
    return [
        (seat, model, REQUIRED_SEAT_MODELS[seat])
        for seat, model in seats
        if REQUIRED_SEAT_MODELS.get(seat) != model
    ]


def _render_exact(lines: list[str], seats: list[tuple[str, str]]) -> tuple[bool, list[str]]:
    """项目配置的逐席精确判据（调用方已确认没有禁止模型）。"""
    mismatches = _exact_mismatches(seats)
    if mismatches:
        return False, lines + _exact_mismatch_lines(mismatches)
    lines.append(f"✅ {len(seats)} 个席位与项目固定值逐一相等（2027-01-01 指定）")
    return True, lines


def _render_seats(
    path: Path, shape: str, seats: list[tuple[str, str]], *, require_exact: bool = False
) -> tuple[bool, list[str]]:
    """渲染席位清单；有禁止模型（或要求精确相等时型号不符）即判 False。"""
    lines = [f"📋 {path}  [{shape}]"] + _seat_lines(seats)
    offenders = _offenders(seats)
    if offenders:
        return False, lines + _offender_lines(offenders)
    if require_exact:
        return _render_exact(lines, seats)
    lines.append(f"✅ {len(seats)} 个席位全部在允许带内")
    return True, lines


def check_config(path: Path, *, require_exact: bool = False) -> tuple[bool, list[str]]:
    """检查单个配置文件。

    ``require_exact=True`` 时（用于仓库根的项目配置）还要求每个席位的 model
    与 :data:`REQUIRED_SEAT_MODELS` **逐一相等**；默认只要求落在允许带内。

    返回 ``(ok, lines)``；``lines`` 是要打印的报告行（调用方负责输出）。
    文件不存在返回 True（供可选的机器级配置复用）；项目配置的"必须存在"
    由 :func:`main` 单独判红。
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
    return _render_seats(path, shape, seats, require_exact=require_exact)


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


def _seat_map(path: Path) -> dict[str, str] | None:
    """取席位的 {seat: model}；读不动返回 None。"""
    raw, _ = _load_config(path)
    if raw is None:
        return None
    return dict(_pick_seats(raw)[1])


def _global_drift() -> tuple[dict[str, str], dict[str, str]] | None:
    """(项目席位, 全局席位)，两者一致或读不到时返回 None。"""
    project_seats = _seat_map(PROJECT_CONFIG)
    global_seats = _seat_map(GLOBAL_CONFIG)
    if project_seats is None or global_seats is None or project_seats == global_seats:
        return None
    return project_seats, global_seats


def _warn_global_drift() -> None:
    """机器级配置与本项目固定值不一致时提示（不判红；本仓库以项目配置为准）。"""
    drift = _global_drift()
    if drift is None:
        return
    project_seats, global_seats = drift
    print()
    print(f"⚠️  机器级配置与项目固定值不同：{GLOBAL_CONFIG}")
    print(f"   项目：{project_seats}")
    print(f"   全局：{global_seats}")
    print("   本仓库的 external 评审读项目配置，不会用到全局这份；")
    print("   但 Qoder native 与其他目录仍可能读它，建议同步为项目配置。")


def _check_paths(paths: list[Path], *, require_exact: bool = False) -> bool:
    """逐个检查并打印报告行；全部通过返回 True。"""
    all_ok = True
    for path in paths:
        ok, lines = check_config(path, require_exact=require_exact)
        print("\n".join(lines))
        all_ok = all_ok and ok
    return all_ok


def _is_channel_only(raw: dict) -> bool:
    """只声明通道偏好、不含席位面的机器级配置（xp-gate 文档给出的合法形态）。"""
    return "channels" in raw and "experts" not in raw and "profiles" not in raw


def _check_global_safety_net() -> bool:
    """机器级配置只做安全网：存在时不得含海外贵模型/坏形状。

    允许"只写 channels"的形态：那是 xp-gate 文档里的通道偏好文件，
    不含席位（本项目席位由仓库根配置决定）。
    """
    if not GLOBAL_CONFIG.exists():
        return True
    raw, error = _load_config(GLOBAL_CONFIG)
    if raw is None:
        print("\n".join(error))
        return False
    if _is_channel_only(raw):
        print(f"📋 {GLOBAL_CONFIG}  [channel-only]")
        print("✅ 只声明通道偏好、无席位（席位以项目配置为准）")
        return True
    ok, lines = check_config(GLOBAL_CONFIG)
    print("\n".join(lines))
    if ok:
        print("   （安全网：本仓库的 external 评审以项目配置为准，全局这份不覆盖它。）")
    return ok


def _missing_project_lines() -> list[str]:
    return [
        f"❌ 缺少项目级 Delphi 配置：{PROJECT_CONFIG}",
        "",
        "   本项目要求三席固定为以下模型（2027-01-01 用户指定）：",
        *[f"     {seat:13s} {model}" for seat, model in REQUIRED_SEAT_MODELS.items()],
        "",
        "   配置文件必须纳入版本库；缺失时评审无法保证实际执行的模型。",
    ]


def _native_agent_files() -> list[Path]:
    """会让 native 通道可被派发的 agent 文件（用户级 + 项目级）。"""
    return [
        directory / f"delphi-{seat}.md"
        for directory in NATIVE_AGENT_DIRS
        for seat in REQUIRED_SEAT_MODELS
        if (directory / f"delphi-{seat}.md").is_file()
    ]


def _machine_channel_list() -> list[str] | None:
    """机器级配置里的 channels；文件缺失或没写该字段返回 None。"""
    raw, _ = _load_config(GLOBAL_CONFIG)
    if raw is None:
        return None
    values = raw.get("channels")
    if not isinstance(values, list):
        return None
    return [value for value in values if isinstance(value, str)]


def _external_only_configured(channels: list[str] | None) -> bool:
    if channels is None:
        return False
    return "external" in channels and "native" not in channels


def _native_channel_problem_lines(channels: list[str] | None, agents: list[Path]) -> list[str]:
    lines = ["", "❌ native Delphi 通道没有被真正关闭："]
    lines += [f"     · agent 文件仍在：{agent}" for agent in agents]
    if not _external_only_configured(channels):
        shown = "未配置" if channels is None else ", ".join(channels)
        lines.append(f'     · 机器级 channels = {shown}（需要且仅需要 "external"）')
    lines += [
        "",
        "   为什么判红：Qoder 原生 subagent 派发会丢弃 model 绑定，",
        "   三席会跑成同一个会话模型 —— 评审不构成多模型交叉验证。",
        "   修复：python scripts/check_delphi_local_models.py --fix",
        "         xp-gate delphi-setup --uninstall",
        "   （--fix 只改机器级配置；agent 文件由 xp-gate 的官方命令移除。）",
    ]
    return lines


#: 没有 agent 文件时 native 物理不可派发，但偏好未固化 ⇒ 下次 init 会装回来。
_NATIVE_ABSENT_NOTE = [
    "⚠️  native 通道当前不可派发（无 agent 文件），但机器级 channels 未声明仅 external；",
    "   下次 `xp-gate init` 会把三个 agent 装回来。建议先跑 `--fix` 固化偏好。",
]


def check_native_channel() -> tuple[bool, list[str]]:
    """native 通道回归守卫（xp-gate #711 的缺口都收敛到这里）。

    **为什么不能只看 channels 偏好**：`delphi-setup --model` 不读它、会无条件
    写回三个 agent（上游 #711 第 1 条）。所以"偏好已关闭"不等于"通道已关闭"，
    必须同时确认 agent 文件不在——否则升级后跑一次修复命令就静默复发。

    没有 agent 文件时**不判红**：native 物理不可派发，且 CI 上没有机器级配置
    （判红会让 CI 恒红）。此时只提示偏好尚未固化。
    """
    channels = _machine_channel_list()
    agents = _native_agent_files()
    if agents:
        return False, _native_channel_problem_lines(channels, agents)
    if _external_only_configured(channels):
        return True, ["✅ native 通道已关闭：无 agent 文件，机器级 channels 仅 external"]
    return True, list(_NATIVE_ABSENT_NOTE)


def _apply_fix() -> bool:
    """把机器级配置写成只开 external（保留其他字段）；不删用户文件。"""
    raw: dict = {}
    if GLOBAL_CONFIG.exists():
        loaded, error = _load_config(GLOBAL_CONFIG)
        if loaded is None:
            print("\n".join(error))
            return False
        raw = loaded
    raw["channels"] = ["external"]
    GLOBAL_CONFIG.parent.mkdir(parents=True, exist_ok=True)
    GLOBAL_CONFIG.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f'✅ 已写入 {GLOBAL_CONFIG}：channels = ["external"]')
    return True


def _check_default_targets() -> bool | None:
    """默认检查面：项目配置逐席精确 + 全局安全网 + 漂移提示 + native 守卫。

    项目配置缺失时打印清单并返回 None（**不是**"不存在就跳过"，调用方直接判红）。
    """
    if not PROJECT_CONFIG.exists():
        print("\n".join(_missing_project_lines()))
        return None
    all_ok = _check_paths(list(DEFAULT_CONFIGS), require_exact=True)
    all_ok = _check_global_safety_net() and all_ok
    _warn_global_drift()
    native_ok, native_lines = check_native_channel()
    print("\n".join(native_lines))
    return native_ok and all_ok


def _fix_if_requested(args: argparse.Namespace) -> bool:
    """`--fix` 先固化机器级偏好；读不动配置时不覆盖并中止。"""
    return not args.fix or _apply_fix()


def _run_check(args: argparse.Namespace) -> bool:
    if not _fix_if_requested(args):
        return False
    if args.config:
        return _check_paths([Path(p) for p in args.config])
    result = _check_default_targets()
    return result if result is not None else False


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="检查 Delphi 席位模型（项目配置逐席精确，其他配置按允许带）。",
    )
    parser.add_argument(
        "--config",
        action="append",
        default=None,
        help="要检查的配置文件（可重复）；默认检查仓库根的 .delphi-config.json",
    )
    parser.add_argument(
        "--fix",
        action="store_true",
        help="把机器级 channels 写成仅 external（不删 agent 文件）",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    all_ok = _run_check(args)

    print()
    if all_ok:
        print("✅ PASSED - Delphi 席位模型检查（项目三席与固定席位模型一致，native 通道已关闭）")
        return 0
    print("❌ BLOCKED - Delphi 席位模型检查（存在禁止/不符的模型，或 native 通道未关闭）")
    return 1


if __name__ == "__main__":
    sys.exit(main())
