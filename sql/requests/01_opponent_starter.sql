-- 요청(전력분석): 다음 상대 선발 투수가 볼카운트별로 무엇을 던지나?
-- 카운트마다 구종별 구사율과 헛스윙률. 좌우 타자를 나눈다.
WITH mix AS (
    SELECT stand, balls, strikes, pitch_type, sum(pitches) AS pitches, sum(swings) AS swings, sum(whiffs) AS whiffs,
           sum(speed_sum) / NULLIF(sum(speed_n), 0) AS mph
    FROM mart.pitch_counts
    WHERE pitcher = %(pitcher)s AND game_date BETWEEN %(start)s AND %(end)s
    GROUP BY stand, balls, strikes, pitch_type
)
SELECT stand, balls, strikes, pitch_type, pitches::int,
       sum(pitches) OVER (PARTITION BY stand, balls, strikes)::int AS count_pitches,
       round(100.0 * pitches / sum(pitches) OVER (PARTITION BY stand, balls, strikes), 1)::float8 AS usage_pct,
       round(mph::numeric, 1)::float8 AS avg_mph,
       round(100.0 * whiffs / NULLIF(swings, 0), 1)::float8 AS whiff_pct
FROM mix
ORDER BY stand, balls, strikes, pitches DESC, pitch_type;
