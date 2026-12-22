-- 질문: 전 시즌보다 순위가 가장 많이 오르내린 구단은 어디인가?  (LAG)
-- 팀명이 바뀐 해도 이어지도록 팀이 아니라 구단 계보(franchise)로 비교한다.
WITH ranked AS (
    SELECT f.name AS franchise, t.name AS team, ts.season, ts.regular_rank,
           lag(ts.regular_rank) OVER w AS prev_rank,
           lag(ts.season) OVER w       AS prev_season
    FROM kbo.team_seasons ts
    JOIN kbo.teams t USING (team_id)
    JOIN kbo.franchises f USING (franchise_id)
    WINDOW w AS (PARTITION BY f.franchise_id ORDER BY ts.season)
)
SELECT season, franchise, team, prev_rank, regular_rank, prev_rank - regular_rank AS improved
FROM ranked
WHERE prev_season = season - 1
ORDER BY abs(prev_rank - regular_rank) DESC, season
LIMIT 10;
