"""공개 배포용 SQLite를 만든다. 팀·시즌 단위 집계만 담고 선수 이름과 선수별 기록은 넣지 않는다.

python -m kbo_db.export_public
"""

import json
import sqlite3
from decimal import Decimal
from pathlib import Path

from kbo_db.config import ROOT, SQL_DIR
from kbo_db.db import connect
from kbo_db.viz2022 import public_rows

OUT = ROOT / "public_api" / "public.sqlite"

# 표 이름: 쿼리. 여기에 없는 것은 공개되지 않는다.
EXPORTS = {
    "teams": "SELECT t.team_id, t.name, t.franchise_id, f.name AS franchise, t.first_season, t.last_season"
    " FROM kbo.teams t JOIN kbo.franchises f USING (franchise_id) ORDER BY t.franchise_id, t.first_season",
    "team_seasons": "SELECT * FROM kbo.v_team_seasons ORDER BY season, regular_rank",
    "pitch_mix": (SQL_DIR / "queries" / "07_pitch_mix.sql").read_text(),
    "quality": """
        SELECT r.pipeline, q.dataset, q.rule, q.severity, q.checked, q.failed
        FROM ops.quality_results q JOIN ops.load_runs r USING (run_id)
        WHERE r.run_id IN (SELECT max(run_id) FROM ops.load_runs WHERE status = 'success' GROUP BY pipeline)
        ORDER BY r.pipeline, q.severity, q.failed DESC, q.dataset, q.rule""",
    "tables": """
        SELECT 'kbo.' || x.name AS name, x.rows FROM (
            SELECT 'team_seasons' AS name, count(*) AS rows FROM kbo.team_seasons
            UNION ALL SELECT 'players', count(*) FROM kbo.players
            UNION ALL SELECT 'player_seasons', count(*) FROM kbo.player_seasons
            UNION ALL SELECT 'batting', count(*) FROM kbo.batting
            UNION ALL SELECT 'pitching', count(*) FROM kbo.pitching
            UNION ALL SELECT 'fielding', count(*) FROM kbo.fielding
            UNION ALL SELECT 'baserunning', count(*) FROM kbo.baserunning) x
        UNION ALL SELECT 'statcast.games', count(*) FROM statcast.games
        UNION ALL SELECT 'statcast.pitches', count(*) FROM statcast.pitches""",
}


def export(conn, out: Path = OUT) -> dict[str, int]:
    out.parent.mkdir(exist_ok=True)
    out.unlink(missing_ok=True)
    counts = {}
    with sqlite3.connect(out) as lite:
        for table, query in EXPORTS.items():
            cur = conn.execute(query, {"from_season": 2024, "to_season": 2026} if "%(" in query else None)
            names = [c.name for c in cur.description]
            rows = [[float(v) if isinstance(v, Decimal) else v for v in row] for row in cur]
            lite.execute(f"CREATE TABLE {table} ({', '.join(names)})")
            lite.executemany(f"INSERT INTO {table} VALUES ({', '.join('?' * len(names))})", rows)
            counts[table] = len(rows)
        # 2022년 그래프의 팀 평균 값과 다시 계산한 값
        lite.execute("CREATE TABLE viz2022 (view, grp, team, season, rank, metric, value_2022, value_db)")
        rows = public_rows(conn)
        lite.executemany("INSERT INTO viz2022 VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
        counts["viz2022"] = len(rows)
        lite.execute("CREATE INDEX team_seasons_season ON team_seasons (season)")
    lite.close()
    return counts


if __name__ == "__main__":
    with connect() as pg:
        print(json.dumps(export(pg)), f"{OUT.stat().st_size:,}바이트")
