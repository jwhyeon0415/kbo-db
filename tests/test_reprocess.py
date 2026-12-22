"""규칙이 바뀌었을 때 지난 날짜를 다시 처리하기"""

from datetime import timedelta

import pytest

from kbo_db.daily.summary import summarize
from kbo_db.db import connect
from kbo_db.statcast import load as loader
from kbo_db.statcast.reprocess import reprocess, stale
from test_statcast import DAY, put, rows

pytestmark = pytest.mark.db
NEXT = DAY + timedelta(days=1)
ALL = (DAY, NEXT)
CONTENT = "SELECT count(*), sum(hashtextextended(t::text, 0)) FROM statcast.pitches t"


@pytest.fixture
def loaded(conn, tmp_path):
    slow = rows(5)
    slow[4]["release_speed"] = "25.0"  # 지금 규칙에서는 경고, 바뀐 규칙에서는 격리
    put(tmp_path, slow)
    put(tmp_path, [r | {"game_pk": "2", "game_date": str(NEXT)} for r in rows(4)], NEXT)
    loader.load(conn, tmp_path)
    summarize(conn, DAY, NEXT)
    conn.commit()
    return tmp_path


@pytest.fixture
def new_rule(monkeypatch):
    monkeypatch.setitem(loader.ERROR_RULES, "구속 30mph 이상", "release_speed::real < 30")


def test_only_days_with_old_rules_are_reprocessed(conn, loaded, new_rule):
    assert stale(conn) == [DAY, NEXT]
    assert loader.load(conn, loaded)["changes"]["days_loaded"] == 0  # 원본이 그대로라 평소 적재는 건너뛴다
    done = reprocess(conn, loaded, *ALL)
    assert done == {"days": 2, "updated": 0, "removed": 1, "added": 0, "quarantined": 1}
    assert stale(conn) == [] and reprocess(conn, loaded, *ALL)["days"] == 0
    assert conn.execute("SELECT sum(pitches) FROM mart.pitch_counts").fetchone() == (8,)  # 요약도 함께 바뀐다
    op, old = conn.execute("SELECT op, changes->>'release_speed' FROM ops.corrections").fetchone()
    assert (op, old) == ("delete", "25")

    result = conn.execute(CONTENT).fetchone()
    conn.execute("TRUNCATE statcast.pitches, statcast.loaded_days")
    loader.load(conn, loaded)
    assert conn.execute(CONTENT).fetchone() == result  # 새 규칙으로 처음부터 만든 것과 같다


def test_dry_run_reports_and_changes_nothing(conn, loaded, new_rule):
    before = conn.execute(CONTENT).fetchone()
    assert reprocess(conn, loaded, *ALL, dry_run=True)["removed"] == 1
    assert conn.execute(CONTENT).fetchone() == before and stale(conn) == [DAY, NEXT]
    assert conn.execute("SELECT count(*) FROM ops.corrections").fetchone() == (0,)
    assert conn.execute("SELECT count(*) FROM ops.quarantine").fetchone() == (0,)


def test_readers_see_a_whole_day_and_a_stopped_run_continues(conn, loaded, new_rule, monkeypatch):
    counts = f"SELECT count(*) FROM statcast.pitches WHERE game_date = '{DAY}'"
    seen = []
    with connect(conn.info.dsn, password=conn.info.password, autocommit=True) as reader:
        original = loader.move

        def move_then_look(*args):
            result = original(*args)
            seen.append(reader.execute(counts).fetchone()[0])  # 아직 저장하지 않은 삭제는 보이지 않는다
            return result

        monkeypatch.setattr(loader, "move", move_then_look)

        def stop(_):
            raise KeyboardInterrupt

        with pytest.raises(KeyboardInterrupt):
            reprocess(conn, loaded, *ALL, after_day=stop)
        assert seen == [5] and reader.execute(counts).fetchone() == (4,)
    monkeypatch.setattr(loader, "move", original)
    assert stale(conn) == [NEXT]
    assert reprocess(conn, loaded, *ALL)["days"] == 1


def test_missing_original_stops_before_any_change(conn, loaded, new_rule):
    (loaded / str(NEXT.year) / f"{NEXT}.csv.gz").unlink()
    with pytest.raises(FileNotFoundError):
        reprocess(conn, loaded, *ALL)
    assert stale(conn) == [DAY, NEXT]
