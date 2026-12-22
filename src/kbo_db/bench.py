"""표 구성(인덱스·파티션)에 따른 조회 성능 비교와 합성 데이터 부하 테스트.

    python -m kbo_db.bench real    # 실데이터를 네 가지 구성으로 복사해 비교
    python -m kbo_db.bench load    # 합성 데이터 1,000만 행 이상으로 적재·조회·동시 접속 측정

`bench` 스키마에서만 작업하고 끝나면 지운다. 실제 표는 읽기만 한다.
측정용 표는 UNLOGGED라 적재 시간에 WAL 비용이 들어 있지 않다.
"""

import argparse
import json
import statistics
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

from kbo_db.config import REPORT_DIR
from kbo_db.db import connect

COPIES = 5  # 합성 시즌 수 = 실제 시즌 수 × COPIES
RUNS = 7

QUERIES = {
    "Q1 투수 한 명의 한 시즌 구종 요약": """
        SELECT pitch_type, count(*), avg(release_speed) FROM {t}
        WHERE pitcher = {pitcher} AND game_date >= '{y}-01-01' AND game_date < '{y1}-01-01' GROUP BY pitch_type""",
    "Q2 타자·투수 맞대결 전체 기간": """
        SELECT count(*), sum(woba_value), sum(woba_denom) FROM {t} WHERE batter = {batter} AND pitcher = {pitcher}""",
    "Q3 한 달 리그 전체 구종별 구속": """
        SELECT pitch_type, count(*), avg(release_speed) FROM {t}
        WHERE game_date >= '{y}-07-01' AND game_date < '{y}-08-01' GROUP BY pitch_type""",
    "Q4 한 시즌 리그 전체 구종별 구속": """
        SELECT pitch_type, count(*), avg(release_speed) FROM {t}
        WHERE game_date >= '{y}-01-01' AND game_date < '{y1}-01-01' GROUP BY pitch_type""",
}


def columns(conn) -> str:
    return ", ".join(
        r[0]
        for r in conn.execute(
            "SELECT attname FROM pg_attribute WHERE attrelid = 'statcast.pitches'::regclass AND attnum > 0"
            " AND NOT attisdropped ORDER BY attnum"
        )
    )


def seasons(conn) -> list[int]:
    return [
        r[0] for r in conn.execute("SELECT DISTINCT extract(year FROM game_date)::int FROM statcast.games ORDER BY 1")
    ]


def reset(conn) -> None:
    conn.execute("DROP SCHEMA IF EXISTS bench CASCADE")
    conn.execute("CREATE SCHEMA bench")


def create(conn, name: str, years: list[int] | None) -> None:
    """years가 있으면 시즌 파티션 표, 없으면 표 하나."""
    if years is None:
        conn.execute(f"CREATE UNLOGGED TABLE bench.{name} (LIKE statcast.pitches)")
        return
    conn.execute(f"CREATE TABLE bench.{name} (LIKE statcast.pitches) PARTITION BY RANGE (game_date)")
    for y in years:
        conn.execute(
            f"CREATE UNLOGGED TABLE bench.{name}_{y} PARTITION OF bench.{name}"
            f" FOR VALUES FROM ('{y}-01-01') TO ('{y + 1}-01-01')"
        )


def timed(conn, statement: str) -> float:
    started = time.perf_counter()
    conn.execute(statement)
    return time.perf_counter() - started


def index(conn, name: str) -> float:
    return timed(conn, f"CREATE INDEX ON bench.{name} (pitcher, game_date)") + timed(
        conn, f"CREATE INDEX ON bench.{name} (batter, game_date)"
    )


def in_parallel(jobs: list, workers: int = 4) -> float:
    """SQL 묶음을 연결 여러 개로 동시에 실행하고 걸린 시간을 돌려준다."""

    def run(statement):
        with connect(autocommit=True) as c:
            c.execute(statement)

    started = time.perf_counter()
    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(run, jobs))
    return time.perf_counter() - started


def targets(conn, year: int) -> dict:
    """그 시즌에 투구가 가장 많은 투수와, 전체 기간에 그 투수를 가장 많이 상대한 타자."""
    pitcher = conn.execute(
        "SELECT pitcher FROM statcast.pitches WHERE game_date >= make_date(%s, 1, 1)"
        " AND game_date < make_date(%s, 1, 1) GROUP BY 1 ORDER BY count(*) DESC, 1 LIMIT 1",
        (year, year + 1),
    ).fetchone()[0]
    batter = conn.execute(
        "SELECT batter FROM statcast.pitches WHERE pitcher = %s GROUP BY 1 ORDER BY count(*) DESC, 1 LIMIT 1",
        (pitcher,),
    ).fetchone()[0]
    return {"pitcher": pitcher, "batter": batter, "y": year, "y1": year + 1}


def scans(plan: dict) -> list[str]:
    found = []
    if "Relation Name" in plan:
        found.append(plan["Node Type"])
    elif plan["Node Type"] == "Bitmap Index Scan":
        return []
    for child in plan.get("Plans", []):
        found += scans(child)
    return found


def measure(conn, table: str, query: str, args: dict) -> dict:
    """캐시를 채운 뒤 RUNS번 실행한 중앙값. 읽은 블록 수는 캐시 상태와 무관한 작업량이다."""
    text = "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + query.format(t=f"bench.{table}", **args)
    conn.execute(text)
    results = [conn.execute(text).fetchone()[0][0] for _ in range(RUNS)]
    plan = results[-1]["Plan"]
    kinds = scans(plan)
    return {
        "ms": statistics.median(r["Execution Time"] for r in results),
        "blocks": plan["Shared Hit Blocks"] + plan["Shared Read Blocks"],
        "scan": f"{kinds[0]} × {len(kinds)}" if len(kinds) > 1 else kinds[0],
    }


def table_of(results: dict[str, dict[str, dict]]) -> list[str]:
    """results[구성][쿼리] → 마크다운 표"""
    names = list(results)
    out = ["| 쿼리 | " + " | ".join(names) + " |", "|---|" + "---:|" * len(names)]
    for q in QUERIES:
        cells = [
            f"{results[n][q]['ms']:.1f} ms<br>{results[n][q]['blocks']:,}블록<br>{results[n][q]['scan']}" for n in names
        ]
        out.append(f"| {q} | " + " | ".join(cells) + " |")
    return out


def environment(conn) -> str:
    version = conn.execute("SHOW server_version").fetchone()[0]
    settings = {
        k: conn.execute(f"SHOW {k}").fetchone()[0]
        for k in ("shared_buffers", "work_mem", "max_parallel_workers_per_gather")
    }
    return f"PostgreSQL {version} (Docker), " + ", ".join(f"{k}={v}" for k, v in settings.items())


def real(conn) -> str:
    years, cols = seasons(conn), columns(conn)
    reset(conn)
    layouts = {
        "단일 표": "flat",
        "단일 표 + 인덱스": "flat_idx",
        "시즌 파티션": "part",
        "시즌 파티션 + 인덱스": "part_idx",
    }
    for name in layouts.values():
        create(conn, name, years if name.startswith("part") else None)
    in_parallel([f"INSERT INTO bench.{n} ({cols}) SELECT {cols} FROM statcast.pitches" for n in layouts.values()])
    for name in layouts.values():
        if name.endswith("idx"):
            index(conn, name)
    conn.execute("VACUUM (ANALYZE) bench.flat, bench.flat_idx, bench.part, bench.part_idx")
    rows = conn.execute("SELECT count(*) FROM bench.part").fetchone()[0]
    args = targets(conn, years[-1])
    results = {
        label: {q: measure(conn, name, text, args) for q, text in QUERIES.items()} for label, name in layouts.items()
    }
    out = [f"## 실데이터 {rows:,}행", "", *table_of(results), ""]
    return "\n".join(out)


def synthetic(conn) -> str:
    years, cols = seasons(conn), columns(conn)
    reset(conn)
    span = years[-1] - years[0] + 1
    fake_years = [y - span * k for k in range(1, COPIES + 1) for y in years]
    create(conn, "part", sorted(fake_years))
    noise = {
        "game_date": "(game_date - make_interval(years => {shift}))::date",
        "game_pk": "game_pk + {k} * 1000000",
        **{
            c: f"({c} + random_normal(0, {s}))::real"
            for c, s in (("release_speed", 0.8), ("plate_x", 0.1), ("plate_z", 0.1))
        },
        "release_spin_rate": "(release_spin_rate + random_normal(0, 40))::smallint",
    }
    jobs = []
    for k in range(1, COPIES + 1):
        select = ", ".join(noise.get(c, c).format(shift=span * k, k=k) for c in cols.split(", "))
        for y in years:
            jobs.append(
                f"INSERT INTO bench.part ({cols}) SELECT {select} FROM statcast.pitches"
                f" WHERE game_date >= '{y}-01-01' AND game_date < '{y + 1}-01-01'"
            )
    insert_s = in_parallel(jobs)
    rows = conn.execute("SELECT count(*) FROM bench.part").fetchone()[0]
    create(conn, "flat", None)
    parts = [f"INSERT INTO bench.flat ({cols}) SELECT {cols} FROM bench.part_{y}" for y in fake_years]
    in_parallel(parts)
    conn.execute("VACUUM (ANALYZE) bench.flat, bench.part")
    args = targets(conn, years[-1]) | {"y": fake_years[0] + span - 1, "y1": fake_years[0] + span}
    results = {"단일 표": {q: measure(conn, "flat", t, args) for q, t in QUERIES.items()}}
    index_s = index(conn, "part")
    index(conn, "flat")
    conn.execute("VACUUM (ANALYZE) bench.flat, bench.part")
    results["단일 표 + 인덱스"] = {q: measure(conn, "flat", t, args) for q, t in QUERIES.items()}
    results["시즌 파티션 + 인덱스"] = {q: measure(conn, "part", t, args) for q, t in QUERIES.items()}
    size = conn.execute(
        "SELECT pg_size_pretty(sum(pg_relation_size(relid))), pg_size_pretty(sum(pg_indexes_size(relid)))"
        " FROM pg_partition_tree('bench.part') WHERE isleaf"
    ).fetchone()
    drop_s = timed(conn, f"DROP TABLE bench.part_{min(fake_years)}")
    delete_s = timed(conn, f"DELETE FROM bench.flat WHERE game_date < '{min(fake_years) + 1}-01-01'")
    out = [
        f"## 합성 데이터 {rows:,}행",
        "",
        f"실제 {len(years)}시즌을 {COPIES}번 복사해 날짜와 경기 ID를 옮기고 구속·위치·회전수에 잡음을 더한 **합성 데이터**다."
        " 구성비와 선수 분포가 실제와 같아 조회 부하를 흉내 낼 수 있지만, 야구 분석에는 쓸 수 없다.",
        "",
        "| 항목 | 결과 |",
        "|---|---:|",
        f"| 생성·적재 (연결 4개, 인덱스 없이) | {insert_s:.1f}초, 초당 {rows / insert_s:,.0f}행 |",
        f"| 인덱스 2개 생성 (파티션 표) | {index_s:.1f}초 |",
        f"| 표 / 인덱스 크기 | {size[0]} / {size[1]} |",
        f"| 한 시즌 삭제: 파티션 DROP | {drop_s * 1000:.0f} ms |",
        f"| 한 시즌 삭제: 단일 표 DELETE | {delete_s * 1000:,.0f} ms |",
        "",
        *table_of(results),
        "",
        "### 동시 접속",
        "",
        "무작위 투수의 한 시즌 구종 요약(Q1 형태)을 pgbench로 4초씩 실행했다. 시즌 파티션 + 인덱스 구성. 그 시즌에 던지지 않은 투수가 뽑혀 빈 결과가 나온 조회도 섞여 있다.",
        "",
        "| 동시 접속 | 초당 처리 | 평균 응답 |",
        "|---:|---:|---:|",
        *[f"| {n} | {tps:,.0f} | {ms:.1f} ms |" for n, tps, ms in (concurrency(n, fake_years[1:]) for n in (1, 8, 32))],
        "",
    ]  # fmt: skip
    return "\n".join(out)


def concurrency(clients: int, years: list[int], seconds: int = 4) -> tuple[int, float, float]:
    script = (
        "\\set i random(1, 800)\n"
        f"\\set y random({min(years) + 1}, {max(years)})\n"
        "SELECT pitch_type, count(*), avg(release_speed) FROM bench.part"
        " WHERE pitcher = (SELECT mlbam_id FROM bench.pitchers WHERE n = :i)"
        " AND game_date >= make_date(:y, 1, 1) AND game_date < make_date(:y + 1, 1, 1) GROUP BY pitch_type;\n"
    )
    with connect(autocommit=True) as c:
        c.execute(
            "CREATE TABLE IF NOT EXISTS bench.pitchers AS SELECT row_number() OVER (ORDER BY mlbam_id) AS n, mlbam_id"
            " FROM statcast.players WHERE name IS NOT NULL"
        )
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS pitchers_n ON bench.pitchers (n)")
    done = subprocess.run(
        ["docker", "exec", "-i", "kbo-db-postgres", "pgbench", "-U", "kbo", "-n", "-f", "/dev/stdin", "-c", str(clients),
         "-j", str(min(clients, 4)), "-T", str(seconds), "kbo"],
        input=script, capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip
    value = {line.split(" = ")[0]: line.split(" = ")[1] for line in done.splitlines() if " = " in line}
    return clients, float(value["tps"].split()[0]), float(value["latency average"].split()[0])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=("real", "load"))
    args = ap.parse_args()
    with connect(autocommit=True) as conn:
        try:
            body = real(conn) if args.what == "real" else synthetic(conn)
            env = environment(conn)
        finally:
            conn.execute("DROP SCHEMA IF EXISTS bench CASCADE")
    head = f"{env}. 캐시를 채운 뒤 {RUNS}번 실행한 중앙값.\n블록은 8KB 단위로 읽은 양이다.\n"
    REPORT_DIR.mkdir(exist_ok=True)
    path = REPORT_DIR / f"bench_{args.what}.md"
    path.write_text(
        f"# 성능 측정: {args.what}\n\n`python -m kbo_db.bench {args.what}`가 만드는 파일이다.\n\n{head}\n{body}"
    )
    print(json.dumps({"report": str(path)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
