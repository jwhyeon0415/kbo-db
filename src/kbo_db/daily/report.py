"""시나리오 실행 결과를 DB에서 읽어 운영 기록과 연결 정확도 리포트를 만든다. 손으로 적는 숫자는 없다."""

import json
from datetime import timedelta
from pathlib import Path

from kbo_db.config import DATABASE_URL, REPORT_DIR
from kbo_db.daily.clock import HOME
from kbo_db.daily.incidents import KINDS
from kbo_db.db import connect

# 일으킨 문제 → 기록돼야 하는 장애. busy는 재시도로 넘어가므로 장애로 남지 않아야 한다
EXPECTED = {k: k for k in ("late", "renamed", "duplicate", "partial", "unit", "correction")} | {"crash": "interrupted"}
LABELS = {
    "collect_a": "A 수집", "load_a": "A 적재", "check_a": "A 검사", "collect_b": "B 수집", "load_b": "B 적재",
    "check_b": "B 검사", "link_b": "B 연결", "summarize": "요약", "report": "리포트",
}  # fmt: skip


def link_accuracy(conn, truth_dir: Path) -> dict:
    """정답과 비교한 선수·투구 연결 정확도. 정답은 여기서만 읽는다."""
    truth = {}
    for path in sorted(truth_dir.glob("*.jsonl")):
        for line in path.read_text().splitlines():
            t = json.loads(line)
            truth[(t["session"], t["seq"])] = (tuple(t["pitch"]) if t["pitch"] else None, t["pitcher"])
    rows = conn.execute(
        "SELECT b.session, b.seq, b.vendor_player_id, p.status, p.mlbam_id, l.game_pk, l.at_bat_number, l.pitch_number"
        " FROM vendor_b.pitches b JOIN vendor_b.player_links p USING (vendor_player_id)"
        " JOIN vendor_b.pitch_links l USING (session, seq)"
    ).fetchall()
    players, pitches = {}, {"total": 0, "linked": 0, "correct": 0, "waiting": 0, "missed": 0, "warmup_linked": 0}
    pitches["warmups"] = 0
    for session, seq, vendor_id, status, mlbam_id, *key in rows:
        answer, pitcher = truth[(session, seq)]
        players[vendor_id] = (status, mlbam_id == pitcher)
        linked = key[0] is not None
        if answer is None:
            pitches["warmups"] += 1
            pitches["warmup_linked"] += linked
        else:
            pitches["total"] += 1
            pitches["missed"] += not linked and status != "review"
            pitches["waiting"] += not linked and status == "review"
        pitches["linked"] += linked
        pitches["correct"] += linked and tuple(key) == answer
    auto = [ok for status, ok in players.values() if status == "auto"]
    return {
        "players": {"total": len(players), "auto": len(auto), "correct": sum(auto), "review": len(players) - len(auto)},
        "pitches": pitches,
        "methods": dict(
            conn.execute(
                "SELECT method, count(*)::int FROM vendor_b.player_links GROUP BY 1 ORDER BY 2 DESC"
            ).fetchall()
        ),
    }


def same_as_original(conn, start, end) -> dict | None:
    """기본 DB에 한 번에 적재해 둔 같은 기간의 투구와 행 수·내용 해시가 같은지"""
    query = (
        "SELECT count(*), COALESCE(sum(hashtextextended(p::text, 0)), 0)::text FROM statcast.pitches p"
        " WHERE game_date BETWEEN %s AND %s"
    )
    try:
        with connect(DATABASE_URL, connect_timeout=3) as original:
            expected = original.execute(query, (start, end)).fetchone()
    except Exception:
        return None  # 기본 DB가 없는 컴퓨터에서는 비교하지 않는다
    if not expected[0]:
        return None
    got = conn.execute(query, (start, end)).fetchone()
    return {"rows": got[0], "original_rows": expected[0], "same": got == expected}


def build(url: str, mode: str, plan: dict, root: Path) -> dict:
    start, end = plan["days"]
    with connect(url) as conn:

        def rows(query, *args) -> list[dict]:
            cur = conn.execute(query, args)
            names = [c.name for c in cur.description]
            return [dict(zip(names, r, strict=True)) for r in cur]

        days = rows(
            "SELECT game_date, status, complete, runs, clock_finished_at FROM ops.daily_runs ORDER BY game_date"
        )
        steps = rows(
            "SELECT s.game_date, s.step, s.position, s.status, s.attempts, s.seconds, s.result FROM ops.step_runs s"
            " ORDER BY s.game_date, s.position"
        )
        attempts = rows("SELECT game_date, step, status, clock_at, error FROM ops.step_attempts ORDER BY attempt_id")
        incidents = rows(
            "SELECT game_date, kind, detected_by, detail, impact, action, clock_detected_at, clock_resolved_at"
            " FROM ops.incidents ORDER BY game_date, incident_id"
        )
        metrics = rows("SELECT * FROM ops.daily_metrics ORDER BY game_date, source, metric")
        found = {(i["game_date"], i["kind"]) for i in incidents}
        planned = {(d, EXPECTED[k]) for d, k in plan["faults"].items() if k in EXPECTED}
        missing_days = [
            str(d)
            for d in (start + timedelta(days=i) for i in range((end - start).days + 1))
            if d not in {r["game_date"] for r in days if r["status"] == "success"}
        ]
        seconds = conn.execute(
            "SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY s), max(s) FROM"
            " (SELECT sum(seconds)::float8 AS s FROM ops.step_runs GROUP BY game_date) x"
        ).fetchone()
        summary = {
            "days": len(days),
            "unfinished_days": missing_days,
            "pitches": conn.execute(
                "SELECT count(*) FROM statcast.pitches WHERE game_date BETWEEN %s AND %s", (start, end)
            ).fetchone()[0],
            "faults": len(planned),
            "detected": len(planned & found),
            "undetected": sorted(f"{d} {k}" for d, k in planned - found),
            "false_alarms": sorted(f"{d} {k}" for d, k in found - planned),
            "open_incidents": sum(i["clock_resolved_at"] is None for i in incidents),
            "corrected_pitches": conn.execute("SELECT count(*) FROM ops.corrections").fetchone()[0],
            "quarantined": conn.execute("SELECT count(*) FROM ops.quarantine").fetchone()[0],
            "seconds_per_day_median": round(seconds[0], 2),
            "seconds_per_day_max": round(seconds[1], 2),
            "same_as_original": same_as_original(conn, start, end),
        }
        return {
            "mode": mode, "start": start, "end": end, "summary": summary, "days": days, "steps": steps,
            "attempts": attempts, "incidents": incidents, "metrics": metrics,
            "accuracy": link_accuracy(conn, root / "vendor" / "truth"),
        }  # fmt: skip


def when(t) -> str:
    return t.astimezone(HOME).strftime("%m-%d %H:%M") if t else "해결 안 됨"


def percent(a: int, b: int) -> str:
    return f"{100 * a / b:.2f}%" if b else "-"


def markdown(r: dict) -> str:
    s, acc = r["summary"], r["accuracy"]
    command = "demo" if r["mode"] == "demo" else "season"
    same = s["same_as_original"]
    out = [
        f"# 운영 시나리오 실행 기록: {r['start']} ~ {r['end']}",
        "",
        f"`python -m kbo_db.daily {command}`가 만드는 파일이다. 지난 실제 경기 데이터를 **가상 일정으로 다시 흘려보낸** 기록이며,"
        " 실제 시즌에 운영한 기록이 아니다. 업체 B는 합성 데이터다. 시각은 가상 시계의 시애틀 현지 시각이다.",
        "",
        "## 결과",
        "",
        "| 항목 | 값 |",
        "|---|---:|",
        f"| 처리한 날짜 | {s['days']}일 (끝나지 않은 날짜 {len(s['unfinished_days'])}) |",
        f"| 투구 | {s['pitches']:,}행 (격리 {s['quarantined']}) |",
        f"| 일부러 일으킨 장애 → 기록된 장애 | {s['faults']} → {s['detected']} |",
        f"| 계획에 없던 경보 | {len(s['false_alarms'])} |",
        f"| 실행기 강제 종료 뒤 다시 켠 횟수 | {r['restarts']} |",
        f"| 하루 처리 시간 (실제 시간) | 중앙값 {s['seconds_per_day_median']}초, 최대 {s['seconds_per_day_max']}초 |",
    ]
    if same:
        verdict = "행 수와 내용 해시가 같음" if same["same"] else "**다름**"
        out.append(f"| 한 번에 적재한 기본 DB와 비교 | {verdict} ({same['rows']:,} / {same['original_rows']:,}행) |")
    if b := r.get("restore"):
        out.append(
            f"| 백업·복구 확인 | 백업 {b['dump_seconds']}초({b['bytes'] / 1e6:.0f}MB), 복구 {b['restore_seconds']}초,"
            f" 표 {b['tables']}개 {b['rows']:,}행 가운데 다른 표 {len(b['different'])}개 |"
        )
    for title, key in (("감지하지 못한 장애", "undetected"), ("계획에 없던 경보", "false_alarms")):
        if s[key]:
            out += ["", f"{title}: " + ", ".join(s[key])]
    names = list(dict.fromkeys(x["step"] for x in r["steps"]))
    by = {(x["game_date"], x["step"]): x for x in r["steps"]}
    if r["mode"] == "demo":
        out += [
            "",
            "## 날짜별 단계",
            "",
            "숫자는 실행한 횟수다. `-`는 우리 팀 경기가 없어 건너뛴 단계다.",
            "",
            "| 경기일 | " + " | ".join(LABELS[n] for n in names) + " | 끝난 시각 |",
            "|---|" + "---:|" * (len(names) + 1),
        ]
        for d in r["days"]:
            cells = [
                "-" if by[d["game_date"], n]["status"] == "skipped" else str(by[d["game_date"], n]["attempts"])
                for n in names
            ]
            out.append(f"| {d['game_date']} | " + " | ".join(cells) + f" | {when(d['clock_finished_at'])} |")
    out += ["", "## 장애 기록", ""]
    if r["mode"] == "demo":
        for i in r["incidents"]:
            name, prevention = KINDS[i["kind"]]
            out += [
                f"### {i['game_date']} {name}", "",
                f"- **발생:** {i['detail']}",
                f"- **감지:** {when(i['clock_detected_at'])} · {i['detected_by']}",
                f"- **영향:** {i['impact']}",
                f"- **조치:** {when(i['clock_resolved_at'])} · {i['action'] or '-'}",
                f"- **재발 방지:** {prevention}", "",
            ]  # fmt: skip
    else:
        out += ["| 종류 | 건수 | 감지부터 해결까지 (가상 시간, 중앙값) |", "|---|---:|---:|"]
        for kind in dict.fromkeys(i["kind"] for i in r["incidents"]):
            took = sorted(
                (i["clock_resolved_at"] - i["clock_detected_at"]).total_seconds() / 3600
                for i in r["incidents"]
                if i["kind"] == kind and i["clock_resolved_at"]
            )
            middle = f"{took[len(took) // 2]:.0f}시간" if took else "-"
            out.append(f"| {KINDS[kind][0]} | {sum(i['kind'] == kind for i in r['incidents'])} | {middle} |")
        out.append("")
    p, q = acc["players"], acc["pitches"]
    out += [
        "## 업체 B 연결 정확도",
        "",
        "합성 데이터라 정답을 안다. 정답은 이 표를 만들 때만 쓰고 연결 과정에는 쓰지 않는다."
        " 오차와 누락을 직접 정해 만든 자료이므로 실제 장비에서의 정확도로 볼 수 없다.",
        "",
        "| | 전체 | 연결함 | 그중 맞음 | 연결하지 않음 |",
        "|---|---:|---:|---:|---|",
        f"| 선수 | {p['total']} | {p['auto']} | {p['correct']} ({percent(p['correct'], p['auto'])}) | 확인 대기 {p['review']} |",
        f"| 투구 | {q['total']:,} | {q['linked']:,} | {q['correct']:,} ({percent(q['correct'], q['linked'])}) |"
        f" 선수 확인 대기 {q['waiting']:,}, 짝을 못 찾음 {q['missed']:,} |",
        "",
        f"섞여 들어온 연습 투구 {q['warmups']:,}개 가운데 {q['warmup_linked']:,}개가 경기 투구로 잘못 이어졌다.",
        "",
        "| 선수를 이은 방법 또는 잇지 않은 이유 | 선수 |",
        "|---|---:|",
        *[f"| {m} | {n} |" for m, n in acc["methods"].items()],
    ]
    return "\n".join(out) + "\n"


def write(result: dict, directory: Path = REPORT_DIR) -> None:
    directory.mkdir(exist_ok=True)
    (directory / f"scenario_{result['mode']}.md").write_text(markdown(result))
    # 공개 화면이 읽는 값. 선수 이름과 번호가 없는 항목만 고른다
    keep = {k: result[k] for k in ("mode", "start", "end", "summary", "days", "incidents", "metrics", "accuracy")}
    keep |= {k: result.get(k) for k in ("restarts", "restore")}
    keep["steps"] = [{k: v for k, v in s.items() if k != "result"} for s in result["steps"]]
    if result["mode"] != "demo":  # 화면에는 시즌 합계만 쓴다. 187일치 단계와 지표는 DB에 있다
        for k in ("steps", "metrics", "days"):
            del keep[k]
    (directory / f"scenario_{result['mode']}.json").write_text(json.dumps(keep, ensure_ascii=False, default=str) + "\n")
