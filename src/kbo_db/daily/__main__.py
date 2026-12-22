"""구단 데이터 운영 시나리오.

    python -m kbo_db.daily demo               # 14일, 1분에 하루 (약 18분). 장애 7종 포함
    python -m kbo_db.daily demo --fast        # 같은 내용을 기다리지 않고 실행
    python -m kbo_db.daily season             # 2026 시즌 전체를 기다리지 않고 재현
    python -m kbo_db.daily confirm P012345 543210   # 업체 B 선수 대응을 사람이 확인

지난 실제 경기 파일(업체 A)과 합성 파일(업체 B)을 가상 일정으로 다시 흘려보낸다.
업체 서버와 실행기는 다른 프로세스이고, 실행기가 죽으면 다시 켠다. 별도 DB에서만 작업한다.
"""

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import httpx
from psycopg import conninfo, sql

from kbo_db import backup
from kbo_db.config import REPORT_DIR, SCENARIO_DIR, SCENARIO_URL, STATCAST_DIR
from kbo_db.daily import server, steps, synth, tasks
from kbo_db.daily.clock import Clock, RemoteClock, at
from kbo_db.daily.engine import BadData, NotYet, Skip
from kbo_db.daily.link import confirm_player
from kbo_db.daily.runner import Runner
from kbo_db.daily.summary import summarize
from kbo_db.db import apply_schema, connect
from kbo_db.roles import LOADER, as_role
from kbo_db.statcast.collect import date_range
from kbo_db.statcast.load import load

SEASON = (date(2026, 3, 25), date(2026, 9, 27))
DEMO = (date(2026, 9, 14), date(2026, 9, 27))


def season_faults() -> dict[date, str]:
    """시즌 재현의 장애 계획. 일주일마다 하나씩, 7종을 차례로 돌린다."""
    days = [SEASON[0] + timedelta(days=n) for n in range(10, (SEASON[1] - SEASON[0]).days - 4, 7)]
    return {d: server.KINDS[i % len(server.KINDS)] for i, d in enumerate(days)}


PLANS = {
    "demo": {"days": DEMO, "faults": server.DEMO_FAULTS, "backup_every": 1},
    "season": {"days": SEASON, "faults": season_faults(), "backup_every": 28},
}


def reset_database(url: str) -> None:
    """시나리오 DB를 새로 만든다. 이름이 scenario로 끝나는 DB만 지운다."""
    info = conninfo.conninfo_to_dict(url)
    if "scenario" not in str(info["dbname"]):
        raise SystemExit(f"시나리오용 DB가 아니라 지우지 않음: {info['dbname']}")
    name = sql.Identifier(str(info["dbname"]))
    with connect(conninfo.make_conninfo(url, dbname="postgres"), autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(name))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(name))


def prepare(mode: str, url: str, root: Path, source: Path) -> None:
    """DB와 폴더를 비우고, 업체 B 파일을 만들고, 시연 시작 전날까지의 기록을 넣는다."""
    start, end = PLANS[mode]["days"]
    reset_database(url)
    for name in ("vendor", "received"):
        shutil.rmtree(root / name, ignore_errors=True)
    print(f"업체 B 합성 투구 {synth.write_days(source, root / 'vendor', date_range(start, end)):,}개")
    with connect(url) as conn:
        apply_schema(conn)
        if start > SEASON[0]:
            changes = load(conn, source, start=SEASON[0], until=start - timedelta(days=1))["changes"]
            summarize(conn, SEASON[0], start)
            conn.commit()
            print(f"{start} 이전 기록 {changes['loaded']:,}행 적재")
        conn.autocommit = True
        conn.execute("ANALYZE")


def serve(mode: str, root: Path, source: Path, host: str, port: int, speed: float) -> None:
    import uvicorn

    plan = PLANS[mode]
    clock = Clock(at(plan["days"][0], 11), speed)
    app = server.create_app(source, root / "vendor" / "b", clock, plan["faults"])
    uvicorn.run(app, host=host, port=port, log_level="warning")


def crash_once(root: Path, days: set[date]):
    """정해진 날짜를 적재하는 도중 프로세스를 한 번 강제로 끝낸다. 정리할 틈이 없는 실제 중단과 같다."""

    def hook(day: date) -> None:
        mark = root / f"crashed-{day}"
        if day in days and not mark.exists():
            mark.touch()
            print(f"{day} 적재 도중 강제 종료", flush=True)
            os._exit(137)

    return hook


def run(mode: str, url: str, root: Path, base_url: str) -> None:
    plan = PLANS[mode]
    received = root / "received"
    received.mkdir(parents=True, exist_ok=True)
    crashes = {d for d, kind in plan["faults"].items() if kind == "crash"}
    with connect(url, **as_role(LOADER)) as conn, connect(url, **as_role(LOADER)) as state:
        context = steps.Context(
            conn, state, RemoteClock(base_url), base_url, received, before_commit=crash_once(received, crashes)
        )
        Runner(context, *plan["days"], backup_url=url, backup_every=plan["backup_every"]).run()


def run_one(what: str, day: date, mode: str, url: str, root: Path, base_url: str, attempt: int) -> None:
    """단계 하나(또는 recheck)만 실행한다. 할 일이 없으면 99로 끝나 Airflow가 '건너뜀'으로 표시한다."""
    received = root / "received"
    received.mkdir(parents=True, exist_ok=True)
    crashes = {d for d, kind in PLANS[mode]["faults"].items() if kind == "crash"}
    with connect(url, **as_role(LOADER)) as conn, connect(url, autocommit=True, **as_role(LOADER)) as state:
        context = steps.Context(
            conn, state, RemoteClock(base_url), base_url, received, before_commit=crash_once(received, crashes)
        )
        try:
            result = tasks.recheck(context, day) if what == "recheck" else tasks.run_step(context, day, what, attempt)
        except Skip as e:
            print(f"건너뜀: {e}")
            raise SystemExit(99) from None
        except (NotYet, BadData) as e:
            raise SystemExit(f"{type(e).__name__}: {e}") from None
    print(json.dumps(result, ensure_ascii=False, default=str))


def wait_for(vendor: subprocess.Popen, base_url: str, seconds: float = 30) -> None:
    deadline = time.monotonic() + seconds
    while True:
        if vendor.poll() is not None:  # 포트가 이미 쓰이고 있으면 남의 서버에 붙지 않고 멈춘다
            raise SystemExit("업체 서버가 켜지지 않음. 포트를 --port로 바꿔 보세요")
        try:
            httpx.get(f"{base_url}/clock", timeout=2).raise_for_status()
            if vendor.poll() is None:
                return
        except httpx.HTTPError:
            if time.monotonic() > deadline:
                raise
        time.sleep(0.2)


def play(mode: str, url: str, root: Path, source: Path, speed: float, port: int) -> dict:
    """준비 → 업체 서버 켜기 → 실행기 켜기(죽으면 다시) → 복구 확인 → 리포트"""
    from kbo_db.daily import report

    started = time.monotonic()
    prepare(mode, url, root, source)
    base_url = f"http://127.0.0.1:{port}"
    env = os.environ | {"SCENARIO_URL": url, "SCENARIO_DIR": str(root), "STATCAST_SOURCE": str(source)}
    command = [sys.executable, "-m", "kbo_db.daily"]
    vendor = subprocess.Popen([*command, "vendor", "--mode", mode, "--speed", str(speed), "--port", str(port)], env=env)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))  # 종료 신호를 받아도 아래 finally에서 서버를 끈다
    restarts = 0
    try:
        wait_for(vendor, base_url)
        while code := subprocess.run([*command, "run", "--mode", mode, "--vendor", base_url], env=env).returncode:
            if code != 137 or restarts >= 20:
                raise SystemExit(f"실행기가 오류로 끝남: {code}")
            restarts += 1
            print("실행기를 다시 켭니다", flush=True)
    finally:
        vendor.terminate()
        vendor.wait()
    checked = backup.backup(url, root / "received" / "backup")
    print(f"복구 확인: 표 {checked['tables']}개, {checked['rows']:,}행, 다른 표 {len(checked['different'])}개")
    result = report.build(url, mode, PLANS[mode], root) | {
        "restarts": restarts,
        "real_seconds": round(time.monotonic() - started, 1),
        "restore": checked,
    }
    report.write(result, REPORT_DIR)
    return result


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="what", required=True)
    demo = sub.add_parser("demo")
    demo.add_argument("--fast", action="store_true")
    demo.add_argument("--minutes-per-day", type=float, default=1.0)
    season = sub.add_parser("season")
    for p in (demo, season):
        p.add_argument("--port", type=int, default=8100)
    for name in ("prepare", "vendor", "run"):  # Docker Compose가 따로 실행하는 부분
        p = sub.add_parser(name)
        p.add_argument("--mode", choices=PLANS, default="demo")
        if name == "vendor":
            p.add_argument("--host", default="127.0.0.1")
            p.add_argument("--port", type=int, default=8100)
            p.add_argument("--speed", type=float, default=1440)
        if name == "run":
            p.add_argument("--vendor", default="http://127.0.0.1:8100")
    sub.add_parser("steps")  # 단계와 순서를 JSON으로. Airflow DAG가 읽는다
    step = sub.add_parser("step")
    step.add_argument("name", choices=[*tasks.ORDER, "recheck"])
    step.add_argument("day", type=date.fromisoformat)
    step.add_argument("--attempt", type=int, default=1)
    step.add_argument("--mode", choices=PLANS, default="demo")
    step.add_argument("--vendor", default="http://127.0.0.1:8100")
    confirm = sub.add_parser("confirm")
    confirm.add_argument("vendor_player_id")
    confirm.add_argument("mlbam_id", type=int)
    args = ap.parse_args()
    source = Path(os.environ.get("STATCAST_SOURCE", STATCAST_DIR))
    if args.what in ("demo", "season"):
        slow = args.what == "demo" and not args.fast
        speed = 1440 / args.minutes_per_day if slow else 0
        url, root = SCENARIO_URL, SCENARIO_DIR
        if args.what == "season":  # 14일 시연 결과를 지우지 않도록 DB와 폴더를 나눈다
            name = conninfo.conninfo_to_dict(url)["dbname"]
            url, root = conninfo.make_conninfo(url, dbname=f"{name}_season"), root.with_name(f"{root.name}_season")
        result = play(args.what, url, root, source, speed, args.port)
        print(json.dumps(result["summary"], ensure_ascii=False, indent=2))
    elif args.what == "prepare":
        prepare(args.mode, SCENARIO_URL, SCENARIO_DIR, source)
    elif args.what == "vendor":
        serve(args.mode, SCENARIO_DIR, source, args.host, args.port, args.speed)
    elif args.what == "run":
        run(args.mode, SCENARIO_URL, SCENARIO_DIR, args.vendor)
    elif args.what == "steps":
        print(json.dumps({s.name: s.needs for s in steps.STEPS}))
    elif args.what == "step":
        run_one(args.name, args.day, args.mode, SCENARIO_URL, SCENARIO_DIR, args.vendor, args.attempt)
    else:
        with connect(SCENARIO_URL) as conn:
            days = confirm_player(conn, args.vendor_player_id, args.mlbam_id)
        print(f"확인한 대응을 저장하고 {days}일치 투구를 다시 이었습니다")


if __name__ == "__main__":
    main()
