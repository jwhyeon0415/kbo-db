"""세이버메트릭스 지표를 만들고 검사한다. 오류 규칙에 하나라도 걸리면 표를 바꾸지 않는다.

    python -m kbo_db.metrics      # mart.run_expectancy, woba_*, team_woba와 reports/metrics.md

KBO 지표는 뷰(kbo.v_team_metrics)라 여기서는 검사만 한다. MLB 지표는 투구 전체를 읽으므로 표로 저장한다.
"""

from kbo_db.config import REPORT_DIR, SQL_DIR
from kbo_db.db import connect, load_run, sync

STEPS = SQL_DIR / "metrics"
# 원본 가중치는 0.05 단위로 반올림한 고정 값이라 시즌마다 구한 값과 정확히 같을 수 없다
WEIGHT_GAP, TEAM_GAP = 0.1, 0.005
TABLES = {
    "mart.run_expectancy": ["season", "bases", "outs", "plate_appearances", "runs"],
    "mart.woba_weights": ["season", "result", "plate_appearances", "run_value", "weight", "source_weight"],
    "mart.woba_seasons": ["season", "pitches", "plate_appearances", "used", "out_value", "scale", "woba"]
    + ["source_woba", "source_same_rule"],
    "mart.team_woba": ["season", "team", "plate_appearances", "woba", "source_same_rule"],
}
KEYS = {"mart.run_expectancy": 3, "mart.woba_weights": 2, "mart.woba_seasons": 1, "mart.team_woba": 2}

# (자료, 규칙, 단계, 검사한 수와 걸린 수를 구하는 SQL)
RULES = [
    ("kbo_metrics", "리그 FIP = 리그 평균자책점", "error", """
        SELECT count(*), count(*) FILTER (WHERE abs(fip - era) > 0.000001) FROM (
            SELECT sum(fip * outs) / sum(outs) AS fip, sum(era * outs) / sum(outs) AS era
            FROM kbo.v_team_metrics WHERE outs > 0 GROUP BY season) x"""),
    ("kbo_metrics", "리그 득점 = 리그 실점", "error", """
        SELECT count(*), count(*) FILTER (WHERE r <> ra) FROM (
            SELECT sum(runs) AS r, sum(runs_allowed) AS ra FROM kbo.v_team_metrics
            GROUP BY season HAVING count(runs) = count(*)) x"""),
    ("kbo_metrics", "입력이 없는 시즌은 빈 값, 있는 시즌은 모두 계산", "error", """
        SELECT count(*), count(*) FILTER (WHERE (value IS NOT NULL) <> (available = 1)) FROM (
            SELECT c.available, CASE c.metric WHEN 'fip' THEN fip WHEN 'babip' THEN babip ELSE pythagorean_pct END AS value
            FROM kbo.v_team_metrics JOIN ({coverage}) c USING (season)) x"""),
    ("mlb_metrics", "타석 하나에 결과는 하나 이하", "error", "SELECT count(*), count(*) FILTER (WHERE events > 1) FROM pa"),
    ("mlb_metrics", "모르는 타석 결과 없음", "error",
        "SELECT count(event), count(*) FILTER (WHERE event IS NOT NULL AND result IS NULL) FROM pa"),
    ("mlb_metrics", "점수와 아웃카운트가 줄지 않음", "error", """
        SELECT count(*), count(*) FILTER (WHERE last_score < start_score OR next_score < last_score
            OR last_outs < start_outs OR next_outs < last_outs) FROM pa"""),
    ("mlb_metrics", "시즌마다 24가지 상황이 모두 있음", "error", """
        SELECT 24 * count(*), sum(24 - n) FROM (SELECT count(*) AS n FROM mart.run_expectancy GROUP BY season) x"""),
    ("mlb_metrics", "아웃이 늘면 득점 기대값은 줄어듦", "error", """
        SELECT count(*), count(*) FILTER (WHERE b.runs::numeric / b.plate_appearances >= a.runs::numeric / a.plate_appearances)
        FROM mart.run_expectancy a JOIN mart.run_expectancy b ON (b.season, b.bases, b.outs) = (a.season, a.bases, a.outs + 1)"""),
    # 공격마다 (난 점수 − 시작 상황의 기대값)은 타석별 변화의 합과 같아야 한다
    ("mlb_metrics", "타석별 변화의 합 = 난 점수 − 시작 기대값", "error", """
        SELECT count(*), count(*) FILTER (WHERE abs(changed - expected) > 0.000001) FROM (
            SELECT u.game_pk, u.inning, u.is_top, sum(v.before_last + v.value) AS changed,
                   (array_agg(u.half_score - u.start_score - e.runs::numeric / e.plate_appearances ORDER BY u.at_bat_number))[1] AS expected
            FROM used u JOIN run_values v USING (game_pk, at_bat_number)
            JOIN mart.run_expectancy e ON (e.season, e.bases, e.outs) = (u.season, u.start_bases, u.start_outs)
            GROUP BY u.game_pk, u.inning, u.is_top) x"""),
    ("mlb_metrics", "득점 가치 순서: 볼넷 < 1루타 < 2루타 < 3루타 < 홈런", "error", """
        SELECT count(*), count(*) FILTER (WHERE next <= run_value) FROM (
            SELECT run_value, lead(run_value) OVER (PARTITION BY season ORDER BY array_position(ARRAY['BB', '1B', '2B', '3B', 'HR'], result)) AS next
            FROM mart.woba_weights WHERE result <> 'HBP') x WHERE next IS NOT NULL"""),
    ("mlb_metrics", "타석 번호가 건너뛰지 않음", "warn",
        "SELECT count(next_at_bat), count(*) FILTER (WHERE next_at_bat <> at_bat_number + 1) FROM pa"),
    ("mlb_metrics", "wOBA 분모에 넣은 타석이 원본과 같음", "warn", """
        SELECT count(*), count(*) FILTER (WHERE (result NOT IN ('SAC', 'OTHER', 'IBB')) <> (COALESCE(source_denom, 0) = 1))
        FROM pa WHERE result IS NOT NULL"""),
    ("mlb_metrics", f"원본 가중치와 차이 {WEIGHT_GAP} 이하", "warn",
        f"SELECT count(source_weight), count(*) FILTER (WHERE abs(weight - source_weight) > {WEIGHT_GAP}) FROM mart.woba_weights"),
    ("mlb_metrics", f"팀 wOBA가 같은 기준의 원본 값과 차이 {TEAM_GAP} 이하", "warn", f"""
        SELECT count(source_same_rule), count(*) FILTER (WHERE abs(woba - source_same_rule) > {TEAM_GAP}) FROM mart.team_woba"""),
]  # fmt: skip


class MetricError(Exception):
    pass


def step(prefix: str) -> str:
    return next(STEPS.glob(f"{prefix}_*.sql")).read_text()


def build(conn) -> dict:
    """지표를 다시 만들고 검사 결과를 남긴다. 같은 입력이면 바뀌는 행이 0이다."""
    with load_run(conn, "metrics") as (run_id, changes):

        def put(table: str, query: str) -> None:
            columns, k = TABLES[table], KEYS[table]
            changes[table] = sync(conn, table, columns[:k], columns[k:], conn.execute(query).fetchall())

        conn.execute(step("01"))
        put("mart.run_expectancy", step("02"))
        conn.execute(step("03"))
        conn.execute(step("04"))
        put(
            "mart.woba_weights",
            "SELECT season, result, n, round(run_value, 5), round(weight, 5), round(source_weight, 5) FROM weights",
        )
        put("mart.woba_seasons", step("05"))
        put("mart.team_woba", step("06"))
        coverage = (SQL_DIR / "queries" / "12_metric_coverage.sql").read_text().rstrip().rstrip(";")
        checks = [
            (
                dataset,
                rule,
                severity,
                *(int(v or 0) for v in conn.execute(query.replace("{coverage}", coverage)).fetchone()),
            )
            for dataset, rule, severity, query in RULES
        ]
        broken = [
            f"{rule} ({failed:,}/{checked:,})"
            for _, rule, severity, checked, failed in checks
            if severity == "error" and failed
        ]
        if broken:
            raise MetricError("; ".join(broken))
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO ops.quality_results VALUES (%s, %s, %s, %s, %s, %s)", [(run_id, *c) for c in checks]
            )
    return {"changes": changes, "checks": checks}


BASES = ["없음", "1루", "2루", "1·2루", "3루", "1·3루", "2·3루", "만루"]
RESULTS = {"BB": "볼넷", "HBP": "몸에 맞는 공", "1B": "1루타", "2B": "2루타", "3B": "3루타", "HR": "홈런"}


def report(conn, checks: list[tuple]) -> str:
    seasons = conn.execute("SELECT * FROM mart.woba_seasons ORDER BY season").fetchall()
    latest = seasons[-1][0]
    re = {
        (b, o): r
        for b, o, r in conn.execute(
            "SELECT bases, outs, round(runs::numeric / plate_appearances, 3) FROM mart.run_expectancy WHERE season = %s",
            (latest,),
        )
    }
    weights = conn.execute(
        "SELECT result, plate_appearances, run_value, weight, source_weight FROM mart.woba_weights WHERE season = %s ORDER BY weight",
        (latest,),
    ).fetchall()
    teams, gap, corr = conn.execute(
        "SELECT count(*), max(abs(woba - source_same_rule)), corr(woba, source_same_rule) FROM mart.team_woba"
    ).fetchone()
    error, naive, n = conn.execute(
        "SELECT avg(abs(pythagorean_pct - win_pct)), avg(abs(0.5 - win_pct)), count(*) FROM kbo.v_team_metrics WHERE pythagorean_pct IS NOT NULL"
    ).fetchone()
    out = [
        "# 지표 계산과 검증", "",
        "`python -m kbo_db.metrics`가 만드는 파일이다. KBO는 팀·시즌, MLB는 리그와 팀 단위 값만 있다.", "",
        "## 검사", "",
        "오류 규칙에 하나라도 걸리면 지표를 바꾸지 않는다. 경고는 남기고 계속한다.", "",
        "| 자료 | 규칙 | 단계 | 검사 | 걸림 |", "|---|---|---|---:|---:|",
        *(f"| {'KBO' if d == 'kbo_metrics' else 'MLB'} | {r} | {'오류' if s == 'error' else '경고'} | {c:,} | {f:,} |" for d, r, s, c, f in checks),
        "", "## MLB: 투구에서 wOBA까지", "",
        "| 시즌 | 투구 | 타석 | 득점 기대값에 쓴 타석 | wOBA | 원본 | 원본 (같은 기준) |", "|---|---:|---:|---:|---:|---:|---:|",
        *(f"| {s} | {p:,} | {a:,} | {u:,} | {w:.4f} | {x:.4f} | {y:.4f} |" for s, p, a, u, _, _, w, x, y in seasons),
        "",
        "- 원본은 실책과 야수선택 출루에도 0.9를 준다. 여기서는 일반적인 정의대로 0으로 둔다. 같은 기준은 원본에서 그 점수를 뺀 값이다.",
        "- 리그 wOBA는 정의상 리그 출루율과 같다. 그래서 맞았는지는 리그 값이 아니라 가중치와 팀 값으로 본다.",
        f"- 팀·시즌 {teams}개에서 같은 기준의 원본 값과 가장 큰 차이는 {gap:.4f}, 상관계수는 {corr:.4f}이다.",
        "", f"### {latest}년 득점 기대값", "", "주자와 아웃 상황에서 그 이닝이 끝날 때까지 나는 평균 점수. 1~8회.", "",
        "| 주자 | 무사 | 1사 | 2사 |", "|---|---:|---:|---:|",
        *(f"| {name} | " + " | ".join(f"{re[b, o]:.3f}" for o in range(3)) + " |" for b, name in enumerate(BASES)),
        "", f"### {latest}년 타석 결과의 득점 가치", "", "| 결과 | 횟수 | 득점 가치 | 가중치 | 원본 가중치 |", "|---|---:|---:|---:|---:|",
        *(f"| {RESULTS[r]} | {c:,} | {v:.3f} | {w:.3f} | {s:.2f} |" for r, c, v, w, s in weights),
        "", "## KBO: 피타고리안 승률", "",
        f"2002~2022년 팀·시즌 {n}개에서 실제 승률과의 평균 차이는 {error:.3f}이다. 모든 팀을 5할로 볼 때의 차이는 {naive:.3f}이다.",
        "지수 1.83은 MLB에서 널리 쓰는 값이고 KBO에 맞게 다시 구하지 않았다. 시즌 중 이적한 선수의 기록은 마지막 팀에 모두 들어 있다.",
    ]  # fmt: skip
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    with connect() as db:
        result = build(db)
        text = report(db, result["checks"])
    (REPORT_DIR / "metrics.md").write_text(text)
    print(result["changes"])
    print(text)
