"""DB 주석에서 데이터 사전(docs/data_dictionary.md)을 만든다.

    python -m kbo_db.dictionary

설명은 sql/migrations의 COMMENT에만 적는다. 설명이 없는 표나 열이 있으면 만들지 않고 멈춘다.
"""

from kbo_db.config import ROOT
from kbo_db.db import connect

OUT = ROOT / "docs" / "data_dictionary.md"
SCHEMAS = {
    "kbo": "KBO 시즌 기록",
    "statcast": "MLB 투구 데이터 (업체 A)",
    "vendor_b": "업체 B의 합성 데이터와 연결",
    "mart": "조회용 요약",
    "ops": "실행·품질·장애 기록",
    "public": "스키마 변경 이력",
}
QUERY = """
    SELECT n.nspname, c.relname, c.relkind::text, obj_description(c.oid, 'pg_class'), a.attname,
           format_type(a.atttypid, a.atttypmod), a.attnotnull, col_description(c.oid, a.attnum),
           COALESCE(a.attnum = ANY(k.conkey), false)
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace JOIN pg_attribute a ON a.attrelid = c.oid
    LEFT JOIN pg_constraint k ON k.conrelid = c.oid AND k.contype = 'p'
    WHERE n.nspname = ANY(%s) AND c.relkind IN ('r', 'p', 'v') AND NOT c.relispartition
      AND a.attnum > 0 AND NOT a.attisdropped
    ORDER BY array_position(%s, n.nspname::text), c.relkind = 'v', c.relname, a.attnum"""
LINEAGE = """```mermaid
flowchart LR
    KR[KBO 기록실 원본] -->|kbo.load| K[kbo.* 기록 표] --> KV[kbo.v_* 뷰]
    A[업체 A CSV] -->|collect_a, load_a| SP[statcast.pitches]
    A -->|load_a| SG[statcast.games, players]
    B[업체 B JSON, 합성] -->|collect_b, load_b| BP[vendor_b.pitches, players]
    BP -->|link_b| BL[vendor_b.player_links, pitch_links]
    SP -->|link_b| BL --> VP[vendor_b.v_paired]
    SP -->|summarize| M[mart.pitch_counts, pitcher_games]
    M -->|report| R[mart.reports]
    SP --> PA[statcast.v_plate_appearances] -->|metrics| MT[mart.run_expectancy, woba_*, team_woba]
    MT --> X
    KV --> X[공개 화면의 집계 파일]
    SP -->|export_public| X
```"""


def missing(conn) -> list[str]:
    rows = conn.execute(QUERY, (list(SCHEMAS), list(SCHEMAS))).fetchall()
    tables = {f"{r[0]}.{r[1]}" for r in rows if not r[3]}
    return sorted(tables) + [f"{r[0]}.{r[1]}.{r[4]}" for r in rows if not r[7]]


def markdown(conn) -> str:
    rows = conn.execute(QUERY, (list(SCHEMAS), list(SCHEMAS))).fetchall()
    out = [
        "# 데이터 사전", "",
        "`python -m kbo_db.dictionary`가 DB 주석에서 만드는 파일이다. 설명을 고치려면 새 마이그레이션에 `COMMENT`를 추가한다.",
        "", "## 데이터가 만들어지는 순서", "", LINEAGE,
    ]  # fmt: skip
    schema = table = None
    for s, t, kind, about, column, typ, required, text, key in rows:
        if s != schema:
            out += ["", f"## {s} — {SCHEMAS[s]}"]
            schema = s
        if (s, t) != table:
            meaning, source, step = about.split(" | ")
            out += ["", f"### {s}.{t}{' (뷰)' if kind == 'v' else ''}", "", f"한 행: {meaning}  "]
            out += [f"출처: {source} · 만드는 단계: {step}", "", "| 열 | 타입 | 필수 | 뜻 |", "|---|---|:-:|---|"]
            table = (s, t)
        name = f"**{column}**" if key else column
        out.append(f"| {name} | {typ} | {'✓' if required else ''} | {text} |")
    return "\n".join([*out, "", "굵은 글씨는 기본 키다. 뷰의 열은 필수 여부가 표시되지 않는다."]) + "\n"


if __name__ == "__main__":
    with connect() as db:
        if gaps := missing(db):
            raise SystemExit("설명이 없음: " + ", ".join(gaps))
        OUT.write_text(markdown(db))
        print(OUT.relative_to(ROOT))
