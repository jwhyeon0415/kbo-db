"""가상 투구를 기존 적재·검사·요약·요청 SQL에 통과시켜 화면 자료를 만든다. 화면의 숫자는 모두 DB 조회 결과다."""

import json
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from psycopg import conninfo, sql
from psycopg.rows import dict_row

from kbo_db.config import DATA_DIR, DATABASE_URL, REPORT_DIR, SQL_DIR
from kbo_db.daily.summary import summarize
from kbo_db.db import connect
from kbo_db.matchup import generate, league
from kbo_db.matchup.pitchers import BULLPEN, OURS, STARTERS, THEIRS, Pitcher
from kbo_db.statcast.load import load

DB_NAME = "kbo_matchup"
ROOT = DATA_DIR / "matchup"
KMH = 1.609344
NAMES = {
    "FF": "포심", "SI": "싱커", "FC": "커터", "SL": "슬라이더", "ST": "스위퍼", "CU": "커브", "CH": "체인지업", "FS": "스플리터",
}  # fmt: skip
SMALL = 30  # 이보다 공이 적은 칸은 비율이 크게 흔들려 흐리게 보여 준다

# 불펜 상태를 나누는 예시 기준. 화면에도 이 값을 그대로 적는다
RULES = {"heavy_row": 2, "heavy_3d": 45, "check_3d": 30}


def status(yesterday: int, three_days: int, in_row: int) -> tuple[str, str]:
    """(상태, 이유). 이유가 여럿이면 모두 적는다."""
    heavy = [f"{in_row}일 연투"] * (in_row >= RULES["heavy_row"]) + [f"3일 합 {three_days}구"] * (
        three_days >= RULES["heavy_3d"]
    )
    if heavy:
        return "많이 던짐", ", ".join(heavy)
    some = [f"어제 {yesterday}구"] * (yesterday > 0) + [f"3일 합 {three_days}구"] * (three_days >= RULES["check_3d"])
    return ("확인", ", ".join(some)) if some else ("여유", "")


def notes(counts: list[dict], arsenal: list[dict], recent: list[dict]) -> list[str]:
    """핵심 3줄. 2스트라이크 이후의 변화, 초구, 그리고 구속 변화(없으면 좌우 타자 차이)"""

    def usage(keep) -> tuple[dict[str, float], int]:
        n = Counter()
        for r in counts:
            if keep(r):
                n[r["pitch_type"]] += r["pitches"]
        total = sum(n.values())
        return {t: 100 * v / total for t, v in n.items()}, total

    out = []
    before, _ = usage(lambda r: r["strikes"] < 2)
    after, n = usage(lambda r: r["strikes"] == 2)
    kind = max(after, key=lambda t: after[t] - before.get(t, 0))
    out.append(f"2스트라이크 이후 {NAMES[kind]} 비율 {before.get(kind, 0):.0f}% → {after[kind]:.0f}% ({n}구)")
    first, n = usage(lambda r: (r["balls"], r["strikes"]) == (0, 0))
    kind = max(first, key=first.get)
    out.append(f"초구는 {NAMES[kind]} {first[kind]:.0f}% ({n}구)")

    speeds = [r["avg_mph"] for r in recent if r["avg_mph"] is not None]
    last, earlier = speeds[:3], speeds[3:]
    change = (sum(last) / 3 - sum(earlier) / len(earlier)) * KMH if len(last) == 3 and earlier else 0
    if abs(change) >= 1.5:
        name = NAMES[recent[0]["pitch_type"]]
        out.append(f"최근 3경기 {name} 구속이 그 전 평균보다 {abs(change):.1f}km/h {'빠름' if change > 0 else '느림'}")
    else:
        side = {s: {r["pitch_type"]: r["usage_pct"] for r in arsenal if r["stand"] == s} for s in "LR"}
        kinds = sorted(set(side["L"]) | set(side["R"]))
        kind = max(kinds, key=lambda t: abs(side["L"].get(t, 0) - side["R"].get(t, 0)))
        out.append(
            f"{NAMES[kind]} 비율은 좌타자에게 {side['L'].get(kind, 0):.0f}%, 우타자에게 {side['R'].get(kind, 0):.0f}%"
        )
    return out


def reset(url: str) -> None:
    """화면 자료용 DB를 새로 만든다. 이 이름의 DB만 지운다."""
    name = str(conninfo.conninfo_to_dict(url)["dbname"])
    if name != DB_NAME:
        raise SystemExit(f"경기 준비 화면용 DB가 아니라 지우지 않음: {name}")
    with connect(conninfo.make_conninfo(url, dbname="postgres"), autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))


def ask(conn, number: str, **args) -> list[dict]:
    query = next((SQL_DIR / "requests").glob(f"{number}_*.sql")).read_text()
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(query, args).fetchall()


def starter_card(conn, pitcher: Pitcher, morning_before: date) -> dict:
    args = {"pitcher": pitcher.pid, "start": generate.OPENING, "end": morning_before}
    counts, arsenal = ask(conn, "01", **args), ask(conn, "04", **args)
    recent, places = ask(conn, "05", **args), ask(conn, "06", **args)
    return {
        "name": pitcher.name, "throws": pitcher.throws, "starts": len(recent), "pitches": sum(r["pitches"] for r in recent),
        "notes": notes(counts, arsenal, recent), "arsenal": arsenal, "counts": counts, "recent": recent, "locations": places,
    }  # fmt: skip


def bullpen_card(conn, team: str, morning_before: date) -> list[dict]:
    """던지지 않은 투수도 명단에 나오게 한다. 많이 던진 순서"""
    totals = {r["pitcher"]: r for r in ask(conn, "02", team=team, end=morning_before)}
    by_day = {(r["pitcher"], r["ago"]): r["pitches"] for r in ask(conn, "07", team=team, end=morning_before)}
    out = []
    for p in BULLPEN:
        if p.team != team:
            continue
        r = totals.get(p.pid, {})
        yesterday, three, row = (r.get(k, 0) for k in ("pitches_last_day", "pitches_3d", "days_in_row"))
        state, reason = status(yesterday, three, row)
        out.append(
            {
                "name": p.name, "throws": p.throws, "days": [by_day.get((p.pid, ago), 0) for ago in range(6, -1, -1)],
                "pitches_3d": three, "pitches_7d": r.get("pitches_7d", 0), "days_in_row": row, "rest_days": r.get("rest_days"),
                "status": state, "reason": reason,
            }
        )  # fmt: skip
    return sorted(out, key=lambda r: (-r["pitches_3d"], -r["pitches_7d"], r["name"]))


def recovered(conn, base: dict, until: date) -> list[dict]:
    """투수를 만들 때 정한 확률로 계산한 구사율과 DB에서 나온 구사율. 상황별 투구 수를 곱해 같은 조건으로 맞춘다."""
    out = []
    for p in STARTERS[:3]:
        rows = ask(conn, "01", pitcher=p.pid, start=generate.OPENING, end=until)
        for label, keep in (("전체", lambda r: True), ("2스트라이크", lambda r: r["strikes"] == 2)):
            got, expected, total = Counter(), Counter(), 0
            for r in filter(keep, rows):
                got[r["pitch_type"]] += r["pitches"]
            for (stand, b, s), n in {
                (r["stand"], r["balls"], r["strikes"]): r["count_pitches"] for r in filter(keep, rows)
            }.items():
                total += n
                for t, share in p.mix(base, stand, b, s).items():
                    expected[t] += n * share
            out += [
                {"name": p.name, "when": label, "pitch_type": t, "pitches": total,
                 "set_pct": round(100 * expected[t] / total, 1), "found_pct": round(100 * got[t] / total, 1)}
                for t in p.arsenal
            ]  # fmt: skip
    return out


def build(url: str | None = None, root: Path = ROOT) -> dict:
    url = url or conninfo.make_conninfo(DATABASE_URL, dbname=DB_NAME)
    base = league.read()
    written = generate.write(root, base)
    reset(url)
    with connect(url) as conn:
        load(conn, root)
        summarize(conn, generate.OPENING, generate.SERIES[-1])
        conn.commit()
        failed = conn.execute("SELECT count(*) FROM ops.quality_results WHERE failed > 0").fetchone()[0]
        checked, loaded, quarantined = conn.execute(
            "SELECT (SELECT count(DISTINCT rule) FROM ops.quality_results), sum(loaded_rows)::int, sum(quarantined)::int"
            " FROM statcast.loaded_days"
        ).fetchone()
        games = []
        played = set(generate.game_days())
        for n, day in enumerate(generate.SERIES, 1):
            before = day - timedelta(days=1)  # 그날 아침에 알 수 있는 것만 쓴다
            games.append(
                {
                    "game": n,
                    "starter": starter_card(conn, generate.starter_on(THEIRS, day), before),
                    "played": [before - timedelta(days=ago) in played for ago in range(6, -1, -1)],
                    "bullpen": {"ours": bullpen_card(conn, OURS, before), "theirs": bullpen_card(conn, THEIRS, before)},
                }
            )
        return {
            "virtual": True, "days": len(played), "written": written, "loaded": loaded, "quarantined": quarantined,
            "rules_checked": checked, "rules_failed": failed, "status_rules": RULES, "small": SMALL,
            "games": games, "recovered": recovered(conn, base, generate.SERIES[0] - timedelta(days=1)),
        }  # fmt: skip


def markdown(r: dict) -> str:
    gap = max(r["recovered"], key=lambda x: abs(x["set_pct"] - x["found_pct"]))
    fade = STARTERS[2].fade
    speeds = [x["avg_mph"] for x in r["games"][2]["starter"]["recent"]]
    found = sum(speeds[: fade[0]]) / fade[0] - sum(speeds[fade[0] :]) / len(speeds[fade[0] :])
    out = [
        "# 경기 준비 화면의 시뮬레이션 데이터 확인", "",
        "`python -m kbo_db.matchup`이 만드는 파일이다. **선수와 경기는 모두 시뮬레이션으로 만든 가상이다.** 이름은 지어낸 것이고 `(SIM)`을 붙였다. 리그 평균만 실제 MLB 2026 정규시즌에서 가져왔다.",
        "", "## 적재와 검사", "",
        f"- 만든 투구 {r['written']:,}개, 적재 {r['loaded']:,}행, 격리 {r['quarantined']}행 (경기일 {r['days']}일)",
        f"- 품질 규칙 {r['rules_checked']}개 가운데 걸린 규칙 {r['rules_failed']}개",
        "", "## 넣은 성향이 결과에 나오는지", "",
        "투수를 만들 때 정한 확률로 계산한 구사율과, 적재한 뒤 요청 SQL로 구한 구사율이다. 차이는 공을 하나씩 뽑으면서 생기는 우연이다.", "",
        "| 투수 | 상황 | 투구 수 | 구종 | 정한 값 | 나온 값 |", "|---|---|---:|---|---:|---:|",
        *(f"| {x['name']} | {x['when']} | {x['pitches']:,} | {NAMES[x['pitch_type']]} | {x['set_pct']:.1f}% | {x['found_pct']:.1f}% |" for x in r["recovered"]),
        "", f"- 가장 큰 차이는 {abs(gap['set_pct'] - gap['found_pct']):.1f}%p ({gap['name']}, {gap['when']}, {NAMES[gap['pitch_type']]})",
        f"- {STARTERS[2].name}: 마지막 {fade[0]}경기의 구속을 {abs(fade[1]) * KMH:.1f}km/h 낮춰 만들었고, 결과에서는 {abs(found) * KMH:.1f}km/h 낮게 나왔다",
        "", "이 확인은 계산 과정이 맞는지 보는 것이다. 실제 선수나 실제 경기를 설명하지 않는다.", "",
    ]  # fmt: skip
    return "\n".join(out)


def write(result: dict, directory: Path = REPORT_DIR) -> None:
    (directory / "matchup.json").write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n")
    (directory / "matchup.md").write_text(markdown(result))
