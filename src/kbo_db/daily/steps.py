"""하루 처리의 단계들. 수집 → 적재 → 검사 → 요약 → 리포트, 업체 B는 적재 뒤에 업체 A와 잇는다."""

import gzip
import math
import statistics
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import httpx
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from kbo_db.config import SQL_DIR
from kbo_db.daily.clock import HOME, at
from kbo_db.daily.engine import BadData, NotYet, Skip, Step
from kbo_db.daily.incidents import close_incident, open_incident
from kbo_db.daily.link import link_pitches, link_players, link_waiting, load_b
from kbo_db.daily.summary import summarize
from kbo_db.daily.teams import OUR_TEAM
from kbo_db.db import load_run
from kbo_db.statcast import collect
from kbo_db.statcast.load import MissingColumns, load_day

BASELINE = 14  # 평소 범위를 정할 때 보는 지난 날짜 수


@dataclass
class Context:
    conn: psycopg.Connection  # 작업용 (적재 역할)
    state: psycopg.Connection  # 상태·장애 기록용. 작업이 되돌려져도 남는다
    clock: object
    base_url: str
    root: Path  # 받은 원문을 두는 곳
    team: str = OUR_TEAM
    before_commit: Callable[[date], None] | None = None  # 시나리오에서 적재 중 강제 종료를 일으킬 때 쓴다
    http: httpx.Client = field(init=False)

    def __post_init__(self):
        self.http = self.client()

    def client(self) -> httpx.Client:
        return httpx.Client(base_url=self.base_url, timeout=60, headers={"User-Agent": "statcast-daily-collector/0.1"})

    def incident(self, day: date, kind: str, by: str, detail: str, impact: str) -> bool:
        return open_incident(self.state, day, kind, by, detail, impact, self.clock.now())

    def resolve(self, day: date, kinds: tuple[str, ...], action: str) -> int:
        return close_incident(self.state, day, kinds, action, self.clock.now())

    def interrupted(self, day: date, step: str) -> None:
        self.state.execute(
            "UPDATE ops.load_runs SET status = 'failed', finished_at = clock_timestamp(), error = '프로세스가 종료됨'"
            " WHERE status = 'running'"
        )
        rows = self.state.execute("SELECT count(*) FROM statcast.pitches WHERE game_date = %s", (day,)).fetchone()[0]
        self.incident(
            day, "interrupted", "실행기를 다시 켤 때 '실행 중'으로 남은 단계 확인",
            f"{step} 단계 도중 프로세스가 종료됨", f"그날 투구 {rows:,}행 (저장 전에 끊겨 반쯤 들어간 데이터 없음)",
        )  # fmt: skip

    def failed(self, day: date, step: str, problem: Exception) -> None:
        kind = getattr(problem, "kind", "error")
        impact = {
            "renamed": "그날 적재를 멈춤. 이미 적재한 데이터는 그대로",
            "unit": "그날 업체 B 자료를 업체 A와 잇지 않고 보류. 업체 A 처리와 리포트는 계속",
        }.get(kind, f"{step} 단계와 그 뒤 단계가 멈춤")
        self.incident(day, kind, f"{step} 단계", str(problem)[:500], impact)


def our_game(ctx: Context, day: date) -> bool:
    return bool(
        ctx.conn.execute(
            "SELECT 1 FROM ops.schedule WHERE game_date = %s AND %s IN (home_team, away_team)", (day, ctx.team)
        ).fetchone()
    )


def sync_schedule(ctx: Context, start: date, end: date) -> int:
    games = ctx.http.get("/schedule", params={"start": str(start), "end": str(end)}).raise_for_status().json()
    with ctx.conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO ops.schedule VALUES (%(game_pk)s, %(game_date)s, %(home_team)s, %(away_team)s,"
            " %(home_starter)s, %(away_starter)s) ON CONFLICT (game_pk) DO UPDATE SET game_date = EXCLUDED.game_date,"
            " home_starter = EXCLUDED.home_starter, away_starter = EXCLUDED.away_starter",
            [{"home_starter": None, "away_starter": None} | g for g in games],
        )
    ctx.conn.commit()
    return len(games)


def receive(ctx: Context, source: str, day: date, delivery: int, sha256: str, rows: int, status: str) -> None:
    ctx.state.execute(
        "INSERT INTO ops.received_files VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
        (source, day, delivery, sha256, rows, status, ctx.clock.now()),
    )


def not_yet(ctx: Context, day: date, source: str) -> NotYet:
    now = ctx.clock.now()
    if now >= at(day, 5, plus_days=1):
        ctx.incident(
            day, "late", "마감 시각(05:00) 확인", f"{source} 파일이 오지 않음", "그날 처리와 아침 리포트가 늦어짐"
        )
    return NotYet(f"{source} 파일이 아직 없음 ({now.astimezone(HOME):%m-%d %H:%M} 확인)")


def fetch_a(ctx: Context, day: date) -> dict:
    """업체 A 파일을 받아 저장하고 manifest 항목을 돌려준다. 기존 수집기에 주소와 시계만 바꿔 넣는다."""
    got = collect.collect(
        ctx.root / "a", [day], workers=1, refresh=True, client=ctx.client(), url="/statcast_search/csv", clock=ctx.clock
    )
    if error := got["errors"].get(str(day)):
        if isinstance(error, httpx.HTTPStatusError) and error.response.status_code == 404:
            raise not_yet(ctx, day, "업체 A")
        raise error
    entry = collect.Manifest(ctx.root / "a").entries[str(day)]
    receive(ctx, "statcast", day, 1, entry["sha256"], entry["rows"], "accepted")
    return entry


def collect_a(ctx: Context, day: date) -> dict:
    sync_schedule(ctx, day, day)
    entry = fetch_a(ctx, day)
    ctx.resolve(day, ("late",), "도착을 확인하고 바로 이어서 처리")
    return {"rows": entry["rows"], "requests": entry["attempts"], "sha256": entry["sha256"][:12]}


def load_a(ctx: Context, day: date) -> dict:
    body = gzip.decompress((ctx.root / "a" / str(day.year) / f"{day}.csv.gz").read_bytes())
    before = ctx.conn.execute("SELECT count(*) FROM statcast.pitches WHERE game_date = %s", (day,)).fetchone()[0]
    hook = (lambda: ctx.before_commit(day)) if ctx.before_commit else None
    try:
        with load_run(ctx.conn, "statcast") as (run_id, changes):
            loaded, quarantined = load_day(ctx.conn, run_id, day, body, f"{day.year}/{day}.csv.gz", hook)
            changes.update(loaded=loaded, quarantined=quarantined, before=before)
    except MissingColumns as e:
        raise BadData(str(e), "renamed") from e
    corrected = ctx.conn.execute(
        "SELECT count(*), string_agg(DISTINCT k, ', ') FROM ops.corrections LEFT JOIN LATERAL"
        " (SELECT jsonb_object_keys(changes) AS k WHERE op = 'update') x ON true WHERE run_id = %s",
        (run_id,),
    ).fetchone()
    if corrected[0]:
        ctx.incident(
            day, "correction", "최근 3일 파일의 해시 비교",
            f"업체가 {corrected[0]}개 투구를 고쳐 보냄 (열: {corrected[1] or '삭제'})",
            f"{loaded:,}행 가운데 바뀐 행만 고침. 요약과 리포트를 다시 만듦",
        )  # fmt: skip
        ctx.resolve(day, ("correction",), "바뀐 투구만 고치고 이전 값과 이후 값을 정정 이력에 남김")
    ctx.resolve(day, ("renamed",), "업체가 고친 파일을 다시 받아 적재")
    return {"loaded": loaded, "quarantined": quarantined, "added": max(0, loaded - before), "corrected": corrected[0]}


DAILY = """
    SELECT p.game_date, count(DISTINCT p.game_pk) AS games, count(*)::float8 AS pitches,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY release_speed) FILTER (WHERE pitch_type = 'FF') AS ff_speed,
           avg((release_speed IS NULL)::int)::float8 AS no_speed
    FROM statcast.pitches p WHERE p.game_date BETWEEN %s AND %s GROUP BY 1 ORDER BY 1"""


def save_metrics(ctx: Context, day: date, source: str, metrics: list[tuple]) -> list[tuple]:
    """metrics = [(이름, 값, 하한, 상한)]. 범위를 벗어난 것만 돌려준다. 비교할 기준이 없으면 통과로 본다."""
    rows = []
    for name, value, low, high in metrics:
        ok = value is None or ((low is None or value >= low) and (high is None or value <= high))
        rows.append((day, source, name, value, low, high, ok))
    with ctx.state.cursor() as cur:
        cur.executemany(
            "INSERT INTO ops.daily_metrics VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (game_date, source, metric)"
            " DO UPDATE SET value = EXCLUDED.value, low = EXCLUDED.low, high = EXCLUDED.high, ok = EXCLUDED.ok",
            rows,
        )
    return [r for r in rows if not r[-1]]


def check_a(ctx: Context, day: date) -> dict:
    """행 하나하나는 맞아도 하루 전체가 평소와 다른지 본다."""
    past = ctx.conn.execute(DAILY, (day - timedelta(days=BASELINE), day - timedelta(days=1))).fetchall()
    today = ctx.conn.execute(DAILY, (day, day)).fetchone() or (day, 0, 0.0, None, 0.0)
    planned = ctx.conn.execute("SELECT count(*) FROM ops.schedule WHERE game_date = %s", (day,)).fetchone()[0]
    checked, gaps = ctx.conn.execute(
        "SELECT (checks->'타석 안 투구 번호 연속'->>0)::float8, (checks->'타석 안 투구 번호 연속'->>1)::float8"
        " FROM statcast.loaded_days WHERE game_date = %s",
        (day,),
    ).fetchone()
    games = today[1]
    metrics = [
        ("missing_games", planned - games, None, 0),
        ("at_bat_gap_rate", gaps / checked if checked else 0.0, None, 0.005),
    ]
    if games:
        usual = len(past) >= 5  # 시즌 초에는 비교할 날짜가 모일 때까지 범위를 두지 않는다
        per_game = statistics.median(p[2] / p[1] for p in past) if usual else None
        width = 4 * 35 / math.sqrt(games)  # 경기당 투구 수의 표준편차가 약 35. 경기가 적은 날은 범위가 넓다
        ff = statistics.median(p[3] for p in past if p[3] is not None) if usual else None
        blank = statistics.median(p[4] for p in past) if usual else None
        metrics += [
            ("pitches_per_game", today[2] / games, per_game and per_game - width, per_game and per_game + width),
            ("fastball_speed", today[3], ff and ff - 1.5, ff and ff + 1.5),
            ("missing_speed_rate", today[4], None, None if blank is None else max(0.03, 3 * blank)),
        ]
    odd = {m[2]: m for m in save_metrics(ctx, day, "statcast", metrics)}
    partial = [n for n in ("missing_games", "at_bat_gap_rate") if n in odd]
    if "pitches_per_game" in odd and odd["pitches_per_game"][3] < odd["pitches_per_game"][4]:
        partial.append("pitches_per_game")
    if partial:
        ctx.incident(
            day, "partial", "하루 전체 지표 검사 (" + ", ".join(partial) + ")",
            f"일정 {planned}경기 중 {games}경기, 투구 {today[2]:,.0f}행만 옴", "그날 리포트에 '불완전' 표시",
        )  # fmt: skip
    else:
        ctx.resolve(day, ("partial",), "업체가 전체 파일을 다시 보내자 빠진 행만 추가하고 리포트를 다시 만듦")
    if other := sorted(set(odd) - set(partial)):
        values = ", ".join(f"{n} {odd[n][3]:.3g}" for n in other)
        ctx.incident(day, "anomaly", "하루 전체 지표 검사", values, "적재는 유지하고 확인 대상으로 표시")
    else:
        ctx.resolve(day, ("anomaly",), "다시 처리한 뒤 평소 범위로 돌아옴")
    ctx.conn.execute("UPDATE ops.daily_runs SET complete = %s WHERE game_date = %s", (not partial, day))
    ctx.conn.commit()
    return {"games": games, "planned": planned, "pitches": int(today[2]), "odd": sorted(odd)}


def fetch_b(ctx: Context, day: date) -> dict:
    res = ctx.http.get("/vendor-b/deliveries", params={"day": str(day)})
    if res.status_code == 404:
        raise not_yet(ctx, day, "업체 B")
    files = res.raise_for_status().json()
    folder = ctx.root / "b"
    folder.mkdir(parents=True, exist_ok=True)
    seen, repeated = set(), 0
    for f in files:
        status = "duplicate" if f["sha256"] in seen else "accepted"
        if status == "accepted":
            body = ctx.http.get(f"/vendor-b/deliveries/{day}/{f['delivery']}").raise_for_status().content
            (folder / f"{day}.jsonl.gz").write_bytes(gzip.compress(body, mtime=0))
            seen.add(f["sha256"])
        else:
            repeated += 1
        receive(ctx, "vendor_b", day, f["delivery"], f["sha256"], f["rows"], status)
    return {"rows": files[-1]["rows"], "files": len(files), "repeated_files": repeated, "sha256": files[-1]["sha256"]}


def collect_b(ctx: Context, day: date) -> dict:
    if not our_game(ctx, day):
        raise Skip("우리 팀 경기 없음")
    got = fetch_b(ctx, day)
    if got["repeated_files"]:
        ctx.incident(
            day, "duplicate", "내용 해시 비교", f"같은 파일이 {got['files']}번 옴", "없음. 적재 결과가 바뀌지 않음"
        )
        ctx.resolve(day, ("duplicate",), "두 번째 파일은 받은 기록만 남김")
    return got


def load_b_step(ctx: Context, day: date) -> dict:
    if not our_game(ctx, day):
        raise Skip("우리 팀 경기 없음")
    body = gzip.decompress((ctx.root / "b" / f"{day}.jsonl.gz").read_bytes())
    with load_run(ctx.conn, "vendor_b") as (run_id, changes):
        changes.update(load_b(ctx.conn, run_id, day, body))
    return changes


def check_b(ctx: Context, day: date) -> dict:
    if not our_game(ctx, day):
        raise Skip("우리 팀 경기 없음")
    b, b_n = ctx.conn.execute(
        "SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY release_speed), count(*)::float8"
        " FROM vendor_b.pitches WHERE game_date = %s",
        (day,),
    ).fetchone()
    a, a_n = ctx.conn.execute(
        "SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY release_speed), count(*)::float8 FROM statcast.pitches"
        " WHERE game_date = %s AND game_pk IN (SELECT game_pk FROM vendor_b.pitches WHERE game_date = %s)",
        (day, day),
    ).fetchone()
    gap = b - a if a is not None and b is not None else None
    odd = save_metrics(
        ctx, day, "vendor_b", [("speed_gap", gap, -5, 5), ("pitch_ratio", b_n / a_n if a_n else None, 0.85, 1.15)]
    )
    if any(m[2] == "speed_gap" for m in odd):
        raise BadData(
            f"같은 경기의 구속 중앙값이 업체 A {a:.1f}mph, 업체 B {b:.1f}mph. 비율 {a / b:.2f} (1.61이면 단위 오류)",
            "unit",
        )
    ctx.resolve(day, ("unit",), "업체가 고친 파일을 다시 받아 적재하고 연결")
    return {
        "speed_gap": round(gap, 2) if gap is not None else None,
        "pitch_ratio": round(b_n / a_n, 3) if a_n else None,
    }


def link_b(ctx: Context, day: date) -> dict:
    if not our_game(ctx, day):
        raise Skip("우리 팀 경기 없음")
    players = link_players(ctx.conn, day)
    pitches = link_pitches(ctx.conn, day)
    link_waiting(ctx.conn, day)
    ctx.conn.commit()
    return {"players": players, "pitches": pitches}


def summarize_step(ctx: Context, day: date) -> dict:
    counts = summarize(ctx.conn, day)
    ctx.conn.commit()
    return counts


def request_sql(name: str) -> str:
    return next((SQL_DIR / "requests").glob(f"{name}*.sql")).read_text()


def report(ctx: Context, day: date) -> dict:
    """다음 상대 리포트: 상대 선발의 볼카운트별 구종, 우리 불펜의 최근 7일 투구 수"""
    sync_schedule(ctx, day + timedelta(days=1), day + timedelta(days=5))
    game = ctx.conn.execute(
        "SELECT game_date, CASE WHEN home_team = %(t)s THEN away_team ELSE home_team END,"
        " CASE WHEN home_team = %(t)s THEN away_starter ELSE home_starter END"
        " FROM ops.schedule WHERE game_date > %(d)s AND %(t)s IN (home_team, away_team) ORDER BY game_date, game_pk LIMIT 1",
        {"t": ctx.team, "d": day},
    ).fetchone()
    if not game:
        raise Skip("5일 안에 우리 팀 경기 없음")
    next_day, opponent, starter = game
    with ctx.conn.cursor(row_factory=dict_row) as cur:
        args = {"pitcher": starter, "team": ctx.team, "start": date(day.year, 1, 1), "end": day}
        mix = cur.execute(request_sql("01"), args).fetchall()
        bullpen = cur.execute(request_sql("02"), args).fetchall()
    # 최근 7일에 덜 온 자료가 있으면 불펜 투구 수가 적게 나온다
    complete = ctx.conn.execute(
        "SELECT COALESCE(bool_and(complete), true) FROM ops.daily_runs WHERE game_date BETWEEN %s AND %s",
        (day - timedelta(days=6), day),
    ).fetchone()[0]
    payload = {"starter": starter, "mix": mix, "bullpen": bullpen}
    version = ctx.conn.execute(
        "INSERT INTO mart.reports SELECT %s, %s, COALESCE(max(version), 0) + 1, %s, %s, %s, %s"
        " FROM mart.reports WHERE game_date = %s AND team = %s RETURNING version",
        (day, ctx.team, next_day, opponent, complete, Jsonb(payload), day, ctx.team),
    ).fetchone()[0]
    ctx.conn.commit()
    return {"next_game": str(next_day), "opponent": opponent, "version": version, "complete": complete}


STEPS = [
    Step("collect_a", collect_a),
    Step("load_a", load_a, ("collect_a",), "collect_a"),
    Step("check_a", check_a, ("load_a",)),
    Step("collect_b", collect_b, ("collect_a",)),
    Step("load_b", load_b_step, ("collect_b", "load_a"), "collect_b"),
    Step("check_b", check_b, ("load_b",), "collect_b"),
    Step("link_b", link_b, ("check_b",)),
    Step("summarize", summarize_step, ("check_a",)),
    Step("report", report, ("summarize",)),
]
