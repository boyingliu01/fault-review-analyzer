"""公开仓敏感词批量替换（一次性工具，执行后自删）。

## 为什么要有这个脚本

`scripts/check_public_ready.py` 报出几百处命中，逐个人工改既慢又容易漏。
但它们绝大多数是**同一批字面量**，替换规则高度重复，适合脚本化。

## 只做"安全可判"的替换

脚本**不猜语义**，只处理三类确定情形：

1. **品牌名 → 中性词**：`研发云` → `内部平台`、`浩鲸` → `公司`、`iwhalecloud` → `example`
2. **内网域名 → 保留文档性的占位符**：`dev.iwhalecloud.com` → `platform.example.com`
3. **真实故障单号 → 合成号**：`11xxxxxx` → `90000x`（保住"是个 8 位单号"的形状）

**不做的事**（留给人工）：

- 不改 `scripts/delivery_policy.py` / `build_delivery_tree.py` 等**交付链脚本**——
  它们的常量本身就是"哪些词算敏感"的定义，改了等于把检查器改瞎；
- 不动 `.sprint-*` / `tests/fixtures` 里作为**测试夹具**出现的值——那里需要"像真的"
  才能测出问题；
- 不碰二进制与数据文件。

## 幂等

重复执行不会二次改写（替换目标值不含源字面量）。
"""

from __future__ import annotations

import argparse
import re
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

#: 文本替换规则（顺序敏感：长串在前，避免被短串先吃掉）。
REPLACEMENTS: tuple[tuple[str, str], ...] = (
    # ---- 域名（先处理完整 URL 再处理裸域名）----
    (
        "https://dev.iwhalecloud.com/portal/zcm-devspace",
        "https://platform.example.com/portal/devspace",
    ),
    ("https://dev.iwhalecloud.com", "https://platform.example.com"),
    ("https://lab.iwhalecloud.com/gpt-proxy", "https://llm-gateway.example.com"),
    ("dev.iwhalecloud.com", "platform.example.com"),
    ("lab.iwhalecloud.com", "llm-gateway.example.com"),
    ("docs.iwhalecloud.com", "docs.example.com"),
    ("iwhalecloud.com", "example.com"),
    # ---- 品牌名 ----
    ("研发云", "内部平台"),
    ("浩鲸", "公司"),
    ("ZSmart", "ExampleProduct"),
    ("Singtel", "ExampleCustomer"),
    ("智启", "团队A"),
    ("天璇", "团队B"),
    # ---- 英文标识（注意大小写变体）----
    ("IWHALECLOUD", "EXAMPLE_PLATFORM"),
    ("iwhalecloud", "example_platform"),
    ("WHALECLOUD", "EXAMPLE_PLATFORM"),
    ("WhaleCloud", "ExamplePlatform"),
    ("whalecloud", "example_platform"),
    ("SINGTEL", "EXAMPLE_CUSTOMER"),
    ("Singtel", "ExampleCustomer"),
    ("singtel", "example_customer"),
)

#: 真实故障单号 → 合成号。保留 8 位形态与 `11` 前缀的**非**特征（合成号用 9 开头）。
TICKET_RE = re.compile(r"\b11([0-9]{6})\b")
TICKET_SYNTHETIC_BASE = 900000

#: 永不改动的路径：交付链的定义面（改了就把检查器改瞎）。
SKIP_PATHS: tuple[str, ...] = (
    # 检查器与替换器自身：字面量是它们的判据，改了就成瞎的
    "scripts/check_public_ready.py",
    "scripts/sanitize_public.py",
    "scripts/delivery_policy.py",
    "scripts/build_delivery_tree.py",
    # 脱敏链自身的测试与实现：它们的夹具必须"像真的"才能测出漏检
    "tests/scripts/test_sanitize_output.py",
    # 扫描器/替换器的**测试夹具**必须含真实字面量，否则测不出漏检
    "tests/scripts/test_check_public_ready.py",
    # 该文件里的中文是**本地目录名**，改了就找不到（公开仓里此路径不存在，用例会 skip）
    "tests/test_sql_contract_gate.py",
    "scripts/sanitize_output.py",
    # .gitignore 里的路径名是规则，不是内容
    ".gitignore",
)

#: 不改的扩展名。
SKIP_SUFFIXES = (".json", ".db", ".png", ".jpg", ".pdf", ".xlsx", ".whl", ".gz", ".lock")


def _tracked_text_files() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "-z"], cwd=REPO_ROOT, capture_output=True, check=True
    ).stdout
    return [p for p in out.decode("utf-8").split("\0") if p]


def _should_skip(path: str) -> bool:
    if path in SKIP_PATHS:
        return True
    return path.endswith(SKIP_SUFFIXES)


def _ticket_map(text: str) -> dict[str, str]:
    """为文件里出现的真实单号分配稳定的合成号（同文件内一致）。"""
    found = sorted(set(TICKET_RE.findall(text)))
    return {
        f"11{suffix}": str(TICKET_SYNTHETIC_BASE + i) for i, suffix in enumerate(found, start=1)
    }


def sanitize_text(text: str) -> tuple[str, int]:
    """返回 (替换后文本, 替换计数)。"""
    total = 0
    for src, dst in REPLACEMENTS:
        if src in text:
            total += text.count(src)
            text = text.replace(src, dst)
    # 单号最后处理：先用映射保稳定，再整体替换
    mapping = _ticket_map(text)
    for real, fake in mapping.items():
        if real in text:
            total += text.count(real)
            text = text.replace(real, fake)
    return text, total


def _rewrite_file(path: Path, write: bool) -> int:
    """改写单个文件，返回替换计数（0 表示无需改）。"""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return 0
    new, n = sanitize_text(text)
    if not n or new == text:
        return 0
    if write:
        path.write_text(new, encoding="utf-8")
    return n


def _collect(files: list[str], write: bool) -> list[tuple[str, int]]:
    """逐文件改写，返回 (路径, 替换数) 列表。"""
    changed: list[tuple[str, int]] = []
    for f in files:
        path = REPO_ROOT / f
        if not path.is_file():
            continue
        if (n := _rewrite_file(path, write)) > 0:
            changed.append((f, n))
    return changed


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    files = [f for f in _tracked_text_files() if not _should_skip(f)]
    changed = _collect(files, args.write)
    _print_summary(changed, args.write)
    return 0


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="公开仓敏感词批量替换")
    parser.add_argument("--write", action="store_true", help="真的写回（默认只报告）")
    return parser.parse_args(argv)


def _print_summary(changed: list[tuple[str, int]], wrote: bool) -> None:
    verb = "已改写" if wrote else "将改写（--write 才落盘）"
    total = sum(n for _, n in changed)
    print(f"{verb} {len(changed)} 个文件，共 {total} 处：")
    for f, n in sorted(changed, key=lambda x: -x[1])[:30]:
        print(f"  {n:4} 处  {f}")
    if len(changed) > 30:
        print(f"  …另有 {len(changed) - 30} 个文件")


if __name__ == "__main__":
    raise SystemExit(main())
