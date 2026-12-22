from decimal import Decimal

import pytest

from conftest import BAT, FLD, PIT, RUN, as_block, bat, fld, pit, run, write_book
from kbo_db.kbo import extract, identity, quality, reference
from kbo_db.kbo.standardize import ParseError, innings_to_outs, standardize, to_int


@pytest.mark.parametrize(
    "text, outs", [("232 1/3", 697), ("2/3", 2), ("8", 24), ("1017", 3051), (0, 0), ("-", None), (None, None)]
)
def test_innings_to_outs(text, outs):
    assert innings_to_outs(text) == outs


@pytest.mark.parametrize("text", ["1.1", "3/3", "가", "1 1/2"])
def test_innings_rejects_other_formats(text):
    with pytest.raises(ParseError):
        innings_to_outs(text)


def test_to_int_rejects_fraction_and_text():
    assert (to_int("1,234"), to_int(12.0), to_int("-")) == (1234, 12, None)
    for bad in ("1.5", "열"):
        with pytest.raises(ParseError):
            to_int(bad)


def test_team_names_map_to_one_franchise():
    assert reference.FRANCHISE_OF["OB"] == reference.FRANCHISE_OF["두산"]
    assert reference.FRANCHISE_OF["우리"] == reference.FRANCHISE_OF["키움"] != reference.FRANCHISE_OF["현대"]
    assert reference.clean_team("롯데  ") == "롯데"
    assert len(reference.TEAM_ID) == len(reference.TEAMS)


def std(dataset, header, values, season=2010):
    return standardize(dataset, season, extract.to_dicts([header, values], "t")[0])


def failed_rules(dataset, row):
    _, bad, _ = quality.check_rows(dataset, [row])
    return bad[0][1] if bad else []


def test_clean_rows_pass_every_rule():
    for dataset, header, values in (
        ("batting", BAT, bat("가", "두산")), ("pitching", PIT, pit("가", "두산")),
        ("fielding", FLD, fld("가", "두산")), ("baserunning", RUN, run("가", "두산")),
    ):  # fmt: skip
        good, bad, stats = quality.check_rows(dataset, [std(dataset, header, values)])
        assert (len(good), bad) == (1, [])
        assert [s for s in stats if s[3]] == []


@pytest.mark.parametrize(
    "dataset, header, make, column, value, rule",
    [
        ("batting", BAT, bat, "AB", 500, "타수 ≤ 타석"),
        ("batting", BAT, bat, "H", 351, "안타 ≤ 타수"),
        ("batting", BAT, bat, "HR", 90, "장타 ≤ 안타"),
        ("batting", BAT, bat, "TB", 1, "루타 계산"),
        ("batting", BAT, bat, "SO", -1, "음수 없음"),
        ("batting", BAT, bat, "G", "백", "값 형식"),
        ("batting", BAT, bat, "선수명", None, "필수 값"),
        ("batting", BAT, bat, "RISP", "1.200", "비율 0~1"),
        ("pitching", PIT, pit, "ER", 46, "자책 ≤ 실점"),
        ("pitching", PIT, pit, "W", 40, "승+패 ≤ 경기"),
        ("pitching", PIT, pit, "IP", "100.1", "값 형식"),
        ("fielding", FLD, fld, "POS", "지명타자", "포지션 이름"),
        ("fielding", FLD, fld, "GS", 101, "선발 ≤ 경기"),
        ("baserunning", RUN, run, "SBA", 11, "시도 = 성공+실패"),
    ],
)
def test_injected_error_is_caught(dataset, header, make, column, value, rule):
    values = make("가", "두산")
    values[header.index(column)] = value
    assert rule in failed_rules(dataset, std(dataset, header, values))


def test_wrong_average_is_only_a_warning():
    values = bat("가", "두산")
    values[BAT.index("AVG")] = "0.999"
    good, bad, stats = quality.check_rows("batting", [std("batting", BAT, values)])
    assert good and not bad
    assert ("타율 재계산", "warn", 1, 1) in stats


def test_league_totals_compare_batters_with_pitchers():
    b = [{"season": 2010, "hits": 10, "hr": 1, "bb": 2, "hbp": 0, "so": 5}]
    p = [{"season": 2010, "wins": 1, "losses": 1, "hits": 9, "hr": 1, "bb": 2, "hbp": 0, "so": 5}]
    assert [t for t in quality.league_totals(b, p) if t[2] != t[3]] == [("리그 타자 안타 = 투수 안타", 2010, 10, 9)]


# --- 원본 선택 ---


def batting_block(source, names, team="두산", foreign=0):
    b = as_block("batting", BAT, [bat(n, team, h=90 + i) for i, n in enumerate(names)], 2010, team, source)
    b.foreign = foreign
    return b


def pick(*blocks):
    first = {d: 2010 if d == "batting" else 9999 for d in extract.SOURCES}
    chosen, log = extract.select(list(blocks), {(2010, "두산")}, first)
    return chosen[0].source, log[0][4]


NAMES = [f"선수{x}" for x in "가나다라마바사아자차"]


def test_preferred_source_is_used_when_clean():
    assert pick(batting_block("by_team1", NAMES), batting_block("hitter_record", NAMES)) == ("by_team1", {})


def test_repeated_page_is_rejected():
    twice = batting_block("by_team1", NAMES)
    twice.rows += [dict(r) for r in twice.rows]
    source, why = pick(twice, batting_block("hitter_record", NAMES))
    assert source == "hitter_record"
    assert why == {"by_team1": "같은 쪽 중복 10행"}


def test_truncated_and_foreign_and_missing_sources_are_rejected():
    source, why = pick(
        batting_block("hitter_record", NAMES[:3]),
        batting_block("hitter_record2", NAMES),
    )
    assert source == "hitter_record2"
    assert why == {"by_team1": "자료 없음", "hitter_record": "행 부족 (3/10)"}
    source, why = pick(batting_block("by_team1", NAMES, foreign=10), batting_block("hitter_record", NAMES))
    assert (source, why) == ("hitter_record", {"by_team1": "다른 구단 선수 10행"})


def test_no_usable_source_stops_the_load():
    with pytest.raises(ValueError, match="쓸 수 있는 원본이 없음"):
        pick(batting_block("by_team1", NAMES, foreign=1))


def test_workbook_reading_uses_old_team_name_and_finds_wrong_sheet(tmp_path):
    write_book(tmp_path / "by_team1" / "두산_fin.xlsx", {"1998": [BAT, bat("가", "OB")]})
    write_book(tmp_path / "hitter_record2" / "1996.xlsx", {"삼성  ": [BAT, bat("나", "롯데  ")]})
    write_book(tmp_path / "hitter_record2" / "2010_details.xlsx", {"두산": [BAT]})
    read = {}
    for source in ("by_team1", "hitter_record2"):
        paths = extract._paths(tmp_path, "batting", source)
        read[source] = extract.blocks_from("batting", source, {p: extract.read_workbook(p) for p in paths})
    (old,), (wrong,) = read["by_team1"], read["hitter_record2"]
    assert (old.season, old.team, old.foreign) == (1998, "OB", 0)
    assert (wrong.season, wrong.team, wrong.foreign) == (1996, "삼성", 1)


def test_split_2022_pages_must_have_the_same_players(tmp_path):
    left, right = BAT[:16], ["순위", "선수명", "팀명", "AVG", *BAT[16:]]
    a, b = bat("가", "두산"), bat("나", "두산")
    write_book(tmp_path / "2022" / "hitter1.xlsx", {"Sheet1": [left, a[:16]]})
    write_book(tmp_path / "2022" / "hitter2.xlsx", {"Sheet1": [right, b[:4] + b[16:]]})
    paths = extract._paths(tmp_path, "batting", "2022")
    with pytest.raises(ValueError, match="선수가 다름"):
        extract.blocks_from("batting", "2022", {p: extract.read_workbook(p) for p in paths})


# --- 선수 식별 ---


def ps(season, team, role="B", no=1, name="홍길동"):
    return identity.PlayerSeason(season, team, reference.FRANCHISE_OF[team], name, no, role)


def test_transfer_and_renamed_team_stay_one_player():
    items = [ps(1997, "OB"), ps(1998, "OB"), ps(1999, "두산"), ps(2001, "LG")]
    assert identity.link(items) == {("홍길동", 1): "clear"}


def test_same_name_in_two_teams_is_two_players_marked_for_review():
    items = [ps(2010, "두산"), ps(2010, "LG"), ps(2011, "두산"), ps(2011, "LG")]
    status = identity.link(items)
    assert status == {("홍길동", 1): "review", ("홍길동", 2): "review"}
    assert items[0].name_seq == items[2].name_seq != items[1].name_seq == items[3].name_seq


def test_long_gap_same_team_is_linked_but_marked_for_review():
    items = [ps(2011, "롯데"), ps(2017, "롯데")]
    assert identity.link(items) == {("홍길동", 1): "review"}
    assert identity.link([ps(2000, "롯데"), ps(2010, "LG")]) == {
        ("홍길동", 1): "review",
        ("홍길동", 2): "review",
    }


def homonym_data(**rows):
    base = {"season": 2010, "team": "두산", "player_name": "홍길동", "_source": "t"}
    return {d: [base | r for r in rows.get(d, [])] for d in extract.SOURCES}


def test_homonyms_are_matched_only_when_games_identify_them():
    data = homonym_data(
        batting=[{"games": 50, "pa": 100}, {"games": 90, "pa": 300}],
        baserunning=[{"games": 90}, {"games": 50}],
        fielding=[{"games": 40, "position": "좌익수"}, {"games": 30, "position": "좌익수"}],
    )
    unresolved = identity.assign_homonyms(data)
    assert [r["homonym_no"] for r in data["batting"]] == [2, 1]
    assert [r["homonym_no"] for r in data["baserunning"]] == [1, 2]
    assert data["fielding"] == [] and len(unresolved) == 2


def test_pitcher_homonym_is_the_one_without_plate_appearances():
    data = homonym_data(batting=[{"games": 90, "pa": 300}, {"games": 20, "pa": 0}], pitching=[{"games": 25}])
    assert identity.assign_homonyms(data) == []
    assert data["pitching"][0]["homonym_no"] == 2


def test_decimal_columns_keep_exact_value():
    assert std("batting", BAT, bat("가", "두산"))["risp_avg"] == Decimal("0.300")
