-- 질문: 정규시즌 순위는 평균자책점 순위와 장타율 순위 중 어느 쪽과 더 가까웠는가?  (윈도우 함수)
SELECT season, team, regular_rank,
       rank() OVER (PARTITION BY season ORDER BY era)      AS era_rank,
       rank() OVER (PARTITION BY season ORDER BY slg DESC) AS slg_rank,
       era, slg
FROM kbo.v_team_seasons
WHERE season = %(season)s
ORDER BY regular_rank;
