"""엑셀 원본을 읽어 (자료 종류, 시즌, 팀) 단위 블록으로 만들고, 겹치는 원본 중 하나를 고른다."""

import re
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import openpyxl

from kbo_db.kbo.reference import FRANCHISE_OF, clean_team

# 앞에 있을수록 우선한다. 재수집본을 기본으로 쓰고, 2022년은 시즌 종료 후 자료를 먼저 쓴다.
SOURCES = {
    "batting": ["2022", "by_team1", "hitter_record", "hitter_record2"],
    "pitching": ["2022", "pit_by_team1", "pitcher_record", "pitcher_record2"],
    "fielding": ["2022", "def_by_team1", "defence_record", "defence_record2"],
    "baserunning": ["2022", "run_by_team1", "run_record", "run_record2"],
}
FINAL_2022 = {
    "batting": ["hitter1", "hitter2"],
    "pitching": ["pitcher"],
    "fielding": ["defence"],
    "baserunning": ["run"],
}
PAGE_DUPLICATE_MIN = 5  # 같은 행이 이만큼 반복되면 같은 쪽을 두 번 저장한 것으로 본다
TRUNCATED_RATIO = 0.8  # 다른 원본의 고유 행 수 대비 이 비율보다 적으면 덜 받은 것으로 본다


@dataclass
class Block:
    """원본 한 곳의 한 팀·한 시즌."""

    dataset: str
    season: int
    team: str
    source: str
    rows: list[dict] = field(default_factory=list)
    foreign: int = 0  # 다른 구단 선수가 들어 있는 행 수

    def distinct(self) -> int:
        return len({_key(r) for r in self.rows})


def _key(row: dict) -> tuple:
    return tuple(str(v) for k, v in row.items() if k not in ("순위", "_source"))


def read_workbook(path: Path) -> dict[str, list[tuple]]:
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        return {ws.title: list(ws.iter_rows(values_only=True)) for ws in wb}
    finally:
        wb.close()


def to_dicts(rows: list[tuple], source: str) -> list[dict]:
    """머리 행을 키로 하는 dict 목록. 같은 이름의 열이 또 나오면 먼저 나온 열을 쓴다."""
    if not rows:
        return []
    header = rows[0]
    out = []
    for i, values in enumerate(rows[1:], 2):
        row = {}
        for name, value in zip(header, values, strict=True):
            if name is not None:
                row.setdefault(name, value)
        row["_source"] = f"{source}#{i}"
        out.append(row)
    return out


def _paths(raw_dir: Path, dataset: str, source: str) -> list[Path]:
    if source == "2022":
        return [raw_dir / "2022" / f"{n}.xlsx" for n in FINAL_2022[dataset]]
    return sorted(p for p in (raw_dir / source).glob("*.xlsx") if "_details" not in p.name)


def blocks_from(dataset: str, source: str, books: dict[Path, dict]) -> list[Block]:
    if source == "2022":
        return _blocks_2022(dataset, books)
    out = []
    for path, sheets in books.items():
        by_team_file = "by_team" in source  # 파일 = 구단, 시트 = 연도 (나머지는 파일 = 연도, 시트 = 팀)
        for sheet, raw in sheets.items():
            rows = to_dicts(raw, f"{source}/{path.name}[{sheet.strip()}]")
            if not rows:
                continue
            season = int(sheet if by_team_file else path.stem)
            owner = re.sub(r"_fin$", "", path.stem) if by_team_file else sheet.strip()
            names = Counter(clean_team(r["팀명"]) for r in rows)
            foreign = sum(n for t, n in names.items() if FRANCHISE_OF.get(t) != FRANCHISE_OF[owner])
            # 구단 파일에는 옛 팀명이 들어 있으므로 팀은 행의 팀명으로 정한다
            team = owner if foreign else names.most_common(1)[0][0]
            out.append(Block(dataset, season, team, source, rows, foreign))
    return out


def _blocks_2022(dataset: str, books: dict[Path, dict]) -> list[Block]:
    parts = [to_dicts(s["Sheet1"], f"2022/{p.name}") for p, s in books.items()]
    merged = parts[0]
    for extra in parts[1:]:  # 타자 기록은 두 쪽으로 나뉘어 있다. 순서만 믿지 않고 이름까지 맞춰 붙인다.
        for a, b in zip(merged, extra, strict=True):
            if (a["선수명"], a["팀명"], a["순위"]) != (b["선수명"], b["팀명"], b["순위"]):
                raise ValueError(f"두 쪽의 선수가 다름: {a['_source']} / {b['_source']}")
            a.update({k: v for k, v in b.items() if k not in a})
    teams = defaultdict(list)
    for row in merged:
        teams[clean_team(row["팀명"])].append(row)
    return [Block(dataset, 2022, t, "2022", rows) for t, rows in teams.items()]


def problem(block: Block, most: int) -> str | None:
    """이 블록을 쓰면 안 되는 이유. 문제가 없으면 None."""
    if block.foreign:
        return f"다른 구단 선수 {block.foreign}행"
    repeated = len(block.rows) - block.distinct()
    if repeated >= PAGE_DUPLICATE_MIN:
        return f"같은 쪽 중복 {repeated}행"
    if block.distinct() < most * TRUNCATED_RATIO:
        return f"행 부족 ({block.distinct()}/{most})"
    return None


def select(blocks: list[Block], team_seasons: set[tuple[int, str]], first_season: dict[str, int]):
    """(선택한 블록, 선택 기록). 우선순위대로 보면서 문제가 없는 첫 원본을 고른다."""
    grouped = defaultdict(dict)
    for b in blocks:
        grouped[b.dataset, b.season, b.team][b.source] = b
    chosen, log = [], []
    for dataset, priority in SOURCES.items():
        for season, team in sorted(team_seasons):
            if season < first_season[dataset]:
                continue
            found = grouped.get((dataset, season, team), {})
            most = max((b.distinct() for b in found.values() if not b.foreign), default=0)
            rejected, pick = {}, None
            for source in priority:
                if source == "2022" and season != 2022:
                    continue
                reason = problem(found[source], most) if source in found else "자료 없음"
                if reason is None:
                    pick = found[source]
                    break
                rejected[source] = reason
            if pick is None:
                raise ValueError(f"쓸 수 있는 원본이 없음: {dataset} {season} {team} {rejected}")
            chosen.append(pick)
            log.append((dataset, season, team, pick.source, rejected))
    return chosen, log


FIRST_SEASON = {"batting": 1982, "pitching": 1982, "fielding": 2001, "baserunning": 2001}


def read_all(raw_dir: Path, workers: int = 6) -> list[Block]:
    jobs = [(d, s, p) for d, ss in SOURCES.items() for s in ss for p in _paths(raw_dir, d, s)]
    with ProcessPoolExecutor(workers) as pool:
        books = list(pool.map(read_workbook, [p for _, _, p in jobs], chunksize=8))
    grouped = defaultdict(dict)
    for (dataset, source, path), book in zip(jobs, books, strict=True):
        grouped[dataset, source][path] = book
    return [b for (dataset, source), bs in grouped.items() for b in blocks_from(dataset, source, bs)]
