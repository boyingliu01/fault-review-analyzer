#!/usr/bin/env python3
"""解析浩鲸规范库文本文件，生成结构化 JSON 规范数据。

输出到 data/standards/production/ 目录。

用法:
    python scripts/parse_standards.py
"""

import json
import re
import sys
from collections.abc import Iterator
from pathlib import Path

# 项目根目录
PROJECT_ROOT = Path(__file__).resolve().parent.parent
STANDARDS_TXT = PROJECT_ROOT / "docs" / "规范库内容.txt"
OUTPUT_DIR = PROJECT_ROOT / "data" / "standards" / "production"

sys.path.insert(0, str(PROJECT_ROOT))

# 入库期文本质量告警。它只服务这两个脚本，故不放在 src/（见模块 docstring）。
# 按 `scripts.` 绝对导入（同 build_delivery_tree 的既有写法）：mypy 也认这条路径。
from scripts.standards_text_quality import format_report, summarize_findings  # noqa: E402

# 标题续行起始字符（PDF硬换行截断的强信号，如"必须作"+"为单例复用"）
_CONT_STARTERS = (
    "为",
    "了",
    "的",
    "和",
    "或",
    "与",
    "及",
    "并",
    "在",
    "于",
    "对",
    "将",
    "被",
    "且",
    "，",
    "、",
    "。",
    "；",
    "：",
    ")",
    "）",
)


def _is_break_line(line: str) -> bool:
    """判断是否为规则正文的分界行（不应拼入标题）。"""
    if not line:
        return True
    if line.startswith(
        ("===", "正例", "反例", "说明", "检查工具", "检查⼯具", "故障警示", "浩鲸云")
    ):
        return True
    if re.search(r"【\s*J\d+\s*】", line):
        return True
    return bool(re.match(r"^(2\.\d+)\.\s+\S", line))


_TITLE_CONT_ENDINGS = ("，", "、", ",")


def _needs_join(title: str, nxt_clean: str) -> bool:
    """标题是否需要拼上下一行。

    两个独立信号：标题以分隔符结尾/过短（明显截断），或下一行以续行字开头。
    """
    if title.endswith(_TITLE_CONT_ENDINGS) or len(title) < 10:
        return True
    return bool(nxt_clean) and nxt_clean[0] in _CONT_STARTERS


def _join_one(title: str, nxt_clean: str) -> str:
    """把一行拼进标题：以分隔符结尾的直接接，否则用空格隔开。"""
    if title.endswith(_TITLE_CONT_ENDINGS[:2]):
        return title + nxt_clean
    return title + " " + nxt_clean


def _join_multiline_title(lines: list[str], start: int, title: str) -> tuple[str, int]:
    """拼接PDF提取文本中跨行的规则标题，返回(标题, 额外消费行数)。

    拼接条件（满足其一）：
    1. 标题以逗号/顿号结尾或过短（明显截断）
    2. 下一行以续行字符开头（如"必须作"+"为..."="必须作为..."）
    """
    consumed = 0
    for k in range(1, 3):  # 最多拼接2行
        if start + k >= len(lines):
            break
        nxt = lines[start + k].strip()
        if _is_break_line(nxt):
            break
        nxt_clean = re.sub(r"\s+", " ", nxt)
        if not _needs_join(title, nxt_clean):
            break
        title = _join_one(title, nxt_clean)
        consumed += 1
    return title.strip(), consumed


# 子章节映射: section_number -> (subcategory_name, subcategory_id)
SUBSECTION_MAP: dict[str, tuple[str, str]] = {
    "2.1": ("集合处理", "collection"),
    "2.2": ("并发处理", "concurrency"),
    "2.3": ("控制语句", "control_flow"),
    "2.4": ("异常处理", "exception"),
    "2.5": ("资源管理", "resource"),
    "2.6": ("日志规约", "logging"),
    "2.7": ("其他", "misc"),
}

# 安全篇大章节映射: section_number -> (category_name, subcategory_prefix)
SECURITY_SECTION_MAP: dict[str, tuple[str, str]] = {
    "5": ("数据校验", "input_validation"),
    "6": ("异常行为", "exception"),
    "7": ("I/O操作", "io_security"),
    "8": ("序列化和反序列化", "serialization"),
    "9": ("平台安全", "platform_security"),
    "10": ("运行环境", "runtime_security"),
    "11": ("其他安全规则", "other_security"),
}


_JAVA_RULE_RE = re.compile(r"【\s*(J\d+)\s*】\s*(强制|推荐|参考)[：:]\s*(.*)")
_JAVA_SUBSEC_RE = re.compile(r"^(2\.\d+)\.\s+(.+)")
_JAVA_ID_RE = re.compile(r"【\s*J\d+\s*】")


def _java_stops_content(line: str) -> bool:
    """该行是否终止规则正文的收集（遇到下一个规则/子章节/示例标记）。"""
    if _JAVA_ID_RE.search(line):
        return True
    if _JAVA_SUBSEC_RE.match(line) and "【" not in line:
        return True
    return line.startswith(("正例", "反例", "检查工具", "检查⼯具"))


def _java_content(lines: list[str], start: int, consumed: int) -> str:
    """收集规则标题之后的说明文字，取前三行。"""
    picked: list[str] = []
    for j in range(start, min(start + 14, len(lines))):
        nxt = lines[j].strip()
        if nxt.startswith("==="):
            continue
        if _java_stops_content(nxt):
            break
        if nxt:
            picked.append(nxt)
    return re.sub(r"\s+", " ", " ".join(picked[:3])).strip()


def _java_rule(lines: list[str], i: int, match: re.Match[str], subcategory: str) -> dict:
    """由一条规则匹配结果构造 rule 字典。"""
    rule_id, level = match.group(1), match.group(2)
    title = re.sub(r"\s+", " ", match.group(3).strip()).strip()
    title, consumed = _join_multiline_title(lines, i, title)
    content = _java_content(lines, i + 1 + consumed, consumed)
    return {
        "id": rule_id,
        "category": "Java编码规范",
        "subcategory": subcategory or "其他",
        "title": title,
        "content": content if content else title,
        "level": level,
        "code": rule_id,
        "examples": [],
    }


def _java_subsection(line: str) -> str | None:
    """若该行是 2.x 子章节标题，返回映射后的子类名（未映射返回空串，非标题返回 None）。"""
    m = _JAVA_SUBSEC_RE.match(line)
    if not m or "【" in line:
        return None
    return SUBSECTION_MAP.get(m.group(1), ("", ""))[0]


def _first_time(seen: set[str], rule_id: str) -> bool:
    """该 id 是否首次出现（顺带登记；有些规则在文本中出现两次）。"""
    if rule_id in seen:
        return False
    seen.add(rule_id)
    return True


def _java_step(
    lines: list[str], i: int, subcategory: str, seen: set[str]
) -> tuple[str, dict | None]:
    """处理一行；返回 (新的子类名, 可选的新规则)。"""
    stripped = lines[i].strip()

    # 检测子章节标题: 2.1. 集合处理
    section = _java_subsection(stripped)
    if section is not None:
        return (section or subcategory), None

    # 检测规则: 【J000000】强制：xxx
    rule_match = _JAVA_RULE_RE.search(stripped)
    if not rule_match or not _first_time(seen, rule_match.group(1)):
        return subcategory, None
    return subcategory, _java_rule(lines, i, rule_match, subcategory)


def parse_java_standards(lines: list[str]) -> dict:
    """解析 Java 语言编码规范（编程惯例部分）"""
    rules: list[dict] = []
    current_subcategory = ""
    seen_ids: set[str] = set()

    for i in range(len(lines)):
        current_subcategory, rule = _java_step(lines, i, current_subcategory, seen_ids)
        if rule is not None:
            rules.append(rule)

    return {
        "version": "2.0",
        "category": "java_coding",
        "name": "Java编码规范（浩鲸科技）",
        "description": "浩鲸科技Java语言编码规范，涵盖集合处理、并发编程、控制语句、异常处理、资源管理、日志规约等方面",
        "source": "浩鲸在线规范库",
        "rules": rules,
    }


# 匹配规则标题: "5.1. xxx" 或 "10.3. #xxx"
_SEC_RULE_RE = re.compile(r"^(\d+)\.(\d+)\.\s*(#?)(.+)")
# 匹配大章节标题: "6. 异常行为" 或 "10. 运行环境"
_SEC_SECTION_RE = re.compile(r"^(\d+)\.\s+(\S.+)")
# 用于跳过的非规则行
_SEC_SKIP_RES = (
    re.compile(r"^说明[：:]"),
    re.compile(r"^正例"),
    re.compile(r"^反例"),
    re.compile(r"^例外"),
    re.compile(r"^检查⼯具"),
    re.compile(r"^检查工具"),
)
_SEC_START_MARKERS = ("5. 数据校验", "Java编码规范 -安全篇")


def _sec_start_index(lines: list[str]) -> int | None:
    """定位安全篇正文起点，依次尝试两个标记；都找不到返回 None。

    ⚠️ 哨兵必须取定义域之外的值（`None`），不能用 `0`：
    `start_idx = 0` 曾同时充当"初值"与"未找到"，于是当标记**恰好落在下标 0** 时，
    会被后续的 `if start_idx == 0:` 回退分支当成"没找到"，整段安全篇静默解析成 0 条
    （issue #55；与本仓反复踩的"空结果伪装成正常"同族）。
    """
    for marker in _SEC_START_MARKERS:
        for i, line in enumerate(lines):
            if line.strip() == marker:
                return i
    return None


def _empty_security() -> dict:
    return {
        "version": "2.0",
        "category": "security",
        "name": "Java编码规范-安全篇",
        "rules": [],
    }


def _sec_section(line: str) -> tuple[bool, str]:
    """是��为大章节标题；是则返回 (True, 章号)。

    判定沿用旧口径：`section_pattern` 命中且第 2 组的头 3 个字符里没有 `.`
    ——用于把 "6. 异常行为" 与 "5.1. xxx" 区分开。
    """
    m = _SEC_SECTION_RE.match(line)
    if m and "." not in m.group(2)[:3]:
        return True, m.group(1)
    return False, ""


def _sec_is_faq(title: str) -> bool:
    return "Q1" in title or "Q2" in title or "Q3" in title


def _sec_reject(title: str, major: int) -> bool:
    """该规则标题是否应丢弃（章节越界 / 三级以上编号 / FAQ / 重复）。

    章节越界与三级编号可以合并成一次判定：`re.match(r"^\\d+\\.", title)` 命中的就是
    "5.1.1" 这类三级编号，而 major 越界直接丢。
    """
    if not 5 <= major <= 11:
        return True
    return bool(re.match(r"^\d+\.", title)) or _sec_is_faq(title)


def _norm_space(text: str) -> str:
    """把连续空白压成单空格并去首尾。"""
    return re.sub(r"\s+", " ", text).strip()


def _sec_can_join(line: str) -> bool:
    """该行能否作为标题的续行（非空、非分隔符、不是下一条规则）。"""
    return bool(line) and not line.startswith("===") and not _SEC_RULE_RE.match(line)


def _sec_title(lines: list[str], i: int, raw: str) -> str:
    """清理标题；过短时拼接下一行（PDF 硬换行）。"""
    title = _norm_space(raw)
    if len(title) >= 8 or i + 1 >= len(lines):
        return title
    nxt = lines[i + 1].strip()
    return title + " " + _norm_space(nxt) if _sec_can_join(nxt) else title


def _sec_is_skip(line: str) -> bool:
    """该行是否是应跳过的示例/工具标记行。"""
    return any(p.match(line) for p in _SEC_SKIP_RES)


def _sec_is_code(line: str) -> bool:
    """纯代码行（注释或对象字面量）不计入说明文字。"""
    return line.startswith("//") or line.startswith("{")


def _sec_pick(line: str) -> str | None:
    """把一行转成可收录的说明文字；不收录返回 None。

    `说明：xxx` 要去掉前缀只留正文；其余原样。
    """
    if _sec_is_skip(line):
        if not line.startswith("说明"):
            return None
        return re.sub(r"^说明[：:]\s*", "", line).strip() or None
    return None if _sec_is_code(line) else line


def _sec_headline(line: str) -> bool:
    """该行是否是「另一个标题」——下一条规则或大章节，遇到即停止收集正文。"""
    return bool(_SEC_RULE_RE.match(line)) or _sec_section(line)[0]


def _sec_window(lines: list[str], i: int) -> list[str]:
    """规则正文的搜索窗口（标题后最多 20 行）。"""
    return [ln.strip() for ln in lines[i + 1 : i + 20]]


def _sec_skip_noise(line: str) -> bool:
    """分隔符与空行不参与正文收集。"""
    return not line or line.startswith("===")


def _sec_take(window: list[str]) -> Iterator[str]:
    """窗口里有效正文的行迭代器：跳过噪声行，遇到下一个标题即停。"""
    for nxt in window:
        if _sec_skip_noise(nxt):
            continue
        if _sec_headline(nxt):
            return
        yield nxt


def _sec_collect(window: list[str]) -> list[str]:
    """在窗口内收集至多 3 行说明文字，遇到下一个标题即停。"""
    picked: list[str] = []
    for nxt in _sec_take(window):
        text = _sec_pick(nxt)
        if text is not None:
            picked.append(text)
        if len(picked) >= 3:
            break
    return picked


def _sec_description(lines: list[str], i: int) -> str:
    """收集规则标题之后的说明文字，取前三行。"""
    return _norm_space(" ".join(_sec_collect(_sec_window(lines, i))))


def _sec_rule(lines: list[str], i: int, major: str, title: str, rule_id: str) -> dict:
    """构造一条安全篇规则。"""
    content = _sec_description(lines, i)
    subcategory = SECURITY_SECTION_MAP.get(major, (None, ""))[0]
    return {
        "id": rule_id,
        "category": "security",
        "subcategory": subcategory or "其他",
        "title": title,
        "content": content if content else title,
        "level": "强制",
        "code": rule_id,
        "examples": [],
    }


def _sec_candidate(line: str) -> bool:
    """该行是否是潜在的规则行（跳过噪声行与大章节标题）。"""
    if _sec_skip_noise(line):
        return False
    return not _sec_section(line)[0]


def _sec_step(lines: list[str], i: int, seen: set[str], n_rules: int) -> dict | None:
    """尝试把第 i 行解析成一条规则；不是规则则返回 None。"""
    stripped = lines[i].strip()
    if not _sec_candidate(stripped):
        return None

    rule_match = _SEC_RULE_RE.match(stripped)
    if not rule_match:
        return None
    major = rule_match.group(1)
    title = _sec_title(lines, i, rule_match.group(4).strip())
    if _sec_reject(title, int(major)) or not _first_time(seen, title):
        return None
    return _sec_rule(lines, i, major, title, f"SEC-J{n_rules + 1:05d}")


def parse_security_standards(lines: list[str]) -> dict:
    """解析 Java 编码规范-安全篇

    安全篇使用章节编号格式，每个章节标题就是一条规则：
    - 5.1. 校验跨信任边界传递的不可信数据
    - 5.2. #禁止直接使用不可信数据来拼接SQL语句
    - 6.1. 不要抑制或者忽略已检查异常
    - ...
    大章节: 5=数据校验, 6=异常行为, 7=I/O操作, 8=序列化和反序列化, 9=平台安全, 10=运行环境
    """
    start_idx = _sec_start_index(lines)
    if start_idx is None:
        return _empty_security()

    rules: list[dict] = []
    seen_titles: set[str] = set()
    for i in range(start_idx, len(lines)):
        rule = _sec_step(lines, i, seen_titles, len(rules))
        if rule is not None:
            rules.append(rule)

    return {
        "version": "2.0",
        "category": "security",
        "name": "Java编码规范-安全篇（浩鲸科技）",
        "description": "针对Java编程中的输入校验、异常处理、IO操作、序列化、平台安全与运行安全等安全问题的编码规范",
        "source": "浩鲸在线规范库",
        "rules": rules,
    }


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="解析浩鲸规范库文本，生成结构化JSON")
    parser.add_argument(
        "--input",
        type=Path,
        default=STANDARDS_TXT,
        help="规范库文本文件路径（默认 docs/规范库内容.txt）",
    )
    parser.add_argument(
        "--skip-security",
        action="store_true",
        help="跳过安全篇解析（输入文本不含安全篇时使用，保留现有安全篇JSON）",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=OUTPUT_DIR,
        help="JSON输出目录（默认 data/standards/production）",
    )
    args = parser.parse_args()

    if not args.input.exists():
        print(f"错误: 规范库文件不存在: {args.input}")
        return

    lines = args.input.read_text(encoding="utf-8").splitlines()
    print(f"读取规范库文件: {args.input} ({len(lines)} 行)")

    args.output_dir.mkdir(parents=True, exist_ok=True)

    # 1. 解析 Java 编码规范
    java_data = parse_java_standards(lines)
    java_file = args.output_dir / "java_coding_standards.json"
    java_report = format_report(summarize_findings(java_data["rules"]), java_file.name)
    if java_report:
        print(java_report)
    java_file.write_text(
        json.dumps(java_data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Java编码规范: {len(java_data['rules'])} 条规则 → {java_file}")

    # 2. 解析安全编码规范（可选跳过）
    if args.skip_security:
        print("安全编码规范: 已跳过（--skip-security），保留现有JSON")
        print(f"\n总计: {len(java_data['rules'])} 条Java规则")
        return

    security_data = parse_security_standards(lines)
    security_file = args.output_dir / "security_standards.json"
    security_report = format_report(summarize_findings(security_data["rules"]), security_file.name)
    if security_report:
        print(security_report)
    security_file.write_text(
        json.dumps(security_data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"安全编码规范: {len(security_data['rules'])} 条规则 → {security_file}")

    print(f"\n总计: {len(java_data['rules']) + len(security_data['rules'])} 条规则")
    print(f"输出目录: {args.output_dir}")


if __name__ == "__main__":
    main()
