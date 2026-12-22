-- 질문: 리그 전체에서 구종마다 공이 어디로 들어오나?  (Statcast, 포수가 보는 방향, 0.25ft 칸)
WITH pitches AS (
    SELECT extract(year FROM game_date)::int AS season, pitch_type, floor(plate_x / 0.25)::int AS x, floor(plate_z / 0.25)::int AS z
    FROM statcast.pitches
    WHERE pitch_type IN ('FF', 'SI', 'FC', 'SL', 'ST', 'CU', 'CH', 'FS') AND plate_x IS NOT NULL
)
SELECT season, pitch_type, x, z, count(*) AS pitches,
       round(100.0 * count(*) / sum(count(*)) OVER (PARTITION BY season, pitch_type), 3) AS pct
FROM pitches
GROUP BY season, pitch_type, x, z
HAVING x BETWEEN -10 AND 9 AND z BETWEEN -2 AND 21
ORDER BY season, pitch_type, x, z;
