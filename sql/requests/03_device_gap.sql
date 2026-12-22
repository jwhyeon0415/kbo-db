-- 요청(데이터파트): 두 장비의 구속이 왜 다르게 나오나?
-- 같은 투구를 짝지어 차이를 장비별·구종별로 나눠 본다. 한쪽 장비에만 치우쳐 있으면 장비 보정 문제다.
SELECT device, COALESCE(pitch_type, '전체') AS pitch_type, count(*)::int AS pitches,
       round(avg(speed_gap)::numeric, 2)::float8 AS avg_gap_mph,
       round(stddev_samp(speed_gap)::numeric, 2)::float8 AS sd_gap_mph,
       round((1.96 * stddev_samp(speed_gap) / sqrt(count(*)))::numeric, 2)::float8 AS margin_mph,
       round(avg(speed_a)::numeric, 1)::float8 AS avg_a_mph, round(avg(speed_b)::numeric, 1)::float8 AS avg_b_mph
FROM vendor_b.v_paired
WHERE game_date BETWEEN %(start)s AND %(end)s AND speed_a IS NOT NULL AND speed_b IS NOT NULL
GROUP BY GROUPING SETS ((device), (device, pitch_type))
HAVING count(*) >= 20 AND (GROUPING(pitch_type) = 1 OR pitch_type IS NOT NULL)
ORDER BY device, GROUPING(pitch_type) DESC, pitches DESC;
