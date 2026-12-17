"""DDL 确定性解析器（REQ-3，#51 分析面）。

对 `SqlScript` 列表做**确定性**语句归类，输出 `SqlChangeSummary`：
类别计数（11 枚举）、涉及表/列（尽力而为的正则提取）、回滚脚本计数、语句总数。

切分算法（设计 §5 R-7 落定，顺序不可换）：
1. 单遍扫描同时剥注释（`--` 行注释与 `/* */` 块注释）并遮蔽字符串字面量
   （单/双引号，字面量内文本替换为空格——**注释与字面量内的伪 DDL 不参与匹配**）；
2. 按 `;` 切分；BEGIN..END 块（PL/SQL）内的分号不切，整块归 `other`。

**边界声明**：
- 本解析器**不判定"收窄方向"**（如 varchar→int 是否收窄）：没有旧 schema 基准，
  任何此类判定都是猜测；方向语义归 LLM 通道结合变更上下文分析。
- 方言只覆盖 ANSI/MySQL/Oracle 常见形态，复杂方言语义分析归 LLM 通道，
  兜底类别 `other`。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from src.core.task_models import SqlScript


class SqlStatementCategory(str, Enum):
    """DDL/DML 语句类别（11 枚举，规范面规则引用此全集）。"""

    ADD_COLUMN = "add_column"
    MODIFY_COLUMN = "modify_column"
    ALTER_TYPE = "alter_type"
    DROP_COLUMN = "drop_column"
    CREATE_INDEX = "create_index"
    DROP_INDEX = "drop_index"
    ADD_CONSTRAINT = "add_constraint"
    UPDATE_BACKFILL = "update_backfill"
    CREATE_TABLE = "create_table"
    DROP_TABLE = "drop_table"
    OTHER = "other"


class SqlChangeSummary(BaseModel):
    """SQL 脚本解析摘要（对外载荷唯一可见的 SQL 证据形态，R-6 脱敏口径）。"""

    category_counts: dict[str, int] = Field(default_factory=dict, description="类别→语句数")
    tables: list[str] = Field(default_factory=list, description="涉及的表名（去重排序）")
    columns: list[str] = Field(default_factory=list, description="涉及的列名（去重排序）")
    rollback_count: int = Field(default=0, description="回滚脚本数（不计入类别解析）")
    statement_count: int = Field(default=0, description="参与解析的语句总数")


#: 语句归类规则：**有序**，先命中先得（ADD CONSTRAINT 必须先于 ADD COLUMN 判定，
#: DROP COLUMN 必须先于以 DROP 开头的其它语句形态）。
_CLASSIFY_RULES: tuple[tuple[SqlStatementCategory, re.Pattern[str]], ...] = (
    (SqlStatementCategory.CREATE_TABLE, re.compile(r"^CREATE\s+(UNIQUE\s+)?TABLE\b", re.I)),
    (SqlStatementCategory.CREATE_INDEX, re.compile(r"^CREATE\s+(UNIQUE\s+)?INDEX\b", re.I)),
    # ALTER TABLE t ADD [UNIQUE] INDEX/KEY idx (...) —— 语义即建索引，归 create_index。
    # 必须排在 ADD_CONSTRAINT 之前，使"ADD UNIQUE INDEX/KEY"优先命中索引分支
    # （'ADD UNIQUE (col)' 无 INDEX/KEY 后缀仍落 ADD_CONSTRAINT，保持约束语义）。
    # 修复 #73 DB 强化逻辑拿不到索引信号的缺陷（此前落到 other）。
    (
        SqlStatementCategory.CREATE_INDEX,
        re.compile(r"\bADD\s+(?:UNIQUE\s+)?(?:INDEX|KEY)\b", re.I),
    ),
    (SqlStatementCategory.DROP_TABLE, re.compile(r"^DROP\s+TABLE\b", re.I)),
    (SqlStatementCategory.DROP_INDEX, re.compile(r"^DROP\s+INDEX\b", re.I)),
    (SqlStatementCategory.DROP_COLUMN, re.compile(r"\bDROP\s+COLUMN\b", re.I)),
    (
        SqlStatementCategory.ADD_CONSTRAINT,
        # 走查修复（tech-R2）：UNIQUE/CHECK 也归约束，防被 ADD_COLUMN 兜底误吞；
        # 注意 ADD INDEX/KEY 已由上方 CREATE_INDEX 规则先行命中，不会落到这里。
        re.compile(r"\bADD\s+(?:CONSTRAINT|PRIMARY\s+KEY|FOREIGN\s+KEY|UNIQUE|CHECK)\b", re.I),
    ),
    # PostgreSQL 形态：ALTER TABLE t ALTER COLUMN c TYPE <type>
    (SqlStatementCategory.ALTER_TYPE, re.compile(r"\bALTER\s+COLUMN\s+\S+\s+TYPE\b", re.I)),
    # Oracle/MySQL 形态：ALTER TABLE t MODIFY [COLUMN] c <type>
    (SqlStatementCategory.MODIFY_COLUMN, re.compile(r"\bMODIFY\s+(?:COLUMN\s+)?[`\"\[]?\w", re.I)),
    # 走查修复（tech-R2）：约束/索引关键词先于列兜底排除，防 ADD CHECK/UNIQUE/KEY
    # 被误归 add_column 污染类别计数（applies_to 对齐的下游）
    (
        SqlStatementCategory.ADD_COLUMN,
        # 走查修复（tech-R2）：COLUMN 关键字形态恒为加列（单列分支）；裸形态才
        # 排除约束/索引关键词——防 ADD CHECK/UNIQUE/KEY 被兜底误吞污染类别计数
        re.compile(
            r"\bADD\s+(?:COLUMN\s+[`\"\[]?\w"
            r"|(?!COLUMN\b|CONSTRAINT\b|PRIMARY\b|FOREIGN\b|UNIQUE\b|CHECK\b|INDEX\b|KEY\b|FULLTEXT\b|SPATIAL\b)[`\"\[]?\w)",
            re.I,
        ),
    ),
    (SqlStatementCategory.UPDATE_BACKFILL, re.compile(r"^UPDATE\s+\S+\s+SET\b", re.I)),
)

#: 表名提取（尽力而为）：ALTER/CREATE/DROP TABLE 与 UPDATE ... SET
_TABLE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bALTER\s+TABLE\s+[`\"\[]?(\w+)", re.I),
    re.compile(r"\bCREATE\s+(?:UNIQUE\s+)?TABLE\s+[`\"\[]?(\w+)", re.I),
    re.compile(r"\bDROP\s+TABLE\s+[`\"\[]?(\w+)", re.I),
    re.compile(r"\bUPDATE\s+[`\"\[]?(\w+)\s+SET\b", re.I),
)

#: 列名提取（尽力而为），仅对列级类别执行
_COLUMN_PATTERNS: dict[SqlStatementCategory, tuple[re.Pattern[str], ...]] = {
    SqlStatementCategory.ADD_COLUMN: (
        re.compile(r"\bADD\s+COLUMN\s+[`\"\[]?(\w+)", re.I),
        # 无 COLUMN 关键字形态（ADD age INT）；排除 COLUMN 关键字本身
        re.compile(r"\bADD\s+(?!COLUMN\b)[`\"\[]?(\w+)\s+\w", re.I),
    ),
    SqlStatementCategory.MODIFY_COLUMN: (
        re.compile(r"\bMODIFY\s+(?:COLUMN\s+)?[`\"\[]?(\w+)", re.I),
    ),
    SqlStatementCategory.ALTER_TYPE: (
        re.compile(r"\bALTER\s+COLUMN\s+[`\"\[]?(\w+)\s+TYPE\b", re.I),
    ),
    SqlStatementCategory.DROP_COLUMN: (re.compile(r"\bDROP\s+COLUMN\s+[`\"\[]?(\w+)", re.I),),
}


def _consume_line_comment(sql: str, i: int) -> int:
    """跳过一条 `--` 行注释，返回换行符位置（调用方不产出任何字符）。"""
    n = len(sql)
    while i < n and sql[i] != "\n":
        i += 1
    return i


def _consume_block_comment(sql: str, i: int) -> int:
    """跳过一条 `/* */` 块注释，返回 `*/` 之后的位置（未闭合则到串尾）。"""
    n = len(sql)
    i += 2
    while i + 1 < n and not (sql[i] == "*" and sql[i + 1] == "/"):
        i += 1
    return i + 2


def _consume_quoted(sql: str, i: int, quote: str, out: list[str]) -> tuple[int, str | None]:
    """消费一个引号内的字符，返回 `(新下标, 新 quote 状态)`。

    引号内的文本替换为空格（保持语句骨架，如 ``UPDATE t SET c = ''`` 仍可命中
    UPDATE 规则），但字面量内的伪 DDL 不再参与匹配。
    """
    ch = sql[i]
    nxt = sql[i + 1] if i + 1 < len(sql) else ""
    if ch == "\\" and nxt:
        # 走查修复（tech-R2）：MySQL 反斜杠转义（\'/\"）——转义对不闭合引号，
        # 否则 'it\'s' 会提前闭合、其后的真实 DDL 被整体遮蔽成漏报
        out.append("  ")
        return i + 2, quote
    if ch == quote:
        out.append(ch)
        return i + 1, None
    out.append(" ")
    return i + 1, quote


def _is_line_comment(sql: str, i: int) -> bool:
    """`--` 行注释起始。"""
    return sql[i] == "-" and _peek(sql, i + 1) == "-"


def _is_block_comment(sql: str, i: int) -> bool:
    """`/*` 块注释起始。"""
    return sql[i] == "/" and _peek(sql, i + 1) == "*"


def _peek(sql: str, i: int) -> str:
    """取下标处字符；越界返回空串。"""
    return sql[i] if i < len(sql) else ""


def _advance_one(sql: str, i: int, quote: str | None, out: list[str]) -> tuple[int, str | None]:
    """消费当前位置的一个"语法单元"，返回 `(新下标, 新 quote 状态)`。

    四种形态：引号内字符 / 开引号 / 注释（行 or 块）/ 普通字符。
    """
    if quote is not None:
        return _consume_quoted(sql, i, quote, out)
    if sql[i] in ("'", '"'):
        out.append(sql[i])
        return i + 1, sql[i]
    if _is_line_comment(sql, i):
        return _consume_line_comment(sql, i), None
    if _is_block_comment(sql, i):
        out.append(" ")
        return _consume_block_comment(sql, i), None
    out.append(sql[i])
    return i + 1, None


def _strip_comments_and_mask_literals(sql: str) -> str:
    """单遍扫描：剥注释（换为空格）+ 遮蔽字符串字面量内文本。

    字面量内文本替换为空格而非删除：保持语句骨架（如 ``UPDATE t SET c = ''``
    仍可命中 UPDATE 规则），但字面量内的伪 DDL 不再参与匹配。
    """
    out: list[str] = []
    i = 0
    quote: str | None = None
    while i < len(sql):
        i, quote = _advance_one(sql, i, quote, out)
    return "".join(out)


def _keyword_count(text: str, word: str) -> int:
    """词边界关键词计数（裸子串会把 ``begin_date`` 误认成 BEGIN）。"""
    return len(re.findall(rf"\b{word}\b", text, re.I))


def _split_statements(cleaned: str) -> list[str]:
    """按 `;` 切分；BEGIN..END 块内的分号不切（PL/SQL 整块返回，归类时归 other）。"""
    statements: list[str] = []
    buffer = ""
    for piece in cleaned.split(";"):
        buffer = piece if not buffer else f"{buffer};{piece}"
        # BEGIN 尚未被同块 END 平衡 → 继续吞并后续分片
        if _keyword_count(buffer, "BEGIN") > _keyword_count(buffer, "END"):
            continue
        statements.append(buffer)
        buffer = ""
    if buffer.strip():
        statements.append(buffer)
    return statements


def _classify(statement: str) -> SqlStatementCategory:
    """按有序规则归类单条语句；PL/SQL 块与未命中形态兜底 other。"""
    normalized = re.sub(r"\s+", " ", statement.strip())
    if re.match(r"^(DECLARE|BEGIN)\b", normalized, re.I):
        return SqlStatementCategory.OTHER
    for category, pattern in _CLASSIFY_RULES:
        if pattern.search(normalized):
            return category
    return SqlStatementCategory.OTHER


def _extract_tables(statement: str, tables: set[str]) -> None:
    for pattern in _TABLE_PATTERNS:
        for match in pattern.finditer(statement):
            tables.add(match.group(1).lower())


def _extract_columns(statement: str, category: SqlStatementCategory, columns: set[str]) -> None:
    for pattern in _COLUMN_PATTERNS.get(category, ()):
        for match in pattern.finditer(statement):
            columns.add(match.group(1).lower())


def _is_rollback_flag(value: str) -> bool:
    """isRollBack 的"真"判定：契约语义为 "Y"/"y"/true。"""
    return str(value).strip().lower() in {"y", "true"}


def _accumulate_statements(
    cleaned: str,
    category_counts: dict[str, int],
    tables: set[str],
    columns: set[str],
) -> int:
    """把一段已清洗 SQL 切成语句并累加计数/表/列，返回语句条数。"""
    counted = 0
    for statement in _split_statements(cleaned):
        text = statement.strip()
        if not text:
            continue
        category = _classify(text)
        category_counts[category.value] += 1
        counted += 1
        _extract_tables(text, tables)
        _extract_columns(text, category, columns)
    return counted


@dataclass(frozen=True)
class _ParsedScript:
    """单个脚本的解析结果：回滚 / 空 / 可解析三种互斥形态。

    `is_rollback=True` 时 content 恒为 None——回滚脚本不进类别解析。
    """

    is_rollback: bool
    content: str | None


def _classify_script(script: SqlScript) -> _ParsedScript:
    """把脚本归为回滚 / 空 / 可解析三态之一。"""
    if _is_rollback_flag(script.is_rollback):
        return _ParsedScript(is_rollback=True, content=None)
    content = script.sql_content
    if not content or not content.strip():
        return _ParsedScript(is_rollback=False, content=None)
    return _ParsedScript(is_rollback=False, content=content)


def parse_sql_scripts(scripts: list[SqlScript]) -> SqlChangeSummary:
    """解析脚本列表，输出确定性 `SqlChangeSummary`。

    isRollBack 为真（"Y"/"y"/true）的脚本**不参与**类别解析，仅计入
    ``rollback_count``——回滚脚本是对引入变更的抵消，混入会让"引入了什么"
    失真。空脚本（无 sql_content）静默跳过。
    """
    category_counts = {category.value: 0 for category in SqlStatementCategory}
    tables: set[str] = set()
    columns: set[str] = set()
    rollback_count = 0
    statement_count = 0

    for script in scripts:
        parsed = _classify_script(script)
        rollback_count += parsed.is_rollback
        if parsed.content is None:
            continue
        cleaned = _strip_comments_and_mask_literals(parsed.content)
        statement_count += _accumulate_statements(cleaned, category_counts, tables, columns)

    return SqlChangeSummary(
        category_counts=category_counts,
        tables=sorted(tables),
        columns=sorted(columns),
        rollback_count=rollback_count,
        statement_count=statement_count,
    )


#: prompt 注入的每脚本原文截断预算（设计 R-8：每脚本原文头部 ≤2000 字符）
SCRIPT_HEAD_CHARS = 1900  # 走查 arch-R2-2：脚本单段独立注入后仍留 ~100 字符余量给段头


def _summary_line(summary: SqlChangeSummary) -> str:
    """解析摘要那一行（类别计数 / 表 / 列 / 回滚数 + 类别全集说明）。"""
    return (
        f"解析摘要：语句 {summary.statement_count} 条（{_counts_text(summary.category_counts)}）；"
        f"涉及表：{_join_or_none(summary.tables)}；"
        f"涉及列：{_join_or_none(summary.columns)}；"
        f"回滚脚本 {summary.rollback_count} 条。"
        "类别全集：add_column/modify_column/alter_type/drop_column/create_index/"
        "drop_index/add_constraint/update_backfill/create_table/drop_table/other"
    )


def _join_or_none(values: Iterable[str]) -> str:
    return "、".join(values) or "无"


def _counts_text(counts: Mapping[str, int]) -> str:
    """`{类别: 条数}` → `类别×条数、…`（零计数的类别不打印）。"""
    return _join_or_none([f"{key}×{value}" for key, value in counts.items() if value])


def _script_line(index: int, script: SqlScript) -> str:
    """单个脚本的行：段头元数据 + 头部原文（截断到 `SCRIPT_HEAD_CHARS`）。"""
    rollback = "Y" if _is_rollback_flag(script.is_rollback) else "N"
    head = (script.sql_content or "")[:SCRIPT_HEAD_CHARS]
    return f"【脚本{index}】db_type={script.db_type or '未知'} isRollBack={rollback}\n{head}"


def build_sql_evidence_text(
    scripts: Sequence[SqlScript],
    summary: SqlChangeSummary | None,
) -> str:
    """组装数据库脚本证据段文本（reasoning/labeling prompt 与 Delphi 结论复审共用）。

    内容 = 段标题 + ``sql_change_summary`` 摘要（类别计数/表/列/回滚计数）
    + 每脚本头部 ``SCRIPT_HEAD_CHARS`` 字符原文。``scripts`` 为空且 summary
    为 None 时返回**空串**——缺失属常态，调用方据此不注入空段（与截图
    证据段同纪律：渲染空段会诱导「脚本未提供」类误判）。

    脱敏边界（设计 R-6）：本函数只服务 LLM prompt（内网端点）与本地调试，
    返回值**不得**进对外载荷（JSON/HTML）——外发只出 ``sql_change_summary``
    与 ``sql_probe_chain``。
    """
    if not scripts and summary is None:
        return ""
    parts: list[str] = ["数据库脚本证据"]
    if summary is not None:
        parts.append(_summary_line(summary))
    parts.extend(_script_line(i, script) for i, script in enumerate(scripts, 1))
    return "\n".join(parts)
