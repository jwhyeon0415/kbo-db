"""공개용 읽기 전용 API. 팀·시즌 집계만 담은 SQLite를 읽는다."""

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse

HERE = Path(__file__).parent
app = FastAPI(
    title="KBO DB 공개 API",
    description="KBO 팀·시즌 집계(1982~2022)와 MLB Statcast 구종 집계. 전체 DB는 로컬 PostgreSQL에서 실행한다.",
    version="0.1.0",
)


@app.middleware("http")
async def cache(request, call_next):
    """배포할 때만 바뀌는 데이터라 CDN이 오래 들고 있어도 된다. 새로 배포하면 캐시는 비워진다.

    브라우저는 매번 확인하게 해서 새 화면에 옛 스타일이 섞이지 않게 한다.
    """
    response = await call_next(request)
    if response.status_code == 200:
        response.headers["Cache-Control"] = "public, max-age=0, s-maxage=86400"
    return response


def query(sql: str, *args) -> list[dict]:
    with closing(sqlite3.connect(f"file:{HERE / 'public.sqlite'}?mode=ro&immutable=1", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute(sql, args)]


def found(rows: list[dict]) -> list[dict]:
    if not rows:
        raise HTTPException(404, "해당하는 데이터가 없습니다")
    return rows


@app.get("/", include_in_schema=False)
def home() -> FileResponse:
    return FileResponse(HERE / "index.html")


@app.get("/viz2022", include_in_schema=False)
def viz2022_page() -> FileResponse:
    return FileResponse(HERE / "viz2022.html")


@app.get("/{name}.{kind}", include_in_schema=False)
def asset(name: Literal["site", "charts"], kind: Literal["css", "js"]) -> FileResponse:
    path = HERE / f"{name}.{kind}"
    if not path.exists():
        raise HTTPException(404, "없는 파일입니다")
    return FileResponse(path)


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "tables": {r["name"]: r["rows"] for r in query("SELECT * FROM tables")}}


@app.get("/teams")
def teams() -> list[dict]:
    """팀명과 구단 계보. 같은 franchise_id면 이름만 바뀐 같은 구단이다."""
    return query("SELECT * FROM teams")


@app.get("/seasons/{season}/standings")
def standings(season: int) -> list[dict]:
    """시즌 순위와 팀 집계. pitcher_wins 등은 소속 선수 기록의 합이라 팀 공식 기록과 조금 다를 수 있다."""
    return found(query("SELECT * FROM team_seasons WHERE season = ? ORDER BY regular_rank", season))


@app.get("/franchises/{franchise_id}/seasons")
def franchise(franchise_id: int) -> list[dict]:
    """한 구단의 시즌별 순위와 집계. 옛 팀명 시즌도 이어서 나온다."""
    return found(query("SELECT * FROM team_seasons WHERE franchise_id = ? ORDER BY season", franchise_id))


@app.get("/statcast/pitch-mix")
def pitch_mix(season: Annotated[int, Query(ge=2008, le=2100)]) -> list[dict]:
    """MLB 정규시즌의 구종별 구성비와 평균 구속·회전수."""
    return found(query("SELECT * FROM pitch_mix WHERE season = ? ORDER BY pitches DESC", season))


@app.get("/viz2022/values")
def viz2022(
    view: Literal["season", "team", "role"],
    season: int | None = None,
    team: str | None = None,
    grp: Literal["main", "subs"] = "main",
) -> list[dict]:
    """2022년 프로젝트의 그래프 값과 DB에서 다시 계산한 값. season은 시즌, team과 role은 구단으로 고른다."""
    column, key = ("season", season) if view == "season" else ("team", team)
    if key is None:
        raise HTTPException(422, f"{column} 값이 필요합니다")
    return found(
        query(
            "SELECT team, season, rank, metric, value_2022, value_db FROM viz2022"
            f" WHERE view = ? AND grp = ? AND {column} = ? ORDER BY metric, season, rank",
            view, "subs" if view == "role" else grp, key,
        )
    )  # fmt: skip


@app.get("/quality")
def quality() -> list[dict]:
    """마지막 적재의 품질 규칙별 검사 수와 실패 수."""
    return query("SELECT * FROM quality")
