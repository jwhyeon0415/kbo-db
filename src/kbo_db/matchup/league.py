"""가상 투수의 바탕이 되는 리그 전체 평균. 실제 투구에서 뽑지만 투수를 구분하지 않은 값만 남긴다."""

import json

from kbo_db.config import ROOT
from kbo_db.daily.summary import SWING, WHIFF
from kbo_db.db import connect

FILE = ROOT / "reference" / "league_2026.json"
TYPES = ("FF", "SI", "FC", "SL", "ST", "CU", "CH", "FS")
IN_ZONE = "(abs(plate_x) <= 0.83 AND plate_z BETWEEN 1.5 AND 3.5)"
SOURCE = f"""
    SELECT *, strikes = 2 AS two, {IN_ZONE} AS inside, description IN {SWING} AS swing, description IN {WHIFF} AS whiff
    FROM statcast.pitches
    WHERE game_date BETWEEN '2026-01-01' AND '2026-12-31' AND pitch_type = ANY(%(types)s)
      AND plate_x IS NOT NULL AND release_speed IS NOT NULL"""
# 결과의 앞쪽 열을 '/'로 이어 붙인 것이 이름표다
QUERIES = {
    # 손/구종: 구속 평균, 한 투수 안에서의 구속 표준편차
    "speed": f"""
        SELECT p_throws, pitch_type, sum(m * n) / sum(n), sum(s * n) / sum(n) FROM (
            SELECT p_throws, pitch_type, avg(release_speed) AS m, stddev_samp(release_speed) AS s, count(*) AS n
            FROM ({SOURCE}) p GROUP BY p_throws, pitch_type, pitcher HAVING count(*) >= 50) x
        GROUP BY 1, 2 ORDER BY 1, 2""",
    # 손/타석/볼/스트라이크/구종: 구사율
    "mix": f"""
        SELECT p_throws, stand, balls, strikes, pitch_type,
               count(*)::float8 / sum(count(*)) OVER (PARTITION BY p_throws, stand, balls, strikes)
        FROM ({SOURCE}) p GROUP BY 1, 2, 3, 4, 5 ORDER BY 1, 2, 3, 4, 5""",
    # 손/타석/구종/2스트라이크 여부: 들어온 위치의 평균과 표준편차(ft)
    "place": f"""
        SELECT p_throws, stand, pitch_type, two::int, avg(plate_x), stddev_samp(plate_x), avg(plate_z), stddev_samp(plate_z)
        FROM ({SOURCE}) p GROUP BY 1, 2, 3, 4 ORDER BY 1, 2, 3, 4""",
    # 구종/존 안 여부/2스트라이크 여부: 스윙률, 스윙 가운데 헛스윙, 스윙하지 않은 공 가운데 스트라이크
    "result": f"""
        SELECT pitch_type, inside::int, two::int, avg(swing::int), sum(whiff::int)::float8 / sum(swing::int),
               count(*) FILTER (WHERE NOT swing AND type = 'S')::float8 / count(*) FILTER (WHERE NOT swing)
        FROM ({SOURCE}) p GROUP BY 1, 2, 3 ORDER BY 1, 2, 3""",
    # 2스트라이크 여부: 맞힌 공 가운데 파울
    "foul": f"""
        SELECT two::int, 1 - avg((type = 'X')::int) FROM ({SOURCE}) p WHERE swing AND NOT whiff GROUP BY 1 ORDER BY 1""",
    # 인플레이 타구 가운데 아웃
    "out": f"SELECT 'all', avg((events ~ 'out|double_play|sac|fielders_choice')::int) FROM ({SOURCE}) p WHERE type = 'X'",
}
KEYS = {"speed": 2, "mix": 5, "place": 4, "result": 3, "foul": 1, "out": 1}


def measure(conn) -> dict:
    out = {}
    for name, query in QUERIES.items():
        rows = conn.execute(query, {"types": list(TYPES)}).fetchall()
        k = KEYS[name]
        out[name] = {"/".join(map(str, r[:k])): [round(float(v), 4) for v in r[k:]] for r in rows}
    return out


def read() -> dict:
    return json.loads(FILE.read_text())


def write() -> None:
    with connect() as conn:
        lines = [f"{json.dumps(k)}: {json.dumps(v)}" for k, v in measure(conn).items()]
    FILE.write_text("{\n" + ",\n".join(lines) + "\n}\n")
