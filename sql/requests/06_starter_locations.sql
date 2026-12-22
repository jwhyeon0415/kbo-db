-- 요청(전력분석): 다음 상대 선발의 구종은 좌우 타자에게 어디로 들어오나?
-- 포수가 보는 방향, 15cm 칸. 공이 적어 리그 전체 그림(0.25ft 칸)보다 칸을 크게 잡는다.
WITH cells AS (
    SELECT stand, pitch_type, floor(plate_x * 30.48 / 15)::int AS x, floor(plate_z * 30.48 / 15)::int AS z, count(*) AS pitches
    FROM statcast.pitches
    WHERE pitcher = %(pitcher)s AND game_date BETWEEN %(start)s AND %(end)s AND pitch_type IS NOT NULL AND plate_x IS NOT NULL
    GROUP BY 1, 2, 3, 4
), shares AS (
    SELECT *, round(100.0 * pitches / sum(pitches) OVER (PARTITION BY stand, pitch_type), 2)::float8 AS pct FROM cells
)
SELECT stand, pitch_type, x, z, pitches::int, pct FROM shares
WHERE x BETWEEN -6 AND 5 AND z BETWEEN -1 AND 10
ORDER BY stand, pitch_type, x, z;
