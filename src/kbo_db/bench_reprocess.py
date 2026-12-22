"""한 달치를 다시 처리하는 동안 조회가 끊기는지 비교한다. 별도 DB(kbo_experiment)에서 실행한다.

    python -m kbo_db.bench_reprocess    # 약 1분

규칙을 하나 더한 뒤(구속 60mph 미만은 격리) 두 방법으로 다시 처리하면서,
다른 연결로 하루의 투구 수를 계속 조회한다. 옛 결과나 새 결과의 투구 수가 아니면 잘못된 답으로 센다.
"""

import statistics
import threading
import time

from psycopg import conninfo

from kbo_db.config import DATABASE_URL, REPORT_DIR, STATCAST_DIR
from kbo_db.db import connect
from kbo_db.experiments import MONTH, URL, digest, empty, fresh_database, machine
from kbo_db.statcast import load as loader
from kbo_db.statcast.reprocess import reprocess

OUT = REPORT_DIR / "reprocess.md"
RULE = {"구속 60mph 이상": "release_speed::real < 60"}
RUNS = 3


def per_day(conn) -> dict:
    return dict(conn.execute("SELECT game_date, count(*) FROM statcast.pitches GROUP BY 1").fetchall())


class Reader(threading.Thread):
    """날짜를 돌아가며 하루의 투구 수를 묻는다."""

    def __init__(self, old: dict):
        super().__init__(daemon=True)
        self.days, self.answers, self.seconds, self.done = sorted(old), [], [], threading.Event()

    def run(self) -> None:
        with connect(URL, autocommit=True) as conn:
            while not self.done.is_set():
                day = self.days[len(self.answers) % len(self.days)]
                started = time.perf_counter()
                n = conn.execute("SELECT count(*) FROM statcast.pitches WHERE game_date = %s", (day,)).fetchone()[0]
                self.seconds.append(time.perf_counter() - started)
                self.answers.append((day, n))


def measure(conn, method) -> tuple[dict, str]:
    old = per_day(conn)
    conn.commit()
    reader = Reader(old)
    reader.start()
    time.sleep(0.2)
    started = time.perf_counter()
    method()
    took = time.perf_counter() - started
    reader.done.set()
    reader.join()
    new = per_day(conn)
    wrong = sum(n not in (old[d], new.get(d, 0)) for d, n in reader.answers)
    return {"seconds": took, "queries": len(reader.answers), "wrong": wrong, "slowest": max(reader.seconds)}, digest(
        conn
    )


def main() -> None:
    fresh_database()
    results: dict[str, list] = {"비우고 다시 넣기": [], "날짜마다 바뀐 투구만": []}
    hashes, summary = set(), {}
    original = dict(loader.ERROR_RULES)
    try:
        with connect(URL) as conn:

            def rebuild():
                empty(conn)
                loader.load(conn, STATCAST_DIR, workers=1, start=MONTH[0], until=MONTH[1])

            def by_day():
                summary.update(reprocess(conn, STATCAST_DIR, *MONTH))

            for _ in range(RUNS):
                for name, method in zip(results, (rebuild, by_day), strict=True):
                    loader.ERROR_RULES.pop(next(iter(RULE)), None)
                    empty(conn)
                    loader.load(conn, STATCAST_DIR, start=MONTH[0], until=MONTH[1])
                    loader.ERROR_RULES.update(RULE)
                    result, content = measure(conn, method)
                    results[name].append(result)
                    hashes.add(content)
    finally:
        loader.ERROR_RULES.clear()
        loader.ERROR_RULES.update(original)
        with connect(conninfo.make_conninfo(DATABASE_URL, dbname="postgres"), autocommit=True) as conn:
            conn.execute("DROP DATABASE IF EXISTS kbo_experiment WITH (FORCE)")
    if len(hashes) != 1:
        raise SystemExit("두 방법의 결과가 다름")
    rows = hashes.pop().split(":")[0]
    out = [
        "# 다시 처리하는 동안의 조회", "", "`python -m kbo_db.bench_reprocess`가 만드는 파일이다.", "",
        f"{MONTH[0]}부터 {MONTH[1]}까지 {summary['days']}일을 새 규칙(구속 60mph 미만은 격리)으로 다시 처리했다."
        f" 투구 {summary['removed']:,}개가 빠지고 {int(rows):,}개가 남았다. 두 방법의 최종 결과는 해시까지 같다.",
        f"방법마다 {RUNS}번 쟀고 중앙값을 적었다. 잘못된 답은 {RUNS}번의 합이다. 환경: {machine()}.", "",
        "| 방법 | 걸린 시간 | 그동안의 조회 | 잘못된 답 | 가장 느린 조회 |", "|---|---:|---:|---:|---:|",
    ]  # fmt: skip
    for name, rs in results.items():
        mid = {k: statistics.median(r[k] for r in rs) for k in ("seconds", "queries", "slowest")}
        out.append(
            f"| {name} | {mid['seconds']:.1f}초 | {mid['queries']:,.0f}번 | {sum(r['wrong'] for r in rs):,}"
            f" | {mid['slowest'] * 1000:.0f} ms |"
        )
    out += ["", "잘못된 답은 옛 결과도 새 결과도 아닌 투구 수(대부분 0)가 나온 조회다."]
    OUT.write_text("\n".join(out) + "\n")
    print(OUT.read_text())


if __name__ == "__main__":
    main()
