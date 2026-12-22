"""Statcast 투구 데이터를 날짜 단위로 수집한다.

- 하루 = 원본 파일 1개(`{시즌}/{날짜}.csv.gz`). 받은 바이트를 그대로 압축해 보존한다.
- 받은 날짜는 `manifest.jsonl`에 남긴다. 다시 실행하면 완료된 날짜는 건너뛴다(증분·재개).
- 파일은 임시 이름으로 쓴 뒤 이름을 바꾼다. 중간에 끊겨도 반쪽 파일이 완료로 남지 않는다.
"""

import argparse
import csv
import gzip
import hashlib
import io
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx

from kbo_db.config import STATCAST_DIR

URL = "https://baseballsavant.mlb.com/statcast_search/csv"
REQUIRED = {
    "game_pk",
    "game_date",
    "at_bat_number",
    "pitch_number",
    "pitch_type",
    "release_speed",
    "game_type",
}
ROW_CAP = 25_000  # 한 번의 응답에 담기는 최대 행 수. 이 값에 닿으면 잘린 것으로 본다.

# 정규시즌 첫 경기일과 마지막 경기일을 포함하는 범위. 경기가 없는 날은 0행으로 기록된다.
SEASONS = {
    2024: (date(2024, 3, 20), date(2024, 9, 30)),
    2025: (date(2025, 3, 18), date(2025, 9, 28)),
    2026: (date(2026, 3, 25), date(2026, 9, 27)),
}


class BadResponse(Exception):
    """상태 코드는 200이지만 내용이 온전하지 않은 응답."""


def params(day: date) -> dict:
    return {
        "all": "true",
        "hfGT": "R|",
        "hfSea": f"{day.year}|",
        "player_type": "pitcher",
        "game_date_gt": day.isoformat(),
        "game_date_lt": day.isoformat(),
        "min_pitches": "0",
        "min_results": "0",
        "group_by": "name",
        "sort_col": "pitches",
        "sort_order": "desc",
        "type": "details",
    }


def validate(body: bytes, day: date) -> int:
    """행 수를 돌려준다. 온전하지 않으면 BadResponse."""
    rows = csv.reader(io.StringIO(body.decode("utf-8-sig")))
    header = next(rows, None)
    if not header or not REQUIRED <= set(header):
        raise BadResponse(f"필수 열이 없음: {str(header)[:80]}")
    date_at = header.index("game_date")
    n = 0
    for row in rows:
        if len(row) != len(header):
            raise BadResponse(f"{n + 1}번째 행의 열 수 {len(row)} != {len(header)}")
        if row[date_at] != day.isoformat():
            raise BadResponse(f"요청한 날짜가 아닌 행: {row[date_at]}")
        n += 1
    if n >= ROW_CAP:
        raise BadResponse(f"응답이 최대 행 수({ROW_CAP})에 닿음")
    return n


def fetch(
    client: httpx.Client, day: date, retries: int = 5, sleep=time.sleep, url: str = URL
) -> tuple[bytes, int, int]:
    """(본문, 행 수, 시도 횟수). 일시 오류는 2, 4, 8…초 간격으로 다시 시도한다."""
    for attempt in range(1, retries + 1):
        try:
            res = client.get(url, params=params(day))
            if 400 <= res.status_code < 500 and res.status_code not in (408, 429):
                res.raise_for_status()  # 다시 보내도 같은 결과인 오류
            if res.status_code != 200:
                raise BadResponse(f"HTTP {res.status_code}")
            return res.content, validate(res.content, day), attempt
        except (httpx.TransportError, BadResponse, UnicodeDecodeError):
            if attempt == retries:
                raise
            sleep(2**attempt)
    raise AssertionError("unreachable")


class Manifest:
    """날짜별 수집 결과. 같은 날짜가 여러 번 있으면 마지막 줄이 유효하다."""

    def __init__(self, root: Path):
        self.root = root
        self.path = root / "manifest.jsonl"
        self.lock = threading.Lock()
        self.entries: dict[str, dict] = {}
        if self.path.exists():
            for line in self.path.read_text().splitlines():
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue  # 쓰다가 끊긴 줄. 그 날짜는 다시 받는다.
                self.entries[entry["date"]] = entry

    def done(self, day: date) -> bool:
        entry = self.entries.get(day.isoformat())
        if not entry:
            return False
        path = self.root / entry["file"]
        return path.exists() and path.stat().st_size == entry["gz_bytes"]

    def add(self, entry: dict) -> None:
        with self.lock:
            self.entries[entry["date"]] = entry
            with self.path.open("a") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def save_day(root: Path, day: date, body: bytes, rows: int, attempts: int, now: datetime | None = None) -> dict:
    path = root / str(day.year) / f"{day.isoformat()}.csv.gz"
    path.parent.mkdir(parents=True, exist_ok=True)
    packed = gzip.compress(body, mtime=0)
    if path.exists() and path.read_bytes() != packed:  # 업체가 고쳐 보낸 파일. 전에 받은 원문도 남긴다
        old = path.read_bytes()
        kept = root / "previous" / f"{day.isoformat()}.{hashlib.sha256(old).hexdigest()[:8]}.csv.gz"
        kept.parent.mkdir(exist_ok=True)
        kept.write_bytes(old)
    tmp = path.with_suffix(".part")
    tmp.write_bytes(packed)
    os.replace(tmp, path)
    return {
        "date": day.isoformat(),
        "file": str(path.relative_to(root)),
        "rows": rows,
        "bytes": len(body),
        "gz_bytes": len(packed),
        "sha256": hashlib.sha256(body).hexdigest(),
        "attempts": attempts,
        "fetched_at": (now or datetime.now(UTC)).isoformat(timespec="seconds"),
    }


def collect(
    root: Path, days: list[date], workers: int = 2, refresh: bool = False, client=None, url: str = URL, clock=None
) -> dict:
    """days를 받아 저장한다. url과 clock(now, sleep)을 바꾸면 다른 서버와 다른 시간으로 같은 일을 한다."""
    root.mkdir(parents=True, exist_ok=True)
    manifest = Manifest(root)
    todo = [d for d in days if refresh or not manifest.done(d)]
    result = {
        "requested": len(days),
        "skipped": len(days) - len(todo),
        "fetched": 0,
        "rows": 0,
        "failed": [],
        "errors": {},
    }
    client = client or httpx.Client(
        timeout=httpx.Timeout(180, connect=20), headers={"User-Agent": "statcast-daily-collector/0.1"}
    )

    def work(day: date) -> dict:
        body, rows, attempts = fetch(client, day, sleep=clock.sleep if clock else time.sleep, url=url)
        before = manifest.entries.get(day.isoformat())
        if before and before["sha256"] == hashlib.sha256(body).hexdigest() and manifest.done(day):
            return before | {"attempts": attempts}  # 다시 받았지만 내용이 같다. 압축과 저장을 하지 않는다
        entry = save_day(root, day, body, rows, attempts, clock.now() if clock else None)
        manifest.add(entry)
        return entry

    with client, ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(work, d): d for d in todo}
        for future in as_completed(futures):
            day = futures[future]
            try:
                entry = future.result()
            except Exception as e:  # 하루가 실패해도 나머지는 계속 받는다
                result["failed"].append(day.isoformat())
                result["errors"][day.isoformat()] = e
                print(f"{day} 실패: {type(e).__name__}: {str(e).splitlines()[0] if str(e) else ''}"[:160], flush=True)
                continue
            result["fetched"] += 1
            result["rows"] += entry["rows"]
            print(f"{day} {entry['rows']}행 (시도 {entry['attempts']})", flush=True)
    result["failed"].sort()
    return result


def date_range(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--season", type=int, action="append", choices=sorted(SEASONS), help="여러 번 쓸 수 있음")
    ap.add_argument("--start", type=date.fromisoformat, help="--season 대신 날짜 범위로 지정")
    ap.add_argument("--end", type=date.fromisoformat)
    ap.add_argument("--workers", type=int, default=2, choices=(1, 2, 3))
    ap.add_argument("--refresh", action="store_true", help="이미 받은 날짜도 다시 받기")
    args = ap.parse_args()
    if args.start:
        days = date_range(args.start, args.end or args.start)
    else:
        days = [d for s in args.season or sorted(SEASONS) for d in date_range(*SEASONS[s])]
    result = collect(STATCAST_DIR, days, args.workers, args.refresh)
    del result["errors"]  # 이미 한 줄씩 출력했다
    print(json.dumps(result, ensure_ascii=False))
    raise SystemExit(1 if result["failed"] else 0)


if __name__ == "__main__":
    main()
