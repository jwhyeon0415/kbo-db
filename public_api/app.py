"""공개용 읽기 전용 API. 팀·시즌 집계만 담은 SQLite를 읽는다."""

import sqlite3
from contextlib import closing
from pathlib import Path as File
from typing import Annotated, Literal
from urllib.parse import urlencode

from fastapi import FastAPI, HTTPException, Path, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

HERE = File(__file__).parent
app = FastAPI(
    title="KBO DB 공개 API",
    description="KBO 팀·시즌 집계(1982~2022), MLB 구종 집계, 세이버메트릭스 지표와 검사 결과, 운영 시나리오와 방법 비교 결과, 가상 선수로 만든 경기 준비 자료. 전체 DB는 로컬 PostgreSQL에서 실행한다.",
    version="0.5.0",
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


# 서비스 화면의 제목. 본문은 {이름}.html, 메뉴와 하단은 layout.html에 있다
TITLES = {
    "index": "덕트릭스 DUGTRIX",
    "matchup": "경기 준비 (시뮬레이션 데이터) - 덕트릭스",
    "ops": "데이터 운영 - 덕트릭스",
    "analysis": "분석 - 덕트릭스",
    "metrics": "지표가 만들어지는 과정 - 덕트릭스",
    "about": "프로젝트 소개 - 덕트릭스",
}


def screen(name: str) -> HTMLResponse:
    layout, body = (((HERE / f"{f}.html").read_text(encoding="utf-8")) for f in ("layout", name))
    layout = layout.replace(f'data-nav="{name}"', 'aria-current="page"').replace("{{title}}", TITLES[name])
    return HTMLResponse(layout.replace("{{body}}", body))


@app.get("/", include_in_schema=False, response_model=None)
def home(day: str | None = None) -> HTMLResponse | RedirectResponse:
    """홈. 운영 현황이 첫 화면이던 때의 날짜 링크(/?day=...)는 데이터 운영의 같은 날짜로 보낸다."""
    return screen("index") if day is None else RedirectResponse(f"/ops?{urlencode({'day': day})}")


@app.get("/dev", include_in_schema=False)
def dev_home() -> FileResponse:
    return FileResponse(HERE / "dev-index.html")


@app.get("/dev/{page}", include_in_schema=False)
def dev(page: Literal["matchup", "pipeline", "analysis", "viz2022"]) -> FileResponse:
    return FileResponse(HERE / f"dev-{page}.html")


TYPES = {"css": "text/css", "js": "text/javascript"}


@app.get("/{name}.{kind}", include_in_schema=False)
def asset(name: Literal["site", "charts", "app"], kind: Literal["css", "js"]) -> FileResponse:
    path = HERE / f"{name}.{kind}"
    if not path.exists():
        raise HTTPException(404, "없는 파일입니다")
    return FileResponse(path, media_type=TYPES[kind])


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "tables": {r["name"]: r["rows"] for r in query("SELECT * FROM tables")}}


@app.get("/teams")
def teams() -> list[dict]:
    """팀명과 구단 계보. 같은 franchise_id면 이름만 바뀐 같은 구단이다."""
    return query("SELECT * FROM teams")


@app.get("/seasons/{season}/standings")
def standings(season: Annotated[int, Path(examples=[2022])]) -> list[dict]:
    """시즌 순위와 팀 집계. pitcher_wins 등은 소속 선수 기록의 합이라 팀 공식 기록과 조금 다를 수 있다."""
    return found(query("SELECT * FROM team_seasons WHERE season = ? ORDER BY regular_rank", season))


@app.get("/franchises/{franchise_id}/seasons")
def franchise(franchise_id: Annotated[int, Path(examples=[1])]) -> list[dict]:
    """한 구단의 시즌별 순위와 집계. 옛 팀명 시즌도 이어서 나온다."""
    return found(query("SELECT * FROM team_seasons WHERE franchise_id = ? ORDER BY season", franchise_id))


@app.get("/statcast/pitch-mix")
def pitch_mix(season: Annotated[int, Query(ge=2008, le=2100, examples=[2026])]) -> list[dict]:
    """MLB 정규시즌의 구종별 구성비와 평균 구속·회전수."""
    return found(query("SELECT * FROM pitch_mix WHERE season = ? ORDER BY pitches DESC", season))


@app.get("/viz2022/values")
def viz2022(
    view: Literal["season", "team", "role"],
    season: Annotated[int | None, Query(description="view=season일 때", examples=[2021])] = None,
    team: Annotated[str | None, Query(description="view=team, role일 때", examples=["두산"])] = None,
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


@app.get("/ops/summary", tags=["운영 시나리오"])
def ops_summary() -> dict[str, dict]:
    """가상 일정으로 재현한 결과. demo는 14일 시연, season은 2026 시즌 전체다."""
    out: dict[str, dict] = {"demo": {}, "season": {}}
    for r in query("SELECT * FROM ops_summary"):
        out[r["mode"]][r["name"]] = r["value"]
    return out


@app.get("/ops/steps", tags=["운영 시나리오"])
def ops_steps() -> list[dict]:
    """14일 시연의 날짜별·단계별 상태와 실행 횟수."""
    return query("SELECT * FROM ops_steps ORDER BY game_date, position")


@app.get("/ops/quality", tags=["운영 시나리오"])
def ops_quality() -> list[dict]:
    """14일 시연의 품질 지표와 그날의 평소 범위(low~high)."""
    return query("SELECT * FROM ops_quality ORDER BY metric, game_date")


@app.get("/ops/incidents", tags=["운영 시나리오"])
def ops_incidents() -> list[dict]:
    """14일 시연에서 일부러 일으킨 장애의 발생, 감지, 영향, 조치, 재발 방지."""
    return query("SELECT * FROM ops_incidents ORDER BY game_date")


@app.get("/experiments", tags=["방법 비교"])
def experiments() -> list[dict]:
    """파이프라인 방법 7가지의 측정 값과 선택 이유. 개인 컴퓨터에서 쟀다."""
    results = query("SELECT * FROM experiments")
    notes = query("SELECT * FROM experiment_notes ORDER BY position")
    return [n | {"results": [r for r in results if r["name"] == n["name"]]} for n in notes]


Season = Annotated[int, Query(ge=2024, le=2026, examples=[2026])]


@app.get("/analysis/locations", tags=["MLB 분석"])
def locations(season: Season, pitch_type: Annotated[str, Query(pattern="^[A-Z]{2}$", examples=["FF"])]) -> list[dict]:
    """홈플레이트를 지난 위치의 분포. x, z는 0.25ft 칸 번호이고 포수가 보는 방향이다."""
    return found(
        query("SELECT x, z, pitches, pct FROM locations WHERE season = ? AND pitch_type = ?", season, pitch_type)
    )


@app.get("/analysis/movement", tags=["MLB 분석"])
def movement(season: Season, p_throws: Literal["R", "L"] = "R") -> list[dict]:
    """구종별 평균 구속과 움직임(인치). 리그 전체 값이다."""
    return found(
        query("SELECT * FROM movement WHERE season = ? AND p_throws = ? ORDER BY pitches DESC", season, p_throws)
    )


@app.get("/analysis/counts", tags=["MLB 분석"])
def counts(season: Season) -> list[dict]:
    """볼카운트별로 던진 공의 종류. fast(포심·싱커·커터), breaking(슬라이더·커브 계열), offspeed(체인지업·스플리터 등)."""
    return found(query("SELECT * FROM counts WHERE season = ? ORDER BY balls, strikes, kind", season))


METRICS = ["지표"]


@app.get("/metrics/coverage", tags=METRICS)
def metric_coverage() -> list[dict]:
    """KBO 지표를 시즌마다 계산할 수 있는지. 안 되는 시즌은 missing에 없는 기록을 적는다."""
    return query("SELECT * FROM metric_coverage")


@app.get("/metrics/teams", tags=METRICS)
def team_metrics(season: Annotated[int, Query(ge=1982, le=2022, examples=[2022])]) -> list[dict]:
    """KBO 팀의 FIP, BABIP, 피타고리안 승률. 입력 기록이 없는 시즌은 null이다. 소속 선수 기록의 합으로 계산했다."""
    return found(query("SELECT * FROM team_metrics WHERE season = ? ORDER BY regular_rank", season))


@app.get("/metrics/run-expectancy", tags=METRICS)
def run_expectancy(season: Season) -> list[dict]:
    """MLB 득점 기대값. bases는 1루 1 + 2루 2 + 3루 4이고, runs는 이닝이 끝날 때까지 나는 평균 점수다."""
    return found(query("SELECT * FROM run_expectancy WHERE season = ? ORDER BY bases, outs", season))


@app.get("/metrics/woba", tags=METRICS)
def woba(season: Season) -> dict:
    """MLB 타석 결과의 득점 가치와 wOBA 가중치, 원본 값과의 비교. 리그와 팀 단위 값이다."""
    return found(query("SELECT * FROM woba_seasons WHERE season = ?", season))[0] | {
        "weights": query("SELECT * FROM woba_weights WHERE season = ? ORDER BY weight", season),
        "teams": query("SELECT * FROM team_woba WHERE season = ? ORDER BY woba DESC", season),
    }


@app.get("/metrics/checks", tags=METRICS)
def metric_checks() -> list[dict]:
    """지표를 만들 때마다 하는 검사. error에 걸리면 지표를 바꾸지 않고, warn은 건수만 남긴다."""
    return query(
        "SELECT dataset, rule, severity, checked, failed FROM quality WHERE pipeline = 'metrics' ORDER BY severity, rule"
    )


Game = Annotated[int, Query(ge=1, le=3, description="3연전 가운데 몇 번째 경기", examples=[1])]
VIRTUAL = ["경기 준비 (시뮬레이션 데이터)"]


@app.get("/matchup/games", tags=VIRTUAL)
def matchup_games() -> list[dict]:
    """가상 3연전과 상대 선발. 이름 뒤의 (SIM)은 시뮬레이션 선수라는 표시다. 선수와 경기는 모두 만든 것이고 실제 선수의 기록이 아니다."""
    return query("SELECT * FROM virtual_games ORDER BY game")


@app.get("/matchup/starter", tags=VIRTUAL)
def matchup_starter(game: Game) -> dict:
    """상대 선발(가상)의 핵심 3줄, 구종, 볼카운트별 구종, 등판별 구속과 투구 수. 그 경기 전날까지의 기록이다."""
    return query("SELECT * FROM virtual_games WHERE game = ?", game)[0] | {
        "small": query("SELECT value FROM virtual_rules WHERE name = 'small'")[0]["value"],
        "notes": [r["text"] for r in query("SELECT text FROM virtual_notes WHERE game = ? ORDER BY position", game)],
        "arsenal": query(
            "SELECT stand, pitch_type, pitches, usage_pct, avg_kmh, swings, whiff_pct FROM virtual_arsenal"
            " WHERE game = ? ORDER BY stand = '전체' DESC, stand, pitches DESC", game,
        ),
        "counts": query(
            "SELECT stand, balls, strikes, pitch_type, pitches, count_pitches, usage_pct FROM virtual_counts"
            " WHERE game = ? ORDER BY stand, balls, strikes, pitches DESC", game,
        ),
        "recent": query(
            "SELECT starts_ago, pitches, pitch_type, avg_kmh FROM virtual_recent WHERE game = ? ORDER BY starts_ago", game
        ),
    }  # fmt: skip


@app.get("/matchup/locations", tags=VIRTUAL)
def matchup_locations(
    game: Game,
    stand: Annotated[Literal["L", "R"], Query(description="타석")],
    pitch_type: Annotated[str, Query(pattern="^[A-Z]{2}$", examples=["FF"])],
) -> list[dict]:
    """상대 선발(가상)의 공이 들어온 위치. x, z는 15cm 칸 번호이고 포수가 보는 방향이다."""
    return found(
        query(
            "SELECT x, z, pitches, pct FROM virtual_locations WHERE game = ? AND stand = ? AND pitch_type = ?",
            game, stand, pitch_type,
        )
    )  # fmt: skip


@app.get("/matchup/bullpen", tags=VIRTUAL)
def matchup_bullpen(game: Game, team: Literal["ours", "theirs"]) -> dict:
    """그 경기 날 아침의 불펜 상태(가상). days는 7일 전부터 어제까지다. 상태를 나누는 기준은 예시 값이다."""
    days = query("SELECT * FROM virtual_bullpen_days WHERE game = ? AND team = ? ORDER BY days_ago DESC", game, team)
    arms = query("SELECT * FROM virtual_bullpen WHERE game = ? AND team = ? ORDER BY position", game, team)
    hidden = ("game", "team", "position")
    return {
        "rules": {r["name"]: r["value"] for r in query("SELECT * FROM virtual_rules WHERE name <> 'small'")},
        "played": [bool(d["team_played"]) for d in days if d["name"] == arms[0]["name"]],
        "pitchers": [
            {k: v for k, v in a.items() if k not in hidden}
            | {"days": [d["pitches"] for d in days if d["name"] == a["name"]]}
            for a in arms
        ],
    }


@app.get("/quality")
def quality() -> list[dict]:
    """마지막 적재의 품질 규칙별 검사 수와 실패 수."""
    return query("SELECT * FROM quality")


# 개발 기록에만 남긴 화면의 예전 주소
MOVED = {"pipeline": "/dev/pipeline", "viz2022": "/dev/viz2022"}


@app.get("/{page}", include_in_schema=False, response_model=None)
def page(
    request: Request, page: Literal["matchup", "ops", "analysis", "metrics", "about", "pipeline", "viz2022"]
) -> HTMLResponse | RedirectResponse:
    if page not in MOVED:
        return screen(page)
    return RedirectResponse(MOVED[page] + (f"?{request.url.query}" if request.url.query else ""))
