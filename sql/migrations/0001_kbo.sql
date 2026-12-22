-- KBO 시즌 기록. 한 행의 의미(그레인)를 테이블마다 주석으로 적는다.
CREATE SCHEMA IF NOT EXISTS kbo;

-- 구단 계보 하나. 이름이 바뀌어도 같은 구단이면 같은 행이다.
CREATE TABLE IF NOT EXISTS kbo.franchises (
    franchise_id   smallint PRIMARY KEY,
    name           text     NOT NULL UNIQUE
);

-- 팀명 하나. 예: OB와 두산은 다른 행이고 franchise_id가 같다.
CREATE TABLE IF NOT EXISTS kbo.teams (
    team_id        smallint PRIMARY KEY,
    franchise_id   smallint NOT NULL REFERENCES kbo.franchises,
    name           text     NOT NULL UNIQUE,
    first_season   smallint NOT NULL,
    last_season    smallint NOT NULL,
    CHECK (first_season <= last_season)
);

-- 한 팀의 한 시즌. 모든 기록이 이 표를 참조하므로 없는 팀·시즌의 기록은 들어갈 수 없다.
CREATE TABLE IF NOT EXISTS kbo.team_seasons (
    season         smallint NOT NULL CHECK (season BETWEEN 1982 AND 2100),
    team_id        smallint NOT NULL REFERENCES kbo.teams,
    regular_rank   smallint NOT NULL CHECK (regular_rank BETWEEN 1 AND 10),
    final_rank     smallint CHECK (final_rank BETWEEN 1 AND 10),  -- 포스트시즌 반영. 원본에 없으면 NULL
    PRIMARY KEY (season, team_id)
);

-- 선수 한 명. 원본에 선수 ID가 없어 이름·소속·시즌으로 추정해 만든다.
CREATE TABLE IF NOT EXISTS kbo.players (
    player_id       integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name            text     NOT NULL CHECK (name <> ''),
    name_seq        smallint NOT NULL CHECK (name_seq >= 1),  -- 같은 이름의 몇 번째 사람인지
    identity_status text     NOT NULL CHECK (identity_status IN ('clear', 'review')),
    UNIQUE (name, name_seq)
);

-- 한 선수의 한 시즌 한 팀. 모든 기록 표의 부모.
CREATE TABLE IF NOT EXISTS kbo.player_seasons (
    player_season_id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    player_id        integer  NOT NULL REFERENCES kbo.players,
    season           smallint NOT NULL,
    team_id          smallint NOT NULL,
    player_name      text     NOT NULL,
    homonym_no       smallint NOT NULL CHECK (homonym_no >= 1),  -- 같은 팀·시즌의 동명이인 번호
    FOREIGN KEY (season, team_id) REFERENCES kbo.team_seasons,
    UNIQUE (season, team_id, player_name, homonym_no),
    -- 동명이인의 번호가 서로 바뀌는 UPDATE를 허용하려고 행이 아니라 문장 끝에서 검사한다
    UNIQUE (player_id, season, team_id) DEFERRABLE INITIALLY IMMEDIATE
);

-- 한 선수의 한 시즌 타격 기록. 타율처럼 계산되는 값은 저장하지 않고 뷰에서 계산한다.
CREATE TABLE IF NOT EXISTS kbo.batting (
    player_season_id integer PRIMARY KEY REFERENCES kbo.player_seasons ON DELETE CASCADE,
    games smallint NOT NULL CHECK (games >= 0),
    pa    smallint NOT NULL CHECK (pa >= 0),
    ab    smallint NOT NULL CHECK (ab >= 0),
    runs  smallint CHECK (runs >= 0),              -- 2002년부터
    hits  smallint NOT NULL CHECK (hits >= 0),
    doubles smallint NOT NULL CHECK (doubles >= 0),
    triples smallint NOT NULL CHECK (triples >= 0),
    hr    smallint NOT NULL CHECK (hr >= 0),
    tb    smallint GENERATED ALWAYS AS (hits + doubles + 2 * triples + 3 * hr) STORED,
    rbi   smallint NOT NULL CHECK (rbi >= 0),
    sac   smallint CHECK (sac >= 0),               -- 2002년부터
    sf    smallint CHECK (sf >= 0),                -- 2002년부터
    bb    smallint NOT NULL CHECK (bb >= 0),
    ibb   smallint CHECK (ibb >= 0),               -- 2002년부터
    hbp   smallint NOT NULL CHECK (hbp >= 0),
    so    smallint NOT NULL CHECK (so >= 0),
    gdp   smallint NOT NULL CHECK (gdp >= 0),
    sb    smallint CHECK (sb >= 0),                -- 2001년까지. 이후는 baserunning
    cs    smallint CHECK (cs >= 0),                -- 2001년까지. 이후는 baserunning
    multi_hit_games smallint CHECK (multi_hit_games >= 0),
    risp_avg        numeric(4, 3) CHECK (risp_avg BETWEEN 0 AND 1),
    pinch_hit_avg   numeric(4, 3) CHECK (pinch_hit_avg BETWEEN 0 AND 1),
    CHECK (ab <= pa),
    CHECK (hits <= ab),
    CHECK (doubles + triples + hr <= hits)
);

-- 한 선수의 한 시즌 투구 기록. 이닝은 1/3 단위 오차가 없도록 아웃카운트 정수로 저장한다.
CREATE TABLE IF NOT EXISTS kbo.pitching (
    player_season_id integer PRIMARY KEY REFERENCES kbo.player_seasons ON DELETE CASCADE,
    games  smallint NOT NULL CHECK (games >= 0),
    wins   smallint NOT NULL CHECK (wins >= 0),
    losses smallint NOT NULL CHECK (losses >= 0),
    saves  smallint NOT NULL CHECK (saves >= 0),
    holds  smallint NOT NULL CHECK (holds >= 0),
    outs   smallint NOT NULL CHECK (outs >= 0),
    hits   smallint NOT NULL CHECK (hits >= 0),
    hr     smallint NOT NULL CHECK (hr >= 0),
    bb     smallint NOT NULL CHECK (bb >= 0),
    hbp    smallint NOT NULL CHECK (hbp >= 0),
    so     smallint NOT NULL CHECK (so >= 0),
    runs   smallint NOT NULL CHECK (runs >= 0),
    er     smallint NOT NULL CHECK (er >= 0),
    tbf    smallint CHECK (tbf >= 0),               -- 아래 열은 원본에 없는 시즌이 있다
    cg     smallint CHECK (cg >= 0),
    sho    smallint CHECK (sho >= 0),
    qs     smallint CHECK (qs >= 0),
    bsv    smallint CHECK (bsv >= 0),
    np     integer  CHECK (np >= 0),
    wp     smallint CHECK (wp >= 0),
    bk     smallint CHECK (bk >= 0),
    CHECK (er <= runs),
    CHECK (hr <= hits),
    CHECK (wins + losses <= games),
    CHECK (saves <= games AND holds <= games)
);

-- 한 선수의 한 시즌 한 포지션 수비 기록
CREATE TABLE IF NOT EXISTS kbo.fielding (
    player_season_id integer NOT NULL REFERENCES kbo.player_seasons ON DELETE CASCADE,
    position text     NOT NULL CHECK (position IN
        ('투수', '포수', '1루수', '2루수', '3루수', '유격수', '좌익수', '중견수', '우익수')),
    games    smallint NOT NULL CHECK (games >= 0),
    starts   smallint NOT NULL CHECK (starts >= 0),
    outs     smallint NOT NULL CHECK (outs >= 0),
    errors   smallint NOT NULL CHECK (errors >= 0),
    pickoffs smallint NOT NULL CHECK (pickoffs >= 0),
    putouts  smallint NOT NULL CHECK (putouts >= 0),
    assists  smallint NOT NULL CHECK (assists >= 0),
    double_plays smallint NOT NULL CHECK (double_plays >= 0),
    passed_balls smallint NOT NULL CHECK (passed_balls >= 0),
    sb_allowed   smallint NOT NULL CHECK (sb_allowed >= 0),
    cs_caught    smallint NOT NULL CHECK (cs_caught >= 0),
    PRIMARY KEY (player_season_id, position),
    CHECK (starts <= games)
);

-- 한 선수의 한 시즌 주루 기록 (2001년부터)
CREATE TABLE IF NOT EXISTS kbo.baserunning (
    player_season_id integer PRIMARY KEY REFERENCES kbo.player_seasons ON DELETE CASCADE,
    games       smallint NOT NULL CHECK (games >= 0),
    sb_attempts smallint GENERATED ALWAYS AS (sb + cs) STORED,
    sb          smallint NOT NULL CHECK (sb >= 0),
    cs          smallint NOT NULL CHECK (cs >= 0),
    outs_on_base smallint NOT NULL CHECK (outs_on_base >= 0),
    pickoffs    smallint NOT NULL CHECK (pickoffs >= 0)
);

-- FK 조회용. player_id 쪽은 UNIQUE (player_id, season, team_id)가 대신한다.
CREATE INDEX IF NOT EXISTS team_seasons_team_idx ON kbo.team_seasons (team_id);

CREATE OR REPLACE VIEW kbo.v_batting AS
SELECT ps.player_id, ps.player_season_id, ps.season, ps.team_id, t.name AS team, t.franchise_id, ps.player_name,
       b.games, b.pa, b.ab, b.runs, b.hits, b.doubles, b.triples, b.hr, b.tb, b.rbi, b.bb, b.hbp, b.so, b.sf, b.gdp,
       COALESCE(r.sb, b.sb) AS sb, COALESCE(r.cs, b.cs) AS cs,
       round(b.hits::numeric / NULLIF(b.ab, 0), 3) AS avg,
       -- 2001년까지는 희생플라이가 원본에 없어 출루율을 계산하지 않는다
       round((b.hits + b.bb + b.hbp)::numeric / NULLIF(b.ab + b.bb + b.hbp + b.sf, 0), 3) AS obp,
       round(b.tb::numeric / NULLIF(b.ab, 0), 3) AS slg
FROM kbo.batting b
JOIN kbo.player_seasons ps USING (player_season_id)
JOIN kbo.teams t USING (team_id)
LEFT JOIN kbo.baserunning r USING (player_season_id);

CREATE OR REPLACE VIEW kbo.v_pitching AS
SELECT ps.player_id, ps.player_season_id, ps.season, ps.team_id, t.name AS team, t.franchise_id, ps.player_name,
       p.games, p.wins, p.losses, p.saves, p.holds, p.outs, p.hits, p.hr, p.bb, p.hbp, p.so, p.runs, p.er,
       (p.outs / 3) || CASE p.outs % 3 WHEN 0 THEN '' ELSE ' ' || p.outs % 3 || '/3' END AS ip,
       round(p.er * 27.0 / NULLIF(p.outs, 0), 2) AS era,
       round((p.hits + p.bb) * 3.0 / NULLIF(p.outs, 0), 2) AS whip
FROM kbo.pitching p
JOIN kbo.player_seasons ps USING (player_season_id)
JOIN kbo.teams t USING (team_id);

-- 한 팀의 한 시즌 집계. 외부에 공개하는 KBO 값은 이 뷰에서만 나간다.
-- 시즌 중 이적한 선수는 원본에서 마지막 팀에 시즌 전체 기록으로 잡힌다. 그래서 이 값은 "소속 선수 기록의 합"이며
-- 팀 공식 기록과 조금 다를 수 있다(리그 전체 합은 맞는다). 승패 열을 pitcher_wins로 부르는 이유다.
CREATE OR REPLACE VIEW kbo.v_team_seasons AS
WITH bat AS (
    SELECT season, team_id, sum(pa) AS pa, sum(ab) AS ab, sum(hits) AS hits, sum(hr) AS hr, sum(tb) AS tb,
           sum(bb) AS bb, sum(so) AS so, sum(sb) AS sb, sum(rbi) AS rbi
    FROM kbo.v_batting GROUP BY season, team_id
), pit AS (
    SELECT season, team_id, sum(wins) AS pitcher_wins, sum(losses) AS pitcher_losses, sum(outs) AS outs, sum(er) AS er,
           sum(runs) AS runs_allowed, sum(hits) AS hits_allowed, sum(bb) AS bb_allowed, sum(so) AS so_pitched,
           sum(hr) AS hr_allowed
    FROM kbo.v_pitching GROUP BY season, team_id
)
SELECT ts.season, ts.team_id, t.name AS team, f.franchise_id, f.name AS franchise, ts.regular_rank, ts.final_rank,
       pit.pitcher_wins, pit.pitcher_losses,
       bat.pa, bat.ab, bat.hits, bat.hr, bat.rbi, bat.bb, bat.so, bat.sb,
       round(bat.hits::numeric / NULLIF(bat.ab, 0), 3) AS avg,
       round(bat.tb::numeric / NULLIF(bat.ab, 0), 3) AS slg,
       pit.runs_allowed, pit.so_pitched, pit.hr_allowed,
       round(pit.er * 27.0 / NULLIF(pit.outs, 0), 2) AS era,
       round((pit.hits_allowed + pit.bb_allowed) * 3.0 / NULLIF(pit.outs, 0), 2) AS whip
FROM kbo.team_seasons ts
JOIN kbo.teams t USING (team_id)
JOIN kbo.franchises f USING (franchise_id)
LEFT JOIN bat USING (season, team_id)
LEFT JOIN pit USING (season, team_id);
