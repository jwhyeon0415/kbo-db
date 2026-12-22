"""내부 조회 API. 전체 DB(선수 기록 포함)를 읽으므로 로컬·내부망용이다.

    uvicorn kbo_db.api:app      # http://127.0.0.1:8000/docs

- 읽기 전용 역할(kbo_reader)로 접속한다. 코드에 실수가 있어도 이 API로는 데이터를 바꿀 수 없다.
- INTERNAL_API_KEY를 정하면 X-API-Key 헤더가 필요하다. 정하지 않으면 같은 컴퓨터에서 온 요청만 받는다.
- 오류는 모두 {"error": {"code", "message", "details"}} 형식이다.
"""

import os
import secrets
import threading
from contextlib import asynccontextmanager
from datetime import date, timedelta
from typing import Annotated

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request, Security
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader
from psycopg.rows import dict_row
from psycopg.types.numeric import FloatLoader
from psycopg_pool import ConnectionPool, PoolTimeout
from starlette.exceptions import HTTPException as StarletteHTTPException

from kbo_db.config import DATABASE_URL, SCENARIO_URL, SQL_DIR
from kbo_db.roles import READER

LOCAL = {"127.0.0.1", "::1", "testclient"}
CODES = {401: "unauthorized", 403: "forbidden", 404: "not_found", 405: "method_not_allowed", 503: "unavailable"}


def numbers_as_float(conn) -> None:
    """numeric을 그대로 두면 JSON에 "0.255"처럼 문자열로 나간다."""
    conn.adapters.register_loader("numeric", FloatLoader)


def pool(url: str, size: int) -> ConnectionPool:
    options = f"-c role={READER} -c default_transaction_read_only=on -c statement_timeout=5000"
    return ConnectionPool(
        url,
        min_size=0,
        max_size=size,
        timeout=3,
        open=False,
        kwargs={"row_factory": dict_row, "options": options, "connect_timeout": 3},
        configure=numbers_as_float,
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    size = int(os.environ.get("API_POOL_SIZE", 8))
    app.state.pools = {"main": pool(DATABASE_URL, size), "scenario": pool(SCENARIO_URL, size)}
    for p in app.state.pools.values():
        p.open()
    league.saved.clear()
    yield
    for p in app.state.pools.values():
        p.close()


def allow(
    request: Request, key: Annotated[str | None, Security(APIKeyHeader(name="X-API-Key", auto_error=False))]
) -> None:
    expected = os.environ.get("INTERNAL_API_KEY")
    if expected:
        if not key or not secrets.compare_digest(key.encode(), expected.encode()):
            raise HTTPException(401, "X-API-Key 헤더가 없거나 다릅니다")
    elif not request.client or request.client.host not in LOCAL:
        raise HTTPException(403, "INTERNAL_API_KEY를 정하지 않으면 같은 컴퓨터에서만 쓸 수 있습니다")


app = FastAPI(
    title="KBO DB 내부 API",
    description="선수 기록이 들어 있는 내부용 API. 예시 값 그대로 실행해 볼 수 있다. `/daily`와 `/requests`는"
    " 시나리오 DB를 읽으므로 `python -m kbo_db.daily demo --fast`를 먼저 실행해야 한다.",
    version="0.2.0",
    lifespan=lifespan,
    dependencies=[Depends(allow)],
)


def openapi_with_examples() -> dict:
    """예시 값을 Swagger 화면의 입력칸에 채운다. 화면은 schema의 examples가 아니라 parameter의 example을 읽는다."""
    if not app.openapi_schema:
        doc = FastAPI.openapi(app)
        for operation in (o for path in doc["paths"].values() for o in path.values()):
            for p in operation.get("parameters", []):
                if examples := p["schema"].get("examples"):
                    p["example"] = examples[0]
    return app.openapi_schema


app.openapi = openapi_with_examples


def error(status: int, message: str, details: list | None = None) -> JSONResponse:
    code = "invalid_request" if status == 422 else CODES.get(status, "error")
    return JSONResponse({"error": {"code": code, "message": message, "details": details or []}}, status)


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, e: StarletteHTTPException) -> JSONResponse:
    return error(e.status_code, str(e.detail))


@app.exception_handler(RequestValidationError)
async def invalid(request: Request, e: RequestValidationError) -> JSONResponse:
    details = [{"field": ".".join(map(str, x["loc"][1:])), "reason": x["msg"]} for x in e.errors()]
    return error(422, "입력 값이 올바르지 않습니다", details)


@app.exception_handler(psycopg.OperationalError)
@app.exception_handler(PoolTimeout)
async def no_database(request: Request, e: Exception) -> JSONResponse:
    if isinstance(e, psycopg.errors.QueryCanceled):
        return error(503, "조회가 제한 시간(5초)을 넘었습니다")
    hint = (
        "시나리오 DB가 없습니다. python -m kbo_db.daily demo --fast"
        if scenario_path(request)
        else "DB에 연결할 수 없습니다"
    )
    return error(503, hint)


def scenario_path(request: Request) -> bool:
    return request.url.path.startswith(("/daily", "/requests"))


def db(request: Request):
    with request.app.state.pools["scenario" if scenario_path(request) else "main"].connection() as conn:
        yield conn


DB = Annotated[psycopg.Connection, Depends(db)]
Season = Annotated[int, Query(ge=2008, le=2100, description="MLB 시즌", examples=[2026])]
Limit = Annotated[int, Query(ge=1, le=500, description="한 번에 받을 개수", examples=[20])]


def found(rows: list[dict], what: str) -> list[dict]:
    if not rows:
        raise HTTPException(404, f"{what}을(를) 찾을 수 없습니다")
    return rows


class UntilNextLoad:
    """적재할 때만 바뀌는 무거운 집계를 다음 적재까지 들고 있는다.

    적재 번호가 그대로면 저장한 답을 쓴다. 같은 답을 여러 요청이 동시에 계산하지 않도록 한 요청만 계산하고 나머지는 기다린다.
    """

    def __init__(self):
        self.saved: dict = {}
        self.locks: dict = {}

    def get(self, conn, key, compute):
        last = conn.execute(
            "SELECT max(run_id) AS n FROM ops.load_runs WHERE pipeline = 'statcast' AND status = 'success'"
        ).fetchone()["n"]
        with self.locks.setdefault(key, threading.Lock()):
            if key not in self.saved or self.saved[key][0] != last:
                self.saved[key] = (last, compute())
            return self.saved[key][1]


league = UntilNextLoad()


def sql(folder: str, number: str) -> str:
    return next((SQL_DIR / folder).glob(f"{number}*.sql")).read_text()


# --- 공통 ---


@app.get("/health", tags=["상태"])
def health(conn: DB) -> dict:
    last = conn.execute(
        "SELECT pipeline, max(finished_at) AS finished_at FROM ops.load_runs WHERE status = 'success' GROUP BY pipeline"
    ).fetchall()
    return {"status": "ok", "last_success": {r["pipeline"]: r["finished_at"] for r in last}}


@app.get("/quality", tags=["상태"])
def quality(conn: DB, pipeline: Annotated[str, Query(pattern="^(kbo|statcast)$", examples=["kbo"])] = "kbo") -> dict:
    """가장 최근에 성공한 적재의 품질 결과."""
    run = conn.execute(
        "SELECT run_id, finished_at, changes FROM ops.load_runs WHERE pipeline = %s AND status = 'success'"
        " ORDER BY run_id DESC LIMIT 1",
        (pipeline,),
    ).fetchall()
    run = found(run, "적재 이력")[0]
    run["rules"] = conn.execute(
        "SELECT dataset, rule, severity, checked, failed FROM ops.quality_results WHERE run_id = %s"
        " ORDER BY failed DESC, dataset, rule",
        (run["run_id"],),
    ).fetchall()
    return run


# --- KBO ---


@app.get("/teams", tags=["KBO"])
def teams(conn: DB) -> list[dict]:
    """팀명과 구단 계보. 같은 franchise_id면 이름만 바뀐 같은 구단이다."""
    return conn.execute(
        "SELECT t.team_id, t.name, t.franchise_id, f.name AS franchise, t.first_season, t.last_season"
        " FROM kbo.teams t JOIN kbo.franchises f USING (franchise_id) ORDER BY t.franchise_id, t.first_season"
    ).fetchall()


@app.get("/seasons/{season}/standings", tags=["KBO"])
def standings(season: Annotated[int, Path(ge=1900, le=2100, examples=[2022])], conn: DB) -> list[dict]:
    """시즌 순위와 팀 집계."""
    rows = conn.execute(
        "SELECT * FROM kbo.v_team_seasons WHERE season = %s ORDER BY regular_rank", (season,)
    ).fetchall()
    return found(rows, f"{season} 시즌")


@app.get("/players", tags=["KBO"])
def players(
    conn: DB,
    name: Annotated[str, Query(min_length=1, max_length=20, description="이름의 앞부분", examples=["김"])],
    limit: Limit = 50,
    offset: Annotated[int, Query(ge=0, le=100_000, description="건너뛸 개수", examples=[0])] = 0,
) -> dict:
    """이름으로 선수 찾기. 동명이인은 여러 명이 나오므로 소속과 기간을 함께 보여 준다."""
    pattern = name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    total = conn.execute("SELECT count(*) AS n FROM kbo.players WHERE name LIKE %s", (pattern,)).fetchone()["n"]
    items = conn.execute(
        "SELECT p.player_id, p.name, p.identity_status, min(ps.season) AS first_season, max(ps.season) AS last_season,"
        " array_agg(DISTINCT t.name) AS teams"
        " FROM kbo.players p JOIN kbo.player_seasons ps USING (player_id) JOIN kbo.teams t USING (team_id)"
        " WHERE p.name LIKE %s GROUP BY p.player_id ORDER BY p.name, first_season, p.player_id LIMIT %s OFFSET %s",
        (pattern, limit, offset),
    ).fetchall()
    return {"total": total, "limit": limit, "offset": offset, "items": items}


@app.get("/players/{player_id}", tags=["KBO"])
def player(player_id: Annotated[int, Path(ge=1, le=2**31 - 1, examples=[1])], conn: DB) -> dict:
    """선수의 시즌별 타격·투구 기록."""
    rows = conn.execute("SELECT * FROM kbo.players WHERE player_id = %s", (player_id,)).fetchall()
    who = found(rows, "선수")[0]
    for key, view in (("batting", "kbo.v_batting"), ("pitching", "kbo.v_pitching")):
        who[key] = conn.execute(f"SELECT * FROM {view} WHERE player_id = %s ORDER BY season", (player_id,)).fetchall()
    return who


# --- Statcast ---

Mlbam = Annotated[int, Path(ge=1, le=2**31 - 1, description="MLBAM 선수 번호", examples=[669302])]


@app.get("/statcast/pitch-mix", tags=["Statcast"])
def pitch_mix(conn: DB, season: Season) -> list[dict]:
    """한 시즌의 구종별 구성비, 평균 구속·회전수. 시즌 전체를 읽는 집계라 다음 적재까지 결과를 다시 쓴다."""
    args = {"from_season": season, "to_season": season}
    return found(
        league.get(conn, season, lambda: conn.execute(sql("queries", "07"), args).fetchall()), f"{season} 시즌"
    )


@app.get("/statcast/pitchers/{mlbam_id}/arsenal", tags=["Statcast"])
def arsenal(mlbam_id: Mlbam, conn: DB, season: Season) -> list[dict]:
    """한 투수의 구종별 구사율, 구속, 헛스윙률."""
    return found(conn.execute(sql("queries", "06"), {"pitcher": mlbam_id, "season": season}).fetchall(), "투구 기록")


@app.get("/statcast/pitchers/{mlbam_id}/pitches", tags=["Statcast"])
def pitch_list(
    mlbam_id: Mlbam,
    conn: DB,
    season: Season,
    limit: Limit = 100,
    after: Annotated[
        str | None,
        Query(pattern=r"^\d{4}-\d\d-\d\d_\d{1,9}_\d{1,4}_\d{1,4}$", description="앞 응답의 next 값. 처음에는 비운다"),
    ] = None,
) -> dict:
    """한 투수의 투구 하나하나. 건너뛴 만큼 읽는 OFFSET 대신 마지막 위치 다음부터 읽어, 뒤쪽 쪽도 똑같이 빠르다."""
    start: tuple = (date(season, 1, 1), 0, 0, 0)
    if after:
        day, *rest = after.split("_")
        try:
            start = max(start, (date.fromisoformat(day), *map(int, rest)))
        except ValueError as e:
            raise HTTPException(422, "after 값의 날짜가 올바르지 않습니다") from e
    rows = conn.execute(
        """
        SELECT game_date, game_pk, at_bat_number, pitch_number, batter, inning, balls, strikes, pitch_type,
               release_speed::float8, release_spin_rate, plate_x::float8, plate_z::float8, description, events
        FROM statcast.pitches
        WHERE pitcher = %s AND game_date >= %s AND game_date < make_date(%s, 1, 1)
          AND (game_date, game_pk, at_bat_number, pitch_number) > (%s, %s, %s, %s)
        ORDER BY game_date, game_pk, at_bat_number, pitch_number LIMIT %s
        """,
        (mlbam_id, start[0], season + 1, *start, limit + 1),
    ).fetchall()
    if not after:
        found(rows, "투구 기록")
    items = rows[:limit]
    more = len(rows) > limit
    keys = ("game_date", "game_pk", "at_bat_number", "pitch_number")
    return {"items": items, "next": "_".join(str(items[-1][k]) for k in keys) if more else None}


# --- 운영 시나리오 ---

Day = Annotated[date, Path(description="경기일", examples=["2026-09-20"])]


@app.get("/daily/runs", tags=["운영 시나리오"])
def daily_runs(conn: DB) -> list[dict]:
    """날짜별 처리 상태와 단계별 실행 횟수."""
    return conn.execute(
        "SELECT r.game_date, r.status, r.complete, r.clock_finished_at,"
        " jsonb_object_agg(s.step, jsonb_build_object('status', s.status, 'attempts', s.attempts)) AS steps"
        " FROM ops.daily_runs r JOIN ops.step_runs s USING (game_date) GROUP BY r.game_date ORDER BY r.game_date"
    ).fetchall()


@app.get("/daily/runs/{day}", tags=["운영 시나리오"])
def daily_run(day: Day, conn: DB) -> dict:
    """하루의 단계별 결과, 지금까지의 모든 시도, 품질 지표."""
    run = found(
        conn.execute("SELECT * FROM ops.daily_runs WHERE game_date = %s", (day,)).fetchall(), "그 날짜의 실행 기록"
    )
    one = run[0]
    one["steps"] = conn.execute(
        "SELECT step, status, attempts, seconds::float8, error, result FROM ops.step_runs WHERE game_date = %s"
        " ORDER BY position",
        (day,),
    ).fetchall()
    one["attempts"] = conn.execute(
        "SELECT step, status, clock_at, error FROM ops.step_attempts WHERE game_date = %s ORDER BY attempt_id", (day,)
    ).fetchall()
    one["metrics"] = conn.execute(
        "SELECT source, metric, value::float8, low::float8, high::float8, ok FROM ops.daily_metrics WHERE game_date = %s"
        " ORDER BY source, metric",
        (day,),
    ).fetchall()
    return one


@app.get("/daily/incidents", tags=["운영 시나리오"])
def daily_incidents(conn: DB) -> list[dict]:
    """장애 기록: 발생, 감지, 영향, 조치."""
    return conn.execute("SELECT * FROM ops.incidents ORDER BY clock_detected_at, incident_id").fetchall()


@app.get("/daily/corrections", tags=["운영 시나리오"])
def daily_corrections(
    conn: DB, day: Annotated[date, Query(description="경기일", examples=["2026-09-23"])], limit: Limit = 100
) -> list[dict]:
    """업체가 고쳐 보낸 투구의 이전 값과 이후 값."""
    return conn.execute(
        "SELECT game_pk, at_bat_number, pitch_number, op, changes FROM ops.corrections WHERE game_date = %s"
        " ORDER BY correction_id LIMIT %s",
        (day, limit),
    ).fetchall()


@app.get("/daily/player-links", tags=["운영 시나리오"])
def player_links(
    conn: DB, status: Annotated[str, Query(pattern="^(auto|review|confirmed)$", examples=["review"])] = "review"
) -> list[dict]:
    """업체 B 선수와 우리 선수의 대응. review는 사람의 확인을 기다리는 선수와 후보다."""
    return conn.execute(
        "SELECT l.vendor_player_id, v.name AS vendor_name, v.team, v.throws, l.status, l.method, l.mlbam_id,"
        " (SELECT jsonb_agg(jsonb_build_object('mlbam_id', p.mlbam_id, 'name', p.name)) FROM statcast.players p"
        "  WHERE p.mlbam_id = ANY(l.candidates)) AS candidates"
        " FROM vendor_b.player_links l JOIN vendor_b.players v USING (vendor_player_id) WHERE l.status = %s ORDER BY v.name",
        (status,),
    ).fetchall()


# --- 현업 요청 (docs/requests.md) ---


@app.get("/requests/opponent-starter", tags=["현업 요청"])
def opponent_starter(
    conn: DB, day: Annotated[date, Query(description="이 날짜까지의 기록으로 만든 리포트", examples=["2026-09-20"])]
) -> dict:
    """요청 1. 다음 상대 선발 투수가 볼카운트별로 무엇을 던지나? 아침에 만들어 둔 리포트를 읽는다."""
    row = conn.execute(
        "SELECT r.game_date AS data_until, r.version, r.complete, r.next_game, r.opponent,"
        " (r.payload->>'starter')::int AS starter, p.name AS starter_name, r.payload->'mix' AS mix"
        " FROM mart.reports r LEFT JOIN statcast.players p ON p.mlbam_id = (r.payload->>'starter')::int"
        " WHERE r.game_date = %s ORDER BY r.version DESC LIMIT 1",
        (day,),
    ).fetchall()
    return found(row, "그 날짜의 리포트")[0]


@app.get("/requests/bullpen", tags=["현업 요청"])
def bullpen(
    conn: DB,
    day: Annotated[date, Query(description="기준일. 이날까지 7일", examples=["2026-09-20"])],
    team: Annotated[str, Query(pattern="^[A-Z]{2,3}$", description="팀 약자", examples=["SEA"])] = "SEA",
) -> list[dict]:
    """요청 2. 우리 불펜이 최근 7일 동안 얼마나 던졌나?"""
    return found(conn.execute(sql("requests", "02"), {"team": team, "end": day}).fetchall(), "불펜 등판 기록")


@app.get("/requests/device-gap", tags=["현업 요청"])
def device_gap(
    conn: DB,
    start: Annotated[date, Query(examples=["2026-09-14"])],
    end: Annotated[date, Query(examples=["2026-09-27"])],
) -> list[dict]:
    """요청 3. 두 장비의 구속이 왜 다르게 나오나? 같은 투구의 차이를 장비별·구종별로 나눈다(업체 B는 합성 데이터)."""
    if not timedelta(0) <= end - start <= timedelta(days=366):
        raise HTTPException(422, "기간은 하루에서 1년 사이여야 합니다")
    return found(conn.execute(sql("requests", "03"), {"start": start, "end": end}).fetchall(), "짝지은 투구")
