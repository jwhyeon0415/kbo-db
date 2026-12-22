"""sql/queries의 쿼리를 실행해 표로 출력한다.

python -m kbo_db.query 03 --season 2022
"""

import argparse

from kbo_db.config import SQL_DIR
from kbo_db.db import connect


def find(prefix: str):
    paths = sorted((SQL_DIR / "queries").glob(f"{prefix}*.sql"))
    if len(paths) != 1:
        raise SystemExit(f"쿼리를 하나로 정할 수 없음: {prefix} → {[p.name for p in paths]}")
    return paths[0]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("query", help="파일 이름 앞부분 (예: 03)")
    ap.add_argument("--season", type=int, default=2022)
    args = ap.parse_args()
    text = find(args.query).read_text()
    print(text.split("\n", 1)[0])
    with connect() as conn:
        cur = conn.execute(text, {"season": args.season} if "%(season)s" in text else None)
        print(" | ".join(c.name for c in cur.description))
        for row in cur:
            print(" | ".join("" if v is None else str(v) for v in row))


if __name__ == "__main__":
    main()
