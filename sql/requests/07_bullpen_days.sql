-- 요청(코칭스태프): 불펜 투수마다 최근 7일 가운데 어느 날 몇 개를 던졌나?
-- ago가 0이면 기준일이다. 기준일을 경기 전날로 주면 그날 아침의 상태가 된다.
SELECT pitcher, %(end)s::date - game_date AS ago, sum(pitches)::int AS pitches
FROM mart.pitcher_games
WHERE team = %(team)s AND NOT is_starter AND game_date > %(end)s::date - 7 AND game_date <= %(end)s::date
GROUP BY pitcher, game_date
ORDER BY pitcher, ago;
