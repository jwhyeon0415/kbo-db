"""공개 배포용 SQLite를 만든다. 팀·시즌 단위 집계만 담고 실제 선수의 이름과 기록은 넣지 않는다.

python -m kbo_db.export_public
"""

import json
import sqlite3
from decimal import Decimal
from pathlib import Path

from kbo_db.config import REPORT_DIR, ROOT, SQL_DIR
from kbo_db.daily.incidents import KINDS
from kbo_db.db import connect
from kbo_db.experiments_report import NOTES
from kbo_db.matchup.build import KMH
from kbo_db.viz2022 import public_rows

OUT = ROOT / "public_api" / "public.sqlite"

# 표 이름: 쿼리. 여기에 없는 것은 공개되지 않는다.
EXPORTS = {
    "teams": "SELECT t.team_id, t.name, t.franchise_id, f.name AS franchise, t.first_season, t.last_season"
    " FROM kbo.teams t JOIN kbo.franchises f USING (franchise_id) ORDER BY t.franchise_id, t.first_season",
    "team_seasons": "SELECT * FROM kbo.v_team_seasons ORDER BY season, regular_rank",
    "pitch_mix": (SQL_DIR / "queries" / "07_pitch_mix.sql").read_text(),
    "locations": (SQL_DIR / "queries" / "09_pitch_locations.sql").read_text(),
    "movement": (SQL_DIR / "queries" / "10_pitch_movement.sql").read_text(),
    "counts": (SQL_DIR / "queries" / "11_count_selection.sql").read_text(),
    "team_metrics": """
        SELECT season, team, regular_rank, round(era, 2) AS era, round(fip, 2) AS fip, round(fip_constant, 3) AS fip_constant,
               round(babip, 3) AS babip, runs, runs_allowed, round(win_pct, 3) AS win_pct,
               round(pythagorean_pct, 3) AS pythagorean_pct
        FROM kbo.v_team_metrics ORDER BY season, regular_rank""",
    "metric_coverage": (SQL_DIR / "queries" / "12_metric_coverage.sql").read_text(),
    "run_expectancy": """
        SELECT season, bases, outs, plate_appearances, round(runs::numeric / plate_appearances, 3) AS runs
        FROM mart.run_expectancy ORDER BY season, bases, outs""",
    "woba_weights": "SELECT * FROM mart.woba_weights ORDER BY season, weight",
    "woba_seasons": "SELECT * FROM mart.woba_seasons ORDER BY season",
    "team_woba": "SELECT * FROM mart.team_woba ORDER BY season, woba DESC",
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


REPORT_TABLES = {"ops_summary", "ops_quality", "ops_steps", "ops_incidents", "experiments", "experiment_notes"}


def report_tables(directory: Path) -> dict[str, tuple[tuple, list]]:
    """운영 시나리오와 방법 비교의 결과 파일에서 화면에 쓰는 값만 고른다."""
    demo, season = (json.loads((directory / f"scenario_{m}.json").read_text()) for m in ("demo", "season"))
    measured = json.loads((directory / "experiments.json").read_text())
    summary = []
    for r in (demo, season):
        s, a = r["summary"], r["accuracy"]
        values = {
            "start": r["start"], "end": r["end"], "restarts": r["restarts"], "days": s["days"], "pitches": s["pitches"],
            "faults": s["faults"], "detected": s["detected"], "false_alarms": len(s["false_alarms"]),
            "seconds_per_day": s["seconds_per_day_median"], "same_as_original": int(s["same_as_original"]["same"]),
            "players": a["players"]["total"], "players_linked": a["players"]["auto"],
            "players_correct": a["players"]["correct"], "b_pitches": a["pitches"]["total"],
            "b_linked": a["pitches"]["linked"], "b_correct": a["pitches"]["correct"],
            "backup_seconds": r["restore"]["dump_seconds"], "restore_seconds": r["restore"]["restore_seconds"],
            "tables_restored": r["restore"]["tables"], "tables_different": len(r["restore"]["different"]),
        }  # fmt: skip
        summary += [(r["mode"], k, v) for k, v in values.items()]
    complete = {d["game_date"]: d["clock_finished_at"] for d in demo["days"]}
    return {
        "ops_summary": (("mode", "name", "value"), summary),
        "ops_steps": (
            ("game_date", "position", "step", "status", "attempts", "seconds", "finished_at"),
            [
                (s["game_date"], s["position"], s["step"], s["status"], s["attempts"], s["seconds"], complete[s["game_date"]])
                for s in demo["steps"]
            ],
        ),
        "ops_quality": (
            ("game_date", "metric", "value", "low", "high", "ok"),
            [
                (m["game_date"], m["metric"], m["value"], m["low"], m["high"], int(m["ok"]))
                for m in demo["metrics"]
                if m["metric"] in ("pitches_per_game", "fastball_speed")
            ],
        ),
        "ops_incidents": (
            ("game_date", "kind", "title", "detected_by", "detail", "impact", "action", "prevention", "detected_at", "resolved_at"),
            [
                (i["game_date"], i["kind"], KINDS[i["kind"]][0], i["detected_by"], i["detail"], i["impact"], i["action"],
                 KINDS[i["kind"]][1], i["clock_detected_at"], i["clock_resolved_at"])
                for i in demo["incidents"]
            ],
        ),
        "experiments": (
            ("name", "condition", "method", "median", "low", "high", "unit"),
            [
                (name, condition, method, m.get("value", m.get("median")), m.get("min"), m.get("max"), "MB" if "value" in m else "s")
                for name, groups in measured["results"].items()
                for condition, ways in groups.items()
                for method, m in ways.items()
            ],
        ),
        "experiment_notes": (
            ("position", "name", "question", "problem", "how", "choice", "unless", "machine", "runs"),
            [
                (i, name, n["question"], n["problem"], n["method"], n["choice"], n["unless"], measured["machine"], measured["runs"])
                for i, (name, n) in enumerate(NOTES.items(), 1)
            ],
        ),
    }  # fmt: skip


VIRTUAL_TABLES = {
    "virtual_games", "virtual_notes", "virtual_arsenal", "virtual_counts", "virtual_recent", "virtual_locations",
    "virtual_bullpen", "virtual_bullpen_days", "virtual_rules",
}  # fmt: skip


def virtual_tables(directory: Path) -> dict[str, tuple[tuple, list]]:
    """경기 준비 화면의 가상 선수 자료. 코치가 보는 화면이라 구속은 km/h로 바꾼다. days_ago는 1이 어제다."""
    r = json.loads((directory / "matchup.json").read_text())

    def rows(part: str, *names: str) -> list[tuple]:
        return [(g["game"], *(x[n] for n in names)) for g in r["games"] for x in g["starter"][part]]

    def kmh(mph: float | None) -> float | None:
        return None if mph is None else round(mph * KMH, 1)

    pens = [
        (g["game"], team, i, p, g["played"])
        for g in r["games"]
        for team, arms in g["bullpen"].items()
        for i, p in enumerate(arms, 1)
    ]
    state = ("name", "throws", "pitches_3d", "pitches_7d", "days_in_row", "rest_days", "status", "reason")
    return {
        "virtual_games": (
            ("game", "starter", "throws", "starts", "pitches"),
            [(g["game"], *(g["starter"][k] for k in ("name", "throws", "starts", "pitches"))) for g in r["games"]],
        ),
        "virtual_notes": (
            ("game", "position", "text"),
            [(g["game"], i, t) for g in r["games"] for i, t in enumerate(g["starter"]["notes"], 1)],
        ),
        "virtual_arsenal": (
            ("game", "stand", "pitch_type", "pitches", "usage_pct", "avg_kmh", "swings", "whiff_pct"),
            [(g, s, t, n, u, kmh(v), sw, w) for g, s, t, n, u, v, sw, w in
             rows("arsenal", "stand", "pitch_type", "pitches", "usage_pct", "avg_mph", "swings", "whiff_pct")],
        ),
        "virtual_counts": (
            ("game", "stand", "balls", "strikes", "pitch_type", "pitches", "count_pitches", "usage_pct"),
            rows("counts", "stand", "balls", "strikes", "pitch_type", "pitches", "count_pitches", "usage_pct"),
        ),
        "virtual_recent": (
            ("game", "starts_ago", "pitches", "pitch_type", "avg_kmh"),
            [(g, a, n, t, kmh(v)) for g, a, n, t, v in rows("recent", "ago", "pitches", "pitch_type", "avg_mph")],
        ),
        "virtual_locations": (
            ("game", "stand", "pitch_type", "x", "z", "pitches", "pct"),
            rows("locations", "stand", "pitch_type", "x", "z", "pitches", "pct"),
        ),
        "virtual_bullpen": (("game", "team", "position", *state), [(g, t, i, *(p[k] for k in state)) for g, t, i, p, _ in pens]),
        "virtual_bullpen_days": (
            ("game", "team", "name", "days_ago", "pitches", "team_played"),
            [(g, t, p["name"], 7 - k, n, int(played[k])) for g, t, _, p, played in pens for k, n in enumerate(p["days"])],
        ),
        "virtual_rules": (("name", "value"), [*r["status_rules"].items(), ("small", r["small"])]),
    }  # fmt: skip


def export(conn, out: Path = OUT, reports: Path = REPORT_DIR) -> dict[str, int]:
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
        for table, (names, rows) in (report_tables(reports) | virtual_tables(reports)).items():
            lite.execute(f"CREATE TABLE {table} ({', '.join(names)})")
            lite.executemany(f"INSERT INTO {table} VALUES ({', '.join('?' * len(names))})", rows)
            counts[table] = len(rows)
        lite.execute("CREATE INDEX team_seasons_season ON team_seasons (season)")
        lite.execute("CREATE INDEX locations_season ON locations (season, pitch_type)")
    lite.close()
    return counts


if __name__ == "__main__":
    with connect() as pg:
        print(json.dumps(export(pg)), f"{OUT.stat().st_size:,}바이트")
