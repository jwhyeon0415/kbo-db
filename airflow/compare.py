"""Airflow로 처리한 14일과 자동 실행기로 처리한 14일을 비교한다.

python -m kbo_db.daily demo --fast                       # 자동 실행기 (kbo_scenario)
docker compose --profile airflow up --build -d           # Airflow (kbo_scenario_airflow), http://localhost:8181
python airflow/compare.py                                # 14일이 끝나기를 기다려 reports/airflow_compare.md를 쓴다
docker compose --profile airflow rm -sf airflow          # 정리
"""

import json
import subprocess
import time

from psycopg import conninfo

from kbo_db.config import REPORT_DIR, SCENARIO_URL
from kbo_db.db import connect
from kbo_db.experiments import machine

DAYS = 14
CONTAINER = "kbo-db-airflow-1"
# Airflow 자신의 기록. 재시도 이력까지 합쳐 센다
RECORD = """
import json, sqlite3
c = sqlite3.connect("file:/opt/airflow/airflow.db?mode=ro", uri=True)
runs = c.execute("SELECT state, count(*) FROM dag_run WHERE dag_id = 'kbo_daily' GROUP BY 1").fetchall()
span = c.execute("SELECT (julianday(max(end_date)) - julianday(min(start_date))) * 86400 FROM dag_run"
                 " WHERE dag_id = 'kbo_daily'").fetchone()[0]
tasks = c.execute("SELECT task_id, state, try_number, (julianday(end_date) - julianday(start_date)) * 86400"
                  " FROM task_instance WHERE dag_id = 'kbo_daily'").fetchall()
print(json.dumps({"runs": dict(runs), "span": span, "tasks": tasks}))
"""
# 표마다 비교할 내용. 실행 번호와 실제 시각처럼 실행할 때마다 달라지는 열은 뺀다
SAME = {
    "업체 A 투구": "SELECT t::text FROM statcast.pitches t",
    "업체 B 투구": "SELECT t::text FROM vendor_b.pitches t",
    "선수 연결": "SELECT t::text FROM vendor_b.player_links t",
    "투구 연결": "SELECT t::text FROM vendor_b.pitch_links t",
    "볼카운트 요약": "SELECT t::text FROM mart.pitch_counts t",
    "등판 요약": "SELECT t::text FROM mart.pitcher_games t",
    "날짜별 마지막 리포트": "SELECT DISTINCT ON (game_date, team) concat(game_date, team, opponent, complete, payload)"
    " FROM mart.reports ORDER BY game_date, team, version DESC",
    "기록된 장애": "SELECT concat(game_date, kind, clock_resolved_at IS NOT NULL) FROM ops.incidents",
}


def airflow() -> dict:
    done = subprocess.run(
        ["docker", "exec", CONTAINER, "python", "-c", RECORD], capture_output=True, text=True, check=True
    )
    return json.loads(done.stdout.splitlines()[-1])


def digests(url: str) -> dict[str, tuple]:
    with connect(url) as conn:
        return {
            name: conn.execute(
                f"SELECT count(*), COALESCE(sum(hashtextextended(x, 0)), 0) FROM ({query}) q(x)"
            ).fetchone()
            for name, query in SAME.items()
        }


def main() -> None:
    deadline = time.monotonic() + 1200
    while (got := airflow())["runs"].get("success", 0) < DAYS:
        if got["runs"].get("failed") or time.monotonic() > deadline:
            raise SystemExit(f"끝나지 않음: {got['runs']}")
        time.sleep(5)
    name = conninfo.conninfo_to_dict(SCENARIO_URL)["dbname"]
    ours = digests(SCENARIO_URL)
    theirs = digests(conninfo.make_conninfo(SCENARIO_URL, dbname=f"{name}_airflow"))
    different = [k for k in SAME if ours[k] != theirs[k]]
    if different:
        raise SystemExit(f"결과가 다름: { {k: (ours[k], theirs[k]) for k in different} }")
    with connect(SCENARIO_URL) as conn:
        own_seconds = float(conn.execute("SELECT sum(seconds) FROM ops.step_attempts").fetchone()[0])
    tries = sum(t for *_, t, _ in got["tasks"])
    last = sorted(s for _, state, _, s in got["tasks"] if state == "success")
    out = [
        "# Airflow와 직접 만든 실행기 비교", "", "`python airflow/compare.py`가 만드는 파일이다.", "",
        f"같은 단계 9개를 Airflow DAG([`airflow/kbo_daily.py`](../airflow/kbo_daily.py))로 옮겨, 장애가 들어 있는 14일을"
        f" 로컬 Docker에서 처리했다. Airflow 3.4.1, SQLite, LocalExecutor. 환경: {machine()}.", "",
        "| 결과 | 행 | 두 방법의 내용 해시 |", "|---|---:|---|",
        *[f"| {k} | {n:,} | 같음 |" for k, (n, _) in ours.items()], "",
        "| | Airflow | 직접 만든 실행기 |", "|---|---|---|",
        f"| 14일 처리 | {got['span']:.0f}초 (시도 {tries}번) | 단계 실행 시간의 합 {own_seconds:.0f}초 |",
        f"| 작업 하나 | 중앙값 {last[len(last) // 2]:.1f}초. 작업마다 프로세스를 새로 켠다 | 한 프로세스에서 이어서 실행 |",
        "| 실패한 단계 | 그 단계만 다시 부른다. 자료가 잘못됐을 때 수집부터 다시 하는 것은 직접 넣어야 했다"
        " | 수집부터 다시 하는 규칙이 단계 정의에 있다 |",
        "| 정정된 날짜 | 지난 실행은 화면이나 API로 지워야(clear) 다시 돈다. 여기서는 `recheck` 작업 안에서 처리했다 | 바뀐 날짜의 단계만 다시 연다 |",
        "| 화면·이력 | 실행 이력, 로그, 의존 그래프를 화면으로 준다 | 상태 표와 리포트를 직접 만들었다 |",
        "| 띄울 것 | 스케줄러, API 서버, DAG 처리기, 메타데이터 DB | 프로세스 하나 |", "",
        "업체 A 투구와 요약에는 시연 전날까지 미리 넣은 기록이 들어 있다. 백업은 DAG에 넣지 않았다. 재시도 간격 1시간은 가상 시계로 넘기므로 처리 시간에 들어 있지 않다."
        " 시간은 한 번 실행한 값이고, 재는 범위가 달라 두 방법의 속도를 견주는 숫자가 아니다.", "",
        "**선택.** 하루 한 번, 단계 9개인 지금은 직접 만든 실행기를 그대로 쓴다.", "",
        "**Airflow가 나은 경우.** 파이프라인이 여러 개로 늘어 서로 기다려야 하거나, 여러 사람이 화면에서 실행 이력을 보고"
        " 다시 돌려야 할 때.",
    ]  # fmt: skip
    (REPORT_DIR / "airflow_compare.md").write_text("\n".join(out) + "\n")
    print("\n".join(out))


if __name__ == "__main__":
    main()
