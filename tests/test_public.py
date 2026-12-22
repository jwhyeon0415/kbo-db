"""공개용 API와 공개 범위. 저장소에 있는 public.sqlite를 그대로 검사하므로 PostgreSQL이 없어도 된다."""

import importlib.util
import sqlite3

import pytest
from fastapi.testclient import TestClient

from kbo_db.config import ROOT
from kbo_db.export_public import EXPORTS, export

DB = ROOT / "public_api" / "public.sqlite"
spec = importlib.util.spec_from_file_location("public_app", ROOT / "public_api" / "app.py")
public_app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(public_app)


@pytest.fixture(scope="module")
def client():
    return TestClient(public_app.app)


def test_public_file_has_only_team_level_tables():
    with sqlite3.connect(DB) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        columns = {c[1] for t in tables for c in conn.execute(f"PRAGMA table_info({t})")}
    assert tables == set(EXPORTS)
    assert not {c for c in columns if any(w in c for w in ("player", "pitcher_id", "batter", "mlbam"))}


def test_public_endpoints(client):
    assert client.get("/health").json()["tables"]["kbo.team_seasons"] == 333
    top = client.get("/seasons/2022/standings").json()
    assert [r["regular_rank"] for r in top] == list(range(1, 11))
    doosan = client.get("/franchises/1/seasons").json()
    assert (doosan[0]["team"], doosan[-1]["team"], len(doosan)) == ("OB", "두산", 41)
    for season in (2024, 2025, 2026):
        mix = client.get("/statcast/pitch-mix", params={"season": season}).json()
        assert sum(r["usage_pct"] for r in mix) == pytest.approx(100, abs=0.5)
    assert client.get("/quality").json()
    assert "KBO DB" in client.get("/").text
    assert client.get("/seasons/1900/standings").status_code == 404
    assert client.get("/players/1").status_code == 404
    assert "s-maxage" in client.get("/teams").headers["cache-control"]


@pytest.mark.db
def test_export_contains_no_player_name(conn, season_blocks, tmp_path):
    from kbo_db.db import apply_schema
    from kbo_db.kbo.load import load

    apply_schema(conn)
    load(conn, *season_blocks)
    counts = export(conn, tmp_path / "p.sqlite")
    assert counts["team_seasons"] == 4
    dump = "\n".join(sqlite3.connect(tmp_path / "p.sqlite").iterdump())
    assert "두산" in dump and "타자일" not in dump and "투수일" not in dump
