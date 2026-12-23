"""공개용 API와 공개 범위. 저장소에 있는 public.sqlite를 그대로 검사하므로 PostgreSQL이 없어도 된다."""

import importlib.util
import json
import re
import sqlite3
from itertools import pairwise

import pytest
from fastapi.testclient import TestClient

from kbo_db.config import ROOT
from kbo_db.daily.steps import STEPS
from kbo_db.experiments import EXPERIMENTS, compare
from kbo_db.experiments_report import NOTES, markdown
from kbo_db.export_public import EXPORTS, REPORT_TABLES, VIRTUAL_TABLES, export
from kbo_db.metrics import RULES

DB = ROOT / "public_api" / "public.sqlite"
spec = importlib.util.spec_from_file_location("public_app", ROOT / "public_api" / "app.py")
public_app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(public_app)


@pytest.fixture(scope="module")
def client():
    return TestClient(public_app.app)


def test_public_file_has_only_team_level_tables():
    with sqlite3.connect(DB) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        columns = {c[1] for t in tables for c in conn.execute(f"PRAGMA table_info({t})")}
    assert tables == set(EXPORTS) | REPORT_TABLES | VIRTUAL_TABLES | {"viz2022"}
    assert not {c for c in columns if any(w in c for w in ("player", "pitcher_id", "batter", "mlbam"))}


def test_public_endpoints(client):
    assert client.get("/health").json()["tables"]["kbo.team_seasons"] == 333
    top = client.get("/seasons/2022/standings").json()
    assert [r["regular_rank"] for r in top] == list(range(1, 11))
    doosan = client.get("/franchises/1/seasons").json()
    assert (doosan[0]["team"], doosan[-1]["team"], len(doosan)) == ("OB", "두산", 41)
    for season in (2024, 2025, 2026):
        mix = client.get("/statcast/pitch-mix", params={"season": season}).json()
        assert sum(r["usage_pct"] for r in mix) == pytest.approx(100, abs=0.5)
    assert client.get("/quality").json()
    assert client.get("/없는화면").status_code in (404, 422)
    assert client.get("/seasons/1900/standings").status_code == 404
    assert client.get("/players/1").status_code == 404
    assert "max-age=0, s-maxage" in client.get("/teams").headers["cache-control"]


def test_service_pages_share_one_layout(client):
    for path in ("/", "/matchup", "/ops", "/analysis", "/metrics", "/about"):
        page = client.get(path)
        assert page.status_code == 200 and page.text.count('aria-current="page"') == 1
        assert "{{" not in page.text and 'href="/dev"' in page.text
    for path, kind in (("/app.css", "text/css"), ("/app.js", "text/javascript")):
        assert client.get(path).headers["content-type"].startswith(kind)
    assert client.get("/app.txt").status_code == 422


def test_first_version_stays_as_development_record(client):
    for path in ("/dev", "/dev/matchup", "/dev/pipeline", "/dev/analysis", "/dev/viz2022"):
        page = client.get(path)
        assert page.status_code == 200 and page.text.count('aria-current="page"') == 1
        assert "개발 기록</title>" in page.text and '<a href="/">서비스 화면으로 돌아가기</a>' in page.text
        assert not re.findall(r'href="/(?:matchup|pipeline|analysis|viz2022)"', page.text)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("/?day=2026-09-20", "/ops?day=2026-09-20"),
        ("/?day=//example.com", "/ops?day=%2F%2Fexample.com"),
        ("/pipeline", "/dev/pipeline"),
        ("/viz2022?view=team&team=두산", "/dev/viz2022?view=team&team=%EB%91%90%EC%82%B0"),
    ],
)
def test_old_addresses_still_open(client, old, new):
    answer = client.get(old, follow_redirects=False)
    assert (answer.status_code, answer.headers["location"]) == (307, new)
    assert client.get(old).status_code == 200


def test_swagger_examples_can_be_run_as_they_are(client):
    doc = client.get("/openapi.json").json()
    for path, methods in doc["paths"].items():
        params = methods["get"].get("parameters", [])
        # 선택지가 정해진 값은 Swagger가 첫 항목을 고른다
        values = {p["name"]: p.get("example", p["schema"].get("enum", [None])[0]) for p in params}
        assert not [p["name"] for p in params if p["required"] and values[p["name"]] is None], path
        query = {p["name"]: values[p["name"]] for p in params if p["in"] == "query" and values[p["name"]] is not None}
        assert client.get(path.format(**values), params=query).status_code == 200, path


def test_operation_record_matches_the_reports(client):
    summary = client.get("/ops/summary").json()
    for mode in ("demo", "season"):
        original = json.loads((ROOT / "reports" / f"scenario_{mode}.json").read_text())["summary"]
        assert (summary[mode]["pitches"], summary[mode]["detected"]) == (original["pitches"], original["detected"])
        assert summary[mode]["same_as_original"] == 1 and summary[mode]["false_alarms"] == 0
    steps = client.get("/ops/steps").json()
    assert len(steps) == 14 * 9 and {s["status"] for s in steps} == {"success", "skipped"}
    assert {s["step"] for s in steps if s["status"] == "skipped"} <= {
        "collect_b",
        "load_b",
        "check_b",
        "link_b",
        "report",
    }
    assert len(client.get("/ops/incidents").json()) == summary["demo"]["detected"]
    assert all(q["ok"] == (q["low"] <= q["value"] <= q["high"]) for q in client.get("/ops/quality").json())


@pytest.mark.parametrize("source", ["/dev", "/app.js"])
def test_dashboard_shows_every_step_in_its_real_order(client, source):
    """데이터 운영과 첫 버전의 두 갈래(업체 A, 업체 B)에 모든 단계가 있고, 앞에 놓인 단계가 실제로 먼저 끝나야 하는 단계다."""
    page = client.get(source).text
    lanes = re.findall(r'\["업체 [AB]", \{(.+?)\}\]', page)
    shown = [re.findall(r"(\w+): \"", lane) for lane in lanes]
    needs = {s.name: s.needs for s in STEPS}
    assert len(shown) == 2 and sorted(shown[0] + shown[1]) == sorted(needs)
    for lane in shown:
        assert all(before in needs[after] for before, after in pairwise(lane))
    steps = client.get("/ops/steps").json()
    assert {s["step"] for s in steps} == set(needs)
    days = {s["game_date"] for s in steps}
    assert {i["game_date"] for i in client.get("/ops/incidents").json()} <= days
    # 고른 날마다 두 지표를 보여 주므로 빠진 날이 없어야 한다
    quality = {(q["game_date"], q["metric"]) for q in client.get("/ops/quality").json()}
    assert quality == {(d, m) for d in days for m in ("pitches_per_game", "fastball_speed")}


def test_experiments(client):
    rows = client.get("/experiments").json()
    assert [r["name"] for r in rows] == list(EXPERIMENTS) == list(NOTES)
    assert all(r["low"] <= r["median"] <= r["high"] for e in rows for r in e["results"] if r["unit"] == "s")
    saved = json.loads((ROOT / "reports" / "experiments.json").read_text())
    assert (ROOT / "reports" / "experiments.md").read_text() == markdown(saved)


def test_experiment_stops_when_methods_disagree():
    assert compare({"a": lambda: 1, "b": lambda: 1}, runs=2)["a"]["median"] >= 0
    with pytest.raises(SystemExit):
        compare({"a": lambda: 1, "b": lambda: 2}, runs=1)


def test_analysis(client):
    for season in (2024, 2025, 2026):
        where = client.get("/analysis/locations", params={"season": season, "pitch_type": "FF"}).json()
        assert 95 < sum(r["pct"] for r in where) <= 100.5
        counts = client.get("/analysis/counts", params={"season": season}).json()
        assert len({(r["balls"], r["strikes"]) for r in counts}) == 12
        assert sum(r["pct"] for r in counts) == pytest.approx(1200, abs=1)
        # 오른손 투수의 싱커는 포수가 볼 때 왼쪽(-)으로, 왼손은 오른쪽(+)으로 휜다
        side = {
            h: next(
                r["horizontal_in"]
                for r in client.get("/analysis/movement", params={"season": season, "p_throws": h}).json()
                if r["pitch_type"] == "SI"
            )
            for h in "RL"
        }
        assert side["R"] < 0 < side["L"]
    assert client.get("/analysis/locations", params={"season": 2026, "pitch_type": "ZZ"}).status_code == 404
    assert client.get("/analysis/counts", params={"season": 2020}).status_code == 422


def test_metrics_leave_missing_seasons_empty(client):
    coverage = client.get("/metrics/coverage").json()
    assert len(coverage) == 3 * 41
    can = {
        m: [r["season"] for r in coverage if r["metric"] == m and r["available"]]
        for m in ("fip", "babip", "pythagorean")
    }
    assert can["fip"] == list(range(1982, 2023)) and can["babip"] == can["pythagorean"] == list(range(2002, 2023))
    assert all((r["missing"] is None) == bool(r["available"]) for r in coverage)
    old, new = (client.get("/metrics/teams", params={"season": s}).json() for s in (2001, 2022))
    assert all(r["babip"] is None and r["pythagorean_pct"] is None and r["fip"] for r in old)
    doosan = next(r for r in new if r["team"] == "두산")
    assert (doosan["era"], doosan["fip"], doosan["pythagorean_pct"]) == (4.46, 4.42, 0.444)
    assert client.get("/metrics/teams", params={"season": 2023}).status_code == 422


def test_run_values_agree_with_the_source(client):
    for season in (2024, 2025, 2026):
        re = client.get("/metrics/run-expectancy", params={"season": season}).json()
        assert len(re) == 24 and max(re, key=lambda r: r["runs"])["bases"] == 7
        w = client.get("/metrics/woba", params={"season": season}).json()
        assert [r["result"] for r in w["weights"]] == ["BB", "HBP", "1B", "2B", "3B", "HR"]
        assert len(w["teams"]) == 30 and all(abs(t["woba"] - t["source_same_rule"]) <= 0.005 for t in w["teams"])
    checks = client.get("/metrics/checks").json()
    assert {(c["dataset"], c["rule"], c["severity"]) for c in checks} == {r[:3] for r in RULES}
    assert not [c["rule"] for c in checks if c["severity"] == "error" and c["failed"]]


def test_matchup_has_only_virtual_pitchers(client):
    with sqlite3.connect(DB) as conn:
        named = {
            (t, c[1])
            for t in VIRTUAL_TABLES
            for c in conn.execute(f"PRAGMA table_info({t})")
            if c[1] in ("name", "starter")
        }
        names = {r[0] for t, c in named if t != "virtual_rules" for r in conn.execute(f"SELECT {c} FROM {t}")}
    assert names and all(re.fullmatch(r"[가-힣]{3} \(SIM\)", n) for n in names)
    for path in ("/matchup", "/dev/matchup"):
        page = client.get(path).text
        body = page[page.index("<main") :]
        assert (
            "시뮬레이션 데이터" in body
            and "SIM" in body
            and "시뮬레이션 데이터" in page[page.index("<title>") : page.index("</title>")]
        )
    assert "시뮬레이션 데이터" in client.get("/").text


def test_matchup_matches_the_report(client):
    report = json.loads((ROOT / "reports" / "matchup.json").read_text())
    assert [g["game"] for g in client.get("/matchup/games").json()] == [1, 2, 3]
    for g in report["games"]:
        s = client.get("/matchup/starter", params={"game": g["game"]}).json()
        assert (s["starter"], s["notes"]) == (g["starter"]["name"], g["starter"]["notes"]) and len(s["notes"]) == 3
        for stand in ("전체", "L", "R"):
            assert sum(r["usage_pct"] for r in s["arsenal"] if r["stand"] == stand) == pytest.approx(100, abs=0.3)
        assert sum(r["pitches"] for r in s["counts"]) == s["pitches"] == sum(r["pitches"] for r in s["recent"])
        for r in (r for r in s["arsenal"] if r["stand"] != "전체"):
            cells = client.get(
                "/matchup/locations", params={"game": g["game"], "stand": r["stand"], "pitch_type": r["pitch_type"]}
            )
            assert 0.9 * r["pitches"] <= sum(c["pitches"] for c in cells.json()) <= r["pitches"]
        for team in ("ours", "theirs"):
            pen = client.get("/matchup/bullpen", params={"game": g["game"], "team": team}).json()
            assert len(pen["pitchers"]) == 8 and len(pen["played"]) == 7
            for p in pen["pitchers"]:
                assert (sum(p["days"]), sum(p["days"][-3:])) == (p["pitches_7d"], p["pitches_3d"])
                assert not any(n for n, played in zip(p["days"], pen["played"], strict=True) if not played)
    assert client.get("/matchup/starter", params={"game": 4}).status_code == 422
    assert client.get("/matchup/locations", params={"game": 1, "stand": "L", "pitch_type": "KN"}).status_code == 404


def test_viz2022(client):
    def get(**params):
        return client.get("/viz2022/values", params=params)

    season = get(view="season", season=2021, grp="subs").json()
    assert {r["rank"] for r in season} == set(range(1, 11)) and len({r["metric"] for r in season}) == 6
    doosan = get(view="team", team="두산").json()
    assert [r["value_2022"] for r in doosan if r["metric"] == "rank"][-1] == 9
    assert all(r["value_2022"] == r["value_db"] for r in doosan if r["metric"] == "rank")
    assert {r["metric"] for r in get(view="role", team="KT").json()} == {"role_hit", "role_defence", "role_run"}
    assert get(view="team").status_code == 422
    assert get(view="team", team="없는팀").status_code == 404
    for path in ("/viz2022", "/site.css", "/charts.js"):
        assert client.get(path).status_code == 200
    assert client.get("/public.sqlite").status_code in (404, 422)


@pytest.mark.db
def test_export_contains_no_player_name(conn, season_blocks, tmp_path):
    from kbo_db.db import apply_schema
    from kbo_db.kbo.load import load

    apply_schema(conn)
    load(conn, *season_blocks)
    counts = export(conn, tmp_path / "p.sqlite")
    assert counts["team_seasons"] == 4
    dump = "\n".join(sqlite3.connect(tmp_path / "p.sqlite").iterdump())
    assert "두산" in dump and "타자일" not in dump and "투수일" not in dump
