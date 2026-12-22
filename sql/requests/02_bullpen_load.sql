-- 요청(코칭스태프): 우리 불펜이 최근 7일 동안 얼마나 던졌나?
-- 선발로 나온 경기는 뺀다. 연투는 기준일까지 하루도 쉬지 않고 던진 날의 수다.
WITH days AS (
    SELECT pitcher, game_date, sum(pitches)::int AS pitches
    FROM mart.pitcher_games
    WHERE team = %(team)s AND NOT is_starter AND game_date > %(end)s::date - 7 AND game_date <= %(end)s::date
    GROUP BY pitcher, game_date
), streaks AS (
    SELECT pitcher, game_date, pitches, %(end)s::date - game_date AS ago,
           row_number() OVER (PARTITION BY pitcher ORDER BY game_date DESC) AS n
    FROM days
)
SELECT s.pitcher, p.name, sum(s.pitches)::int AS pitches_7d, count(*)::int AS games_7d,
       COALESCE(sum(s.pitches) FILTER (WHERE s.ago = 0), 0)::int AS pitches_last_day,
       COALESCE(sum(s.pitches) FILTER (WHERE s.ago < 3), 0)::int AS pitches_3d,
       count(*) FILTER (WHERE s.ago = s.n - 1)::int AS days_in_row,
       min(s.ago)::int AS rest_days
FROM streaks s JOIN statcast.players p ON p.mlbam_id = s.pitcher
GROUP BY s.pitcher, p.name
ORDER BY pitches_7d DESC, s.pitcher;
