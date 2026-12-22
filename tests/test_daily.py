"""매일 실행 시나리오. 작은 합성 리그로 업체 서버를 실제로 띄우고 하루씩 흘려보낸다. 선수 이름은 지어낸 값이다."""

import gzip
import json
import os
import socket
import subprocess
import sys
import threading
import time
from datetime import UTC, date, datetime, timedelta

import httpx
import psycopg
import pytest
import uvicorn

from kbo_db.daily import link, server, steps, synth, tasks
from kbo_db.daily.clock import HOME, Clock, RemoteClock, at
from kbo_db.daily.engine import BadData, Busy, Engine, NotYet, Skip, Step
from kbo_db.daily.runner import Runner
from kbo_db.db import apply_schema
from kbo_db.migrate import migrate
from kbo_db.roles import LOADER, READER, apply_roles, as_role
from test_statcast import BASE, to_csv

db = pytest.mark.db
START = date(2026, 7, 1)
DAYS = [START + timedelta(days=i) for i in range(10)]
PITCHERS = {
    "SEA": {101: "Gómez, Aaron", 102: "Stone, Victor"},
    "HOU": {201: "Field, Marcus", 202: "Rivers, Paul"},
    "TEX": {301: "Lake, Oscar"},
    "NYY": {401: "Moor, Dean"},
}


def game(day, pk, home, away):
    """한 경기 240구. 값이 투구마다 달라 업체 B와 짝을 지을 수 있다."""
    import random

    rng, rows = random.Random(pk), []
    for ab in range(1, 61):
        top = ab % 2 == 1
        staff = list(PITCHERS[home if top else away].items())
        pitcher, name = staff[0] if ab <= 40 or len(staff) == 1 else staff[1]
        for no in range(1, 5):
            kind, speed = rng.choice([("FF", 95), ("SL", 86), ("CH", 84)])
            rows.append(
                BASE
                | {
                    "game_date": str(day), "game_pk": str(pk), "home_team": home, "away_team": away,
                    "at_bat_number": str(ab), "pitch_number": str(no), "strikes": str(min(no - 1, 2)),
                    "inning": str((ab + 5) // 6), "inning_topbot": "Top" if top else "Bot",
                    "pitcher": str(pitcher), "player_name": name, "batter": str(900 + ab % 9), "pitch_type": kind,
                    "release_speed": f"{rng.gauss(speed, 1):.1f}", "plate_x": f"{rng.gauss(0, 0.8):.2f}",
                    "plate_z": f"{rng.gauss(2.4, 0.8):.2f}",
                }
            )  # fmt: skip
    return rows


@pytest.fixture(scope="module")
def league(tmp_path_factory):
    """업체 A 파일과 업체 B 합성 파일. SEA 경기와 다른 팀 경기가 날마다 하나씩, 7/5는 경기가 없다."""
    root = tmp_path_factory.mktemp("league")
    for i, day in enumerate(DAYS):
        rows = [] if i == 4 else game(day, 1000 + i, "HOU", "SEA") + game(day, 2000 + i, "TEX", "NYY")
        path = root / "a" / "2026" / f"{day}.csv.gz"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(gzip.compress(to_csv(rows) if rows else to_csv([]).rstrip(b"\n")))
    synth.write_days(root / "a", root / "vendor", DAYS)
    return root


@pytest.fixture
def vendor(league):
    """업체 서버를 다른 스레드에서 실제 HTTP로 띄운다."""
    running = []

    def start(faults=None, speed=0.0):
        clock = Clock(at(START, 11), speed)
        app = server.create_app(league / "a", league / "vendor" / "b", clock, faults)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        web = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
        thread = threading.Thread(target=web.run, daemon=True)
        thread.start()
        while not web.started:
            time.sleep(0.01)
        running.append((web, thread))
        return f"http://127.0.0.1:{port}", clock

    yield start
    for web, thread in running:
        web.should_exit = True
        thread.join(5)


@pytest.fixture
def play(conn, test_db_url, vendor, tmp_path):
    """장애 계획을 받아 기간 전체를 처리하고 (연결, 실행기)를 돌려준다."""
    apply_schema(conn)
    apply_roles(conn)
    opened = []

    def start(faults=None, days=6, run=True):
        url, _ = vendor(faults)
        work, state = (psycopg.connect(test_db_url, **as_role(LOADER)) for _ in range(2))
        opened.extend((work, state))
        root = tmp_path / f"received{len(opened)}"
        root.mkdir()
        runner = Runner(steps.Context(work, state, RemoteClock(url), url, root), START, DAYS[days - 1])
        if run:
            runner.run()
        return runner

    yield start
    for c in opened:
        c.close()


def pitches(conn):
    conn.commit()
    return conn.execute("SELECT count(*), sum(hashtextextended(p::text, 0)) FROM statcast.pitches p").fetchone()


def incidents(conn, *kinds):
    conn.commit()
    return conn.execute(
        "SELECT game_date, kind, clock_detected_at, clock_resolved_at FROM ops.incidents"
        " WHERE cardinality(%s::text[]) = 0 OR kind = ANY(%s) ORDER BY incident_id",
        (list(kinds), list(kinds)),
    ).fetchall()


@pytest.fixture(scope="module")
def expected(league, test_db_url):
    """같은 파일을 기존 적재기로 한 번에 넣은 결과"""
    from kbo_db.statcast.load import load

    with psycopg.connect(test_db_url) as c:
        c.execute("DROP SCHEMA IF EXISTS kbo, ops, statcast, vendor_b, mart CASCADE")
        c.execute("DROP TABLE IF EXISTS public.schema_migrations")
        c.commit()
        result = {}
        for n in (6, 10):
            load(c, league / "a", until=DAYS[n - 1])
            result[n] = pitches(c)
    return result


# --- 시계와 업체 서버 ---


def test_clock_waits_or_jumps():
    manual = Clock(datetime(2026, 7, 1, tzinfo=UTC))
    manual.sleep(3600)
    manual.sleep_until(datetime(2026, 6, 1, tzinfo=UTC))  # 뒤로는 가지 않는다
    assert manual.now() == datetime(2026, 7, 1, 1, tzinfo=UTC)
    fast = Clock(datetime(2026, 7, 1, tzinfo=UTC), speed=36000)
    started = time.monotonic()
    fast.sleep(3600)
    assert 0.05 < time.monotonic() - started < 1 and fast.now() >= datetime(2026, 7, 1, 1, tzinfo=UTC)


def test_vendor_hides_files_until_published_and_limits_requests(vendor):
    url, clock = vendor()
    ask = {"game_date_gt": str(START)}
    assert httpx.get(f"{url}/statcast_search/csv", params=ask).status_code == 404
    assert httpx.get(f"{url}/vendor-b/deliveries", params={"day": str(START)}).status_code == 404
    clock.sleep_until(at(START, 2, plus_days=1))
    assert httpx.get(f"{url}/statcast_search/csv", params=ask).status_code == 200
    with httpx.Client(base_url=url) as c:
        codes = [c.get("/vendor-b/deliveries", params={"day": str(START)}).status_code for _ in range(server.LIMIT)]
        assert codes[0] == 200 and codes[-1] == 429
        clock.sleep(61)
        assert c.get("/vendor-b/deliveries", params={"day": str(START)}).status_code == 200


# --- 단계 실행기 ---


class Fake:
    def __init__(self, conn):
        self.conn, self.problems, self.dead = conn, [], []

    def failed(self, day, step, problem):
        self.problems.append((step, type(problem).__name__))

    def interrupted(self, day, step):
        self.dead.append(step)


@pytest.fixture
def engine(conn, test_db_url):
    apply_schema(conn)
    with psycopg.connect(test_db_url) as state:
        yield lambda *s: Engine(list(s), state, Clock(datetime(2026, 7, 2, 10, tzinfo=UTC)))


@db
def test_engine_resumes_from_the_failed_step(conn, engine):
    calls, broken = [], [True]

    def step(name, fail=False):
        def run(ctx, day):
            calls.append(name)
            if fail and broken:
                broken.pop()
                raise RuntimeError("연결 끊김")
            return {"n": 1}

        return run

    e = engine(
        Step("a", step("a")),
        Step("b", step("b", True), ("a",)),
        Step("c", step("c"), ("b",)),
        Step("d", step("d"), ("a",)),
    )
    ctx = Fake(conn)
    assert e.run_day(START, ctx) == "failed"
    assert e.status(START) == {"a": "success", "b": "failed", "c": "waiting", "d": "success"}
    assert e.run_day(START, ctx) == "success"
    assert calls == ["a", "b", "d", "b", "c"] and ctx.problems == [("b", "RuntimeError")]
    assert e.run_day(START, ctx) == "success" and len(calls) == 5  # 끝난 날은 아무것도 하지 않는다
    e.reset(START, "b")
    assert e.status(START) == {"a": "success", "b": "waiting", "c": "waiting", "d": "success"}


@db
def test_bad_data_goes_back_to_the_source_through_every_step_between(conn, engine):
    """검사에서 걸리면 수집뿐 아니라 사이의 적재도 다시 해야 한다. 적재를 건너뛰면 고친 파일이 영영 반영되지 않는다."""
    calls, value = [], iter([1, 2])
    box = {}

    def fetch(ctx, day):
        calls.append("fetch")
        box["file"] = next(value)

    def store(ctx, day):
        calls.append("store")
        box["db"] = box["file"]

    def check(ctx, day):
        calls.append("check")
        if box["db"] == 1:
            raise BadData("틀린 값")

    e = engine(
        Step("fetch", fetch), Step("store", store, ("fetch",), "fetch"), Step("check", check, ("store",), "fetch")
    )
    assert e.run_day(START, Fake(conn)) == "failed"
    assert e.status(START) == {"fetch": "waiting", "store": "waiting", "check": "failed"}
    assert e.run_day(START, Fake(conn)) == "success"
    assert calls == ["fetch", "store", "check"] * 2


@db
def test_waiting_and_skipped_are_not_failures(conn, engine):
    def not_yet(ctx, day):
        raise NotYet("아직")

    def skip(ctx, day):
        raise Skip("할 일 없음")

    ctx = Fake(conn)
    e = engine(Step("a", skip), Step("b", not_yet, ("a",)))
    assert e.run_day(START, ctx) == "waiting"
    assert e.status(START) == {"a": "skipped", "b": "waiting"} and ctx.problems == []


@db
def test_same_day_cannot_run_twice_at_once(conn, engine, test_db_url):
    with psycopg.connect(test_db_url) as other:
        second = Engine([Step("a", lambda c, d: None)], other, Clock(datetime(2026, 7, 2, tzinfo=UTC)))

        def try_again(ctx, day):
            with pytest.raises(Busy):
                second.run_day(day, ctx)
            assert second.run_day(day + timedelta(days=1), ctx) == "success"  # 다른 날짜는 막지 않는다

        assert engine(Step("a", try_again)).run_day(START, Fake(conn)) == "success"
        assert second.run_day(START, Fake(conn)) == "success"  # 끝나면 잠금이 풀린다


def test_steps_must_be_in_dependency_order():
    with pytest.raises(ValueError, match="먼저 실행할 단계"):
        Engine([Step("b", print, ("a",)), Step("a", print)], None, None)


# --- 시나리오 전체 ---


@db
def test_days_are_processed_without_help_and_match_a_single_load(conn, play, expected, monkeypatch):
    real = socket.getaddrinfo

    def local_only(host, *args, **kwargs):
        assert host in ("127.0.0.1", "localhost", b"127.0.0.1", b"localhost"), f"외부로 나가는 요청: {host}"
        return real(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", local_only)
    play()
    assert pitches(conn) == expected[6]
    assert incidents(conn) == []
    status = dict(conn.execute("SELECT game_date, status FROM ops.daily_runs").fetchall())
    assert status == dict.fromkeys(DAYS[:6], "success")
    no_game = dict(conn.execute("SELECT step, status FROM ops.step_runs WHERE game_date = %s", (DAYS[4],)).fetchall())
    assert no_game["collect_b"] == "skipped" and no_game["load_a"] == "success"
    # 요약은 투구 표를 다시 센 값과 같다
    assert conn.execute("SELECT sum(pitches) FROM mart.pitch_counts").fetchone()[0] == expected[6][0]
    report = conn.execute(
        "SELECT opponent, next_game, payload FROM mart.reports WHERE game_date = %s", (START,)
    ).fetchone()
    assert report[:2] == ("HOU", DAYS[1]) and report[2]["starter"] == 201
    assert {r["name"] for r in report[2]["bullpen"]} == {"Stone, Victor"}


@db
def test_running_again_changes_nothing(conn, play):
    play()
    before = pitches(conn), conn.execute("SELECT count(*) FROM ops.step_attempts").fetchone()
    play()
    assert (pitches(conn), conn.execute("SELECT count(*) FROM ops.step_attempts").fetchone()) == before


@db
@pytest.mark.parametrize("fault", [k for k in server.KINDS if k != "crash"])
def test_fault_is_recorded_and_the_result_is_still_right(conn, play, expected, fault):
    play({DAYS[2]: fault})
    assert pitches(conn) == expected[6]
    found = incidents(conn)
    assert [(d, k) for d, k, *_ in found] == [(DAYS[2], fault)]
    assert found[0][3] is not None
    details = conn.execute("SELECT count(*), count(*) FILTER (WHERE op = 'update') FROM ops.corrections").fetchone()
    if fault == "correction":
        assert details == (25, 25)
        old_new = conn.execute("SELECT DISTINCT changes->'pitch_type' FROM ops.corrections").fetchall()
        assert old_new == [(["FC", "SL"],)]
    else:
        assert details == (0, 0)
    if fault == "late":
        assert found[0][2].astimezone(HOME).hour == 5 and found[0][3].astimezone(HOME).hour == 12
    if fault == "partial":
        versions = conn.execute(
            "SELECT version, complete FROM mart.reports WHERE game_date = %s ORDER BY 1", (DAYS[2],)
        ).fetchall()
        assert versions == [(1, False), (2, True)]


@db
def test_temporary_server_errors_are_absorbed_by_retries(conn, play, expected):
    play({DAYS[1]: "busy"})
    assert pitches(conn) == expected[6] and incidents(conn) == []
    tries = conn.execute(
        "SELECT result->'requests' FROM ops.step_attempts WHERE step = 'collect_a' AND game_date = %s", (DAYS[1],)
    ).fetchone()
    assert tries == (3,)


@db
def test_killed_process_leaves_nothing_half_done_and_resumes(conn, test_db_url, vendor, tmp_path, expected):
    """실제 프로세스를 적재 도중 끝내고 다시 켠다."""
    apply_schema(conn)
    apply_roles(conn)
    url, _ = vendor()
    script = f"""
import datetime, pathlib, psycopg
from kbo_db.daily import steps
from kbo_db.daily.__main__ import crash_once
from kbo_db.daily.clock import RemoteClock
from kbo_db.daily.runner import Runner
from kbo_db.roles import LOADER, as_role
root = pathlib.Path({str(tmp_path)!r})
a, b = (psycopg.connect({test_db_url!r}, **as_role(LOADER)) for _ in range(2))
hook = crash_once(root, {{datetime.date(2026, 7, 3)}})
ctx = steps.Context(a, b, RemoteClock({url!r}), {url!r}, root, before_commit=hook)
Runner(ctx, datetime.date(2026, 7, 1), datetime.date(2026, 7, 6)).run()
"""

    def start():
        return subprocess.run(
            [sys.executable, "-c", script], env=os.environ, capture_output=True, text=True, timeout=60
        )

    assert start().returncode == 137
    half = conn.execute("SELECT count(*) FROM statcast.pitches WHERE game_date = %s", (DAYS[2],)).fetchone()
    assert half == (0,)
    second = start()
    assert second.returncode == 0, second.stderr
    assert pitches(conn) == expected[6]
    assert [(d, k) for d, k, *_ in incidents(conn)] == [(DAYS[2], "interrupted")]
    assert conn.execute("SELECT count(*) FROM ops.load_runs WHERE status = 'running'").fetchone() == (0,)


@db
def test_runner_that_was_off_catches_up(conn, play, expected):
    """며칠 꺼져 있다가 켜도 빠진 날짜를 스스로 찾아 처리한다."""
    runner = play(days=10, run=False)
    runner.ctx.clock.sleep_until(at(DAYS[7], 9))
    runner.run()
    assert pitches(conn) == expected[10]


# --- 업체 B ---


def record(**override):
    return {
        "session": "S1", "seq": 1, "device": "B-1", "home": "Seattle Mariners", "away": "Houston Astros",
        "thrown_at": "2026-07-02T03:10:00.000Z", "pitcher_id": "P1", "pitcher_name": "A. Gomez",
        "pitcher_team": "Seattle Mariners", "throws": "R", "velocity_kmh": 150.0, "spin_rpm": None,
        "plate_x_cm": 0.0, "plate_z_cm": 70.0, "pitch_class": "Fastball",
    } | override  # fmt: skip


def test_utc_time_becomes_the_local_game_day():
    assert link.local_day(record()) == date(2026, 7, 1)
    assert link.local_day(record(home="New York Yankees", thrown_at="2026-07-02T03:59:00Z")) == date(2026, 7, 1)
    assert link.local_day(record(home="New York Yankees", thrown_at="2026-07-02T04:01:00Z")) == date(2026, 7, 2)


@pytest.mark.parametrize(
    "broken, reason",
    [
        ({"velocity_kmh": None}, "velocity_kmh 없음"),
        ({"velocity_kmh": "150"}, "velocity_kmh 형식"),
        ({"velocity_kmh": 300.0}, "velocity_kmh 범위"),
        ({"pitch_class": "Knuckle"}, "pitch_class 값"),
        ({"seq": True}, "seq 형식"),
    ],
)
def test_contract_violation_is_set_aside(broken, reason):
    good, bad = link.parse(synth.to_jsonl([record(), record(seq=2), record(**broken)]))
    assert len(good) == 2 and [r for r, _ in bad] == [reason]
    with pytest.raises(BadData, match="형식 정의"):
        link.parse(synth.to_jsonl([record(**broken)]))
    assert link.parse(b"{broken\n" + synth.to_jsonl([record()] * 2))[1][0][0] == "JSON 형식"


def test_player_is_linked_only_when_one_person_fits():
    pool = {1: "Muñoz, Andrés", 2: "Keller, Brad", 3: "Keller, Brian", 4: "McCullers Jr., Lance", 5: "García, Luis"}
    match = link.match_player
    assert match("Andres Munoz", pool)[:2] == (1, "이름 전체")
    assert match("A. Munoz", pool)[:2] == (1, "성과 첫 글자")
    assert match("Lance McCullers", pool)[0] == 4
    assert match("Jose A. Ferrer", {7: "Ferrer, José A."})[0] == 7
    assert match("B. Keller", pool) == (None, "성과 첫 글자가 같은 선수가 여럿", [2, 3])
    assert match("Brad Keller", pool)[0] == 2
    assert match("Andres Muoz", pool) == (None, "비슷한 이름", [1])
    assert match("Lou Garcia", pool)[::2] == (None, [5])
    assert match("Nobody Here", pool) == (None, "후보 없음", [])
    assert match("Luis Garcia", pool | {6: "Garcia, Luis"}) == (None, "같은 이름이 여럿", [5, 6])


def test_alignment_skips_missing_and_extra_pitches():
    a = [
        (95.0, 0.1, 2.0, "Fastball"),
        (85.0, -0.8, 1.5, "Slider"),
        (None, 0.5, 3.0, "Other"),
        (84.0, 0.9, 1.0, "Changeup"),
    ]
    b = [
        (88.0, 3.0, 5.0, "Fastball"),
        (96.1, 0.12, 2.0, "Fastball"),
        (85.0, 0.5, 3.0, "Other"),
        (85.2, 0.9, 1.05, "Changeup"),
    ]
    assert link.align(a, b, offset=1.0) == [(0, 1), (2, 2), (3, 3)]
    assert link.align([], b, 0) == []


@db
def test_links_are_right_and_unknown_players_wait_for_a_person(conn, play, league):
    from kbo_db.daily.report import link_accuracy

    play()
    got = link_accuracy(conn, league / "vendor" / "truth")
    p, q = got["players"], got["pitches"]
    assert p["correct"] == p["auto"] and p["auto"] + p["review"] == p["total"] == 4
    assert q["correct"] / q["linked"] > 0.99 and q["missed"] / q["total"] < 0.01
    waiting = conn.execute(
        "SELECT vendor_player_id, name FROM vendor_b.players JOIN vendor_b.player_links USING (vendor_player_id) WHERE status = 'review'"
    ).fetchall()
    names = {synth.vendor_player(i, n): i for team in PITCHERS.values() for i, n in team.items()}
    for vendor_id, name in waiting:
        link.confirm_player(conn, vendor_id, names[vendor_id, name])
    after = link_accuracy(conn, league / "vendor" / "truth")["pitches"]
    assert after["waiting"] == 0 and after["linked"] >= q["linked"]
    with pytest.raises(ValueError, match="없는 업체 선수"):
        link.confirm_player(conn, "P없음", 101)


@db
def test_past_pitches_are_linked_when_a_waiting_player_becomes_clear(conn, play):
    play()
    vendor_id = conn.execute(
        "SELECT vendor_player_id FROM vendor_b.player_links WHERE status = 'auto' ORDER BY 1"
    ).fetchone()[0]
    links = "SELECT count(*), count(at_bat_number) FROM vendor_b.pitch_links"
    before = conn.execute(links).fetchone()
    # 그 선수가 아직 이어지지 않았던 때로 되돌린다
    conn.execute(
        "UPDATE vendor_b.pitch_links k SET game_pk = NULL, at_bat_number = NULL, pitch_number = NULL,"
        " reason = '선수 확인 대기' FROM vendor_b.pitches b"
        " WHERE b.session = k.session AND b.seq = k.seq AND b.vendor_player_id = %s",
        (vendor_id,),
    )
    assert conn.execute(links).fetchone()[1] < before[1]
    assert link.link_waiting(conn, DAYS[9]) > 0
    assert conn.execute(links).fetchone() == before
    assert link.link_waiting(conn, DAYS[9]) == 0


@db
def test_steps_run_one_by_one_from_outside_give_the_same_result(conn, play, expected):
    """Airflow처럼 단계마다 따로 부르고 실패하면 그 단계만 다시 불러도 결과가 같다."""
    assert tasks.leading_to("check_b") == ["collect_b", "load_b", "check_b"]
    assert tasks.leading_to("load_a") == ["collect_a", "load_a"]
    assert tasks.leading_to("report") == ["report"]
    plan = {DAYS[0]: "unit", DAYS[1]: "late", DAYS[2]: "partial", DAYS[3]: "renamed", DAYS[5]: "duplicate"}
    ctx = play(plan, days=10, run=False).ctx
    ctx.state.autocommit = True
    for day in DAYS:
        skipped = set()
        for step in steps.STEPS:
            if skipped & set(step.needs):
                skipped.add(step.name)
                continue
            for attempt in range(1, 16):
                try:
                    tasks.run_step(ctx, day, step.name, attempt)
                    break
                except Skip:
                    skipped.add(step.name)
                    break
                except (NotYet, BadData):
                    pass
            else:
                pytest.fail(f"{day} {step.name}이 끝나지 않음")
        tasks.recheck(ctx, day)
    assert pitches(conn) == expected[10]
    got = incidents(conn)
    assert sorted((d, k) for d, k, _, _ in got) == sorted(plan.items())
    assert all(resolved for *_, resolved in got)


@db
def test_synthetic_files_are_reproducible_and_truth_is_not_served(league, vendor, tmp_path):
    synth.write_days(league / "a", tmp_path, DAYS[:2])
    for day in DAYS[:2]:
        assert (tmp_path / "b" / f"{day}.jsonl").read_bytes() == (league / "vendor" / "b" / f"{day}.jsonl").read_bytes()
    first = json.loads((tmp_path / "b" / f"{START}.jsonl").read_text().splitlines()[0])
    assert "at_bat_number" not in first and "mlbam" not in json.dumps(first)


# --- 권한 ---


@db
def test_roles_limit_what_can_be_done(conn, test_db_url):
    apply_schema(conn)
    apply_roles(conn)
    denied = psycopg.errors.InsufficientPrivilege
    cases = {
        READER: ["INSERT INTO statcast.players VALUES (1, 'x')", "UPDATE statcast.players SET name = 'x'",
                 "DELETE FROM statcast.pitches", "TRUNCATE ops.incidents", "DROP TABLE mart.reports"],
        LOADER: ["DROP TABLE statcast.pitches", "ALTER TABLE statcast.players ADD COLUMN x int",
                 "DELETE FROM ops.corrections", "TRUNCATE statcast.pitches", "CREATE TABLE statcast.x (a int)"],
    }  # fmt: skip
    for role, statements in cases.items():
        with psycopg.connect(test_db_url, autocommit=True, **as_role(role)) as c:
            c.execute("SELECT count(*) FROM statcast.pitches, kbo.v_team_seasons, vendor_b.v_paired")
            for statement in statements:
                with pytest.raises(denied):
                    c.execute(statement)
    with psycopg.connect(test_db_url, **as_role(LOADER)) as c:
        c.execute("INSERT INTO statcast.players VALUES (1, 'x')")
        c.rollback()


@db
def test_new_tables_get_the_same_rights(conn, test_db_url):
    migrate(conn)
    apply_roles(conn)
    conn.execute("CREATE TABLE mart.later (a int)")
    conn.commit()
    with psycopg.connect(test_db_url, **as_role(READER)) as c:
        assert c.execute("SELECT count(*) FROM mart.later").fetchone() == (0,)
