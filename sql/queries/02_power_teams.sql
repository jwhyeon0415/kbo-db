-- 질문: 팀 홈런이 많았던 시즌은 언제이고, 그 홈런은 몇 명에게서 나왔는가?  (GROUP BY · HAVING)
SELECT ps.season, t.name AS team, sum(b.hr) AS hr,
       count(*) FILTER (WHERE b.hr >= 20) AS hitters_20hr,
       round(100.0 * max(b.hr) / sum(b.hr), 1) AS top_hitter_share_pct
FROM kbo.batting b
JOIN kbo.player_seasons ps USING (player_season_id)
JOIN kbo.teams t USING (team_id)
GROUP BY ps.season, t.name
HAVING sum(b.hr) >= 180
ORDER BY hr DESC, ps.season;
