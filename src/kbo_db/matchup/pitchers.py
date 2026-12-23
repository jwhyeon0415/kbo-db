"""가상 투수 명단. 리그 평균에 투수마다 다른 성향을 곱한다. 화면의 특징은 여기서 정한 값에서만 나온다."""

import random
from dataclasses import dataclass, field

OURS, THEIRS, OTHERS = "우리 팀", "상대 팀", "다른 팀"

# 지어낸 이름. 1982~2022년 KBO 선수와 겹치지 않는 것을 확인했다.
# 화면을 캡처하거나 API 값만 옮겨도 실제 선수로 보이지 않게 표시를 이름에 붙여 둔다.
MARK = " (가상)"
STARTER_NAMES = "서이안 차도결 문해율 배시온 노하람 임도율 하율찬 조은결 신이든 우태린".split()
BULLPEN_NAMES = "고해준 정라온 한지율 안리한 전하랑 구은찬 민재하 심이건 곽시율 성하진 추이현 석지안 여민혁 연제하 기태율 표선우".split()


@dataclass(frozen=True)
class Pitcher:
    pid: int
    name: str
    team: str
    throws: str
    arsenal: dict[str, float]  # 구종: 리그 평균 구사율에 곱하는 값
    speed: float = 0.0  # 리그 평균보다 빠른 정도(mph)
    two: dict[str, float] = field(default_factory=dict)  # 2스트라이크에서 더 곱하는 값
    first: dict[str, float] = field(default_factory=dict)  # 초구에서 더 곱하는 값
    versus: dict[str, float] = field(default_factory=dict)  # '타석/구종'일 때 더 곱하는 값
    whiff: dict[str, float] = field(default_factory=dict)  # 구종: 헛스윙에 곱하는 값
    fade: tuple[int, float] = (0, 0.0)  # (마지막 몇 경기, 그동안 달라진 구속 mph)
    limit: int = 95  # 이 정도 던지면 바꾼다

    def mix(self, league: dict, stand: str, balls: int, strikes: int) -> dict[str, float]:
        """이 상황에서 구종마다 던질 확률. 정답이므로 결과를 확인할 때도 쓴다."""
        weight = {}
        for t, own in self.arsenal.items():
            base = league["mix"].get(f"{self.throws}/{stand}/{balls}/{strikes}/{t}", [0.001])[0]
            weight[t] = base * own * self.versus.get(f"{stand}/{t}", 1)
            if strikes == 2:
                weight[t] *= self.two.get(t, 1)
            if (balls, strikes) == (0, 0):
                weight[t] *= self.first.get(t, 1)
        total = sum(weight.values())
        return {t: w / total for t, w in weight.items()}


STARTERS = [
    Pitcher(1, STARTER_NAMES[0] + MARK, THEIRS, "R", {"FF": 1.1, "SL": 1.5, "CU": 1.3, "CH": 0.5}, 0.4,
            two={"SL": 1.7}, first={"FF": 1.3}, whiff={"SL": 1.25}, limit=96),
    Pitcher(2, STARTER_NAMES[1] + MARK, THEIRS, "L", {"SI": 1.4, "CH": 1.5, "SL": 0.9, "FF": 0.5}, -1.6,
            first={"SI": 1.5}, versus={"R/CH": 1.5, "L/SL": 1.6}, whiff={"CH": 1.2}, limit=90),
    Pitcher(3, STARTER_NAMES[2] + MARK, THEIRS, "R", {"FF": 0.8, "FC": 2.2, "FS": 5.0, "CU": 0.8}, 0.8,
            two={"FS": 1.8}, first={"FC": 1.4}, whiff={"FS": 1.1}, fade=(3, -1.7), limit=92),
    Pitcher(4, STARTER_NAMES[3] + MARK, THEIRS, "R", {"FF": 1.0, "ST": 1.5, "CH": 1.0}, limit=88),
    Pitcher(5, STARTER_NAMES[4] + MARK, THEIRS, "L", {"FF": 1.2, "CU": 1.5, "CH": 1.0}, -0.8, limit=85),
    *(Pitcher(5 + i, STARTER_NAMES[4 + i] + MARK, OURS, "RRLRL"[i - 1], {"FF": 1.0, "SL": 1.0, "CH": 1.0}, limit=90) for i in range(1, 6)),
]  # fmt: skip


def bullpen() -> list[Pitcher]:
    """두 팀 불펜 8명씩. 1~8은 우리 팀, 9~16은 상대 팀. 팀마다 앞의 세 명이 접전 뒷문을 맡는다."""
    rng = random.Random("bullpen")
    sets = [("FF", "SL"), ("SI", "ST"), ("FF", "SL", "CH"), ("SI", "SL", "CH"), ("FF", "CU"), ("FF", "FS")]
    out = []
    for i in range(16):
        kinds = rng.choice(sets)
        out.append(
            Pitcher(21 + i, BULLPEN_NAMES[i] + MARK, OURS if i < 8 else THEIRS, "RRLRRLRR"[i % 8],
                    {t: rng.uniform(0.8, 1.6) for t in kinds}, rng.uniform(-1.0, 1.8), limit=30)
        )  # fmt: skip
    return out


BULLPEN = bullpen()
ALL = [*STARTERS, *BULLPEN]
