"""`src.utils.sqlite.connect_sqlite` 的连接初始化测试。"""

from src.utils.sqlite import connect_sqlite


def test_connect_sqlite_creates_parent_and_row_factory(tmp_path):
    db_path = tmp_path / "nested" / "test.db"
    connection = connect_sqlite(db_path)
    try:
        connection.execute("CREATE TABLE t (id INTEGER)")
        connection.execute("INSERT INTO t VALUES (1)")
        row = connection.execute("SELECT id FROM t").fetchone()
        assert row is not None
        assert row["id"] == 1
    finally:
        connection.close()
