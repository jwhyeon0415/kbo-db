{{ config(indexes=[{'columns': ['team', 'game_date']}]) }}

-- 선발은 각 팀에서 가장 먼저 던진 투수
SELECT p.game_date, p.game_pk, p.pitcher,
       CASE WHEN p.is_top THEN g.home_team ELSE g.away_team END AS team,
       min(p.at_bat_number) = min(min(p.at_bat_number)) OVER (PARTITION BY p.game_pk, p.is_top) AS is_starter,
       count(*)::int AS pitches,
       count(DISTINCT p.at_bat_number)::int AS batters
FROM {{ source('statcast', 'pitches') }} p
JOIN {{ source('statcast', 'games') }} g USING (game_pk)
WHERE {{ days('p.game_date') }}
GROUP BY p.game_date, p.game_pk, p.pitcher, p.is_top, g.home_team, g.away_team
