"""가상 업체 서버. 받아 둔 실제 경기 파일(업체 A)과 합성 파일(업체 B)을 날짜별로 내준다.

가상 시각이 공개 시각 전이면 404로 "아직 없음"을 알린다. 계획표(FAULTS)에 있는 날에는 정해진 문제를 일으킨다.
업체 A의 주소 형식은 실제 서버와 같아서 수집기는 주소만 바꿔 그대로 쓴다.
"""

import csv
import gzip
import hashlib
import io
import re
import threading
from collections import Counter, deque
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Response

from kbo_db.daily.clock import Clock, at
from kbo_db.daily.synth import read_rows

# 14일 시연에서 날짜마다 일으킬 문제
DEMO_FAULTS = {
    date(2026, 9, 14): "busy",        # 요청이 두 번 실패한 뒤 성공
    date(2026, 9, 15): "duplicate",   # 업체 B가 같은 파일을 두 번 보냄
    date(2026, 9, 16): "late",        # 업체 A 파일이 10시간 늦음
    date(2026, 9, 18): "renamed",     # 업체 A의 열 이름이 바뀜
    date(2026, 9, 19): "unit",        # 업체 B가 km/h 자리에 mph를 보냄
    date(2026, 9, 20): "partial",     # 업체 A가 행의 일부만 보냄
    date(2026, 9, 22): "crash",       # 적재 도중 실행기가 강제 종료됨
    date(2026, 9, 23): "correction",  # 이틀 뒤 업체 A가 기록을 정정함
}  # fmt: skip
KINDS = ("duplicate", "late", "renamed", "unit", "partial", "crash", "correction")
LIMIT = 120  # 가상 시간 1분에 받을 수 있는 요청 수


def published(day: date, fault: str | None) -> datetime:
    """업체 A의 공개 시각: 다음 날 02:00"""
    return at(day, 2, plus_days=1) + timedelta(hours=10 if fault == "late" else 0)


def fixed_at(day: date, fault: str) -> datetime:
    """업체가 문제를 고친 파일로 바꿔 놓는 시각"""
    return {
        "renamed": at(day, 9, plus_days=1),
        "unit": at(day, 15, plus_days=1),
        "partial": at(day, 1, plus_days=2),
        "correction": at(day, 10, plus_days=2),
    }[fault]


def break_a(body: bytes, fault: str) -> bytes:
    header, rest = body.split(b"\n", 1)
    if fault == "renamed":
        return re.sub(rb"\bplate_x\b", b"plate_x_ft", header) + b"\n" + rest
    rows = list(csv.reader(io.StringIO(body.decode("utf-8-sig"))))
    if fault == "partial":
        rows = rows[: 1 + int(len(rows) * 0.45)]
    if fault == "correction":  # 처음에는 슬라이더 일부가 커터로 잘못 분류된 파일을 보낸다
        kind, seen = rows[0].index("pitch_type"), 0
        for row in rows[1:]:
            if row[kind] == "SL" and seen < 25:
                row[kind], seen = "FC", seen + 1
    out = io.StringIO()
    csv.writer(out, quoting=csv.QUOTE_ALL, lineterminator="\n").writerows(rows)
    return out.getvalue().encode("utf-8-sig")


def break_b(body: bytes) -> bytes:
    return re.sub(rb'"velocity_kmh": ([\d.]+)', lambda m: b'"velocity_kmh": %.1f' % (float(m[1]) / 1.609344), body)


def schedule_of(root: Path, day: date) -> list[dict]:
    """그날 경기와 선발 투수. 실제 경기의 첫 투수를 '예고 선발'로 쓴다."""
    path = root / str(day.year) / f"{day}.csv.gz"
    games: dict[int, dict] = {}
    for r in read_rows(root, day) if path.exists() else []:
        game = games.setdefault(
            int(r["game_pk"]),
            {
                "game_pk": int(r["game_pk"]),
                "game_date": str(day),
                "home_team": r["home_team"],
                "away_team": r["away_team"],
            },
        )
        game.setdefault("home_starter" if r["inning_topbot"] == "Top" else "away_starter", int(r["pitcher"]))
    return list(games.values())


def create_app(source_a: Path, source_b: Path, clock: Clock, faults: dict[date, str] | None = None) -> FastAPI:
    faults = faults or {}
    app = FastAPI(title="가상 업체 서버", description="지난 실제 경기 파일과 합성 파일을 가상 일정으로 내준다")
    recent: deque[datetime] = deque()
    failures = Counter()
    schedules: dict[date, list[dict]] = {}
    lock = threading.Lock()

    def throttle() -> None:
        now = clock.now()
        with lock:
            while recent and now - recent[0] > timedelta(minutes=1):
                recent.popleft()
            if len(recent) >= LIMIT:
                raise HTTPException(429, "요청이 너무 많습니다")
            recent.append(now)

    @app.get("/clock")
    def read_clock() -> dict:
        return {"now": clock.now().isoformat(), "speed": clock.speed}

    @app.post("/clock/advance")
    def advance(to: datetime) -> dict:
        if clock.speed:
            raise HTTPException(409, "흐르는 시계는 넘길 수 없습니다")
        clock.sleep_until(to)
        return read_clock()

    @app.get("/schedule")
    def schedule(start: date, end: date) -> list[dict]:
        days = [start + timedelta(days=i) for i in range(min((end - start).days + 1, 31))]
        for day in days:
            if day not in schedules:
                schedules[day] = schedule_of(source_a, day)
        return [g for day in days for g in schedules[day]]

    @app.get("/statcast_search/csv")
    def vendor_a(day: Annotated[date, Query(alias="game_date_gt")]) -> Response:
        throttle()
        fault, path = faults.get(day), source_a / str(day.year) / f"{day}.csv.gz"
        if clock.now() < published(day, fault) or not path.exists():
            raise HTTPException(404, "아직 공개되지 않은 날짜입니다")
        if fault == "busy" and failures[day] < 2:
            failures[day] += 1
            raise HTTPException(503, "잠시 후 다시 요청하세요")
        body = gzip.decompress(path.read_bytes())
        if fault in ("renamed", "partial", "correction") and clock.now() < fixed_at(day, fault):
            body = break_a(body, fault)
        return Response(body, media_type="text/csv")

    def delivery(day: date) -> bytes:
        fault, path = faults.get(day), source_b / f"{day}.jsonl"
        if clock.now() < at(day, 1, plus_days=1) or not path.exists():
            raise HTTPException(404, "아직 공개되지 않은 날짜입니다")
        body = path.read_bytes()
        return break_b(body) if fault == "unit" and clock.now() < fixed_at(day, fault) else body

    @app.get("/vendor-b/deliveries")
    def deliveries(day: date) -> list[dict]:
        """그 날짜로 보낸 파일 목록. 같은 파일을 다시 보내면 번호만 다르다."""
        throttle()
        body = delivery(day)
        item = {"sha256": hashlib.sha256(body).hexdigest(), "rows": body.count(b"\n")}
        return [{"delivery": n, **item} for n in range(1, 3 if faults.get(day) == "duplicate" else 2)]

    @app.get("/vendor-b/deliveries/{day}/{number}")
    def download(day: date, number: int) -> Response:
        throttle()
        return Response(delivery(day), media_type="application/x-ndjson")

    return app
