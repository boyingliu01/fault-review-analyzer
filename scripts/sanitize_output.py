#!/usr/bin/env python
"""output/ 产物脱敏导出——落实 AGENTS.md "output/ 目录内容分享前需脱敏"。

把源目录中的文本产物按以下规则脱敏后复制到导出目录，不改动原始文件:

  1. 真实故障单号 (8 位 11xxxxxx) -> 顺序映射到 --id-base 起 (默认 90010001，
     避开 docs 静态映射段 90000001..90000039；同号同映射，保持"同一单复发"
     的关联语义；映射表仅打印到本机终端，不写入导出物)
  2. 内网域名 -> your-rdev-platform.example.com (--inner-domains 或
     SANITIZE_INNER_DOMAINS 注入, 逗号分隔; 完整域与裸子域形态均命中;
     脚本不内置任何真实域名)
  3. 邮箱 -> <redacted>@example.com (example.com / example.org 精确域白名单保留)
  4. 私网 IP (10/172.16-31/192.168) -> <private-ip> (127.0.0.1 等回环保留)
  5. 客户名 -> Customer (SANITIZE_CUSTOMER_NAMES 环境变量或 --customer-names，
     逗号分隔，大小写不敏感、词边界匹配；不内置任何客户名)
  6. 通用关键词 -> *** (--keywords，逗号分隔)

二进制/未知扩展名/非 UTF-8 文件跳过并计数，不做脱敏。
脱敏原则: 宁可多脱(数字语义受损可审计)，不可漏脱(单号/域名泄露不可逆)。

用法:
    python scripts/sanitize_output.py                      # output/ -> output-sanitized/
    python scripts/sanitize_output.py --src output --out-dir share
    python scripts/sanitize_output.py --customer-names "Foo,Bar" --keywords "proj-x"

退出码: 0 成功(含零命中)；1 源目录不存在等参数错误。
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).parent.parent

# 视为文本产物的扩展名；其余(图片/xlsx/pdf 等)跳过。
TEXT_EXTS = {
    ".md",
    ".txt",
    ".json",
    ".csv",
    ".html",
    ".htm",
    ".xml",
    ".yaml",
    ".yml",
    ".log",
}

# 内网域名占位(与 .env.example 一致); 真实域名列表经参数/环境注入, 不内置
_INNER_ENDPOINT_PLACEHOLDER = "your-rdev-platform.example.com"

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_EMAIL_KEEP_DOMAINS = ("example.com", "example.org")
# 点号邻接逃逸: 尾锚 (?![\d.]) 会漏 "10.0.0.1.png"('.png' 前导点),
# 头锚 (?<![\d.]) 会漏 ".10.0.0.1"(前导点); 且 \b 在中文邻接时失效
# (Python re 中文属 \w)。改为: 头部排除"数字"与"数字.点"(版本号
# 1.10.1.2.3 不误伤), 尾部仅排除数字("10.0.0.1.png" 命中, 宁可多脱)。
_PRIVATE_IP_RE = re.compile(
    r"(?<!\d)(?<!\d\.)(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}"
    r"|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}"
    r"|192\.168\.\d{1,3}\.\d{1,3})(?!\d)"
)
# \b 在中文邻接时失效(Python re 中文属 \w), 故用非数字锚定:
# "单11223344"须命中, "123456789011"等长数字内部不得命中。
_FAULT_ID_RE = re.compile(r"(?<!\d)11\d{6}(?!\d)")


@dataclass
class SanitizeReport:
    """单文件脱敏统计(按规则名计数)。"""

    replacements: Counter[str] = field(default_factory=Counter)

    @property
    def total(self) -> int:
        return sum(self.replacements.values())


class Sanitizer:
    """按规则集对文本脱敏；故障单号映射在实例生命周期内保持一致。"""

    def __init__(
        self,
        customer_names: list[str] | None = None,
        keywords: list[str] | None = None,
        inner_domains: list[str] | None = None,
        id_base: int = 90010001,
    ) -> None:
        self.id_base = id_base
        self.id_map: dict[str, int] = {}
        self._customer_re: re.Pattern[str] | None = self._alternation_re(
            customer_names, re.IGNORECASE
        )
        self._keyword_re: re.Pattern[str] | None = self._alternation_re(keywords, 0)
        self._inner_domain_re: re.Pattern[str] | None = self._domain_alternation(inner_domains)
        self._email_kept = 0

    @staticmethod
    def _forms_of_domain(d: str) -> list[str]:
        """单个域的两种命中形态：完整域，以及去掉 TLD 后的裸子域。"""
        escaped = [re.escape(d)]
        bare = d.rsplit(".", 1)[0]
        if bare and bare != d:
            escaped.append(re.escape(bare))
        return escaped

    @staticmethod
    def _domain_parts(domains: list[str] | None) -> list[str]:
        """把内网域列表转成转义后的交替片段（每域 1-2 个形态）。"""
        cleaned = [x.strip().lower() for x in (domains or [])]
        return [f for d in set(filter(None, cleaned)) for f in Sanitizer._forms_of_domain(d)]

    @staticmethod
    def _domain_alternation(domains: list[str] | None) -> re.Pattern[str] | None:
        """把内网域列表编译为交替正则；完整域与裸子域(去 TLD)形态均命中。"""
        return Sanitizer._compile_longest_first(Sanitizer._domain_parts(domains), re.IGNORECASE)

    @staticmethod
    def _compile_longest_first(parts: list[str], flags: int = 0) -> re.Pattern[str] | None:
        """把已转义的片段按长优先排序后编译；空表返回 None。"""
        if not parts:
            return None
        ordered = sorted(parts, key=len, reverse=True)
        return re.compile("|".join(ordered), flags)

    @staticmethod
    def _alternation_re(words: list[str] | None, flags: int) -> re.Pattern[str] | None:
        """把词表编译为子串交替正则；长词优先，空表返回 None。

        不加词边界: Python re 中中文属 \\w, 词边界会让紧贴中文的客户名漏脱
        (如"对接FooBar系统")；脱敏原则宁可多脱, 故用子串匹配。
        """
        cleaned = {w.strip() for w in (words or []) if w.strip()}
        return Sanitizer._compile_longest_first([re.escape(w) for w in cleaned], flags)

    def _map_fault_id(self, match: re.Match[str]) -> str:
        raw = match.group(0)
        if raw not in self.id_map:
            self.id_map[raw] = self.id_base + len(self.id_map)
        return str(self.id_map[raw])

    def _mask_email(self, match: re.Match[str]) -> str:
        raw = match.group(0)
        domain = raw.split("@", 1)[1].lower()
        if domain in _EMAIL_KEEP_DOMAINS:
            self._email_kept += 1
            return raw
        return "<redacted>@example.com"

    def sanitize_text(self, text: str) -> tuple[str, SanitizeReport]:
        """对文本应用全部规则，返回(脱敏后文本, 统计)。"""
        report = SanitizeReport()
        if self._customer_re is not None:
            text, n = self._customer_re.subn("Customer", text)
            report.replacements["customer"] += n
        if self._keyword_re is not None:
            text, n = self._keyword_re.subn("***", text)
            report.replacements["keyword"] += n
        if self._inner_domain_re is not None:
            text, n = self._inner_domain_re.subn(_INNER_ENDPOINT_PLACEHOLDER, text)
            report.replacements["endpoint"] += n
        text, n_total = _EMAIL_RE.subn(self._mask_email, text)
        report.replacements["email"] += n_total - self._email_kept
        self._email_kept = 0
        text, n = _PRIVATE_IP_RE.subn("<private-ip>", text)
        report.replacements["private_ip"] += n
        text, n = _FAULT_ID_RE.subn(self._map_fault_id, text)
        report.replacements["fault_id"] += n
        return text, report


def _skip_reason(path: Path) -> str | None:
    """该文件该被跳过时返回原因（用于打印），否则返回 None。"""
    if path.suffix.lower() not in TEXT_EXTS:
        return "非文本"
    try:
        path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        return "非UTF-8"
    return None


def _sanitize_one(
    path: Path, src: Path, out_dir: Path, sanitizer: Sanitizer
) -> tuple[str, Counter[str]] | None:
    """脱敏并写出单个文件；跳过时返回 None。"""
    rel = path.relative_to(src)
    reason = _skip_reason(path)
    if reason is not None:
        print(f"  跳过({reason}): {rel.as_posix()}")
        return None
    new_text, rep = sanitizer.sanitize_text(path.read_bytes().decode("utf-8"))
    dest = out_dir / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(new_text, encoding="utf-8")
    if rep.total:
        detail = ", ".join(f"{k}={v}" for k, v in sorted(rep.replacements.items()))
        print(f"  已脱敏: {rel.as_posix()} ({detail})")
    return rel.as_posix(), rep.replacements


def sanitize_tree(src: Path, out_dir: Path, sanitizer: Sanitizer) -> tuple[int, int, Counter[str]]:
    """遍历 src，文本文件脱敏后按相对结构复制到 out_dir。

    返回 (已处理文件数, 跳过文件数, 全局替换计数)。
    """
    total: Counter[str] = Counter()
    done = skipped = 0
    for path in sorted(src.rglob("*")):
        if not path.is_file():
            continue
        result = _sanitize_one(path, src, out_dir, sanitizer)
        if result is None:
            skipped += 1
            continue
        done += 1
        total.update(result[1])
    return done, skipped, total


def _split_env(cli_value: str, env_name: str) -> list[str]:
    """命令行逗号列表 + 环境变量逗号列表合并去空项。"""
    items = [w for w in cli_value.split(",") if w.strip()]
    items += [w for w in os.environ.get(env_name, "").split(",") if w.strip()]
    return items


def _print_totals(done: int, skipped: int, total: Counter[str], sanitizer: Sanitizer) -> None:
    print(f"完成: {done} 个文件已脱敏, {skipped} 个跳过, 共替换 {sum(total.values())} 处")
    if total:
        detail = ", ".join(f"{k}={v}" for k, v in sorted(total.items()))
        print(f"  明细: {detail}")
    if sanitizer.id_map:
        print("故障单号映射(仅本机留存, 勿随导出物分享):")
        for raw, fake in sorted(sanitizer.id_map.items(), key=lambda kv: kv[1]):
            print(f"  {raw} -> {fake}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="output/ 产物脱敏导出(分享前脱敏)")
    parser.add_argument("--src", type=Path, default=ROOT / "output", help="源目录(默认 output/)")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=ROOT / "output-sanitized",
        help="导出目录(默认 output-sanitized/)",
    )
    parser.add_argument(
        "--customer-names",
        default="",
        help="逗号分隔客户名 -> Customer(也可用 SANITIZE_CUSTOMER_NAMES)",
    )
    parser.add_argument(
        "--inner-domains",
        default="",
        help="逗号分隔内网域名 -> 占位域(也可用 SANITIZE_INNER_DOMAINS); 脚本不内置真实域名",
    )
    parser.add_argument("--keywords", default="", help="逗号分隔关键词 -> ***")
    parser.add_argument(
        "--id-base", type=int, default=90010001, help="故障单号映射起始占位号(默认避开 docs 静态段)"
    )
    args = parser.parse_args(argv)

    if not args.src.is_dir():
        print(f"错误: 源目录不存在: {args.src}")
        return 1

    sanitizer = Sanitizer(
        customer_names=_split_env(args.customer_names, "SANITIZE_CUSTOMER_NAMES"),
        keywords=[w for w in args.keywords.split(",") if w.strip()],
        inner_domains=_split_env(args.inner_domains, "SANITIZE_INNER_DOMAINS"),
        id_base=args.id_base,
    )
    print(f"脱敏导出: {args.src} -> {args.out_dir}")
    done, skipped, total = sanitize_tree(args.src, args.out_dir, sanitizer)
    _print_totals(done, skipped, total, sanitizer)
    return 0


if __name__ == "__main__":
    sys.exit(main())
