"""파이프라인을 만드는 방법 7가지 비교.

    python -m kbo_db.experiments            # 전부 (약 6분)
    python -m kbo_db.experiments insert     # 하나만. 결과는 reports/experiments.json에 합쳐진다
    python -m kbo_db.experiments --report   # 다시 재지 않고 리포트만 다시 쓰기

- 별도 DB(kbo_experiment)에서 한 번에 하나씩 잰다. 방법의 순서를 번갈아 바꿔 캐시의 영향을 나눈다.
- 방법마다 결과(내용 해시, 조회 결과, 행 수와 합계)를 비교하고, 하나라도 다르면 결과를 쓰지 않고 멈춘다.
"""

import argparse
import csv
import gzip
import io
import json
import os
import platform
import statistics
import subprocess
import tempfile
import time
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

from psycopg import conninfo

from kbo_db.config import DATABASE_URL, REPORT_DIR, STATCAST_DIR
from kbo_db.daily.summary import SWING, WHIFF, summarize
from kbo_db.db import apply_schema, connect, copy_rows
from kbo_db.statcast.load import COLUMNS, load

RUNS = 5
URL = conninfo.make_conninfo(DATABASE_URL, dbname="kbo_experiment")
MONTH = (date(2026, 9, 1), date(2026, 9, 27))
OUT = REPORT_DIR / "experiments.json"


def fresh_database() -> None:
    with connect(conninfo.make_conninfo(DATABASE_URL, dbname="postgres"), autocommit=True) as conn:
        conn.execute("DROP DATABASE IF EXISTS kbo_experiment WITH (FORCE)")
        conn.execute("CREATE DATABASE kbo_experiment")
    with connect(URL) as conn:
        apply_schema(conn)


def empty(conn) -> None:
    conn.execute(
        "TRUNCATE statcast.pitches, statcast.games, statcast.players, statcast.loaded_days, ops.load_runs CASCADE"
    )
    conn.commit()


def digest(conn, table: str = "statcast.pitches") -> str:
    row = conn.execute(f"SELECT count(*), sum(hashtextextended(t::text, 0)) FROM {table} t").fetchone()
    conn.commit()
    return f"{row[0]}:{row[1]}"


def compare(methods: dict, runs: int = RUNS, before=None, result=None) -> dict:
    """methods = {이름: 함수}. before는 재기 전 준비(시간에 넣지 않음), result는 결과의 해시. 방법을 번갈아 잰다."""
    seconds, hashes = defaultdict(list), set()
    names = list(methods)
    for n in range(runs):
        for name in names if n % 2 == 0 else reversed(names):
            if before:
                before(name)
            started = time.perf_counter()
            got = methods[name]()
            seconds[name].append(time.perf_counter() - started)
            hashes.add(result(name) if result else got)
    if len(hashes) != 1:
        raise SystemExit(f"방법마다 결과가 다름: {hashes}")
    return {
        name: {"median": statistics.median(seconds[name]), "min": min(seconds[name]), "max": max(seconds[name])}
        for name in names
    }


# --- 1. 어떻게 넣나 ---


def insert() -> dict:
    fresh_database()
    cols = [*COLUMNS, "is_top"]
    with connect() as source:
        rows = source.execute(
            f"SELECT {', '.join(cols)} FROM statcast.pitches WHERE game_date BETWEEN %s AND %s"
            " ORDER BY game_date, game_pk, at_bat_number, pitch_number LIMIT 100000",
            MONTH,
        ).fetchall()
    names, marks = ", ".join(cols), ", ".join(["%s"] * len(cols))
    out = {}
    with connect(URL) as conn:
        conn.execute("CREATE TABLE public.target (LIKE statcast.pitches INCLUDING ALL)")
        conn.commit()

        def one_by_one(data):
            for row in data:
                conn.execute(f"INSERT INTO target ({names}) VALUES ({marks})", row)
            conn.commit()

        def many_values(data, size=1000):
            for i in range(0, len(data), size):
                part = data[i : i + size]
                conn.execute(
                    f"INSERT INTO target ({names}) VALUES " + ", ".join([f"({marks})"] * len(part)),
                    [v for row in part for v in row],
                )
            conn.commit()

        def pipelined(data):
            with conn.cursor() as cur:
                cur.executemany(f"INSERT INTO target ({names}) VALUES ({marks})", data)
            conn.commit()

        def copy(data):
            from psycopg import sql

            copy_rows(conn, sql.Identifier("target"), cols, data)
            conn.commit()

        def clean(_):
            conn.execute("TRUNCATE target")
            conn.commit()

        ways = {
            "한 행씩 INSERT": one_by_one,
            "executemany": pipelined,
            "여러 행 INSERT (1,000행씩)": many_values,
            "COPY": copy,
        }
        # 한 문장의 값은 65,535개까지라 1,000행 × 47열이 한계에 가깝다
        for size, names_used in ((5_000, list(ways)), (100_000, list(ways)[1:])):
            data = rows[:size]
            out[f"{size:,}행"] = compare(
                {n: (lambda n=n, data=data: ways[n](data)) for n in names_used},
                before=clean,
                result=lambda _: digest(conn, "target"),
            )
    return out


# --- 2. 전부 다시 하나 / 3. 몇 개를 동시에 ---


def month_folder(root: Path, last: date) -> Path:
    """그달 파일로 만든 폴더. 원본은 읽기만 하고 바꿀 파일만 따로 쓴다."""
    folder = root / "2026"
    folder.mkdir(parents=True)
    for path in sorted((STATCAST_DIR / "2026").glob("2026-09-*.csv.gz")):
        if path.name[:10] <= str(last):
            (folder / path.name).symlink_to(path)
    return root


def incremental() -> dict:
    from kbo_db.daily.server import break_a

    fresh_database()
    out = {}
    with tempfile.TemporaryDirectory() as tmp, connect(URL) as conn:
        old = month_folder(Path(tmp) / "old", MONTH[1] - timedelta(days=1))
        new = month_folder(Path(tmp) / "new", MONTH[1])
        fixed = month_folder(Path(tmp) / "wrong", MONTH[1])
        target = fixed / "2026" / "2026-09-20.csv.gz"
        body = gzip.decompress(target.read_bytes())
        target.unlink()
        target.write_bytes(gzip.compress(break_a(body, "correction")))
        for title, start in (("하루가 추가됨", old), ("하루가 정정됨", fixed)):

            def prepare(_, start=start):
                empty(conn)
                load(conn, start)

            def everything():
                empty(conn)
                load(conn, new)

            out[title] = compare(
                {"전체 재적재": everything, "바뀐 날짜만": lambda: load(conn, new)},
                before=prepare,
                result=lambda _: digest(conn),
            )
    return out


def workers() -> dict:
    fresh_database()
    with tempfile.TemporaryDirectory() as tmp, connect(URL) as conn:
        month = month_folder(Path(tmp) / "m", MONTH[1])
        result = compare(
            {f"연결 {n}개": (lambda n=n: load(conn, month, workers=n)) for n in (1, 2, 4, 8)},
            before=lambda _: empty(conn),
            result=lambda _: digest(conn),
        )
        rows = int(digest(conn).split(":")[0])
    return {f"{(MONTH[1] - MONTH[0]).days + 1}일, {rows:,}행": result}


# --- 4. 변환은 어디서 ---

KEYS = ("game_date", "pitcher", "stand", "pitch_type", "balls", "strikes")
SWINGS, WHIFFS = (set(s.strip("()").replace("'", "").split(", ")) for s in (SWING, WHIFF))


def transform() -> dict:
    """원본 CSV를 투수·카운트·구종별 요약으로 바꿔 DB에 넣기까지. 구속은 0.1mph 단위 정수로 더해 오차를 없앤다."""
    import pandas as pd
    from psycopg import sql

    fresh_database()
    days = [MONTH[1] - timedelta(days=i) for i in range(14)]
    bodies = [gzip.decompress((STATCAST_DIR / "2026" / f"{d}.csv.gz").read_bytes()) for d in days]
    fields = [*KEYS, "pitches", "swings", "whiffs", "speed_n", "speed_tenths"]
    with connect(URL) as conn:
        conn.execute(
            "CREATE TABLE public.summary (game_date date, pitcher int, stand text, pitch_type text, balls int, strikes int,"
            " pitches int, swings int, whiffs int, speed_n int, speed_tenths bigint)"
        )
        conn.commit()

        def save(rows):
            copy_rows(conn, sql.Identifier("summary"), fields, rows)
            conn.commit()

        def python_rows():
            total = defaultdict(lambda: [0, 0, 0, 0, 0])
            for body in bodies:
                for r in csv.DictReader(io.StringIO(body.decode("utf-8-sig"))):
                    t = total[tuple(r[k] or "?" for k in KEYS)]
                    t[0] += 1
                    t[1] += r["description"] in SWINGS
                    t[2] += r["description"] in WHIFFS
                    if r["release_speed"]:
                        t[3] += 1
                        t[4] += round(float(r["release_speed"]) * 10)
            save([(*k, *v) for k, v in total.items()])

        def pandas_groups():
            use = [*KEYS, "description", "release_speed"]
            df = pd.concat(pd.read_csv(io.BytesIO(b), usecols=use, encoding="utf-8-sig") for b in bodies)
            df["pitch_type"] = df["pitch_type"].fillna("?")
            df["swings"], df["whiffs"] = df["description"].isin(SWINGS), df["description"].isin(WHIFFS)
            df["tenths"] = (df["release_speed"] * 10).round()
            done = df.groupby(list(KEYS), as_index=False).agg(
                pitches=("description", "size"), swings=("swings", "sum"), whiffs=("whiffs", "sum"),
                speed_n=("release_speed", "count"), speed_tenths=("tenths", "sum"),
            )  # fmt: skip
            done["speed_tenths"] = done["speed_tenths"].astype(int)
            save(done[fields].itertuples(index=False, name=None))

        def in_database():
            for body in bodies:
                header = next(csv.reader([body.split(b"\n", 1)[0].decode("utf-8-sig")]))
                conn.execute("DROP TABLE IF EXISTS raw")
                conn.execute(f"CREATE TEMP TABLE raw ({', '.join(f'"{h}" text' for h in header)}) ON COMMIT DROP")
                with conn.cursor().copy("COPY raw FROM STDIN (FORMAT csv, HEADER true, NULL '', FORCE_NULL *)") as c:
                    c.write(body)
                conn.execute(
                    f"""
                    INSERT INTO summary
                    SELECT game_date::date, pitcher::int, stand, COALESCE(pitch_type, '?'), balls::int, strikes::int,
                           count(*), count(*) FILTER (WHERE description IN {SWING}),
                           count(*) FILTER (WHERE description IN {WHIFF}), count(release_speed),
                           COALESCE(sum(release_speed::numeric * 10), 0)
                    FROM raw GROUP BY 1, 2, 3, 4, 5, 6"""
                )
            conn.commit()

        def clean(_):
            conn.execute("TRUNCATE summary")
            conn.commit()

        result = compare(
            {"파이썬 한 행씩": python_rows, "pandas": pandas_groups, "SQL (COPY 후 집계)": in_database},
            before=clean,
            result=lambda _: digest(conn, "summary"),
        )
    return {f"원본 {sum(b.count(b'\n') - 1 for b in bodies):,}행": result}


# --- 5. 원본 보관 형식 ---


def storage() -> dict:
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.csv as pa_csv
    import pyarrow.parquet as pq

    paths = sorted((STATCAST_DIR / "2026").glob("2026-09-*.csv.gz"))
    some = ["game_date", "pitcher", "release_speed"]
    schema = pa_csv.read_csv(io.BytesIO(gzip.decompress(paths[0].read_bytes()))).schema
    # 날마다 비어 있는 열이 달라 추정한 타입이 다르다. 모두 문자로 읽고 쓰는 열만 타입을 정한다
    types = {n: pa.string() for n in schema.names} | {"release_speed": pa.float64(), "pitcher": pa.int64()}
    options = pa_csv.ConvertOptions(column_types=types, strings_can_be_null=True)
    with tempfile.TemporaryDirectory() as tmp:
        files = []
        for path in paths:
            table = pa_csv.read_csv(pa.input_stream(str(path), compression="gzip"), convert_options=options)
            files.append(Path(tmp) / f"{path.name[:10]}.parquet")
            pq.write_table(table, files[-1], compression="zstd")

        def check(tables):
            t = pa.concat_tables(tables)
            return t.num_rows, pc.sum(t["pitcher"]).as_py(), round(pc.sum(t["release_speed"]).as_py(), 3)

        def read_csv(columns=None):
            opts = pa_csv.ConvertOptions(column_types=types, strings_can_be_null=True, include_columns=columns)
            return check(
                [pa_csv.read_csv(pa.input_stream(str(p), compression="gzip"), convert_options=opts) for p in paths]
            )

        def read_parquet(columns=None):
            return check([pq.read_table(f, columns=columns) for f in files])

        read_csv(), read_parquet()  # 라이브러리를 처음 불러오는 시간이 섞이지 않게 한 번씩 먼저 읽는다
        out = {
            "전체 열 읽기": compare({"csv.gz": read_csv, "Parquet (zstd)": read_parquet}),
            "세 열만 읽기": compare({"csv.gz": lambda: read_csv(some), "Parquet (zstd)": lambda: read_parquet(some)}),
        }
        out["크기 (MB)"] = {
            "csv.gz": {"value": sum(p.stat().st_size for p in paths) / 1e6},
            "Parquet (zstd)": {"value": sum(f.stat().st_size for f in files) / 1e6},
        }
    return out


# --- 6. 집계 ---


def aggregate() -> dict:
    fresh_database()
    day = MONTH[1]
    with connect(URL) as conn:
        load(conn, STATCAST_DIR, start=date(2026, 1, 1))
        summarize(conn, date(2026, 1, 1), day)
        conn.commit()
        conn.autocommit = True
        conn.execute("VACUUM ANALYZE")
        conn.autocommit = False
        starters = [
            r[0]
            for r in conn.execute(
                "SELECT pitcher FROM mart.pitcher_games WHERE is_starter GROUP BY 1 ORDER BY count(*) DESC, 1 LIMIT 100"
            )
        ]
        args = {"start": date(2026, 1, 1), "end": day}
        shape = "stand, pitch_type, balls, strikes"
        direct = (
            f"SELECT stand, COALESCE(pitch_type, '?') AS pitch_type, balls, strikes, count(*)::int AS n,"
            f" count(*) FILTER (WHERE description IN {WHIFF})::int AS w FROM statcast.pitches"
            " WHERE pitcher = %(p)s AND game_date BETWEEN %(start)s AND %(end)s GROUP BY 1, 2, 3, 4 ORDER BY 1, 2, 3, 4"
        )
        ready = (
            f"SELECT {shape}, sum(pitches)::int AS n, sum(whiffs)::int AS w FROM mart.pitch_counts"
            f" WHERE pitcher = %(p)s AND game_date BETWEEN %(start)s AND %(end)s GROUP BY {shape} ORDER BY {shape}"
        )
        league = {"매번 계산": "SELECT pitch_type, count(*) FROM statcast.pitches WHERE pitch_type IS NOT NULL GROUP BY 1 ORDER BY 1",
                  "요약 표": "SELECT pitch_type, sum(pitches)::bigint FROM mart.pitch_counts WHERE pitch_type <> '?' GROUP BY 1 ORDER BY 1"}  # fmt: skip

        def ask(query):
            return hash(tuple(tuple(conn.execute(query, args | {"p": p}).fetchall()) for p in starters))

        def update(start):
            summarize(conn, start, day)
            conn.commit()

        out = {
            "조회: 투수 100명의 카운트별 구종": compare(
                {"매번 계산": lambda: ask(direct), "요약 표": lambda: ask(ready)}
            ),
            "조회: 리그 전체 구종 구성": compare(
                {n: (lambda q=q: hash(tuple(conn.execute(q).fetchall()))) for n, q in league.items()}
            ),
            "갱신: 하루가 바뀜": compare(
                {"요약 표 전체 다시": lambda: update(date(2026, 1, 1)), "바뀐 날짜만": lambda: update(day)},
                result=lambda _: digest(conn, "mart.pitch_counts"),
            ),
        }
    return out


# --- 7. 실패했을 때 ---


def recover() -> dict:
    """마지막 단계(리포트)에서 실패한 하루를 다시 돌린다. 실제 단계와 업체 서버를 그대로 쓴다."""
    import socket
    import threading

    import uvicorn

    from kbo_db.daily import server, steps, synth
    from kbo_db.daily.clock import Clock, at
    from kbo_db.daily.engine import Engine

    fresh_database()
    day = date(2026, 9, 20)
    with tempfile.TemporaryDirectory() as tmp, connect(URL) as conn, connect(URL) as state:
        load(conn, STATCAST_DIR, start=day - timedelta(days=60), until=day - timedelta(days=1))
        summarize(conn, day - timedelta(days=60), day)
        conn.commit()
        synth.write_days(STATCAST_DIR, Path(tmp), [day])
        clock = Clock(at(day, 12, plus_days=1))
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        app = server.create_app(STATCAST_DIR, Path(tmp) / "b", clock)
        web = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
        thread = threading.Thread(target=web.run, daemon=True)
        thread.start()
        while not web.started:
            time.sleep(0.01)
        context = steps.Context(conn, state, clock, f"http://127.0.0.1:{port}", Path(tmp) / "received")
        engine = Engine(steps.STEPS, state, clock)
        engine.run_day(day, context)

        def prepare(name):
            clock.sleep(120)  # 업체 서버의 요청 수 제한에 걸리지 않게 가상 시간을 넘긴다
            if name == "처음부터":
                state.execute("DELETE FROM statcast.pitches WHERE game_date = %s", (day,))
                engine.reset(day, "collect_a")
            else:
                engine.reset(day, "report")

        try:
            result = compare(
                {n: (lambda: engine.run_day(day, context)) for n in ("처음부터", "실패한 단계부터")},
                before=prepare,
                result=lambda _: (
                    digest(conn) + digest(conn, "mart.pitch_counts") + digest(conn, "vendor_b.pitch_links")
                ),
            )
        finally:
            web.should_exit = True
            thread.join(5)
            context.http.close()
    return {"마지막 단계에서 실패한 하루": result}


EXPERIMENTS = {
    "insert": insert, "incremental": incremental, "workers": workers, "transform": transform, "storage": storage,
    "aggregate": aggregate, "recover": recover,
}  # fmt: skip


def machine() -> str:
    chip = platform.processor()
    if platform.system() == "Darwin":
        chip = subprocess.run(
            ["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True
        ).stdout.strip()
    with connect(conninfo.make_conninfo(DATABASE_URL, dbname="postgres")) as conn:
        version, buffers = (conn.execute(f"SHOW {k}").fetchone()[0] for k in ("server_version", "shared_buffers"))
    return f"{chip}, CPU {os.cpu_count()}개, PostgreSQL {version} (Docker, shared_buffers={buffers}), Python {platform.python_version()}"


def main() -> None:
    from kbo_db.experiments_report import markdown

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("names", nargs="*", metavar="실험", help=" ".join(EXPERIMENTS))
    ap.add_argument("--report", action="store_true")
    args = ap.parse_args()
    if unknown := set(args.names) - set(EXPERIMENTS):
        ap.error(f"없는 실험: {unknown}")
    saved = json.loads(OUT.read_text()) if OUT.exists() else {"results": {}}
    if not args.report:
        with connect(conninfo.make_conninfo(DATABASE_URL, dbname="postgres"), autocommit=True) as guard:
            if not guard.execute("SELECT pg_try_advisory_lock(716)").fetchone()[0]:
                raise SystemExit("다른 측정이 실행 중입니다. 겹치면 시간이 틀어지므로 끝난 뒤 다시 실행하세요")
            try:
                for name in args.names or EXPERIMENTS:
                    started = time.perf_counter()
                    saved["results"][name] = EXPERIMENTS[name]()
                    saved |= {"machine": machine(), "runs": RUNS}
                    OUT.write_text(json.dumps(saved, ensure_ascii=False, indent=1) + "\n")
                    print(f"{name} {time.perf_counter() - started:.0f}초", flush=True)
            finally:
                guard.execute("DROP DATABASE IF EXISTS kbo_experiment WITH (FORCE)")
    (REPORT_DIR / "experiments.md").write_text(markdown(saved))


if __name__ == "__main__":
    main()
