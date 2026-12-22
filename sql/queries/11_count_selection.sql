-- 질문: 볼카운트에 따라 어떤 종류의 공을 던지나?  (Statcast)
WITH pitches AS (
    SELECT extract(year FROM game_date)::int AS season, balls, strikes,
           CASE WHEN pitch_type IN ('FF', 'SI', 'FC', 'FA') THEN 'fast'
                WHEN pitch_type IN ('SL', 'ST', 'SV', 'CU', 'KC', 'CS') THEN 'breaking' ELSE 'offspeed' END AS kind
    FROM statcast.pitches WHERE pitch_type IS NOT NULL
)
SELECT season, balls, strikes, kind, count(*) AS pitches,
       round(100.0 * count(*) / sum(count(*)) OVER (PARTITION BY season, balls, strikes), 1) AS pct
FROM pitches
GROUP BY season, balls, strikes, kind
ORDER BY season, balls, strikes, kind;
