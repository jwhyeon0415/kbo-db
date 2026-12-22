"""두 엔진에서 똑같이 실행하는 SQL. 문법 차이가 없는 것만 쓴다."""

QUERIES = {
    "구종별 구속 (결과가 작은 집계)": """
        SELECT pitch_type, count(*) AS n, avg(release_speed) AS mph
        FROM pitches GROUP BY pitch_type""",
    "투수·날짜·구종·카운트 요약 (결과가 큰 집계)": """
        SELECT count(*) AS n, sum(pitches) AS pitches, sum(speed) AS speed FROM (
            SELECT game_date, pitcher, stand, pitch_type, balls, strikes, count(*) AS pitches, sum(release_speed) AS speed
            FROM pitches GROUP BY game_date, pitcher, stand, pitch_type, balls, strikes) s""",
    "투수마다 가장 빠른 공 10개 (정렬)": """
        SELECT count(*) AS n, sum(release_speed) AS speed FROM (
            SELECT release_speed, row_number() OVER (PARTITION BY pitcher ORDER BY release_speed DESC) AS r
            FROM pitches WHERE release_speed IS NOT NULL) s WHERE r <= 10""",
}
RUNS = 5
