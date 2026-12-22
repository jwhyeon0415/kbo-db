-- MLB Statcast 투구 데이터 (정규시즌)
CREATE SCHEMA IF NOT EXISTS statcast;

CREATE TABLE IF NOT EXISTS statcast.games (
    game_pk    integer  PRIMARY KEY,
    game_date  date     NOT NULL,
    home_team  text     NOT NULL,
    away_team  text     NOT NULL,
    CHECK (home_team <> away_team)
);

-- 투수는 이름이 함께 오지만 타자는 ID만 온다. 타자로만 나온 선수는 name이 NULL이다.
CREATE TABLE IF NOT EXISTS statcast.players (
    mlbam_id integer PRIMARY KEY,
    name     text
);

-- 투구 하나. 시즌 단위 파티션이라 PK에 파티션 키(game_date)가 들어간다.
-- 열은 8바이트 → 4바이트 → 2바이트 → 가변 길이 순으로 두어 정렬용 빈 공간을 줄인다.
CREATE TABLE IF NOT EXISTS statcast.pitches (
    game_date        date     NOT NULL,
    game_pk          integer  NOT NULL REFERENCES statcast.games,
    pitcher          integer  NOT NULL REFERENCES statcast.players,
    batter           integer  NOT NULL REFERENCES statcast.players,
    on_1b            integer,
    on_2b            integer,
    on_3b            integer,
    release_speed    real,      -- mph
    effective_speed  real,
    release_extension real,     -- ft
    release_pos_x    real,
    release_pos_z    real,
    pfx_x            real,      -- ft, 무브먼트
    pfx_z            real,
    plate_x          real,      -- ft, 홈플레이트 통과 위치
    plate_z          real,
    sz_top           real,
    sz_bot           real,
    arm_angle        real,
    launch_speed     real,
    launch_angle     real,
    bat_speed        real,
    swing_length     real,
    xwoba            real,      -- estimated_woba_using_speedangle
    woba_value       real,
    delta_run_exp    real,
    at_bat_number    smallint NOT NULL CHECK (at_bat_number >= 1),
    pitch_number     smallint NOT NULL CHECK (pitch_number >= 1),
    inning           smallint NOT NULL CHECK (inning >= 1),
    outs_when_up     smallint NOT NULL CHECK (outs_when_up BETWEEN 0 AND 2),
    balls            smallint NOT NULL CHECK (balls BETWEEN 0 AND 3),
    strikes          smallint NOT NULL CHECK (strikes BETWEEN 0 AND 2),
    release_spin_rate smallint, -- rpm
    spin_axis        smallint,
    zone             smallint,
    hit_distance_sc  smallint,
    woba_denom       smallint,
    home_score       smallint,
    away_score       smallint,
    is_top           boolean  NOT NULL,
    stand            text     NOT NULL CHECK (stand IN ('L', 'R')),
    p_throws         text     NOT NULL CHECK (p_throws IN ('L', 'R')),
    pitch_type       text,
    type             text     NOT NULL CHECK (type IN ('B', 'S', 'X')),
    description      text     NOT NULL,
    events           text,
    bb_type          text,
    PRIMARY KEY (game_date, game_pk, at_bat_number, pitch_number)
) PARTITION BY RANGE (game_date);

CREATE TABLE IF NOT EXISTS statcast.pitches_2024 PARTITION OF statcast.pitches
    FOR VALUES FROM ('2024-01-01') TO ('2025-01-01');
CREATE TABLE IF NOT EXISTS statcast.pitches_2025 PARTITION OF statcast.pitches
    FOR VALUES FROM ('2025-01-01') TO ('2026-01-01');
CREATE TABLE IF NOT EXISTS statcast.pitches_2026 PARTITION OF statcast.pitches
    FOR VALUES FROM ('2026-01-01') TO ('2027-01-01');

-- 한 투수·한 타자의 투구를 기간으로 찾는 조회용
CREATE INDEX IF NOT EXISTS pitches_pitcher_idx ON statcast.pitches (pitcher, game_date);
CREATE INDEX IF NOT EXISTS pitches_batter_idx ON statcast.pitches (batter, game_date);

-- 날짜별 적재 상태. 원본의 해시가 같으면 다시 넣지 않는다.
CREATE TABLE IF NOT EXISTS statcast.loaded_days (
    game_date   date        PRIMARY KEY,
    sha256      text        NOT NULL,
    source_rows integer     NOT NULL,
    loaded_rows integer     NOT NULL,
    quarantined integer     NOT NULL,
    checks      jsonb       NOT NULL,   -- {규칙: [검사 수, 실패 수]}
    loaded_at   timestamptz NOT NULL DEFAULT now(),
    CHECK (source_rows = loaded_rows + quarantined)   -- 원본 행이 말없이 사라지지 않는다
);
