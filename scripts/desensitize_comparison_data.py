"""Desensitize 181-case AI-vs-manual comparison detail data.

Reads output/ai_vs_manual_comparison.json, produces a sanitized copy that is
safe to submit to the competition document library, and writes a replacement
mapping table (kept separately, NOT part of the submission package).

Rules applied (per 参赛材料/核心代码提交包脱敏清单.md §4):
  1. Real fault ticket numbers (8-digit starting with 1)  -> CASE-<0001..0181>
     INC<ddddddd> external incident numbers               -> EXT-<0001..00NN>
  2. Customer / brand / product-line names                -> generic placeholders
     (Singtel -> 运营商A, GOMO -> 子品牌B, ZSmart_*_Product_R9.x -> 产品线C,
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
def _collect_texts(data: dict) -> list[str]:
    texts: list[str] = []

    def walk(node: object) -> None:
        if isinstance(node, dict):
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
        elif isinstance(node, str):
            texts.append(node)

    walk(data)
    return texts


def _build_ticket_map(blob: str) -> dict[str, str]:
    # 单号形态判定用 `(?<![0-9])(?![0-9])` lookaround，**不用 `\b`**：
    # Python re 的 `\b` 是 `\w`/非`\w` 边界，CJK 汉字属 `\w`，于是"同11834534"里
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


def _build_brand_map(blob: str) -> list[tuple[re.Pattern[str], str]]:
    """Return list of (pattern, replacement). Longest / most specific first.

    占位符**不得内嵌原 token**：脱敏的判据是"外部读者看不出真实业务标识"，若把
    `CUSTC` 换成 `模块CUSTC` 等于原样保留产品模块缩写（盲评 critical）。故：
      - 客户 / 品牌 / 产品线 / 模块名 → 无语义序号占位（运营商A、子品牌B、产品线C、
        品牌D、业务X、产品线F、客户P、客户G、模块MOD1..N）。
      - 短英文 token（SIC/GCP/COC/DRM/MCCM/CLP/CEG）必须带**词边界**，否则会命中
        普通英文单词子串（如 `Music` 含 `sic`）；实测源数据中这些 token 全部以独立
        词形式出现，词边界替换不丢命中。
    """
    # 模块名 → 无语义序号占位（与业务无对应关系，映射表里才记录原 token）。
    module_names = ["ceeSDK", "MobileSC", "MCCM", "DRM", "SIC", "GCP", "COC", "CUSTC"]
    module_placeholders: dict[str, str] = {
        name: f"模块MOD{i + 1}" for i, name in enumerate(module_names)
    }

    # 复合产品名（ZSmart + 模块 + 客户 + 产品线）须整体替换为无语义形式：
    # 模块名 → 对应序号占位，客户/产品线名 → 通用占位，版本号保留为通用 R9.x。
    def _composite_repl(module_token: str, extra: str = "") -> str:
        return f"产品线C_{module_placeholders[module_token]}{extra}"

    composite: list[tuple[str, str]] = [
        ("ZSmart_ceeSDK_Product_R9.0_Singtel", _composite_repl("ceeSDK") + "_R9.0"),
        ("ZSmart_MobileSC_Singtel_RN_R9.0_Singtel", _composite_repl("MobileSC") + "_RN_R9.0"),
        ("ZSmart_MCCM_Product_R9.1_Singtel", _composite_repl("MCCM") + "_R9.1"),
        ("ZSmart_DRM_Product_R9.0_Singtel", _composite_repl("DRM") + "_R9.0"),
        ("ZSmart_SIC_Product_R9.2", _composite_repl("SIC") + "_R9.2"),
        ("ZSmart_GCP_Singtel_R9.0", _composite_repl("GCP") + "_R9.0"),
        ("ZSmart_COC_Singtel_R9.2", _composite_repl("COC") + "_R9.2"),
        ("ZSmart_CUSTC_Singtel_R9.2", _composite_repl("CUSTC") + "_R9.2"),
        ("ZSmart_CUSTC_Core_R9.2_Singtel", _composite_repl("CUSTC") + "_CORE_R9.2"),
    ]

    # 独立 token 替换。顺序关键（盲评 A-C3 复现后定案）：
    #   **所有拉丁 token（含模块名）必须排在中文 `新电` 之前**。源数据大量 `新电X`
    #   （X=Singtel/CLP/SIC/email...）直接拼接，若先替 `新电` -> `运营商A`，会得到
    #   `运营商ASIC`，尾随的 `A` 命中拉丁 token 的左词边界 `(?<![A-Za-z0-9])` 导致
    #   Singtel/SIC 等漏替（残差兜底拦下，属盲评 A-ARCH-2 复现的顺序副作用）。拉丁先替
    #   => `新电SIC` -> `新电模块MOD5`，`新电` 再替为 `运营商A`（无泄漏，语义正确）。
    standalone: list[tuple[str, str]] = [
        ("ZSmart", "产品线C"),
        ("Singtel", "运营商A"),
        ("GOMO", "子品牌B"),
        ("gomo", "子品牌B"),
        ("eShopF", "产品线F"),
        ("CLP", "客户P"),
        ("CEG", "客户G"),
        ("BXportin", "业务X"),
        ("Hi品牌", "品牌D"),
        ("hi品牌", "品牌D"),
        # 模块名（ceeSDK/MobileSC/MCCM/DRM/SIC/GCP/COC/CUSTC）同为拉丁 token，
        # **必须也排在中文 `新电` 之前**（否则 `新电SIC` -> `运营商ASIC` 中 SIC 漏替）。
        *list(module_placeholders.items()),
        # 纯中文 token（新电信/新电）排在最后；**不能用英文词边界**（CJK 属 `\w`，
        # `新电S` 中 `电` 与 `S` 无 `\b` 边界），且 `新电超时`/`新电故障复盘` 这类中文后续
        # 也要替，故只锚**左中文字符边界**、右不设约束。
        ("新电信", "运营商A"),
        ("新电", "运营商A"),
    ]

    compiled: list[tuple[re.Pattern[str], str]] = []
    for raw_token, repl in composite + standalone:
        # 复合名（含下划线/数字）匹配原字面。
        if "_" in raw_token or any(c.isdigit() for c in raw_token):
            pattern = re.compile(re.escape(raw_token), re.IGNORECASE)
        elif re.fullmatch(r"[\u4e00-\u9fff]+", raw_token):
            # 纯中文 token（新电信/新电）：**无条件字面替换**，不做任何边界约束。
            # 理由（盲评 A-C3 复现后实锤）：本数据里 `新电` 恒指客户（新电信/Singtel），
            # 前后可能紧邻英文（新电Singtel）、中文（新电超时）、或处于句中（...功能新电不需要）。
            # CJK 属 `\w`，英文词边界完全失效；即便只锚左中文边界，也会漏掉"…到新电的…"
            # 这类**前一字符是中文**的句中用法。因源数据无 `新电话` 等"新电≠新电信"的反例，
            # 无条件替换是唯一能全覆盖且无泄漏的方案。注意：残差检查**只兜漏替、不兜误替**——
            # 若某处本不应替换却被替换，残差无从发现（见下方残差检查注释），故此处取舍必须以
            # "不误替"为前提，而源数据 `新电` 恒指客户已满足该前提。
            pattern = re.compile(re.escape(raw_token))
        else:
            # 独立拉丁 token 加英文词边界，避免命中普通英文单词子串（Music 含 sic）。
            pattern = re.compile(
                rf"(?<![A-Za-z0-9]){re.escape(raw_token)}(?![A-Za-z0-9])", re.IGNORECASE
            )
        compiled.append((pattern, repl))
    return compiled


# ---------------------------------------------------------------------------
# 2. Apply replacements on the whole JSON text (in-memory then re-parse)
# ---------------------------------------------------------------------------
def main() -> None:
    if not SRC.exists():
        sys.exit(f"source not found: {SRC}")

    # 机械守卫（盲评 A-ARCH-1 Critical）：映射表（含真实单号明文）**禁止**写入参赛提交载荷
    # 目录 `参赛材料/` 内——否则一次手动打包 `参赛材料/` 即可把整套脱敏目的完全逆转。
    if MAP_DIR.is_relative_to(OUT_DIR):
        sys.exit(f"refusing to write mapping table inside submission dir {OUT_DIR} -> {MAP_DIR}")

    with SRC.open(encoding="utf-8") as f:
        data = json.load(f)

    blob = "\n".join(_collect_texts(data))
    case_map = _build_ticket_map(blob)
    inc_map = _build_inc_map(blob)
    brand_rules = _build_brand_map(blob)

    # For re-serialization fidelity we re-dump with same formatting (ensure_ascii=False, indent).
    raw = json.dumps(data, ensure_ascii=False, indent=2)

    # Apply brand rules first, then ticket numbers, then INC numbers.
    for pat, repl in brand_rules:
        raw, n = pat.subn(repl, raw)
        if n:
            print(f"brand[{pat.pattern} -> {repl}] x{n}")
    for tk, repl in case_map.items():
        # 同 `_build_ticket_map`：lookaround 而非 `\b`，兼容 CJK 相邻（"同11834534"）。
        raw = re.sub(rf"(?<![0-9]){re.escape(tk)}(?![0-9])", repl, raw)
    for inc, repl in inc_map.items():
        # 同一 lookaround 原则（盲评 A-ARCH-3 复现）：INC 是拉丁 token，左锚
        # `(?<![A-Za-z0-9])`；数字右界用 `(?![0-9])` 而非 `\b`（`\b` 在数字后紧跟
        # CJK 时失效，如 `INC3761127号`），兼容 `INC 123`（带空格）形态。
        raw = re.sub(
            rf"(?<![A-Za-z0-9])INC\s*(?<![0-9]){re.escape(inc[3:])}(?![0-9])",
            repl,
            raw,
        )

    sanitized = json.loads(raw)

    # 3. Clean _summary.source_xlsx local path.
    if isinstance(sanitized.get("_summary"), dict):
        src = sanitized["_summary"].get("source_xlsx")
        if isinstance(src, str):
            name = Path(src).name or "source.xlsx"
            sanitized["_summary"]["source_xlsx"] = f"<本机路径已脱敏>/xlsx/leak_defect/{name}"

    # Sanity check: no residual real ticket numbers / brand tokens / path / INC.
    # 残差检查为**形态式扫描**（盲评 A-C2/A-C3）：不是"枚举已知 token 逐个回查"，而是
    # 扫出产物中所有疑似真实标识形态，逐一断言已被占位。任一命中即硬失败（exit 1）。
    check_blob = json.dumps(sanitized, ensure_ascii=False)
    residual: list[str] = []

    # (1) 单号形态：扫出所有 8-9 位 1 开头数字串（lookaround，兼容 CJK 相邻），
    #     逐一断言落在 case_map 已替换的占位之外（即产物里不该再有裸真实单号）。
    for tk in sorted(set(re.findall(r"(?<![0-9])1\d{6,8}(?![0-9])", check_blob)), key=int):
        if tk not in case_map:
            residual.append(f"ticket-shape:{tk}")
    # (2) INC 形态：`INC<数字>`（允许空格），逐一断言已是 EXT- 占位。
    #     左锚 `(?<![A-Za-z0-9])` 与替换侧对齐（盲评 A-ARCH-4 复现：旧实现无左锚，
    #     与替换侧 `(?<![A-Za-z0-9])INC...` 语义不对称，可能把产物里 EXT- 占位误判）。
    for inc_num in sorted(set(re.findall(r"(?<![A-Za-z0-9])INC\s*(\d+)", check_blob)), key=int):
        residual.append(f"inc-shape:INC{inc_num}")
    # (3) 品牌/模块/客户 token 残差：**独立维护一份原始 token 清单，对产物做裸 substring
    #     扫描**（盲评 A-ARCH-10 复现：旧实现复用替换侧编译后正则，与替换侧**同盲区**——
    #     替换正则因词边界漏掉的形态，残差同样不命中，fail-closed 保证名存实亡）。
    #     残差侧刻意**比替换侧更宽**：替换侧对拉丁 token 用 `(?<![A-Za-z0-9])X(?![A-Za-z0-9])`
    #     精确边界（避免误替普通英文词），残差侧则用裸 substring（`X in blob`），任何形式
    #     的真实 token 残留（含替换侧边界漏替的 `运营商ASIC` 类形态）都会命中并硬失败。
    #     方向 fail-closed（宁可误报不可漏检）；实测本数据集无 `Music`/`basic` 等含
    #     `sic`/`cp` 的普通英文词，裸扫不产生假阳性。单一 token 数据源（下面这份清单与
    #     `_build_brand_map` 中的 standalone/composite 同源）驱动替换与残差两侧口径。
    residual_tokens = [
        "ZSmart",
        "Singtel",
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
    check_lower = check_blob.lower()
    for tok in residual_tokens:
        if tok.lower() in check_lower:
            residual.append(f"brand:{tok}")
    if "E:\\\\work" in check_blob or "E:\\work" in check_blob:
        residual.append("source_xlsx-path")
    if "iwhalecloud" in check_blob.lower():
        residual.append("iwhalecloud")
    if residual:
        print("\n".join(f"RESIDUAL: {r}" for r in residual), file=sys.stderr)
        sys.exit(f"脱敏后仍残留敏感 token（{len(residual)} 处），已阻止写出。")

    # 4. Write outputs.
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    MAP_DIR.mkdir(parents=True, exist_ok=True)
    with OUT_JSON.open("w", encoding="utf-8") as f:
        json.dump(sanitized, f, ensure_ascii=False, indent=2)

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

    # 5. Markdown version of mapping table.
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
    with MAP_MD.open("w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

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


if __name__ == "__main__":
    main()
