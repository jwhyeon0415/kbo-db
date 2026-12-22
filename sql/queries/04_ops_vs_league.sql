-- 질문: 시대가 다른 타자를 비교하려면? 리그 평균 OPS 대비 몇 %였는지로 상위 10개 시즌을 뽑는다.  (CTE)
-- 출루율에 희생플라이가 필요해 2002년부터 계산한다.
WITH league AS (
    SELECT season,
           sum(hits + bb + hbp)::numeric / sum(ab + bb + hbp + sf) + sum(tb)::numeric / sum(ab) AS league_ops,
           max(games) AS games
    FROM kbo.v_batting
    WHERE season >= 2002
    GROUP BY season
), hitters AS (
    SELECT v.season, v.team, v.player_name, v.pa, v.obp + v.slg AS ops, l.league_ops
    FROM kbo.v_batting v JOIN league l USING (season)
    WHERE v.pa >= floor(l.games * 3.1)
)
SELECT season, team, player_name, pa, ops, round(league_ops, 3) AS league_ops,
       round(100 * ops / league_ops) AS ops_vs_league
FROM hitters
ORDER BY ops / league_ops DESC
LIMIT 10;
