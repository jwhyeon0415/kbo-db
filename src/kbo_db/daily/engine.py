"""하루치 단계를 의존 순서대로 실행하고 상태를 DB에 남기는 작은 실행기.

- 끝난 단계는 건너뛰므로 다시 실행하면 실패한 단계부터 이어진다.
- 날짜마다 DB 잠금을 잡아 같은 날짜가 동시에 두 번 돌지 않는다. 프로세스가 죽으면 잠금은 저절로 풀린다.
- 상태는 작업과 다른 연결로 기록해, 작업이 되돌려져도 실패한 기록은 남는다.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta

import psycopg
from psycopg.types.json import Jsonb

LOCK_CLASS = 715  # 날짜 잠금의 구분 번호
DONE = ("success", "skipped")


class Skip(Exception):
    """할 일이 없는 단계. 건너뛴 것으로 남기고 다음 단계로 간다."""


class NotYet(Exception):
    """업체 자료가 아직 오지 않음. 실패가 아니며 다음 차례에 다시 확인한다."""


class BadData(Exception):
    """받은 자료 자체의 문제. 다시 실행해도 같은 결과이므로 자료를 새로 받아야 한다. kind는 장애 기록의 종류."""

    def __init__(self, message: str, kind: str = "error"):
        super().__init__(message)
        self.kind = kind


class Busy(Exception):
    """다른 실행기가 같은 날짜를 처리하고 있다."""


@dataclass(frozen=True)
class Step:
    name: str
    run: Callable
    needs: tuple[str, ...] = ()
    source: str | None = None  # BadData일 때 다시 실행할 수집 단계


class Engine:
    def __init__(self, steps: list[Step], state: psycopg.Connection, clock, retry_every=timedelta(hours=1)):
        names = [s.name for s in steps]
        for i, step in enumerate(steps):
            if not set(step.needs) <= set(names[:i]):
                raise ValueError(f"{step.name}보다 먼저 실행할 단계가 뒤에 있음: {step.needs}")
        state.autocommit = True
        self.steps, self.state, self.clock, self.retry_every = steps, state, clock, retry_every

    def status(self, day: date) -> dict[str, str]:
        return dict(
            self.state.execute("SELECT step, status FROM ops.step_runs WHERE game_date = %s", (day,)).fetchall()
        )

    def _again(self, day: date, steps: tuple[str, ...], keep: str | None = None) -> None:
        """이 단계와, 이 단계의 결과를 쓰는 뒤 단계를 모두 대기로 돌린다. keep은 상태를 그대로 둔다."""
        again = set(steps)
        for step in self.steps:
            if again & set(step.needs):
                again.add(step.name)
        self.state.execute(
            "UPDATE ops.step_runs SET status = 'waiting', error = NULL WHERE game_date = %s AND step = ANY(%s)",
            (day, list(again - {keep})),
        )

    def reset(self, day: date, *steps: str) -> None:
        """이미 끝낸 날짜를 이 단계부터 다시 처리하게 한다."""
        self._again(day, steps)
        self.state.execute(
            "UPDATE ops.daily_runs SET status = 'waiting', clock_retry_at = NULL WHERE game_date = %s", (day,)
        )

    def run_day(self, day: date, context) -> str:
        """하루를 끝까지 진행하고 그날의 상태를 돌려준다."""
        lock = (LOCK_CLASS, day.toordinal())
        if not self.state.execute("SELECT pg_try_advisory_lock(%s, %s)", lock).fetchone()[0]:
            raise Busy(str(day))
        try:
            return self._run_day(day, context)
        finally:
            self.state.execute("SELECT pg_advisory_unlock(%s, %s)", lock)

    def _run_day(self, day: date, context) -> str:
        self.state.execute(
            "INSERT INTO ops.daily_runs (game_date, clock_started_at) VALUES (%s, %s) ON CONFLICT DO NOTHING",
            (day, self.clock.now()),
        )
        with self.state.cursor() as cur:
            cur.executemany(
                "INSERT INTO ops.step_runs (game_date, step, position) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                [(day, s.name, i) for i, s in enumerate(self.steps)],
            )
        status = self.status(day)
        # 잠금을 잡았는데 '실행 중'이면 그 실행기는 죽은 것이다
        for name in [n for n, s in status.items() if s == "running"]:
            self._finish(day, name, "failed", 0, "실행 도중 프로세스가 종료됨", None)
            context.interrupted(day, name)
            status[name] = "failed"
        self.state.execute("UPDATE ops.daily_runs SET status = 'running', runs = runs + 1 WHERE game_date = %s", (day,))
        for step in self.steps:
            if status[step.name] in DONE or any(status[n] not in DONE for n in step.needs):
                continue
            self._run_step(day, step, context)
            status = self.status(day)  # 자료 문제였다면 앞 단계도 대기로 바뀌어 있다
        done = all(s in DONE for s in status.values())
        final = "success" if done else "failed" if "failed" in status.values() else "waiting"
        now = self.clock.now()
        self.state.execute(
            "UPDATE ops.daily_runs SET status = %s, clock_finished_at = %s, clock_retry_at = %s WHERE game_date = %s",
            (final, now if done else None, None if done else now + self.retry_every, day),
        )
        return final

    def _run_step(self, day: date, step: Step, context) -> None:
        self.state.execute(
            "UPDATE ops.step_runs SET status = 'running', attempts = attempts + 1, error = NULL"
            " WHERE game_date = %s AND step = %s",
            (day, step.name),
        )
        started = time.perf_counter()
        status, error, result, problem = "success", None, None, None
        try:
            result = step.run(context, day)
        except Skip as e:
            status, error = "skipped", str(e)
        except NotYet as e:
            status, error = "waiting", str(e)
        except Exception as e:
            status, error, problem = "failed", f"{type(e).__name__}: {e}"[:2000], e
        context.conn.rollback()  # 단계가 저장하지 않고 남긴 것은 버린다
        self._finish(day, step.name, status, time.perf_counter() - started, error, result)
        if problem:
            context.failed(day, step.name, problem)
        if isinstance(problem, BadData) and step.source:
            # 자료부터 새로 받는다. 수집과 실패한 단계 사이의 단계도 옛 자료로 끝난 것이라 다시 해야 한다
            self._again(day, (step.source,), keep=step.name)

    def _finish(self, day, name, status, seconds, error, result) -> None:
        packed = Jsonb(result) if result is not None else None
        with self.state.transaction():
            self.state.execute(
                "UPDATE ops.step_runs SET status = %s, seconds = %s, error = %s, result = COALESCE(%s, result)"
                " WHERE game_date = %s AND step = %s",
                (status, seconds, error, packed, day, name),
            )
            self.state.execute(
                "INSERT INTO ops.step_attempts (game_date, step, status, clock_at, seconds, error, result)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (day, name, status, self.clock.now(), seconds, error, packed),
            )
