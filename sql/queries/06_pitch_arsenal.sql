-- 질문: 한 투수는 어떤 구종을 얼마나 던지고, 구종마다 헛스윙을 얼마나 끌어내는가?  (Statcast)
SELECT pitch_type, count(*) AS pitches,
       round(100.0 * count(*) / sum(count(*)) OVER (), 1) AS usage_pct,
       round(avg(release_speed)::numeric, 1)     AS avg_mph,
       round(avg(release_spin_rate)::numeric)    AS avg_rpm,
       round(100.0 * count(*) FILTER (WHERE description LIKE 'swinging_strike%%')
             / NULLIF(count(*) FILTER (WHERE description LIKE 'swinging_strike%%'
                                          OR description IN ('foul', 'foul_tip', 'hit_into_play')), 0), 1) AS whiff_pct
FROM statcast.pitches
WHERE pitcher = %(pitcher)s
  AND game_date >= make_date(%(season)s, 1, 1) AND game_date < make_date(%(season)s + 1, 1, 1)
  AND pitch_type IS NOT NULL
GROUP BY pitch_type
ORDER BY pitches DESC;
