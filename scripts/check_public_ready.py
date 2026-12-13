"""公开仓发布前的敏感面扫描。

## 这个脚本回答一个问题

**"把这棵树推到 GitHub 公开仓，会不会泄露公司资产？"**

它只做一件事：对**会被公开的内容**（git 索引里、且不在 `.gitignore` 的文件）跑一组
命中规则，任一条命中即 `exit 1`。这是 `build_delivery_tree.py` 那套"内部交付残扫"
的公开仓版本——两者判据不同，不能互相替代：

| | 内部交付残扫 | 本脚本（公开仓） |
|---|---|---|
| 目标读者 | 公司内部（gitea 可见范围内） | **完全公开** |
| 品牌名/内网域名 | 白名单可放行 | **一律命中** |
| 公司规范库 | 随交付树分发 | **不得出现** |
| 真实故障单数据 | 脱敏后可带 | **不得出现** |

## 命中规则

1. **公司标识**：品牌名、公司域名、客户名（大小写不敏感）
2. **内网 URL**：任何指向公司域名的 http(s) 链接
3. **真实故障单**：形如 `11xxxxxx` 的 8 位单号（合成数据用 900001+ 这类假号）
4. **私有资产目录**：规范库与原文、参赛材料、swagger、真实数据文件

规则 4 是"防呆"：这些路径本应被 `.gitignore` 挡住，但**万一有人 `git add -f`**，
扫描必须当场抓住。

## 白名单

极少数叙述性提及（例如本文件自身的规则说明）需要放行。白名单按
`(路径, 规则名)` 精确匹配，**不做子串放行**——放行一个文件就是放行它里面所有命中。
每条白名单必须在 `_ALLOWLIST_REASONS` 里写明理由，否则脚本自己报错。
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

#: 公司标识（字面量，大小写不敏感）。**新增一个客户就加一条**——漏一个就是一次泄露。
COMPANY_TERMS: tuple[str, ...] = (
    "研发云",
    "浩鲸",
    "iwhalecloud",
    "whalecloud",
    "Singtel",
    "ZSmart",
    "智启",
    "天璇",
)

#: 私有资产路径前缀：出现在索引里即违规（`.gitignore` 是主防线，这里是兜底）。
PRIVATE_PATH_PREFIXES: tuple[str, ...] = (
    "data/standards/production/",
    "data/standards/online-source/",
    "参赛材料/",
    "swagger.json",
)

#: 真实故障单号：8 位且以 11 开头（合成数据的 900001+ 不会命中）。
#:
#: ⚠️ **不能用 `\b`**：`_` 是词字符，所以 `progress_11xxxxxx.json` 里
#: `_` 与 `1` 之间**没有**词边界，`\b11...` 会静默漏掉——实测踩过
#: （归档说明里的哈希命令正好是这种形态）。改为"前后都不是数字"。
REAL_TICKET_RE = re.compile(r"(?<![0-9])11[0-9]{6}(?![0-9])")

#: 内网 URL。
INTERNAL_URL_RE = re.compile(r"https?://[^\s\"'<>()）]*iwhalecloud\.com[^\s\"'<>()）]*")

#: 白名单：(路径, 规则名) → 理由。**只放叙述性说明，不放实体清单。**
_ALLOWLIST_REASONS: dict[tuple[str, str], str] = {
    # --- 检查/替换器自身：字面量就是它们的判据 ---
    ("scripts/check_public_ready.py", "公司标识"): "本脚本必须列出这些字面量才能扫描它们",
    ("scripts/check_public_ready.py", "内网URL"): "同上：正则里含域名片段",
    ("scripts/sanitize_public.py", "公司标识"): "替换表必须列出源字面量才能替换它们",
    ("scripts/sanitize_public.py", "内网URL"): "同上：替换表含内网域名片段",
    ("tests/scripts/test_check_public_ready.py", "公司标识"): "测试夹具需构造命中样例",
    (
        "tests/scripts/test_check_public_ready.py",
        "真实单号",
    ): "夹具需构造形似真实单号的样例才能测出漏检",
    ("tests/scripts/test_check_public_ready.py", "内网URL"): "测试夹具需构造命中样例",
    # --- 交付链：这两个文件的内容**就是**"哪些词算敏感"的定义 ---
    # 把它们替换成占位符会让脱敏/残扫失去判据——检查器反而变瞎，比留着更危险。
    ("scripts/delivery_policy.py", "公司标识"): "交付链的敏感词定义面，改了脱敏就失去判据",
    ("scripts/delivery_policy.py", "真实单号"): "同上：SYNTHETIC_TICKETS 与真实单号的边界定义",
    ("scripts/build_delivery_tree.py", "公司标识"): "内部交付树的残扫实现，字面量是判据",
    # --- 脱敏链的测试夹具：值必须"像真的"才能测出漏检 ---
    ("tests/scripts/test_sanitize_output.py", "真实单号"): "夹具需构造形似真实单号的样例",
    # --- 本地开发配置（含个人网关指向，不入公开面但也不该被改写）---
    (".delphi-config.json", "公司标识"): "本地 Delphi 席位配置，模型名含网关标识",
    (".delphi-config.json", "内网URL"): "同上：指向本机可用的模型网关",
    # --- 门禁适配器：注释里说明"为什么这里要判公司名" ---
    ("githooks/adapters/java.sh", "公司标识"): "注释说明脱敏判据来源",
    ("tests/cli/test_review_check.py", "公司标识"): "夹具构造含品牌名的输入样例",
    (".gitignore", "公司标识"): "忽略规则里的路径名是规则不是内容",
    (
        "tests/test_sql_contract_gate.py",
        "公司标识",
    ): "该字面量是**本地目录名**（指向不入库的内部 OpenAPI 契约）；"
    "公开仓不含该文件故本组用例 skip，改成占位符会让内部仓也找不到文件",
}


@dataclass(frozen=True)
class Finding:
    """一处命中。"""

    path: str
    rule: str
    detail: str


def _tracked_files() -> list[str]:
    """git 索引里的文件（这才是会推到 GitHub 的东西）。"""
    out = subprocess.run(
        ["git", "ls-files", "-z"], cwd=REPO_ROOT, capture_output=True, check=True
    ).stdout
    return [p for p in out.decode("utf-8").split("\0") if p]


def _read(path: str) -> str | None:
    try:
        return (REPO_ROOT / path).read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None


def scan_private_paths(files: list[str]) -> list[Finding]:
    """规则 4：私有资产出现在索引里。"""
    findings: list[Finding] = []
    for f in files:
        for prefix in PRIVATE_PATH_PREFIXES:
            if f == prefix or f.startswith(prefix):
                findings.append(
                    Finding(
                        f, "私有资产", f"路径命中 {prefix}——应被 .gitignore 挡住，勿用 git add -f"
                    )
                )
                break
    return findings


def scan_text(files: list[str]) -> list[Finding]:
    """规则 1-3：文件内容里的公司标识、内网 URL、真实单号。"""
    findings: list[Finding] = []
    term_re = re.compile("|".join(re.escape(t) for t in COMPANY_TERMS), re.IGNORECASE)
    for f in files:
        text = _read(f)
        if text is None:
            continue
        findings.extend(_scan_one(f, text, term_re))
    return findings


def _scan_one(path: str, text: str, term_re: re.Pattern[str]) -> list[Finding]:
    out: list[Finding] = []
    by_rule = {
        "公司标识": sorted({m.group(0) for m in term_re.finditer(text)}),
        "内网URL": sorted(set(INTERNAL_URL_RE.findall(text)))[:3],
        "真实单号": sorted(set(REAL_TICKET_RE.findall(text)))[:3],
    }
    for rule, hits in by_rule.items():
        if not hits or (path, rule) in _ALLOWLIST_REASONS:
            continue
        out.append(Finding(path, rule, "、".join(hits)))
    return out


def check_allowlist_is_documented() -> list[str]:
    """白名单里的每个键都必须有理由——否则等于无声放行。"""
    return [
        f"白名单缺理由：{p} / {r}"
        for (p, r) in _ALLOWLIST_REASONS
        if not _ALLOWLIST_REASONS[(p, r)]
    ]


def scan_all() -> list[Finding]:
    files = _tracked_files()
    return scan_private_paths(files) + scan_text(files)


def _print_report(findings: list[Finding], limit: int) -> None:
    """按规则分组打印命中，每类最多列 limit 条。"""
    by_rule: dict[str, list[Finding]] = {}
    for f in findings:
        by_rule.setdefault(f.rule, []).append(f)
    print(f"❌ 发现 {len(findings)} 处命中（{len(by_rule)} 类）：\n", file=sys.stderr)
    for rule, items in sorted(by_rule.items(), key=lambda kv: -len(kv[1])):
        print(f"  [{rule}] {len(items)} 处", file=sys.stderr)
        _print_items(items, limit)


def _print_items(items: list[Finding], limit: int) -> None:
    for f in items[:limit]:
        print(f"    {f.path}\n      → {f.detail[:120]}", file=sys.stderr)
    if len(items) > limit:
        print(f"    …另有 {len(items) - limit} 处", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if (code := _check_allowlist()) is not None:
        return code
    findings = scan_all()
    if not findings:
        print("✅ 未发现公司资产泄露面：可以转为公开仓")
        return 0
    _print_report(findings, args.limit)
    print(
        "\n处理方式：删除内容 / 改成占位符 / 加入 .gitignore 并从索引移除（git rm --cached）。",
        file=sys.stderr,
    )
    return 1


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="公开仓发布前敏感面扫描")
    parser.add_argument("--limit", type=int, default=40, help="每类最多打印多少条命中")
    return parser.parse_args(argv)


def _check_allowlist() -> int | None:
    """白名单必须逐条写理由；缺理由时返回退出码 2。"""
    undoc = check_allowlist_is_documented()
    if not undoc:
        return None
    for line in undoc:
        print(f"❌ {line}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
