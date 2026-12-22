"""테스트용 합성 자료. 선수 이름과 숫자는 모두 지어낸 값이다."""

import os

import openpyxl
import psycopg
import pytest
from psycopg import sql

from kbo_db.config import DATABASE_URL
from kbo_db.kbo import extract, reference

BAT = ["순위", "선수명", "팀명", "AVG", "G", "PA", "AB", "R", "H", "2B", "3B", "HR", "TB", "RBI", "SAC", "SF",
       "BB", "IBB", "HBP", "SO", "GDP", "SLG", "OBP", "OPS", "MH", "RISP", "PH-BA", "P/PA"]  # fmt: skip
PIT = ["순위", "선수명", "팀명", "ERA", "G", "W", "L", "SV", "HLD", "WPCT", "IP", "H", "HR", "BB", "HBP", "SO",
       "R", "ER", "WHIP"]  # fmt: skip
FLD = [
    "순위",
    "선수명",
    "팀명",
    "POS",
    "G",
    "GS",
    "IP",
    "E",
    "PKO",
    "PO",
    "A",
    "DP",
    "FPCT",
    "PB",
    "SB",
    "CS",
    "CS%",
]
RUN = ["순위", "선수명", "팀명", "G", "SBA", "SB", "CS", "SB%", "OOB", "PKO"]


def bat(name, team, g=100, pa=400, ab=350, h=100, d=20, t=2, hr=10):
    tb = h + d + 2 * t + 3 * hr
    avg = f"{h / ab:.3f}" if ab else "-"
    slg = f"{tb / ab:.3f}" if ab else "-"
    bb = pa - ab
    return ["1", name, team, avg, g, pa, ab, 50, h, d, t, hr, tb, 60, 0, 0, bb, 1, 0, 70, 8, slg, "-", "-", 20,
            "0.300", "0.000", "-"]  # fmt: skip


def pit(name, team, g=30, w=5, lo=5, ip="100 1/3", h=90, hr=8, bb=30, r=45, er=40):
    outs = extract_outs(ip)
    return ["1", name, team, f"{er * 27 / outs:.2f}", g, w, lo, 0, 0, "-", ip, h, hr, bb, 3, 80, r, er,
            f"{(h + bb) * 3 / outs:.2f}"]  # fmt: skip


def extract_outs(ip):
    from kbo_db.kbo.standardize import innings_to_outs

    return innings_to_outs(ip)


def fld(name, team, pos="유격수", g=100):
    return ["1", name, team, pos, g, g - 5, "800 2/3", 5, 0, 200, 290, 40, "0.990", 0, 0, 0, "-"]


def run(name, team, g=100, sb=8, cs=2):
    return ["1", name, team, g, sb + cs, sb, cs, f"{sb * 100 / (sb + cs):.1f}", 1, 0]


def as_block(dataset, header, rows, season, team, source):
    return extract.Block(dataset, season, team, source, extract.to_dicts([header, *rows], f"{source}/test[{season}]"))


def write_book(path, sheets):
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for title, rows in sheets.items():
        ws = wb.create_sheet(title)
        for row in rows:
            ws.append(row)
    wb.save(path)


@pytest.fixture
def season_blocks():
    """2010·2011년 두 팀의 작은 리그. (블록, 팀·시즌 순위)"""
    blocks = []
    for season in (2010, 2011):
        for team in ("두산", "LG"):
            n = "가" if team == "두산" else "나"
            hitters = [f"{n}타자{x}" for x in "일이삼"]
            pitcher = f"{n}투수일"
            parts = [
                (
                    "batting",
                    BAT,
                    [bat(p, team) for p in hitters] + [bat(pitcher, team, 30, 0, 0, 0, 0, 0, 0)],
                ),
                ("pitching", PIT, [pit(pitcher, team, h=300, hr=30, bb=150, r=60)]),
                ("fielding", FLD, [fld(p, team) for p in hitters] + [fld(pitcher, team, "투수", 30)]),
                ("baserunning", RUN, [run(p, team) for p in hitters]),
            ]
            blocks += [as_block(d, h, rows, season, team, extract.SOURCES[d][1]) for d, h, rows in parts]
    ranks = [(s, reference.TEAM_ID[t], r, None) for s in (2010, 2011) for r, t in ((1, "두산"), (2, "LG"))]
    return blocks, ranks


@pytest.fixture(scope="session")
def test_db_url():
    """운영 DB와 분리된 테스트 전용 DB. 서버가 없으면 DB 테스트를 건너뛴다."""
    base = os.environ.get("TEST_SERVER_URL", DATABASE_URL)
    name = f"kbo_test_{os.getpid()}"
    try:
        admin = psycopg.connect(base, autocommit=True, connect_timeout=3)
    except psycopg.OperationalError:
        if os.environ.get("CI"):
            raise
        pytest.skip("PostgreSQL에 연결할 수 없음")
    with admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    yield psycopg.conninfo.make_conninfo(base, dbname=name)
    with psycopg.connect(base, autocommit=True) as admin:
        admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.fixture
def conn(test_db_url):
    with psycopg.connect(test_db_url) as c:
        c.execute("DROP SCHEMA IF EXISTS kbo CASCADE")
        c.execute("DROP SCHEMA IF EXISTS ops CASCADE")
        c.execute("DROP SCHEMA IF EXISTS statcast CASCADE")
        c.commit()
        yield c
