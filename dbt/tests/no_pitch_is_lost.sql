-- 요약의 투구 수를 더하면 날짜마다 원래 투구 수가 나와야 한다
SELECT p.game_date, p.n, c.n AS counted, g.n AS by_game
FROM (SELECT game_date, count(*) AS n FROM {{ source('statcast', 'pitches') }} GROUP BY 1) p
LEFT JOIN (SELECT game_date, sum(pitches) AS n FROM {{ ref('pitch_counts') }} GROUP BY 1) c USING (game_date)
LEFT JOIN (SELECT game_date, sum(pitches) AS n FROM {{ ref('pitcher_games') }} GROUP BY 1) g USING (game_date)
WHERE p.n IS DISTINCT FROM c.n OR p.n IS DISTINCT FROM g.n
