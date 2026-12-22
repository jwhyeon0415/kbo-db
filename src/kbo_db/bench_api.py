"""내부 API를 실제로 띄우고 동시 접속 수를 늘려 가며 응답 시간을 잰다.

    python -m kbo_db.bench_api "개선 전"    # 약 1분. 결과를 reports/bench_api.json에 이름을 붙여 합친다
    python -m kbo_db.bench_api "개선 후"

서버와 시험 프로그램, DB가 같은 컴퓨터에 있으므로 절대 값보다 경로끼리, 전후끼리의 비교로 본다.
"""

import argparse
import http.client
import json
import os
import statistics
import subprocess
import sys
import threading
import time

from kbo_db.config import REPORT_DIR
from kbo_db.db import connect
from kbo_db.experiments import machine

PORT = 8191
SECONDS = 2.5
CLIENTS = (1, 8, 32)
OUT = REPORT_DIR / "bench_api.json"


def targets() -> dict[str, list[str]]:
    """경로마다 여러 값을 돌려 가며 부른다. 선수 번호는 리포트에 남기지 않는다."""
    with connect() as conn:
        pitchers = [
            r[0]
            for r in conn.execute(
                "SELECT pitcher FROM statcast.pitches WHERE game_date >= '2026-01-01' GROUP BY 1 ORDER BY count(*) DESC, 1 LIMIT 200"
            )
        ]
        players = [
            r[0] for r in conn.execute("SELECT player_id FROM kbo.players ORDER BY md5(player_id::text) LIMIT 200")
        ]
    return {
        "시즌 순위": [f"/seasons/{y}/standings" for y in range(1982, 2023)],
        "선수 찾기": [f"/players?name={n}&limit=20" for n in ("%EA%B9%80", "%EC%9D%B4", "%EB%B0%95", "%EC%B5%9C")],
        "선수 한 명의 기록": [f"/players/{p}" for p in players],
        "투수의 구종별 요약": [f"/statcast/pitchers/{p}/arsenal?season=2026" for p in pitchers],
        "투수의 투구 목록": [f"/statcast/pitchers/{p}/pitches?season=2026&limit=100" for p in pitchers],
        "리그 구종 구성": [f"/statcast/pitch-mix?season={y}" for y in (2024, 2025, 2026)],
    }


def press(paths: list[str], clients: int, seconds: float = SECONDS) -> dict:
    """clients개의 연결이 응답을 받는 즉시 다음 요청을 보낸다."""
    times, failed, lock = [], [0], threading.Lock()
    end = time.perf_counter() + seconds

    def client(offset: int) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=30)
        mine, bad, i = [], 0, offset
        while (started := time.perf_counter()) < end:
            conn.request("GET", paths[i % len(paths)])
            r = conn.getresponse()
            r.read()
            mine.append(time.perf_counter() - started)
            bad += r.status != 200
            i += clients
        conn.close()
        with lock:
            times.extend(mine)
            failed[0] += bad

    began = time.perf_counter()
    threads = [threading.Thread(target=client, args=(n,)) for n in range(clients)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    took = time.perf_counter() - began
    p95 = statistics.quantiles(times, n=20)[-1] if len(times) > 1 else times[0]
    return {
        "requests": len(times), "failed": failed[0], "per_second": len(times) / took,
        "p50_ms": 1000 * statistics.median(times), "p95_ms": 1000 * p95,
    }  # fmt: skip


def run() -> dict:
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "kbo_db.api:app", "--port", str(PORT), "--log-level", "error"],
        env={k: v for k, v in os.environ.items() if k != "INTERNAL_API_KEY"},
    )
    try:
        for _ in range(100):
            try:
                c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=1)
                c.request("GET", "/health")
                if c.getresponse().status == 200:
                    break
            except OSError:
                time.sleep(0.1)
        else:
            raise SystemExit("서버가 켜지지 않음")
        result = {}
        for name, paths in targets().items():
            press(paths, 8, 0.5)  # 연결을 만들고 캐시를 채우는 시간은 빼고 잰다
            result[name] = {str(n): press(paths, n) for n in CLIENTS}
        return result
    finally:
        server.terminate()
        server.wait(10)


def markdown(saved: dict) -> str:
    out = [
        "# API 부하 시험", "", "`python -m kbo_db.bench_api <이름>`이 만드는 파일이다.", "",
        f"서버 프로세스 1개, DB 연결 최대 8개. 연결마다 응답을 받는 즉시 다음 요청을 {SECONDS}초 동안 보냈다.",
        f"서버와 시험 프로그램, DB가 같은 컴퓨터에 있다: {saved['machine']}.",
    ]  # fmt: skip
    for label, result in saved["runs"].items():
        out += [
            "",
            f"## {label}",
            "",
            "| 경로 | 동시 접속 | 초당 처리 | 중앙값 | 95% | 실패 |",
            "|---|---:|---:|---:|---:|---:|",
        ]
        for name, by in result.items():
            for n, r in by.items():
                out.append(
                    f"| {name} | {n} | {r['per_second']:,.0f} | {r['p50_ms']:.1f} ms | {r['p95_ms']:.1f} ms | {r['failed']} |"
                )
    if saved.get("note"):
        out += ["", "## 고친 것", "", saved["note"]]
    return "\n".join(out) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("label")
    label = ap.parse_args().label
    saved = json.loads(OUT.read_text()) if OUT.exists() else {"runs": {}}
    saved["runs"][label] = run()
    saved["machine"] = machine()
    OUT.write_text(json.dumps(saved, ensure_ascii=False, indent=1) + "\n")
    (REPORT_DIR / "bench_api.md").write_text(markdown(saved))
    print(markdown({"machine": saved["machine"], "runs": {label: saved["runs"][label]}}))


if __name__ == "__main__":
    main()
