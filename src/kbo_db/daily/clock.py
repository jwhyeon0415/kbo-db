"""가상 시계. 매일 실행과 업체 서버는 현재 시각을 직접 묻지 않고 항상 이 시계에서 읽는다.

- 흐르는 시계: 실제 1초에 speed초가 지난다. 기본 1,440배(1분 = 하루).
- 수동 시계: speed가 0이다. 기다리라고 하면 기다리지 않고 바로 그 시각으로 넘어간다.
"""

import threading
import time
from datetime import UTC, date, datetime, timedelta
from datetime import time as clock_time
from zoneinfo import ZoneInfo

import httpx

HOME = ZoneInfo("America/Los_Angeles")  # 우리 팀(시애틀)의 현지 시각


def at(day: date, hour: int, minute: int = 0, plus_days: int = 0) -> datetime:
    """우리 팀 현지 시각으로 그 날짜의 시각"""
    return datetime.combine(day + timedelta(days=plus_days), clock_time(hour, minute), HOME)


class Clock:
    def __init__(self, start: datetime, speed: float = 0):
        self.start, self.speed = start.astimezone(UTC), speed
        self.anchor = time.monotonic()
        self.lock = threading.Lock()

    def now(self) -> datetime:
        with self.lock:
            return self.start + timedelta(seconds=(time.monotonic() - self.anchor) * self.speed)

    def sleep_until(self, moment: datetime) -> None:
        if self.speed:
            time.sleep(max(0, (moment - self.now()).total_seconds() / self.speed))
        else:
            with self.lock:
                self.start = max(self.start, moment.astimezone(UTC))

    def sleep(self, seconds: float) -> None:
        self.sleep_until(self.now() + timedelta(seconds=seconds))


class RemoteClock:
    """업체 서버가 가진 시계를 함께 쓴다. 실행기가 죽었다 살아나도 시간이 이어진다."""

    def __init__(self, base_url: str):
        self.client = httpx.Client(base_url=base_url, timeout=30)

    def _read(self) -> tuple[datetime, float]:
        got = self.client.get("/clock").raise_for_status().json()
        return datetime.fromisoformat(got["now"]), got["speed"]

    def now(self) -> datetime:
        return self._read()[0]

    def sleep_until(self, moment: datetime) -> None:
        now, speed = self._read()
        if speed:
            time.sleep(max(0, (moment - now).total_seconds() / speed))
        else:
            self.client.post("/clock/advance", params={"to": moment.isoformat()}).raise_for_status()

    def sleep(self, seconds: float) -> None:
        self.sleep_until(self.now() + timedelta(seconds=seconds))
