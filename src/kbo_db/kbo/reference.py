"""구단 계보와 시즌 순위. 팀명 표준화의 기준."""

from pathlib import Path

import openpyxl

# franchise_id: 구단 이름(현재 또는 마지막)
FRANCHISES = {
    1: "두산", 2: "LG", 3: "KIA", 4: "삼성", 5: "롯데", 6: "한화", 7: "SSG", 8: "키움", 9: "NC", 10: "KT",
    11: "현대", 12: "쌍방울",
}  # fmt: skip

# (team_id, franchise_id, 팀명, 첫 시즌, 마지막 시즌). 마지막 시즌은 이 자료의 범위(2022)까지.
TEAMS = [
    (1, 1, "OB", 1982, 1998), (2, 1, "두산", 1999, 2022),
    (3, 2, "MBC", 1982, 1989), (4, 2, "LG", 1990, 2022),
    (5, 3, "해태", 1982, 2000), (6, 3, "KIA", 2001, 2022),
    (7, 4, "삼성", 1982, 2022), (8, 5, "롯데", 1982, 2022),
    (9, 6, "빙그레", 1986, 1993), (10, 6, "한화", 1994, 2022),
    (11, 7, "SK", 2000, 2020), (12, 7, "SSG", 2021, 2022),
    (13, 8, "우리", 2008, 2008), (14, 8, "히어로즈", 2009, 2009),
    (15, 8, "넥센", 2010, 2018), (16, 8, "키움", 2019, 2022),
    (17, 9, "NC", 2013, 2022), (18, 10, "KT", 2015, 2022),
    (19, 11, "삼미", 1982, 1985), (20, 11, "청보", 1985, 1987),
    (21, 11, "태평양", 1988, 1995), (22, 11, "현대", 1996, 2007),
    (23, 12, "쌍방울", 1991, 1999),
]  # fmt: skip

TEAM_ID = {name: tid for tid, _, name, _, _ in TEAMS}
FRANCHISE_OF = {name: fid for _, fid, name, _, _ in TEAMS}

# 원본 순위표의 2022년 값은 시즌이 끝나기 전에 직접 입력돼 3·4위가 뒤바뀌어 있다.
# 두 팀의 승패가 같고(80승 62패 2무), 시즌 종료 후 만든 자료에는 키움 3위·KT 4위로 되어 있다.
RANK_CORRECTIONS = {(2022, "키움"): 3, (2022, "KT"): 4}

# 2009년 팀명이 순위표에는 넥센, 기록실에는 히어로즈로 되어 있다. 기록실 표기를 따른다.
RANK_TEAM_ALIASES = {(2009, "넥센"): "히어로즈"}


def team_seasons(raw_dir: Path) -> list[tuple]:
    """(시즌, team_id, 정규시즌 순위, 최종 순위)"""
    final = {}
    rows = list(_sheet(raw_dir / "team_ranking.xlsx"))
    for row in rows[1:]:
        for franchise, rank in zip(rows[0][1:], row[1:], strict=True):
            if rank is not None:
                final[int(row[0]), franchise] = int(rank)
    out = []
    for row in list(_sheet(raw_dir / "before_post_season.xlsx"))[1:]:
        season = int(row[0])
        for rank, name in enumerate(row[1:], 1):
            name = clean_team(name)
            if name in (None, "-"):
                continue
            name = RANK_TEAM_ALIASES.get((season, name), name)
            rank = RANK_CORRECTIONS.get((season, name), rank)
            out.append((season, TEAM_ID[name], rank, final.get((season, FRANCHISES[FRANCHISE_OF[name]]))))
    return out


def clean_team(value) -> str | None:
    return None if value is None else str(value).strip()


def _sheet(path: Path):
    return openpyxl.load_workbook(path, read_only=True, data_only=True).active.iter_rows(values_only=True)
