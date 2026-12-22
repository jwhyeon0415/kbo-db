"""자동 실행기. 한 시간마다 할 일을 스스로 찾는다.

- 12:00 경기 전 점검
- 다음 날 03:00부터: 끝나지 않은 날짜를 찾아 처리. 실패한 날짜는 1시간 뒤 실패한 단계부터 다시
- 04:00 최근 3일 파일을 다시 받아 바뀐 날짜를 찾기
- 06:00 백업
"""

import shutil
from datetime import date, timedelta

from kbo_db import backup
from kbo_db.daily import steps
from kbo_db.daily.clock import HOME, at
from kbo_db.daily.engine import Busy, Engine, NotYet

LOOKBACK = 3
GIVE_UP = 14  # 이만큼 지나도 끝나지 않으면 사람이 봐야 한다


class Runner:
    def __init__(self, context: steps.Context, start: date, end: date, backup_url: str | None = None, backup_every=1):
        self.ctx, self.start, self.end = context, start, end
        self.engine = Engine(steps.STEPS, context.state, context.clock)
        self.backup_url, self.backup_every = backup_url, backup_every

    def log(self, text: str) -> None:
        print(f"[{self.ctx.clock.now().astimezone(HOME):%m-%d %H:%M}] {text}", flush=True)

    def pending(self, now) -> list[date]:
        """처리할 때가 된, 끝나지 않은 날짜. 실행기가 며칠 꺼져 있었어도 빠진 날짜가 모두 나온다."""
        last = min(self.end, (now - timedelta(hours=3)).astimezone(HOME).date() - timedelta(days=1))
        known = {
            d: (s, r)
            for d, s, r in self.ctx.state.execute("SELECT game_date, status, clock_retry_at FROM ops.daily_runs")
        }
        days = [self.start + timedelta(days=i) for i in range((last - self.start).days + 1)]
        return [
            d for d in days if d not in known or (known[d][0] != "success" and (not known[d][1] or known[d][1] <= now))
        ]

    def process(self, day: date) -> None:
        try:
            status = self.engine.run_day(day, self.ctx)
        except Busy:
            self.log(f"{day} 다른 실행기가 처리 중")
            return
        if status == "success":
            self.ctx.resolve(day, ("error", "interrupted"), "실패한 단계부터 다시 실행해 끝냄")
        rows = self.ctx.state.execute(
            "SELECT step, status, error FROM ops.step_runs WHERE game_date = %s ORDER BY position", (day,)
        ).fetchall()
        stopped = next((f" · {n}: {e}" for n, s, e in rows if s in ("failed", "waiting") and e), "")
        self.log(f"{day} {status} ({sum(s in ('success', 'skipped') for _, s, _ in rows)}/{len(rows)}단계){stopped}")

    def recheck(self, now) -> None:
        """이미 끝낸 날짜의 파일이 그사이 바뀌었는지 본다. 바뀐 날짜만 적재부터 다시 처리한다."""
        today = now.astimezone(HOME).date()
        rows = self.ctx.state.execute(
            "SELECT r.game_date, l.sha256, b.result->>'sha256' FROM ops.daily_runs r"
            " JOIN statcast.loaded_days l USING (game_date)"
            " LEFT JOIN ops.step_runs b ON b.game_date = r.game_date AND b.step = 'collect_b' AND b.status = 'success'"
            " WHERE r.status = 'success' AND r.game_date >= %s ORDER BY 1",
            (today - timedelta(days=LOOKBACK + 1),),
        ).fetchall()
        for day, sha_a, sha_b in rows:
            changed = []
            try:
                if steps.fetch_a(self.ctx, day)["sha256"] != sha_a:
                    changed.append("load_a")
                if sha_b and steps.fetch_b(self.ctx, day)["sha256"] != sha_b:
                    changed.append("collect_b")
            except NotYet as e:
                self.log(f"{day} 다시 확인하지 못함: {e}")
            except Exception as e:  # 다시 확인하는 일이 실패해도 새 날짜 처리는 계속한다. 내일 또 확인한다
                self.log(f"{day} 다시 확인 실패: {type(e).__name__}: {e}")
            if changed:
                self.log(f"{day} 업체 파일이 바뀜 → {', '.join(changed)}부터 다시 처리")
                self.engine.reset(day, *changed)
                self.process(day)

    def precheck(self, now) -> None:
        """경기 전 점검. 결과를 지표로 남기고 문제가 있으면 장애로 기록한다."""
        today = now.astimezone(HOME).date()
        used, limit, size = self.ctx.state.execute(
            "SELECT (SELECT count(*) FROM pg_stat_activity)::float8, current_setting('max_connections')::float8,"
            " pg_database_size(current_database())::float8"
        ).fetchone()
        unfinished = self.ctx.state.execute(
            "SELECT count(*) FROM ops.daily_runs WHERE status <> 'success' AND game_date < %s", (today,)
        ).fetchone()[0]
        started = self.start + timedelta(days=1) < today
        last = self.ctx.state.execute("SELECT max(clock_at) FROM ops.backups").fetchone()[0]
        since = (now - last).total_seconds() / 3600 if last else None
        odd = steps.save_metrics(
            self.ctx, today, "precheck",
            [
                ("unfinished_days", unfinished, None, 0),
                ("connection_use", used / limit, None, 0.8),
                ("db_size_mb", size / 1e6, None, None),
                ("disk_free_gb", shutil.disk_usage(self.ctx.root).free / 1e9, 5, None),
                ("hours_since_backup", since, None, 24 * self.backup_every + 12 if self.backup_url else None),
            ],
        )  # fmt: skip
        if odd and started:
            self.log("경기 전 점검: " + ", ".join(f"{m[2]} = {m[3]:.3g}" for m in odd))

    def tick(self, now) -> None:
        local = now.astimezone(HOME)
        if local.hour == 12:
            self.precheck(now)
        for day in self.pending(now):
            self.process(day)
        if local.hour == 4:
            self.recheck(now)
        if self.backup_url and local.hour == 6 and (local.date() - self.start).days % self.backup_every == 0:
            got = backup.backup(self.backup_url, self.ctx.root / "backup", now, check=False)
            self.log(f"백업 {got['bytes'] / 1e6:.1f}MB, {got['dump_seconds']}초")

    def finished(self, now) -> bool:
        done = self.ctx.state.execute(
            "SELECT count(*) FROM ops.daily_runs WHERE status = 'success' AND game_date BETWEEN %s AND %s",
            (self.start, self.end),
        ).fetchone()[0]
        return done == (self.end - self.start).days + 1 and now >= at(self.end, 7, plus_days=LOOKBACK + 1)

    def run(self) -> None:
        now = self.ctx.clock.now()
        while not self.finished(now):
            if now > at(self.end, 0, plus_days=GIVE_UP):
                raise RuntimeError(f"마지막 경기 뒤 {GIVE_UP}일이 지나도 끝나지 않은 날짜: {self.pending(now)}")
            self.tick(now)
            # 다음 정각까지 기다린다. 처리하다 시간이 지났으면 지나간 시각의 일을 건너뛰지 않고 차례로 한다
            now = (now + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
            self.ctx.clock.sleep_until(now)
        self.log("모든 날짜를 처리하고 다시 확인하는 기간까지 끝남")
