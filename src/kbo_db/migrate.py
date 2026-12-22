"""번호가 붙은 SQL 파일로 스키마를 바꾸고 이력을 남긴다.

    python -m kbo_db.migrate              # 아직 적용하지 않은 변경을 차례로 적용
    python -m kbo_db.migrate --to 3       # 3번까지만 남기고 되돌리기 (또는 3번까지만 적용)
    python -m kbo_db.migrate --status

파일 하나가 한 트랜잭션이다. 이미 적용한 파일의 내용이 달라지면 멈춘다. 고칠 것은 새 번호로 추가한다.
"""

import argparse
import hashlib
from pathlib import Path

from kbo_db.config import SQL_DIR

DIR = SQL_DIR / "migrations"
LOCK = 715_001  # 두 프로세스가 동시에 적용하지 않게 하는 잠금 번호


class MigrationError(Exception):
    pass


def files(directory: Path = DIR) -> dict[int, Path]:
    found = {int(p.name[:4]): p for p in directory.glob("[0-9]*.sql") if not p.name.endswith(".down.sql")}
    if sorted(found) != list(range(1, len(found) + 1)):
        raise MigrationError(f"번호가 이어지지 않음: {sorted(found)}")
    return dict(sorted(found.items()))


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def applied(conn) -> dict[int, tuple[str, str]]:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS public.schema_migrations (version integer PRIMARY KEY, name text NOT NULL,"
        " sha256 text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())"
    )
    rows = conn.execute("SELECT version, name, sha256 FROM public.schema_migrations ORDER BY version").fetchall()
    return {v: (n, s) for v, n, s in rows}


def migrate(conn, to: int | None = None, directory: Path = DIR) -> list[str]:
    """to까지 적용하거나 되돌린다. 한 일을 '+0004_daily', '-0004_daily'처럼 돌려준다."""
    available = files(directory)
    target = len(available) if to is None else to
    if not 0 <= target <= len(available):
        raise MigrationError(f"없는 번호: {target}")
    conn.commit()
    conn.execute("SELECT pg_advisory_lock(%s)", (LOCK,))
    done = []
    try:
        history = applied(conn)
        for version, (name, sha256) in history.items():
            if version not in available:
                raise MigrationError(f"적용한 파일이 없어짐: {name}")
            if digest(available[version]) != sha256:
                raise MigrationError(f"적용한 뒤 내용이 바뀜: {name}")
        for version, path in available.items():
            if version not in history and version <= target:
                conn.execute(path.read_text())
                conn.execute(
                    "INSERT INTO public.schema_migrations (version, name, sha256) VALUES (%s, %s, %s)",
                    (version, path.stem, digest(path)),
                )
                conn.commit()
                done.append(f"+{path.stem}")
        for version in sorted(history, reverse=True):
            if version > target:
                path = available[version]
                conn.execute(path.with_name(f"{path.stem}.down.sql").read_text())
                conn.execute("DELETE FROM public.schema_migrations WHERE version = %s", (version,))
                conn.commit()
                done.append(f"-{path.stem}")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.execute("SELECT pg_advisory_unlock(%s)", (LOCK,))
        conn.commit()
    return done


def main() -> None:
    from kbo_db.db import connect
    from kbo_db.roles import apply_roles

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--to", type=int)
    ap.add_argument("--status", action="store_true")
    args = ap.parse_args()
    with connect() as conn:
        if args.status:
            history = applied(conn)
            for version, path in files().items():
                print("적용됨  " if version in history else "대기 중", path.stem)
        else:
            print("\n".join(migrate(conn, args.to)) or "바꿀 것 없음")
            if args.to is None:
                apply_roles(conn)


if __name__ == "__main__":
    main()
