"""가상 시즌의 투구를 하나씩 만들어 업체 A와 같은 CSV 형식의 날짜별 파일로 쓴다.

볼카운트에 따라 구종을 고르고, 들어온 위치와 스윙, 결과를 리그 평균 확률로 정한다. 점수는 만들지 않는다.
"""

import csv
import gzip
import io
import random
import shutil
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

from kbo_db.matchup.pitchers import BULLPEN, OTHERS, OURS, STARTERS, THEIRS, Pitcher
from kbo_db.statcast.load import COLUMNS, EXTRA

SEED = 20260710
OPENING = date(2026, 4, 1)
SERIES = [date(2026, 7, 10), date(2026, 7, 11), date(2026, 7, 12)]  # 금·토·일
HEADER = list(dict.fromkeys([src for src, _ in COLUMNS.values()] + EXTRA))
HITTERS = {OURS: 101, THEIRS: 121, OTHERS: 141}  # 팀의 첫 타자 번호


def game_days() -> list[date]:
    """월요일은 쉰다."""
    days = [OPENING + timedelta(days=i) for i in range((SERIES[-1] - OPENING).days + 1)]
    return [d for d in days if d.weekday() != 0]


def starter_on(team: str, day: date) -> Pitcher:
    """다섯 명이 차례로 나온다. 1차전에 첫 번째 투수가 오도록 거꾸로 센다."""
    days = game_days()
    rotation = [p for p in STARTERS if p.team == team]
    return rotation[(days.index(day) - days.index(SERIES[0])) % 5]


def lineup(team: str, rng: random.Random) -> list[tuple[int, str]]:
    """타자 14명 가운데 9명. 번호가 3의 배수거나 끝이 5면 왼손 타석."""
    first = HITTERS[team]
    return [(first + i, "L" if i % 3 == 0 or i % 10 == 5 else "R") for i in rng.sample(range(14), 9)]


class Throwing:
    """한 투수가 한 경기에서 던지는 공"""

    def __init__(self, pitcher: Pitcher, league: dict, rng: random.Random, starts_left: int = 99):
        self.p, self.league, self.rng, self.count = pitcher, league, rng, 0
        last, change = pitcher.fade
        self.speed = pitcher.speed + rng.gauss(0, 0.35) + (change if starts_left < last else 0)

    def pitch(self, stand: str, balls: int, strikes: int) -> dict:
        p, rng, two = self.p, self.rng, int(strikes == 2)
        self.count += 1
        mix = p.mix(self.league, stand, balls, strikes)
        kind = rng.choices(list(mix), list(mix.values()))[0]
        mean, spread = self.league["speed"][f"{p.throws}/{kind}"]
        mx, sx, mz, sz = self.league["place"][f"{p.throws}/{stand}/{kind}/{two}"]
        x, z = rng.gauss(mx, sx), rng.gauss(mz, sz)
        inside = int(abs(x) <= 0.83 and 1.5 <= z <= 3.5)
        swing, whiff, called = self.league["result"][f"{kind}/{inside}/{two}"]
        hit = {}
        if rng.random() < swing:
            if rng.random() < min(0.95, whiff * p.whiff.get(kind, 1)):
                kind_of, result = "S", "swinging_strike"
            elif rng.random() < self.league["foul"][str(two)][0]:
                kind_of, result = "S", "foul"
            else:
                kind_of, result = "X", "hit_into_play"
                out = rng.random() < self.league["out"]["all"][0]
                hit = {"launch_speed": f"{rng.gauss(88, 12):.1f}", "events": "field_out" if out else "single"}
        else:
            kind_of, result = ("S", "called_strike") if rng.random() < called else ("B", "ball")
        return {
            "pitcher": p.pid, "player_name": p.name, "p_throws": p.throws, "stand": stand, "pitch_type": kind,
            "balls": balls, "strikes": strikes, "release_speed": f"{rng.gauss(mean + self.speed, spread):.1f}",
            "plate_x": f"{x:.2f}", "plate_z": f"{z:.2f}", "type": kind_of, "description": result, **hit,
        }  # fmt: skip


def at_bat(arm: Throwing, batter: tuple[int, str], outs: int) -> tuple[list[dict], bool]:
    """타석 하나. (투구, 아웃인지)"""
    pitches, balls, strikes = [], 0, 0
    while True:
        p = arm.pitch(batter[1], balls, strikes)
        pitches.append(p | {"batter": batter[0], "outs_when_up": outs, "pitch_number": len(pitches) + 1})
        if p["type"] == "X":
            return pitches, p["events"] == "field_out"
        if p["type"] == "B":
            balls += 1
        elif strikes < 2 or p["description"] != "foul":
            strikes += 1
        if balls == 4 or strikes == 3:
            p = pitches[-1]
            p["events"] = "walk" if balls == 4 else "strikeout"
            return pitches, strikes == 3


class Bullpen:
    """누가 언제 던졌는지 기억하고 다음 투수를 고른다."""

    def __init__(self, team: str):
        self.arms = [p for p in BULLPEN if p.team == team]
        self.thrown: dict[int, dict[date, int]] = defaultdict(dict)

    def pick(self, day: date, inning: int, close: bool, used: set[int], rng: random.Random) -> Pitcher:
        weights = []
        for i, p in enumerate(self.arms):
            late = close and inning >= 7
            w = (8 if i < 3 else 1) if late else (0.3 if i < 3 else 2)
            ago = [self.thrown[p.pid].get(day - timedelta(days=n), 0) for n in (1, 2, 3)]
            w *= 0.35 if ago[0] else 1
            w *= 0.1 if ago[0] and ago[1] else 1
            w *= 0.1 if sum(ago) >= 40 else 1
            weights.append(0 if p.pid in used else w)
        return rng.choices(self.arms, weights)[0]


def pitch_game(
    team: str, day: date, league: dict, pen: Bullpen, bats: str, rng: random.Random
) -> list[list[list[dict]]]:
    """한 팀이 아홉 이닝을 던진다. 이닝 → 타석 → 투구"""
    starter = starter_on(team, day)
    left = sum(1 for d in game_days() if d > day and d < SERIES[0] and starter_on(team, d) is starter)
    arm, used = Throwing(starter, league, rng, left), set()
    order, turn, close, innings = lineup(bats, rng), 0, rng.random() < 0.5, []
    limit = starter.limit + rng.randint(-10, 8)
    for inning in range(1, 10):
        done, outs, faced = [], 0, 0
        while outs < 3:
            starting = arm.p is starter
            # 이닝이 바뀔 때는 다음 이닝을 마칠 만큼 남았는지 보고 바꾼다
            tired = arm.count >= limit or (faced == 0 and arm.count >= (limit - 13 if starting else 13))
            if tired and len(used) < len(pen.arms):
                p = pen.pick(day, inning, close, used, rng)
                used.add(p.pid)
                arm, limit = Throwing(p, league, rng), p.limit
            pitches, out = at_bat(arm, order[turn % 9], outs)
            if arm.p is not starter:
                pen.thrown[arm.p.pid][day] = arm.count
            done.append(pitches)
            outs, turn, faced = outs + out, turn + 1, faced + 1
        innings.append(done)
    return innings


def season(league: dict, seed: int = SEED) -> dict[date, list[dict]]:
    """날짜마다의 투구. 맞대결 전에는 두 팀이 각각 다른 팀과 경기하고, 상대가 던진 공은 만들지 않는다."""
    pens = {t: Bullpen(t) for t in (OURS, THEIRS)}
    out = {}
    for n, day in enumerate(game_days()):
        rows = []
        games = [(OURS, THEIRS)] if day in SERIES else [(OURS, OTHERS), (THEIRS, OTHERS)]
        for g, (home, away) in enumerate(games):
            halves = []
            for side, team, bats in (("Top", home, away), ("Bot", away, home)):
                if team != OTHERS:
                    # 팀·날짜마다 난수를 따로 써서 한쪽을 고쳐도 다른 쪽이 바뀌지 않는다
                    rng = random.Random(f"{seed}/{team}/{day}")
                    halves.append((side, pitch_game(team, day, league, pens[team], bats, rng)))
            number = 0
            for inning in range(9):
                for side, innings in halves:
                    for pitches in innings[inning]:
                        number += 1
                        same = {
                            "game_date": day, "game_pk": n * 10 + g + 1, "game_type": "R", "home_team": home,
                            "away_team": away, "inning": inning + 1, "inning_topbot": side, "at_bat_number": number,
                        }  # fmt: skip
                        rows += [same | p for p in pitches]
        out[day] = rows
    return out


def write(root: Path, league: dict, seed: int = SEED) -> int:
    shutil.rmtree(root, ignore_errors=True)
    total = 0
    for day, rows in season(league, seed).items():
        buf = io.StringIO()
        w = csv.DictWriter(buf, HEADER, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
        path = root / str(day.year) / f"{day}.csv.gz"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(gzip.compress(buf.getvalue().encode(), mtime=0))
        total += len(rows)
    return total
