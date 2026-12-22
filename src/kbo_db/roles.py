"""DB 역할. 적재는 쓰기, 조회는 읽기만 할 수 있고 표 구조는 관리자만 바꾼다.

    python -m kbo_db.roles

로그인 계정을 만들지 않고 역할만 만든다. 접속할 때 `-c role=kbo_reader`처럼 역할을 골라 쓴다.
"""

import psycopg
from psycopg import sql

SCHEMAS = ["kbo", "ops", "statcast", "vendor_b", "mart"]
READER, LOADER = "kbo_reader", "kbo_loader"


def apply_roles(conn) -> None:
    """현재 DB의 표에 권한을 준다. 여러 번 실행해도 결과가 같다."""
    for role in (READER, LOADER):
        try:
            with conn.transaction():
                conn.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(role)))
        except (psycopg.errors.DuplicateObject, psycopg.errors.UniqueViolation):
            pass  # 역할은 서버 전체가 함께 쓴다. 다른 DB에서 이미 만들었다
    schemas = sql.SQL(", ").join(map(sql.Identifier, SCHEMAS))
    for role, rights in ((READER, "SELECT"), (LOADER, "SELECT, INSERT, UPDATE, DELETE, MAINTAIN")):
        name = sql.Identifier(role)
        conn.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(schemas, name))
        conn.execute(sql.SQL("GRANT {} ON ALL TABLES IN SCHEMA {} TO {}").format(sql.SQL(rights), schemas, name))
        # 앞으로 만드는 표에도 같은 권한
        conn.execute(
            sql.SQL("ALTER DEFAULT PRIVILEGES IN SCHEMA {} GRANT {} ON TABLES TO {}").format(
                schemas, sql.SQL(rights), name
            )
        )
    # 적재 이력과 정정 이력은 적재 역할도 지울 수 없다
    conn.execute(sql.SQL("REVOKE DELETE ON ops.corrections, ops.step_attempts FROM {}").format(sql.Identifier(LOADER)))
    conn.commit()


def as_role(role: str) -> dict:
    """connect()에 넘길 옵션"""
    return {"options": f"-c role={role}"}


if __name__ == "__main__":
    from kbo_db.db import connect

    with connect() as conn:
        apply_roles(conn)
    print("권한을 적용했습니다")
