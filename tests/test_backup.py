import os
import subprocess

import psycopg
import pytest

from kbo_db import backup
from kbo_db.db import apply_schema

pytestmark = pytest.mark.db


@pytest.fixture
def filled(conn, test_db_url):
    try:
        backup.run(backup.tool("pg_dump", test_db_url, "--schema-only"), stdout=subprocess.DEVNULL)
    except (RuntimeError, OSError):
        if os.environ.get("CI"):
            raise
        pytest.skip("pg_dump 17을 쓸 수 없음")
    apply_schema(conn)
    conn.execute("INSERT INTO statcast.players SELECT i, 'P' || i FROM generate_series(1, 500) i")
    conn.commit()
    return test_db_url


def test_restored_database_equals_the_original(conn, filled, tmp_path):
    result = backup.backup(filled, tmp_path)
    assert result["different"] == [] and result["rows"] >= 500
    assert conn.execute("SELECT verified FROM ops.backups").fetchall() == [(True,)]
    # 다른 실행이 만든 확인용 DB는 세지 않는다
    left = conn.execute(
        "SELECT count(*) FROM pg_database WHERE starts_with(datname, current_database() || '_restore')"
    ).fetchone()
    assert left == (0,)


def test_difference_after_backup_is_found(conn, filled, tmp_path):
    path = tmp_path / "x.dump"
    backup.dump(filled, path)
    conn.execute("UPDATE statcast.players SET name = 'changed' WHERE mlbam_id = 7")
    conn.commit()
    assert backup.verify(filled, path)["different"] == ["statcast.players"]


def test_restore_never_overwrites_and_broken_file_fails(filled, tmp_path):
    path = tmp_path / "x.dump"
    backup.dump(filled, path)
    name = psycopg.conninfo.conninfo_to_dict(filled)["dbname"]
    with pytest.raises(psycopg.errors.DuplicateDatabase):
        backup.restore(filled, path, name)
    path.write_bytes(path.read_bytes()[:200])
    with pytest.raises(RuntimeError, match="실패"):
        backup.verify(filled, path)


def test_only_recent_backups_are_kept(tmp_path):
    for i in range(1, 6):
        (tmp_path / f"kbo_2026070{i}T060000.dump").touch()
    (tmp_path / "kbo_scenario_20260101T060000.dump").touch()  # 이름이 비슷한 다른 DB의 백업
    assert backup.prune(tmp_path, "kbo", keep=3) == ["kbo_20260701T060000.dump", "kbo_20260702T060000.dump"]
    assert len(list(tmp_path.iterdir())) == 4
