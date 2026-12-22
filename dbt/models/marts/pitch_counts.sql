{{ config(indexes=[{'columns': ['pitcher', 'game_date']}, {'columns': ['game_date']}]) }}

SELECT game_date, pitcher, stand, COALESCE(pitch_type, '?') AS pitch_type, balls, strikes,
       count(*)::int AS pitches,
       (count(*) FILTER (WHERE description IN {{ swings() }}))::int AS swings,
       (count(*) FILTER (WHERE description IN {{ whiffs() }}))::int AS whiffs,
       count(release_speed)::int AS speed_n,
       COALESCE(sum(release_speed::float8), 0) AS speed_sum
FROM {{ source('statcast', 'pitches') }}
WHERE {{ days('game_date') }}
GROUP BY game_date, pitcher, stand, COALESCE(pitch_type, '?'), balls, strikes
