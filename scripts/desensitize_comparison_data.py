"""Desensitize 181-case AI-vs-manual comparison detail data.

Reads output/ai_vs_manual_comparison.json, produces a sanitized copy that is
safe to submit to the competition document library, and writes a replacement
mapping table (kept separately, NOT part of the submission package).

Rules applied (per 参赛材料/核心代码提交包脱敏清单.md §4):
  1. Real fault ticket numbers (8-digit starting with 1)  -> CASE-<0001..0181>
     INC<ddddddd> external incident numbers               -> EXT-<0001..00NN>
  2. Customer / brand / product-line names                -> generic placeholders
     (ExampleCustomer -> 运营商A, GOMO -> 子品牌B, ExampleProduct_*_Product_R9.x -> 产品线C,
      Hi品牌 -> 品牌D, etc.  single table keeps intra-group consistency)
  3. Local machine path (E:\\work\\...) in _summary.source_xlsx -> placeholder
  4. No image_evidence column exists in this file (checked).
Original file is never modified.
"""

from __future__ import annotations

import json
import re
import sys
from collections import OrderedDict
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "output" / "ai_vs_manual_comparison.json"
OUT_DIR = ROOT / "参赛材料"
OUT_JSON = OUT_DIR / "批次明细数据_181单_脱敏版.json"
# 映射表（含真实单号/客户名明文）**不得落在参赛提交载荷目录内**（盲评 A-ARCH-1 Critical）：
# 放到 `.sprint-state/`（delivery_policy.EXCLUDE_DIRS 已将其排除出交付代码包，目录名语义即
# "审计记录"，不会随手动打包 `参赛材料/` 外泄）。映射表仅评审存档，供私有 GitHub 审计。
MAP_DIR = ROOT / ".sprint-state" / "脱敏映射表"
MAP_JSON = MAP_DIR / "脱敏替换映射表.json"
MAP_MD = MAP_DIR / "脱敏替换映射表.md"


# ---------------------------------------------------------------------------
# 1. Token extraction
# ---------------------------------------------------------------------------
def _container_values(node: object) -> Sequence[object]:
    """容器取子节点序列：dict 取 values、list 取自身，其余（含 str）返回空 tuple。"""
    if isinstance(node, dict):
        return list(node.values())
    return node if isinstance(node, list) else ()


def _walk_texts(node: object, texts: list[str]) -> None:
    """深度优先、dict 按插入序，把 str 叶子追加到 `texts`。

    **顺序即契约**：`blob` 的拼接序决定 `_build_ticket_map` / `_build_inc_map`
    的编号（CASE-0001 是 blob 里先出现的那个单号），换遍历顺序会让映射表整表错位。
    所以这里刻意保留递归前序，只把内层闭包提成模块级函数（便于单独计复杂度）。
    """
    if isinstance(node, str):
        texts.append(node)
        return
    for child in _container_values(node):
        _walk_texts(child, texts)


def _collect_texts(data: dict) -> list[str]:
    texts: list[str] = []
    _walk_texts(data, texts)
    return texts


def _build_ticket_map(blob: str) -> dict[str, str]:
    # 单号形态判定用 `(?<![0-9])(?![0-9])` lookaround，**不用 `\b`**：
    # Python re 的 `\b` 是 `\w`/非`\w` 边界，CJK 汉字属 `\w`，于是"同900001"里
    # `同` 与 `1` 之间无词边界 ⇒ 替换/残差双双漏判（盲评 A-C2 复现）。lookaround
    # 只按数字邻接判定，兼容 CJK 前后文。
    real_tickets = sorted(set(re.findall(r"(?<![0-9])1\d{6,8}(?![0-9])", blob)), key=int)
    case_map = OrderedDict()
    for i, tk in enumerate(real_tickets, start=1):
        case_map[tk] = f"CASE-{i:04d}"
    return case_map


def _build_inc_map(blob: str) -> dict[str, str]:
    incs = sorted(set(re.findall(r"INC\s*(\d+)", blob)), key=int)
    inc_map = OrderedDict()
    for i, n in enumerate(incs, start=1):
        inc_map[f"INC{n}"] = f"EXT-{i:04d}"
    return inc_map


_MODULE_NAMES = ["ceeSDK", "MobileSC", "MCCM", "DRM", "SIC", "GCP", "COC", "CUSTC"]
# 模块名 → 无语义序号占位（与业务无对应关系，映射表里才记录原 token）。
MODULE_PLACEHOLDERS: dict[str, str] = {
    name: f"模块MOD{i + 1}" for i, name in enumerate(_MODULE_NAMES)
}

_CJK_ONLY = re.compile(r"[\u4e00-\u9fff]+")

# 残差扫描用的原始 token 清单（裸 substring，无边界）。与 `_standalone_rules` /
# `_composite_rules` 同源：任何漏替的真实 token 都会被这份清单抓到，因为替换侧带
# 词边界而残差侧不带。改替换规则时**必须同步改这里**。
RESIDUAL_TOKENS = [
    "ExampleProduct",
    "ExampleCustomer",
    "GOMO",
    "gomo",
    "eShopF",
    "CLP",
    "CEG",
    "BXportin",
    "Hi品牌",
    "hi品牌",
    "新电信",
    "新电",
    "ceeSDK",
    "MobileSC",
    "MCCM",
    "DRM",
    "SIC",
    "GCP",
    "COC",
    "CUSTC",
]


def _composite_repl(module_token: str, extra: str = "") -> str:
    """复合产品名的替换串：产品线泛指 + 模块序号占位 + 版本号尾巴。"""
    return f"产品线C_{MODULE_PLACEHOLDERS[module_token]}{extra}"


def _composite_rules() -> list[tuple[str, str]]:
    """复合产品名（ExampleProduct + 模块 + 客户 + 产品线）整体替换规则。

    模块名 → 对应序号占位，客户/产品线名 → 通用占位，版本号保留为通用 R9.x。
    """
    return [
        ("ExampleProduct_ceeSDK_Product_R9.0_ExampleCustomer", _composite_repl("ceeSDK") + "_R9.0"),
        (
            "ExampleProduct_MobileSC_ExampleCustomer_RN_R9.0_ExampleCustomer",
            _composite_repl("MobileSC") + "_RN_R9.0",
        ),
        ("ExampleProduct_MCCM_Product_R9.1_ExampleCustomer", _composite_repl("MCCM") + "_R9.1"),
        ("ExampleProduct_DRM_Product_R9.0_ExampleCustomer", _composite_repl("DRM") + "_R9.0"),
        ("ExampleProduct_SIC_Product_R9.2", _composite_repl("SIC") + "_R9.2"),
        ("ExampleProduct_GCP_ExampleCustomer_R9.0", _composite_repl("GCP") + "_R9.0"),
        ("ExampleProduct_COC_ExampleCustomer_R9.2", _composite_repl("COC") + "_R9.2"),
        ("ExampleProduct_CUSTC_ExampleCustomer_R9.2", _composite_repl("CUSTC") + "_R9.2"),
        ("ExampleProduct_CUSTC_Core_R9.2_ExampleCustomer", _composite_repl("CUSTC") + "_CORE_R9.2"),
    ]


def _standalone_rules() -> list[tuple[str, str]]:
    """独立 token 替换规则。**列表顺序即替换优先级，不能重排。**

    顺序关键（盲评 A-C3 复现后定案）：**所有拉丁 token（含模块名）必须排在中文
    `新电` 之前**。源数据大量 `新电X`（X=ExampleCustomer/CLP/SIC/email...）直接拼接，若先替
    `新电` -> `运营商A`，会得到 `运营商ASIC`，尾随的 `A` 命中拉丁 token 的左词边界
    `(?<![A-Za-z0-9])` 导致 ExampleCustomer/SIC 等漏替（残差兜底拦下，属盲评 A-ARCH-2 复现的
    顺序副作用）。拉丁先替 => `新电SIC` -> `新电模块MOD5`，`新电` 再替为 `运营商A`
    （无泄漏，语义正确）。
    """
    return [
        ("ExampleProduct", "产品线C"),
        ("ExampleCustomer", "运营商A"),
        ("GOMO", "子品牌B"),
        ("gomo", "子品牌B"),
        ("eShopF", "产品线F"),
        ("CLP", "客户P"),
        ("CEG", "客户G"),
        ("BXportin", "业务X"),
        ("Hi品牌", "品牌D"),
        ("hi品牌", "品牌D"),
        # 模块名同为拉丁 token，**必须也排在中文 `新电` 之前**（否则 `新电SIC` ->
        # `运营商ASIC` 中 SIC 漏替）。
        *list(MODULE_PLACEHOLDERS.items()),
        # 纯中文 token（新电信/新电）排在最后；**不能用英文词边界**（CJK 属 `\w`，
        # `新电S` 中 `电` 与 `S` 无 `\b` 边界），且 `新电超时`/`新电故障复盘` 这类中文后续
        # 也要替，故只锚**左中文字符边界**、右不设约束。
        ("新电信", "运营商A"),
        ("新电", "运营商A"),
    ]


def _compile_token(raw_token: str) -> re.Pattern[str]:
    """按 token 形态选正则形态（三分支，判据见下）。

    - 复合名（含下划线或数字）：匹配原字面，大小写不敏感。
    - 纯中文 token（新电信/新电）：**无条件字面替换**，不做任何边界约束。
      理由（盲评 A-C3 复现后实锤）：本数据里 `新电` 恒指客户（新电信/ExampleCustomer），
      前后可能紧邻英文（新电ExampleCustomer）、中文（新电超时）、或处于句中（...功能新电不需要）。
      CJK 属 `\\w`，英文词边界完全失效；即便只锚左中文边界，也会漏掉"…到新电的…"
      这类**前一字符是中文**的句中用法。因源数据无 `新电话` 等"新电≠新电信"的反例，
      无条件替换是唯一能全覆盖且无泄漏的方案。注意：残差检查**只兜漏替、不兜误替**——
      若某处本不应替换却被替换，残差无从发现（见下方残差检查注释），故此处取舍必须以
      "不误替"为前提，而源数据 `新电` 恒指客户已满足该前提。
    - 独立拉丁 token：加英文词边界，避免命中普通英文单词子串（Music 含 sic）。
    """
    if "_" in raw_token or any(c.isdigit() for c in raw_token):
        return re.compile(re.escape(raw_token), re.IGNORECASE)
    if _CJK_ONLY.fullmatch(raw_token):
        return re.compile(re.escape(raw_token))
    return re.compile(rf"(?<![A-Za-z0-9]){re.escape(raw_token)}(?![A-Za-z0-9])", re.IGNORECASE)


def _build_brand_map(blob: str) -> list[tuple[re.Pattern[str], str]]:
    """Return list of (pattern, replacement). Longest / most specific first.

    占位符**不得内嵌原 token**：脱敏的判据是"外部读者看不出真实业务标识"，若把
    `CUSTC` 换成 `模块CUSTC` 等于原样保留产品模块缩写（盲评 critical）。故：
      - 客户 / 品牌 / 产品线 / 模块名 → 无语义序号占位（运营商A、子品牌B、产品线C、
        品牌D、业务X、产品线F、客户P、客户G、模块MOD1..N）。
      - 短英文 token（SIC/GCP/COC/DRM/MCCM/CLP/CEG）必须带**词边界**，否则会命中
        普通英文单词子串（如 `Music` 含 `sic`）；实测源数据中这些 token 全部以独立
        词形式出现，词边界替换不丢命中。

    `blob` 入参未使用（保留签名以兼容调用方与将来按数据动态加规则）。
    """
    del blob
    return [(_compile_token(tok), repl) for tok, repl in _composite_rules() + _standalone_rules()]


# ---------------------------------------------------------------------------
# 2. Apply replacements on the whole JSON text (in-memory then re-parse)
# ---------------------------------------------------------------------------
def _apply_brand_rules(raw: str, brand_rules: list[tuple[re.Pattern[str], str]]) -> str:
    """按顺序应用品牌规则，命中时打印一条 `brand[pat -> repl] xN`。"""
    for pat, repl in brand_rules:
        raw, n = pat.subn(repl, raw)
        if n:
            print(f"brand[{pat.pattern} -> {repl}] x{n}")
    return raw


def _apply_ticket_map(raw: str, case_map: dict[str, str]) -> str:
    """替换真实故障单号为 CASE-NNNN。

    用 lookaround 而非 `\b`，兼容 CJK 相邻（"同900001"）。
    """
    for tk, repl in case_map.items():
        raw = re.sub(rf"(?<![0-9]){re.escape(tk)}(?![0-9])", repl, raw)
    return raw


def _apply_inc_map(raw: str, inc_map: dict[str, str]) -> str:
    """替换 INC 外部单号为 EXT-NNNN。

    INC 是拉丁 token，左锚 `(?<![A-Za-z0-9])`；数字右界用 `(?![0-9])` 而非 `\b`
    （`\b` 在数字后紧跟 CJK 时失效，如 `INC3761127号`），兼容 `INC 123`（带空格）形态。
    """
    for inc, repl in inc_map.items():
        raw = re.sub(
            rf"(?<![A-Za-z0-9])INC\s*(?<![0-9]){re.escape(inc[3:])}(?![0-9])",
            repl,
            raw,
        )
    return raw


def _sanitize_source_path(sanitized: dict) -> None:
    """把 `_summary.source_xlsx` 的本机绝对路径换成本机路径占位。"""
    if not isinstance(sanitized.get("_summary"), dict):
        return
    src = sanitized["_summary"].get("source_xlsx")
    if isinstance(src, str):
        name = Path(src).name or "source.xlsx"
        sanitized["_summary"]["source_xlsx"] = f"<本机路径已脱敏>/xlsx/leak_defect/{name}"


def _residual_ticket_shapes(check_blob: str, case_map: dict[str, str]) -> list[str]:
    """(1) 单号形态残差：所有 8-9 位 1 开头数字串都应已落在 case_map 之外。"""
    found = re.findall(r"(?<![0-9])1\d{6,8}(?![0-9])", check_blob)
    return [f"ticket-shape:{tk}" for tk in sorted(set(found), key=int) if tk not in case_map]


def _residual_inc_shapes(check_blob: str) -> list[str]:
    """(2) INC 形态残差：`INC<数字>`（允许空格）一律算残留。

    左锚 `(?<![A-Za-z0-9])` 与替换侧对齐（盲评 A-ARCH-4 复现：旧实现无左锚，与替换侧
    `(?<![A-Za-z0-9])INC...` 语义不对称，可能把产物里 EXT- 占位误判）。
    """
    found = re.findall(r"(?<![A-Za-z0-9])INC\s*(\d+)", check_blob)
    return [f"inc-shape:INC{n}" for n in sorted(set(found), key=int)]


def _residual_brand_tokens(check_blob: str) -> list[str]:
    """(3) 品牌/模块/客户 token 残差：裸 substring 扫描（比替换侧更宽）。

    **独立维护一份原始 token 清单，对产物做裸 substring 扫描**（盲评 A-ARCH-10 复现：
    旧实现复用替换侧编译后正则，与替换侧**同盲区**——替换正则因词边界漏掉的形态，
    残差同样不命中，fail-closed 保证名存实亡）。残差侧刻意**比替换侧更宽**：替换侧对
    拉丁 token 用 `(?<![A-Za-z0-9])X(?![A-Za-z0-9])` 精确边界（避免误替普通英文词），
    残差侧则用裸 substring（`X in blob`），任何形式的真实 token 残留（含替换侧边界漏替
    的 `运营商ASIC` 类形态）都会命中并硬失败。方向 fail-closed（宁可误报不可漏检）；
    实测本数据集无 `Music`/`basic` 等含 `sic`/`cp` 的普通英文词，裸扫不产生假阳性。
    单一 token 数据源（这份清单与 `_standalone_rules`/`_composite_rules` 同源）驱动
    替换与残差两侧口径。
    """
    check_lower = check_blob.lower()
    return [f"brand:{tok}" for tok in RESIDUAL_TOKENS if tok.lower() in check_lower]


def _residual_paths(check_blob: str) -> list[str]:
    """(4) 本机路径与内部域名残差。"""
    found: list[str] = []
    if "E:\\\\work" in check_blob or "E:\\work" in check_blob:
        found.append("source_xlsx-path")
    if "example_platform" in check_blob.lower():
        found.append("example_platform")
    return found


def _residual_check(sanitized: dict, case_map: dict[str, str]) -> list[str]:
    """形态式残差扫描（盲评 A-C2/A-C3）。

    **不是**"枚举已知 token 逐个回查"，而是扫出产物中所有疑似真实标识形态，逐一断言
    已被占位。任一命中即由调用方硬失败（exit 1）。
    """
    check_blob = json.dumps(sanitized, ensure_ascii=False)
    return [
        *_residual_ticket_shapes(check_blob, case_map),
        *_residual_inc_shapes(check_blob),
        *_residual_brand_tokens(check_blob),
        *_residual_paths(check_blob),
    ]


def _mapping_md(
    case_map: dict[str, str],
    inc_map: dict[str, str],
    brand_rules: list[tuple[re.Pattern[str], str]],
) -> str:
    """映射表的 Markdown 版全文。"""
    lines = [
        "# 181单AI复盘明细数据 —— 脱敏替换映射表",
        "",
        "> 本表为评审存档用，**不入参赛提交包**。对应规则见《核心代码提交包脱敏清单》第 4 节。",
        "",
        f"- 源文件：`{SRC}`",
        f"- 脱敏输出：`{OUT_JSON}`",
        "",
        "## 单号映射（真实故障单号 -> 占位）",
        "",
        "| 真实单号 | 占位 |",
        "|---|---|",
    ]
    for tk, repl in case_map.items():
        lines.append(f"| {tk} | {repl} |")
    lines += ["", "## INC 外部单号映射", "", "| 真实单号 | 占位 |", "|---|---|"]
    for inc, repl in inc_map.items():
        lines.append(f"| {inc} | {repl} |")
    lines += ["", "## 品牌/产品线映射（正则 -> 占位）", "", "| 规则 | 占位 |", "|---|---|"]
    for p, r in brand_rules:
        lines.append(f"| `{p.pattern}` | {r} |")
    return "\n".join(lines) + "\n"


def _write_mapping(
    case_map: dict[str, str],
    inc_map: dict[str, str],
    brand_rules: list[tuple[re.Pattern[str], str]],
) -> None:
    """写映射表 JSON + Markdown（仅评审存档，不入参赛包）。"""
    mapping = {
        "_meta": {
            "description": "181单AI复盘明细数据脱敏替换映射表（本表不入参赛提交包，仅评审存档）",
            "source": str(SRC),
            "output": str(OUT_JSON),
            "rules": "详见 参赛材料/核心代码提交包脱敏清单.md §4",
        },
        "ticket_map": case_map,
        "inc_map": inc_map,
        "brand_map": {p.pattern: r for p, r in brand_rules},
    }
    with MAP_JSON.open("w", encoding="utf-8") as f:
        json.dump(mapping, f, ensure_ascii=False, indent=2)
    MAP_MD.write_text(_mapping_md(case_map, inc_map, brand_rules), encoding="utf-8")


def _print_summary(
    case_map: dict[str, str],
    inc_map: dict[str, str],
    brand_rules: list[tuple[re.Pattern[str], str]],
) -> None:
    """末屏统计（顺序即输出契约）。"""
    print("\n" + "=" * 60)
    print(f"tickets mapped : {len(case_map)}  (first: {list(case_map.items())[:3]})")
    print(f"INC mapped     : {len(inc_map)}")
    print(f"brand rules    : {len(brand_rules)}")
    # residual 非空会在上面 sys.exit(1)，能走到这里必然 CLEAN。
    print("residual check : CLEAN")
    print(f"output json    : {OUT_JSON}  ({OUT_JSON.stat().st_size} bytes)")
    print(f"mapping json   : {MAP_JSON}")
    print(f"mapping md     : {MAP_MD}")
    print("DONE")


def _preflight() -> dict:
    """守卫 + 读源文件。

    机械守卫（盲评 A-ARCH-1 Critical）：映射表（含真实单号明文）**禁止**写入参赛提交
    载荷目录 `参赛材料/` 内——否则一次手动打包 `参赛材料/` 即可把整套脱敏目的完全逆转。
    """
    if not SRC.exists():
        sys.exit(f"source not found: {SRC}")
    if MAP_DIR.is_relative_to(OUT_DIR):
        sys.exit(f"refusing to write mapping table inside submission dir {OUT_DIR} -> {MAP_DIR}")
    with SRC.open(encoding="utf-8") as f:
        data: dict = json.load(f)
    return data


def main() -> None:
    data = _preflight()
    blob = "\n".join(_collect_texts(data))
    case_map = _build_ticket_map(blob)
    inc_map = _build_inc_map(blob)
    brand_rules = _build_brand_map(blob)

    # For re-serialization fidelity we re-dump with same formatting (ensure_ascii=False, indent).
    raw = json.dumps(data, ensure_ascii=False, indent=2)
    # Apply brand rules first, then ticket numbers, then INC numbers. 顺序不可换。
    raw = _apply_brand_rules(raw, brand_rules)
    raw = _apply_ticket_map(raw, case_map)
    raw = _apply_inc_map(raw, inc_map)

    sanitized = json.loads(raw)
    _sanitize_source_path(sanitized)

    residual = _residual_check(sanitized, case_map)
    if residual:
        print("\n".join(f"RESIDUAL: {r}" for r in residual), file=sys.stderr)
        sys.exit(f"脱敏后仍残留敏感 token（{len(residual)} 处），已阻止写出。")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    MAP_DIR.mkdir(parents=True, exist_ok=True)
    with OUT_JSON.open("w", encoding="utf-8") as f:
        json.dump(sanitized, f, ensure_ascii=False, indent=2)
    _write_mapping(case_map, inc_map, brand_rules)
    _print_summary(case_map, inc_map, brand_rules)


if __name__ == "__main__":
    main()
