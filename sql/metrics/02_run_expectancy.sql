-- 주자·아웃 상황마다 그 타석부터 이닝이 끝날 때까지 난 점수
SELECT season, start_bases, start_outs, count(*), sum(half_score - start_score)
FROM used GROUP BY season, start_bases, start_outs ORDER BY 1, 2, 3
