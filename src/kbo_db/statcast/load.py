"""수집한 날짜별 파일을 statcast.pitches에 적재한다.

    python -m kbo_db.statcast.load

하루가 한 트랜잭션이다. 원문을 모두 text인 임시 표에 COPY한 뒤 SQL로 형식과 규칙을 검사하고 옮긴다.
원본 해시가 이미 적재한 것과 같으면 건너뛰고, 다르면 바뀐 투구만 고치고 이전 값을 ops.corrections에 남긴다.
"""

import argparse
import csv
import gzip
import hashlib
import io
import json
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from psycopg import sql
from psycopg.types.json import Jsonb

from kbo_db.config import REPORT_DIR, STATCAST_DIR
from kbo_db.db import apply_schema, connect, load_run

# DB 열: (원본 열, 타입). 원본 119열 중 쓰는 열만 옮긴다.
COLUMNS = {
    "game_date": ("game_date", "date"),
    "game_pk": ("game_pk", "integer"),
    "pitcher": ("pitcher", "integer"),
    "batter": ("batter", "integer"),
    **{c: (c, "integer") for c in ("on_1b", "on_2b", "on_3b")},
    **{
        c: (c, "real")
        for c in (
            "release_speed", "effective_speed", "release_extension", "release_pos_x", "release_pos_z", "pfx_x",
            "pfx_z", "plate_x", "plate_z", "sz_top", "sz_bot", "arm_angle", "launch_speed", "launch_angle",
            "bat_speed", "swing_length", "woba_value", "delta_run_exp",
        )
    },
    "xwoba": ("estimated_woba_using_speedangle", "real"),
    **{
        c: (c, "smallint")
        for c in (
            "at_bat_number", "pitch_number", "inning", "outs_when_up", "balls", "strikes", "release_spin_rate",
            "spin_axis", "zone", "hit_distance_sc", "woba_denom", "home_score", "away_score",
        )
    },
    **{c: (c, "text") for c in ("stand", "p_throws", "pitch_type", "type", "description", "events", "bb_type")},
}  # fmt: skip
EXTRA = ["game_type", "home_team", "away_team", "player_name", "inning_topbot"]
REQUIRED = [
    "game_date", "game_pk", "pitcher", "batter", "at_bat_number", "pitch_number", "inning", "outs_when_up", "balls",
    "strikes", "stand", "p_throws", "type", "description", "home_team", "away_team", "inning_topbot",
]  # fmt: skip
TYPED = [(src, typ) for src, typ in COLUMNS.values() if typ != "text"]

# 형식 검사를 통과한 행에만 적용하므로 안심하고 형 변환할 수 있다. 조건이 참이면 실패다.
ERROR_RULES = {
    "정규시즌": "game_type IS DISTINCT FROM 'R'",
    "날짜 일치": "game_date::date <> %(day)s",
    "볼카운트 범위": "balls::int NOT BETWEEN 0 AND 3 OR strikes::int NOT BETWEEN 0 AND 2",
    "아웃카운트 범위": "outs_when_up::int NOT BETWEEN 0 AND 2",
    "순번 1 이상": "at_bat_number::int < 1 OR pitch_number::int < 1 OR inning::int < 1",
    "코드 값": "stand NOT IN ('L','R') OR p_throws NOT IN ('L','R') OR type NOT IN ('B','S','X')"
    " OR inning_topbot NOT IN ('Top','Bot')",
    "키 중복": "dup > 1",
}
# 센서가 놓치거나 튄 값. 투구 자체는 실제로 있었으므로 적재하고 건수를 남긴다.
WARN_RULES = {
    "구종 있음": "pitch_type IS NULL",
    "구속 있음": "release_speed IS NULL",
    "구속 30~110mph": "release_speed::real NOT BETWEEN 30 AND 110",
    "회전수 0~4000rpm": "release_spin_rate::real NOT BETWEEN 0 AND 4000",
    "홈플레이트 통과 위치 ±10ft": "abs(plate_x::real) > 10 OR abs(plate_z::real) > 10",
    "인플레이 타구 속도 있음": "type = 'X' AND launch_speed IS NULL",
}


# 규칙 표로 드러나지 않는 변환(move의 형 변환 등)을 바꾸면 올린다
VERSION = 1


def rules() -> str:
    """지금의 변환·검사 규칙을 나타내는 해시. 날짜마다 저장해 두고, 달라진 날짜를 다시 처리한다."""
    return hashlib.sha256(json.dumps([VERSION, COLUMNS, REQUIRED, ERROR_RULES, WARN_RULES]).encode()).hexdigest()[:16]


class MissingColumns(ValueError):
    """원본에 쓰는 열이 없다. 업체가 형식을 바꿨다는 뜻이라 추측해서 넣지 않고 멈춘다."""


def stage(conn, body: bytes) -> int:
    """원문을 text 열만 있는 임시 표에 넣는다. 열이 늘어나도 되지만 쓰는 열이 없으면 멈춘다."""
    header = next(csv.reader(io.StringIO(body.split(b"\n", 1)[0].decode("utf-8-sig"))))
    missing = {src for src, _ in COLUMNS.values()} | set(EXTRA)
    missing -= set(header)
    if missing:
        raise MissingColumns(f"원본에 필요한 열이 없음: {sorted(missing)}")
    if not all(re.fullmatch(r"\w+", h) for h in header):
        raise ValueError("열 이름 형식이 다름")
    conn.execute("DROP TABLE IF EXISTS stage_raw, stage_checked")
    conn.execute(
        sql.SQL("CREATE TEMP TABLE stage_raw ({}) ON COMMIT DROP").format(
            sql.SQL(", ").join(sql.SQL("{} text").format(sql.Identifier(h)) for h in header)
        )
    )
    with conn.cursor() as cur:
        # FORCE_NULL: 빈 값이 따옴표로 감싸여 와도("") 빈 문자열이 아니라 NULL로 받는다
        with cur.copy("COPY stage_raw FROM STDIN (FORMAT csv, HEADER true, NULL '', FORCE_NULL *)") as copy:
            copy.write(body)
        return cur.rowcount


def check(conn, day: date) -> tuple[Counter, Counter]:
    """stage_checked에 행별 실패 규칙(errors)을 붙인다. (규칙별 검사 수, 실패 수)"""
    bad_format = " OR ".join(f"NOT pg_input_is_valid({c}, '{t}')" for c, t in TYPED)
    bad_required = " OR ".join(f"{c} IS NULL" for c in REQUIRED)
    errors = ", ".join(f"CASE WHEN {cond} THEN '{name}' END" for name, cond in ERROR_RULES.items())
    warns = ", ".join(f"CASE WHEN {cond} THEN '{name}' END" for name, cond in WARN_RULES.items())
    conn.execute(
        f"""
        CREATE TEMP TABLE stage_checked ON COMMIT DROP AS
        SELECT s.*,
               CASE WHEN malformed THEN ARRAY['값 형식'] WHEN incomplete THEN ARRAY['필수 값']
                    ELSE array_remove(ARRAY[{errors}], NULL) END AS errors,
               CASE WHEN malformed OR incomplete THEN '{{}}'::text[]
                    ELSE array_remove(ARRAY[{warns}], NULL) END AS warns
        FROM (
            SELECT *, COALESCE({bad_format}, false) AS malformed, ({bad_required}) AS incomplete,
                   row_number() OVER (PARTITION BY game_pk, at_bat_number, pitch_number) AS dup
            FROM stage_raw
        ) s
        """,
        {"day": day},
    )
    failed = Counter()
    for column in ("errors", "warns"):
        failed.update(
            dict(conn.execute(f"SELECT r, count(*) FROM stage_checked, unnest({column}) r GROUP BY r").fetchall())
        )
    total, usable, gaps, at_bats = conn.execute(
        """
        WITH pa AS (
            SELECT max(pitch_number::int) <> count(*) AS gap FROM stage_checked WHERE errors = '{}'
            GROUP BY game_pk, at_bat_number
        )
        SELECT (SELECT count(*) FROM stage_checked),
               (SELECT count(*) FROM stage_checked WHERE NOT malformed AND NOT incomplete),
               (SELECT count(*) FROM pa WHERE gap), (SELECT count(*) FROM pa)
        """
    ).fetchone()
    checked = Counter({"값 형식": total, "필수 값": total})
    checked.update({name: usable for name in (*ERROR_RULES, *WARN_RULES)})
    checked["타석 안 투구 번호 연속"], failed["타석 안 투구 번호 연속"] = at_bats, gaps
    return checked, failed


def move(conn, run_id: int, day: date, name: str) -> tuple[int, int]:
    """통과한 행을 본 표로 옮기고 나머지는 격리한다. (적재 수, 격리 수)"""
    quarantined = conn.execute(
        """
        INSERT INTO ops.quarantine (run_id, dataset, rules, source, payload)
        SELECT %s, 'pitches', errors, %s, jsonb_strip_nulls(to_jsonb(s) - 'errors' - 'warns')
        FROM stage_checked s WHERE errors <> '{}'
        """,
        (run_id, name),
    ).rowcount
    # 외래 키가 가리킬 경기와 선수부터 넣는다. 여러 날짜를 동시에 넣으므로 선수는 새로 생기거나 이름이 바뀐 행만,
    # 항상 ID 순서로 건드려 서로 기다리다 멈추는 일(교착)을 막는다.
    conn.execute(
        """
        INSERT INTO statcast.games (game_pk, game_date, home_team, away_team)
        SELECT DISTINCT ON (game_pk::int) game_pk::int, game_date::date, home_team, away_team
        FROM stage_checked WHERE errors = '{}'
        ON CONFLICT (game_pk) DO UPDATE SET game_date = EXCLUDED.game_date
        WHERE games.game_date < EXCLUDED.game_date
        """
    )
    conn.execute(
        """
        INSERT INTO statcast.players AS p (mlbam_id, name)
        SELECT id, name FROM (
            SELECT id, max(name) AS name FROM (
                SELECT pitcher::int AS id, player_name AS name FROM stage_checked WHERE errors = '{}'
                UNION ALL
                SELECT batter::int, NULL FROM stage_checked WHERE errors = '{}'
            ) x GROUP BY id
        ) n
        WHERE NOT EXISTS (
            SELECT 1 FROM statcast.players o WHERE o.mlbam_id = n.id AND (n.name IS NULL OR o.name = n.name)
        )
        ORDER BY id
        ON CONFLICT (mlbam_id) DO UPDATE SET name = COALESCE(EXCLUDED.name, p.name)
        """
    )
    cols = ", ".join([*COLUMNS, "is_top"])
    select = ", ".join(f"{src}::{typ}" for src, typ in COLUMNS.values()) + ", inning_topbot = 'Top'"
    rows = f"SELECT {select} FROM stage_checked WHERE errors = '{{}}' ORDER BY game_pk::int, at_bat_number::int, pitch_number::int"
    if conn.execute("SELECT 1 FROM statcast.pitches WHERE game_date = %s LIMIT 1", (day,)).fetchone():
        return correct(conn, run_id, day, cols, rows), quarantined
    return conn.execute(f"INSERT INTO statcast.pitches ({cols}) {rows}").rowcount, quarantined


def correct(conn, run_id: int, day: date, cols: str, rows: str) -> int:
    """이미 적재한 날짜를 새 내용과 같게 만든다. 바뀐 투구만 쓰고 이전 값과 이후 값을 남긴다."""
    names = cols.split(", ")
    same = " AND ".join(f"t.{k} = n.{k}" for k in ("game_date", "game_pk", "at_bat_number", "pitch_number"))
    differs = f"({', '.join(f't.{c}' for c in names)}) IS DISTINCT FROM ({', '.join(f'n.{c}' for c in names)})"
    gone = f"t.game_date = %(day)s AND NOT EXISTS (SELECT 1 FROM stage_new n WHERE {same})"
    conn.execute("DROP TABLE IF EXISTS stage_new")
    conn.execute("CREATE TEMP TABLE stage_new (LIKE statcast.pitches) ON COMMIT DROP")
    conn.execute(f"INSERT INTO stage_new ({cols}) {rows}")
    conn.execute("CREATE UNIQUE INDEX ON stage_new (game_date, game_pk, at_bat_number, pitch_number)")
    conn.execute("ANALYZE stage_new")
    args = {"run": run_id, "day": day}
    conn.execute(
        f"""
        INSERT INTO ops.corrections (run_id, game_date, game_pk, at_bat_number, pitch_number, op, changes)
        SELECT %(run)s, t.game_date, t.game_pk, t.at_bat_number, t.pitch_number, 'update',
               (SELECT jsonb_object_agg(o.key, jsonb_build_array(o.value, w.value))
                FROM jsonb_each(to_jsonb(t)) o JOIN jsonb_each(to_jsonb(n)) w USING (key)
                WHERE o.value IS DISTINCT FROM w.value)
        FROM statcast.pitches t JOIN stage_new n ON {same} WHERE t.game_date = %(day)s AND {differs}
        UNION ALL
        SELECT %(run)s, t.game_date, t.game_pk, t.at_bat_number, t.pitch_number, 'delete', to_jsonb(t)
        FROM statcast.pitches t WHERE {gone}
        """,
        args,
    )
    conn.execute(f"DELETE FROM statcast.pitches t WHERE {gone}", args)
    conn.execute(
        f"UPDATE statcast.pitches t SET {', '.join(f'{c} = n.{c}' for c in names)} FROM stage_new n"
        f" WHERE t.game_date = %(day)s AND {same} AND {differs}",
        args,
    )
    conn.execute(
        f"INSERT INTO statcast.pitches ({cols}) SELECT {cols} FROM stage_new n"
        f" WHERE NOT EXISTS (SELECT 1 FROM statcast.pitches t WHERE {same})"
    )
    return conn.execute("SELECT count(*) FROM stage_new").fetchone()[0]


def load_day(conn, run_id: int, day: date, body: bytes, name: str, before_commit=None) -> tuple[int, int]:
    """하루치를 한 트랜잭션으로 넣는다. before_commit은 저장 직전에 부른다(테스트에서 중단을 일으킬 때 쓴다)."""
    source_rows = stage(conn, body)
    checked, failed = check(conn, day)
    loaded, quarantined = move(conn, run_id, day, name)
    conn.execute(
        """
        INSERT INTO statcast.loaded_days (game_date, sha256, source_rows, loaded_rows, quarantined, checks, rules)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (game_date) DO UPDATE SET sha256 = EXCLUDED.sha256, source_rows = EXCLUDED.source_rows,
            loaded_rows = EXCLUDED.loaded_rows, quarantined = EXCLUDED.quarantined, checks = EXCLUDED.checks,
            rules = EXCLUDED.rules, loaded_at = now()
        """,
        (
            day,
            hashlib.sha256(body).hexdigest(),
            source_rows,
            loaded,
            quarantined,
            Jsonb({r: [n, failed[r]] for r, n in checked.items()}),
            rules(),
        ),
    )
    if before_commit:
        before_commit()
    conn.commit()
    return loaded, quarantined


def quality_totals(conn) -> list[tuple[str, str, int, int]]:
    """날짜별 결과의 합: (규칙, 심각도, 검사 수, 실패 수)"""
    rows = conn.execute(
        """
        SELECT key, sum((value->>0)::bigint)::bigint, sum((value->>1)::bigint)::bigint
        FROM statcast.loaded_days, jsonb_each(checks) GROUP BY key
        """
    ).fetchall()
    errors = {"값 형식", "필수 값", *ERROR_RULES}
    result = [(r, "error" if r in errors else "warn", n, f) for r, n, f in rows]
    return sorted(result, key=lambda x: (x[1], -x[3], x[0]))


def day_of(path: Path) -> date:
    return date.fromisoformat(path.name.removesuffix(".csv.gz"))


def load(conn, root: Path = STATCAST_DIR, workers: int = 4, start: date = date.min, until: date = date.max) -> dict:
    """새로 받았거나 내용이 바뀐 날짜만 적재한다. 날짜끼리 독립이라 연결을 나눠 동시에 넣는다."""
    apply_schema(conn)
    done = dict(conn.execute("SELECT game_date, sha256 FROM statcast.loaded_days").fetchall())
    conn.commit()
    paths = sorted(p for p in root.glob("[0-9]*/*.csv.gz") if start <= day_of(p) <= until)
    with load_run(conn, "statcast") as (run_id, changes):

        def work(mine: list[Path]) -> Counter:
            count = Counter()
            with connect(conn.info.dsn, password=conn.info.password) as c:
                for path in mine:
                    day = day_of(path)
                    body = gzip.decompress(path.read_bytes())
                    if done.get(day) == hashlib.sha256(body).hexdigest():
                        count["days_skipped"] += 1
                        continue
                    loaded, quarantined = load_day(c, run_id, day, body, f"{day.year}/{path.name}")
                    count.update(days_loaded=1, loaded=loaded, quarantined=quarantined)
            return count

        total = Counter(days_loaded=0, days_skipped=0, loaded=0, quarantined=0)
        with ThreadPoolExecutor(workers) as pool:
            for count in pool.map(work, [paths[i::workers] for i in range(workers)]):
                total.update(count)
        changes.update(total)
        results = quality_totals(conn)
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO ops.quality_results (run_id, dataset, rule, severity, checked, failed)"
                " VALUES (%s, 'pitches', %s, %s, %s, %s)",
                [(run_id, *r) for r in results],
            )
    if changes["days_loaded"]:
        conn.commit()
        conn.autocommit = True
        conn.execute("VACUUM (ANALYZE) statcast.pitches")  # 통계와 가시성 맵을 갱신해 조회 계획이 맞게 나오도록
        conn.execute("ANALYZE statcast.games, statcast.players")
        conn.autocommit = False
    return {"run_id": run_id, "changes": changes, "results": results}


def report(conn) -> str:
    """현재 적재 상태 전체에 대한 리포트. 날짜별 마지막 적재 결과를 합친다."""
    seasons = conn.execute(
        """
        SELECT extract(year FROM game_date)::int, count(*) FILTER (WHERE source_rows > 0), sum(source_rows),
               sum(loaded_rows), sum(quarantined)
        FROM statcast.loaded_days GROUP BY 1 ORDER BY 1
        """
    ).fetchall()
    games = dict(
        conn.execute("SELECT extract(year FROM game_date)::int, count(*) FROM statcast.games GROUP BY 1").fetchall()
    )
    out = ["# Statcast 품질 리포트", "", "`python -m kbo_db.statcast.load`가 만드는 파일이다.", ""]
    out += [
        "## 시즌별 적재",
        "",
        "| 시즌 | 경기일 | 경기 | 원본 행 | 적재 행 | 격리 행 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    out += [f"| {y} | {d:,} | {games.get(y, 0):,} | {s:,} | {n:,} | {q:,} |" for y, d, s, n, q in seasons]
    total = [sum(r[i] for r in seasons) for i in range(1, 5)]
    out.append(f"| 합계 | {total[0]:,} | {sum(games.values()):,} | {total[1]:,} | {total[2]:,} | {total[3]:,} |")
    out += ["", "## 규칙별 결과", "", "| 규칙 | 심각도 | 검사 | 실패 |", "|---|---|---:|---:|"]
    out += [f"| {r} | {s} | {n:,} | {f:,} |" for r, s, n, f in quality_totals(conn)]
    out += ["", "warn은 센서가 측정하지 못한 투구다. 투구 자체는 있었으므로 적재하고 건수만 남긴다."]
    return "\n".join(out) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()
    started = time.monotonic()
    with connect() as conn:
        summary = load(conn, workers=args.workers)
        REPORT_DIR.mkdir(exist_ok=True)
        (REPORT_DIR / "statcast_quality.md").write_text(report(conn))
    print(json.dumps(summary["changes"], ensure_ascii=False), f"{time.monotonic() - started:.1f}초")


if __name__ == "__main__":
    main()
