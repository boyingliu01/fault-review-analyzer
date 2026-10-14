"""DDL 确定性解析器单测（REQ-3/AC-4，#51）。

覆盖：11 枚举正例、三类反例（字面量内伪 DDL / 注释内伪 DDL / PL/SQL 块）、
回滚脚本排除与计数、空列表全零。
"""

import pytest

from src.analysis.sql_change_analyzer import (
    SqlChangeSummary,
    SqlStatementCategory,
    parse_sql_scripts,
)
from src.api.models import SqlScript

CATEGORY_KEYS = {category.value for category in SqlStatementCategory}


def _script(sql: str = "", is_rollback: str = "N") -> SqlScript:
    return SqlScript(sql_content=sql, is_rollback=is_rollback)


class TestElevenCategories:
    """11 枚举正例各 ≥1。"""

    ALL_CATEGORIES_SQL = """
    ALTER TABLE t_user ADD COLUMN age INT;
    ALTER TABLE t_user MODIFY COLUMN age BIGINT;
    ALTER TABLE t_order ALTER COLUMN status TYPE VARCHAR(64);
    ALTER TABLE t_user DROP COLUMN tmp_flag;
    CREATE INDEX idx_user_name ON t_user (name);
    DROP INDEX idx_user_name;
    ALTER TABLE t_user ADD CONSTRAINT pk_user PRIMARY KEY (id);
    UPDATE t_user SET status = 'active' WHERE id = 1;
    CREATE TABLE t_new (id INT PRIMARY KEY);
    DROP TABLE t_old;
    TRUNCATE TABLE t_cache;
    """

    # @test REQ-51-3 数据库模型变更证据（#51/#69）
    # @covers AC-51-4-1
    def test_each_category_counted_once(self) -> None:
        summary = parse_sql_scripts([_script(self.ALL_CATEGORIES_SQL)])

        assert summary.statement_count == 11
        assert set(summary.category_counts) == CATEGORY_KEYS
        for category in SqlStatementCategory:
            assert summary.category_counts[category.value] == 1, category.value

    def test_table_and_column_extraction(self) -> None:
        summary = parse_sql_scripts([_script(self.ALL_CATEGORIES_SQL)])

        assert set(summary.tables) == {"t_user", "t_order", "t_new", "t_old"}
        assert set(summary.columns) == {"age", "status", "tmp_flag"}


class TestNegativeCases:
    """三类反例：字面量/注释内伪 DDL 不计，PL/SQL 块整体归 other。"""

    def test_pseudo_ddl_inside_string_literal_ignored(self) -> None:
        sql = "UPDATE t_user SET remark = 'ALTER TABLE t_user DROP COLUMN secret' WHERE id = 1;"
        summary = parse_sql_scripts([_script(sql)])

        assert summary.statement_count == 1
        assert summary.category_counts["update_backfill"] == 1
        assert summary.category_counts["drop_column"] == 0
        assert summary.columns == []
        assert summary.tables == ["t_user"]

    def test_pseudo_ddl_inside_comments_ignored(self) -> None:
        sql = (
            "-- ALTER TABLE t_user DROP COLUMN ghost_col\n"
            "/* ALTER TABLE t_user ADD COLUMN ghost_col INT */\n"
            "SELECT 1;"
        )
        summary = parse_sql_scripts([_script(sql)])

        assert summary.statement_count == 1
        assert summary.category_counts["other"] == 1
        assert summary.category_counts["drop_column"] == 0
        assert summary.category_counts["add_column"] == 0
        assert summary.columns == []

    def test_plsql_block_is_single_other_statement(self) -> None:
        sql = "BEGIN UPDATE t_user SET status = 'x'; INSERT INTO t_user VALUES (1); END;"
        summary = parse_sql_scripts([_script(sql)])

        assert summary.statement_count == 1
        assert summary.category_counts["other"] == 1
        assert summary.category_counts["update_backfill"] == 0

    def test_block_does_not_swallow_following_statement(self) -> None:
        sql = "BEGIN UPDATE t SET c = 1; END; ALTER TABLE t ADD COLUMN d INT;"
        summary = parse_sql_scripts([_script(sql)])

        assert summary.statement_count == 2
        assert summary.category_counts["other"] == 1
        assert summary.category_counts["add_column"] == 1

    def test_column_named_like_block_keywords_not_treated_as_block(self) -> None:
        """`begin_date`/`end_time` 这类列名不得触发块状态机（词边界计数）。"""
        sql = "ALTER TABLE t ADD COLUMN begin_date DATE; ALTER TABLE t ADD COLUMN end_time DATE;"
        summary = parse_sql_scripts([_script(sql)])

        assert summary.statement_count == 2
        assert summary.category_counts["add_column"] == 2


class TestRollbackExclusion:
    """isRollback=Y 的脚本不参与类别解析、单独计数。"""

    @pytest.mark.parametrize("flag", ["Y", "y", "true"])
    def test_rollback_script_excluded_and_counted(self, flag: str) -> None:
        rollback = _script("ALTER TABLE t_secret DROP COLUMN x;", is_rollback=flag)
        normal = _script("CREATE TABLE t_new (id INT);")

        summary = parse_sql_scripts([rollback, normal])

        assert summary.rollback_count == 1
        assert summary.statement_count == 1
        assert summary.category_counts["create_table"] == 1
        assert summary.category_counts["drop_column"] == 0
        assert summary.tables == ["t_new"]

    def test_no_rollback_scripts_zero_count(self) -> None:
        summary = parse_sql_scripts([_script("CREATE TABLE t_new (id INT);")])

        assert summary.rollback_count == 0


class TestEmptyInput:
    """空列表/空内容 → 全零 summary（含 11 个全零类别键）。"""

    def test_empty_list_all_zero(self) -> None:
        summary = parse_sql_scripts([])

        assert isinstance(summary, SqlChangeSummary)
        assert set(summary.category_counts) == CATEGORY_KEYS
        assert all(count == 0 for count in summary.category_counts.values())
        assert summary.tables == []
        assert summary.columns == []
        assert summary.rollback_count == 0
        assert summary.statement_count == 0

    def test_empty_content_script_skipped(self) -> None:
        summary = parse_sql_scripts([_script("   \n  ")])

        assert summary.statement_count == 0
        assert all(count == 0 for count in summary.category_counts.values())


class TestAlterAddIndex:
    """REQ-5 回归锁：ALTER ... ADD [UNIQUE] INDEX/KEY 归 create_index（此前落 other）。

    @test REQ-5: ALTER ADD INDEX/KEY → CREATE_INDEX
    @covers AC5: ALTER TABLE t ADD INDEX ... 归 create_index（category_counts.create_index>=1）

    12028333 的修复 DDL `ALTER TABLE mcc_offer_fulfill ADD INDEX idx_mof_batch_id_id
    (batch_id, id)` 曾被归 other，导致 #73 DB 强化逻辑拿不到索引信号。
    """

    def test_alter_add_index_is_create_index(self) -> None:
        summary = parse_sql_scripts(
            [_script("ALTER TABLE mcc_offer_fulfill ADD INDEX idx_mof_batch_id_id (batch_id, id);")]
        )
        assert summary.category_counts["create_index"] == 1
        assert summary.category_counts["other"] == 0

    def test_alter_add_key_is_create_index(self) -> None:
        summary = parse_sql_scripts([_script("ALTER TABLE t_order ADD KEY idx_cust (cust_id);")])
        assert summary.category_counts["create_index"] == 1

    def test_alter_add_unique_index_is_create_index(self) -> None:
        summary = parse_sql_scripts(
            [_script("ALTER TABLE t_user ADD UNIQUE INDEX uk_email (email);")]
        )
        assert summary.category_counts["create_index"] == 1

    def test_alter_add_index_combined_with_column_still_separates(self) -> None:
        """同一脚本 ADD COLUMN 与 ADD INDEX 各自归类，互不误吞。"""
        summary = parse_sql_scripts(
            [_script("ALTER TABLE t ADD COLUMN age INT;\nALTER TABLE t ADD INDEX idx_age (age);")]
        )
        assert summary.category_counts["add_column"] == 1
        assert summary.category_counts["create_index"] == 1

    def test_alter_add_primary_key_still_constraint(self) -> None:
        """ADD PRIMARY KEY 不被索引规则误吞，仍归 add_constraint。"""
        summary = parse_sql_scripts([_script("ALTER TABLE t_user ADD PRIMARY KEY (id);")])
        assert summary.category_counts["add_constraint"] == 1
        assert summary.category_counts["create_index"] == 0
