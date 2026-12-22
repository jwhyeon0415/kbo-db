"""업체 B의 합성 파일을 만든다. 업체 A의 실제 투구에 측정 오차, 누락, 중복, 다른 표기를 더한다.

정답(어느 투구에서 만들었는지)은 truth 폴더에 따로 두고 연결 정확도를 잴 때만 읽는다.
같은 날짜는 언제 만들어도 같은 파일이 나온다.
"""

import csv
import gzip
import io
import json
import random
import unicodedata
from datetime import UTC, date, datetime, timedelta
from datetime import time as clock_time
from pathlib import Path

from kbo_db.daily.teams import NAME, OUR_TEAM, ZONE

KMH, CM = 1.609344, 30.48
CLASS = {
    "FF": "Fastball", "FA": "Fastball", "SI": "Sinker", "FC": "Cutter", "SL": "Slider", "ST": "Slider", "SV": "Slider",
    "CU": "Curveball", "KC": "Curveball", "CS": "Curveball", "CH": "Changeup", "FS": "Splitter", "FO": "Splitter",
}  # fmt: skip
NICKNAMES = {
    "Michael": "Mike", "Matthew": "Matt", "Joseph": "Joe", "Zachary": "Zach", "Cameron": "Cam", "Jacob": "Jake",
    "Nicholas": "Nick", "Christopher": "Chris", "Andrew": "Drew", "Gregory": "Greg", "Joshua": "Josh",
}  # fmt: skip
# 장비마다 다른 구속 오차(km/h). 홈에서는 B-1, 원정에서는 B-2를 쓴다.
DEVICE_BIAS = {"B-1": -0.6, "B-2": 1.6}
MISSED, REPEATED, WARMUP = 0.04, 0.01, 0.01


def read_rows(root: Path, day: date) -> list[dict]:
    body = gzip.decompress((root / str(day.year) / f"{day}.csv.gz").read_bytes()).decode("utf-8-sig")
    rows = list(csv.DictReader(io.StringIO(body)))
    return sorted(rows, key=lambda r: (int(r["game_pk"]), int(r["at_bat_number"]), int(r["pitch_number"])))


def plain(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))


def vendor_player(mlbam_id: int, name: str) -> tuple[str, str]:
    """업체의 선수 번호와 이름 표기. 전체 이름 70%, 첫 글자만 20%, 별명 또는 오타 10%."""
    rng = random.Random(f"player-{mlbam_id}")
    vendor_id = f"P{rng.randrange(10**6):06}"
    last, _, first = plain(name).partition(", ")
    style = rng.random()
    if style < 0.70:
        return vendor_id, f"{first} {last}"
    if style < 0.90:
        return vendor_id, f"{first[0]}. {last}"
    if first in NICKNAMES:
        return vendor_id, f"{NICKNAMES[first]} {last}"
    i = rng.randrange(1, max(2, len(last) - 1))
    return vendor_id, f"{first} {last[:i]}{last[i + 1 :]}"  # 한 글자 빠짐


def measure(row: dict, rng: random.Random, device: str, warmup: bool = False) -> dict:
    """업체 A의 투구 하나를 이 장비로 쟀을 때의 값. 연습 투구는 조금 느리고 위치가 제각각이다."""
    speed = float(row["release_speed"]) * KMH + DEVICE_BIAS[device]
    x, z = float(row["plate_x"]) * CM, float(row["plate_z"]) * CM
    if warmup:
        speed, x, z = speed * 0.93, rng.gauss(0, 30), rng.gauss(75, 30)
    kind = CLASS.get(row["pitch_type"], "Other")
    if rng.random() < 0.03:
        kind = rng.choice(sorted(set(CLASS.values())))  # 구종을 다르게 판정
    spin = row["release_spin_rate"]
    return {
        "velocity_kmh": round(speed + rng.gauss(0, 0.6), 1),
        "spin_rpm": round(float(spin) + rng.gauss(0, 45)) if spin else None,
        "plate_x_cm": round(x + rng.gauss(0, 4), 1),
        "plate_z_cm": round(z + rng.gauss(0, 4), 1),
        "pitch_class": kind,
    }


def build_game(game: list[dict], day: date, team: str) -> tuple[list[dict], list[dict]]:
    pk, home, away = int(game[0]["game_pk"]), game[0]["home_team"], game[0]["away_team"]
    rng, device = random.Random(f"game-{pk}"), "B-1" if home == team else "B-2"
    now = datetime.combine(day, clock_time(19, 10), ZONE[home]).astimezone(UTC)  # 저녁 경기는 UTC로 다음 날이 된다
    records, truth, seen = [], [], set()

    def add(row: dict, thrown_at: datetime, warmup: bool) -> dict:
        pitcher = int(row["pitcher"])
        vendor_id, name = vendor_player(pitcher, row["player_name"])
        record = {
            "session": f"S{pk}",
            "seq": len(truth) + 1,
            "device": device,
            "home": NAME[home],
            "away": NAME[away],
            "thrown_at": thrown_at.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "pitcher_id": vendor_id,
            "pitcher_name": name,
            "pitcher_team": NAME[home if row["inning_topbot"] == "Top" else away],
            "throws": row["p_throws"],
            **measure(row, rng, device, warmup),
        }
        records.append(record)
        key = None if warmup else [pk, int(row["at_bat_number"]), int(row["pitch_number"])]
        truth.append({"session": record["session"], "seq": record["seq"], "pitch": key, "pitcher": pitcher})
        return record

    for row in game:
        now += timedelta(seconds=rng.uniform(18, 45))
        if not row["release_speed"] or not row["plate_x"]:
            continue
        if row["pitcher"] not in seen or rng.random() < WARMUP:  # 연습 투구가 섞여 들어온다
            seen.add(row["pitcher"])
            add(row, now - timedelta(seconds=12), warmup=True)
        if rng.random() < MISSED:
            continue
        record = add(row, now, warmup=False)
        if rng.random() < REPEATED:
            records.append(dict(record))  # 같은 기록을 두 번 전송
    return records, truth


def build_day(rows: list[dict], day: date, team: str = OUR_TEAM) -> tuple[list[dict], list[dict]]:
    """(업체 B 기록, 정답). 우리 팀 경기만 잰다."""
    records, truth = [], []
    for pk in sorted({r["game_pk"] for r in rows if team in (r["home_team"], r["away_team"])}):
        got = build_game([r for r in rows if r["game_pk"] == pk], day, team)
        records += got[0]
        truth += got[1]
    return records, truth


def to_jsonl(items: list[dict]) -> bytes:
    return "".join(json.dumps(i, ensure_ascii=False) + "\n" for i in items).encode()


def write_days(source: Path, out: Path, days: list[date]) -> int:
    """out/b/{날짜}.jsonl과 out/truth/{날짜}.jsonl을 만든다. 만든 투구 수를 돌려준다."""
    total = 0
    for name in ("b", "truth"):
        (out / name).mkdir(parents=True, exist_ok=True)
    for day in days:
        records, truth = build_day(read_rows(source, day), day)
        (out / "b" / f"{day}.jsonl").write_bytes(to_jsonl(records))
        (out / "truth" / f"{day}.jsonl").write_bytes(to_jsonl(truth))
        total += len(records)
    return total
