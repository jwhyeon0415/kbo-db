"""내부 조회 API. 전체 DB(선수 기록 포함)를 읽으므로 로컬·내부망용이다.

uvicorn kbo_db.api:app
"""

from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from psycopg.rows import dict_row
from psycopg.types.numeric import FloatLoader
from psycopg_pool import ConnectionPool

from kbo_db.config import DATABASE_URL, SQL_DIR


def numbers_as_float(conn) -> None:
    """numeric을 그대로 두면 JSON에 "0.255"처럼 문자열로 나간다."""
    conn.adapters.register_loader("numeric", FloatLoader)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 조회 전용 연결. 코드에 실수가 있어도 이 API로는 데이터를 바꿀 수 없다.
    options = "-c default_transaction_read_only=on -c statement_timeout=5000"
    with ConnectionPool(
        DATABASE_URL,
        min_size=1,
        max_size=5,
        kwargs={"row_factory": dict_row, "options": options},
        configure=numbers_as_float,
    ) as p:
        app.state.pool = p
        yield


app = FastAPI(title="KBO DB API", version="0.1.0", lifespan=lifespan)


def db(request: Request):
    with request.app.state.pool.connection() as conn:
        yield conn


DB = Annotated[object, Depends(db)]


def rows_or_404(rows: list[dict], what: str) -> list[dict]:
    if not rows:
        raise HTTPException(404, f"{what}을(를) 찾을 수 없습니다")
    return rows


@app.get("/health")
def health(conn: DB) -> dict:
    last = conn.execute(
        "SELECT pipeline, max(finished_at) AS finished_at FROM ops.load_runs WHERE status = 'success' GROUP BY pipeline"
    ).fetchall()
    return {"status": "ok", "last_success": {r["pipeline"]: r["finished_at"] for r in last}}


@app.get("/teams")
def teams(conn: DB) -> list[dict]:
    """팀명과 구단 계보. 같은 franchise_id면 이름만 바뀐 같은 구단이다."""
    return conn.execute(
        "SELECT t.team_id, t.name, t.franchise_id, f.name AS franchise, t.first_season, t.last_season"
        " FROM kbo.teams t JOIN kbo.franchises f USING (franchise_id) ORDER BY t.franchise_id, t.first_season"
    ).fetchall()


@app.get("/seasons/{season}/standings")
def standings(season: int, conn: DB) -> list[dict]:
    """시즌 순위와 팀 집계."""
    rows = conn.execute(
        "SELECT * FROM kbo.v_team_seasons WHERE season = %s ORDER BY regular_rank", (season,)
    ).fetchall()
    return rows_or_404(rows, f"{season} 시즌")


@app.get("/players")
def players(conn: DB, name: Annotated[str, Query(min_length=1)]) -> list[dict]:
    """이름으로 선수 찾기. 동명이인은 여러 명이 나오므로 소속과 기간을 함께 보여 준다."""
    return conn.execute(
        "SELECT p.player_id, p.name, p.identity_status, min(ps.season) AS first_season, max(ps.season) AS last_season,"
        " array_agg(DISTINCT t.name) AS teams"
        " FROM kbo.players p JOIN kbo.player_seasons ps USING (player_id) JOIN kbo.teams t USING (team_id)"
        " WHERE p.name = %s GROUP BY p.player_id ORDER BY first_season, p.player_id",
        (name,),
    ).fetchall()


@app.get("/players/{player_id}")
def player(player_id: int, conn: DB) -> dict:
    """선수의 시즌별 타격·투구 기록."""
    found = conn.execute("SELECT * FROM kbo.players WHERE player_id = %s", (player_id,)).fetchall()
    who = rows_or_404(found, "선수")[0]
    for key, view in (("batting", "kbo.v_batting"), ("pitching", "kbo.v_pitching")):
        who[key] = conn.execute(f"SELECT * FROM {view} WHERE player_id = %s ORDER BY season", (player_id,)).fetchall()
    return who


@app.get("/quality")
def quality(conn: DB, pipeline: str = "kbo") -> dict:
    """가장 최근에 성공한 적재의 품질 결과."""
    run = conn.execute(
        "SELECT run_id, finished_at, changes FROM ops.load_runs WHERE pipeline = %s AND status = 'success'"
        " ORDER BY run_id DESC LIMIT 1",
        (pipeline,),
    ).fetchall()
    run = rows_or_404(run, "적재 이력")[0]
    run["rules"] = conn.execute(
        "SELECT dataset, rule, severity, checked, failed FROM ops.quality_results WHERE run_id = %s"
        " ORDER BY failed DESC, dataset, rule",
        (run["run_id"],),
    ).fetchall()
    return run


@app.get("/statcast/pitch-mix")
def pitch_mix(conn: DB, season: Annotated[int, Query(ge=2008, le=2100)]) -> list[dict]:
    """한 시즌의 구종별 구성비, 평균 구속·회전수."""
    text = (SQL_DIR / "queries" / "07_pitch_mix.sql").read_text()
    return rows_or_404(conn.execute(text, {"from_season": season, "to_season": season}).fetchall(), f"{season} 시즌")


@app.get("/statcast/pitchers/{mlbam_id}/arsenal")
def arsenal(mlbam_id: int, conn: DB, season: Annotated[int, Query(ge=2008, le=2100)]) -> list[dict]:
    """한 투수의 구종별 구사율, 구속, 헛스윙률."""
    text = (SQL_DIR / "queries" / "06_pitch_arsenal.sql").read_text()
    return rows_or_404(conn.execute(text, {"pitcher": mlbam_id, "season": season}).fetchall(), "투구 기록")
