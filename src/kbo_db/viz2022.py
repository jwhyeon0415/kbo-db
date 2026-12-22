"""2022년에 plotly로 만든 그래프에서 팀 평균 값만 뽑고, 같은 기준으로 DB에서 다시 계산한 값과 비교한다.

python -m kbo_db.viz2022 extract <html 폴더들이 있는 경로>   # reference/viz2022.csv
python -m kbo_db.viz2022 compare                             # reports/viz2022_compare.md
"""

import csv
import json
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

from kbo_db.config import REPORT_DIR, ROOT, SQL_DIR
from kbo_db.db import connect

CSV = ROOT / "reference" / "viz2022.csv"
FIELDS = ["view", "grp", "team", "season", "rank", "metric", "value"]
METRICS = {"AVG": "avg", "OPS": "ops", "RISP": "risp", "FPCT": "fpct", "SB%": "sb_pct", "SBA": "sba", "rank": "rank"}
ROLES = {"hit": "role_hit", "defence": "role_defence", "run": "role_run"}
# 폴더: (화면, 주전/교체). 선수 단위로 그린 폴더는 넣지 않는다.
FOLDERS = {
    "seson_rank_html": ("season", "main"),
    "season_rank_html2": ("season", "subs"),
    "team_main_html": ("team", "main"),
    "team_subs_html": ("team", "subs"),
    "substitude_role_html": ("role", "subs"),
}
# 이 차이까지는 반올림 자릿수 때문으로 본다
TOLERANCE = {"avg": 0.001, "ops": 0.0015, "risp": 0.001, "fpct": 0.001, "sb_pct": 0.1, "sba": 0, "rank": 0}
LABEL = {
    "avg": "타율",
    "ops": "OPS",
    "risp": "득점권타율",
    "fpct": "수비율",
    "sb_pct": "도루성공률",
    "sba": "도루 시도",
}
LABEL |= {"rank": "순위", "role_hit": "타격 비율", "role_defence": "수비 비율", "role_run": "주루 비율"}


def traces(html: str) -> list[dict]:
    start = html.index("[", html.rindex("Plotly.newPlot("))
    return json.JSONDecoder().raw_decode(html[start:])[0]


def extract(root: Path) -> tuple[list[dict], int]:
    rows, files = [], 0
    for folder, (view, grp) in FOLDERS.items():
        for path in sorted((root / folder).glob("*.html")):
            key = unicodedata.normalize("NFC", path.stem)
            if key.endswith(".png"):
                continue  # 확장자를 잘못 붙여 한 번 더 저장된 파일
            files += 1
            for t in traces(path.read_text()):
                metric = (ROLES if view == "role" else METRICS)[t["name"]]
                for x, y in zip(t["x"], t["y"], strict=True):
                    if y is None:
                        continue
                    place = {"season": int(key), "rank": x} if view == "season" else {"team": key, "season": int(x)}
                    rows.append({"view": view, "grp": grp, "metric": metric, "value": round(y, 4), **place})
    return rows, files


def read() -> list[dict]:
    with CSV.open(newline="") as f:
        return [
            r | {"season": int(r["season"]), "rank": int(r["rank"] or 0) or None, "value": float(r["value"])}
            for r in csv.DictReader(f)
        ]


def recompute(conn) -> dict[tuple, float]:
    """{(구단, 시즌, 주전/교체, 지표): 값}"""
    cur = conn.execute((SQL_DIR / "queries" / "08_starters_vs_bench.sql").read_text())
    names = [c.name for c in cur.description]
    out = {}
    for row in cur:
        r = dict(zip(names, row, strict=True))
        for m in (*METRICS.values(), *ROLES.values()):
            if r[m] is not None:
                out[r["team"], r["season"], r["grp"], m] = float(r[m])
    return out


def pairs(conn) -> list[tuple]:
    """구단 화면과 역할 화면의 값마다 (화면, 구단, 시즌, 주전/교체, 지표, 당시 값, 다시 계산한 값)"""
    now = recompute(conn)
    return [
        (r["view"], r["team"], r["season"], r["grp"], r["metric"], r["value"])
        + (now.get((r["team"], r["season"], r["grp"], r["metric"])),)
        for r in read()
        if r["view"] != "season"
    ]


def public_rows(conn) -> list[tuple]:
    """공개 화면용. 연도 화면은 순위로 팀을 찾아 다시 계산한 값을 붙인다. 공동 순위는 팀이 둘이라 비워 둔다."""
    now = recompute(conn)
    teams = defaultdict(set)
    for (team, season, _, metric), value in now.items():
        if metric == "rank":
            teams[season, value].add(team)
    out = []
    for r in read():
        team = r["team"]
        if r["view"] == "season":
            tied = teams[r["season"], r["rank"]]
            team = next(iter(tied)) if len(tied) == 1 else None
        new = now.get((team, r["season"], r["grp"], r["metric"]))
        out.append((r["view"], r["grp"], team, r["season"], r["rank"], r["metric"], r["value"], new))
    return out


CAUSES = """
WITH ps AS (
    SELECT p.*, f.name AS team FROM kbo.player_seasons p JOIN kbo.teams t USING (team_id)
    JOIN kbo.franchises f USING (franchise_id) WHERE season >= 2002
), ranked AS (
    SELECT ps.team, ps.season, b.games,
           row_number() OVER (PARTITION BY ps.team, ps.season ORDER BY b.games DESC) AS n
    FROM kbo.batting b JOIN ps USING (player_season_id)
)
SELECT '경기 수 동점' AS cause, team, season FROM ranked WHERE n IN (9, 10)
GROUP BY team, season HAVING count(*) = 2 AND min(games) = max(games)
UNION ALL
SELECT '원본 대체', f.name, x.season FROM ops.source_selection x
JOIN kbo.teams t ON t.name = x.team JOIN kbo.franchises f USING (franchise_id)
WHERE x.rejected <> '{}' AND x.run_id = (
    SELECT max(run_id) FROM ops.load_runs WHERE pipeline = 'kbo' AND status = 'success')
UNION ALL
SELECT '같은 팀 동명이인', team, season FROM ps GROUP BY team, season, player_name HAVING count(*) > 1
UNION ALL
-- 2022년 자료만 팀 구분 없이 이름으로 이어 붙였다
SELECT '다른 팀 동명이인', team, season FROM ps
WHERE season = 2022 AND player_name IN (
    SELECT player_name FROM ps WHERE season = 2022 GROUP BY player_name HAVING count(DISTINCT team) > 1)
UNION ALL
SELECT '포지션 경기 수 동점', ps.team, ps.season
FROM (SELECT player_season_id, rank() OVER (PARTITION BY player_season_id ORDER BY games DESC) AS r
      FROM kbo.fielding) x JOIN ps USING (player_season_id)
WHERE r = 1 GROUP BY ps.team, ps.season, player_season_id HAVING count(*) > 1
"""
# 수비 지표에만 영향을 주는 원인
FIELDING_ONLY = {"원본 대체", "포지션 경기 수 동점"}


def is_same(metric: str, old: float, new: float | None) -> bool:
    return new is not None and abs(old - new) <= TOLERANCE.get(metric, 0.0001) + 1e-9


def causes(conn, different: list[tuple]) -> Counter:
    """다른 값마다 그 팀·시즌에 있는 원인 후보 하나. 위에 적은 원인부터 고른다."""
    found = defaultdict(list)
    for cause, team, season in conn.execute(CAUSES).fetchall():
        found[team, season].append(cause)
    out = Counter()
    for _, team, season, _, metric, *_ in different:
        fits = [c for c in found[team, season] if metric in ("fpct", "role_defence") or c not in FIELDING_ONLY]
        out[fits[0] if fits else "원인 모름"] += 1
    return out


def compare(conn) -> str:
    items = [p for p in pairs(conn) if p[4] != "rank" or p[3] == "main"]
    different = [p for p in items if not is_same(*p[4:])]
    lines = [
        "# 2022년 그래프 값과 DB 재계산 비교",
        "",
        "`python -m kbo_db.viz2022 compare`가 만드는 파일이다. 기준은 `sql/queries/08_starters_vs_bench.sql`.",
        "",
        f"구단·시즌별 값 {len(items):,}개 가운데 {len(items) - len(different):,}개가 반올림 범위에서 같다.",
        "",
        "| 지표 | 구분 | 비교 | 일치 | 가장 큰 차이 (당시 → 다시 계산) |",
        "|---|---|---:|---:|---|",
    ]
    groups = defaultdict(list)
    for p in items:
        groups[p[4], p[3]].append(p)
    for (metric, grp), rows in groups.items():
        off = [p for p in rows if not is_same(*p[4:])]
        worst = max(off, key=lambda p: abs(p[5] - p[6]), default=None)
        note = f"{worst[2]} {worst[1]}: {worst[5]:g} → {worst[6]:g}" if worst else "-"
        who = "주전" if grp == "main" else "교체"
        lines.append(f"| {LABEL[metric]} | {who} | {len(rows)} | {len(rows) - len(off)} | {note} |")
    lines += [
        "",
        "## 값이 다른 이유",
        "",
        "다른 값이 나온 팀·시즌에 실제로 있는 조건으로 나눴다. 값 하나하나를 손으로 확인한 것은 아니다.",
        "",
        "| 원인 후보 | 값 |",
        "|---|---:|",
        *(f"| {cause} | {n} |" for cause, n in causes(conn, different).most_common()),
        "",
        "- **경기 수 동점**: 9번째와 10번째 선수의 경기 수가 같아 누가 주전인지 달라진다.",
        "- **같은 팀 동명이인**: 당시에는 이름으로 표를 이어 붙여 같은 이름의 첫 번째 행이 들어갔다.",
        "- **다른 팀 동명이인**: 2022년은 팀 구분 없이 이름으로 이어 붙여 다른 팀 선수의 도루 기록이 들어간 곳이 있다.",
        "- **포지션 경기 수 동점**: 가장 많이 뛴 포지션이 둘이라 어느 수비율을 쓰는지 달라진다.",
        "- **원본 대체**: 당시 쓴 수비 파일이 틀려 있어 이번에는 다른 원본을 썼다.",
    ]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    if sys.argv[1] == "extract":
        found, n = extract(Path(sys.argv[2]))
        CSV.parent.mkdir(exist_ok=True)
        with CSV.open("w", newline="") as f:
            w = csv.DictWriter(f, FIELDS, lineterminator="\n")
            w.writeheader()
            w.writerows(found)
        print(f"그래프 {n}개, 값 {len(found):,}개")
    else:
        with connect() as pg:
            text = compare(pg)
        (REPORT_DIR / "viz2022_compare.md").write_text(text)
        print(text)
