import pytest

from kbo_db.db import apply_schema
from kbo_db.dictionary import OUT, markdown, missing

pytestmark = pytest.mark.db


def test_every_table_and_column_is_described(conn):
    apply_schema(conn)
    assert missing(conn) == []
    conn.execute("ALTER TABLE statcast.games ADD COLUMN 새로운열 text")
    assert missing(conn) == ["statcast.games.새로운열"]
    conn.rollback()


def test_document_matches_the_database(conn):
    apply_schema(conn)
    assert OUT.read_text() == markdown(conn), "python -m kbo_db.dictionary를 다시 실행해야 함"
