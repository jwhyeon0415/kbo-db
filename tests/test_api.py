"""내부 API. 합성 자료로 응답·오류 형식·접근 제한을 확인하고, 실제 DB가 있으면 Swagger 예시도 모두 실행한다."""

from datetime import date

import psycopg
import pytest
from fastapi.testclient import TestClient

from kbo_db import api
from kbo_db.config import DATABASE_URL, SCENARIO_URL
from kbo_db.db import load_run
from kbo_db.kbo.load import load

db = pytest.mark.db


@pytest.fixture
def client(conn, season_blocks, test_db_url, monkeypatch):
    load(conn, *season_blocks)
    conn.commit()
    monkeypatch.setattr(api, "DATABASE_URL", test_db_url)
    monkeypatch.setattr(api, "SCENARIO_URL", test_db_url)
    monkeypatch.delenv("INTERNAL_API_KEY", raising=False)
    with TestClient(api.app) as c:
        yield c


@db
def test_kbo_endpoints(client):
    assert client.get("/health").json()["status"] == "ok"
    assert len(client.get("/teams").json()) == 23
    table = client.get("/seasons/2010/standings").json()
    assert [(r["team"], r["regular_rank"]) for r in table] == [("두산", 1), ("LG", 2)]
    assert table[0]["hr"] == 30
    assert isinstance(table[0]["avg"], float) and isinstance(table[0]["era"], float)
    (who,) = client.get("/players", params={"name": "가타자일"}).json()["items"]
    assert [s["season"] for s in client.get(f"/players/{who['player_id']}").json()["batting"]] == [2010, 2011]
    assert client.get("/quality").json()["rules"]


@db
def test_pages_cover_everything_once(client, conn):
    first = client.get("/players", params={"name": "가", "limit": 3}).json()
    rest = client.get("/players", params={"name": "가", "limit": 3, "offset": 3}).json()
    names = [p["name"] for p in first["items"] + rest["items"]]
    assert first["total"] == len(names) == len(set(names)) == 4
    assert client.get("/players", params={"name": "%"}).json()["total"] == 0  # 특수 문자를 글자 그대로 찾는다

    conn.execute("INSERT INTO statcast.players VALUES (1, 'x'), (2, 'y')")
    conn.execute("INSERT INTO statcast.games VALUES (1, '2026-05-01', 'A', 'B'), (2, '2026-05-02', 'A', 'B')")
    conn.execute(
        "INSERT INTO statcast.pitches (game_date, game_pk, pitcher, batter, at_bat_number, pitch_number, inning,"
        " outs_when_up, balls, strikes, is_top, stand, p_throws, type, description)"
        " SELECT date '2026-04-30' + g, g, 1, 2, a, n, 1, 0, 0, 0, true, 'L', 'R', 'S', 'foul'"
        " FROM generate_series(1, 2) g, generate_series(1, 5) a, generate_series(1, 3) n"
    )
    conn.commit()
    seen, after = [], None
    while True:
        params = {"season": 2026, "limit": 7} | ({"after": after} if after else {})
        page = client.get("/statcast/pitchers/1/pitches", params=params).json()
        seen += [(p["game_date"], p["at_bat_number"], p["pitch_number"]) for p in page["items"]]
        after = page["next"]
        if not after:
            break
    assert len(seen) == 30 and seen == sorted(set(seen))


@db
def test_league_summary_is_reused_until_the_next_load(client, conn):
    def add(number, kind):
        conn.execute(
            "INSERT INTO statcast.pitches (game_date, game_pk, pitcher, batter, at_bat_number, pitch_number, inning,"
            " outs_when_up, balls, strikes, is_top, stand, p_throws, pitch_type, type, description)"
            " VALUES ('2026-05-01', 1, 1, 2, 1, %s, 1, 0, 0, 0, true, 'L', 'R', %s, 'S', 'foul')",
            (number, kind),
        )
        conn.commit()

    def kinds():
        return {r["pitch_type"] for r in client.get("/statcast/pitch-mix", params={"season": 2026}).json()}

    conn.execute("INSERT INTO statcast.players VALUES (1, 'x'), (2, 'y')")
    conn.execute("INSERT INTO statcast.games VALUES (1, '2026-05-01', 'A', 'B')")
    add(1, "FF")
    assert kinds() == {"FF"}
    add(2, "SL")
    assert kinds() == {"FF"}  # 적재가 끝났다는 기록이 없으면 저장한 답을 쓴다
    with load_run(conn, "statcast"):
        pass
    assert kinds() == {"FF", "SL"}


@db
@pytest.mark.parametrize(
    "path, status, code",
    [
        ("/seasons/1990/standings", 404, "not_found"),
        ("/players/999999", 404, "not_found"),
        ("/nowhere", 404, "not_found"),
        ("/players", 422, "invalid_request"),
        ("/players?name=a&limit=9999", 422, "invalid_request"),
        ("/seasons/abc/standings", 422, "invalid_request"),
        ("/statcast/pitch-mix?season=2025", 404, "not_found"),
        ("/statcast/pitchers/1/arsenal?season=2025", 404, "not_found"),
        ("/statcast/pitchers/1/pitches?season=2025&after=2025-13-01_1_1_1", 422, "invalid_request"),
        ("/daily/runs/2026-09-20", 404, "not_found"),
        ("/requests/device-gap?start=2026-09-02&end=2026-09-01", 422, "invalid_request"),
    ],
)
def test_errors_share_one_shape(client, path, status, code):
    res = client.get(path)
    assert (res.status_code, res.json()["error"]["code"]) == (status, code)
    assert set(res.json()["error"]) == {"code", "message", "details"} and res.json()["error"]["message"]


@db
def test_key_is_required_when_set_and_only_local_without_it(client, monkeypatch):
    monkeypatch.setenv("INTERNAL_API_KEY", "right-key")
    assert client.get("/teams").status_code == 401
    assert client.get("/teams", headers={"X-API-Key": "wrong"}).json()["error"]["code"] == "unauthorized"
    assert client.get("/teams", headers={"X-API-Key": "right-key"}).status_code == 200
    monkeypatch.delenv("INTERNAL_API_KEY")
    with TestClient(api.app, client=("203.0.113.5", 1234)) as outside:
        assert outside.get("/teams").status_code == 403


@db
def test_api_cannot_write(client):
    with api.app.state.pools["main"].connection() as c, pytest.raises(psycopg.errors.InsufficientPrivilege):
        c.execute("SET default_transaction_read_only = off")
        c.commit()
        c.execute("DELETE FROM kbo.batting")


def test_missing_database_is_reported_not_crashed(monkeypatch):
    monkeypatch.setattr(api, "SCENARIO_URL", "postgresql://kbo:kbo@localhost:1/none")
    with TestClient(api.app, raise_server_exceptions=False) as c:
        res = c.get("/daily/runs")
        assert res.status_code == 503 and "daily demo" in res.json()["error"]["message"]


def examples():
    """OpenAPI 문서의 예시만으로 만든 요청. 필수 값에 예시가 없으면 여기서 실패한다."""
    for path, methods in api.app.openapi()["paths"].items():
        query = {}
        for p in methods["get"].get("parameters", []):
            shown = p["schema"].get("examples")
            if p["in"] == "header":
                continue
            if not shown:
                assert not p["required"], f"{path}의 {p['name']}에 예시가 없음"
                continue
            if p["in"] == "path":
                path = path.replace("{" + p["name"] + "}", str(shown[0]))
            else:
                query[p["name"]] = shown[0]
        yield path, query


def test_every_required_parameter_has_an_example():
    assert len(list(examples())) == 17
    for methods in api.app.openapi()["paths"].values():
        for p in methods["get"].get("parameters", []):
            if p["required"]:
                assert "example" in p, f"{p['name']}: Swagger 입력칸이 비어 있게 됨"


@db
def test_swagger_examples_work_on_the_real_database(monkeypatch):
    for url, table in ((DATABASE_URL, "statcast.loaded_days"), (SCENARIO_URL, "ops.daily_runs")):
        try:
            with psycopg.connect(url, connect_timeout=3) as c:
                if not c.execute(f"SELECT count(*) FROM {table} WHERE game_date = %s", (date(2026, 9, 27),)).fetchone()[
                    0
                ]:
                    pytest.skip("전체 데이터가 없음")
        except psycopg.Error:
            pytest.skip("전체 데이터가 없음")
    monkeypatch.delenv("INTERNAL_API_KEY", raising=False)
    with TestClient(api.app) as c:
        failed = {p: r.text[:200] for p, q in examples() if (r := c.get(p, params=q)).status_code != 200}
    assert failed == {}
