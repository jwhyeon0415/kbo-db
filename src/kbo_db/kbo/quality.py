"""행 단위 규칙과 리그 합계 규칙.

error: 걸린 행은 적재하지 않고 격리한다. DB의 CHECK 제약과 같은 조건이다.
warn : 적재하되 건수를 남긴다. 반올림이나 기록 규칙 때문에 어긋날 수 있는 조건이다.
규칙 함수는 True(통과), False(실패), None(값이 없어 검사 대상 아님)을 돌려준다.
"""

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal

from kbo_db.kbo.standardize import COLUMNS, DECIMALS

NULLABLE = {
    "batting": {"runs", "sac", "sf", "ibb", "sb", "cs", "multi_hit_games", "risp_avg", "pinch_hit_avg"},
    "pitching": {"tbf", "cg", "sho", "qs", "bsv", "np", "wp", "bk"},
    "fielding": set(),
    "baserunning": set(),
}
POSITIONS = {"투수", "포수", "1루수", "2루수", "3루수", "유격수", "좌익수", "중견수", "우익수"}


@dataclass(frozen=True)
class Rule:
    name: str
    dataset: str
    severity: str
    check: Callable[[dict], bool | None]


def _all(row: dict, *names: str) -> bool:
    return all(row.get(n) is not None for n in names)


def _close(num, den, expected, tolerance: str) -> bool | None:
    """원본의 계산값이 횟수로 다시 계산한 값과 반올림 오차 안에서 같은지."""
    if expected is None or not den:
        return None
    return abs(Decimal(num) / Decimal(den) - expected) <= Decimal(tolerance)


def _common(dataset: str) -> list[Rule]:
    names = [c for c in COLUMNS[dataset].values() if c != "position"]
    required = [c for c in COLUMNS[dataset].values() if c not in NULLABLE[dataset]]
    counts = [c for c in names if c not in DECIMALS]
    return [
        Rule("값 형식", dataset, "error", lambda r: not r["_errors"]),
        Rule("필수 값", dataset, "error", lambda r: _all(r, "season", "team", "player_name", *required)),
        Rule("음수 없음", dataset, "error", lambda r: all(r[c] is None or r[c] >= 0 for c in counts)),
    ]


def _when(names: tuple, fn: Callable) -> Callable:
    return lambda r: fn(r) if _all(r, *names) else None


RULES: list[Rule] = [
    *_common("batting"),
    Rule("타수 ≤ 타석", "batting", "error", _when(("ab", "pa"), lambda r: r["ab"] <= r["pa"])),
    Rule("안타 ≤ 타수", "batting", "error", _when(("hits", "ab"), lambda r: r["hits"] <= r["ab"])),
    Rule("장타 ≤ 안타", "batting", "error", _when(("doubles", "triples", "hr", "hits"),
         lambda r: r["doubles"] + r["triples"] + r["hr"] <= r["hits"])),
    Rule("루타 계산", "batting", "error", _when(("src_tb", "doubles", "triples", "hr", "hits"),
         lambda r: r["src_tb"] == r["hits"] + r["doubles"] + 2 * r["triples"] + 3 * r["hr"])),
    Rule("비율 0~1", "batting", "error",
         lambda r: all(r[c] is None or 0 <= r[c] <= 1 for c in ("risp_avg", "pinch_hit_avg"))),
    # 타격방해·주루방해 출루가 타석에만 포함돼 조금 클 수 있다
    Rule("타석 구성", "batting", "warn", _when(("pa", "ab", "bb", "hbp", "sac", "sf"),
         lambda r: r["pa"] == r["ab"] + r["bb"] + r["hbp"] + r["sac"] + r["sf"])),
    Rule("타율 재계산", "batting", "warn", lambda r: _close(r["hits"], r["ab"], r["src_avg"], "0.001")),
    Rule("장타율 재계산", "batting", "warn", lambda r: _close(r["src_tb"], r["ab"], r["src_slg"], "0.001")),

    *_common("pitching"),
    Rule("자책 ≤ 실점", "pitching", "error", _when(("er", "runs"), lambda r: r["er"] <= r["runs"])),
    Rule("피홈런 ≤ 피안타", "pitching", "error", _when(("hr", "hits"), lambda r: r["hr"] <= r["hits"])),
    Rule("승+패 ≤ 경기", "pitching", "error", _when(("wins", "losses", "games"),
         lambda r: r["wins"] + r["losses"] <= r["games"])),
    Rule("세이브·홀드 ≤ 경기", "pitching", "error", _when(("saves", "holds", "games"),
         lambda r: max(r["saves"], r["holds"]) <= r["games"])),
    # 병살이 있으면 상대한 타자보다 아웃이 많을 수 있다
    Rule("아웃 ≤ 상대 타자", "pitching", "warn", _when(("outs", "tbf"), lambda r: r["outs"] <= r["tbf"])),
    Rule("평균자책점 재계산", "pitching", "warn",
         lambda r: _close((r["er"] or 0) * 27, r["outs"], r["src_era"], "0.01")),
    Rule("WHIP 재계산", "pitching", "warn",
         lambda r: _close(((r["hits"] or 0) + (r["bb"] or 0)) * 3, r["outs"], r["src_whip"], "0.01")),

    *_common("fielding"),
    Rule("포지션 이름", "fielding", "error", lambda r: r["position"] in POSITIONS),
    Rule("선발 ≤ 경기", "fielding", "error", _when(("starts", "games"), lambda r: r["starts"] <= r["games"])),
    Rule("수비율 재계산", "fielding", "warn", lambda r: _close(
        (r["putouts"] or 0) + (r["assists"] or 0),
        (r["putouts"] or 0) + (r["assists"] or 0) + (r["errors"] or 0), r["src_fpct"], "0.001")),

    *_common("baserunning"),
    Rule("시도 = 성공+실패", "baserunning", "error", _when(("src_sba", "sb", "cs"),
         lambda r: r["src_sba"] == r["sb"] + r["cs"])),
    Rule("도루성공률 재계산", "baserunning", "warn",
         lambda r: _close((r["sb"] or 0) * 100, (r["sb"] or 0) + (r["cs"] or 0), r["src_sb_pct"], "0.1")),
]  # fmt: skip


def check_rows(dataset: str, rows: list[dict]) -> tuple[list[dict], list[tuple[dict, list[str]]], list[tuple]]:
    """(통과한 행, [(격리할 행, 걸린 규칙)], [(규칙, 심각도, 검사 수, 실패 수)])"""
    rules = [r for r in RULES if r.dataset == dataset]
    checked, failed = defaultdict(int), defaultdict(int)
    good, bad = [], []
    for row in rows:
        errors = []
        for rule in rules:
            ok = rule.check(row)
            if ok is None:
                continue
            checked[rule.name] += 1
            if not ok:
                failed[rule.name] += 1
                if rule.severity == "error":
                    errors.append(rule.name)
        if errors:
            bad.append((row, errors))
        else:
            good.append(row)
    return good, bad, [(r.name, r.severity, checked[r.name], failed[r.name]) for r in rules]


def league_totals(batting: list[dict], pitching: list[dict]) -> list[tuple[str, int, int, int]]:
    """리그 전체로 보면 같아야 하는 합계: (규칙, 시즌, 왼쪽 합, 오른쪽 합)"""
    bat, pit = defaultdict(lambda: defaultdict(int)), defaultdict(lambda: defaultdict(int))
    for rows, total in ((batting, bat), (pitching, pit)):
        for r in rows:
            for k, v in r.items():
                if isinstance(v, int) and k != "season":
                    total[r["season"]][k] += v
    out = []
    for s in sorted(pit):
        out.append(("리그 승 = 패", s, pit[s]["wins"], pit[s]["losses"]))
        for name, col in (
            ("안타", "hits"),
            ("홈런", "hr"),
            ("볼넷", "bb"),
            ("몸에 맞는 공", "hbp"),
            ("삼진", "so"),
        ):
            out.append((f"리그 타자 {name} = 투수 {name}", s, bat[s][col], pit[s][col]))
    return out
