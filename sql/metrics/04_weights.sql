-- 득점 가치를 아웃과의 차이로 바꾸고, 리그 wOBA가 리그 출루율과 같아지게 배율을 곱한다.
CREATE TEMP TABLE weights ON COMMIT DROP AS
WITH v AS (
    SELECT season, result, avg(value) AS run_value FROM run_values
    WHERE result IN ('BB', 'HBP', '1B', '2B', '3B', 'HR', 'OUT') GROUP BY season, result
), n AS (
    SELECT season, result, count(*) AS n, mode() WITHIN GROUP (ORDER BY source_value) AS source_weight
    FROM pa WHERE result IS NOT NULL GROUP BY season, result
), league AS (
    SELECT season,
           sum(n) FILTER (WHERE result IN ('BB', 'HBP', 'IBB', '1B', '2B', '3B', 'HR'))::numeric
               / sum(n) FILTER (WHERE result NOT IN ('SAC', 'OTHER')) AS obp,
           sum(n) FILTER (WHERE result NOT IN ('SAC', 'OTHER', 'IBB')) AS denom
    FROM n GROUP BY season
), raw AS (
    SELECT season, v.result, n.n, n.source_weight, v.run_value, o.run_value AS out_value, v.run_value - o.run_value AS above_out
    FROM v JOIN n USING (season, result) JOIN v o USING (season) WHERE o.result = 'OUT' AND v.result <> 'OUT'
)
SELECT season, result, n, run_value, out_value, source_weight,
       obp * denom / sum(n * above_out) OVER (PARTITION BY season) AS scale,
       above_out * obp * denom / sum(n * above_out) OVER (PARTITION BY season) AS weight
FROM raw JOIN league USING (season)
