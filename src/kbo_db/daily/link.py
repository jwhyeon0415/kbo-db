"""업체 B를 표준 형식으로 바꾸고 업체 A와 잇는다.

- 선수: 같은 팀에서 던진 투수 가운데 이름과 손이 맞는 사람이 **한 명뿐일 때만** 자동으로 잇는다.
  나머지는 후보만 적어 두고 사람의 확인을 기다린다.
- 투구: 경기와 투수가 같은 두 기록을 던진 순서대로 맞춰 본다. 어느 쪽이 빠져도 되도록 정렬(alignment)을 쓴다.
"""

import json
import re
import statistics
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher

from psycopg.types.json import Jsonb

from kbo_db.config import CONTRACT_DIR
from kbo_db.daily.engine import BadData
from kbo_db.daily.synth import CLASS, CM, KMH, plain
from kbo_db.daily.teams import CODE, ZONE

CONTRACT = json.loads((CONTRACT_DIR / "vendor_b.json").read_text())["fields"]
TYPES = {"string": str, "integer": int, "number": (int, float)}
GAP = 9.0  # 한 투구를 짝 없이 남기는 비용. 두 투구의 차이가 이 값의 두 배보다 크면 잇지 않는다


def violation(record: dict) -> str | None:
    """형식 정의에 어긋난 첫 이유"""
    for name, rule in CONTRACT.items():
        value = record.get(name)
        if value is None:
            if rule["required"]:
                return f"{name} 없음"
            continue
        if not isinstance(value, TYPES[rule["type"]]) or isinstance(value, bool):
            return f"{name} 형식"
        if "values" in rule and value not in rule["values"]:
            return f"{name} 값"
        if rule["type"] != "string" and not rule.get("min", value) <= value <= rule.get("max", value):
            return f"{name} 범위"
    return None


def parse(body: bytes) -> tuple[list[dict], list[tuple[str, dict]]]:
    """(형식에 맞는 기록, 걸린 기록과 이유). 절반 넘게 걸리면 파일 전체를 받지 않는다."""
    good, bad = [], []
    for n, line in enumerate(body.decode().splitlines(), 1):
        try:
            record = json.loads(line)
            reason = violation(record) if isinstance(record, dict) else "JSON 객체가 아님"
        except json.JSONDecodeError:
            record, reason = {"line": line[:200]}, "JSON 형식"
        if reason:
            bad.append((reason, {"line_number": n, **record}))
        else:
            good.append(record)
    if len(bad) > len(good):
        raise BadData(f"형식 정의에 맞지 않는 행이 {len(bad)}/{len(good) + len(bad)}: {bad[0][0]}")
    return good, bad


def local_day(record: dict) -> date:
    """UTC 시각을 구장 현지 날짜로. 저녁 경기는 UTC로 다음 날이라 그대로 쓰면 하루 밀린다."""
    thrown = datetime.fromisoformat(record["thrown_at"])
    return thrown.astimezone(ZONE[CODE[record["home"]]]).date()


def load_b(conn, run_id: int, day: date, body: bytes) -> dict:
    """표준 단위로 바꿔 그 날짜를 통째로 바꿔 넣는다. 저장(commit)은 부른 쪽이 한다."""
    good, bad = parse(body)
    unknown = {r["home"] for r in good} | {r["away"] for r in good} | {r["pitcher_team"] for r in good}
    if unknown - set(CODE):
        raise BadData(f"모르는 팀 이름: {sorted(unknown - set(CODE))}")
    if {local_day(r) for r in good} - {day}:
        raise BadData(f"다른 날짜의 기록이 섞임: {sorted({str(local_day(r)) for r in good})}")
    unique = {(r["session"], r["seq"]): r for r in good}
    games = {}
    for r in unique.values():
        if r["session"] in games:
            continue
        found = conn.execute(
            "SELECT game_pk FROM statcast.games WHERE game_date = %s AND home_team = %s AND away_team = %s",
            (day, CODE[r["home"]], CODE[r["away"]]),
        ).fetchall()
        if len(found) != 1:
            raise BadData(f"{r['session']}에 해당하는 경기가 {len(found)}개")
        games[r["session"]] = found[0][0]
    conn.execute("DELETE FROM vendor_b.pitches WHERE game_date = %s", (day,))
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO vendor_b.players VALUES (%s, %s, %s, %s) ON CONFLICT (vendor_player_id)"
            " DO UPDATE SET name = EXCLUDED.name, throws = EXCLUDED.throws, team = EXCLUDED.team",
            sorted(
                {(r["pitcher_id"], r["pitcher_name"], r["throws"], CODE[r["pitcher_team"]]) for r in unique.values()}
            ),
        )
        with cur.copy(
            "COPY vendor_b.pitches (game_date, session, seq, device, game_pk, vendor_player_id, thrown_at,"
            " release_speed, release_spin_rate, plate_x, plate_z, pitch_class) FROM STDIN"
        ) as copy:
            for r in unique.values():
                copy.write_row(
                    (day, r["session"], r["seq"], r["device"], games[r["session"]], r["pitcher_id"], r["thrown_at"],
                     r["velocity_kmh"] / KMH, r.get("spin_rpm"), r["plate_x_cm"] / CM, r["plate_z_cm"] / CM,
                     r["pitch_class"])
                )  # fmt: skip
        cur.executemany(
            "INSERT INTO ops.quarantine (run_id, dataset, rules, source, payload) VALUES (%s, 'vendor_b', %s, %s, %s)",
            [(run_id, [reason], f"vendor_b/{day}", Jsonb(record)) for reason, record in bad],
        )
    return {"loaded": len(unique), "repeated": len(good) - len(unique), "quarantined": len(bad)}


# --- 선수 ---


def split_name(name: str) -> tuple[str, str]:
    """(이름, 성)을 비교용으로. 'Muñoz, Andrés' = 'Andres Munoz'"""
    text = plain(name)
    if ", " in text:
        last, first = text.split(", ", 1)
    else:
        first, _, last = text.partition(" ")
    last = re.sub(r"\b(jr|sr|ii|iii|iv)\b\.?", "", last.lower())
    return re.sub(r"[^a-z]", "", first.lower()), re.sub(r"[^a-z]", "", last)


def match_player(name: str, pool: dict[int, str]) -> tuple[int | None, str, list[int]]:
    """(이은 선수, 방법, 후보). pool은 같은 팀에서 같은 손으로 던진 투수들이다."""
    first, last = split_name(name)
    initial_only = bool(re.match(r"^\w\. ", name))
    names = {i: split_name(n) for i, n in pool.items()}
    if not initial_only:
        # 'Jose A. Ferrer'는 어디까지가 이름인지 알 수 없어 붙여서 비교한다
        exact = [i for i, n in names.items() if "".join(n) == first + last]
        if len(exact) == 1:
            return exact[0], "이름 전체", exact
        if exact:
            return None, "같은 이름이 여럿", exact
    short = [i for i, (f, n) in names.items() if n == last and f[:1] == first[:1]]
    if initial_only and len(short) == 1:
        return short[0], "성과 첫 글자", short
    if short:
        return None, "첫 글자만 같음" if len(short) == 1 else "성과 첫 글자가 같은 선수가 여럿", short
    close = [i for i, n in names.items() if SequenceMatcher(None, first + last, "".join(n)).ratio() >= 0.8]
    return None, "비슷한 이름" if close else "후보 없음", close


def link_players(conn, day: date) -> dict[str, int]:
    """그날 처음 나온 선수와 아직 확인 대기인 선수를 이어 본다."""
    todo = conn.execute(
        """
        SELECT DISTINCT p.vendor_player_id, p.name, p.throws, p.team
        FROM vendor_b.pitches b JOIN vendor_b.players p USING (vendor_player_id)
        LEFT JOIN vendor_b.player_links l USING (vendor_player_id)
        WHERE b.game_date = %s AND COALESCE(l.status, 'review') = 'review' ORDER BY 1
        """,
        (day,),
    ).fetchall()
    for vendor_id, name, throws, team in todo:
        # 오늘 던진 선수만 보면 같은 팀의 비슷한 이름을 놓칠 수 있어 최근 60일을 함께 본다
        pool = dict(
            conn.execute(
                """
                SELECT DISTINCT p.pitcher, s.name FROM statcast.pitches p
                JOIN statcast.games g USING (game_pk) JOIN statcast.players s ON s.mlbam_id = p.pitcher
                WHERE p.game_date BETWEEN %s AND %s AND p.p_throws = %s
                  AND %s = CASE WHEN p.is_top THEN g.home_team ELSE g.away_team END
                """,
                (day - timedelta(days=60), day, throws, team),
            ).fetchall()
        )
        found, method, candidates = match_player(name, pool)
        conn.execute(
            """
            INSERT INTO vendor_b.player_links VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (vendor_player_id) DO UPDATE SET mlbam_id = EXCLUDED.mlbam_id, status = EXCLUDED.status,
                method = EXCLUDED.method, candidates = EXCLUDED.candidates
            """,
            (vendor_id, found, "auto" if found else "review", method, candidates),
        )
    return dict(conn.execute("SELECT status, count(*) FROM vendor_b.player_links GROUP BY 1").fetchall())


def link_waiting(conn, before: date) -> int:
    """확인 대기이던 선수가 이제 이어졌으면 그 선수가 나온 지난 날짜의 투구도 잇는다. 다시 이은 날짜 수를 돌려준다."""
    days = conn.execute(
        "SELECT DISTINCT k.game_date FROM vendor_b.pitch_links k JOIN vendor_b.pitches b USING (session, seq)"
        " JOIN vendor_b.player_links l USING (vendor_player_id)"
        " WHERE k.game_date < %s AND k.reason = '선수 확인 대기' AND l.mlbam_id IS NOT NULL ORDER BY 1",
        (before,),
    ).fetchall()
    for (day,) in days:
        link_pitches(conn, day)
    return len(days)


def confirm_player(conn, vendor_id: str, mlbam_id: int) -> int:
    """사람이 확인한 대응을 저장하고, 그 선수가 나온 날짜의 투구를 다시 잇는다. 다시 이은 날짜 수를 돌려준다."""
    done = conn.execute(
        "UPDATE vendor_b.player_links SET mlbam_id = %s, status = 'confirmed', method = '사람이 확인'"
        " WHERE vendor_player_id = %s",
        (mlbam_id, vendor_id),
    )
    if not done.rowcount:
        raise ValueError(f"없는 업체 선수 번호: {vendor_id}")
    days = conn.execute(
        "SELECT DISTINCT game_date FROM vendor_b.pitches WHERE vendor_player_id = %s ORDER BY 1", (vendor_id,)
    ).fetchall()
    for (day,) in days:
        link_pitches(conn, day)
    conn.commit()
    return len(days)


# --- 투구 ---


def cost(a: tuple, b: tuple, offset: float) -> float:
    """두 투구가 얼마나 다른지. a, b = (구속, 가로 위치, 높이, 구종). 측정되지 않은 값은 비교하지 않는다."""
    total = 0.0
    for x, y, scale in ((a[0], b[0] - offset, 0.8), (a[1], b[1], 0.2), (a[2], b[2], 0.2)):
        if x is not None:
            total += ((x - y) / scale) ** 2
    return total + (2.0 if a[3] != b[3] else 0.0)


def align(a: list[tuple], b: list[tuple], offset: float) -> list[tuple[int, int]]:
    """순서를 지키면서 비용의 합이 가장 작은 짝을 찾는다(Needleman–Wunsch)."""
    n, m = len(a), len(b)
    best = [[(i + j) * GAP if not (i and j) else 0.0 for j in range(m + 1)] for i in range(n + 1)]
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            best[i][j] = min(
                best[i - 1][j - 1] + cost(a[i - 1], b[j - 1], offset), best[i - 1][j] + GAP, best[i][j - 1] + GAP
            )
    pairs, i, j = [], n, m
    while i and j:
        if best[i][j] == best[i - 1][j] + GAP:
            i -= 1
        elif best[i][j] == best[i][j - 1] + GAP:
            j -= 1
        else:
            i, j = i - 1, j - 1
            pairs.append((i, j))
    return pairs[::-1]


def link_pitches(conn, day: date) -> dict[str, int]:
    conn.execute("DELETE FROM vendor_b.pitch_links WHERE game_date = %s", (day,))
    ours, theirs = {}, {}
    for pk, pitcher, ab, no, *values in conn.execute(
        "SELECT game_pk, pitcher, at_bat_number, pitch_number, release_speed, plate_x, plate_z, pitch_type"
        " FROM statcast.pitches WHERE game_date = %s AND game_pk IN"
        " (SELECT game_pk FROM vendor_b.pitches WHERE game_date = %s) ORDER BY 1, 3, 4",
        (day, day),
    ):
        ours.setdefault((pk, pitcher), []).append(((ab, no), (*values[:3], CLASS.get(values[3], "Other"))))
    for pk, pitcher, session, seq, *values in conn.execute(
        "SELECT b.game_pk, l.mlbam_id, session, seq, release_speed, plate_x, plate_z, pitch_class"
        " FROM vendor_b.pitches b JOIN vendor_b.player_links l USING (vendor_player_id)"
        " WHERE game_date = %s ORDER BY b.thrown_at, seq",
        (day,),
    ):
        theirs.setdefault((pk, pitcher), []).append(((session, seq), tuple(values)))
    # 장비마다 구속이 일정하게 높거나 낮다. 경기 전체의 중앙값 차이만큼 맞춘 뒤 비교한다
    offsets = {}
    for pk in {k[0] for k in theirs}:
        a = [v[0] for k, rows in ours.items() if k[0] == pk for _, v in rows if v[0] is not None]
        b = [v[0] for k, rows in theirs.items() if k[0] == pk for _, v in rows]
        offsets[pk] = statistics.median(b) - statistics.median(a) if a and b else 0.0
    out, counts = [], {"linked": 0}
    for (pk, pitcher), rows in theirs.items():
        mine = ours.get((pk, pitcher), [])
        pairs = {j: i for i, j in align([v for _, v in mine], [v for _, v in rows], offsets[pk])} if mine else {}
        for j, (key, _) in enumerate(rows):
            if j in pairs:
                out.append((*key, day, pk, *mine[pairs[j]][0], None))
                counts["linked"] += 1
                continue
            reason = "선수 확인 대기" if pitcher is None else "맞는 투구 없음"
            out.append((*key, day, None, None, None, reason))
            counts[reason] = counts.get(reason, 0) + 1
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO vendor_b.pitch_links VALUES (%s, %s, %s, %s, %s, %s, %s)", out)
    return counts
