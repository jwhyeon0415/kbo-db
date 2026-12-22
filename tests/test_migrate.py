import pytest

from kbo_db.migrate import DIR, MigrationError, files, migrate

pytestmark = pytest.mark.db

SHAPE = """
    SELECT table_schema, table_name, column_name, data_type, is_nullable FROM information_schema.columns
    WHERE table_schema IN ('kbo', 'ops', 'statcast', 'vendor_b', 'mart') ORDER BY 1, 2, 3"""


def shape(conn):
    constraints = conn.execute(
        "SELECT conrelid::regclass::text, pg_get_constraintdef(oid) FROM pg_constraint"
        " WHERE connamespace::regnamespace::text IN ('kbo', 'ops', 'statcast', 'vendor_b', 'mart') ORDER BY 1, 2"
    ).fetchall()
    return conn.execute(SHAPE).fetchall(), constraints


def test_empty_and_existing_database_end_with_the_same_schema(conn):
    migrate(conn)
    fresh = shape(conn)
    migrate(conn, to=0)
    assert shape(conn) == ([], [])
    # 이력 없이 만들어 쓰던 DB: 처음 세 파일만 손으로 적용한 상태
    for version in (1, 2, 3):
        conn.execute(files()[version].read_text())
    assert len(migrate(conn)) == len(files())
    assert shape(conn) == fresh


def test_each_change_can_be_undone(conn):
    seen = [shape(conn)]
    for version in files():
        migrate(conn, to=version)
        seen.append(shape(conn))
    for version in reversed(range(len(files()))):
        assert migrate(conn, to=version) == [f"-{files()[version + 1].stem}"]
        assert shape(conn) == seen[version]


def test_second_run_does_nothing(conn):
    assert len(migrate(conn)) == len(files())
    assert migrate(conn) == []


def test_edited_or_broken_file_stops(conn, tmp_path):
    for path in DIR.glob("*.sql"):
        (tmp_path / path.name).write_bytes(path.read_bytes())
    migrate(conn, directory=tmp_path)
    last = files(tmp_path)[len(files())]
    last.write_text(last.read_text() + "\n-- 고침\n")
    with pytest.raises(MigrationError, match="내용이 바뀜"):
        migrate(conn, directory=tmp_path)
    last.write_bytes(files()[len(files())].read_bytes())
    number = len(files()) + 1
    (tmp_path / f"{number:04}_bad.sql").write_text("CREATE TABLE ops.half (a int); SELECT 없는_열;")
    with pytest.raises(Exception, match="없는_열"):
        migrate(conn, directory=tmp_path)
    assert conn.execute("SELECT to_regclass('ops.half')").fetchone() == (None,)
