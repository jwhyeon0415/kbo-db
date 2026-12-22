import copy

import psycopg
import pytest
from fastapi.testclient import TestClient

from conftest import BAT, bat
from kbo_db import api
from kbo_db.config import SQL_DIR
from kbo_db.kbo import extract
from kbo_db.kbo.load import load, report

pytestmark = pytest.mark.db
TABLES = ["players", "player_seasons", "batting", "pitching", "fielding", "baserunning"]


def counts(conn):
    return {t: conn.execute(f"SELECT count(*) FROM kbo.{t}").fetchone()[0] for t in TABLES}


def touched(summary):
    return sum(c[k] for c in summary["changes"].values() for k in ("inserted", "updated", "deleted"))


def test_loading_twice_changes_nothing(conn, season_blocks):
    blocks, ranks = season_blocks
    load(conn, copy.deepcopy(blocks), ranks)
    first = counts(conn)
    again = load(conn, copy.deepcopy(blocks), ranks)
    assert first == {
        "players": 8, "player_seasons": 16, "batting": 16, "pitching": 4, "fielding": 16, "baserunning": 12,
    }  # fmt: skip
    assert counts(conn) == first
    assert touched(again) == 0


def test_corrected_and_removed_rows_are_synced(conn, season_blocks):
    blocks, ranks = season_blocks
    load(conn, copy.deepcopy(blocks), ranks)
    changed = copy.deepcopy(blocks)
    rows = next(b for b in changed if b.dataset == "batting" and b.team == "두산" and b.season == 2010).rows
    rows[0]["RBI"] = 99
    removed = next(b for b in changed if b.dataset == "baserunning" and b.team == "LG" and b.season == 2011).rows.pop()
    summary = load(conn, changed, ranks)
    assert summary["changes"]["batting"] == {"inserted": 0, "updated": 1, "deleted": 0, "total": 16}
    assert summary["changes"]["baserunning"] == {"inserted": 0, "updated": 0, "deleted": 1, "total": 11}
    assert removed["선수명"]


def test_bad_row_is_quarantined_with_its_source(conn, season_blocks):
    blocks, ranks = season_blocks
    target = next(b for b in blocks if b.dataset == "batting" and b.team == "두산" and b.season == 2010)
    target.rows[0]["H"] = 999
    load(conn, blocks, ranks)
    dataset, rules, source = conn.execute("SELECT dataset, rules, source FROM ops.quarantine").fetchone()
    assert (dataset, source) == ("batting", "by_team1/test[2010]#2")
    assert "안타 ≤ 타수" in rules
    assert counts(conn)["batting"] == 15


def test_failed_load_leaves_previous_data_and_a_failed_run(conn, season_blocks):
    blocks, ranks = season_blocks
    load(conn, copy.deepcopy(blocks), ranks)
    before = counts(conn)
    broken = [b for b in copy.deepcopy(blocks) if not (b.dataset == "pitching" and b.season == 2011)]
    with pytest.raises(ValueError):
        load(conn, broken, ranks)
    assert counts(conn) == before
    assert conn.execute("SELECT status FROM ops.load_runs ORDER BY run_id").fetchall() == [
        ("success",),
        ("failed",),
    ]


def test_homonym_renumbering_does_not_break_the_load(conn, season_blocks):
    blocks, ranks = season_blocks
    target = next(b for b in blocks if b.dataset == "batting" and b.team == "두산" and b.season == 2010)
    extra = extract.to_dicts([BAT, bat("가타자일", "두산", g=50)], "extra")[0]
    target.rows.append(extra)
    load(conn, copy.deepcopy(blocks), ranks)
    target.rows[-1]["G"] = 140
    load(conn, copy.deepcopy(blocks), ranks)
    again = load(conn, copy.deepcopy(blocks), ranks)
    assert touched(again) == 0


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE kbo.batting SET hits = ab + 1",
        "UPDATE kbo.pitching SET er = runs + 1",
        "UPDATE kbo.fielding SET position = '지명타자'",
        "INSERT INTO kbo.team_seasons VALUES (2010, 99, 1, NULL)",
        "INSERT INTO kbo.player_seasons (player_id, season, team_id, player_name, homonym_no)"
        " SELECT min(player_id), 1990, 2, '가', 1 FROM kbo.players",
    ],
)
def test_database_refuses_invalid_data_on_its_own(conn, season_blocks, statement):
    load(conn, *season_blocks)
    with pytest.raises(psycopg.errors.IntegrityError):
        conn.execute(statement)
    conn.rollback()


def test_every_query_runs(conn, season_blocks):
    load(conn, *season_blocks)
    for path in sorted((SQL_DIR / "queries").glob("*.sql")):
        text = path.read_text()
        conn.execute(
            text, {"season": 2011, "pitcher": 1, "from_season": 2024, "to_season": 2026} if "%(" in text else None
        ).fetchall()


def test_public_report_has_no_player_names(conn, season_blocks):
    blocks, ranks = season_blocks
    blocks[0].rows[0]["H"] = 999
    text = report(load(conn, blocks, ranks))
    assert "| batting |" in text
    assert "타자일" not in text and "투수일" not in text


def test_api(conn, season_blocks, test_db_url, monkeypatch):
    load(conn, *season_blocks)
    monkeypatch.setattr(api, "DATABASE_URL", test_db_url)
    with TestClient(api.app) as client:
        assert client.get("/health").json()["status"] == "ok"
        assert len(client.get("/teams").json()) == 23
        table = client.get("/seasons/2010/standings").json()
        assert [(r["team"], r["regular_rank"]) for r in table] == [("두산", 1), ("LG", 2)]
        assert table[0]["hr"] == 30
        assert isinstance(table[0]["avg"], float) and isinstance(table[0]["era"], float)
        assert client.get("/seasons/1990/standings").status_code == 404
        (found,) = client.get("/players", params={"name": "가타자일"}).json()
        seasons = client.get(f"/players/{found['player_id']}").json()["batting"]
        assert [s["season"] for s in seasons] == [2010, 2011]
        assert client.get("/players/999999").status_code == 404
        assert client.get("/players").status_code == 422
        assert client.get("/quality").json()["rules"]
        assert client.get("/statcast/pitch-mix", params={"season": 2025}).status_code == 404
        assert client.get("/statcast/pitchers/1/arsenal", params={"season": 2025}).status_code == 404
        with api.app.state.pool.connection() as ro, pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            ro.execute("DELETE FROM kbo.batting")
