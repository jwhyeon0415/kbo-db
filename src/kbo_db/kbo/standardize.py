"""원본 열 이름과 값을 DB의 열 이름과 타입으로 바꾼다."""

import re
from decimal import Decimal, InvalidOperation

from kbo_db.kbo.reference import clean_team

COLUMNS = {
    "batting": {
        "G": "games", "PA": "pa", "AB": "ab", "R": "runs", "H": "hits", "2B": "doubles", "3B": "triples", "HR": "hr",
        "RBI": "rbi", "SAC": "sac", "SF": "sf", "BB": "bb", "IBB": "ibb", "HBP": "hbp", "SO": "so", "GDP": "gdp",
        "SB": "sb", "CS": "cs", "MH": "multi_hit_games", "RISP": "risp_avg", "PH-BA": "pinch_hit_avg",
    },
    "pitching": {
        "G": "games", "W": "wins", "L": "losses", "SV": "saves", "HLD": "holds", "IP": "outs", "H": "hits",
        "HR": "hr", "BB": "bb", "HBP": "hbp", "SO": "so", "R": "runs", "ER": "er", "TBF": "tbf", "CG": "cg",
        "SHO": "sho", "QS": "qs", "BSV": "bsv", "NP": "np", "WP": "wp", "BK": "bk",
    },
    "fielding": {
        "POS": "position", "G": "games", "GS": "starts", "IP": "outs", "E": "errors", "PKO": "pickoffs",
        "PO": "putouts", "A": "assists", "DP": "double_plays", "PB": "passed_balls", "SB": "sb_allowed",
        "CS": "cs_caught",
    },
    "baserunning": {"G": "games", "SB": "sb", "CS": "cs", "OOB": "outs_on_base", "PKO": "pickoffs"},
}  # fmt: skip

# DB에 넣지 않고 품질 검사에만 쓰는 원본의 계산값
CHECK_COLUMNS = {
    "batting": {"AVG": "src_avg", "SLG": "src_slg", "TB": "src_tb"},
    "pitching": {"ERA": "src_era", "WHIP": "src_whip"},
    "fielding": {"FPCT": "src_fpct"},
    "baserunning": {"SBA": "src_sba", "SB%": "src_sb_pct"},
}

DECIMALS = {"risp_avg", "pinch_hit_avg"}
INNINGS = re.compile(r"(?:(\d+)(?:\.0)?)?\s*(?:([12])/3)?")


class ParseError(ValueError):
    pass


def is_blank(value) -> bool:
    return value is None or str(value).strip() in ("", "-")


def to_int(value) -> int | None:
    if is_blank(value):
        return None
    try:
        number = Decimal(str(value).strip().replace(",", ""))
    except InvalidOperation as e:
        raise ParseError(f"숫자가 아님: {value!r}") from e
    if number != number.to_integral_value():
        raise ParseError(f"정수가 아님: {value!r}")
    return int(number)


def to_decimal(value) -> Decimal | None:
    if is_blank(value):
        return None
    try:
        return Decimal(str(value).strip())
    except InvalidOperation as e:
        raise ParseError(f"숫자가 아님: {value!r}") from e


def innings_to_outs(value) -> int | None:
    """'232 1/3' → 697. 이닝을 소수로 두면 1/3이 0.333…이 되어 합계가 어긋난다."""
    if is_blank(value):
        return None
    text = str(value).strip()
    m = INNINGS.fullmatch(text)
    if not m or not any(m.groups()):
        raise ParseError(f"이닝 형식이 아님: {value!r}")
    return int(m[1] or 0) * 3 + int(m[2] or 0)


def standardize(dataset: str, season: int, raw: dict) -> dict:
    """표준 열 이름의 행. 바꾸지 못한 값은 `_errors`에 이유를 남긴다."""
    row = {
        "season": season,
        "team": clean_team(raw.get("팀명")),
        "player_name": None if is_blank(raw.get("선수명")) else str(raw["선수명"]).strip(),
        "_source": raw["_source"],
        "_errors": [],
    }
    for source_name, name in (COLUMNS[dataset] | CHECK_COLUMNS[dataset]).items():
        value = raw.get(source_name)
        try:
            if name == "position":
                row[name] = None if is_blank(value) else str(value).strip()
            elif name == "outs":
                row[name] = innings_to_outs(value)
            elif name in DECIMALS or name.startswith("src_"):
                row[name] = to_decimal(value)
            else:
                row[name] = to_int(value)
        except ParseError as e:
            row[name] = None
            row["_errors"].append(f"{source_name}: {e}")
    if dataset == "batting" and season >= 2002:
        row["sb"] = row["cs"] = None  # 2002년부터 도루는 주루 기록이 원본이다
    return row
