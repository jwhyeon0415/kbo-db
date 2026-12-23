-- 세이버메트릭스 지표. KBO는 팀·시즌 뷰로, MLB는 투구 → 타석 → 득점 기대값 → wOBA 순서로 만든다.
ALTER TABLE ops.load_runs DROP CONSTRAINT load_runs_pipeline_check;
ALTER TABLE ops.load_runs ADD CONSTRAINT load_runs_pipeline_check CHECK (pipeline IN ('kbo', 'statcast', 'vendor_b', 'metrics'));

-- 입력이 한 행이라도 비어 있으면 합계가 작게 나온다. 그런 팀·시즌은 0이나 근삿값 대신 NULL로 둔다.
CREATE VIEW kbo.v_team_metrics AS
WITH bat AS (
    SELECT ps.season, ps.team_id, sum(b.ab) AS ab, sum(b.hits) AS hits, sum(b.hr) AS hr, sum(b.so) AS so,
           CASE WHEN count(b.sf) = count(*) THEN sum(b.sf) END AS sf,
           CASE WHEN count(b.runs) = count(*) THEN sum(b.runs) END AS runs
    FROM kbo.batting b JOIN kbo.player_seasons ps USING (player_season_id) GROUP BY ps.season, ps.team_id
), pit AS (
    SELECT ps.season, ps.team_id, sum(p.outs) AS outs, sum(p.er) AS er, sum(p.runs) AS runs_allowed,
           sum(p.wins) AS wins, sum(p.losses) AS losses, 13 * sum(p.hr) + 3 * sum(p.bb + p.hbp) - 2 * sum(p.so) AS fip_points
    FROM kbo.pitching p JOIN kbo.player_seasons ps USING (player_season_id) GROUP BY ps.season, ps.team_id
), league AS (
    -- 리그 전체의 FIP가 리그 평균자책점과 같아지게 하는 시즌별 상수
    SELECT season, (sum(er) * 27.0 - sum(fip_points) * 3.0) / NULLIF(sum(outs), 0) AS fip_constant FROM pit GROUP BY season
)
SELECT ts.season, ts.team_id, t.name AS team, t.franchise_id, ts.regular_rank, pit.outs,
       pit.er * 27.0 / NULLIF(pit.outs, 0) AS era,
       pit.fip_points * 3.0 / NULLIF(pit.outs, 0) + league.fip_constant AS fip,
       league.fip_constant,
       (bat.hits - bat.hr)::numeric / NULLIF(bat.ab - bat.so - bat.hr + bat.sf, 0) AS babip,
       bat.runs, pit.runs_allowed,
       pit.wins::numeric / NULLIF(pit.wins + pit.losses, 0) AS win_pct,
       power(bat.runs::numeric, 1.83)
           / NULLIF(power(bat.runs::numeric, 1.83) + power(pit.runs_allowed::numeric, 1.83), 0) AS pythagorean_pct
FROM kbo.team_seasons ts
JOIN kbo.teams t USING (team_id)
LEFT JOIN bat USING (season, team_id)
LEFT JOIN pit USING (season, team_id)
LEFT JOIN league USING (season);

-- 투구를 타석으로 묶는다. 원본에는 타석이 끝난 뒤의 상황이 없어 같은 경기의 다음 타석에서 가져온다.
CREATE VIEW statcast.v_plate_appearances AS
WITH pitch AS (
    SELECT extract(year FROM game_date)::int AS season, game_pk, at_bat_number, pitch_number, inning, is_top,
           (on_1b IS NOT NULL)::int + (on_2b IS NOT NULL)::int * 2 + (on_3b IS NOT NULL)::int * 4 AS bases,
           outs_when_up AS outs, home_score, away_score, events, woba_value, woba_denom
    FROM statcast.pitches
), pa AS (
    SELECT season, game_pk, at_bat_number, inning, is_top, count(*)::int AS pitches,
           (array_agg(bases ORDER BY pitch_number))[1] AS start_bases,
           (array_agg(outs ORDER BY pitch_number))[1]::int AS start_outs,
           (array_agg(home_score ORDER BY pitch_number))[1] AS home, (array_agg(away_score ORDER BY pitch_number))[1] AS away,
           (array_agg(bases ORDER BY pitch_number DESC))[1] AS last_bases,
           (array_agg(outs ORDER BY pitch_number DESC))[1]::int AS last_outs,
           (array_agg(CASE WHEN is_top THEN away_score ELSE home_score END ORDER BY pitch_number DESC))[1]::int AS last_score,
           count(events)::int AS events, max(events) AS event,
           max(woba_value)::numeric AS source_value, max(woba_denom)::int AS source_denom
    FROM pitch GROUP BY season, game_pk, at_bat_number, inning, is_top
)
SELECT season, game_pk, at_bat_number, inning, is_top, pitches, start_bases, start_outs,
       (CASE WHEN is_top THEN away ELSE home END)::int AS start_score,
       last_bases, last_outs, last_score,
       lead(at_bat_number) OVER game AS next_at_bat,
       (CASE WHEN is_top THEN lead(away) OVER game ELSE lead(home) OVER game END)::int AS next_score,
       CASE WHEN (lead(inning) OVER game, lead(is_top) OVER game) = (inning, is_top) THEN lead(start_bases) OVER game END AS next_bases,
       CASE WHEN (lead(inning) OVER game, lead(is_top) OVER game) = (inning, is_top) THEN lead(start_outs) OVER game END AS next_outs,
       events, event,
       CASE
           WHEN event = 'single' THEN '1B' WHEN event = 'double' THEN '2B' WHEN event = 'triple' THEN '3B'
           WHEN event = 'home_run' THEN 'HR' WHEN event = 'walk' THEN 'BB' WHEN event = 'hit_by_pitch' THEN 'HBP'
           WHEN event = 'intent_walk' THEN 'IBB'
           WHEN event IN ('field_out', 'strikeout', 'force_out', 'grounded_into_double_play', 'double_play', 'triple_play',
                          'strikeout_double_play', 'fielders_choice_out', 'sac_fly', 'sac_fly_double_play') THEN 'OUT'
           WHEN event IN ('field_error', 'fielders_choice') THEN 'REACH'
           WHEN event IN ('sac_bunt', 'sac_bunt_double_play') THEN 'SAC'
           WHEN event IN ('catcher_interf', 'truncated_pa') THEN 'OTHER'
       END AS result,
       source_value, source_denom
FROM pa
WINDOW game AS (PARTITION BY game_pk ORDER BY at_bat_number);

CREATE TABLE mart.run_expectancy (
    season            smallint NOT NULL,
    bases             smallint NOT NULL CHECK (bases BETWEEN 0 AND 7),
    outs              smallint NOT NULL CHECK (outs BETWEEN 0 AND 2),
    plate_appearances integer  NOT NULL CHECK (plate_appearances > 0),
    runs              integer  NOT NULL CHECK (runs >= 0),
    PRIMARY KEY (season, bases, outs)
);

CREATE TABLE mart.woba_weights (
    season            smallint NOT NULL,
    result            text     NOT NULL CHECK (result IN ('BB', 'HBP', '1B', '2B', '3B', 'HR')),
    plate_appearances integer  NOT NULL,
    run_value         numeric(8, 5) NOT NULL,
    weight            numeric(8, 5) NOT NULL,
    source_weight     numeric(8, 5),
    PRIMARY KEY (season, result)
);

CREATE TABLE mart.woba_seasons (
    season            smallint PRIMARY KEY,
    pitches           integer  NOT NULL,
    plate_appearances integer  NOT NULL,
    used              integer  NOT NULL CHECK (used <= plate_appearances),
    out_value         numeric(8, 5) NOT NULL,
    scale             numeric(8, 5) NOT NULL,
    woba              numeric(8, 5) NOT NULL,
    source_woba       numeric(8, 5),
    source_same_rule  numeric(8, 5)
);

CREATE TABLE mart.team_woba (
    season            smallint NOT NULL,
    team              text     NOT NULL,
    plate_appearances integer  NOT NULL,
    woba              numeric(8, 5) NOT NULL,
    source_same_rule  numeric(8, 5),
    PRIMARY KEY (season, team)
);

DO $do$
DECLARE r record;
BEGIN
    FOR r IN SELECT * FROM (VALUES
        ('VIEW kbo.v_team_metrics', '한 팀의 한 시즌 지표. 입력이 없는 시즌은 비어 있다. 반올림하지 않은 값 | kbo.batting, kbo.pitching | 조회할 때 계산'),
        ('VIEW statcast.v_plate_appearances', '타석 하나. 시작할 때, 마지막 공, 다음 타석의 상황 | statcast.pitches | 조회할 때 계산'),
        ('TABLE mart.run_expectancy', '한 시즌의 주자·아웃 상황 하나. 1~8회 | statcast.v_plate_appearances | metrics'),
        ('TABLE mart.woba_weights', '한 시즌의 타석 결과 하나와 득점 가치 | statcast.v_plate_appearances, mart.run_expectancy | metrics'),
        ('TABLE mart.woba_seasons', '한 시즌의 리그 wOBA와 계산에 쓴 양 | statcast.v_plate_appearances, mart.woba_weights | metrics'),
        ('TABLE mart.team_woba', '한 팀의 한 시즌 타격 wOBA | statcast.v_plate_appearances, mart.woba_weights | metrics'),
        ('COLUMN kbo.v_team_metrics.season', '시즌(연도)'),
        ('COLUMN kbo.v_team_metrics.team_id', '팀명 번호'),
        ('COLUMN kbo.v_team_metrics.team', '그 시즌의 팀명'),
        ('COLUMN kbo.v_team_metrics.franchise_id', '구단 번호. 이름이 바뀌어도 이어진다'),
        ('COLUMN kbo.v_team_metrics.regular_rank', '정규시즌 순위'),
        ('COLUMN kbo.v_team_metrics.outs', '투수들이 잡은 아웃카운트. 이닝 × 3'),
        ('COLUMN kbo.v_team_metrics.era', '평균자책점'),
        ('COLUMN kbo.v_team_metrics.fip', 'FIP = (13 × 피홈런 + 3 × (볼넷 + 사구) − 2 × 삼진) / 이닝 + 시즌 상수'),
        ('COLUMN kbo.v_team_metrics.fip_constant', '리그 FIP가 리그 평균자책점과 같아지게 하는 시즌별 값'),
        ('COLUMN kbo.v_team_metrics.babip', '타자 BABIP = (안타 − 홈런) / (타수 − 삼진 − 홈런 + 희생플라이). 희생플라이가 없는 2001년까지는 비어 있다'),
        ('COLUMN kbo.v_team_metrics.runs', '득점. 원본에 없는 2001년까지는 비어 있다'),
        ('COLUMN kbo.v_team_metrics.runs_allowed', '실점'),
        ('COLUMN kbo.v_team_metrics.win_pct', '승률 = 승 / (승 + 패). 소속 투수 기록의 합으로 계산'),
        ('COLUMN kbo.v_team_metrics.pythagorean_pct', '득점과 실점으로 계산한 예상 승률. 지수 1.83'),
        ('COLUMN statcast.v_plate_appearances.season', '시즌(연도)'),
        ('COLUMN statcast.v_plate_appearances.game_pk', 'MLB 경기 번호'),
        ('COLUMN statcast.v_plate_appearances.at_bat_number', '경기 안 타석 순번'),
        ('COLUMN statcast.v_plate_appearances.inning', '이닝'),
        ('COLUMN statcast.v_plate_appearances.is_top', '초 공격이면 true'),
        ('COLUMN statcast.v_plate_appearances.pitches', '타석의 투구 수'),
        ('COLUMN statcast.v_plate_appearances.start_bases', '첫 공 때의 주자. 1루 1 + 2루 2 + 3루 4'),
        ('COLUMN statcast.v_plate_appearances.start_outs', '첫 공 때의 아웃카운트'),
        ('COLUMN statcast.v_plate_appearances.start_score', '첫 공 때 공격 팀 점수'),
        ('COLUMN statcast.v_plate_appearances.last_bases', '마지막 공 때의 주자. 1루 1 + 2루 2 + 3루 4'),
        ('COLUMN statcast.v_plate_appearances.last_outs', '마지막 공 때의 아웃카운트'),
        ('COLUMN statcast.v_plate_appearances.last_score', '마지막 공 때 공격 팀 점수'),
        ('COLUMN statcast.v_plate_appearances.next_at_bat', '같은 경기의 다음 타석 순번. 경기의 마지막 타석이면 비어 있다'),
        ('COLUMN statcast.v_plate_appearances.next_score', '다음 타석을 시작할 때 이 공격 팀의 점수. 경기의 마지막 타석이면 비어 있다'),
        ('COLUMN statcast.v_plate_appearances.next_bases', '다음 타석의 주자. 이닝의 공격이 끝났으면 비어 있다'),
        ('COLUMN statcast.v_plate_appearances.next_outs', '다음 타석의 아웃카운트. 이닝의 공격이 끝났으면 비어 있다'),
        ('COLUMN statcast.v_plate_appearances.events', '타석 안에 적힌 결과의 수. 주루 아웃으로 이닝이 끝나면 0'),
        ('COLUMN statcast.v_plate_appearances.event', '원본의 타석 결과'),
        ('COLUMN statcast.v_plate_appearances.result', '지표에 쓰는 분류. REACH 실책·야수선택 출루, SAC 희생번트, OTHER 계산에서 제외'),
        ('COLUMN statcast.v_plate_appearances.source_value', '원본의 wOBA 값'),
        ('COLUMN statcast.v_plate_appearances.source_denom', '원본에서 wOBA 분모에 들어가면 1'),
        ('COLUMN mart.run_expectancy.season', '시즌(연도)'),
        ('COLUMN mart.run_expectancy.bases', '주자. 1루 1 + 2루 2 + 3루 4'),
        ('COLUMN mart.run_expectancy.outs', '아웃카운트'),
        ('COLUMN mart.run_expectancy.plate_appearances', '이 상황에서 시작한 타석 수'),
        ('COLUMN mart.run_expectancy.runs', '그 타석부터 이닝이 끝날 때까지 난 점수의 합. 득점 기대값은 runs / plate_appearances'),
        ('COLUMN mart.woba_weights.season', '시즌(연도)'),
        ('COLUMN mart.woba_weights.result', '타석 결과. BB는 고의4구 제외'),
        ('COLUMN mart.woba_weights.plate_appearances', '시즌 전체에서 나온 횟수'),
        ('COLUMN mart.woba_weights.run_value', '득점 가치. 득점 기대값의 변화 + 난 점수의 평균'),
        ('COLUMN mart.woba_weights.weight', 'wOBA 가중치 = (득점 가치 − 아웃의 득점 가치) × scale'),
        ('COLUMN mart.woba_weights.source_weight', '원본에 적힌 가중치'),
        ('COLUMN mart.woba_seasons.season', '시즌(연도)'),
        ('COLUMN mart.woba_seasons.pitches', '투구 수'),
        ('COLUMN mart.woba_seasons.plate_appearances', '타석 수'),
        ('COLUMN mart.woba_seasons.used', '득점 기대값에 쓴 타석 수. 1~8회 가운데 끝까지 기록된 공격'),
        ('COLUMN mart.woba_seasons.out_value', '아웃의 평균 득점 가치'),
        ('COLUMN mart.woba_seasons.scale', '리그 wOBA를 리그 출루율에 맞추는 배율'),
        ('COLUMN mart.woba_seasons.woba', '리그 wOBA. 정의상 리그 출루율과 같다'),
        ('COLUMN mart.woba_seasons.source_woba', '원본 값으로 구한 리그 wOBA. 실책·야수선택 출루에도 점수를 준다'),
        ('COLUMN mart.woba_seasons.source_same_rule', '원본 값에서 실책·야수선택 출루의 점수를 뺀 리그 wOBA'),
        ('COLUMN mart.team_woba.season', '시즌(연도)'),
        ('COLUMN mart.team_woba.team', '공격 팀 약자'),
        ('COLUMN mart.team_woba.plate_appearances', 'wOBA 분모에 들어간 타석 수'),
        ('COLUMN mart.team_woba.woba', '직접 구한 가중치로 계산한 wOBA'),
        ('COLUMN mart.team_woba.source_same_rule', '원본 값에서 실책·야수선택 출루의 점수를 뺀 wOBA')
    ) v(name, body) LOOP
        EXECUTE format('COMMENT ON %s IS %L', r.name, r.body);
    END LOOP;
END
$do$;
