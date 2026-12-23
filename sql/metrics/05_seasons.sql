SELECT p.season, sum(p.pitches), count(*), (SELECT count(*) FROM used u WHERE u.season = p.season),
       round(min(w.out_value), 5), round(min(w.scale), 5),
       round(sum(x.weight) / count(*) FILTER (WHERE p.result NOT IN ('SAC', 'OTHER', 'IBB')), 5),
       round(sum(p.source_value) FILTER (WHERE p.source_denom = 1) / NULLIF(sum(p.source_denom), 0), 5),
       round(sum(p.source_value) FILTER (WHERE p.source_denom = 1 AND x.result IS NOT NULL) / NULLIF(sum(p.source_denom), 0), 5)
FROM pa p
JOIN (SELECT DISTINCT season, out_value, scale FROM weights) w USING (season)
LEFT JOIN weights x ON (x.season, x.result) = (p.season, p.result)
GROUP BY p.season ORDER BY 1
