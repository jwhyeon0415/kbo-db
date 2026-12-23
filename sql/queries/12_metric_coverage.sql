-- 질문: 시즌마다 어떤 지표를 계산할 수 있고, 안 된다면 무엇이 없는가?  (KBO)
WITH input AS (
    SELECT ps.season, count(b.*) AS batters, count(b.sf) AS sf, count(b.runs) AS runs,
           count(p.*) AS pitchers, count(p.outs + p.hr + p.bb + p.hbp + p.so + p.er) AS fip, count(p.runs) AS allowed
    FROM kbo.player_seasons ps LEFT JOIN kbo.batting b USING (player_season_id) LEFT JOIN kbo.pitching p USING (player_season_id)
    GROUP BY ps.season
)
SELECT season, metric, CASE WHEN missing IS NULL THEN 1 ELSE 0 END AS available, missing
FROM input CROSS JOIN LATERAL (VALUES
    (1, 'fip', CASE WHEN fip < pitchers THEN '투수 세부 기록' END),
    (2, 'babip', CASE WHEN sf < batters THEN '희생플라이' END),
    (3, 'pythagorean', CASE WHEN runs < batters THEN '타자 득점' WHEN allowed < pitchers THEN '투수 실점' END)
) m(position, metric, missing)
ORDER BY position, season;
