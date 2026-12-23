SELECT p.season, CASE WHEN p.is_top THEN g.away_team ELSE g.home_team END AS team,
       count(*) FILTER (WHERE p.result NOT IN ('SAC', 'OTHER', 'IBB')),
       round(sum(x.weight) / NULLIF(count(*) FILTER (WHERE p.result NOT IN ('SAC', 'OTHER', 'IBB')), 0), 5),
       round(sum(p.source_value) FILTER (WHERE p.source_denom = 1 AND x.result IS NOT NULL) / NULLIF(sum(p.source_denom), 0), 5)
FROM pa p JOIN statcast.games g USING (game_pk)
LEFT JOIN weights x ON (x.season, x.result) = (p.season, p.result)
GROUP BY 1, 2 ORDER BY 1, 2
