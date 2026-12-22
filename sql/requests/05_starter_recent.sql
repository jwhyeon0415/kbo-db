-- 요청(전력분석): 다음 상대 선발의 최근 등판은 시즌 평균과 다른가?
-- 가장 많이 던진 빠른 공(포심 또는 싱커)의 평균 구속과 투구 수를 등판마다 본다. ago가 1이면 직전 등판이다.
WITH main AS (
    SELECT pitch_type FROM mart.pitch_counts
    WHERE pitcher = %(pitcher)s AND game_date BETWEEN %(start)s AND %(end)s AND pitch_type IN ('FF', 'SI')
    GROUP BY pitch_type ORDER BY sum(pitches) DESC, pitch_type LIMIT 1
), speed AS (
    SELECT game_date, pitch_type, sum(speed_sum) / NULLIF(sum(speed_n), 0) AS mph
    FROM mart.pitch_counts JOIN main USING (pitch_type)
    WHERE pitcher = %(pitcher)s AND game_date BETWEEN %(start)s AND %(end)s
    GROUP BY game_date, pitch_type
)
SELECT row_number() OVER (ORDER BY g.game_date DESC)::int AS ago, g.pitches, g.batters, s.pitch_type,
       round(s.mph::numeric, 2)::float8 AS avg_mph
FROM mart.pitcher_games g LEFT JOIN speed s USING (game_date)
WHERE g.pitcher = %(pitcher)s AND g.is_starter AND g.game_date BETWEEN %(start)s AND %(end)s
ORDER BY ago;
