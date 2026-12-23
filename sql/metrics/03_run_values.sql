-- 타석마다 득점 기대값이 얼마나 바뀌었나. 도루·폭투처럼 마지막 공 전에 바뀐 몫(before_last)은 타석 결과와 나눈다.
CREATE TEMP TABLE run_values ON COMMIT DROP AS
WITH e AS (SELECT season, bases, outs, runs::numeric / plate_appearances AS re FROM mart.run_expectancy)
SELECT u.season, u.game_pk, u.at_bat_number, u.result,
       u.last_score - u.start_score + l.re - s.re AS before_last,
       u.next_score - u.last_score + COALESCE(n.re, 0) - l.re AS value
FROM used u
JOIN e s ON (s.season, s.bases, s.outs) = (u.season, u.start_bases, u.start_outs)
JOIN e l ON (l.season, l.bases, l.outs) = (u.season, u.last_bases, u.last_outs)
LEFT JOIN e n ON (n.season, n.bases, n.outs) = (u.season, u.next_bases, u.next_outs)
