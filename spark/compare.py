"""합성 투구 1,000만 행의 집계를 PostgreSQL과 Spark(로컬)에서 비교한다.

    docker compose up -d --wait
    python spark/compare.py        # 약 2분. reports/spark_compare.md를 쓴다

실제 투구를 5벌 복사해 날짜를 옮기고 구속에 잡음을 더한 **합성 데이터**다. 별도 DB(kbo_spark)와 임시 폴더에서만
작업하고 끝나면 지운다. 두 엔진은 같은 Docker 안에서 차례로 실행한다.
"""

import json
import math
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.csv
import pyarrow.parquet
from psycopg import conninfo
from queries import QUERIES, RUNS

from kbo_db.config import DATABASE_URL, REPORT_DIR
from kbo_db.db import connect
from kbo_db.experiments import machine

IMAGE = "apache/spark:4.3.0-java21-python3"
NAME, COPIES = "kbo_spark", 5
URL = conninfo.make_conninfo(DATABASE_URL, dbname=NAME)
COLUMNS = "game_date, pitcher, batter, stand, pitch_type, balls, strikes, release_speed"


def synthetic() -> pa.Table:
    with connect() as conn:
        with conn.cursor() as cur:
            rows = cur.execute(
                f"SELECT {COLUMNS} FROM statcast.pitches ORDER BY game_date, game_pk, at_bat_number, pitch_number"
            ).fetchall()
    real = pd.DataFrame(rows, columns=COLUMNS.split(", "))
    real["game_date"] = pd.to_datetime(real["game_date"])
    real["release_speed"] = real["release_speed"].astype("float64")
    rng, parts = np.random.default_rng(1), []
    for k in range(COPIES):
        part = real.copy()
        part["game_date"] -= pd.Timedelta(days=1096 * k)
        part["release_speed"] = (part["release_speed"] + rng.normal(0, 0.5, len(part)) * (k > 0)).round(1)
        parts.append(part)
    return pa.Table.from_pandas(pd.concat(parts), preserve_index=False).cast(
        pa.schema(
            [("game_date", pa.date32()), ("pitcher", pa.int32()), ("batter", pa.int32()), ("stand", pa.string()),
             ("pitch_type", pa.string()), ("balls", pa.int16()), ("strikes", pa.int16()),
             ("release_speed", pa.float64())]
        )
    )  # fmt: skip


def admin(*queries: str) -> None:
    with connect(conninfo.make_conninfo(DATABASE_URL, dbname="postgres"), autocommit=True) as conn:
        for q in queries:
            conn.execute(q)


def postgres(workers: int) -> dict:
    with connect(URL, autocommit=True) as conn:
        conn.execute(f"SET max_parallel_workers_per_gather = {workers}")
        out = {}
        for name, query in QUERIES.items():
            seconds = []
            for _ in range(RUNS + 1):
                began = time.perf_counter()
                rows = conn.execute(query).fetchall()
                seconds.append(time.perf_counter() - began)
            out[name] = {"first": seconds[0], "seconds": seconds[1:], "rows": [list(r) for r in rows]}
    return out


def load(table: pa.Table) -> float:
    with connect(URL, autocommit=True) as conn:
        conn.execute(
            "CREATE TABLE pitches (game_date date, pitcher int, batter int, stand text, pitch_type text,"
            " balls smallint, strikes smallint, release_speed float8)"
        )
        began = time.perf_counter()
        with conn.cursor() as cur, cur.copy("COPY pitches FROM STDIN (FORMAT csv)") as copy:
            for batch in table.to_batches(200_000):
                sink = pa.BufferOutputStream()
                pa.csv.write_csv(batch, sink, pa.csv.WriteOptions(include_header=False))
                copy.write(sink.getvalue().to_pybytes())
        seconds = time.perf_counter() - began
        conn.execute("VACUUM (ANALYZE) pitches")
    return seconds


def spark(folder: Path) -> dict:
    here = Path(__file__).parent
    done = subprocess.run(
        ["docker", "run", "--rm", "--memory", "5g", "-v", f"{folder}:/data:ro", "-v", f"{here}:/job:ro",
         "--entrypoint", "/opt/spark/bin/spark-submit", IMAGE, "--master", "local[*]", "--driver-memory", "3g",
         "/job/job.py"],
        capture_output=True, text=True,
    )  # fmt: skip
    line = next((x for x in done.stdout.splitlines() if x.startswith("RESULT ")), None)
    if not line:
        raise SystemExit(done.stdout[-1500:] + done.stderr[-3000:])
    return json.loads(line[7:])


def same(a: list, b: list) -> bool:
    """행의 순서와 숫자 종류는 무시한다. 소수 합은 더한 순서에 따라 끝자리가 달라 10억분의 1까지만 본다."""

    def equal(x, y) -> bool:
        if x is None or y is None or isinstance(x, str):
            return x == y
        return math.isclose(float(x), float(y), rel_tol=1e-9)

    a, b = sorted(a, key=lambda r: str(r[0])), sorted(b, key=lambda r: str(r[0]))
    return len(a) == len(b) and all(equal(x, y) for r, s in zip(a, b, strict=True) for x, y in zip(r, s, strict=True))


def middle(got: dict) -> str:
    return f"{statistics.median(got['seconds']):.2f}초 ({min(got['seconds']):.2f}–{max(got['seconds']):.2f})"


def main() -> None:
    table = synthetic()
    admin(f"DROP DATABASE IF EXISTS {NAME} WITH (FORCE)", f"CREATE DATABASE {NAME}")
    try:
        with tempfile.TemporaryDirectory() as folder:
            began = time.perf_counter()
            pa.parquet.write_table(table, Path(folder) / "pitches.parquet", row_group_size=1_000_000)
            write_seconds = time.perf_counter() - began
            size = (Path(folder) / "pitches.parquet").stat().st_size
            load_seconds = load(table)
            with connect(URL) as conn:
                pg_size = conn.execute("SELECT pg_total_relation_size('pitches')").fetchone()[0]
            two, eight = postgres(2), postgres(8)
            on_spark = spark(Path(folder))
    finally:
        admin(f"DROP DATABASE IF EXISTS {NAME} WITH (FORCE)")
    for name in QUERIES:
        a, b, c = (x[name]["rows"] for x in (two, eight, on_spark["queries"]))
        if not (same(a, b) and same(a, c)):
            raise SystemExit(f"결과가 다름: {name}\n{a[:3]}\n{c[:3]}")
    out = [
        "# Spark와 PostgreSQL 비교", "", "`python spark/compare.py`가 만드는 파일이다.", "",
        f"**합성** 투구 {table.num_rows:,}행의 집계다. 실제 투구를 {COPIES}벌 복사해 날짜를 옮기고 구속에 잡음을 더했다."
        f" 질문마다 같은 SQL을 쓰고, 두 엔진의 결과가 같은 것을 확인했다. 첫 실행을 빼고 {RUNS}번 잰 중앙값(최소–최대)이다.", "",
        f"환경: {machine()}. Spark {on_spark['version']}, 로컬 모드 {on_spark['cores']}코어, 메모리 3GB. 둘 다 같은 Docker에서"
        " 차례로 실행했다.", "",
        "| 질문 | PostgreSQL (기본, 병렬 2) | PostgreSQL (병렬 8까지) | Spark |", "|---|---:|---:|---:|",
        *[f"| {q} | {middle(two[q])} | {middle(eight[q])} | {middle(on_spark['queries'][q])} |" for q in QUERIES], "",
        "| 준비 | PostgreSQL | Spark |", "|---|---:|---:|",
        f"| 데이터 넣기 | COPY {load_seconds:.1f}초 | Parquet로 쓰기 {write_seconds:.1f}초 |",
        f"| 저장 크기 | {pg_size / 1e6:,.0f}MB | {size / 1e6:,.0f}MB |",
        f"| 켜는 시간 | 이미 켜져 있음 | {on_spark['start']:.1f}초 |",
        f"| 첫 질문의 첫 실행 | {next(iter(two.values()))['first']:.2f}초 |"
        f" {next(iter(on_spark['queries'].values()))['first']:.2f}초 |", "",
        "저장 방식이 다르다. Spark는 필요한 열만 읽는 Parquet를, PostgreSQL은 행 단위 표를 읽었다. 그래서 엔진만의 차이가"
        " 아니라 '파일 + Spark'와 '표 + PostgreSQL'의 차이다.", "",
        "**선택.** 이 조건에서는 Spark가 세 질문 모두 더 빨랐다. 그래도 PostgreSQL을 그대로 쓴다. 매일 처리하는"
        " 양은 하루 몇천 행이고, 자주 보는 집계는 요약 표에서 읽는다. 차이가 가장 큰 질문도 2초 안팎인데, Spark를 쓰면"
        " Java와 별도 프로세스를 관리하고 같은 데이터를 파일로도 유지해야 한다.", "",
        "**Spark가 나은 경우.** 한 대에 담기지 않는 데이터이거나, DB에 넣지 않은 큰 파일을 통째로 자주 훑을 때.",
    ]  # fmt: skip
    (REPORT_DIR / "spark_compare.md").write_text("\n".join(out) + "\n")
    print("\n".join(out))


if __name__ == "__main__":
    main()
