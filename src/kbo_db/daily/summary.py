"""조회용 요약 표. 날짜 단위로 지우고 다시 만들기 때문에 바뀐 날짜만 갱신할 수 있다."""

from datetime import date

SWING = "('swinging_strike', 'swinging_strike_blocked', 'foul', 'foul_tip', 'hit_into_play', 'foul_bunt', 'missed_bunt', 'bunt_foul_tip')"
WHIFF = "('swinging_strike', 'swinging_strike_blocked', 'missed_bunt')"

PITCH_COUNTS = f"""
    SELECT game_date, pitcher, stand, COALESCE(pitch_type, '?') AS pitch_type, balls, strikes, count(*) AS pitches,
           count(*) FILTER (WHERE description IN {SWING}) AS swings,
           count(*) FILTER (WHERE description IN {WHIFF}) AS whiffs,
           count(release_speed) AS speed_n, COALESCE(sum(release_speed::float8), 0) AS speed_sum
    FROM statcast.pitches WHERE game_date BETWEEN %(start)s AND %(end)s
    GROUP BY 1, 2, 3, 4, 5, 6"""

# 선발은 각 팀에서 가장 먼저 던진 투수
PITCHER_GAMES = """
    SELECT p.game_date, p.game_pk, p.pitcher, CASE WHEN p.is_top THEN g.home_team ELSE g.away_team END AS team,
           min(p.at_bat_number) = min(min(p.at_bat_number)) OVER (PARTITION BY p.game_pk, p.is_top) AS is_starter,
           count(*) AS pitches, count(DISTINCT p.at_bat_number) AS batters
    FROM statcast.pitches p JOIN statcast.games g USING (game_pk)
    WHERE p.game_date BETWEEN %(start)s AND %(end)s
    GROUP BY p.game_date, p.game_pk, p.pitcher, p.is_top, g.home_team, g.away_team"""

TABLES = {"mart.pitch_counts": PITCH_COUNTS, "mart.pitcher_games": PITCHER_GAMES}


def summarize(conn, start: date, end: date | None = None) -> dict[str, int]:
    """기간의 요약을 다시 만든다. 저장(commit)은 부른 쪽이 한다."""
    args = {"start": start, "end": end or start}
    counts = {}
    for table, query in TABLES.items():
        conn.execute(f"DELETE FROM {table} WHERE game_date BETWEEN %(start)s AND %(end)s", args)
        counts[table.split(".")[1]] = conn.execute(f"INSERT INTO {table} {query}", args).rowcount
    return counts
