"""DB 연결, 스키마 적용, 멱등 적재 도구."""

from contextlib import contextmanager

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from kbo_db.config import DATABASE_URL, SQL_DIR


def connect(url: str | None = None, **kwargs) -> psycopg.Connection:
    return psycopg.connect(url or DATABASE_URL, **kwargs)


def apply_schema(conn: psycopg.Connection) -> None:
    for path in sorted((SQL_DIR / "schema").glob("*.sql")):
        conn.execute(path.read_text())
    conn.commit()


@contextmanager
def load_run(conn: psycopg.Connection, pipeline: str):
    """적재 이력 한 줄. 적재가 실패하면 기록 표는 되돌리고 실패했다는 사실만 남긴다."""
    run_id = conn.execute("INSERT INTO ops.load_runs (pipeline) VALUES (%s) RETURNING run_id", (pipeline,)).fetchone()[
        0
    ]
    conn.commit()
    changes: dict = {}
    try:
        yield run_id, changes
        conn.execute(
            "UPDATE ops.load_runs SET status = 'success', finished_at = clock_timestamp(), changes = %s"
            " WHERE run_id = %s",
            (Jsonb(changes), run_id),
        )
        conn.commit()
    except BaseException as e:
        conn.rollback()
        conn.execute(
            "UPDATE ops.load_runs SET status = 'failed', finished_at = clock_timestamp(), error = %s WHERE run_id = %s",
            (f"{type(e).__name__}: {e}"[:2000], run_id),
        )
        conn.commit()
        raise


def copy_rows(conn, table: sql.Composable, columns: list[str], rows) -> int:
    n = 0
    stmt = sql.SQL("COPY {} ({}) FROM STDIN").format(table, sql.SQL(", ").join(map(sql.Identifier, columns)))
    with conn.cursor() as cur, cur.copy(stmt) as copy:
        for row in rows:
            copy.write_row(row)
            n += 1
    return n


def sync(conn, table: str, key: list[str], columns: list[str], rows) -> dict[str, int]:
    """표의 내용을 rows와 같게 만든다. 바뀐 행만 쓰므로 같은 입력을 다시 넣으면 변경이 0이다."""
    schema, name = table.split(".")
    target = sql.Identifier(schema, name)
    stage = sql.Identifier(f"stage_{name}")
    everything = [*key, *columns]
    cols = sql.SQL(", ").join(map(sql.Identifier, everything))
    conn.execute(
        sql.SQL("CREATE TEMP TABLE {} ON COMMIT DROP AS SELECT {} FROM {} WITH NO DATA").format(stage, cols, target)
    )
    copy_rows(conn, stage, everything, rows)
    match = sql.SQL(" AND ").join(sql.SQL("t.{0} = s.{0}").format(sql.Identifier(k)) for k in key)
    deleted = conn.execute(
        sql.SQL("DELETE FROM {} t WHERE NOT EXISTS (SELECT 1 FROM {} s WHERE {})").format(target, stage, match)
    ).rowcount
    updated = 0
    if columns:
        updated = conn.execute(
            sql.SQL("UPDATE {} t SET {} FROM {} s WHERE {} AND ({}) IS DISTINCT FROM ({})").format(
                target,
                sql.SQL(", ").join(sql.SQL("{0} = s.{0}").format(sql.Identifier(c)) for c in columns),
                stage,
                match,
                sql.SQL(", ").join(sql.SQL("t.{}").format(sql.Identifier(c)) for c in columns),
                sql.SQL(", ").join(sql.SQL("s.{}").format(sql.Identifier(c)) for c in columns),
            )
        ).rowcount
    inserted = conn.execute(
        sql.SQL("INSERT INTO {0} ({1}) SELECT {1} FROM {2} s WHERE NOT EXISTS (SELECT 1 FROM {0} t WHERE {3})").format(
            target, cols, stage, match
        )
    ).rowcount
    total = conn.execute(sql.SQL("SELECT count(*) FROM {}").format(target)).fetchone()[0]
    return {"inserted": inserted, "updated": updated, "deleted": deleted, "total": total}
