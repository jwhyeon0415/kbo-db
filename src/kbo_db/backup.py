"""백업과 복구 확인.

    python -m kbo_db.backup            # 백업하고, 새 DB에 복구해 원본과 대조
    python -m kbo_db.backup --keep 7   # 최근 7개만 남기기

백업이 있다는 것만으로는 부족하다. 실제로 복구해 표마다 행 수와 내용 해시가 같은지 본다.
"""

import argparse
import os
import re
import shutil
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path

from psycopg import conninfo, sql
from psycopg.types.json import Jsonb

from kbo_db.config import DATA_DIR
from kbo_db.db import connect

BACKUP_DIR = Path(os.environ.get("BACKUP_DIR", DATA_DIR / "backup"))
CONTAINER = os.environ.get("PG_CONTAINER", "kbo-db-postgres")
KEEP = 7


def tool(name: str, url: str, *args: str) -> tuple[list[str], dict]:
    """pg_dump·pg_restore 실행 명령. 컴퓨터에 17 이상이 없으면 DB 컨테이너 안의 것을 쓴다."""
    info = conninfo.conninfo_to_dict(url)
    env = os.environ | {"PGPASSWORD": str(info.get("password", ""))}
    if found := shutil.which(name):
        version = subprocess.run([found, "--version"], capture_output=True, text=True).stdout
        if int(re.search(r"(\d+)", version)[1]) >= 17:
            target = ["-h", str(info["host"]), "-p", str(info.get("port", 5432)), "-U", str(info["user"])]
            return [found, *target, "-d", str(info["dbname"]), *args], env
    return ["docker", "exec", "-i", CONTAINER, name, "-U", str(info["user"]), "-d", str(info["dbname"]), *args], env


def run(command: tuple[list[str], dict], **files) -> float:
    started = time.perf_counter()
    done = subprocess.run(command[0], env=command[1], stderr=subprocess.PIPE, **files)
    if done.returncode:
        raise RuntimeError(f"{command[0][0]} 실패: {done.stderr.decode()[-500:]}")
    return time.perf_counter() - started


def dump(url: str, path: Path) -> float:
    """임시 이름으로 쓰고 끝나면 이름을 바꾼다. 끊긴 백업이 정상 백업으로 보이지 않는다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    with part.open("wb") as f:
        seconds = run(tool("pg_dump", url, "--format=custom", "--compress=zstd:3"), stdout=f)
    os.replace(part, path)
    return seconds


def fingerprint(url: str) -> dict[str, list]:
    """표마다 [행 수, 내용 해시]. 해시를 더하므로 행의 저장 순서와 무관하다."""
    with connect(url) as conn:
        tables = conn.execute(
            "SELECT schemaname, tablename FROM pg_tables WHERE schemaname NOT IN ('pg_catalog', 'information_schema')"
            " ORDER BY 1, 2"
        ).fetchall()
        return {
            f"{s}.{t}": [
                str(v)
                for v in conn.execute(
                    sql.SQL("SELECT count(*), COALESCE(sum(hashtextextended(x::text, 0)), 0) FROM {} x").format(
                        sql.Identifier(s, t)
                    )
                ).fetchone()
            ]
            for s, t in tables
        }


def restore(url: str, path: Path, name: str) -> tuple[str, float]:
    """새 DB를 만들어 복구한다. (복구한 DB 주소, 걸린 시간). 이미 있는 DB에는 덮어쓰지 않는다."""
    with connect(url, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(name)))
    target = conninfo.make_conninfo(url, dbname=name)
    with path.open("rb") as f:
        seconds = run(tool("pg_restore", target, "--exit-on-error"), stdin=f, stdout=subprocess.DEVNULL)
    return target, seconds


def drop(url: str, name: str) -> None:
    with connect(url, autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))


def prune(directory: Path, dbname: str, keep: int = KEEP) -> list[str]:
    """이 DB의 백업을 이름(시각)순으로 최근 keep개만 남긴다. 같은 폴더에 있는 다른 DB의 백업은 건드리지 않는다."""
    mine = [p for p in directory.glob("*.dump") if re.fullmatch(re.escape(dbname) + r"_\d{8}T\d{6}\.dump", p.name)]
    old = sorted(mine)[:-keep] if keep else []
    for path in old:
        path.unlink()
    return [p.name for p in old]


def verify(url: str, path: Path) -> dict:
    """복구한 DB가 지금의 원본과 같은지 표마다 대조하고, 확인용 DB는 지운다."""
    name = f"{conninfo.conninfo_to_dict(url)['dbname']}_restore_{os.getpid()}"
    try:
        target, seconds = restore(url, path, name)
        before, after = fingerprint(url), fingerprint(target)
    finally:
        drop(url, name)
    different = sorted(t for t in before.keys() | after.keys() if before.get(t) != after.get(t))
    return {
        "restore_seconds": round(seconds, 2),
        "tables": len(before),
        "rows": sum(int(n) for n, _ in before.values()),
        "different": different,
    }


def backup(
    url: str, directory: Path = BACKUP_DIR, now: datetime | None = None, check: bool = True, keep: int = KEEP
) -> dict:
    now = now or datetime.now(UTC)
    name = conninfo.conninfo_to_dict(url)["dbname"]
    path = directory / f"{name}_{now:%Y%m%dT%H%M%S}.dump"
    seconds = dump(url, path)
    result = {"file": path.name, "bytes": path.stat().st_size, "dump_seconds": round(seconds, 2)}
    if check:  # 백업 이력을 적기 전에 대조해야 원본과 백업이 같은 상태다
        result |= verify(url, path)
    with connect(url) as conn:
        conn.execute(
            "INSERT INTO ops.backups VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (path.name, now, result["bytes"], result["dump_seconds"], result.get("restore_seconds"),
             not result["different"] if check else None, Jsonb(result)),
        )  # fmt: skip
    result["removed"] = prune(directory, name, keep)
    return result


def main() -> None:
    from kbo_db.config import DATABASE_URL

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--keep", type=int, default=KEEP)
    ap.add_argument("--no-check", action="store_true", help="복구 확인을 하지 않음")
    args = ap.parse_args()
    result = backup(DATABASE_URL, check=not args.no_check, keep=args.keep)
    print(result)
    raise SystemExit(1 if result.get("different") else 0)


if __name__ == "__main__":
    main()
