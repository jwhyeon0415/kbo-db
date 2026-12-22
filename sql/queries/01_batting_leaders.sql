-- 질문: 한 시즌에 규정타석을 채운 타자 중 타율 상위 10명은 어느 팀의 누구인가?  (JOIN)
-- 규정타석은 팀 경기 수 × 3.1. 팀 경기 수가 원본에 없어 그 시즌 최다 출장 경기 수로 대신한다.
WITH season_games AS (
    SELECT ps.season, max(b.games) AS games
    FROM kbo.batting b JOIN kbo.player_seasons ps USING (player_season_id)
    GROUP BY ps.season
)
SELECT ps.season, t.name AS team, ps.player_name, b.pa, b.hits, b.ab,
       round(b.hits::numeric / b.ab, 3) AS avg
FROM kbo.batting b
JOIN kbo.player_seasons ps USING (player_season_id)
JOIN kbo.teams t USING (team_id)
JOIN season_games g USING (season)
WHERE ps.season = %(season)s
  AND b.pa >= floor(g.games * 3.1)
ORDER BY avg DESC, b.pa DESC
LIMIT 10;
