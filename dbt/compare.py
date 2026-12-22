"""dbt로 만든 요약과 직접 만든 요약(kbo_db.daily.summary)을 비교한다.

    python3.12 -m venv .tools/dbt && .tools/dbt/bin/pip install "dbt-core==1.12.*" "dbt-postgres==1.11.*"
    python -m kbo_db.daily season      # 비교할 시즌 DB (한 번만)
    python dbt/compare.py              # 약 1분. reports/dbt_compare.md를 쓴다

시즌 DB를 복제한 kbo_dbt에서 실행하고 끝나면 지운다. dbt는 의존성이 달라 가상환경을 따로 둔다.
"""

import json
import os
import statistics
import subprocess
import time
from datetime import date

from psycopg import conninfo

from kbo_db.config import DATABASE_URL, REPORT_DIR, ROOT
from kbo_db.daily.summary import TABLES, summarize
from kbo_db.db import connect
from kbo_db.experiments import machine

DBT = os.environ.get("DBT", str(ROOT / ".tools" / "dbt" / "bin" / "dbt"))
NAME = "kbo_dbt"
URL = conninfo.make_conninfo(DATABASE_URL, dbname=NAME)
DAY, RUNS = date(2026, 9, 20), 5


def dbt(*args: str) -> tuple[bool, float, dict]:
    """(성공했는지, 걸린 시간, 모델·테스트별 결과)"""
    info = conninfo.conninfo_to_dict(URL)
    env = os.environ | {
        "DBT_HOST": str(info["host"]), "DBT_PORT": str(info["port"]), "DBT_USER": str(info["user"]),
        "DBT_PASSWORD": str(info["password"]), "DBT_DBNAME": NAME, "DBT_LOG_PATH": str(ROOT / ".tools" / "dbt-logs"),
        "DBT_TARGET_PATH": str(ROOT / ".tools" / "dbt-target"),
    }  # fmt: skip
    started = time.perf_counter()
    done = subprocess.run(
        [DBT, "--quiet", *args, "--project-dir", str(ROOT / "dbt"), "--profiles-dir", str(ROOT / "dbt")],
        env=env, capture_output=True, text=True,
    )  # fmt: skip
    seconds = time.perf_counter() - started
    if done.returncode not in (0, 1):
        raise SystemExit(done.stdout + done.stderr)
    results = json.loads((ROOT / ".tools" / "dbt-target" / "run_results.json").read_text())["results"]
    return done.returncode == 0, seconds, {r["unique_id"].split(".")[2]: r for r in results}


def admin(*queries: str) -> None:
    with connect(conninfo.make_conninfo(DATABASE_URL, dbname="postgres"), autocommit=True) as conn:
        for q in queries:
            conn.execute(q)


def middle(values: list[float]) -> str:
    return f"{statistics.median(values):.2f}초 ({min(values):.2f}–{max(values):.2f})"


def main() -> None:
    admin(f"DROP DATABASE IF EXISTS {NAME} WITH (FORCE)", f"CREATE DATABASE {NAME} TEMPLATE kbo_scenario_season")
    times: dict[str, list[float]] = {
        "dbt 전체": [],
        "dbt 하루": [],
        "dbt 하루 (SQL만)": [],
        "직접 전체": [],
        "직접 하루": [],
    }
    try:
        with connect(URL) as conn:
            first, last = conn.execute("SELECT min(game_date), max(game_date) FROM mart.pitch_counts").fetchone()
            conn.commit()

            def by_hand(start: date, end: date) -> float:
                started = time.perf_counter()
                summarize(conn, start, end)
                conn.commit()
                return time.perf_counter() - started

            for _ in range(RUNS):
                ok, seconds, _r = dbt("run", "--full-refresh")
                times["dbt 전체"].append(seconds)
                times["직접 전체"].append(by_hand(first, last))
                ok_day, seconds, results = dbt("run", "--vars", f"{{start: {DAY}}}")
                times["dbt 하루"].append(seconds)
                times["dbt 하루 (SQL만)"].append(sum(r["execution_time"] for r in results.values()))
                times["직접 하루"].append(by_hand(DAY, DAY))
                if not (ok and ok_day):
                    raise SystemExit("dbt run 실패")
            passed, _, tests = dbt("test")
            if not passed:
                raise SystemExit(f"테스트 실패: {[n for n, r in tests.items() if r['status'] != 'pass']}")
            rows = {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in TABLES}

            # 비교 테스트가 정말 차이를 잡는지: 원본 투구 하나를 고치면 실패하고, 그날만 다시 만들면 통과해야 한다
            conn.execute(
                "UPDATE statcast.pitches SET stand = CASE stand WHEN 'L' THEN 'R' ELSE 'L' END WHERE (game_date, game_pk,"
                " at_bat_number, pitch_number) = (SELECT game_date, game_pk, at_bat_number, pitch_number"
                " FROM statcast.pitches WHERE game_date = %s LIMIT 1)",
                (DAY,),
            )
            summarize(conn, DAY)
            conn.commit()
            caught = not dbt("test", "--select", "pitch_counts_same_as_python")[0]
            dbt("run", "--vars", f"{{start: {DAY}}}")
            repaired = dbt("test")[0]
            if not (caught and repaired):
                raise SystemExit(f"차이를 잡음: {caught}, 다시 만든 뒤 통과: {repaired}")
    finally:
        admin(f"DROP DATABASE IF EXISTS {NAME} WITH (FORCE)")
    out = [
        "# dbt와 직접 만든 요약 비교", "", "`python dbt/compare.py`가 만드는 파일이다.", "",
        f"2026 시즌 DB를 복제해 같은 요약 표 두 개를 dbt 모델([`dbt/`](../dbt))로도 만들었다. {RUNS}번 잰 중앙값(최소–최대)이다."
        f" 환경: {machine()}.", "",
        "| 확인 | 결과 |", "|---|---|",
        *[f"| {t.split('.')[1]} {n:,}행 | 두 방법의 모든 행이 같음 |" for t, n in rows.items()],
        f"| dbt 테스트 {len(tests)}개 | 모두 통과 |",
        "| 원본 투구 하나를 고쳤을 때 | 비교 테스트가 실패로 알림. 그날만 다시 만들자 통과 |", "",
        "| 걸린 시간 | dbt | 직접 만든 것 |", "|---|---:|---:|",
        f"| 시즌 전체 | {middle(times['dbt 전체'])} | {middle(times['직접 전체'])} |",
        f"| 바뀐 하루 | {middle(times['dbt 하루'])} | {middle(times['직접 하루'])} |",
        f"| 그중 SQL 실행 | {middle(times['dbt 하루 (SQL만)'])} | 전부 |", "",
        "dbt 시간에는 프로그램을 켜고 모델을 읽는 시간이 들어 있다. 하루치에서는 이 시간이 대부분이다.", "",
        "**선택.** 매일 실행은 직접 만든 요약을 그대로 쓴다. 표가 두 개뿐이고, 적재와 한 프로세스에서 끝나는 편이 단순하다.", "",
        "**dbt가 나은 경우.** 요약 표가 많아져 서로 의존하거나, SQL을 쓰는 사람이 여럿이라 테스트·문서·계보를 한 형식으로"
        " 맞춰야 할 때. 증분 갱신과 기본 테스트는 설정 몇 줄로 되었다.",
    ]  # fmt: skip
    (REPORT_DIR / "dbt_compare.md").write_text("\n".join(out) + "\n")
    print("\n".join(out))


if __name__ == "__main__":
    main()
