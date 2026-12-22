-- 질문: 2022년 분석과 같은 기준으로 다시 계산하면 구단별 주전·교체 기록은 어떻게 되는가?
-- 주전 = 팀·시즌마다 경기 수 상위 9명, 교체 = 나머지. 비율은 선수 값의 단순 평균, 도루 시도는 합계.
WITH main_position AS (
    -- 포지션이 여러 개면 가장 많이 뛴 포지션의 수비율
    SELECT DISTINCT ON (player_season_id) player_season_id,
           round((putouts + assists)::numeric / NULLIF(putouts + assists + errors, 0), 3) AS fpct
    FROM kbo.fielding
    ORDER BY player_season_id, games DESC, outs DESC NULLS LAST, position
), player AS (
    SELECT v.season, f.name AS team, COALESCE(s.final_rank, s.regular_rank) AS rank,
           v.avg,
           -- 타수 없이 볼넷만 있는 선수도 당시처럼 출루율만으로 OPS에 넣는다
           v.obp + COALESCE(v.slg, 0) AS ops, b.risp_avg AS risp, m.fpct,
           r.sb_attempts AS sba, round(100.0 * r.sb / NULLIF(r.sb_attempts, 0), 1) AS sb_pct,
           row_number() OVER (PARTITION BY v.season, v.team_id ORDER BY v.games DESC, v.pa DESC, v.player_season_id) AS n
    FROM kbo.v_batting v
    JOIN kbo.batting b USING (player_season_id)
    JOIN kbo.franchises f USING (franchise_id)
    JOIN kbo.team_seasons s ON (s.season, s.team_id) = (v.season, v.team_id)
    LEFT JOIN main_position m USING (player_season_id)
    LEFT JOIN kbo.baserunning r USING (player_season_id)
    WHERE v.season >= 2002
)
SELECT team, season, CASE WHEN n <= 9 THEN 'main' ELSE 'subs' END AS grp, min(rank) AS rank, count(*) AS players,
       round(avg(avg), 4) AS avg, round(avg(ops), 4) AS ops, round(avg(risp), 4) AS risp, round(avg(fpct), 4) AS fpct,
       round(avg(sb_pct), 2) AS sb_pct, sum(sba) AS sba,
       round(count(avg)::numeric / count(*), 4) AS role_hit,
       round(count(fpct)::numeric / count(*), 4) AS role_defence,
       round(count(sb_pct)::numeric / count(*), 4) AS role_run
FROM player
GROUP BY team, season, n <= 9
ORDER BY team, season, grp;
