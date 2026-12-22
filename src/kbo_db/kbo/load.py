"""KBO 원본 → 선택 → 표준화 → 품질 검사 → 선수 식별 → PostgreSQL.

python -m kbo_db.kbo.load
"""

import json
from collections import Counter, defaultdict
from pathlib import Path

from psycopg.types.json import Jsonb

from kbo_db.config import RAW_DIR, REPORT_DIR
from kbo_db.db import apply_schema, connect, load_run, sync
from kbo_db.kbo import extract, identity, quality, reference
from kbo_db.kbo.standardize import COLUMNS, standardize

DATASETS = list(COLUMNS)


def load(conn, blocks: list[extract.Block], team_seasons: list[tuple]) -> dict:
    """블록을 DB에 반영하고 결과 요약을 돌려준다. 기록 표 변경은 모두 한 트랜잭션이다."""
    apply_schema(conn)
    team_name = {tid: name for tid, _, name, _, _ in reference.TEAMS}
    known = {(season, team_name[tid]) for season, tid, _, _ in team_seasons}
    with load_run(conn, "kbo") as (run_id, changes):
        chosen, selection = extract.select(blocks, known, extract.FIRST_SEASON)

        data, results, rejected = {}, [], []
        for dataset in DATASETS:
            rows = [standardize(dataset, b.season, r) for b in chosen if b.dataset == dataset for r in b.rows]
            good, bad, stats = quality.check_rows(dataset, rows)
            data[dataset] = good
            results += [(dataset, *s) for s in stats]
            rejected += [(dataset, row, rules) for row, rules in bad]
        totals = quality.league_totals(data["batting"], data["pitching"])
        per_rule = defaultdict(list)
        for rule, season, left, right in totals:
            per_rule[rule].append((season, left - right))
        results += [("league", r, "warn", len(v), sum(d != 0 for _, d in v)) for r, v in per_rule.items()]

        n_rows = {d: len(rows) for d, rows in data.items()}
        unresolved = identity.assign_homonyms(data)
        rejected += [(dataset, row, [why]) for dataset, row, why in unresolved]
        lost = Counter(d for d, _, _ in unresolved)
        results += [(d, "동명이인 구분", "error", n_rows[d], lost[d]) for d in DATASETS]

        player_seasons = identity.build_player_seasons(data, reference.FRANCHISE_OF)
        players = identity.link(player_seasons)

        _write(conn, changes, data, player_seasons, players, team_seasons)
        _write_ops(conn, run_id, results, rejected, selection)
    return {
        "run_id": run_id, "changes": changes, "results": results, "rejected": rejected, "selection": selection,
        "totals": totals, "players": players,
    }  # fmt: skip


def _write(conn, changes, data, player_seasons, players, team_seasons) -> None:
    changes["franchises"] = sync(conn, "kbo.franchises", ["franchise_id"], ["name"], reference.FRANCHISES.items())
    changes["teams"] = sync(
        conn,
        "kbo.teams",
        ["team_id"],
        ["franchise_id", "name", "first_season", "last_season"],
        reference.TEAMS,
    )
    changes["team_seasons"] = sync(
        conn, "kbo.team_seasons", ["season", "team_id"], ["regular_rank", "final_rank"], team_seasons
    )
    # 선수 추정 규칙이 바뀌면 사라지는 선수가 있을 수 있다. 참조하는 행을 먼저 정리해야 해서 새 선수를 넣고,
    # 선수·시즌을 맞춘 다음, 아무도 참조하지 않는 선수를 지운다.
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO kbo.players (name, name_seq, identity_status) SELECT %s, %s, %s"
            " WHERE NOT EXISTS (SELECT 1 FROM kbo.players WHERE name = %s AND name_seq = %s)",
            [(n, s, st, n, s) for (n, s), st in players.items()],
        )
        new_players = cur.rowcount
        cur.executemany(
            "UPDATE kbo.players SET identity_status = %s WHERE name = %s AND name_seq = %s AND identity_status <> %s",
            [(st, n, s, st) for (n, s), st in players.items()],
        )
        updated = cur.rowcount
    player_id = {(n, s): i for i, n, s in conn.execute("SELECT player_id, name, name_seq FROM kbo.players")}
    changes["player_seasons"] = sync(
        conn, "kbo.player_seasons", ["season", "team_id", "player_name", "homonym_no"], ["player_id"],
        [(p.season, reference.TEAM_ID[p.team], p.name, p.homonym_no, player_id[p.name, p.name_seq])
         for p in player_seasons],
    )  # fmt: skip
    gone = conn.execute(
        "DELETE FROM kbo.players p WHERE NOT EXISTS (SELECT 1 FROM kbo.player_seasons s WHERE s.player_id = p.player_id)"
    ).rowcount
    changes["players"] = {
        "inserted": new_players, "updated": updated, "deleted": gone, "total": len(player_id) - gone,
    }  # fmt: skip

    ps_id = {
        tuple(k): i
        for i, *k in conn.execute(
            "SELECT player_season_id, season, team_id, player_name, homonym_no FROM kbo.player_seasons"
        )
    }
    for dataset in DATASETS:
        key = ["player_season_id"] + (["position"] if dataset == "fielding" else [])
        columns = [c for c in COLUMNS[dataset].values() if c not in key]
        rows = [
            (
                ps_id[r["season"], reference.TEAM_ID[r["team"]], r["player_name"], r["homonym_no"]],
                *(r[c] for c in key[1:]),
                *(r[c] for c in columns),
            )
            for r in data[dataset]
        ]
        changes[dataset] = sync(conn, f"kbo.{dataset}", key, columns, rows)


def _write_ops(conn, run_id, results, rejected, selection) -> None:
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO ops.quality_results (run_id, dataset, rule, severity, checked, failed)"
            " VALUES (%s, %s, %s, %s, %s, %s)",
            [(run_id, *r) for r in results],
        )
        cur.executemany(
            "INSERT INTO ops.quarantine (run_id, dataset, rules, source, payload) VALUES (%s, %s, %s, %s, %s)",
            [(run_id, d, rules, row["_source"], Jsonb(_jsonable(row))) for d, row, rules in rejected],
        )
        cur.executemany(
            "INSERT INTO ops.source_selection (run_id, dataset, season, team, chosen, rejected)"
            " VALUES (%s, %s, %s, %s, %s, %s)",
            [(run_id, *s[:4], Jsonb(s[4])) for s in selection],
        )


def _jsonable(row: dict) -> dict:
    return {k: v if isinstance(v, int | str | list | None) else str(v) for k, v in row.items() if k != "_source"}


def report(summary: dict) -> str:
    """공개용 품질 리포트. 선수 이름과 선수별 값은 넣지 않는다."""
    out = ["# KBO 데이터 품질 리포트", "", "`python -m kbo_db.kbo.load`가 만드는 파일이다.", ""]
    out += ["## 적재 결과", "", "| 표 | 행 수 |", "|---|---:|"]
    out += [f"| {t} | {c['total']:,} |" for t, c in summary["changes"].items()]
    review = sum(s == "review" for s in summary["players"].values())
    out += [
        "",
        f"선수 {len(summary['players']):,}명 중 {review:,}명은 동명이인 등으로 확인이 필요해 `review`로 표시했다.",
    ]
    out += ["", "## 규칙별 결과", "", "| 자료 | 규칙 | 심각도 | 검사 | 실패 |", "|---|---|---|---:|---:|"]
    out += [f"| {d} | {r} | {sev} | {n:,} | {f:,} |" for d, r, sev, n, f in summary["results"]]
    out += ["", "error에 걸린 행은 적재하지 않고 `ops.quarantine`에 원본 위치와 이유를 남긴다.", ""]
    out += ["## 격리한 행", "", "| 자료 | 이유 | 행 수 |", "|---|---|---:|"]
    reasons = Counter((d, ", ".join(rules)) for d, _, rules in summary["rejected"])
    out += [f"| {d} | {why} | {n} |" for (d, why), n in sorted(reasons.items())] or ["| - | 없음 | 0 |"]
    out += ["", "## 리그 합계가 맞지 않는 시즌", "", "| 규칙 | 시즌 | 차이 |", "|---|---|---:|"]
    out += [f"| {r} | {s} | {a - b:+d} |" for r, s, a, b in summary["totals"] if a != b]
    out += [
        "",
        "## 기본 원본 대신 다른 원본을 쓴 곳",
        "",
        "| 자료 | 시즌 | 팀 | 쓴 원본 | 제외한 원본과 이유 |",
    ]
    out += ["|---|---|---|---|---|"]
    for dataset, season, team, chosen, rejected in summary["selection"]:
        if rejected:
            why = "; ".join(f"{s}: {r}" for s, r in rejected.items())
            out.append(f"| {dataset} | {season} | {team} | {chosen} | {why} |")
    return "\n".join(out) + "\n"


def main(raw_dir: Path = RAW_DIR) -> None:
    blocks = extract.read_all(raw_dir)
    with connect() as conn:
        summary = load(conn, blocks, reference.team_seasons(raw_dir))
    REPORT_DIR.mkdir(exist_ok=True)
    (REPORT_DIR / "kbo_quality.md").write_text(report(summary))
    print(json.dumps(summary["changes"], ensure_ascii=False, indent=1))
    print("격리", len(summary["rejected"]), "행")


if __name__ == "__main__":
    main()
