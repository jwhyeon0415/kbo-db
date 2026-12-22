-- 질문: 구종마다 구속과 움직임은 어떻게 다르고, 시즌마다 달라지나?  (Statcast, 던지는 손별, 인치)
-- 움직임은 회전이 없는 공과 비교해 얼마나 벗어났는지다. 가로는 포수가 보는 방향이다.
WITH pitches AS (
    SELECT extract(year FROM game_date)::int AS season, p_throws, pitch_type, release_speed, pfx_x, pfx_z
    FROM statcast.pitches WHERE pitch_type IS NOT NULL AND release_speed IS NOT NULL
)
SELECT season, p_throws, pitch_type, count(*) AS pitches,
       round(avg(release_speed)::numeric, 1) AS avg_mph,
       round((percentile_cont(0.1) WITHIN GROUP (ORDER BY release_speed))::numeric, 1) AS p10_mph,
       round((percentile_cont(0.9) WITHIN GROUP (ORDER BY release_speed))::numeric, 1) AS p90_mph,
       round((12 * avg(pfx_x))::numeric, 1) AS horizontal_in, round((12 * avg(pfx_z))::numeric, 1) AS vertical_in
FROM pitches
GROUP BY season, p_throws, pitch_type
HAVING count(*) >= 1000
ORDER BY season, p_throws, pitches DESC;
