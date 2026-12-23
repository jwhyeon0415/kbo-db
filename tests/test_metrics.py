"""지표 계산. 손으로 셀 수 있는 작은 경기로 확인한다."""

from datetime import date

import pytest

from kbo_db.db import apply_schema
from kbo_db.kbo.load import load
from kbo_db.metrics import RULES, MetricError, build, step

pytestmark = pytest.mark.db

# 한 공격: (주자, 아웃, 점수, 결과, 원본 값, 원본 분모). 첫 타자 홈런, 볼넷, 2루타(1점), 고의4구, 삼진, 병살
HALF = [
    (0, 0, 0, "home_run", 2, 1),
    (0, 0, 1, "walk", 0.7, 1),
    (1, 0, 1, "double", 1.25, 1),
    (2, 0, 2, "intent_walk", 0.4, None),
    (3, 0, 2, "strikeout", 0, 1),
    (3, 1, 2, "grounded_into_double_play", 0, 1),
]


def play(conn, halves, day=date(2025, 7, 1), game=1):
    """halves의 공격을 1회 초부터 차례로 넣는다. 타석마다 공 두 개를 던지고 결과는 마지막 공에 적는다."""
    conn.execute("INSERT INTO statcast.games VALUES (%s, %s, 'HHH', 'AAA')", (game, day))
    score, number = {True: 0, False: 0}, 0
    for i, half in enumerate(halves):
        top, before = i % 2 == 0, dict(score)
        for bases, outs, runs, event, value, denom in half:
            number += 1
            score[top] = before[top] + runs
            for pitch in (1, 2):
                last = pitch == 2
                conn.execute(
                    "INSERT INTO statcast.pitches (game_date, game_pk, pitcher, batter, at_bat_number, pitch_number, inning,"
                    " outs_when_up, balls, strikes, home_score, away_score, is_top, stand, p_throws, type, description,"
                    " on_1b, on_2b, on_3b, events, woba_value, woba_denom)"
                    " VALUES (%s, %s, 10, 20, %s, %s, %s, %s, 0, 0, %s, %s, %s, 'R', 'R', 'S', 'x', %s, %s, %s, %s, %s, %s)",
                    (day, game, number, pitch, i // 2 + 1, outs, score[False], score[True], top,
                     *(20 if bases & b else None for b in (1, 2, 4)),
                     event if last else None, value if last else None, denom if last else None),
                )  # fmt: skip


@pytest.fixture
def ready(conn):
    apply_schema(conn)
    conn.execute("INSERT INTO statcast.players VALUES (10, 'P'), (20, 'B')")
    return conn


def test_plate_appearance_takes_what_happened_next(ready):
    play(ready, [HALF, HALF, HALF])
    rows = ready.execute(
        "SELECT pitches, start_score, next_score, next_bases, next_outs, result FROM statcast.v_plate_appearances"
        " ORDER BY at_bat_number"
    ).fetchall()
    assert rows[0] == (2, 0, 1, 0, 0, "HR")
    assert rows[2] == (2, 1, 2, 2, 0, "2B")
    assert rows[5] == (2, 2, 2, None, None, "OUT")  # 공격이 끝나 다음 상황이 없다
    assert rows[6][:3] == (2, 0, 1)  # 말 공격은 홈 팀 점수로 센다
    assert rows[-1][2:5] == (None, None, None)  # 경기의 마지막 타석


def test_run_expectancy_counts_runs_to_the_end_of_the_inning(ready):
    play(ready, [HALF, HALF, HALF])

    ready.execute(step("01"))
    found = {(b, o): (n, r) for _, b, o, n, r in ready.execute(step("02")).fetchall()}
    # 끝까지 기록된 공격은 둘이다. 주자 없는 무사는 2점과 1점이 남은 타석이 두 번씩
    assert found == {(0, 0): (4, 6), (1, 0): (2, 2), (2, 0): (2, 0), (3, 0): (2, 0), (3, 1): (2, 0)}
    ready.rollback()


def test_extra_innings_and_walk_offs_are_left_out(ready):

    play(ready, [HALF] * 20)
    ready.execute(step("01"))
    assert ready.execute("SELECT max(inning), count(DISTINCT (inning, is_top)) FROM used").fetchone() == (8, 16)
    ready.rollback()


def test_broken_rule_keeps_the_old_values(ready):
    """작은 자료라 24가지 상황이 다 없다. 오류 규칙에 걸리므로 아무것도 저장하지 않는다."""
    play(ready, [HALF, HALF, HALF])
    ready.commit()
    with pytest.raises(MetricError, match="24가지"):
        build(ready)
    assert ready.execute("SELECT count(*) FROM mart.run_expectancy").fetchone() == (0,)
    assert ready.execute("SELECT pipeline, status FROM ops.load_runs").fetchall() == [("metrics", "failed")]


def test_unknown_event_is_reported(ready):
    play(ready, [[*HALF[:-1], (3, 1, 2, "new_event", 0, 1)], HALF, HALF])
    ready.commit()
    with pytest.raises(MetricError, match="모르는 타석 결과"):
        build(ready)


def test_kbo_metrics_match_hand_calculation(conn, season_blocks):
    load(conn, *season_blocks)
    row = conn.execute(
        "SELECT era, fip, babip, runs, runs_allowed, win_pct, pythagorean_pct FROM kbo.v_team_metrics WHERE season = 2010 AND team = '두산'"
    ).fetchone()
    era, fip, babip, runs, allowed, win, pyth = map(float, row)
    assert era == pytest.approx(40 * 27 / 301) and fip == pytest.approx(era)  # 두 팀의 기록이 같아 리그 평균과 같다
    assert babip == pytest.approx((300 - 30) / (1050 - 240 - 30 + 0), abs=0.05)
    assert win == 0.5 and pyth == pytest.approx(runs**1.83 / (runs**1.83 + allowed**1.83))


@pytest.mark.parametrize(("column", "metric"), [("sf", "babip"), ("runs", "pythagorean_pct")])
def test_one_missing_input_empties_the_metric(conn, season_blocks, column, metric):
    """한 명만 비어도 합계가 작아지므로 그 팀은 비운다. 다른 팀은 그대로다."""
    load(conn, *season_blocks)
    conn.execute(
        f"UPDATE kbo.batting SET {column} = NULL WHERE player_season_id ="
        " (SELECT min(player_season_id) FROM kbo.player_seasons JOIN kbo.batting USING (player_season_id) WHERE season = 2010)"
    )
    rows = conn.execute(f"SELECT season, {metric} IS NULL FROM kbo.v_team_metrics").fetchall()
    assert sorted(rows) == [(2010, False), (2010, True), (2011, False), (2011, False)]
    conn.rollback()


def test_rules_have_unique_names():
    assert len({r[:2] for r in RULES}) == len(RULES)
