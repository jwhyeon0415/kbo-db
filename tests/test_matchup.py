"""경기 준비 화면의 가상 데이터: 만들기, 상태 규칙, 기존 과정을 통과한 결과"""

import json
from collections import Counter
from datetime import timedelta

import psycopg
import pytest
from psycopg import conninfo

from kbo_db.config import REPORT_DIR
from kbo_db.matchup import build, generate, league
from kbo_db.matchup.pitchers import ALL, BULLPEN, STARTERS, THEIRS

LEAGUE = league.read()


@pytest.fixture(scope="module")
def season():
    return generate.season(LEAGUE)


def test_league_averages_do_not_identify_anyone():
    assert set(LEAGUE) == set(league.KEYS)
    assert not [
        k for group in LEAGUE.values() for k in group if any(part.isdigit() and len(part) > 1 for part in k.split("/"))
    ]


def test_same_seed_gives_the_same_season(season):
    assert generate.season(LEAGUE) == season
    assert generate.season(LEAGUE, seed=1) != season


def test_every_at_bat_follows_the_count(season):
    at_bats = {}
    for day, rows in season.items():
        for r in rows:
            at_bats.setdefault((day, r["game_pk"], r["at_bat_number"]), []).append(r)
    for pitches in at_bats.values():
        balls = strikes = 0
        for i, p in enumerate(pitches, 1):
            assert (p["pitch_number"], p["balls"], p["strikes"]) == (i, balls, strikes)
            assert ("events" in p) == (i == len(pitches))
            balls += p["type"] == "B"
            strikes += p["type"] == "S" and not (p["description"] == "foul" and strikes == 2)
        end = pitches[-1]["events"]
        assert (balls == 4) == (end == "walk") and (strikes == 3) == (end == "strikeout")


def test_starters_come_in_order_and_rest_between_starts(season):
    assert [generate.starter_on(THEIRS, d).name for d in generate.SERIES] == [p.name for p in STARTERS[:3]]
    for p in STARTERS:
        days = [d for d, rows in season.items() if any(r["pitcher"] == p.pid for r in rows)]
        assert min(b - a for a, b in zip(days, days[1:], strict=False)) >= timedelta(days=5)
    assert len({p.pid for p in ALL}) == len({p.name for p in ALL}) == len(ALL)
    assert all(p.name.endswith(" (SIM)") for p in ALL)


def test_virtual_workload_is_realistic(season):
    thrown = Counter((r["pitcher"], day) for day, rows in season.items() for r in rows)
    relief = {p.pid for p in BULLPEN}
    starts = sorted(n for (p, _), n in thrown.items() if p not in relief)
    relieved = sorted(n for (p, _), n in thrown.items() if p in relief)
    assert 80 <= starts[len(starts) // 2] <= 95 and starts[-1] <= 115
    assert 12 <= relieved[len(relieved) // 2] <= 24 and relieved[-1] <= 45


@pytest.mark.parametrize(
    ("yesterday", "three_days", "in_row", "expected"),
    [
        (0, 0, 0, ("여유", "")),
        (0, 29, 0, ("여유", "")),
        (0, 30, 0, ("확인", "3일 합 30구")),
        (1, 1, 1, ("확인", "어제 1구")),
        (20, 44, 1, ("확인", "어제 20구, 3일 합 44구")),
        (0, 45, 0, ("많이 던짐", "3일 합 45구")),
        (5, 10, 2, ("많이 던짐", "2일 연투")),
        (20, 50, 3, ("많이 던짐", "3일 연투, 3일 합 50구")),
    ],
)
def test_bullpen_status(yesterday, three_days, in_row, expected):
    assert build.status(yesterday, three_days, in_row) == expected


def test_only_its_own_database_can_be_reset():
    with pytest.raises(SystemExit):
        build.reset("postgresql://kbo:kbo@localhost:55432/kbo")


@pytest.fixture(scope="module")
def result(test_db_url, tmp_path_factory):
    """실제와 같은 과정. 작업용 DB를 건드리지 않게 이름을 바꿔 만들고 지운다."""
    patch = pytest.MonkeyPatch()
    name = conninfo.conninfo_to_dict(test_db_url)["dbname"] + "_matchup"
    patch.setattr(build, "DB_NAME", name)
    url = conninfo.make_conninfo(test_db_url, dbname=name)
    yield build.build(url, tmp_path_factory.mktemp("matchup") / "raw"), url
    patch.undo()
    with psycopg.connect(test_db_url, autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.mark.db
def test_pipeline_accepts_every_virtual_pitch(result):
    r, _ = result
    assert r["written"] == r["loaded"] > 25_000 and r["quarantined"] == r["rules_failed"] == 0
    assert r["rules_checked"] >= 15


@pytest.mark.db
def test_saved_report_is_what_the_code_makes(result):
    r, _ = result
    assert json.loads((REPORT_DIR / "matchup.json").read_text()) == json.loads(json.dumps(r))
    assert (REPORT_DIR / "matchup.md").read_text() == build.markdown(r)


@pytest.mark.db
def test_planted_habits_come_back(result):
    """정한 구사율과 나온 구사율의 차이가 우연으로 설명되는 범위(표준오차의 4배) 안이다."""
    r, _ = result
    for x in r["recovered"]:
        p = x["set_pct"] / 100
        assert abs(x["found_pct"] - x["set_pct"]) / 100 <= 4 * (p * (1 - p) / x["pitches"]) ** 0.5 + 0.001, x
    first, _, third = (g["starter"]["notes"] for g in r["games"])
    assert "슬라이더" in first[0] and "스플리터" in third[0] and "느림" in third[2]


@pytest.mark.db
def test_morning_view_uses_only_earlier_games(result):
    """2차전 아침에는 1차전 공이 '어제'에 있고, 그날 던질 공은 아직 없다."""
    r, url = result
    with psycopg.connect(url) as conn:
        for g, day in zip(r["games"], generate.SERIES, strict=True):
            for side, team in (("ours", "우리 팀"), ("theirs", "상대 팀")):
                rows = conn.execute(
                    "SELECT name, sum(pitches)::int FROM mart.pitcher_games JOIN statcast.players ON mlbam_id = pitcher"
                    " WHERE team = %s AND NOT is_starter AND game_date = %s GROUP BY name",
                    (team, day - timedelta(days=1)),
                ).fetchall()
                assert {p["name"]: p["days"][-1] for p in g["bullpen"][side] if p["days"][-1]} == dict(rows)
            before = conn.execute(
                "SELECT count(*) FROM statcast.pitches WHERE pitcher = %s AND game_date < %s", (g["game"], day)
            ).fetchone()[0]
            assert g["starter"]["pitches"] == before
