-- 타석을 임시 표로 옮긴다. 아래 단계가 여러 번 읽는다.
CREATE TEMP TABLE pa ON COMMIT DROP AS SELECT * FROM statcast.v_plate_appearances;
-- 득점 기대값에 쓰는 타석: 1~8회 가운데 끝까지 기록된 공격. 9회 이후는 끝내기와 승부치기 주자 때문에 뺀다.
CREATE TEMP TABLE used ON COMMIT DROP AS
SELECT * FROM (
    SELECT *, max(next_score) OVER half AS half_score, bool_and(next_score IS NOT NULL) OVER half AS finished
    FROM pa WHERE inning <= 8
    WINDOW half AS (PARTITION BY game_pk, inning, is_top)
) x WHERE finished;
ANALYZE pa;
ANALYZE used;
