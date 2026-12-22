"""단계 하나를 프로세스 하나로 실행한다. Airflow처럼 순서와 재시도를 바깥에서 맡을 때 쓴다.

자동 실행기(runner)와 같은 단계 함수를 부른다. 다른 점은 두 가지다.
- 끝난 단계와 재시도 횟수를 ops.step_runs가 아니라 바깥 도구가 기억한다.
- 바깥 도구는 실패한 단계만 다시 부른다. 받은 자료가 잘못된 경우에는 자료부터 새로 받아야 하므로,
  다시 부를 때 수집 단계부터 이 단계까지를 이어서 실행한다.
"""

from datetime import date, timedelta

from kbo_db.daily import steps
from kbo_db.daily.clock import at
from kbo_db.daily.engine import NotYet, Skip
from kbo_db.daily.runner import LOOKBACK

ORDER = [s.name for s in steps.STEPS]
BY_NAME = {s.name: s for s in steps.STEPS}


def following(name: str) -> list[str]:
    """이 단계와, 이 단계의 결과를 쓰는 뒤 단계"""
    found = {name}
    for step in steps.STEPS:
        if found & set(step.needs):
            found.add(step.name)
    return [n for n in ORDER if n in found]


def leading_to(name: str) -> list[str]:
    """이 단계의 자료를 받는 단계부터 이 단계까지"""
    source = BY_NAME[name].source
    if not source:
        return [name]
    needed = {name}
    for step in reversed(steps.STEPS):
        if step.name in needed:
            needed |= set(step.needs)
    return [n for n in following(source) if n in needed]


def call(ctx: steps.Context, day: date, name: str) -> dict:
    try:
        return BY_NAME[name].run(ctx, day)
    except Skip:
        raise
    except Exception as e:
        ctx.conn.rollback()
        if not isinstance(e, NotYet):
            ctx.failed(day, name, e)
        raise


def run_step(ctx: steps.Context, day: date, name: str, attempt: int = 1) -> dict:
    """attempt가 2 이상이면 앞의 시도가 실패한 것이다. 가상 시계에서는 한 시간 뒤에 다시 하는 것과 같다."""
    ctx.clock.sleep_until(at(day, 3, plus_days=1))
    ctx.state.execute("INSERT INTO ops.daily_runs (game_date) VALUES (%s) ON CONFLICT DO NOTHING", (day,))
    if attempt == 1:
        return call(ctx, day, name)
    ctx.clock.sleep(3600)
    if ctx.state.execute("SELECT 1 FROM ops.load_runs WHERE status = 'running'").fetchone() and name == "load_a":
        ctx.interrupted(day, name)
    for one in leading_to(name):
        result = call(ctx, day, one)
    ctx.resolve(day, ("error", "interrupted"), "실패한 단계를 다시 실행해 끝냄")
    return result


def recheck(ctx: steps.Context, day: date) -> list[str]:
    """그날 처리가 끝난 뒤, 최근 날짜의 업체 A 파일이 바뀌었으면 적재부터 다시 처리한다. 다시 처리한 날짜를 돌려준다."""
    ctx.clock.sleep_until(at(day, 4, plus_days=1))
    rows = ctx.state.execute(
        "SELECT game_date, sha256 FROM statcast.loaded_days JOIN ops.daily_runs USING (game_date)"
        " WHERE game_date BETWEEN %s AND %s ORDER BY 1",
        (day - timedelta(days=LOOKBACK), day),
    ).fetchall()
    changed = []
    for past, sha256 in rows:
        if steps.fetch_a(ctx, past)["sha256"] == sha256:
            continue
        for name in following("load_a"):
            try:
                call(ctx, past, name)
            except Skip:
                pass
        changed.append(str(past))
    return changed
