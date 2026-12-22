import copy
import csv
import gzip
import io
from datetime import date

import httpx
import pytest

from kbo_db.statcast import collect
from kbo_db.statcast.load import COLUMNS, EXTRA, load, report

DAY = date(2025, 7, 1)
HEADER = list(dict.fromkeys([src for src, _ in COLUMNS.values()] + EXTRA + ["not_used"]))
BASE = {
    "game_date": "2025-07-01", "game_pk": "1", "pitcher": "10", "batter": "20", "at_bat_number": "1",
    "pitch_number": "1", "inning": "1", "outs_when_up": "0", "balls": "0", "strikes": "0", "stand": "R",
    "p_throws": "L", "type": "S", "description": "called_strike", "game_type": "R", "home_team": "AAA",
    "away_team": "BBB", "player_name": "Kim, Test", "inning_topbot": "Top", "pitch_type": "FF",
    "release_speed": "93.4", "release_spin_rate": "2300", "plate_x": "0.1", "plate_z": "2.5",
}  # fmt: skip


def rows(n=5, **override):
    """한 타석 n구. 볼카운트는 규칙 범위 안에 둔다."""
    return [BASE | {"pitch_number": str(i + 1), "strikes": str(min(i, 2))} | override for i in range(n)]


def to_csv(items, header=HEADER) -> bytes:
    buf = io.StringIO()
    w = csv.DictWriter(buf, header, extrasaction="ignore", quoting=csv.QUOTE_ALL, lineterminator="\n")
    w.writeheader()
    w.writerows(items)
    return buf.getvalue().encode("utf-8-sig")


def put(root, items, day=DAY, body=None):
    path = root / str(day.year) / f"{day}.csv.gz"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(body or to_csv(items)))


# --- 수집 ---


def client(*responses):
    """정해 둔 응답을 차례로 돌려주는 가짜 서버. 예외를 넣으면 그 요청에서 발생한다."""
    queue = list(responses)

    def handler(request):
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        status, body = item
        return httpx.Response(status, content=body)

    c = httpx.Client(transport=httpx.MockTransport(handler))
    c.remaining = queue
    return c


def test_temporary_failures_are_retried_with_growing_waits():
    waits = []
    good = to_csv(rows())
    c = client((503, b""), httpx.ConnectTimeout("t"), (200, b"<html>busy</html>"), (200, good))
    body, n, attempts = collect.fetch(c, DAY, sleep=waits.append)
    assert (body, n, attempts, waits) == (good, 5, 4, [2, 4, 8])


def test_permanent_error_is_not_retried():
    c = client((404, b""), (200, to_csv(rows())))
    with pytest.raises(httpx.HTTPStatusError):
        collect.fetch(c, DAY, sleep=lambda s: None)
    assert len(c.remaining) == 1


@pytest.mark.parametrize(
    "body",
    [
        to_csv(rows())[:-40],  # 마지막 행이 중간에 끊김
        to_csv(rows(game_date="2025-07-02")),
        to_csv(rows(), header=["pitch_type", "game_date"]),
    ],
)
def test_incomplete_response_is_rejected(body):
    with pytest.raises(collect.BadResponse):
        collect.validate(body, DAY)


def test_response_at_row_cap_is_rejected(monkeypatch):
    monkeypatch.setattr(collect, "ROW_CAP", 5)
    with pytest.raises(collect.BadResponse, match="최대 행 수"):
        collect.validate(to_csv(rows()), DAY)


def test_collect_resumes_after_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(collect.time, "sleep", lambda s: None)
    days = collect.date_range(date(2025, 7, 1), date(2025, 7, 2))
    ok = [(200, to_csv(rows(game_date=str(d)))) for d in days]
    first = collect.collect(tmp_path, days, workers=1, client=client(ok[0], (404, b"")))
    assert (first["fetched"], first["failed"]) == (1, ["2025-07-02"])
    second = collect.collect(tmp_path, days, workers=1, client=client(ok[1]))
    assert (second["skipped"], second["fetched"], second["failed"]) == (1, 1, [])
    assert collect.collect(tmp_path, days, client=client())["skipped"] == 2


def test_damaged_file_or_manifest_line_is_fetched_again(tmp_path):
    ok = (200, to_csv(rows()))
    collect.collect(tmp_path, [DAY], client=client(ok))
    path = tmp_path / "2025" / "2025-07-01.csv.gz"
    path.write_bytes(path.read_bytes()[:-5])
    with (tmp_path / "manifest.jsonl").open("a") as f:
        f.write('{"date": "2025-07-0')
    assert collect.collect(tmp_path, [DAY], client=client(ok))["fetched"] == 1


def test_revised_file_keeps_the_previous_original(tmp_path):
    old, new = to_csv(rows()), to_csv(rows(release_speed="95.0"))
    collect.collect(tmp_path, [DAY], client=client((200, old)))
    collect.collect(tmp_path, [DAY], refresh=True, client=client((200, new)))
    kept = list((tmp_path / "previous").iterdir())
    assert [gzip.decompress(p.read_bytes()) for p in kept] == [old]
    saved = tmp_path / "2025" / "2025-07-01.csv.gz"
    assert gzip.decompress(saved.read_bytes()) == new
    stamp = saved.stat().st_mtime_ns
    collect.collect(tmp_path, [DAY], refresh=True, client=client((200, new)))
    assert saved.stat().st_mtime_ns == stamp  # 내용이 같으면 다시 쓰지 않는다


# --- 적재 ---

db = pytest.mark.db


def count(conn, table="statcast.pitches"):
    return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


@db
def test_load_is_idempotent_and_goes_to_season_partition(conn, tmp_path):
    put(tmp_path, rows())
    put(tmp_path, rows(game_date="2024-07-01", game_pk="2"), date(2024, 7, 1))
    assert load(conn, tmp_path)["changes"] == {
        "days_loaded": 2, "days_skipped": 0, "loaded": 10, "quarantined": 0,
    }  # fmt: skip
    assert load(conn, tmp_path)["changes"]["days_skipped"] == 2
    assert (count(conn), count(conn, "statcast.pitches_2024"), count(conn, "statcast.pitches_2025")) == (10, 5, 5)


@db
def test_changed_file_replaces_that_day(conn, tmp_path):
    put(tmp_path, rows())
    load(conn, tmp_path)
    put(tmp_path, rows(3, release_speed="95.0"))
    load(conn, tmp_path)
    assert conn.execute("SELECT count(*), min(release_speed) FROM statcast.pitches").fetchone() == (3, 95.0)


@db
def test_correction_touches_only_changed_pitches_and_keeps_history(conn, tmp_path):
    put(tmp_path, rows())
    load(conn, tmp_path)
    before = dict(conn.execute("SELECT pitch_number, ctid::text FROM statcast.pitches").fetchall())
    items = rows(6)  # 2번 구종 정정, 4번 삭제, 6번 추가
    items[1]["pitch_type"] = "SI"
    del items[3]
    put(tmp_path, items)
    load(conn, tmp_path)
    after = dict(conn.execute("SELECT pitch_number, ctid::text FROM statcast.pitches").fetchall())
    assert set(after) == {1, 2, 3, 5, 6}
    assert {n for n in before if after.get(n) == before[n]} == {1, 3, 5}  # 그대로인 행은 다시 쓰지 않는다
    history = conn.execute("SELECT pitch_number, op, changes FROM ops.corrections ORDER BY 1").fetchall()
    assert history[0] == (2, "update", {"pitch_type": ["FF", "SI"]})
    assert history[1][:2] == (4, "delete") and history[1][2]["pitch_type"] == "FF"
    assert len(history) == 2


@db
def test_day_without_games_is_recorded(conn, tmp_path):
    put(tmp_path, [], body=to_csv([]).rstrip(b"\n"))
    assert load(conn, tmp_path)["changes"]["days_loaded"] == 1
    assert conn.execute("SELECT source_rows FROM statcast.loaded_days").fetchone() == (0,)


@db
@pytest.mark.parametrize(
    "broken, rule",
    [
        ({"release_speed": "빠름"}, "값 형식"),
        ({"at_bat_number": "99999"}, "값 형식"),
        ({"game_date": "2025-13-01"}, "값 형식"),
        ({"pitcher": ""}, "필수 값"),
        ({"game_type": "S"}, "정규시즌"),
        ({"game_date": "2025-07-02"}, "날짜 일치"),
        ({"balls": "4"}, "볼카운트 범위"),
        ({"outs_when_up": "3"}, "아웃카운트 범위"),
        ({"pitch_number": "0"}, "순번 1 이상"),
        ({"stand": "S"}, "코드 값"),
        ({"pitch_number": "1"}, "키 중복"),
    ],
)
def test_injected_error_is_quarantined_and_the_rest_is_loaded(conn, tmp_path, broken, rule):
    items = rows()
    items[-1] |= broken
    put(tmp_path, items)
    changes = load(conn, tmp_path)["changes"]
    assert (changes["loaded"], changes["quarantined"]) == (4, 1)
    rules, source, payload = conn.execute("SELECT rules, source, payload FROM ops.quarantine").fetchone()
    assert rules == [rule]
    assert source == "2025/2025-07-01.csv.gz"
    column, value = next(iter(broken.items()))
    assert payload.get(column, "") == value


@db
def test_sensor_misses_are_loaded_with_a_warning(conn, tmp_path):
    items = rows()
    items[0] |= {"pitch_type": "", "release_speed": ""}
    items[1] |= {"release_speed": "150"}
    put(tmp_path, items)
    result = {r: f for r, _, _, f in load(conn, tmp_path)["results"]}
    assert count(conn) == 5
    assert (result["구종 있음"], result["구속 있음"], result["구속 30~110mph"]) == (1, 1, 1)


@db
def test_missing_pitch_inside_at_bat_is_reported(conn, tmp_path):
    items = rows()
    del items[2]
    put(tmp_path, items)
    assert {r: f for r, _, _, f in load(conn, tmp_path)["results"]}["타석 안 투구 번호 연속"] == 1


@db
def test_missing_column_stops_and_keeps_loaded_data(conn, tmp_path):
    put(tmp_path, rows())
    load(conn, tmp_path)
    put(tmp_path, [], body=to_csv(rows(), header=[h for h in HEADER if h != "plate_x"]))
    with pytest.raises(ValueError, match="plate_x"):
        load(conn, tmp_path)
    assert count(conn) == 5
    assert conn.execute("SELECT status FROM ops.load_runs ORDER BY run_id DESC LIMIT 1").fetchone() == ("failed",)


@db
def test_days_loaded_in_parallel_share_players(conn, tmp_path):
    for d in range(1, 13):
        items = [copy.copy(r) for r in rows(3, game_date=f"2025-07-{d:02}", game_pk=str(d))]
        for i, r in enumerate(items):
            r["batter"] = str(20 + (i + d) % 3)
        put(tmp_path, items, date(2025, 7, d))
    assert load(conn, tmp_path, workers=4)["changes"]["loaded"] == 36
    assert conn.execute("SELECT mlbam_id, name FROM statcast.players ORDER BY 1").fetchall() == [
        (10, "Kim, Test"), (20, None), (21, None), (22, None),
    ]  # fmt: skip
    assert "| 2025 | 12 | 12 | 36 | 36 | 0 |" in report(conn)
