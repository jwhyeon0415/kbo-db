"""2022년 그래프 값 추출과 비교. 저장소의 CSV와 만든 html로 검사하므로 PostgreSQL이 없어도 된다."""

import json

from kbo_db.viz2022 import extract, is_same, read


def page(*series) -> str:
    return (
        f"<script>/* Plotly.newPlot( 설명 */</script><script>Plotly.newPlot('id', {json.dumps(series)}, {{}})</script>"
    )


def test_extract_reads_values_and_skips_duplicates(tmp_path):
    for folder in ("seson_rank_html", "team_subs_html"):
        (tmp_path / folder).mkdir()
    (tmp_path / "seson_rank_html/2011.html").write_text(page({"name": "AVG", "x": [1, 2], "y": [0.26711, None]}))
    (tmp_path / "seson_rank_html/2011.png.html").write_text(page({"name": "AVG", "x": [1], "y": [9]}))
    (tmp_path / "team_subs_html/두산.html").write_text(page({"name": "SB%", "x": ["2002"], "y": [63.93333]}))
    rows, files = extract(tmp_path)
    assert files == 2
    assert rows == [
        {"view": "season", "grp": "main", "metric": "avg", "value": 0.2671, "season": 2011, "rank": 1},
        {"view": "team", "grp": "subs", "metric": "sb_pct", "value": 63.9333, "team": "두산", "season": 2002},
    ]


def test_stored_values_cover_every_chart():
    rows = read()
    charts = {(r["view"], r["grp"], r["season"] if r["view"] == "season" else r["team"]) for r in rows}
    assert len(charts) == 75
    # 2011년은 공동 6위라 7위가 없다. 팀·시즌은 186개, 순위로 묶으면 185개.
    assert sum(r["view"] == "season" and r["metric"] == "avg" for r in rows) == 185 * 2
    assert sum(r["view"] == "team" and r["metric"] == "avg" for r in rows) == 186 * 2


def test_is_same_uses_rounding_tolerance():
    assert is_same("avg", 0.2671, 0.2675)
    assert not is_same("avg", 0.2671, 0.2701)
    assert not is_same("sba", 122, 121)
    assert not is_same("sba", 122, None)
