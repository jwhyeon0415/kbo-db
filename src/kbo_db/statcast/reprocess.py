"""변환이나 검사 규칙이 바뀌었을 때 지난 날짜를 보관해 둔 원본으로 다시 처리한다.

    python -m kbo_db.statcast.reprocess                                    # 규칙이 달라진 날짜가 며칠인지 보기만
    python -m kbo_db.statcast.reprocess --from 2026-04-01 --to 2026-04-30 --dry-run   # 바뀔 투구 수 미리 보기
    python -m kbo_db.statcast.reprocess --from 2026-04-01 --to 2026-04-30 --run

하루가 한 트랜잭션이라 처리하는 동안에도 조회할 수 있다. 읽는 쪽은 하루를 옛 결과 전체나 새 결과 전체로만 본다.
바뀐 투구만 쓰고 이전 값은 ops.corrections에 남는다. 도중에 멈추면 이미 끝난 날짜는 건너뛰고 이어 간다.
요약 표에 있는 날짜는 같은 트랜잭션에서 요약도 다시 만든다.
"""

import argparse
import gzip
import json
from collections import Counter
from datetime import date
from pathlib import Path

from kbo_db.config import STATCAST_DIR
from kbo_db.daily.summary import summarize
from kbo_db.db import connect, load_run
from kbo_db.statcast import load as loader


class _Preview(Exception):
    pass


def stale(conn, start: date = date.min, until: date = date.max) -> list[date]:
    """지금과 다른 규칙으로 처리한 날짜. 규칙을 기록하기 전에 넣은 날짜도 들어간다."""
    return [
        r[0]
        for r in conn.execute(
            "SELECT game_date FROM statcast.loaded_days WHERE rules IS DISTINCT FROM %s"
            " AND game_date BETWEEN %s AND %s ORDER BY 1",
            (loader.rules(), start, until),
        )
    ]


def reprocess(conn, root: Path, start: date, until: date, dry_run: bool = False, after_day=None) -> dict:
    """기간 안에서 규칙이 달라진 날짜를 다시 처리한다. after_day는 하루가 끝날 때마다 부른다."""
    days = stale(conn, start, until)
    missing = [d for d in days if not (root / str(d.year) / f"{d}.csv.gz").exists()]
    if missing:
        raise FileNotFoundError(f"보관한 원본이 없는 날짜: {missing[0]} 등 {len(missing)}일")
    conn.commit()
    total = Counter(days=0, updated=0, removed=0, added=0, quarantined=0)
    with load_run(conn, "statcast") as (run_id, changes):
        for day in days:
            body = gzip.decompress((root / str(day.year) / f"{day}.csv.gz").read_bytes())
            before = conn.execute("SELECT count(*) FROM statcast.pitches WHERE game_date = %s", (day,)).fetchone()[0]
            found = Counter()

            def finish(day=day, before=before, found=found) -> None:
                found.update(
                    dict(
                        conn.execute(
                            "SELECT CASE op WHEN 'update' THEN 'updated' ELSE 'removed' END, count(*)"
                            " FROM ops.corrections WHERE run_id = %s AND game_date = %s GROUP BY 1",
                            (run_id, day),
                        ).fetchall()
                    )
                )
                after = conn.execute("SELECT count(*) FROM statcast.pitches WHERE game_date = %s", (day,)).fetchone()[0]
                found["added"] = after - before + found["removed"]
                if conn.execute("SELECT 1 FROM mart.pitch_counts WHERE game_date = %s LIMIT 1", (day,)).fetchone():
                    summarize(conn, day)
                if dry_run:
                    raise _Preview

            try:
                _, quarantined = loader.load_day(conn, run_id, day, body, f"{day.year}/{day}.csv.gz", finish)
            except _Preview:
                quarantined = conn.execute(
                    "SELECT count(*) FROM ops.quarantine WHERE run_id = %s AND source LIKE %s", (run_id, f"%{day}%")
                ).fetchone()[0]
                conn.rollback()
            total.update(days=1, quarantined=quarantined, **found)
            if after_day:
                after_day(day)
        changes.update(total, dry_run=dry_run)
    return dict(total)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from", dest="start", type=date.fromisoformat, default=date.min)
    ap.add_argument("--to", dest="until", type=date.fromisoformat, default=date.max)
    how = ap.add_mutually_exclusive_group()
    how.add_argument("--dry-run", action="store_true")
    how.add_argument("--run", action="store_true")
    args = ap.parse_args()
    with connect() as conn:
        if not (args.run or args.dry_run):
            days = stale(conn, args.start, args.until)
            print(f"지금 규칙({loader.rules()})과 다르게 처리한 날짜: {len(days)}일", *days[:1], *days[-1:])
            return
        print(json.dumps(reprocess(conn, STATCAST_DIR, args.start, args.until, args.dry_run), ensure_ascii=False))


if __name__ == "__main__":
    main()
