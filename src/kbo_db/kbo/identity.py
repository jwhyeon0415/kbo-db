"""선수 식별. 원본에 선수 ID가 없어 이름·소속·시즌으로 같은 사람을 추정한다.

근거: 시즌 중 이적한 선수는 원본에서 마지막 소속 팀 한 곳에 시즌 전체 기록으로 나온다.
따라서 같은 시즌에 같은 이름이 두 팀에 있거나 한 팀에 두 번 있으면 다른 사람이다.

추정이 애매한 선수는 `review`로 표시한다. 확정된 것처럼 쓰지 않기 위해서다.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass, field

MAX_GAP = 3  # 시즌 차이가 이보다 크면(예: 2년 넘는 공백) 이어 붙인 결과를 확인 대상으로 둔다


@dataclass(eq=False)
class PlayerSeason:
    season: int
    team: str
    franchise: int
    name: str
    homonym_no: int
    role: str  # 'P' 투수, 'B' 야수
    name_seq: int = 0


@dataclass(eq=False)
class Track:
    seasons: list[PlayerSeason] = field(default_factory=list)
    review: bool = False


def assign_homonyms(data: dict[str, list[dict]]) -> list[tuple[str, dict, str]]:
    """각 행에 homonym_no를 붙인다. 어느 동명이인의 기록인지 알 수 없는 행은 돌려주고 data에서 뺀다.

    투수 기록이 둘 이상이면 투수 기록, 아니면 타격 기록으로 사람 수를 정하고 경기 수가 많은 순으로 번호를 준다.
    나머지 기록은 짝이 하나로 정해질 때만 붙인다(`_owner`).
    """
    groups = defaultdict(lambda: defaultdict(list))
    for dataset, rows in data.items():
        for r in rows:
            r["homonym_no"] = 1
            groups[r["season"], r["team"], r["player_name"]][dataset].append(r)
    unresolved = []
    for sets in groups.values():
        positions = Counter(r["position"] for r in sets["fielding"])
        people = max(len(sets[d]) for d in ("batting", "pitching", "baserunning"))
        if max(people, *positions.values(), 1) < 2:
            continue
        base = "pitching" if len(sets["pitching"]) > 1 else "batting"
        ordered = sorted(sets[base], key=lambda r: (-r["games"], r["_source"]))
        for i, r in enumerate(ordered, 1):
            r["homonym_no"] = i
        for dataset in ("batting", "pitching", "fielding", "baserunning"):
            if dataset == base:
                continue
            for r in sets[dataset]:
                owner = _owner(dataset, r, sets[dataset], base, ordered)
                if owner is None:
                    unresolved.append((dataset, r, "동명이인 구분 불가"))
                else:
                    r["homonym_no"] = owner["homonym_no"]
    drop = {id(r) for _, r, _ in unresolved}
    for dataset, rows in data.items():
        data[dataset] = [r for r in rows if id(r) not in drop]
    return unresolved


def _owner(dataset: str, row: dict, siblings: list[dict], base: str, people: list[dict]) -> dict | None:
    """이 행의 주인. 하나로 정해지지 않으면 None."""
    if (dataset, base) == ("pitching", "batting"):
        # 지명타자제에서 투수는 대부분 타석이 없다. 타석 0인 사람이 한 명뿐이면 그 사람이 투수다.
        found = [p for p in people if p["pa"] == 0]
    elif (dataset, base) == ("baserunning", "batting") or (base == "pitching" and row.get("position") == "투수"):
        # 두 기록이 같은 출장 경기 수를 쓴다
        if sum(s["games"] == row["games"] and s.get("position") == row.get("position") for s in siblings) > 1:
            return None
        found = [p for p in people if p["games"] == row["games"]]
    else:
        return None
    return found[0] if len(found) == 1 else None


def build_player_seasons(data: dict[str, list[dict]], franchise_of: dict[str, int]) -> list[PlayerSeason]:
    seen = defaultdict(dict)
    for dataset, rows in data.items():
        for r in rows:
            key = (r["season"], r["team"], r["player_name"], r["homonym_no"])
            seen[key][dataset] = r
    out = []
    for (season, team, name, no), sets in seen.items():
        pitched = sets.get("pitching", {}).get("tbf") or sets.get("pitching", {}).get("outs", -1)
        role = "P" if pitched >= sets.get("batting", {}).get("pa", 0) else "B"
        out.append(PlayerSeason(season, team, franchise_of[team], name, no, role))
    return out


def link(player_seasons: list[PlayerSeason]) -> dict[tuple[str, int], str]:
    """시즌을 이어 선수로 묶고 name_seq를 채운다. {(이름, name_seq): 'clear' | 'review'}"""
    by_name = defaultdict(list)
    for ps in player_seasons:
        by_name[ps.name].append(ps)
    status = {}
    for name, items in by_name.items():
        tracks = _link_name(items)
        for seq, track in enumerate(tracks, 1):
            for ps in track.seasons:
                ps.name_seq = seq
            status[name, seq] = "review" if track.review else "clear"
    return status


def _link_name(items: list[PlayerSeason]) -> list[Track]:
    per_season = defaultdict(list)
    for ps in items:
        per_season[ps.season].append(ps)
    concurrent = any(len(v) > 1 for v in per_season.values())
    tracks: list[Track] = []
    for season in sorted(per_season):
        waiting = sorted(per_season[season], key=lambda p: (p.franchise, p.homonym_no))
        pairs = []
        for t_no, track in enumerate(tracks):
            for p_no, ps in enumerate(waiting):
                score = _score(track.seasons[-1], ps, concurrent)
                if score is not None:
                    pairs.append((score, t_no, p_no))
        used_t, used_p = set(), set()
        for _, t_no, p_no in sorted(pairs):  # 가장 잘 맞는 짝부터 하나씩
            if t_no in used_t or p_no in used_p:
                continue
            used_t.add(t_no)
            used_p.add(p_no)
            track, ps = tracks[t_no], waiting[p_no]
            last = track.seasons[-1]
            if ps.season - last.season > MAX_GAP or ps.role != last.role:
                track.review = True
            track.seasons.append(ps)
        for p_no, ps in enumerate(waiting):
            if p_no not in used_p:
                tracks.append(Track([ps]))
    # 이름이 겹치는 사람이 있으면 연결이 바뀌었을 가능성을 배제할 수 없다
    if concurrent or len(tracks) > 1:
        for track in tracks:
            track.review = True
    return tracks


def _score(last: PlayerSeason, ps: PlayerSeason, concurrent: bool) -> tuple | None:
    """작을수록 잘 맞는다. 같은 사람으로 보지 않으면 None.

    투수·야수가 바뀐 경우는 이름이 겹치는 사람이 없을 때만 같은 구단 안에서 잇는다.
    """
    gap = ps.season - last.season
    same_team, same_role = last.franchise == ps.franchise, last.role == ps.role
    if not same_role and (concurrent or not same_team):
        return None
    if not same_team and gap > MAX_GAP:
        return None
    return (not same_team, not same_role, gap, last.homonym_no != ps.homonym_no)
