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
MAP_DIR = OUT_DIR / "脱敏映射表"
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
    real_tickets = sorted(set(re.findall(r"\b1\d{6,8}\b", blob)), key=int)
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
    """Return list of (pattern, replacement). Longest / most specific first."""
    # Exact-token replacements (word-boundary aware via regex below).
    tokens: list[tuple[str, str]] = [
        # ZSmart product-line composite names FIRST (most specific)
        ("ZSmart_ceeSDK_Product_R9\\.0_Singtel", "产品线C_ceeSDK_R9.0"),
        ("ZSmart_MobileSC_Singtel_RN_R9\\.0_Singtel", "产品线C_MobileSC_RN_R9.0"),
        ("ZSmart_MCCM_Product_R9\\.1_Singtel", "产品线C_MCCM_R9.1"),
        ("ZSmart_DRM_Product_R9\\.0_Singtel", "产品线C_DRM_R9.0"),
        ("ZSmart_SIC_Product_R9\\.2", "产品线C_SIC_R9.2"),
        ("ZSmart_GCP_Singtel_R9\\.0", "产品线C_GCP_R9.0"),
        ("ZSmart_COC_Singtel_R9\\.2", "产品线C_COC_R9.2"),
        ("ZSmart_CUSTC_Singtel_R9\\.2", "产品线C_CUSTC_R9.2"),
        ("ZSmart_CUSTC_Core_R9\\.2_Singtel", "产品线C_CUSTC_Core_R9.2"),
        ("ZSmart", "产品线C"),
        # Customer / sub-brand
        ("Singtel", "运营商A"),
        ("GOMO", "子品牌B"),
        ("gomo", "子品牌B"),
        ("eShopF", "产品线F"),
        ("MCCM", "模块M"),
        ("CLP", "客户P"),
        ("CEG", "客户G"),
        ("BXportin", "业务X"),
        ("SIC", "模块SIC"),
        ("GCP", "模块GCP"),
        ("COC", "模块COC"),
        ("CUSTC", "模块CUSTC"),
        ("ceeSDK", "模块ceeSDK"),
        ("MobileSC", "模块MobileSC"),
        ("DRM", "模块DRM"),
        ("Hi品牌", "品牌D"),
        ("hi品牌", "品牌D"),
    ]
    # Compile to case-insensitive regex, keep order.
    compiled = [(re.compile(re.escape(a), re.IGNORECASE), b) for a, b in tokens]
    return compiled


# ---------------------------------------------------------------------------
# 2. Apply replacements on the whole JSON text (in-memory then re-parse)
# ---------------------------------------------------------------------------
def main() -> None:
    if not SRC.exists():
        sys.exit(f"source not found: {SRC}")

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
        raw = re.sub(rf"\b{re.escape(tk)}\b", repl, raw)
    for inc, repl in inc_map.items():
        raw = raw.replace(inc, repl)

    sanitized = json.loads(raw)

    # 3. Clean _summary.source_xlsx local path.
    if isinstance(sanitized.get("_summary"), dict):
        src = sanitized["_summary"].get("source_xlsx")
        if isinstance(src, str):
            name = Path(src).name or "source.xlsx"
            sanitized["_summary"]["source_xlsx"] = f"<本机路径已脱敏>/xlsx/leak_defect/{name}"

    # Sanity check: no residual real ticket numbers / brand tokens / path.
    check_blob = json.dumps(sanitized, ensure_ascii=False)
    residual = []
    for tk in case_map:
        if re.search(rf"\b{tk}\b", check_blob):
            residual.append(f"ticket:{tk}")
    for b in ["Singtel", "GOMO", "gomo", "ZSmart", "BXportin", "eShopF"]:
        if b.lower() in check_blob.lower():
            residual.append(f"brand:{b}")
    if "E:\\\\work" in check_blob or "E:\\work" in check_blob:
        residual.append("source_xlsx-path")
    if "iwhalecloud" in check_blob.lower():
        residual.append("iwhalecloud")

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
    print(f"residual check : {residual if residual else 'CLEAN'}")
    print(f"output json    : {OUT_JSON}  ({OUT_JSON.stat().st_size} bytes)")
    print(f"mapping json   : {MAP_JSON}")
    print(f"mapping md     : {MAP_MD}")
    print("DONE")


if __name__ == "__main__":
    main()
