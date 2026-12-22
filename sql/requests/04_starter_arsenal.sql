-- 요청(전력분석): 다음 상대 선발은 어떤 구종을, 얼마나 빠르게, 얼마나 자주 던지나?
-- stand가 '전체'인 행은 좌우 타자를 합친 값이다.
SELECT COALESCE(stand, '전체') AS stand, pitch_type, sum(pitches)::int AS pitches,
       round(100.0 * sum(pitches) / sum(sum(pitches)) OVER (PARTITION BY stand), 1)::float8 AS usage_pct,
       round((sum(speed_sum) / NULLIF(sum(speed_n), 0))::numeric, 1)::float8 AS avg_mph,
       sum(swings)::int AS swings, round(100.0 * sum(whiffs) / NULLIF(sum(swings), 0), 1)::float8 AS whiff_pct
FROM mart.pitch_counts
WHERE pitcher = %(pitcher)s AND game_date BETWEEN %(start)s AND %(end)s
GROUP BY GROUPING SETS ((pitch_type), (stand, pitch_type))
ORDER BY GROUPING(stand) DESC, stand, pitches DESC, pitch_type;
