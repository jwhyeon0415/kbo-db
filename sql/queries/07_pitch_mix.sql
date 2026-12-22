-- 질문: 리그 전체의 구종 구성과 구속은 시즌마다 어떻게 바뀌는가?  (Statcast)
WITH pitches AS (
    SELECT extract(year FROM game_date)::int AS season, pitch_type, release_speed, release_spin_rate
    FROM statcast.pitches
    WHERE pitch_type IS NOT NULL
      AND game_date >= make_date(%(from_season)s, 1, 1) AND game_date < make_date(%(to_season)s + 1, 1, 1)
)
SELECT season, pitch_type, count(*) AS pitches,
       round(100.0 * count(*) / sum(count(*)) OVER (PARTITION BY season), 1) AS usage_pct,
       round(avg(release_speed)::numeric, 1)  AS avg_mph,
       round(avg(release_spin_rate)::numeric) AS avg_rpm
FROM pitches
GROUP BY season, pitch_type
ORDER BY season, pitches DESC;
